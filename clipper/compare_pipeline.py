"""End-to-end dual-video Compare pipeline orchestrator with caching, checkpoints, and MP4 export."""
from __future__ import annotations

import hashlib
import json
import logging
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .assets_gen import ensure_sfx_assets
from .captions import CaptionCue
from .compare_ai import analyze_matched_pair_differences, build_comparison_captions
from .compare_analyze import VALID_COMPARE_CATEGORY_IDS, analyze_compare_source
from .compare_match import MatchedComparePair, match_comparison_pairs
from .branding import watermark_digest
from .quality_review import review_mp4
from .compare_render import (
    VALID_COMPARE_AUDIO_MODES,
    VALID_COMPARE_LAYOUTS,
    measure_rendered_event_sync,
    render_comparison_clip,
)
from .advanced_editing import (AdvancedSettings, audio_filter, effect_budget, verify_audio_ceiling,
                               validate_advanced_mp4, validate_effect_plan)
from .editing_job import attach_job, editing_job, record_job
from .config import DEFAULT_OUTPUT_ROOT, DEFAULT_WORK_ROOT, RenderProfile, VALID_CAPTION_LANGUAGES, VALID_CAPTION_STYLES, VALID_RESOLUTIONS
from .edl import MemeOverlayEvent, SfxEvent, ZoomEvent
from .env_probe import probe_environment
from .ingest import (
    JobCancelled,
    VideoInfo,
    fetch_youtube_replay,
    is_url,
    probe_local_video,
    probe_youtube_metadata,
)
from .meme_context import MemeMomentContext
from .meme_history import MemeHistoryStore
from .meme_ranker import select_best_meme_for_moment

logger = logging.getLogger("clipper.compare_pipeline")


@dataclass
class CompareJobOptions:
    clip_count: Optional[int] = 5  # None = Auto (<= 10); 1..30 = fixed max
    clip_duration: float = 40.0
    automatic_duration: bool = False
    category: str = "auto"
    layout: str = "top_bottom"
    caption_language: str = "hinglish"
    caption_style: str = "gaming"
    audio_mode: str = "auto"
    output_resolution: str = "1080p"
    low_resource: bool = False
    game_a: str = "GTA V"
    game_b: str = "GTA VI"
    enable_captions: bool = True
    enable_memes: bool = True
    enable_zooms: bool = True
    enable_sound_effects: bool = True
    enable_compare_effects: bool = True
    meme_source: str = "auto"
    meme_intensity: str = "low"
    advanced_editing_enabled: bool = False
    processing_mode: str = "local"
    advanced: AdvancedSettings = field(default_factory=AdvancedSettings)
    watermark_channel_id: str = ""
    watermark_path: str = ""

    def validate(self) -> "CompareJobOptions":
        if self.advanced_editing_enabled:
            self.advanced.validate()
        if self.processing_mode not in ("local", "hybrid"):
            raise ValueError("Processing mode must be local or hybrid.")
        if self.clip_count is not None and not (1 <= int(self.clip_count) <= 30):
            raise ValueError("clip_count must be between 1 and 30 (or 'auto').")
        if not self.automatic_duration and not (15.0 <= float(self.clip_duration) <= 90.0):
            raise ValueError("clip_duration must be between 15 and 90 seconds.")
        if self.category not in VALID_COMPARE_CATEGORY_IDS:
            raise ValueError(f"Unsupported compare category '{self.category}'.")
        if self.layout not in VALID_COMPARE_LAYOUTS:
            raise ValueError(f"Unsupported compare layout '{self.layout}'.")
        if self.caption_language not in VALID_CAPTION_LANGUAGES:
            raise ValueError(f"Unsupported caption_language '{self.caption_language}'.")
        if self.caption_style not in VALID_CAPTION_STYLES:
            raise ValueError(f"Unsupported caption_style '{self.caption_style}'.")
        if self.audio_mode not in VALID_COMPARE_AUDIO_MODES:
            raise ValueError(f"Unsupported audio_mode '{self.audio_mode}'.")
        if self.output_resolution not in VALID_RESOLUTIONS:
            raise ValueError(f"Unsupported output_resolution '{self.output_resolution}'.")
        self.game_a = (self.game_a or "GTA V").strip()[:32] or "GTA V"
        self.game_b = (self.game_b or "GTA VI").strip()[:32] or "GTA VI"
        return self


