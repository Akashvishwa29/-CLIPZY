"""AI context understanding and English/Hinglish meme search query planner."""
from __future__ import annotations

import json
import logging
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import cv2
import numpy as np

from .clips import SelectedClip
from .editing_job import record_job
from .config import get_gemini_api_key
from .framing import LayoutInfo
from .gemini_assist import resolve_supported_gemini_model
from .transcribe import TranscriptionResult

logger = logging.getLogger("clipper.meme_context")


@dataclass
class MemeMomentContext:
    clip_time: float
    emotion: str
    queries: List[str] = field(default_factory=list)
    recommended_technique: str = "gif_overlay"  # cutaway | pip | gif_overlay | png_overlay | text_meme | freeze_frame | screen_shake
    confidence: float = 0.7
    reason: str = ""
    dialogue_active: bool = False


# Rules mapping transcript/gameplay cues -> emotion + English/Hinglish search queries
_CONTEXT_PATTERNS: List[tuple[str, str, List[str], str]] = [
    (r"\b(police|cops|siren|chase|arrest|busted|chasing)\b", "panic", ["panic reaction", "run away", "police chase", "scared"], "pip"),
    (r"\b(crash\w*|smash\w*|hit|boom|explod\w*|wreck\w*|collid\w*)\b", "crash", ["car crash", "funny crash reaction", "explosion boom", "impact"], "cutaway"),
    (r"\b(fail\w*|rip|dead|died|wasted|missed|fell|lost|disaster|oof)\b", "fail", ["disappointed reaction", "mission failed", "epic fail", "facepalm"], "cutaway"),
    (r"\b(stunt|cleared|1000 iq|clutch|insane|unbelievable|crazy|headshot|godlike)\b", "stunt", ["mind blown", "insane reaction", "clutch victory", "celebration"], "gif_overlay"),
    (r"\b(haha|lol|lmao|funny|joke|comedy|laugh\w*|mast)\b", "funny", ["laughing reaction", "lmao funny", "arey bhai", "hahaha"], "gif_overlay"),
    (r"\b(roast\w*|savage|destroyed|ratio|emotional damage|no mercy)\b", "savage", ["savage reaction", "deal with it", "emotional damage", "burn"], "pip"),
    (r"\b(what|wait|omg|whoa|no way|unexpected|kya|arey|bhai)\b", "shocked", ["shocked reaction", "wait what", "bhai kya scene hai", "surprised"], "freeze_frame"),
    (r"\b(confus\w*|huh|weird|how|why|kahan|samajh)\b", "confused", ["confused reaction", "huh meme", "thinking", "what"], "png_overlay"),
    (r"\b(awkward|silence|cringe|oops|uh oh)\b", "awkward", ["awkward silence", "cringe reaction", "oops"], "text_meme"),
    (r"\b(win|won|victory|gg|champion|jeet)\b", "celebration", ["victory reaction", "celebration dance", "gg clutch"], "gif_overlay"),
]


def _extract_keyframe_bytes(video_path: Path, abs_time: float) -> Optional[bytes]:
    try:
        res = subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", f"{max(0.0, abs_time):.2f}", "-i", str(video_path), "-frames:v", "1", "-vf", "scale=480:-2", "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
            capture_output=True,
            timeout=15,
        )
        if res.returncode == 0 and res.stdout:
            return res.stdout
    except Exception:
        pass
    return None


