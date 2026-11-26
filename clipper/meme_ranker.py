"""Multi-factor meme ranker, diversity filter, and provider orchestrator."""
from __future__ import annotations

import logging
import re
import time
from typing import Dict, List, Optional, Tuple

from .editing_job import record_job
from .meme_context import MemeMomentContext
from .meme_history import MemeHistoryStore
from .meme_providers import (
    GiphyProvider,
    KapwingReferenceProvider,
    LocalMemeProvider,
    MemeCandidate,
    VlipsyProvider,
)

logger = logging.getLogger("clipper.meme_ranker")


def _score_candidate(
    cand: MemeCandidate,
    moment: MemeMomentContext,
    meme_format: str,
    meme_style: str,
    history: MemeHistoryStore,
) -> float:
    """Rank candidate using relevance, emotion, format, duration, history, and reuse permissions."""
    if not cand.reuse_permitted:
        return -1000.0

    q_tokens = set(re.findall(r"[a-z0-9']+", " ".join(moment.queries + [moment.emotion, meme_style]).lower()))
    c_tokens = set(cand.tags) | set(re.findall(r"[a-z0-9']+", cand.title.lower())) | {cand.category.lower()}

    exact_hits = len(q_tokens & c_tokens)
    partial_hits = sum(1 for q in q_tokens for c in c_tokens if len(q) > 2 and (q in c or c in q))
    relevance = min(55.0, exact_hits * 16.0 + partial_hits * 6.0)

    # Emotion/category direct match
    emo_bonus = 18.0 if (moment.emotion.lower() in cand.category.lower() or any(moment.emotion.lower() in t for t in cand.tags)) else 0.0

    # Style match
    style_bonus = 0.0
    if meme_style != "auto":
        if meme_style.lower() in cand.category.lower() or any(meme_style.lower() in t for t in cand.tags):
            style_bonus = 12.0

    # Format compatibility
    fmt_bonus = 0.0
    if meme_format == "video" and cand.media_format == "mp4":
        fmt_bonus = 15.0
    elif meme_format == "cutaway" and cand.media_format == "mp4":
        fmt_bonus = 16.0
    elif meme_format == "gif" and cand.media_format == "gif":
        fmt_bonus = 15.0
    elif meme_format == "overlay" and cand.media_format in ("png", "gif"):
        fmt_bonus = 12.0
    elif meme_format == "auto":
        if moment.recommended_technique in ("cutaway", "pip") and cand.media_format == "mp4":
            fmt_bonus = 10.0
        elif moment.recommended_technique == "gif_overlay" and cand.media_format == "gif":
            fmt_bonus = 10.0
        elif moment.recommended_technique in ("png_overlay", "text_meme") and cand.media_format == "png":
            fmt_bonus = 10.0

    # Duration suitability (0.5 - 3.0s ideal)
    dur_score = 8.0 if 0.5 <= cand.duration <= 3.0 else (2.0 if cand.duration <= 5.0 else -10.0)

    # Audio compatibility (avoid noisy video meme audio over active speech unless cutaway)
    audio_score = 0.0
    if cand.has_audio and moment.dialogue_active and moment.recommended_technique not in ("cutaway",):
        audio_score = -5.0

    # Diversity penalty: prevent repeating the same meme within a project or spamming popular ones
    div_penalty = 0.0
    if history.is_used_in_project(cand.asset_id, cand.content_hash):
        div_penalty -= 120.0
    rec = history.get_usage(cand.asset_id)
    if rec:
        div_penalty -= min(28.0, rec.usage_count * 7.0)
        age_hours = (time.time() - rec.last_used_ts) / 3600.0
        if age_hours < 1.0:
            div_penalty -= 12.0

    # Slight freshness preference for external permitted providers when configured
    provider_bonus = 4.0 if cand.provider in ("vlipsy", "giphy") else 0.0

    return relevance + emo_bonus + style_bonus + fmt_bonus + dur_score + audio_score + div_penalty + provider_bonus