def _emit(
    on_status: Optional[Callable[..., None]],
    pct: float,
    msg: str,
    stage: str,
    completed_clips: int = 0,
    requested_clips: Optional[int] = None,
) -> None:
    logger.info("[COMPARE %.0f%%] [%s] %s", pct * 100, stage, msg)
    record_job("stages", stage, unique=True)
    if not on_status:
        return
    try:
        on_status(pct, msg, stage=stage, completed_clips=completed_clips, requested_clips=requested_clips)
    except TypeError:
        on_status(pct, msg)


def _prepare_one_source(
    src: str | Path,
    tag: str,
    cache_dir: Path,
    on_status: Optional[Callable[..., None]],
    pct_lo: float,
    pct_hi: float,
    req_clips: Optional[int],
    cancel_event: Optional[Any],
) -> VideoInfo:
    src_str = str(src).strip()
    stage = f"Preparing Video {tag}"
    if is_url(src_str):
        _emit(on_status, pct_lo, f"Checking YouTube source for Video {tag}...", stage=stage, requested_clips=req_clips)
        meta = probe_youtube_metadata(src_str)
        return fetch_youtube_replay(
            src_str,
            cache_dir,
            info=meta,
            on_progress=lambda p, m: _emit(
                on_status, pct_lo + p * (pct_hi - pct_lo), f"Video {tag}: {m}", stage=stage, requested_clips=req_clips
            ),
            cancel_event=cancel_event,
        )
    _emit(on_status, pct_lo, f"Validating local Video {tag}...", stage=stage, requested_clips=req_clips)
    return probe_local_video(src_str)


def _build_neutral_factual_caption(pair: MatchedComparePair, game_a: str, game_b: str, language: str) -> str:
    cat_label = pair.category.replace("_", " ").title()
    if language in ("hi",):
        return f"{game_a} बनाम {game_b} — {cat_label}"
    if language == "hinglish":
        return f"{game_a} vs {game_b} — {cat_label} dekho!"
    return f"{game_a} vs {game_b} — {cat_label}"


def _compare_filename(game_a: str, idx: int) -> str:
    slug = "".join(ch if ch.isalnum() else "_" for ch in game_a.lower()).strip("_") or "game"
    slug = slug[:12]
    return f"{slug}_comparison_{idx:02d}.mp4"


