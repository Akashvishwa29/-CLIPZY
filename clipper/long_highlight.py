"""V2 Phase 7: Optional horizontal 16:9 highlight compilations with MP4 chapter markers."""
from __future__ import annotations

import logging
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .analyze import HighlightCandidate, analyze_video_highlights
from .branding import add_watermark, watermark_digest
from .captions import build_caption_cues, build_caption_overlay_track
from .clips import select_clips_with_report
from .config import DEFAULT_OUTPUT_ROOT, DEFAULT_WORK_ROOT, RenderProfile
from .env_probe import probe_environment
from .ingest import probe_local_video, validate_youtube_url
from .quality_review import review_mp4
from .render import _probe_has_audio
from .transcribe import TranscriptSegment, TranscriptionResult, WordTimestamp, extract_audio_wav, transcribe_audio

logger = logging.getLogger("clipper.long_highlight")


@dataclass
class LongHighlightOptions:
    segment_count: int = 4
    segment_duration: float = 20.0
    output_resolution: str = "1080p"  # "1080p" (1920x1080) or "720p" (1280x720)
    caption_language: str = "en"
    caption_style: str = "gaming"
    enable_captions: bool = True
    watermark_path: str = ""
    watermark_channel_id: str = ""
    title: str = ""
    low_resource: bool = False

    def validate(self) -> "LongHighlightOptions":
        if not (2 <= self.segment_count <= 12):
            raise ValueError("Long highlight segment count must be between 2 and 12.")
        if not (8.0 <= self.segment_duration <= 60.0):
            raise ValueError("Segment duration must be between 8 and 60 seconds.")
        if self.output_resolution not in {"1080p", "720p"}:
            raise ValueError("Output resolution must be '1080p' or '720p'.")
        return self


def _format_mmss(sec: float) -> str:
    total = max(0, int(round(sec)))
    mins, secs = divmod(total, 60)
    hrs, mins = divmod(mins, 60)
    return f"{hrs:02d}:{mins:02d}:{secs:02d}" if hrs else f"{mins:02d}:{secs:02d}"


def _build_ffmetadata(chapters: List[Dict[str, Any]], title: str) -> str:
    lines = [";FFMETADATA1"]
    if title:
        safe_title = title.replace("=", "\\=").replace("\n", " ")
        lines.append(f"title={safe_title}")
    for ch in chapters:
        start_ms = int(round(ch["start"] * 1000))
        end_ms = int(round(ch["end"] * 1000))
        label = str(ch["title"]).replace("=", "\\=").replace("\n", " ")
        lines.extend([
            "[CHAPTER]",
            "TIMEBASE=1/1000",
            f"START={start_ms}",
            f"END={max(start_ms + 100, end_ms)}",
            f"title={label}",
        ])
    return "\n".join(lines) + "\n"


def _remap_horizontal_transcript(
    spans: List[Dict[str, Any]],
    transcript: TranscriptionResult,
) -> TranscriptionResult:
    remapped: List[TranscriptSegment] = []
    for sp in spans:
        src_start = sp["source_start"]
        src_end = sp["source_end"]
        out_off = sp["start"] - src_start
        for seg in transcript.segments:
            if seg.end <= src_start or seg.start >= src_end:
                continue
            words_out = [
                WordTimestamp(
                    word=w.word,
                    start=max(sp["start"], w.start + out_off),
                    end=min(sp["end"], w.end + out_off),
                    confidence=w.confidence,
                )
                for w in (seg.words or [])
                if w.end > src_start and w.start < src_end
            ]
            remapped.append(
                TranscriptSegment(
                    start=max(sp["start"], seg.start + out_off),
                    end=min(sp["end"], seg.end + out_off),
                    text=seg.text,
                    words=words_out,
                )
            )
    return TranscriptionResult(
        segments=remapped,
        language=transcript.language,
        full_text=" ".join(s.text for s in remapped),
        backend=transcript.backend,
        model_name=transcript.model_name,
        has_word_timestamps=any(s.words for s in remapped),
    )


