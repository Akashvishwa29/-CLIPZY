"""Optional Google Gemini API integration with runtime model verification and safe local fallback."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .analyze import HighlightCandidate
from .editing_job import record_job
from .config import get_gemini_api_key
from .transcribe import TranscriptionResult

logger = logging.getLogger("clipper.gemini")

_QUOTA_BLOCKED_UNTIL: float = 0.0
_QUOTA_COOLDOWN_SEC = 600.0


def _clean_json(text: str) -> Any:
    s = (text or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    return json.loads(s.strip())


def resolve_supported_gemini_model(client: Any) -> Optional[str]:
    """Verify available Gemini models at runtime via client.models.list()."""
    try:
        available: List[str] = []
        record_job("cloud_requests", "gemini.list_models")
        for m in client.models.list():
            name = str(getattr(m, "name", "") or "")
            methods = getattr(m, "supported_actions", None) or getattr(m, "supported_generation_methods", None) or []
            short = name.replace("models/", "")
            if "gemini" not in short.lower():
                continue
            if methods and not any("generateContent" in str(a) for a in methods):
                continue
            available.append(short)

        if not available:
            return None

        # Prefer fast, low-cost flash models when available
        for pref in ("gemini-2.5-flash-lite", "gemini-2.5-flash", "gemini-2.0-flash", "gemini-flash-lite-latest", "gemini-flash-latest"):
            for cand in available:
                if cand == pref or cand.startswith(pref):
                    return cand
        return available[0]
    except Exception as exc:
        logger.warning("Could not list Gemini models at runtime: %s", exc)
        return None


def _is_quota_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "429" in msg or "quota" in msg or "resource_exhausted" in msg


def evaluate_candidates_with_gemini(
    candidates: List[HighlightCandidate],
    transcript: TranscriptionResult,
    cache_dir: Path,
    max_candidates: int = 8,
) -> Optional[Dict[int, Dict[str, Any]]]:
    """
    Optionally evaluate top candidate transcripts using Gemini.
    Returns {candidate_idx: {score, category, reason, meme_hint}} or None when unavailable.
    Never exposes API keys, caches responses locally, and falls back silently on errors/quota.
    """
    global _QUOTA_BLOCKED_UNTIL

    api_key = get_gemini_api_key()
    if not api_key or not candidates:
        return None
    if time.time() < _QUOTA_BLOCKED_UNTIL:
        logger.info("Gemini skipped due to recent quota cooldown; using local scoring.")
        return None

    top = candidates[:max_candidates]
    payload_items = []
    for idx, c in enumerate(top):
        seg_txt = " ".join(
            s.text for s in transcript.segments if s.end >= c.start and s.start <= c.end
        ).strip()
        payload_items.append(
            {
                "id": idx,
                "start": c.start,
                "end": c.end,
                "local_score": c.score,
                "local_category": c.category,
                "signals": c.signals,
                "transcript": seg_txt[:600],
            }
        )

    cache_key = hashlib.sha1(json.dumps(payload_items, sort_keys=True).encode("utf-8")).hexdigest()[:12]
    cache_file = cache_dir / f"gemini_eval_{cache_key}.json"
    if cache_file.exists():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            return {int(k): v for k, v in cached.items()}
        except Exception:
            pass

    try:
        from google import genai

        client = genai.Client(api_key=api_key)
        model_name = resolve_supported_gemini_model(client)
        if not model_name:
            logger.warning("No generateContent Gemini model found at runtime; falling back to local scoring.")
            return None

        prompt = (
            "Evaluate these gaming highlight candidates for 30-50s vertical clips. "
            "Return ONLY a JSON array of objects: "
            '[{"id": int, "score": float (0-100), "category": str, "reason": str, "meme_hint": str}]. '
            "Only classify events supported by the transcript and signals.\n\n"
            + json.dumps(payload_items, ensure_ascii=False)
        )
        record_job("cloud_requests", "gemini.generate_content")
        resp = client.models.generate_content(model=model_name, contents=prompt)
        parsed = _clean_json(getattr(resp, "text", "") or "[]")
        if not isinstance(parsed, list):
            return None

        out: Dict[int, Dict[str, Any]] = {}
        for item in parsed:
            if isinstance(item, dict) and str(item.get("id", "")).isdigit():
                cid = int(item["id"])
                out[cid] = {
                    "score": float(max(0.0, min(100.0, float(item.get("score", 50.0))))),
                    "category": str(item.get("category") or ""),
                    "reason": str(item.get("reason") or ""),
                    "meme_hint": str(item.get("meme_hint") or ""),
                }

        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
        logger.info("Gemini (%s) evaluated %d candidates.", model_name, len(out))
        return out
    except Exception as exc:
        if _is_quota_error(exc):
            _QUOTA_BLOCKED_UNTIL = time.time() + _QUOTA_COOLDOWN_SEC
            logger.warning("Gemini quota exceeded; falling back to local scoring for 10m.")
        else:
            logger.warning("Gemini evaluation unavailable (%s); falling back to local scoring.", type(exc).__name__)
        return None