def _detect_facecam_smile_or_motion(video_path: Path, abs_time: float, layout_info: LayoutInfo) -> bool:
    """Check whether the streamer facecam shows a smile/intense reaction near abs_time."""
    if layout_info.layout != "split_cam" or not layout_info.face_box:
        return False
    jpg = _extract_keyframe_bytes(video_path, abs_time)
    if not jpg:
        return False
    arr = np.frombuffer(jpg, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
    if img is None:
        return False
    try:
        cascade_cls = getattr(cv2, "CascadeClassifier", None)
        hc_dir = getattr(getattr(cv2, "data", None), "haarcascades", "")
        if cascade_cls is None or not hc_dir:
            return False
        smile_cas = cascade_cls(str(Path(hc_dir) / "haarcascade_smile.xml"))
        smiles = smile_cas.detectMultiScale(img, scaleFactor=1.4, minNeighbors=12, minSize=(24, 24))
        return len(smiles) > 0
    except Exception:
        return False


def _gemini_expand_queries(
    clip_text: str,
    category: str,
    keyframe_jpg: Optional[bytes],
    meme_style: str,
) -> Optional[Dict[str, Any]]:
    api_key = get_gemini_api_key()
    if not api_key:
        return None
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        model_name = resolve_supported_gemini_model(client)
        if not model_name:
            return None

        prompt = (
            "Given this gaming/stream clip transcript and event category, suggest the best meme emotion, "
            "3 short search queries (include Hinglish if the speech has Hindi/Hinglish), and editing technique "
            "(one of: cutaway, pip, gif_overlay, png_overlay, text_meme, freeze_frame, screen_shake). "
            f"Meme style preference: {meme_style}. Event category: {category}. Transcript: {clip_text[:450]}\n"
            'Return ONLY JSON: {"emotion": str, "queries": [str], "technique": str, "reason": str}'
        )
        contents: Any = prompt
        if keyframe_jpg:
            contents = [prompt, types.Part.from_bytes(data=keyframe_jpg, mime_type="image/jpeg")]
        record_job("cloud_requests", "gemini.generate_content")
        resp = client.models.generate_content(model=model_name, contents=contents)
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", (getattr(resp, "text", "") or "").strip())
        data = json.loads(raw)
        if isinstance(data, dict) and isinstance(data.get("queries"), list):
            return data
    except Exception as exc:
        logger.debug("Gemini meme query expansion fallback (%s)", type(exc).__name__)
    return None


def analyze_meme_moments(
    clip: SelectedClip,
    transcript: TranscriptionResult,
    source_video: Path,
    local_event_time: float,
    layout_info: LayoutInfo,
    meme_intensity: str = "medium",
    meme_style: str = "auto",
    meme_format: str = "auto",
    strict_context: bool = False,
    analysis_start: Optional[float] = None,
) -> List[MemeMomentContext]:
    """
    Identify 0-3 well-timed comedic/reaction moments inside the clip and generate
    contextual search queries + recommended editing techniques.
    """
    if meme_intensity == "off":
        return []

    max_moments = {"low": 1, "medium": 2, "high": 3}.get(meme_intensity, 2)

    clip_words = [
        w
        for seg in transcript.segments
        for w in seg.words
        if w.end >= clip.start and w.start <= clip.end
    ]
    full_clip_text = " ".join(w.word for w in clip_words) or " ".join(
        s.text for s in transcript.segments if s.end >= clip.start and s.start <= clip.end
    )

    def _speech_at(rel_t: float) -> bool:
        abs_t = clip.start + rel_t
        return any((w.start - 0.12) <= abs_t <= (w.end + 0.12) for w in clip_words)

    def _window_text(rel_t: float, radius: float = 4.5) -> str:
        t0 = clip.start + rel_t - radius
        t1 = clip.start + rel_t + radius
        txt = " ".join(w.word for w in clip_words if w.end >= t0 and w.start <= t1)
        if strict_context:
            return txt or " ".join(s.text for s in transcript.segments if not s.words and s.end >= t0 and s.start <= t1)
        return txt or full_clip_text

    # Anchor primary moment near main event, and add spaced secondary moments for medium/high
    dur = clip.duration
    primary_t = round(max(1.2, min(dur - 2.5, local_event_time)), 2)
    candidate_times = [primary_t]
    if max_moments >= 2 and dur >= 20.0:
        # Look for a strong secondary speech/punctuation hook earlier or later
        sec_t = round(min(dur - 2.8, primary_t + 8.5), 2) if primary_t + 10.5 < dur else round(max(2.0, primary_t - 9.0), 2)
        if abs(sec_t - primary_t) >= 6.5:
            candidate_times.append(sec_t)
    if max_moments >= 3 and dur >= 28.0:
        ter_t = round(max(2.0, min(dur - 2.8, 3.0 if abs(3.0 - primary_t) >= 7.0 else dur - 5.0)), 2)
        if all(abs(ter_t - t) >= 6.0 for t in candidate_times):
            candidate_times.append(ter_t)

    moments: List[MemeMomentContext] = []
    for idx, rel_t in enumerate(candidate_times):
        win_txt = _window_text(rel_t)
        low = win_txt.lower()

        emotion = "reaction"
        queries: List[str] = []
        tech = "gif_overlay"
        reason = clip.reason
        contextual = False

        # Style override guidance
        if meme_style in ("funny", "shock", "fail", "savage", "hinglish", "gaming"):
            style_map = {
                "funny": ("funny", ["laughing reaction", "lmao funny", "comedy"], "gif_overlay"),
                "shock": ("shocked", ["shocked reaction", "wait what", "mind blown"], "freeze_frame"),
                "fail": ("fail", ["disappointed reaction", "mission failed", "epic fail"], "cutaway"),
                "savage": ("savage", ["savage reaction", "deal with it", "emotional damage"], "pip"),
                "hinglish": ("hinglish", ["arey bhai", "bhai kya scene hai", "indian funny"], "gif_overlay"),
                "gaming": ("stunt", ["insane clutch", "crash boom", "mind blown"], "cutaway"),
            }
            emotion, queries, tech = style_map[meme_style]

        # Match specific transcript/event evidence
        for pat, emo, q_list, rec_t in _CONTEXT_PATTERNS:
            if re.search(pat, low):
                emotion = emo
                queries = list(dict.fromkeys(q_list + queries))
                tech = rec_t
                reason = f"{emo} cue in speech/event"
                contextual = True
                break

        if not queries:
            if clip.category == "impact_or_action":
                emotion, queries, tech = "crash", ["car crash", "explosion boom", "shocked reaction"], "cutaway"
            elif clip.category == "streamer_reaction":
                emotion, queries, tech = "funny", ["laughing reaction", "shocked reaction", "wait what"], "gif_overlay"
            else:
                emotion, queries, tech = "reaction", ["shocked reaction", "mind blown", "laughing reaction"], "gif_overlay"

        # Check facial expression on primary moment
        sample_start = clip.start if analysis_start is None else analysis_start
        if idx == 0 and _detect_facecam_smile_or_motion(source_video, sample_start + rel_t, layout_info):
            if "laughing reaction" not in queries:
                queries.insert(0, "laughing reaction")
            reason = f"{reason}; streamer reaction detected"
            contextual = True

        if strict_context and not contextual:
            if idx != 0 or clip.category not in ("impact_or_action", "streamer_reaction") or clip.confidence < 0.58:
                continue

        # Optional Gemini refinement on primary moment only (fast + quota safe)
        if idx == 0 and get_gemini_api_key():
            kf = _extract_keyframe_bytes(source_video, sample_start + rel_t)
            gem = _gemini_expand_queries(win_txt, clip.category, kf, meme_style)
            if gem:
                emotion = str(gem.get("emotion") or emotion)
                queries = [str(q) for q in gem.get("queries", []) if q][:4] or queries
                g_tech = str(gem.get("technique") or "")
                if g_tech in ("cutaway", "pip", "gif_overlay", "png_overlay", "text_meme", "freeze_frame", "screen_shake"):
                    tech = g_tech
                reason = str(gem.get("reason") or reason)

        # Respect explicit user meme_format choice
        if meme_format == "cutaway":
            tech = "cutaway"
        elif meme_format == "video":
            tech = "pip" if idx > 0 else "cutaway"
        elif meme_format == "gif":
            tech = "gif_overlay"
        elif meme_format == "overlay":
            tech = "png_overlay" if idx % 2 else "text_meme"

        # Secondary moments prefer lightweight overlays/PiP rather than multiple full cutaways
        if idx > 0 and tech in ("cutaway", "freeze_frame"):
            tech = "gif_overlay" if meme_format == "auto" else tech

        moments.append(
            MemeMomentContext(
                clip_time=rel_t,
                emotion=emotion,
                queries=queries[:4],
                recommended_technique=tech,
                confidence=clip.confidence,
                reason=reason,
                dialogue_active=_speech_at(rel_t),
            )
        )
    return moments
