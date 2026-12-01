"""Clip boundary selection (fixed or Auto 30-50s), sentence snapping, and deduplication."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional, Tuple

from .advanced_editing import AdvancedSettings
from .analyze import HighlightCandidate
from .clip_sequences import select_sequences
from .config import CLIP_MAX_SEC, CLIP_MIN_SEC, CLIP_TARGET_SEC, MIN_GAP_BETWEEN_CLIPS_SEC
from .transcribe import TranscriptionResult, WordTimestamp


@dataclass
class SelectedClip:
    clip_id: str
    start: float
    end: float
    duration: float
    main_event_time: float
    category: str
    score: float
    reason: str
    confidence: float
    title: str
    signals: dict[str, float] = field(default_factory=dict)
    source_spans: tuple[tuple[float, float], ...] = ()

    def to_dict(self) -> Dict:
        record = asdict(self)
        if not self.source_spans:
            record.pop("source_spans")
        return record


def _snap_boundaries(
    desired_start: float,
    desired_end: float,
    event_time: float,
    video_duration: float,
    words: List[WordTimestamp],
    min_dur: float,
    max_dur: float,
    strict_target: Optional[float] = None,
) -> Tuple[float, float]:
    """
    Adjust [desired_start, desired_end] to avoid cutting mid-sentence while
    keeping clip duration inside [min_dur, max_dur] (or close to strict_target).
    """
    effective_min = min(min_dur, video_duration)
    if video_duration <= effective_min:
        return 0.0, round(video_duration, 2)

    start = max(0.0, min(desired_start, video_duration - effective_min))
    end = min(video_duration, max(start + effective_min, min(desired_end, start + max_dur)))

    if words:
        snap_radius = 1.2 if strict_target is not None else 3.5
        best_s = start
        best_s_dist = 999.0
        for idx, w in enumerate(words):
            if abs(w.start - start) <= snap_radius and w.start <= event_time - 4.0:
                is_sentence_start = (
                    idx == 0
                    or words[idx - 1].word.endswith((".", "!", "?", "।"))
                    or (w.start - words[idx - 1].end > 0.35)
                )
                penalty = 0.0 if is_sentence_start else 1.5
                dist = abs(w.start - start) + penalty
                if dist < best_s_dist:
                    best_s_dist = dist
                    best_s = w.start
        start = max(0.0, best_s)

        lo_end = max(start + effective_min, event_time + 2.0)
        hi_end = min(video_duration, start + max_dur)
        if lo_end <= hi_end:
            best_e = min(hi_end, max(lo_end, end))
            best_e_score = 999.0
            for idx, w in enumerate(words):
                if lo_end <= w.end <= hi_end:
                    is_sent_end = w.word.endswith((".", "!", "?", "।")) or (
                        idx + 1 < len(words) and words[idx + 1].start - w.end > 0.35
                    )
                    penalty = 0.0 if is_sent_end else 2.0
                    dist = abs(w.end - end) + penalty
                    if dist < best_e_score:
                        best_e_score = dist
                        best_e = w.end
            end = best_e

    # Enforce requested duration bounds strictly
    dur = end - start
    if dur < effective_min:
        need = effective_min - dur
        add_after = min(need, video_duration - end)
        end += add_after
        need -= add_after
        if need > 0:
            start = max(0.0, start - need)
    elif dur > max_dur:
        end = start + max_dur

    if strict_target is not None and video_duration >= strict_target:
        # Leave headroom for one-frame export rounding at 30 FPS.
        cur_dur = end - start
        if abs(cur_dur - strict_target) > 0.19:
            end = min(video_duration, start + strict_target)
            if end - start < strict_target:
                start = max(0.0, end - strict_target)

    return round(start, 2), round(end, 2)


def _refine_spoken_cut(
    start: float, end: float, event: float, duration: float, words: list[WordTimestamp],
    settings: AdvancedSettings,
) -> tuple[float, float, str]:
    """Shift a contiguous clip to speech evidence while retaining length and event context."""
    if not words or not (settings.word_boundary_cuts or settings.spoken_hooks):
        return start, end, ""
    length = end - start
    radius = 2.0 if settings.spoken_hooks else 0.75

    def splits_word(time: float) -> bool:
        return any(word.start + 0.01 < time < word.end - 0.01 for word in words)

    def safe(new_start: float) -> bool:
        new_end = new_start + length
        return (0 <= new_start <= new_end <= duration + 1e-6
                and new_start <= event - 0.85 and new_end >= event + 1.1
                and not splits_word(new_start) and not splits_word(new_end))

    if settings.spoken_hooks:
        phrases = []
        for index, word in enumerate(words):
            if abs(word.start - start) > radius or not safe(word.start):
                continue
            previous = words[index - 1] if index else None
            if previous and word.start - previous.end < 0.30 and not previous.word.endswith((".", "!", "?", "।")):
                continue
            phrase = [item for item in words[index:index + 8] if item.end <= word.start + 2.0]
            if len(phrase) >= 3 and min(item.confidence for item in phrase) >= 0.55:
                emphasis = any(item.word.rstrip().endswith(("!", "?")) for item in phrase)
                if emphasis:
                    phrases.append(word.start)
        if phrases:
            opening = min(phrases, key=lambda time: abs(time - start))
            return round(opening, 2), round(opening + length, 2), "spoken_hook"

    if settings.word_boundary_cuts and (splits_word(start) or splits_word(end)):
        boundaries = {time for word in words for time in (word.start, word.end, word.start - length, word.end - length)
                      if abs(time - start) <= 0.75}
        openings = [time for time in boundaries if safe(time)]
        if openings:
            opening = min(openings, key=lambda time: (abs(time - start), time))
            return round(opening, 2), round(opening + length, 2), "word_boundary_cut"
    return start, end, ""


def _repeat_visual_event(first: int, second: int, fingerprints: dict[int, bytes]) -> bool:
    def difference(a: bytes, b: bytes) -> float:
        return sum(abs(x - y) for x, y in zip(a, b)) / len(a)

    def centered_difference(a: bytes, b: bytes) -> float:
        ma = sum(a) / len(a)
        mb = sum(b) / len(b)
        return sum(abs((x - ma) - (y - mb)) for x, y in zip(a, b)) / len(a)

    def has_spatial_detail(seq: list[bytes]) -> bool:
        return any((max(frame) - min(frame)) >= 8 for frame in seq)

    base_a = [fingerprints.get(first - 1 + offset) for offset in range(3)]
    if any(frame is None for frame in base_a):
        return False
    a_seq = [frame for frame in base_a if frame is not None]
    if max(difference(a_seq[0], a_seq[1]), difference(a_seq[1], a_seq[2])) < 5:
        return False

    a_detailed = has_spatial_detail(a_seq)
    # Check exact and +-1s shifted second sequences; use mean-centered structural match
    # only when both sequences contain real spatial detail (not flat brightness ramps).
    for shift in (0, -1, 1):
        b_seq_raw = [fingerprints.get(second - 1 + shift + offset) for offset in range(3)]
        if any(frame is None for frame in b_seq_raw):
            continue
        b_seq = [frame for frame in b_seq_raw if frame is not None]
        if max(difference(b_seq[0], b_seq[1]), difference(b_seq[1], b_seq[2])) < 5:
            continue
        if all(difference(x, y) <= 3.0 for x, y in zip(a_seq, b_seq)):
            return True
        if a_detailed and has_spatial_detail(b_seq) and all(centered_difference(x, y) <= 3.5 for x, y in zip(a_seq, b_seq)):
            return True
    return False


def select_clips_with_report(
    candidates: List[HighlightCandidate],
    transcript: TranscriptionResult,
    video_duration: float,
    max_clips: Optional[int] = None,
    target_duration: float = CLIP_TARGET_SEC,
    automatic_duration: bool = True,
    min_score: float = 38.0,
    scene_aware: bool = False,
    clipping_mode: str = "smart_auto",
    visual_fingerprints: Optional[dict[int, bytes]] = None,
    advanced: AdvancedSettings | None = None,
) -> Tuple[List[SelectedClip], str]:
    """
    Pick non-overlapping clips matching requested quantity and duration.
    Returns `(clips, selection_note)` explaining any real source limitations.
    """
    if video_duration < 5.0:
        raise ValueError(f"Source video too short ({video_duration:.1f}s) to clip.")

    all_words: List[WordTimestamp] = [w for seg in transcript.segments for w in seg.words]
    sorted_cands = sorted(candidates, key=lambda c: c.score, reverse=True)
    notes: List[str] = []
    if clipping_mode == "viral_moments":
        def strength(candidate: HighlightCandidate) -> float:
            signals = candidate.signals
            # Spectral flatness can score highly even when the audio is effectively silent.
            audible_hype = signals.get("vocal_hype", 0.0) if signals.get("audio_energy", 0.0) >= 0.05 else 0.0
            return max(
                audible_hype, signals.get("audio_jump", 0.0), signals.get("visual_motion", 0.0),
                signals.get("speech_excitement", 0.0), signals.get("heatmap", 0.0),
            )

        sorted_cands = sorted(
            (candidate for candidate in sorted_cands if strength(candidate) >= 0.2),
            key=strength,
            reverse=True,
        )
        if not sorted_cands:
            return [], "No pronounced audio, motion, speech, or replay signal was found."

    if automatic_duration:
        min_dur, max_dur, tgt_dur, strict_t = CLIP_MIN_SEC, CLIP_MAX_SEC, CLIP_TARGET_SEC, None
    else:
        tgt_dur = max(15.0, min(90.0, float(target_duration)))
        if video_duration < tgt_dur:
            notes.append(
                f"Source video ({video_duration:.1f}s) is shorter than requested {tgt_dur:.0f}s duration; "
                f"clamped clip length to {video_duration:.1f}s."
            )
            min_dur = video_duration
            max_dur = video_duration
            strict_t = None
        else:
            min_dur = max(15.0, tgt_dur - 1.0)
            max_dur = min(90.0, tgt_dur + 1.0)
            strict_t = tgt_dur

    if clipping_mode in ("theme_based", "story_mode"):
        label = "Theme-Based" if clipping_mode == "theme_based" else "Story Mode"
        sequences = select_sequences(
            transcript.segments, sorted_cands, video_duration, clipping_mode,
            min_dur, tgt_dur, max_dur, max_clips or 10,
        )
        if not sequences:
            notes.append(f"{label} found insufficient distinct speech and supporting evidence for the selected duration.")
        elif max_clips and len(sequences) < max_clips:
            notes.append(f"{label} found {len(sequences)} of {max_clips} requested clips.")
        selected = []
        for index, (parts, anchor) in enumerate(sequences, 1):
            spans = tuple((part.start, part.end) for part in parts)
            selected.append(SelectedClip(
                clip_id=f"clip_{index:02d}", start=spans[0][0], end=spans[-1][1],
                duration=round(sum(end - start for start, end in spans), 2),
                main_event_time=anchor.main_event_time if anchor else spans[0][0],
                category=clipping_mode, score=anchor.score if anchor else 0.0,
                confidence=anchor.confidence if anchor else 0.0,
                signals=anchor.signals if anchor else {},
                reason=f"{label} selected {len(spans)} distinct excerpts in source order.",
                title=" ".join(parts[0].text.split()[:6]).strip(".,!?।") or label,
                source_spans=spans,
            ))
        return selected, " ".join(notes)

    pre_sec = tgt_dur * 0.55
    post_sec = tgt_dur * 0.45

    chosen: List[SelectedClip] = []
    auto_cap = 10 if max_clips is None else max_clips
    repeats_skipped = 0

    for cand in sorted_cands:
        if len(chosen) >= 1 and cand.score < min_score:
            continue
        if len(chosen) >= auto_cap:
            break

        raw_start = max(0.0, cand.main_event_time - pre_sec)
        raw_end = min(video_duration, cand.main_event_time + post_sec)
        if raw_end - raw_start < min_dur and video_duration >= min_dur:
            if raw_start == 0.0:
                raw_end = min(video_duration, tgt_dur)
            else:
                raw_start = max(0.0, video_duration - tgt_dur)
                raw_end = video_duration

        s, e = _snap_boundaries(
            raw_start,
            raw_end,
            cand.main_event_time,
            video_duration,
            all_words,
            min_dur=min_dur,
            max_dur=max_dur,
            strict_target=strict_t,
        )

        scene_snap = None
        if scene_aware and cand.scene_cuts:
            length = e - s
            boundaries = (
                (cut, cut + length) for cut in cand.scene_cuts
                if abs(cut - s) <= 0.7 and 0 <= cut <= video_duration - length
                and cut + 2.0 <= cand.main_event_time <= cut + length - 1.5
                and not any(w.start < cut < w.end or w.start < cut + length < w.end for w in all_words)
            )
            scene_snap = min(boundaries, key=lambda boundary: abs(boundary[0] - s), default=None)
            if scene_snap:
                s, e = (round(value, 2) for value in scene_snap)

        speech_edit = ""
        if advanced is not None:
            s, e, speech_edit = _refine_spoken_cut(s, e, cand.main_event_time, video_duration, all_words, advanced)
            if speech_edit:
                scene_snap = None

        overlaps = any(
            not (e + MIN_GAP_BETWEEN_CLIPS_SEC <= existing.start or s - MIN_GAP_BETWEEN_CLIPS_SEC >= existing.end)
            for existing in chosen
        )
        if overlaps:
            continue
        if clipping_mode == "viral_moments" and visual_fingerprints and any(
            _repeat_visual_event(int(cand.main_event_time), int(prior.main_event_time), visual_fingerprints)
            for prior in chosen
        ):
            repeats_skipped += 1
            continue

        clip_words = [w.word for w in all_words if w.end >= s and w.start <= e]
        title = " ".join(clip_words[:6]).strip(".,!?") if clip_words else cand.category.replace("_", " ").title()

        chosen.append(
            SelectedClip(
                clip_id=f"clip_{len(chosen) + 1:02d}",
                start=s,
                end=e,
                duration=round(e - s, 2),
                main_event_time=round(cand.main_event_time, 2),
                category=cand.category,
                score=cand.score,
                reason=cand.reason,
                confidence=cand.confidence,
                title=title or "Highlight Clip",
                signals={
                    **cand.signals,
                    **({"opening_scene_cut": 1.0} if scene_snap else {}),
                    **({speech_edit: 1.0} if speech_edit else {}),
                },
            )
        )

    chosen.sort(key=lambda c: c.start)
    for idx, clip in enumerate(chosen, start=1):
        clip.clip_id = f"clip_{idx:02d}"

    if repeats_skipped:
        notes.append(f"Skipped {repeats_skipped} repeated visual moments.")

    if max_clips is not None and len(chosen) < max_clips:
        notes.append(
            f"Generated {len(chosen)} of {max_clips} requested clips: source length ({video_duration:.0f}s) "
            f"and non-overlapping highlight spacing supported {len(chosen)} distinct worthwhile moments."
        )

    return chosen, " ".join(notes)


def select_clips(
    candidates: List[HighlightCandidate],
    transcript: TranscriptionResult,
    video_duration: float,
    max_clips: Optional[int] = None,
    min_score: float = 40.0,
) -> List[SelectedClip]:
    """Backward-compatible wrapper returning only the selected clips list."""
    clips, _ = select_clips_with_report(
        candidates=candidates,
        transcript=transcript,
        video_duration=video_duration,
        max_clips=max_clips,
        target_duration=CLIP_TARGET_SEC,
        automatic_duration=True,
        min_score=min_score,
    )
    return clips
