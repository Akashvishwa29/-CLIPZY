"""Intelligent video editing planner: zooms, shakes, multi-source memes, SFX, and cutaway timeline sync."""
from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Tuple

from .assets_gen import ensure_sfx_assets
from .captions import CaptionCue
from .clips import SelectedClip
from .edl import MemeOverlayEvent, SfxEvent, ShakeEvent, ZoomEvent
from .framing import LayoutInfo
from .meme_context import analyze_meme_moments
from .meme_history import MemeHistoryStore
from .meme_ranker import select_best_meme_for_moment
from .transcribe import TranscriptionResult


def plan_zoom_events(
    clip: SelectedClip,
    editing_style: str = "auto",
    enable_zooms: bool = True,
) -> List[ZoomEvent]:
    """Create subtle, event-synchronized zooms tailored to `editing_style`."""
    if not enable_zooms:
        return []

    dur = clip.duration
    ev_t = max(1.5, min(dur - 2.0, clip.main_event_time - clip.start))
    events: List[ZoomEvent] = []

    if editing_style == "clean":
        if dur >= 10.0:
            events.append(ZoomEvent(start=max(0.0, round(ev_t - 0.5, 2)), end=min(dur, round(ev_t + 2.0, 2)), peak_scale=1.06, kind="punch_in"))
        return events

    if editing_style == "cinematic":
        events.append(ZoomEvent(start=0.0, end=min(dur, 4.0), peak_scale=1.08, kind="hook_zoom"))
        z_start = max(0.0, round(ev_t - 0.8, 2))
        z_end = min(dur, round(ev_t + 2.8, 2))
        if z_end - z_start >= 1.0:
            events.append(ZoomEvent(start=z_start, end=z_end, peak_scale=1.11, kind="punch_in"))
        return events

    if dur >= 10.0 and ev_t > 3.5:
        events.append(ZoomEvent(start=0.0, end=2.2, peak_scale=1.08, kind="hook_zoom"))

    z_start = max(0.0, round(ev_t - 0.25, 2))
    z_end = min(dur, round(ev_t + 2.0, 2))
    if z_end - z_start >= 0.8:
        if editing_style == "gaming" or clip.category in ("impact_or_action", "visual_action"):
            events.append(ZoomEvent(start=z_start, end=z_end, peak_scale=1.20, kind="impact_zoom"))
        else:
            events.append(ZoomEvent(start=z_start, end=z_end, peak_scale=1.16, kind="punch_in"))
    return events


def plan_shake_events(
    clip: SelectedClip,
    editing_style: str = "auto",
    enable_zooms: bool = True,
) -> List[ShakeEvent]:
    """Add subtle screen-shake on high-impact moments."""
    if not enable_zooms or editing_style in ("clean", "cinematic"):
        return []
    if clip.category not in ("impact_or_action", "visual_action"):
        return []
    ev_t = max(0.5, min(clip.duration - 1.0, clip.main_event_time - clip.start))
    return [ShakeEvent(start=round(ev_t, 2), end=round(min(clip.duration, ev_t + 0.42), 2), intensity=8)]


def build_zoom_scale_expression(zoom_events: List[ZoomEvent]) -> Optional[str]:
    """Build a smooth FFmpeg `t` expression evaluating >= 1.0 across the clip."""
    if not zoom_events:
        return None
    terms: List[str] = []
    for z in zoom_events:
        amp = round(z.peak_scale - 1.0, 3)
        dur = max(0.4, z.end - z.start)
        if z.kind == "hook_zoom":
            terms.append(f"if(between(t,{z.start:.2f},{z.end:.2f}),{amp:.3f}*(1-(t-{z.start:.2f})/{dur:.2f}),0)")
        else:
            t1 = z.start + dur * 0.20
            t2 = z.start + dur * 0.60
            up_d = max(0.08, t1 - z.start)
            dn_d = max(0.15, z.end - t2)
            expr = (
                f"if(between(t,{z.start:.2f},{t1:.2f}),{amp:.3f}*((t-{z.start:.2f})/{up_d:.2f}),"
                f"if(between(t,{t1:.2f},{t2:.2f}),{amp:.3f},"
                f"if(between(t,{t2:.2f},{z.end:.2f}),{amp:.3f}*(1-(t-{t2:.2f})/{dn_d:.2f}),0)))"
            )
            terms.append(expr)
    return "1+" + "+".join(terms)