def run_long_highlight_pipeline(
    source: str | Path,
    output_dir: Optional[Path] = None,
    work_dir: Optional[Path] = None,
    options: Optional[LongHighlightOptions] = None,
    on_status: Optional[Callable[[float, str, str], None]] = None,
) -> Dict[str, Any]:
    """Compile top highlights chronologically into a horizontal 16:9 MP4 with chapters."""
    opts = (options or LongHighlightOptions()).validate()
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg is required.")

    use_720 = opts.low_resource or opts.output_resolution == "720p"
    out_w, out_h = (1280, 720) if use_720 else (1920, 1080)
    fps = 30
    profile = RenderProfile.from_flags(low_resource=opts.low_resource, output_resolution=opts.output_resolution)

    def _emit(pct: float, msg: str, stage: str) -> None:
        if on_status:
            on_status(pct, msg, stage)

    job_work = (work_dir or (DEFAULT_WORK_ROOT / f"long_{int(time.time())}")).resolve()
    job_out = (output_dir or (DEFAULT_OUTPUT_ROOT / "LongHighlights")).resolve()
    job_work.mkdir(parents=True, exist_ok=True)
    job_out.mkdir(parents=True, exist_ok=True)

    _emit(0.05, "Probing source video...", "Preparing video")
    if isinstance(source, Path) or (isinstance(source, str) and not source.strip().lower().startswith("http")):
        src_path = Path(source).expanduser().resolve()
        info = probe_local_video(src_path)
    else:
        from .ingest import fetch_youtube_replay

        safe_url = validate_youtube_url(str(source))
        info = fetch_youtube_replay(safe_url, job_work / "cache")

    has_audio = _probe_has_audio(info.path)
    wav_path = job_work / "audio_16k.wav"
    if has_audio:
        extract_audio_wav(info.path, wav_path)
        _emit(0.22, "Transcribing dialogue for chapters...", "Transcribing audio")
        transcript = transcribe_audio(
            wav_path=wav_path,
            cache_path=job_work / f"transcript_{opts.caption_language}.json",
            profile=profile,
            language_mode=opts.caption_language,
        )
    else:
        transcript = TranscriptionResult([], opts.caption_language, "", "none", "none", False)

    _emit(0.42, "Analyzing full timeline for compilation highlights...", "Finding highlights")
    candidates = analyze_video_highlights(
        video_path=info.path,
        wav_path=wav_path if has_audio and wav_path.exists() else None,
        transcript=transcript,
        duration=info.duration,
        profile=profile,
        on_progress=lambda p, m: _emit(0.42 + p * 0.20, m, "Finding highlights"),
    )
    if not candidates:
        candidates = [
            HighlightCandidate(
                start=max(0.0, t),
                end=min(info.duration, t + opts.segment_duration),
                main_event_time=min(info.duration, t + opts.segment_duration * 0.5),
                category="highlight",
                score=50.0,
                reason="Timeline interval sample",
                confidence=0.6,
            )
            for t in [i * max(8.0, info.duration / max(2, opts.segment_count)) for i in range(opts.segment_count)]
            if t < info.duration - 4.0
        ]

    eff_seg_dur = min(opts.segment_duration, max(8.0, (info.duration - 1.0) / max(1, opts.segment_count)))
    selected, selection_note = select_clips_with_report(
        candidates=candidates,
        transcript=transcript,
        video_duration=info.duration,
        max_clips=opts.segment_count,
        target_duration=eff_seg_dur,
        automatic_duration=False,
        min_score=0.0,
        clipping_mode="smart_auto",
    )
    if not selected:
        raise RuntimeError("Could not find enough valid highlight segments to build a long highlight video.")

    # Order highlights chronologically to tell a cohesive horizontal compilation story
    selected.sort(key=lambda c: c.start)
    chapters: List[Dict[str, Any]] = []
    timeline_pos = 0.0
    segment_files: List[Path] = []
    for idx, sc in enumerate(selected, start=1):
        seg_len = round(max(4.0, sc.end - sc.start), 3)
        seg_mp4 = job_work / f"seg_{idx:02d}.mp4"
        vf = (
            f"scale={out_w}:{out_h}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
            f"pad={out_w}:{out_h}:(ow-iw)/2:(oh-ih)/2:color=#090B12,fps={fps},setsar=1,format=yuv420p"
        )
        cmd = [
            ffmpeg, "-y", "-hide_banner", "-v", "error",
            "-ss", f"{sc.start:.3f}", "-t", f"{seg_len:.3f}", "-i", str(info.path),
        ]
        if not has_audio:
            cmd += ["-f", "lavfi", "-i", f"anullsrc=r=44100:cl=stereo:d={seg_len:.3f}"]
        cmd += ["-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "aac", "-ar", "44100", "-ac", "2", "-shortest", str(seg_mp4)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if res.returncode != 0 or not seg_mp4.exists():
            raise RuntimeError(f"Failed rendering highlight segment {idx}: {res.stderr[-250:]}")
        segment_files.append(seg_mp4)
        ch_title = (sc.title or f"Highlight {idx} ({sc.category})").strip()
        chapters.append({
            "index": idx,
            "title": ch_title,
            "timestamp": _format_mmss(timeline_pos),
            "start": round(timeline_pos, 3),
            "end": round(timeline_pos + seg_len, 3),
            "source_start": round(sc.start, 2),
            "source_end": round(sc.end, 2),
        })
        timeline_pos += seg_len

    _emit(0.76, "Stitching chapters, captions, and final 16:9 master...", "Rendering MP4")
    concat_txt = job_work / "concat_list.txt"
    concat_txt.write_text("\n".join(f"file '{p.as_posix()}'" for p in segment_files) + "\n", encoding="utf-8")
    joined_mp4 = job_work / "joined_raw.mp4"
    res_cat = subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(joined_mp4)],
        capture_output=True, text=True, timeout=180,
    )
    if res_cat.returncode != 0 or not joined_mp4.exists():
        raise RuntimeError(f"Failed concatenating highlight segments: {res_cat.stderr[-250:]}")

    # Optional horizontal captions & channel watermark + embedded MP4 chapters
    remapped_tr = _remap_horizontal_transcript(chapters, transcript)
    cues = build_caption_cues(remapped_tr, 0.0, timeline_pos, max_chars=44, max_block_sec=2.6) if opts.enable_captions else []
    cap_track = (
        build_caption_overlay_track(remapped_tr, 0.0, timeline_pos, job_work, frame_width=out_w, style=opts.caption_style, cues_override=cues)
        if cues
        else None
    )

    ffmeta_path = job_work / "chapters.ffmeta"
    comp_title = opts.title.strip() or f"{info.title or 'Gameplay'} — Long Highlight Compilation"
    ffmeta_path.write_text(_build_ffmetadata(chapters, comp_title), encoding="utf-8")

    out_mp4 = job_out / "long_highlight_01.mp4"
    env = probe_environment()
    enc = "libx264" if opts.low_resource else (env.selected_encoder or "libx264")
    enc_args = (
        ["-c:v", "h264_videotoolbox", "-b:v", "6500k", "-maxrate", "9500k", "-bufsize", "13000k"]
        if enc == "h264_videotoolbox"
        else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]
    )

    inputs = ["-i", str(joined_mp4), "-i", str(ffmeta_path)]
    filters: List[str] = ["[0:v]setpts=PTS-STARTPTS[vin]"]
    v_cur = "[vin]"
    next_idx = 2
    if cap_track is not None:
        ffconcat_cap, _band_h = cap_track
        inputs += ["-f", "concat", "-safe", "0", "-i", str(ffconcat_cap)]
        filters.append(f"{v_cur}[{next_idx}:v]overlay=0:H-h-{max(24, int(out_h * 0.04))}:shortest=1[vcaps]")
        v_cur = "[vcaps]"
        next_idx += 1

    if opts.watermark_path and Path(opts.watermark_path).is_file():
        filters.append(f"{v_cur}null[vout]")
        v_map = add_watermark(filters, inputs, next_idx, opts.watermark_path, out_w)
    else:
        v_map = v_cur

    cmd_final = [
        ffmpeg, "-y", "-hide_banner", "-v", "error",
        *inputs,
        "-filter_complex", ";".join(filters),
        "-map", v_map, "-map", "0:a:0",
        "-map_metadata", "1",
        *enc_args,
        "-r", str(fps), "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
        "-movflags", "+faststart",
        "-t", f"{timeline_pos:.3f}",
        str(out_mp4),
    ]
    res_fin = subprocess.run(cmd_final, capture_output=True, text=True, timeout=240)
    if res_fin.returncode != 0 or not out_mp4.exists():
        raise RuntimeError(f"Failed assembling horizontal highlight master: {res_fin.stderr[-300:]}")

    _emit(0.92, "Reviewing output quality and chapters...", "Validating output")
    quality = review_mp4(
        out_mp4,
        job_work / "quality_review",
        width=out_w,
        height=out_h,
        fps=fps,
        expected_duration=timeline_pos,
        caption_times=[(c.start, c.end) for c in cues],
        intentional_silence=not has_audio,
    )
    chapters_text = "\n".join(f"{c['timestamp']} {c['title']}" for c in chapters)
    return {
        "clip_id": "long_highlight_01",
        "clip_type": "long_highlight",
        "title": comp_title,
        "output_mp4": str(out_mp4),
        "duration": round(timeline_pos, 2),
        "resolution": f"{out_w}x{out_h}",
        "encoder": enc,
        "chapters": chapters,
        "chapters_text": chapters_text,
        "watermark_digest": watermark_digest(opts.watermark_path) if opts.watermark_path else "",
        "quality_review": quality,
        "selection_note": selection_note,
    }
