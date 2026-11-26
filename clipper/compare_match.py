"""Intelligent cross-video semantic matcher, anchor synchronizer, and quantity/duration planner."""
from __future__ import annotations

import logging
import math
import re
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Tuple

from .compare_analyze import CompareEvent

logger = logging.getLogger("clipper.compare_match")

# Calibrated minimum confidence threshold (never weakened just to inflate count)
CALIBRATED_MATCH_THRESHOLD = 0.58

_COMPATIBLE_GROUPS: List[set[str]] = [
    {"vehicle_damage", "destruction"},
    {"vehicle_physics", "vehicle_damage"},
    {"water_physics", "weather_and_lighting", "environment"},
    {"character_animations", "npc_behaviour"},
    {"environment", "graphics_and_realism", "small_gameplay_details"},
]


@dataclass
class MatchedComparePair:
    clip_id: str
    category: str
    score: float
    confidence: float
    event_a: CompareEvent
    event_b: CompareEvent
    start_a: float
    end_a: float
    start_b: float
    end_b: float
    duration: float
    anchor_offset_a: float  # event anchor offset inside rendered clip from Video A
    anchor_offset_b: float  # event anchor offset inside rendered clip from Video B
    sync_delta_sec: float
    match_reason: str
    observable_diff_summary: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "clip_id": self.clip_id,
            "category": self.category,
            "score": self.score,
            "confidence": self.confidence,
            "event_a_id": self.event_a.event_id,
            "event_b_id": self.event_b.event_id,
            "anchor_a_source": self.event_a.anchor_time,
            "anchor_b_source": self.event_b.anchor_time,
            "start_a": self.start_a,
            "end_a": self.end_a,
            "start_b": self.start_b,
            "end_b": self.end_b,
            "duration": self.duration,
            "anchor_offset_a": self.anchor_offset_a,
            "anchor_offset_b": self.anchor_offset_b,
            "sync_delta_sec": self.sync_delta_sec,
            "match_reason": self.match_reason,
            "observable_diff_summary": self.observable_diff_summary,
        }


