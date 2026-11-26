"""Evidence-based multimodal comparison difference analyzer & Hinglish/Hindi/English caption generator."""
from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from .captions import CaptionCue
from .compare_match import MatchedComparePair
from .editing_job import record_job
from .config import get_gemini_api_key
from .gemini_assist import _clean_json, _is_quota_error, resolve_supported_gemini_model
from .transcribe import to_hinglish

logger = logging.getLogger("clipper.compare_ai")

_CMP_QUOTA_UNTIL: float = 0.0
_CMP_QUOTA_COOLDOWN = 600.0


@dataclass
class ComparisonDifferenceReport:
    event_category: str
    video_a_timestamps: List[float]
    video_b_timestamps: List[float]
    observable_details_a: str
    observable_details_b: str
    supporting_evidence: str
    confidence: float
    suggested_caption: str
    source_caveats: str = "Visuals depend on source recording settings, compression, weather, and camera perspective."
    used_gemini: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _neutral_factual_report(
    pair: MatchedComparePair,
    game_a: str,
    game_b: str,
    caption_language: str,
) -> ComparisonDifferenceReport:
    """Deterministic factual fallback when Gemini/multimodal AI is unavailable or quota-blocked."""
    cat = pair.category
    cat_title = cat.replace("_", " ").title()

    eng_map = {
        "vehicle_damage": f"{game_a} vs {game_b} — Notice the impact",
        "destruction": f"{game_a} vs {game_b} — Explosion comparison",
        "police_behaviour": f"{game_a} vs {game_b} — Police chase response",
        "water_physics": f"{game_a} vs {game_b} — Compare the water scene",
        "weather_and_lighting": f"{game_a} vs {game_b} — Compare lighting & atmosphere",
        "vehicle_physics": f"{game_a} vs {game_b} — Compare the driving physics",
        "character_animations": f"{game_a} vs {game_b} — Character movement comparison",
        "npc_behaviour": f"{game_a} vs {game_b} — Compare NPC reactions",
        "combat": f"{game_a} vs {game_b} — Combat moment side by side",
    }
    hi_map = {
        "vehicle_damage": f"{game_a} बनाम {game_b} — टक्कर का फ़र्क देखें",
        "destruction": f"{game_a} बनाम {game_b} — धमाके की तुलना",
        "police_behaviour": f"{game_a} बनाम {game_b} — पुलिस चेज़ देखें",
        "water_physics": f"{game_a} बनाम {game_b} — पानी का सीन देखें",
        "weather_and_lighting": f"{game_a} बनाम {game_b} — लाइटिंग की तुलना",
    }
    hinglish_map = {
        "vehicle_damage": f"{game_a} vs {game_b} — Crash impact dekho!",
        "destruction": f"{game_a} vs {game_b} — Explosion scene compare karo",
        "police_behaviour": f"{game_a} vs {game_b} — Police chase ka difference",
        "water_physics": f"{game_a} vs {game_b} — Water reflections dekho",
        "weather_and_lighting": f"{game_a} vs {game_b} — Lighting aur weather dekho",
        "vehicle_physics": f"{game_a} vs {game_b} — Driving feel compare karo",
        "character_animations": f"{game_a} vs {game_b} — Movement animation dekho",
        "npc_behaviour": f"{game_a} vs {game_b} — NPC reaction dekho",
        "combat": f"{game_a} vs {game_b} — Action scene compare karo",
    }

    if caption_language == "hi":
        cap = hi_map.get(cat, f"{game_a} बनाम {game_b} — {cat_title}")
    elif caption_language == "en":
        cap = eng_map.get(cat, f"{game_a} vs {game_b} — {cat_title}")
    else:  # hinglish or auto (default hinglish)
        cap = hinglish_map.get(cat, f"{game_a} vs {game_b} — Same situation, alag games!")

    ev_a = pair.event_a
    ev_b = pair.event_b
    obs_a = (
        f"Captured {cat_title.lower()} activity around {ev_a.anchor_time:.1f}s "
        f"(motion peak {ev_a.motion_peak:.2f}, brightness {ev_a.brightness:.2f})."
    )
    obs_b = (
        f"Captured {cat_title.lower()} activity around {ev_b.anchor_time:.1f}s "
        f"(motion peak {ev_b.motion_peak:.2f}, brightness {ev_b.brightness:.2f})."
    )
    return ComparisonDifferenceReport(
        event_category=cat,
        video_a_timestamps=[pair.start_a, pair.end_a],
        video_b_timestamps=[pair.start_b, pair.end_b],
        observable_details_a=obs_a,
        observable_details_b=obs_b,
        supporting_evidence=f"Neutral local fallback ({pair.match_reason})",
        confidence=pair.confidence,
        suggested_caption=cap,
        used_gemini=False,
    )


