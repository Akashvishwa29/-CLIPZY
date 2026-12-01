"""End-to-end clipping job orchestrator with JobOptions, stage reporting, and recovery."""
from __future__ import annotations

import hashlib
import json
import logging
import shutil
import subprocess
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .advanced_editing import (Transition, audio_filter, effect_budget, verify_audio_ceiling,
                               validate_advanced_mp4, validate_effect_plan)
from .analyze import analyze_audio_and_heatmap_windows, analyze_video_highlights
from .branding import watermark_digest
from .captions import build_advanced_caption_track, build_caption_cues, build_caption_overlay_track
from .clip_timeline import SourceSection, join_sections, remap_timeline
from .clips import SelectedClip, select_clips_with_report
from .editing_job import attach_job, editing_job, record_job
from .config import (
    DEFAULT_OUTPUT_ROOT,
    DEFAULT_WORK_ROOT,
    JobOptions,
    RenderProfile,
    next_project_output_dir,
)
from .edl import EditDecisionList, ZoomEvent
from .effects import (
    apply_cutaway_timeline_shifts,
    plan_memes_and_sfx,
    plan_shake_events,
    plan_zoom_events,
)
from .env_probe import probe_environment
from .framing import detect_layout, suggest_exposure_gamma
from .gemini_assist import evaluate_candidates_with_gemini
from .meme_history import MemeHistoryStore
from .ingest import (
    JobCancelled,
    VideoInfo,
    download_youtube_audio,
    fetch_youtube_replay,
    fetch_youtube_section,
    is_url,
    probe_local_video,
    probe_youtube_metadata,
)
from .quality_review import review_mp4, saved_quality_summary
from .render import render_vertical_clip
from .transcribe import (
    TranscriptionResult,
    extract_audio_wav,
    load_wav_float32,
    transcribe_audio,
    transcribe_audio_windows,
)

logger = logging.getLogger("clipper.pipeline")