def _cosine_sim(a: List[float], b: List[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    num = sum(x * y for x, y in zip(a, b))
    da = math.sqrt(sum(x * x for x in a))
    db = math.sqrt(sum(y * y for y in b))
    if da < 1e-9 or db < 1e-9:
        return 0.0
    return max(0.0, min(1.0, num / (da * db)))


def _are_categories_compatible(cat_a: str, cat_b: str) -> float:
    if cat_a == cat_b:
        return 1.0
    for grp in _COMPATIBLE_GROUPS:
        if cat_a in grp and cat_b in grp:
            return 0.65
    return 0.0


def score_event_pair(
    ev_a: CompareEvent,
    ev_b: CompareEvent,
    requested_category: str = "auto",
) -> Tuple[float, str]:
    """
    Compute calibrated semantic compatibility score in [0.0, 1.0].
    Intentionally ignores absolute source timestamps so matching is purely semantic/event-based.
    """
    cat_sim = _are_categories_compatible(ev_a.category, ev_b.category)

    # Anchor dynamics check (abrupt spike should match abrupt spike; calm swimming shouldn't match explosion)
    if ev_a.anchor_kind == ev_b.anchor_kind:
        anchor_sim = 1.0
    else:
        anchor_sim = 0.2

    # Tag & transcript token overlap
    tok_a = set(ev_a.tags) | set(re.findall(r"[a-z0-9']+", ev_a.transcript.lower()))
    tok_b = set(ev_b.tags) | set(re.findall(r"[a-z0-9']+", ev_b.transcript.lower()))
    stop = {"the", "a", "an", "is", "are", "was", "to", "in", "on", "of", "and", "or", "we", "you", "it", "this", "that"}
    tok_a -= stop
    tok_b -= stop
    if tok_a and tok_b:
        union = len(tok_a | tok_b)
        text_sim = len(tok_a & tok_b) / max(1, union)
        # Boost slightly when strong exact keywords overlap (>= 2 shared domain terms)
        if len(tok_a & tok_b) >= 2:
            text_sim = min(1.0, text_sim + 0.25)
    elif cat_sim >= 1.0 and anchor_sim >= 1.0:
        text_sim = 0.45  # silent video fallback uses motion + visual + category signals cleanly
    else:
        text_sim = 0.0

    # Motion + audio physical signature similarity
    m_diff = abs(ev_a.motion_mean - ev_b.motion_mean) + 0.5 * abs(ev_a.motion_peak - ev_b.motion_peak)
    motion_sim = max(0.0, min(1.0, 1.0 - m_diff))
    audio_sim = max(0.0, min(1.0, 1.0 - 0.7 * abs(ev_a.audio_jump - ev_b.audio_jump)))

    # Visual / environmental descriptor similarity
    vis_hist_sim = _cosine_sim(ev_a.visual_signature, ev_b.visual_signature)
    env_diff = (
        abs(ev_a.water_share - ev_b.water_share) * 1.4
        + abs(ev_a.fire_share - ev_b.fire_share) * 1.6
        + abs(ev_a.brightness - ev_b.brightness) * 0.6
        + abs(ev_a.edge_density - ev_b.edge_density) * 0.8
    )
    env_sim = max(0.0, min(1.0, 1.0 - env_diff))
    visual_sim = 0.50 * vis_hist_sim + 0.50 * env_sim

    # Hard rejection penalty when category + dynamics completely mismatch
    if cat_sim == 0.0 and text_sim < 0.2:
        penalty = 0.35
    elif ev_a.anchor_kind != ev_b.anchor_kind and cat_sim < 1.0:
        penalty = 0.25
    else:
        penalty = 0.0

    raw_conf = (
        0.34 * cat_sim
        + 0.22 * anchor_sim
        + 0.16 * (0.65 * motion_sim + 0.35 * audio_sim)
        + 0.16 * visual_sim
        + 0.12 * text_sim
        - penalty
    )

    if requested_category != "auto":
        # User asked for a specific comparison category
        req_match = max(
            _are_categories_compatible(ev_a.category, requested_category),
            _are_categories_compatible(ev_b.category, requested_category),
        )
        if req_match < 0.6:
            raw_conf *= 0.45

    conf = round(max(0.0, min(1.0, raw_conf)), 3)

    parts = [f"category={ev_a.category} vs {ev_b.category} ({cat_sim:.2f})"]
    parts.append(f"sync_type={ev_a.anchor_kind}/{ev_b.anchor_kind}")
    if tok_a & tok_b:
        parts.append(f"shared_cues={','.join(sorted(tok_a & tok_b)[:4])}")
    parts.append(f"motion_sim={motion_sim:.2f}, visual_sim={visual_sim:.2f}")
    return conf, "; ".join(parts)


def compute_synchronized_window(
    anchor_a: float,
    anchor_b: float,
    dur_a: float,
    dur_b: float,
    target_duration: float,
    anchor_kind: str = "abrupt",
) -> Optional[Tuple[float, float, float, float, float, float]]:
    """
    Compute `[start_a, end_a]` and `[start_b, end_b]` of exact duration `T` without padding/repetition,
    aligning `anchor_a` and `anchor_b` to the SAME relative offset inside the output clip.
    Returns `(start_a, end_a, start_b, end_b, anchor_offset_a, anchor_offset_b)` or `None` if infeasible.
    """
    T = float(target_duration)
    if dur_a < T or dur_b < T:
        return None

    max_pre = min(anchor_a, anchor_b)
    max_post = min(dur_a - anchor_a, dur_b - anchor_b)
    if max_pre + max_post < T - 1e-6:
        return None

    # Preferred anchor offset inside comparison clip: 45% for abrupt spikes (buildup + aftermath), 50% for gradual
    pref_pre = T * (0.45 if anchor_kind == "abrupt" else 0.50)
    pre = min(max_pre, max(T - max_post, pref_pre))
    pre = max(0.0, min(T, pre))

    start_a = round(anchor_a - pre, 3)
    end_a = round(start_a + T, 3)
    start_b = round(anchor_b - pre, 3)
    end_b = round(start_b + T, 3)

    if start_a < -0.01 or end_a > dur_a + 0.01 or start_b < -0.01 or end_b > dur_b + 0.01:
        return None

    start_a = max(0.0, start_a)
    start_b = max(0.0, start_b)
    end_a = min(dur_a, start_a + T)
    end_b = min(dur_b, start_b + T)
    off_a = round(anchor_a - start_a, 3)
    off_b = round(anchor_b - start_b, 3)
    return start_a, end_a, start_b, end_b, off_a, off_b


def match_comparison_pairs(
    events_a: List[CompareEvent],
    events_b: List[CompareEvent],
    dur_a: float,
    dur_b: float,
    max_clips: Optional[int] = 5,
    target_duration: float = 40.0,
    automatic_duration: bool = False,
    category_filter: str = "auto",
    threshold: float = CALIBRATED_MATCH_THRESHOLD,
) -> Tuple[List[MatchedComparePair], str]:
    """
    Match comparable events across Video A & Video B, enforce quantity/duration rules,
    prevent duplicates/overlaps, and return `(selected_pairs, selection_note)`.
    """
    notes: List[str] = []
    if automatic_duration:
        base_dur = max(30.0, min(50.0, min(40.0, dur_a, dur_b)))
        candidate_durs = [base_dur, 35.0, 30.0]
    else:
        fixed_dur = max(15.0, min(90.0, float(target_duration)))
        if dur_a < fixed_dur or dur_b < fixed_dur:
            notes.append(
                f"Requested {fixed_dur:.0f}s duration exceeds available source length "
                f"(Video A: {dur_a:.1f}s, Video B: {dur_b:.1f}s); cannot extract fixed {fixed_dur:.0f}s comparisons without repetition."
            )
            return [], " ".join(notes)
        candidate_durs = [fixed_dur]

    scored_candidates: List[Tuple[float, CompareEvent, CompareEvent, str]] = []
    for ev_a in events_a:
        for ev_b in events_b:
            conf, reason = score_event_pair(ev_a, ev_b, requested_category=category_filter)
            if conf >= threshold:
                scored_candidates.append((conf, ev_a, ev_b, reason))

    scored_candidates.sort(key=lambda item: item[0], reverse=True)

    auto_cap = 10 if max_clips is None else max(1, min(30, int(max_clips)))
    selected: List[MatchedComparePair] = []
    skipped_duration = 0
    min_gap = 4.0

    for conf, ev_a, ev_b, reason in scored_candidates:
        if len(selected) >= auto_cap:
            break

        # Never reuse the same event or heavily overlapping window in either video
        win_bounds = None
        chosen_dur = candidate_durs[0]
        for try_dur in candidate_durs:
            wb = compute_synchronized_window(
                ev_a.anchor_time, ev_b.anchor_time, dur_a, dur_b, try_dur, anchor_kind=ev_a.anchor_kind
            )
            if wb is not None:
                win_bounds = wb
                chosen_dur = try_dur
                break
        if win_bounds is None:
            skipped_duration += 1
            continue

        sa, ea, sb, eb, off_a, off_b = win_bounds
        overlap_a = any(not (ea + min_gap <= p.start_a or sa - min_gap >= p.end_a) for p in selected)
        overlap_b = any(not (eb + min_gap <= p.start_b or sb - min_gap >= p.end_b) for p in selected)
        if overlap_a or overlap_b:
            continue

        pair_cat = ev_a.category if category_filter == "auto" else (
            category_filter if ev_a.category == category_filter or ev_b.category == category_filter else ev_a.category
        )
        selected.append(
            MatchedComparePair(
                clip_id=f"cmp_{len(selected) + 1:02d}",
                category=pair_cat,
                score=round(conf * 100.0, 1),
                confidence=conf,
                event_a=ev_a,
                event_b=ev_b,
                start_a=sa,
                end_a=ea,
                start_b=sb,
                end_b=eb,
                duration=round(chosen_dur, 2),
                anchor_offset_a=off_a,
                anchor_offset_b=off_b,
                sync_delta_sec=round(abs(off_a - off_b), 3),
                match_reason=reason,
            )
        )

    selected.sort(key=lambda p: p.start_a)
    for idx, p in enumerate(selected, start=1):
        p.clip_id = f"cmp_{idx:02d}"

    if not selected:
        notes.append(
            "No sufficiently confident comparable gameplay moments met the calibrated matching threshold across Video A and Video B."
        )
    elif max_clips is not None and len(selected) < max_clips:
        notes.append(
            f"Generated {len(selected)} of {max_clips} requested comparison clips: "
            f"source length and non-overlapping comparable event availability supported {len(selected)} distinct match(es)."
        )
    elif skipped_duration > 0 and len(selected) < auto_cap:
        notes.append(
            f"Skipped {skipped_duration} candidate(s) where requested {candidate_durs[0]:.0f}s window could not fit around synced anchors without padding."
        )

    return selected, " ".join(notes)