def select_best_meme_for_moment(
    moment: MemeMomentContext,
    meme_source: str,
    meme_format: str,
    meme_style: str,
    history: MemeHistoryStore,
    strict_context: bool = False,
) -> Optional[MemeCandidate]:
    """Query enabled providers, deduplicate, rank, download/cache if needed, and return best match."""
    vlipsy = VlipsyProvider()
    giphy = GiphyProvider()
    kapwing = KapwingReferenceProvider()
    local = LocalMemeProvider()

    pool: List[MemeCandidate] = []
    query_str = " ".join(moment.queries[:2]) if moment.queries else moment.emotion

    def _gather(prov_name: str) -> None:
        if prov_name == "vlipsy" and vlipsy.is_configured():
            for q in moment.queries[:2]:
                record_job("external_asset_requests", "vlipsy.search")
                pool.extend(vlipsy.search(q, limit=5))
        elif prov_name == "giphy" and giphy.is_configured():
            want_stickers = meme_format == "overlay" or moment.recommended_technique == "gif_overlay"
            for q in moment.queries[:2]:
                record_job("external_asset_requests", "giphy.search")
                pool.extend(giphy.search(q, limit=5, stickers=want_stickers))
        elif prov_name == "kapwing":
            pool.extend(kapwing.search(query_str, limit=6))
        elif prov_name == "local":
            pool.extend(local.search(query_str, limit=8))

    if meme_source == "auto":
        for p in ("vlipsy", "giphy", "kapwing", "local"):
            _gather(p)
    else:
        _gather(meme_source)
        # Guarantee offline fallback if an external provider was chosen but unavailable/empty
        if not pool and meme_source in ("vlipsy", "giphy"):
            _gather("kapwing")
            _gather("local")

    if not pool:
        return None

    # Deduplicate by asset_id and content_hash
    unique: Dict[str, MemeCandidate] = {}
    seen_hashes = set()
    for c in pool:
        if c.asset_id in unique:
            continue
        if c.content_hash and c.content_hash in seen_hashes:
            continue
        unique[c.asset_id] = c
        if c.content_hash:
            seen_hashes.add(c.content_hash)

    ranked: List[Tuple[float, MemeCandidate]] = []
    for c in unique.values():
        if strict_context:
            query_terms = set(re.findall(r"[a-z0-9']+", " ".join(moment.queries + [moment.emotion]).lower()))
            tags = set(re.findall(r"[a-z0-9']+", " ".join([c.title, c.category, *c.tags]).lower()))
            broad = {"reaction", "meme", "overlay", "gif", "sticker", "gaming", "video", "auto"}
            if not ((query_terms & tags) - broad):
                continue
        sc = _score_candidate(c, moment, meme_format, meme_style, history)
        if strict_context and c.provider in ("local", "kapwing"):
            sc += 10
        ranked.append((sc, c))
    ranked.sort(key=lambda x: x[0], reverse=True)

    for score, best in ranked:
        if score < (28.0 if strict_context else 8.0):
            # Skip irrelevant or already-exhausted project duplicates
            continue
        try:
            if best.provider == "vlipsy":
                vlipsy.ensure_local(best)
            elif best.provider == "giphy":
                giphy.ensure_local(best)
            elif best.provider == "kapwing":
                kapwing.ensure_local(best)
            else:
                local.ensure_local(best)
        except Exception as exc:
            logger.warning("Failed fetching meme asset %s (%s); trying next candidate", best.asset_id, exc)
            continue

        # Re-check deduplication after local download hash computation
        if history.is_used_in_project(best.asset_id, best.content_hash):
            continue

        history.record_use(
            asset_id=best.asset_id,
            source=best.provider,
            category=best.category,
            title=best.title,
            content_hash=best.content_hash,
            reuse_permission=best.license_note,
            attribution=best.attribution,
        )
        return best

    return None