def _job_id_for(source: str) -> str:
    digest = hashlib.sha1(f"{source}:{time.time():.3f}".encode("utf-8")).hexdigest()[:10]
    return f"job_{int(time.time())}_{digest}"


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _is_valid_mp4(path: Path) -> bool:
    """Quick ffprobe check used for interrupted-job recovery."""
    if not path.exists() or path.stat().st_size < 10_000:
        return False
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return False
    res = subprocess.run(
        [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
        timeout=15,
    )
    return res.returncode == 0 and bool(res.stdout.strip())


def _cleanup_temp_artifacts(job_work: Path) -> None:
    """Remove bulky intermediates while keeping logs, EDLs, and job state."""
    for joined in job_work.glob("clip_*/joined_source.mkv"):
        joined.unlink(missing_ok=True)
    for png in job_work.glob("clip_*/captions/*.png"):
        png.unlink(missing_ok=True)


def _emit_status(
    on_status: Optional[Callable[..., None]],
    pct: float,
    msg: str,
    stage: str = "",
    completed_clips: int = 0,
    requested_clips: Optional[int] = None,
) -> None:
    logger.info("[%.0f%%] [%s] %s", pct * 100, stage or "pipeline", msg)
    record_job("stages", stage, unique=True)
    if not on_status:
        return
    try:
        on_status(pct, msg, stage=stage, completed_clips=completed_clips, requested_clips=requested_clips)
    except TypeError:
        on_status(pct, msg)


def run_url_or_local_pipeline(
    source: str | Path,
    output_dir: Optional[Path] = None,
    work_dir: Optional[Path] = None,
    low_resource: bool = False,
    language: str = "auto",
    max_clips: Optional[int] = None,
    force_cpu_encoder: bool = False,
    options: Optional[JobOptions] = None,
    on_status: Optional[Callable[..., None]] = None,
    cancel_event: Optional[Any] = None,
) -> Dict[str, Any]:
    """Unified entry point handling either an authorized YouTube URL or a local video file."""
    opts = (options or JobOptions(clip_count=max_clips, caption_language=language)).validate()
    src_str = str(source).strip()
    if is_url(src_str):
        _emit_status(on_status, 0.02, "Checking YouTube video metadata...", stage="Preparing video", requested_clips=opts.clip_count)
        cache_root = (work_dir or DEFAULT_WORK_ROOT) / "cache"
        meta = probe_youtube_metadata(src_str)
        duration = float(meta.get("duration") or 0.0)
        est_bytes = int(meta.get("filesize_approx") or 0)

        if duration > 1200.0 or est_bytes > 1_200_000_000:
            return _run_long_youtube_audio_first(
                url=src_str,
                meta=meta,
                output_dir=output_dir,
                work_dir=work_dir,
                low_resource=low_resource,
                options=opts,
                force_cpu_encoder=force_cpu_encoder,
                on_status=on_status,
                cancel_event=cancel_event,
            )

        info = fetch_youtube_replay(
            src_str,
            cache_root,
            info=meta,
            on_progress=lambda p, m: _emit_status(
                on_status, 0.02 + p * 0.20, m, stage="Preparing video", requested_clips=opts.clip_count
            ),
            cancel_event=cancel_event,
        )
        return run_local_pipeline(
            video_path=info.path,
            output_dir=output_dir,
            work_dir=work_dir,
            low_resource=low_resource,
            language=opts.caption_language,
            max_clips=opts.clip_count,
            force_cpu_encoder=force_cpu_encoder,
            preloaded_info=info,
            options=opts,
            on_status=on_status,
            cancel_event=cancel_event,
        )

    return run_local_pipeline(
        video_path=source,
        output_dir=output_dir,
        work_dir=work_dir,
        low_resource=low_resource,
        language=opts.caption_language,
        max_clips=opts.clip_count,
        force_cpu_encoder=force_cpu_encoder,
        options=opts,
        on_status=on_status,
        cancel_event=cancel_event,
    )


def _render_single_clip(
    clip: SelectedClip,
    idx: int,
    total_clips: int,
    source_video: Path,
    local_start: float,
    local_end: float,
    transcript: TranscriptionResult,
    clip_work: Path,
    out_mp4: Path,
    profile: RenderProfile,
    opts: JobOptions,
    has_audio: bool,
    force_cpu_encoder: bool,
    source_label: str,
    on_status: Optional[Callable[..., None]],
    completed_so_far: int,
    history: Optional[MemeHistoryStore] = None,
    sequence_sources: Optional[list[SourceSection]] = None,
) -> Dict[str, Any]:
    base_pct = 0.68 + (idx - 1) / max(1, total_clips) * 0.30

    source_clip = clip
    if clip.source_spans:
        source_work = clip_work / "joined_source.mkv"
        sections = sequence_sources or [
            (source_video, start, end - start) for start, end in clip.source_spans
        ]
        join_sections(sections, source_work, profile.fps, has_audio)
        source_video = source_work
        local_start, local_end = 0.0, clip.duration
        clip, transcript = remap_timeline(clip, transcript)

    advanced = opts.advanced if opts.advanced_editing_enabled else None
    if advanced and advanced.smart_reframing:
        record_job("advanced_stages", "smart reframing", unique=True)
    layout_info = detect_layout(
        video_path=source_video,
        start=local_start,
        end=local_end,
        out_width=profile.output_width,
        out_height=profile.output_height,
        analysis_enabled=advanced is None or advanced.smart_reframing,
        track_subject=advanced is not None,
    )

    _emit_status(
        on_status,
        base_pct + 0.04 / max(1, total_clips),
        f"Selecting context-aware memes & effects for {clip.clip_id} ({idx}/{total_clips})",
        stage="Adding effects",
        completed_clips=completed_so_far,
        requested_clips=total_clips,
    )
    if advanced and layout_info.facecam_track:
        record_job("advanced_stages", "facecam position switch", unique=True)
    anchor = min(clip.duration, max(0.0, clip.main_event_time - clip.start))
    protected = (max(0.0, anchor - 0.85), min(clip.duration, anchor + 1.1))
    transitions: tuple[Transition, ...] = ()
    gamma = None
    graphic_window = None
    impact = False
    budget = None
    if advanced:
        budget = effect_budget(advanced.preset, clip.duration)
        signals = clip.signals
        for signal, stage in (("spoken_hook", "spoken hook"), ("word_boundary_cut", "word-boundary trim")):
            if signals.get(signal):
                record_job("advanced_stages", stage, unique=True)
        if signals.get("opening_scene_cut"):
            record_job("advanced_stages", "scene-boundary trim", unique=True)
        impact = clip.confidence >= 0.55 and (
            signals.get("audio_jump", 0) >= 0.50 and signals.get("visual_motion", 0) >= 0.36
        )
        reaction = layout_info.layout == "single_speaker" and layout_info.confidence >= 0.6 and (
            signals.get("speech_excitement", 0) >= 0.55
        )
        allow_zoom = opts.enable_zooms and advanced.smart_zooms is not False and budget.zooms > 0
        if allow_zoom and (impact or reaction) and layout_info.layout != "split_cam" and 0.5 < anchor < clip.duration - 0.5:
            zoom_events = [ZoomEvent(
                round(anchor - 0.22, 3), round(min(clip.duration, anchor + 1.0), 3),
                min(budget.max_zoom, 1.15 if impact else 1.10),
                "impact_zoom" if impact else "face_reaction",
            )]
        else:
            zoom_events = []
        shake_events = []
        if advanced.cinematic_transitions and budget.transitions and protected[0] > 1.0 and (
            advanced.preset == "cinematic" or signals.get("scene_cut", 0) > 0
        ):
            transitions = (Transition(0.0, 0.24, "Opening fade before the protected event"),)
        if advanced.motion_graphics and impact and budget.zooms and layout_info.layout == "blurred_fit":
            graphic_window = (anchor, min(clip.duration, anchor + 0.6))
        if advanced.color_correction:
            gamma = suggest_exposure_gamma(source_video, local_start, local_end)
        record_job("advanced_stages", "contextual effect planning", unique=True)
    else:
        zoom_events = plan_zoom_events(clip, editing_style=opts.editing_style, enable_zooms=opts.enable_zooms)
        shake_events = plan_shake_events(clip, editing_style=opts.editing_style, enable_zooms=opts.enable_zooms)
    meme_overlays, sfx_events = plan_memes_and_sfx(
        clip=clip,
        transcript=transcript,
        layout_info=layout_info,
        out_width=profile.output_width,
        out_height=profile.output_height,
        zoom_events=zoom_events,
        editing_style="auto" if advanced else opts.editing_style,
        enable_memes=opts.enable_memes,
        enable_sound_effects=opts.enable_sound_effects,
        source_video=source_video,
        meme_source=opts.meme_source,
        meme_intensity=advanced.meme_intensity if advanced else opts.meme_intensity,
        meme_format=opts.meme_format,
        meme_style=opts.meme_style,
        history=history,
        max_memes=budget.memes if budget else None,
        max_sfx=budget.sfx if budget else None,
        analysis_start=local_start if advanced else None,
        impact_time=anchor if impact and 0.15 <= anchor < clip.duration - 0.1 else None,
    )
    if budget:
        validate_effect_plan(clip.duration, budget, protected, zoom_events, meme_overlays, sfx_events, transitions)

    cues = build_caption_cues(transcript, clip.start, clip.end) if opts.enable_captions else []
    main_trim_dur, cues, zoom_events, shake_events, sfx_events = apply_cutaway_timeline_shifts(
        clip_duration=clip.duration,
        cues=cues,
        zoom_events=zoom_events,
        shake_events=shake_events,
        meme_overlays=meme_overlays,
        sfx_events=sfx_events,
    )

    cap_concat: Optional[Path] = None
    cap_band_h = 200
    if opts.enable_captions and cues:
        _emit_status(
            on_status,
            base_pct + 0.08 / max(1, total_clips),
            f"Generating {opts.caption_style} captions for {clip.clip_id} ({idx}/{total_clips})",
            stage="Generating captions",
            completed_clips=completed_so_far,
            requested_clips=total_clips,
        )
        if advanced:
            cap_res = build_advanced_caption_track(
                cues, clip.duration, clip_work / "captions", profile.output_width,
                opts.caption_style, advanced.caption_animation,
            )
            record_job("advanced_stages", "caption wrapping", unique=True)
            if advanced.caption_animation != "off":
                record_job("advanced_stages", "caption animation", unique=True)
        else:
            cap_res = build_caption_overlay_track(
                transcript=transcript,
                clip_start=clip.start,
                clip_end=clip.end,
                work_dir=clip_work,
                frame_width=profile.output_width,
                style=opts.caption_style,
                cues_override=cues,
            )
        if cap_res:
            cap_concat, cap_band_h = cap_res

    _emit_status(
        on_status,
        base_pct + 0.14 / max(1, total_clips),
        f"Rendering {clip.clip_id}.mp4 ({idx}/{total_clips})",
        stage="Rendering MP4",
        completed_clips=completed_so_far,
        requested_clips=total_clips,
    )
    used_enc = render_vertical_clip(
        source_video=source_video,
        start=local_start,
        end=local_end,
        output_mp4=out_mp4,
        profile=profile,
        layout_info=layout_info,
        caption_concat=cap_concat,
        caption_band_h=cap_band_h,
        zoom_events=zoom_events,
        shake_events=shake_events,
        meme_overlays=meme_overlays,
        sfx_events=sfx_events,
        has_audio=has_audio,
        force_cpu_encoder=force_cpu_encoder,
        main_trim_dur=main_trim_dur,
        advanced=advanced,
        transitions=transitions,
        exposure_gamma=gamma,
        graphic_window=graphic_window,
        watermark_path=opts.watermark_path,
    )

    _emit_status(on_status, base_pct + 0.20 / max(1, total_clips), f"Reviewing {clip.clip_id}.mp4",
                 stage="Validating output", completed_clips=completed_so_far, requested_clips=total_clips)
    quality = review_mp4(
        out_mp4, clip_work, width=profile.output_width, height=profile.output_height,
        fps=profile.fps, expected_duration=clip.duration,
        caption_times=((cue.start, cue.end) for cue in cues), intentional_silence=not has_audio,
    )
    validation = None
    if advanced:
        if advanced.audio_enhancement:
            record_job("advanced_stages", "audio enhancement", unique=True)
        if advanced.noise_reduction:
            record_job("advanced_stages", "noise reduction", unique=True)
        validation = validate_advanced_mp4(out_mp4, clip.duration, profile.output_width, profile.output_height, profile.fps)
        validation["audio_levels"] = verify_audio_ceiling(out_mp4)
        lufs = validation["audio_levels"]["lufs"]
        if advanced.audio_enhancement and lufs is not None and abs(lufs + 14) > 1:
            record_job("warnings", "Decoded loudness missed the target band while preserving true-peak headroom.")
    meme_attributions = [
        {
            "meme_key": m.meme_key,
            "provider": m.provider,
            "mode": m.mode,
            "media_format": m.media_format,
            "attribution": m.attribution,
            "license_note": m.license_note,
        }
        for m in meme_overlays
    ]

    edl = EditDecisionList(
        clip_id=clip.clip_id,
        source_video=source_label,
        source_start=source_clip.start,
        source_end=source_clip.end,
        clip_duration=clip.duration,
        main_event_source_time=source_clip.main_event_time,
        main_event_clip_time=round(max(0.0, min(clip.duration, clip.main_event_time - clip.start)), 2),
        layout=layout_info.layout,
        output_resolution=f"{profile.output_width}x{profile.output_height}",
        fps=profile.fps,
        encoder=used_enc,
        caption_cues_count=len(cues),
        caption_timings=[{"start": c.start, "end": c.end, "text": " ".join(c.words)} for c in cues[:200]],
        zoom_events=zoom_events,
        shake_events=shake_events,
        meme_overlays=meme_overlays,
        sfx_events=sfx_events,
        advanced_editing_enabled=advanced is not None,
        source_spans=source_clip.source_spans,
        branding_digest=watermark_digest(opts.watermark_path),
        audio_mixing={"filter": audio_filter(advanced, clip.duration), "sfx_count": len(sfx_events)},
    )
    edl_path = edl.save(clip_work / "edl.json")
    record_job("clips", {
        **edl.to_dict(), "crop": layout_info.to_dict(), "validation": validation,
        "source_video": None,
        "preset": advanced.preset if advanced else None,
        "protected_event": protected,
        "effect_budget": asdict(budget) if budget else None,
        "transitions": [asdict(transition) for transition in transitions],
        "motion_graphic": graphic_window,
        "color_gamma": gamma,
    })

    return {
        **source_clip.to_dict(),
        "output_mp4": str(out_mp4),
        "encoder": used_enc,
        "layout": layout_info.layout,
        "captions_rendered": cap_concat is not None,
        "caption_style": opts.caption_style if opts.enable_captions else "off",
        "editing_style": opts.editing_style,
        "zooms_count": len(zoom_events),
        "shakes_count": len(shake_events),
        "memes_count": len(meme_overlays),
        "meme_providers": sorted({m.provider for m in meme_overlays}),
        "meme_attributions": meme_attributions,
        "sfx_count": len(sfx_events),
        "edl_path": str(edl_path),
        "quality_review": quality,
        "resolution": f"{profile.output_width}x{profile.output_height}",
    }


@editing_job("create_clips")
def _run_long_youtube_audio_first(
    url: str,
    meta: Dict[str, Any],
    output_dir: Optional[Path],
    work_dir: Optional[Path],
    low_resource: bool,
    options: JobOptions,
    force_cpu_encoder: bool,
    on_status: Optional[Callable[..., None]],
    cancel_event: Optional[Any],
) -> Dict[str, Any]:
    """Audio-first + 1080p per-clip section pipeline for multi-hour YouTube replays."""
    env = probe_environment()
    profile = RenderProfile.from_flags(
        low_resource=low_resource,
        ram_gb=env.ram_gb,
        output_resolution=options.output_resolution,
    )
    req_clips = options.clip_count

    def _check_cancel() -> None:
        if cancel_event and cancel_event.is_set():
            raise JobCancelled("Job cancelled by user.")

    vid_id = str(meta.get("id") or "yt")
    job_id = _job_id_for(url)
    job_work = (work_dir or (DEFAULT_WORK_ROOT / job_id)).resolve()
    job_work.mkdir(parents=True, exist_ok=True)
    attach_job(job_work, options)
    cache_root = (work_dir or DEFAULT_WORK_ROOT) / "cache"
    vid_cache = cache_root / f"yt_{vid_id}"
    vid_cache.mkdir(parents=True, exist_ok=True)

    final_out = output_dir.resolve() if output_dir else next_project_output_dir(DEFAULT_OUTPUT_ROOT)
    final_out.mkdir(parents=True, exist_ok=True)

    state_file = job_work / "job_state.json"
    state: Dict[str, Any] = {
        "job_id": job_id,
        "status": "running",
        "source_video": url,
        "title": str(meta.get("title") or vid_id),
        "output_dir": str(final_out),
        "low_resource": profile.low_resource,
        "resolution": f"{profile.output_width}x{profile.output_height}",
        "requested_clips": req_clips,
        "selection_note": "",
        "clips": [],
        "error": "",
    }
    _write_json(state_file, state)

    try:
        _emit_status(on_status, 0.03, "Downloading audio track for full-stream scan...", stage="Preparing video", requested_clips=req_clips)
        audio_src = download_youtube_audio(
            url,
            meta,
            cache_root,
            on_progress=lambda p, m: _emit_status(on_status, 0.03 + p * 0.25, m, stage="Preparing video", requested_clips=req_clips),
            cancel_event=cancel_event,
        )
        _check_cancel()

        _emit_status(on_status, 0.30, "Extracting 16 kHz audio...", stage="Preparing video", requested_clips=req_clips)
        wav_path = extract_audio_wav(audio_src, vid_cache / "audio_16k.wav")
        duration = float(meta.get("duration") or 0.0)
        if duration <= 0:
            duration = len(load_wav_float32(wav_path)) / 16000.0

        heatmap_raw = meta.get("heatmap")
        heatmap = (
            [
                {"start": float(i.get("start_time", 0.0)), "end": float(i.get("end_time", 0.0)), "value": float(i.get("value", 0.0))}
                for i in heatmap_raw
            ]
            if isinstance(heatmap_raw, list) and heatmap_raw
            else None
        )

        _emit_status(on_status, 0.35, "Scanning full audio & replay peaks...", stage="Finding highlights", requested_clips=req_clips)
        target_pool = max(12, (req_clips or 6) * 2)
        win_pad = max(30.0, (options.clip_duration if not options.automatic_duration else 50.0) * 0.65)
        candidates = analyze_audio_and_heatmap_windows(wav_path, duration, heatmap=heatmap, top_k=target_pool, window_pad=win_pad)
        _check_cancel()

        if (options.enable_captions or options.clipping_mode in ("theme_based", "story_mode")
                or (options.advanced_editing_enabled
                    and (options.advanced.word_boundary_cuts or options.advanced.spoken_hooks))):
            _emit_status(on_status, 0.42, f"Transcribing top {len(candidates)} candidate windows...", stage="Transcribing audio", requested_clips=req_clips)
            win_bounds = [(c.start, c.end) for c in candidates]
            transcript = transcribe_audio_windows(
                wav_path=wav_path,
                windows=win_bounds,
                cache_path=vid_cache / f"transcript_{options.caption_language}_win.json",
                profile=profile,
                language_mode=options.caption_language,
                on_progress=lambda p, m: _emit_status(on_status, 0.42 + p * 0.18, m, stage="Transcribing audio", requested_clips=req_clips),
            )
        else:
            transcript = TranscriptionResult([], "en", "", "skipped", "none", False)
        _check_cancel()

        gemini_notes = evaluate_candidates_with_gemini(candidates, transcript, vid_cache)
        if gemini_notes:
            for idx, note in gemini_notes.items():
                if 0 <= idx < len(candidates):
                    c = candidates[idx]
                    c.score = round(0.5 * c.score + 0.5 * note["score"], 1)
                    if note["reason"]:
                        c.reason = f"{c.reason}; Gemini: {note['reason']}"
            candidates.sort(key=lambda c: c.score, reverse=True)
        _write_json(job_work / "candidates.json", [c.to_dict() for c in candidates])

        _emit_status(on_status, 0.64, "Selecting best non-overlapping clips...", stage="Selecting clips", requested_clips=req_clips)
        selected, sel_note = select_clips_with_report(
            candidates=candidates,
            transcript=transcript,
            video_duration=duration,
            max_clips=req_clips,
            target_duration=options.clip_duration,
            automatic_duration=options.automatic_duration,
            scene_aware=options.advanced_editing_enabled,
            clipping_mode=options.clipping_mode,
            advanced=options.advanced if options.advanced_editing_enabled else None,
        )
        state["selection_note"] = sel_note
        _write_json(job_work / "selected_clips.json", [c.to_dict() for c in selected])
        if not selected:
            raise RuntimeError(
                sel_note if options.clipping_mode != "smart_auto" and sel_note
                else "No valid highlight clips could be extracted from this video."
            )

        full_wav_arr = load_wav_float32(wav_path)
        history = MemeHistoryStore()
        history.reset_project_session()
        rendered_records: List[Dict[str, Any]] = []
        for idx, clip in enumerate(selected, start=1):
            _check_cancel()
            clip_work = job_work / clip.clip_id
            clip_work.mkdir(parents=True, exist_ok=True)
            _emit_status(
                on_status,
                0.68 + (idx - 1) / len(selected) * 0.30,
                f"Fetching {options.output_resolution} section for {clip.clip_id} ({idx}/{len(selected)})",
                stage="Preparing video",
                completed_clips=len(rendered_records),
                requested_clips=len(selected),
            )
            sections: list[SourceSection] = []
            spans = clip.source_spans or ((clip.start, clip.end),)
            for number, (start, end) in enumerate(spans):
                section_path, offset = fetch_youtube_section(
                    url=url, start=start, end=end,
                    out_mp4=clip_work / (
                        f"section_{number}_{start:.2f}_{end:.2f}.mp4" if clip.source_spans else "section_src.mp4"
                    ),
                    full_wav_16k=full_wav_arr, cancel_event=cancel_event,
                )
                sections.append((section_path, max(0.0, start - offset), end - start))
            sec_mp4, local_start, _ = sections[0]
            local_end = local_start + clip.duration
            rec = _render_single_clip(
                clip=clip,
                idx=idx,
                total_clips=len(selected),
                source_video=sec_mp4,
                local_start=local_start,
                local_end=local_end,
                transcript=transcript,
                clip_work=clip_work,
                out_mp4=final_out / f"{clip.clip_id}.mp4",
                profile=profile,
                opts=options,
                has_audio=True,
                force_cpu_encoder=force_cpu_encoder,
                source_label=url,
                on_status=on_status,
                completed_so_far=len(rendered_records),
                history=history,
                sequence_sources=sections if clip.source_spans else None,
            )
            for section_path, _, _ in sections:
                section_path.unlink(missing_ok=True)
                section_path.with_suffix(".offset").unlink(missing_ok=True)
            rendered_records.append(rec)

        _cleanup_temp_artifacts(job_work)
        state["status"] = "completed"
        state["clips"] = rendered_records
        _write_json(state_file, state)
        _emit_status(
            on_status,
            1.0,
            f"Completed {len(rendered_records)} vertical MP4 clips",
            stage="Completed",
            completed_clips=len(rendered_records),
            requested_clips=len(selected),
        )
        return state
    except Exception as exc:
        _cleanup_temp_artifacts(job_work)
        state["status"] = "cancelled" if isinstance(exc, JobCancelled) else "failed"
        state["error"] = str(exc)
        _write_json(state_file, state)
        raise


@editing_job("create_clips")
def run_local_pipeline(
    video_path: str | Path,
    output_dir: Optional[Path] = None,
    work_dir: Optional[Path] = None,
    low_resource: bool = False,
    language: str = "auto",
    max_clips: Optional[int] = None,
    force_cpu_encoder: bool = False,
    preloaded_info: Optional[VideoInfo] = None,
    options: Optional[JobOptions] = None,
    on_status: Optional[Callable[..., None]] = None,
    cancel_event: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Execute the local video -> vertical MP4 clips pipeline.
    Stores ONLY final .mp4 files inside `output_dir`; all logs/metadata/caches stay in `work_dir`.
    """
    opts = (options or JobOptions(clip_count=max_clips, caption_language=language)).validate()
    env = probe_environment()
    profile = RenderProfile.from_flags(
        low_resource=low_resource,
        ram_gb=env.ram_gb,
        output_resolution=opts.output_resolution,
    )
    req_clips = opts.clip_count

    def _check_cancel() -> None:
        if cancel_event and cancel_event.is_set():
            raise JobCancelled("Job cancelled by user.")

    _emit_status(on_status, 0.02, "Validating input video", stage="Preparing video", requested_clips=req_clips)
    info: VideoInfo = preloaded_info or probe_local_video(video_path)

    job_id = _job_id_for(str(info.path))
    job_work = (work_dir or (DEFAULT_WORK_ROOT / job_id)).resolve()
    job_work.mkdir(parents=True, exist_ok=True)
    attach_job(job_work, opts)
    final_out = output_dir.resolve() if output_dir else next_project_output_dir(DEFAULT_OUTPUT_ROOT)
    final_out.mkdir(parents=True, exist_ok=True)

    state_file = job_work / "job_state.json"
    state: Dict[str, Any] = {
        "job_id": job_id,
        "status": "running",
        "source_video": str(info.path),
        "output_dir": str(final_out),
        "low_resource": profile.low_resource,
        "resolution": f"{profile.output_width}x{profile.output_height}",
        "requested_clips": req_clips,
        "selection_note": "",
        "clips": [],
        "error": "",
    }
    _write_json(state_file, state)

    try:
        src_sig = hashlib.sha1(f"{info.path}:{info.path.stat().st_size}".encode()).hexdigest()[:12]
        cache_dir = (work_dir or DEFAULT_WORK_ROOT) / "cache" / src_sig
        cache_dir.mkdir(parents=True, exist_ok=True)

        wav_path: Optional[Path] = None
        if info.has_audio:
            _check_cancel()
            _emit_status(on_status, 0.10, "Extracting audio track", stage="Preparing video", requested_clips=req_clips)
            wav_path = extract_audio_wav(info.path, cache_dir / "audio_16k.wav")
            _check_cancel()
            _emit_status(on_status, 0.18, "Transcribing speech", stage="Transcribing audio", requested_clips=req_clips)
            transcript = transcribe_audio(
                wav_path=wav_path,
                cache_path=cache_dir / f"transcript_{opts.caption_language}.json",
                profile=profile,
                language_mode=opts.caption_language,
                on_progress=lambda p, m: _emit_status(
                    on_status, 0.18 + p * 0.27, m, stage="Transcribing audio", requested_clips=req_clips
                ),
            )
        else:
            transcript = TranscriptionResult([], "en", "", "none", "none", False)

        _check_cancel()
        _emit_status(on_status, 0.46, "Analyzing full video for highlights", stage="Finding highlights", requested_clips=req_clips)
        visual_fingerprints: Optional[dict[int, bytes]] = {} if opts.clipping_mode == "viral_moments" else None
        candidates = analyze_video_highlights(
            video_path=info.path,
            wav_path=wav_path,
            transcript=transcript,
            duration=info.duration,
            profile=profile,
            heatmap=info.heatmap,
            visual_fingerprints=visual_fingerprints,
            on_progress=lambda p, m: _emit_status(
                on_status, 0.46 + p * 0.18, m, stage="Finding highlights", requested_clips=req_clips
            ),
        )

        gemini_notes = evaluate_candidates_with_gemini(candidates, transcript, cache_dir)
        if gemini_notes:
            for idx, note in gemini_notes.items():
                if 0 <= idx < len(candidates):
                    c = candidates[idx]
                    c.score = round(0.5 * c.score + 0.5 * note["score"], 1)
                    if note["reason"]:
                        c.reason = f"{c.reason}; Gemini: {note['reason']}"
            candidates.sort(key=lambda c: c.score, reverse=True)
        _write_json(job_work / "candidates.json", [c.to_dict() for c in candidates])

        _emit_status(on_status, 0.65, "Selecting clip boundaries", stage="Selecting clips", requested_clips=req_clips)
        selected, sel_note = select_clips_with_report(
            candidates=candidates,
            transcript=transcript,
            video_duration=info.duration,
            max_clips=req_clips,
            target_duration=opts.clip_duration,
            automatic_duration=opts.automatic_duration,
            scene_aware=opts.advanced_editing_enabled,
            clipping_mode=opts.clipping_mode,
            advanced=opts.advanced if opts.advanced_editing_enabled else None,
            visual_fingerprints=visual_fingerprints,
        )
        state["selection_note"] = sel_note
        _write_json(job_work / "selected_clips.json", [c.to_dict() for c in selected])

        if not selected:
            raise RuntimeError(
                sel_note if opts.clipping_mode != "smart_auto" and sel_note
                else "No valid highlight clips could be extracted from this video."
            )

        history = MemeHistoryStore()
        history.reset_project_session()
        rendered_records: List[Dict[str, Any]] = []
        for idx, clip in enumerate(selected, start=1):
            _check_cancel()
            clip_work = job_work / clip.clip_id
            clip_work.mkdir(parents=True, exist_ok=True)
            out_mp4 = final_out / f"{clip.clip_id}.mp4"
            edl_file = clip_work / "edl.json"

            if not opts.advanced_editing_enabled and _is_valid_mp4(out_mp4) and edl_file.exists():
                edl_prev = json.loads(edl_file.read_text(encoding="utf-8"))
                same_clip = (
                    abs(float(edl_prev.get("source_start", -1)) - clip.start) < 0.05
                    and abs(float(edl_prev.get("source_end", -1)) - clip.end) < 0.05
                    and edl_prev.get("source_spans", []) == [list(span) for span in clip.source_spans]
                    and (not clip.source_spans
                         or edl_prev.get("main_event_source_time") == clip.main_event_time)
                    and edl_prev.get("branding_digest", "") == watermark_digest(opts.watermark_path)
                    and not edl_prev.get("advanced_editing_enabled", False)
                    and edl_prev.get("output_resolution") == f"{profile.output_width}x{profile.output_height}"
                )
                if same_clip:
                    _emit_status(
                        on_status,
                        0.68 + (idx - 1) / len(selected) * 0.30,
                        f"Recovered existing {clip.clip_id}.mp4 ({idx}/{len(selected)})",
                        stage="Rendering MP4",
                        completed_clips=len(rendered_records),
                        requested_clips=len(selected),
                    )
                    rendered_records.append(
                        {
                            **clip.to_dict(),
                            "output_mp4": str(out_mp4),
                            "encoder": edl_prev.get("encoder", "recovered"),
                            "layout": edl_prev.get("layout", "blurred_fit"),
                            "captions_rendered": edl_prev.get("caption_cues_count", 0) > 0,
                            "zooms_count": len(edl_prev.get("zoom_events", [])),
                            "memes_count": len(edl_prev.get("meme_overlays", [])),
                            "sfx_count": len(edl_prev.get("sfx_events", [])),
                            "edl_path": str(edl_file),
                            "resolution": edl_prev.get("output_resolution", f"{profile.output_width}x{profile.output_height}"),
                            "quality_review": saved_quality_summary(clip_work),
                            "recovered": True,
                        }
                    )
                    continue

            rec = _render_single_clip(
                clip=clip,
                idx=idx,
                total_clips=len(selected),
                source_video=info.path,
                local_start=clip.start,
                local_end=clip.end,
                transcript=transcript,
                clip_work=clip_work,
                out_mp4=out_mp4,
                profile=profile,
                opts=opts,
                has_audio=info.has_audio,
                force_cpu_encoder=force_cpu_encoder,
                source_label=str(info.path),
                on_status=on_status,
                completed_so_far=len(rendered_records),
                history=history,
            )
            rendered_records.append(rec)

        _cleanup_temp_artifacts(job_work)
        state["status"] = "completed"
        state["clips"] = rendered_records
        _write_json(state_file, state)
        _emit_status(
            on_status,
            1.0,
            f"Completed {len(rendered_records)} vertical MP4 clips",
            stage="Completed",
            completed_clips=len(rendered_records),
            requested_clips=len(selected),
        )
        return state

    except Exception as exc:
        _cleanup_temp_artifacts(job_work)
        state["status"] = "cancelled" if isinstance(exc, JobCancelled) else "failed"
        state["error"] = str(exc)
        _write_json(state_file, state)
        raise