def analyze_matched_pair_differences(
    pair: MatchedComparePair,
    game_a: str,
    game_b: str,
    cache_dir: Path,
    caption_language: str = "hinglish",
) -> ComparisonDifferenceReport:
    """
    Use timestamped keyframes + event metadata with Gemini (when configured & permitted)
    to summarize observable differences neutrally, with zero fabrication and safe local fallback.
    """
    global _CMP_QUOTA_UNTIL

    fallback = _neutral_factual_report(pair, game_a, game_b, caption_language)
    api_key = get_gemini_api_key()
    if not api_key or time.time() < _CMP_QUOTA_UNTIL:
        return fallback

    kf_a = [Path(p) for p in pair.event_a.keyframes if Path(p).exists()][:2]
    kf_b = [Path(p) for p in pair.event_b.keyframes if Path(p).exists()][:2]
    if not kf_a or not kf_b:
        return fallback

    cache_sig = hashlib.sha1(
        f"{pair.event_a.event_id}|{pair.event_b.event_id}|{caption_language}|{game_a}|{game_b}".encode()
    ).hexdigest()[:12]
    cache_file = cache_dir / f"cmp_ai_{cache_sig}.json"
    if cache_file.exists():
        try:
            return ComparisonDifferenceReport(**json.loads(cache_file.read_text(encoding="utf-8")))
        except Exception:
            pass

    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        model_name = resolve_supported_gemini_model(client)
        if not model_name:
            return fallback

        lang_instr = (
            "Hindi in Devanagari script"
            if caption_language == "hi"
            else ("concise natural English" if caption_language == "en" else "natural Hinglish in Roman script")
        )
        prompt = (
            f"You are comparing keyframe pairs from '{game_a}' (first images, {pair.start_a:.1f}-{pair.end_a:.1f}s) "
            f"and '{game_b}' (next images, {pair.start_b:.1f}-{pair.end_b:.1f}s). "
            f"Category: {pair.category}. "
            "Report ONLY directly observable visual details (lighting, reflections, motion, camera, scene density). "
            f"NEVER claim '{game_b}' is automatically better without clear visual evidence, and note mods/compression/perspective uncertainty. "
            f"Return STRICT JSON ONLY with keys: event_category, video_a_timestamps, video_b_timestamps, "
            f"observable_details_a, observable_details_b, supporting_evidence, confidence (0.0-1.0), "
            f"suggested_caption (<= 8 words in {lang_instr}), source_caveats."
        )
        contents: List[Any] = [prompt]
        for p in kf_a + kf_b:
            contents.append(types.Part.from_bytes(data=p.read_bytes(), mime_type="image/jpeg"))

        record_job("cloud_requests", "gemini.generate_content")
        resp = client.models.generate_content(model=model_name, contents=contents)
        parsed = _clean_json(getattr(resp, "text", "") or "{}")
        if not isinstance(parsed, dict):
            return fallback

        obs_a = str(parsed.get("observable_details_a") or "").strip()
        obs_b = str(parsed.get("observable_details_b") or "").strip()
        cap = str(parsed.get("suggested_caption") or "").strip()
        if not obs_a or not obs_b or not cap:
            return fallback
        if caption_language in ("hinglish", "auto"):
            cap = to_hinglish(cap)

        report = ComparisonDifferenceReport(
            event_category=str(parsed.get("event_category") or pair.category),
            video_a_timestamps=[pair.start_a, pair.end_a],
            video_b_timestamps=[pair.start_b, pair.end_b],
            observable_details_a=obs_a[:280],
            observable_details_b=obs_b[:280],
            supporting_evidence=str(parsed.get("supporting_evidence") or pair.match_reason)[:240],
            confidence=round(max(0.0, min(1.0, float(parsed.get("confidence", pair.confidence)))), 2),
            suggested_caption=cap[:90],
            source_caveats=str(parsed.get("source_caveats") or fallback.source_caveats)[:240],
            used_gemini=True,
        )
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps(report.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        return report
    except Exception as exc:
        if _is_quota_error(exc):
            _CMP_QUOTA_UNTIL = time.time() + _CMP_QUOTA_COOLDOWN
            logger.warning("Gemini compare quota exceeded; falling back to neutral factual captions.")
        else:
            logger.warning("Gemini compare unavailable (%s); using neutral factual fallback.", type(exc).__name__)
        return fallback


def build_comparison_captions(
    pair: MatchedComparePair,
    report: ComparisonDifferenceReport,
    game_a: str,
    game_b: str,
    caption_language: str = "hinglish",
) -> List[CaptionCue]:
    """Generate clean, readable, timed CaptionCue hooks aligned around the synchronized anchor."""
    dur = float(pair.duration)
    anchor_t = max(1.8, min(dur - 2.0, pair.anchor_offset_a))

    hook_words = report.suggested_caption.split()
    if caption_language == "hi":
        mid_line = "एक जैसा पल · दोनों गेम देखें"
        end_line = "फ़र्क साफ़ दिख रहा है?"
    elif caption_language == "en":
        mid_line = "Same situation. Different games."
        end_line = "Which looks more realistic?"
    else:
        mid_line = "Same situation, alag games!"
        end_line = "Kaun zyada realistic laga?"

    cues: List[CaptionCue] = [
        CaptionCue(start=0.35, end=min(3.4, anchor_t - 0.1), words=hook_words[:8], active_idx=None),
        CaptionCue(start=max(3.5, anchor_t - 0.8), end=min(dur - 2.2, anchor_t + 2.4), words=mid_line.split(), active_idx=None),
    ]
    if dur >= 10.0 and anchor_t + 3.0 < dur - 0.8:
        cues.append(
            CaptionCue(start=round(anchor_t + 2.8, 2), end=round(min(dur - 0.4, anchor_t + 5.8), 2), words=end_line.split(), active_idx=None)
        )
    return [c for c in cues if c.end > c.start + 0.3]