def _is_valid_compare_mp4(path: Path) -> bool:
    """Verify rendered comparison MP4 has playable H.264 video, AAC audio, and non-zero size."""
    if not path.exists() or path.stat().st_size < 15_000:
        return False
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return False
    res = subprocess.run(
        [ffprobe, "-v", "error", "-show_streams", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if res.returncode != 0:
        return False
    try:
        streams = json.loads(res.stdout or "{}").get("streams", [])
        has_v = any(s.get("codec_type") == "video" and s.get("codec_name") == "h264" for s in streams)
        has_a = any(s.get("codec_type") == "audio" and s.get("codec_name") == "aac" for s in streams)
        return has_v and has_a
    except Exception:
        return False


def _cleanup_compare_pngs(clip_work: Path) -> None:
    for png in clip_work.glob("compare_captions/*.png"):
        png.unlink(missing_ok=True)
    for png in clip_work.glob("*.png"):
        png.unlink(missing_ok=True)


@editing_job("compare")
def run_compare_pipeline(
    source_a: str | Path,
    source_b: str | Path,
    output_dir: Optional[Path] = None,
    work_dir: Optional[Path] = None,
    options: Optional[CompareJobOptions] = None,
    force_cpu_encoder: bool = False,
    on_status: Optional[Callable[..., None]] = None,
    cancel_event: Optional[Any] = None,
) -> Dict[str, Any]:
    """Execute end-to-end dual-video comparison analysis, matching, sync, and MP4 export."""
    opts = (options or CompareJobOptions()).validate()
    advanced = opts.advanced if opts.advanced_editing_enabled else None
    env = probe_environment()
    if env.free_disk_gb < 0.5:
        raise RuntimeError(f"Insufficient free disk space ({env.free_disk_gb:.2f} GB) to render comparison MP4s.")
    profile = RenderProfile.from_flags(
        low_resource=opts.low_resource,
        ram_gb=env.ram_gb,
        output_resolution=opts.output_resolution,
    )
    req_clips = opts.clip_count

    def _check_cancel() -> None:
        if cancel_event and cancel_event.is_set():
            raise JobCancelled("Comparison job cancelled by user.")

    job_sig = hashlib.sha1(f"{source_a}|{source_b}".encode()).hexdigest()[:10]
    job_work = (work_dir or (DEFAULT_WORK_ROOT / f"compare_{job_sig}")).resolve()
    job_work.mkdir(parents=True, exist_ok=True)
    attach_job(job_work, opts)
    cache_root = job_work / "cache"
    cache_root.mkdir(parents=True, exist_ok=True)

    final_out = (output_dir or (DEFAULT_OUTPUT_ROOT / f"Compare_{job_sig}")).resolve()
    final_out.mkdir(parents=True, exist_ok=True)

    _check_cancel()
    info_a = _prepare_one_source(source_a, "A", cache_root, on_status, 0.02, 0.14, req_clips, cancel_event)
    _check_cancel()
    info_b = _prepare_one_source(source_b, "B", cache_root, on_status, 0.15, 0.27, req_clips, cancel_event)

    _check_cancel()
    _emit(on_status, 0.28, f"Analyzing complete Video A ({opts.game_a})...", stage="Analyzing Video A", requested_clips=req_clips)
    events_a, tr_a = analyze_compare_source(
        video_path=info_a.path,
        source_tag="A",
        duration=info_a.duration,
        has_audio=info_a.has_audio,
        work_dir=cache_root,
        profile=profile,
        language_mode=opts.caption_language,
        enable_transcription=opts.enable_captions,
        on_progress=lambda p, m: _emit(on_status, 0.28 + p * 0.20, m, stage="Analyzing Video A", requested_clips=req_clips),
    )

    _check_cancel()
    _emit(on_status, 0.49, f"Analyzing complete Video B ({opts.game_b})...", stage="Analyzing Video B", requested_clips=req_clips)
    events_b, tr_b = analyze_compare_source(
        video_path=info_b.path,
        source_tag="B",
        duration=info_b.duration,
        has_audio=info_b.has_audio,
        work_dir=cache_root,
        profile=profile,
        language_mode=opts.caption_language,
        enable_transcription=opts.enable_captions,
        on_progress=lambda p, m: _emit(on_status, 0.49 + p * 0.20, m, stage="Analyzing Video B", requested_clips=req_clips),
    )

    _check_cancel()
    _emit(on_status, 0.70, "Matching comparable gameplay events...", stage="Finding comparable events", requested_clips=req_clips)
    pairs, sel_note = match_comparison_pairs(
        events_a=events_a,
        events_b=events_b,
        dur_a=info_a.duration,
        dur_b=info_b.duration,
        max_clips=req_clips,
        target_duration=opts.clip_duration,
        automatic_duration=opts.automatic_duration,
        category_filter=opts.category,
    )

    _emit(on_status, 0.75, f"Synchronizing {len(pairs)} matched pair(s)...", stage="Synchronizing gameplay", requested_clips=len(pairs) or req_clips)
    (job_work / "matched_pairs.json").write_text(
        json.dumps([p.to_dict() for p in pairs], indent=2), encoding="utf-8"
    )

    if not pairs:
        _emit(
            on_status,
            1.0,
            sel_note or "No sufficiently comparable gameplay moments found across Video A and Video B.",
            stage="Completed",
            completed_clips=0,
            requested_clips=req_clips,
        )
        return {
            "status": "completed",
            "clips": [],
            "selection_note": sel_note,
            "source_a": asdict(info_a) if hasattr(info_a, "__dataclass_fields__") else {},
            "source_b": asdict(info_b) if hasattr(info_b, "__dataclass_fields__") else {},
        }

    rendered: List[Dict[str, Any]] = []
    meme_history = MemeHistoryStore()
    meme_history.reset_project_session()
    sfx_bank = ensure_sfx_assets() if opts.enable_sound_effects and not (advanced and opts.audio_mode == "muted") else {}

    for idx, pair in enumerate(pairs, start=1):
        _check_cancel()
        clip_work = job_work / pair.clip_id
        out_name = _compare_filename(opts.game_a, idx)
        out_mp4 = final_out / out_name
        edl_file = clip_work / "compare_edl.json"
        target_res_str = f"{profile.output_width}x{profile.output_height}"

        # Per-clip checkpoint recovery when resuming interrupted job
        if not advanced and _is_valid_compare_mp4(out_mp4) and edl_file.exists():
            try:
                prev = json.loads(edl_file.read_text(encoding="utf-8"))
                same_clip = (
                    abs(float(prev.get("start_a", -1)) - pair.start_a) < 0.05
                    and abs(float(prev.get("start_b", -1)) - pair.start_b) < 0.05
                    and abs(float(prev.get("duration", -1)) - pair.duration) < 0.25
                    and not prev.get("advanced_editing_enabled", False)
                    and prev.get("resolution") == target_res_str
                    and (opts.layout == "smart_auto" or prev.get("layout") == opts.layout)
                    and prev.get("branding_digest", "") == watermark_digest(opts.watermark_path)
                )
                if same_clip:
                    prev["recovered"] = True
                    rendered.append(prev)
                    continue
            except Exception:
                pass

        _emit(
            on_status,
            0.76 + (idx - 1) / len(pairs) * 0.18,
            f"Detecting observable differences for {out_name} ({idx}/{len(pairs)})",
            stage="Detecting observable differences",
            completed_clips=len(rendered),
            requested_clips=len(pairs),
        )
        diff_report = analyze_matched_pair_differences(
            pair=pair,
            game_a=opts.game_a,
            game_b=opts.game_b,
            cache_dir=cache_root,
            caption_language=opts.caption_language,
        )
        pair.observable_diff_summary = f"{diff_report.observable_details_a} | {diff_report.observable_details_b}"

        cues: Optional[List[CaptionCue]] = None
        if opts.enable_captions:
            _emit(
                on_status,
                0.78 + (idx - 1) / len(pairs) * 0.18,
                f"Generating {opts.caption_language} captions for {out_name} ({idx}/{len(pairs)})",
                stage="Generating captions",
                completed_clips=len(rendered),
                requested_clips=len(pairs),
            )
            cues = build_comparison_captions(
                pair=pair,
                report=diff_report,
                game_a=opts.game_a,
                game_b=opts.game_b,
                caption_language=opts.caption_language,
            )

        _emit(
            on_status,
            0.79 + (idx - 1) / len(pairs) * 0.18,
            f"Applying comparison effects for {out_name} ({idx}/{len(pairs)})",
            stage="Applying editing effects",
            completed_clips=len(rendered),
            requested_clips=len(pairs),
        )
        anchor_t = max(1.5, min(pair.duration - 2.0, pair.anchor_offset_a))
        budget = effect_budget(advanced.preset, pair.duration, compare=True) if advanced else None
        protected = (
            max(0.0, min(pair.anchor_offset_a, pair.anchor_offset_b) - 0.85),
            min(pair.duration, max(pair.anchor_offset_a, pair.anchor_offset_b) + 1.1),
        )
        abrupt = pair.event_a.anchor_kind == pair.event_b.anchor_kind == "abrupt"
        zoom_evs: List[ZoomEvent] = []
        allow_zoom = not budget or (budget.zooms and advanced.smart_zooms is True and abrupt)
        if opts.enable_zooms and allow_zoom and pair.duration >= 6.0:
            zoom_evs.append(
                ZoomEvent(start=round(max(0.4, anchor_t - 0.6), 2), end=round(min(pair.duration - 0.3, anchor_t + 1.1), 2), peak_scale=budget.max_zoom if budget else 1.10, kind="impact_zoom")
            )

        callout_win = None
        if opts.enable_compare_effects and pair.duration >= 6.0:
            callout_win = (
                round(max(0.5, anchor_t - 0.8), 2),
                round(min(pair.duration - 0.4, anchor_t + 1.8), 2),
                pair.category.replace("_", " ").upper(),
            )

        cmp_memes: List[MemeOverlayEvent] = []
        intensity = advanced.meme_intensity if advanced else opts.meme_intensity
        allow_meme = not budget or (budget.memes and abrupt and pair.confidence >= 0.65)
        if opts.enable_memes and allow_meme and intensity != "off":
            meme_q_map = {
                "vehicle_damage": ("crash", ["car crash", "crash boom"]),
                "destruction": ("crash", ["explosion boom", "mind blown"]),
                "police_behaviour": ("panic", ["police chase", "panic reaction"]),
                "water_physics": ("shocked", ["wait what", "mind blown"]),
                "combat": ("savage", ["savage reaction", "insane reaction"]),
            }
            emo, q_list = meme_q_map.get(pair.category, ("funny", ["laughing reaction", "wait what"]))
            moment = MemeMomentContext(clip_time=min(pair.duration - 2.5, anchor_t + 0.5), emotion=emo, queries=q_list, recommended_technique="gif_overlay")
            fmt_pref = "overlay" if intensity == "low" else "gif"
            cand = None
            if not advanced or pair.category in meme_q_map:
                cand = select_best_meme_for_moment(
                    moment, meme_source=opts.meme_source, meme_format=fmt_pref,
                    meme_style="auto", history=meme_history, strict_context=bool(advanced),
                )
            if cand and cand.local_path and cand.media_format in ("png", "gif"):
                mw = max(140, int(profile.output_width * 0.22) // 2 * 2)
                mh = max(90, int(mw * (cand.height / max(1, cand.width))) // 2 * 2)
                m_s = round(max(1.0, min(pair.duration - 2.2, anchor_t + 0.4)), 2)
                cmp_memes.append(
                    MemeOverlayEvent(
                        meme_key=cand.asset_id,
                        asset_path=str(cand.local_path),
                        start=m_s,
                        end=round(min(pair.duration - 0.3, m_s + 1.8), 2),
                        x=profile.output_width - mw - 22,
                        y=24,
                        width=mw,
                        height=mh,
                        reason=pair.category,
                        mode="gif_overlay" if cand.media_format == "gif" else "overlay",
                        media_format=cand.media_format,
                        provider=cand.provider,
                        attribution=cand.attribution,
                        license_note=cand.license_note,
                    )
                )

        cmp_sfx: List[SfxEvent] = []
        if opts.enable_sound_effects and sfx_bank and (not budget or (budget.sfx and abrupt)):
            sfx_key = "impact" if pair.event_a.anchor_kind == "abrupt" else "whoosh"
            sfx_p = sfx_bank.get(sfx_key)
            if sfx_p and sfx_p.exists():
                cmp_sfx.append(SfxEvent(sfx_key=sfx_key, asset_path=str(sfx_p), time=round(anchor_t, 2), gain=0.18 if advanced else 0.28, ducked_for_speech=True))

        if budget:
            validate_effect_plan(pair.duration, budget, protected, zoom_evs, cmp_memes, cmp_sfx)
            record_job("advanced_stages", "contextual effect planning", unique=True)

        _emit(
            on_status,
            0.82 + (idx - 1) / len(pairs) * 0.16,
            f"Rendering {out_name} ({idx}/{len(pairs)})",
            stage="Rendering MP4",
            completed_clips=len(rendered),
            requested_clips=len(pairs),
        )
        # Bounded retry (2 attempts, falling back to CPU libx264 on transient VideoToolbox failure)
        r_res = None
        last_err: Optional[Exception] = None
        for attempt in range(2):
            use_cpu = force_cpu_encoder or (attempt > 0)
            try:
                r_res = render_comparison_clip(
                    video_a_path=info_a.path,
                    video_b_path=info_b.path,
                    start_a=pair.start_a,
                    start_b=pair.start_b,
                    duration=pair.duration,
                    output_mp4=out_mp4,
                    game_a=opts.game_a,
                    game_b=opts.game_b,
                    resolution="720p" if profile.low_resource else opts.output_resolution,
                    audio_mode=opts.audio_mode,
                    layout=opts.layout,
                    captions=cues,
                    caption_style=opts.caption_style,
                    zoom_events=zoom_evs,
                    meme_overlays=cmp_memes,
                    sfx_events=cmp_sfx,
                    callout_window=callout_win,
                    work_dir=clip_work,
                    force_cpu_encoder=use_cpu,
                    advanced=advanced,
                    watermark_path=opts.watermark_path,
                )
                break
            except Exception as exc:
                last_err = exc
                logger.warning("Compare render attempt %d failed for %s (%s)", attempt + 1, out_name, exc)
        if r_res is None:
            raise RuntimeError(f"Failed to render {out_name} after bounded retries: {last_err}")

        _emit(
            on_status,
            0.96,
            f"Validating {out_name} ({idx}/{len(pairs)})",
            stage="Validating output",
            completed_clips=len(rendered),
            requested_clips=len(pairs),
        )
        quality = review_mp4(
            out_mp4, clip_work, width=profile.output_width, height=profile.output_height,
            fps=profile.fps, expected_duration=pair.duration,
            caption_times=((cue.start, cue.end) for cue in cues or []),
            intentional_silence=r_res.audio_source_used == "muted",
        )
        if not _is_valid_compare_mp4(out_mp4):
            raise RuntimeError(f"Exported comparison clip failed MP4 validation: {out_name}")
        validation = None
        if advanced:
            validation = validate_advanced_mp4(out_mp4, pair.duration, profile.output_width, profile.output_height, profile.fps)
            validation["audio_levels"] = verify_audio_ceiling(out_mp4)
            lufs = validation["audio_levels"]["lufs"]
            if advanced.audio_enhancement and lufs is not None and abs(lufs + 14) > 1:
                record_job("warnings", "Decoded loudness missed the target band while preserving true-peak headroom.")
            validation["anchor_offset_delta"] = abs(pair.anchor_offset_a - pair.anchor_offset_b)
            validation["rendered_sync"] = measure_rendered_event_sync(
                out_mp4, r_res.layout, pair.anchor_offset_a, pair.anchor_offset_b, pair.duration,
            ) if abrupt else {"status": "gradual_event"}
            sync_delta = validation["rendered_sync"].get("delta_seconds")
            if sync_delta is not None and sync_delta > 0.5:
                record_job("warnings", "Rendered pane onsets differ by more than 0.5 seconds.")
            if validation["anchor_offset_delta"] > 0.5:
                record_job("warnings", "Matched source anchors are more than 0.5 seconds apart.")
            if r_res.captions_rendered:
                record_job("advanced_stages", "caption wrapping", unique=True)
                if advanced.caption_animation != "off":
                    record_job("advanced_stages", "caption animation", unique=True)
            if advanced.audio_enhancement:
                record_job("advanced_stages", "audio enhancement", unique=True)
            if advanced.noise_reduction:
                record_job("advanced_stages", "noise reduction", unique=True)
        _cleanup_compare_pngs(clip_work)

        meta_record = {
            **pair.to_dict(),
            "title": f"{opts.game_a} vs {opts.game_b}: {pair.category.replace('_', ' ').title()}",
            "output_mp4": str(out_mp4),
            "filename": out_name,
            "resolution": r_res.resolution,
            "encoder": r_res.encoder,
            "layout": r_res.layout,
            "audio_source_used": r_res.audio_source_used,
            "captions_rendered": r_res.captions_rendered,
            "quality_review": quality,
            "memes_rendered": r_res.memes_rendered,
            "sfx_rendered": r_res.sfx_rendered,
            "clip_type": "comparison",
            "advanced_editing_enabled": bool(advanced),
        }
        (clip_work / "compare_edl.json").write_text(json.dumps(
            {**meta_record, "branding_digest": watermark_digest(opts.watermark_path)}, indent=2,
        ), encoding="utf-8")
        record_job("clips", {
            **meta_record, "validation": validation,
            "caption_timings": [asdict(cue) for cue in cues or []],
            "audio_filter": audio_filter(advanced, pair.duration),
            "preset": advanced.preset if advanced else None,
            "protected_event": protected,
            "effect_budget": asdict(budget) if budget else None,
            "zoom_events": [asdict(event) for event in zoom_evs],
            "meme_overlays": [asdict(event) for event in cmp_memes],
            "sfx_events": [asdict(event) for event in cmp_sfx],
            "callout_window": callout_win,
        })
        rendered.append(meta_record)

    _emit(
        on_status,
        1.0,
        f"Completed {len(rendered)} comparison MP4 clip(s)",
        stage="Completed",
        completed_clips=len(rendered),
        requested_clips=len(pairs),
    )
    return {
        "status": "completed",
        "clips": rendered,
        "selection_note": sel_note,
        "events_a_count": len(events_a),
        "events_b_count": len(events_b),
    }