def _emotion_to_sfx(emotion: str) -> str:
    return {
        "crash": "impact",
        "panic": "surprise",
        "fail": "fail",
        "stunt": "celebration",
        "celebration": "celebration",
        "funny": "funny",
        "hinglish": "funny",
        "savage": "surprise",
        "shocked": "record_scratch",
        "confused": "surprise",
        "awkward": "record_scratch",
    }.get(emotion, "surprise")


def plan_memes_and_sfx(
    clip: SelectedClip,
    transcript: TranscriptionResult,
    layout_info: LayoutInfo,
    out_width: int,
    out_height: int,
    zoom_events: List[ZoomEvent],
    editing_style: str = "auto",
    enable_memes: bool = True,
    enable_sound_effects: bool = True,
    source_video: Optional[Path] = None,
    meme_source: str = "auto",
    meme_intensity: str = "medium",
    meme_format: str = "auto",
    meme_style: str = "auto",
    history: Optional[MemeHistoryStore] = None,
    max_memes: Optional[int] = None,
    max_sfx: Optional[int] = None,
    analysis_start: Optional[float] = None,
    impact_time: Optional[float] = None,
) -> Tuple[List[MemeOverlayEvent], List[SfxEvent]]:
    """
    Plan context-aware multi-source memes (overlays, animated GIFs, PiP videos, cutaways)
    and synchronized speech-ducked SFX.
    """
    advanced = max_memes is not None
    sfx_map = ensure_sfx_assets() if enable_sound_effects and max_sfx != 0 else {}
    hist = history or MemeHistoryStore()

    clip_words = [
        w
        for seg in transcript.segments
        for w in seg.words
        if w.end >= clip.start and w.start <= clip.end
    ]

    def _is_speech_at(rel_t: float) -> bool:
        abs_t = clip.start + rel_t
        return any((w.start - 0.15) <= abs_t <= (w.end + 0.15) for w in clip_words)

    memes: List[MemeOverlayEvent] = []
    sfx_list: List[SfxEvent] = []

    eff_intensity = "off" if (not enable_memes or editing_style == "clean" or meme_intensity == "off") else meme_intensity
    if editing_style == "cinematic" and eff_intensity != "off":
        eff_intensity = "low"

    local_ev_t = max(1.0, min(clip.duration - 2.0, clip.main_event_time - clip.start))

    if eff_intensity != "off" and max_memes != 0:
        moments = analyze_meme_moments(
            clip=clip,
            transcript=transcript,
            source_video=source_video or Path("."),
            local_event_time=local_ev_t,
            layout_info=layout_info,
            meme_intensity=eff_intensity,
            meme_style=meme_style if meme_style != "auto" else (editing_style if editing_style in ("funny", "gaming") else "auto"),
            meme_format=meme_format,
            strict_context=advanced,
            analysis_start=analysis_start,
        )

        cutaway_used = False
        for m_idx, moment in enumerate(moments):
            if max_memes is not None and len(memes) >= max_memes:
                break
            cand = select_best_meme_for_moment(
                moment=moment,
                meme_source=meme_source,
                meme_format=meme_format,
                meme_style=meme_style,
                history=hist,
                strict_context=advanced,
            )
            if cand is None or cand.local_path is None:
                continue

            # Determine actual FFmpeg insert mode matching asset format & context
            fmt = cand.media_format
            if fmt == "mp4":
                if not advanced and not clip.source_spans and not cutaway_used and (
                    meme_format == "cutaway"
                    or (moment.recommended_technique == "cutaway" and clip.duration >= 12.0)
                ):
                    mode = "cutaway"
                    cutaway_used = True
                else:
                    mode = "pip"
            elif fmt == "gif":
                mode = "gif_overlay"
            else:
                mode = "overlay"

            upper_duration = 2.0 if advanced else (2.4 if mode != "cutaway" else 1.45)
            dur_m = min(upper_duration, max(0.7, cand.duration))
            m_start = round(max(0.8, min(clip.duration - dur_m - 0.5, moment.clip_time)), 2)
            m_end = round(min(clip.duration - 0.25, m_start + dur_m), 2)
            if m_end - m_start < 0.6:
                continue

            # Avoid overlapping previous meme overlay in the same clip
            if any(not (m_end + 0.5 <= prev.start or m_start - 0.5 >= prev.end) for prev in memes):
                continue

            if mode == "cutaway":
                x, y, mw, mh = 0, 0, out_width, out_height
            elif mode == "pip":
                mw = max(200, int(out_width * 0.34) // 2 * 2)
                aspect = (cand.height / max(1, cand.width)) if cand.width else 0.75
                mh = max(140, min(int(out_height * 0.30), int(mw * aspect)) // 2 * 2)
                x = out_width - mw - max(20, int(out_width * 0.03))
                y = int(out_height * 0.74) if layout_info.layout == "split_cam" else int(out_height * 0.08)
            elif cand.width >= 500:  # wide Kapwing text banner
                mw = max(320, int(out_width * 0.68) // 2 * 2)
                mh = max(84, int(mw * (cand.height / max(1, cand.width))) // 2 * 2)
                x = (out_width - mw) // 2
                y = int(out_height * 0.80) if layout_info.layout == "split_cam" else int(out_height * 0.09)
            else:
                mw = max(160, int(out_width * 0.28) // 2 * 2)
                mh = max(100, int(mw * 220 / 340) // 2 * 2)
                x = out_width - mw - max(20, int(out_width * 0.03)) if m_idx % 2 == 0 else max(20, int(out_width * 0.03))
                y = int(out_height * 0.78) if layout_info.layout == "split_cam" else int(out_height * 0.10)

            memes.append(
                MemeOverlayEvent(
                    meme_key=cand.asset_id,
                    asset_path=str(cand.local_path),
                    start=m_start,
                    end=m_end,
                    x=x,
                    y=y,
                    width=mw,
                    height=mh,
                    reason=moment.reason,
                    mode=mode,
                    media_format=fmt,
                    provider=cand.provider,
                    has_audio=cand.has_audio and (not advanced or (bool(sfx_map) and not moment.dialogue_active)),
                    chroma_key=cand.chroma_key,
                    attribution=cand.attribution,
                    license_note=cand.license_note,
                )
            )

            # Add SFX for silent GIFs/overlays (or non-cutaway without audio)
            if sfx_map and editing_style != "clean" and not cand.has_audio and (max_sfx is None or len(sfx_list) < max_sfx):
                sfx_key = _emotion_to_sfx(moment.emotion)
                duck = _is_speech_at(m_start)
                sfx_list.append(
                    SfxEvent(
                        sfx_key=sfx_key,
                        asset_path=str(sfx_map[sfx_key]),
                        time=m_start,
                        gain=0.26 if duck else 0.52,
                        ducked_for_speech=duck,
                    )
                )

    if impact_time is not None and sfx_map and len(sfx_list) < (max_sfx or 0):
        duck = _is_speech_at(impact_time)
        sfx_list.append(SfxEvent("impact", str(sfx_map["impact"]), impact_time, 0.22 if duck else 0.38, duck))
    if sfx_map and editing_style != "clean" and (max_sfx is None or len(sfx_list) < max_sfx):
        main_zoom = next((z for z in zoom_events if z.kind != "hook_zoom"), None)
        if main_zoom is not None:
            w_t = round(max(0.1, main_zoom.start), 2)
            if all(abs(w_t - s.time) >= 0.6 for s in sfx_list):
                duck = _is_speech_at(w_t)
                sfx_list.append(
                    SfxEvent(
                        sfx_key="whoosh",
                        asset_path=str(sfx_map["whoosh"]),
                        time=w_t,
                        gain=0.24 if duck else 0.45,
                        ducked_for_speech=duck,
                    )
                )

    sfx_list.sort(key=lambda s: s.time)
    return memes, sfx_list


def apply_cutaway_timeline_shifts(
    clip_duration: float,
    cues: List[CaptionCue],
    zoom_events: List[ZoomEvent],
    shake_events: List[ShakeEvent],
    meme_overlays: List[MemeOverlayEvent],
    sfx_events: List[SfxEvent],
) -> Tuple[float, List[CaptionCue], List[ZoomEvent], List[ShakeEvent], List[SfxEvent]]:
    """
    When a full-screen cutaway of `cut_dur` is spliced at `cut_at`, shorten main source trim
    by `cut_dur` so total exported MP4 length remains `clip_duration`, and shift all post-cutaway
    captions, zooms, shakes, overlays, and SFX by `+cut_dur` to preserve exact synchronization.
    """
    cut = next((m for m in meme_overlays if m.mode == "cutaway"), None)
    if cut is None:
        return clip_duration, cues, zoom_events, shake_events, sfx_events

    cut_at = cut.start
    cut_dur = round(cut.end - cut.start, 3)
    if cut_dur <= 0.2 or cut_at + cut_dur >= clip_duration - 0.5:
        cut.mode = "pip"
        return clip_duration, cues, zoom_events, shake_events, sfx_events

    main_trim_dur = max(1.0, round(clip_duration - cut_dur, 3))

    def _shift_interval(s: float, e: float) -> Optional[Tuple[float, float]]:
        if e <= cut_at:
            return round(s, 3), round(e, 3)
        ns = s + cut_dur if s >= cut_at else cut_at + cut_dur
        ne = e + cut_dur
        if ns >= clip_duration - 0.05:
            return None
        return round(ns, 3), round(min(clip_duration, ne), 3)

    new_cues: List[CaptionCue] = []
    for c in cues:
        if c.end <= cut_at:
            new_cues.append(c)
        elif c.start >= cut_at:
            ns = round(c.start + cut_dur, 3)
            ne = round(min(clip_duration, c.end + cut_dur), 3)
            if ne > ns + 0.04 and ns < clip_duration - 0.05:
                new_cues.append(CaptionCue(start=ns, end=ne, words=c.words, active_idx=c.active_idx))

    new_zooms: List[ZoomEvent] = []
    for z in zoom_events:
        res = _shift_interval(z.start, z.end)
        if res and res[1] > res[0] + 0.15:
            new_zooms.append(ZoomEvent(start=res[0], end=res[1], peak_scale=z.peak_scale, kind=z.kind))

    new_shakes: List[ShakeEvent] = []
    for sh in shake_events:
        res = _shift_interval(sh.start, sh.end)
        if res and res[1] > res[0] + 0.08:
            new_shakes.append(ShakeEvent(start=res[0], end=res[1], intensity=sh.intensity))

    for m in meme_overlays:
        if m is not cut and m.start >= cut_at:
            m.start = round(m.start + cut_dur, 3)
            m.end = round(min(clip_duration, m.end + cut_dur), 3)

    new_sfx: List[SfxEvent] = []
    for s in sfx_events:
        nt = s.time if s.time < cut_at else round(s.time + cut_dur, 3)
        if nt <= clip_duration - 0.1:
            new_sfx.append(SfxEvent(sfx_key=s.sfx_key, asset_path=s.asset_path, time=nt, gain=s.gain, ducked_for_speech=s.ducked_for_speech))

    return main_trim_dur, new_cues, new_zooms, new_shakes, new_sfx
