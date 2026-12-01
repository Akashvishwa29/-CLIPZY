"""Modular FFmpeg comparison MP4 renderer (Top/Bottom, Before/After, Side-by-Side, Smart Auto, zooms, memes, SFX, audio)."""
from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from PIL import Image, ImageDraw

from .captions import CaptionCue, build_advanced_caption_track, _load_font, render_caption_png
import numpy as np

from .advanced_editing import AdvancedSettings, audio_filter
from .branding import add_watermark
from .config import RenderProfile
from .edl import MemeOverlayEvent, SfxEvent, ZoomEvent
from .effects import build_zoom_scale_expression
from .env_probe import encoder_args, probe_environment

logger = logging.getLogger("clipper.compare_render")

VALID_COMPARE_LAYOUTS = {"top_bottom", "before_after", "side_by_side", "smart_auto"}
VALID_COMPARE_AUDIO_MODES = {"auto", "video_a", "video_b", "switch", "muted"}


@dataclass
class CompareRenderResult:
    output_mp4: Path
    layout: str
    resolution: str
    duration: float
    encoder: str
    audio_source_used: str
    captions_rendered: bool
    memes_rendered: int = 0
    sfx_rendered: int = 0


def _probe_stream_info(path: Path) -> Tuple[int, int, bool]:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe or not path.exists():
        return 1920, 1080, False
    res = subprocess.run(
        [ffprobe, "-v", "error", "-show_streams", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if res.returncode != 0:
        return 1920, 1080, False
    import json

    data = json.loads(res.stdout or "{}")
    w, h, has_audio = 1920, 1080, False
    for st in data.get("streams", []):
        if st.get("codec_type") == "video":
            w = int(st.get("width") or w)
            h = int(st.get("height") or h)
        elif st.get("codec_type") == "audio":
            has_audio = True
    return w, h, has_audio


def render_game_label_png(
    label_text: str,
    out_path: Path,
    frame_width: int = 1080,
    accent_rgb: Tuple[int, int, int] = (139, 92, 246),
) -> Path:
    """Render a crisp transparent RGBA game label badge PNG (e.g. 'GTA V' or 'GTA VI')."""
    text = (label_text or "Game").strip()[:32]
    font_size = max(24, int(frame_width * 0.032))
    font = _load_font(font_size, needs_devanagari=False, style="bold")
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    tw = probe.textlength(text, font=font)
    bbox = probe.textbbox((0, 0), text, font=font)
    th = bbox[3] - bbox[1]

    pad_x = max(18, int(frame_width * 0.02))
    pad_y = 10
    badge_w = min(frame_width - 32, int(tw + pad_x * 2 + 16))
    badge_h = int(th + pad_y * 2 + 8)
    badge_w += badge_w % 2
    badge_h += badge_h % 2

    img = Image.new("RGBA", (badge_w, badge_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle(
        (0, 0, badge_w - 1, badge_h - 1),
        radius=12,
        fill=(9, 11, 18, 215),
        outline=(*accent_rgb, 245),
        width=3,
    )
    draw.rectangle((10, 10, 16, badge_h - 10), fill=(*accent_rgb, 255))
    tx = 24
    ty = (badge_h - th) / 2.0 - bbox[1]
    draw.text((tx, ty), text, font=font, fill=(248, 250, 252, 255))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)
    return out_path


def render_anchor_callout_png(
    label_text: str,
    out_path: Path,
    frame_width: int = 1080,
) -> Path:
    """Render a small non-intrusive callout pill used around synchronized comparison moments."""
    text = (label_text or "SYNC MOMENT").upper()[:26]
    font_size = max(20, int(frame_width * 0.024))
    font = _load_font(font_size, needs_devanagari=False, style="bold")
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    tw = probe.textlength(text, font=font)
    bbox = probe.textbbox((0, 0), text, font=font)
    th = bbox[3] - bbox[1]
    w_box = min(frame_width - 40, int(tw + 44))
    h_box = int(th + 20)
    w_box += w_box % 2
    h_box += h_box % 2
    im = Image.new("RGBA", (w_box, h_box), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, w_box - 1, h_box - 1), radius=999, fill=(139, 92, 246, 225), outline=(250, 204, 21, 245), width=3)
    d.text(((w_box - tw) / 2.0, (h_box - th) / 2.0 - bbox[1]), text, font=font, fill=(255, 255, 255, 255))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    im.save(out_path)
    return out_path


def _build_compare_caption_track(
    cues: List[CaptionCue],
    clip_duration: float,
    work_dir: Path,
    frame_width: int,
    style: str = "gaming",
) -> Optional[Tuple[Path, int]]:
    """Render comparison CaptionCue PNGs + ffconcat manifest spanning [0, clip_duration]."""
    if not cues:
        return None
    band_h = max(140, int(frame_width * 0.18) // 2 * 2)
    cap_dir = work_dir / "compare_captions"
    cap_dir.mkdir(parents=True, exist_ok=True)

    blank_png = cap_dir / "blank.png"
    Image.new("RGBA", (frame_width, band_h), (0, 0, 0, 0)).save(blank_png)

    lines = ["ffconcat version 1.0"]
    cursor = 0.0
    for idx, cue in enumerate(cues):
        cs = max(cursor, float(cue.start))
        ce = min(clip_duration, float(cue.end))
        if ce - cs < 0.1:
            continue
        if cs > cursor + 0.02:
            lines.append(f"file '{blank_png.as_posix()}'")
            lines.append(f"duration {cs - cursor:.3f}")
        png_p = render_caption_png(
            words=cue.words,
            active_idx=cue.active_idx,
            out_path=cap_dir / f"cue_{idx:04d}.png",
            frame_width=frame_width,
            band_height=band_h,
            style=style,
        )
        lines.append(f"file '{png_p.as_posix()}'")
        lines.append(f"duration {ce - cs:.3f}")
        cursor = ce

    if cursor == 0.0:
        return None
    if cursor < clip_duration - 0.02:
        lines.append(f"file '{blank_png.as_posix()}'")
        lines.append(f"duration {clip_duration - cursor:.3f}")
    lines.append(f"file '{blank_png.as_posix()}'")

    concat_path = cap_dir / "captions.ffconcat"
    concat_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return concat_path, band_h


def _resolve_smart_layout(w_a: int, h_a: int, w_b: int, h_b: int) -> str:
    """Select the cleanest tested vertical layout from actual source orientations."""
    if h_a > w_a and h_b > w_b:
        return "side_by_side"
    return "top_bottom"


def render_comparison_clip(
    video_a_path: Path,
    video_b_path: Path,
    start_a: float,
    start_b: float,
    duration: float,
    output_mp4: Path,
    game_a: str = "GTA V",
    game_b: str = "GTA VI",
    resolution: str = "1080p",
    audio_mode: str = "auto",
    layout: str = "top_bottom",
    captions: Optional[List[CaptionCue]] = None,
    caption_text: Optional[str] = None,
    caption_style: str = "gaming",
    zoom_events: Optional[List[ZoomEvent]] = None,
    meme_overlays: Optional[List[MemeOverlayEvent]] = None,
    sfx_events: Optional[List[SfxEvent]] = None,
    callout_window: Optional[Tuple[float, float, str]] = None,
    work_dir: Optional[Path] = None,
    force_cpu_encoder: bool = False,
    advanced: AdvancedSettings | None = None,
    fps: int = 30,
    watermark_path: str = "",
) -> CompareRenderResult:
    """
    Combine two source video segments into a ready-to-publish vertical 9:16 comparison MP4.
    Supports `top_bottom`, `before_after`, `side_by_side`, and `smart_auto` layouts,
    unstretched aspect preservation, zooms, callouts, memes, SFX, and smart audio switching.
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found in PATH")
    if layout not in VALID_COMPARE_LAYOUTS:
        raise ValueError(f"Unsupported comparison layout '{layout}'.")
    if audio_mode not in VALID_COMPARE_AUDIO_MODES:
        raise ValueError(f"Unsupported audio_mode '{audio_mode}'.")

    dur = max(2.0, float(duration))
    res_key = "720p" if resolution == "720p" else "1080p"
    profile = RenderProfile.from_flags(low_resource=(res_key == "720p"), output_resolution=res_key)
    w, h = profile.output_width, profile.output_height
    half_h = (h // 2) // 2 * 2
    half_w = (w // 2) // 2 * 2

    wa, ha, has_a_audio = _probe_stream_info(video_a_path)
    wb, hb, has_b_audio = _probe_stream_info(video_b_path)

    eff_layout = _resolve_smart_layout(wa, ha, wb, hb) if layout == "smart_auto" else layout

    if audio_mode == "muted":
        chosen_audio = "muted"
    elif audio_mode == "video_a":
        chosen_audio = "video_a" if has_a_audio else "muted"
    elif audio_mode == "video_b":
        chosen_audio = "video_b" if has_b_audio else "muted"
    elif audio_mode == "switch" or (audio_mode == "auto" and eff_layout == "before_after"):
        if has_a_audio and has_b_audio:
            chosen_audio = "switch"
        elif has_a_audio:
            chosen_audio = "video_a"
        elif has_b_audio:
            chosen_audio = "video_b"
        else:
            chosen_audio = "muted"
    else:  # auto simultaneous
        chosen_audio = "video_a" if has_a_audio else ("video_b" if has_b_audio else "muted")

    env = probe_environment()
    enc = "libx264" if force_cpu_encoder else (env.selected_encoder or "libx264")
    output_mp4.parent.mkdir(parents=True, exist_ok=True)

    tmp_cleanup: Optional[tempfile.TemporaryDirectory] = None
    if work_dir is None:
        tmp_cleanup = tempfile.TemporaryDirectory(prefix="compare_render_")
        wdir = Path(tmp_cleanup.name)
    else:
        wdir = work_dir
        wdir.mkdir(parents=True, exist_ok=True)

    try:
        lbl_a = render_game_label_png(game_a, wdir / "label_a.png", frame_width=w, accent_rgb=(139, 92, 246))
        lbl_b = render_game_label_png(game_b, wdir / "label_b.png", frame_width=w, accent_rgb=(56, 189, 248))

        effective_cues = list(captions or [])
        if not effective_cues and caption_text:
            effective_cues = [
                CaptionCue(start=0.4, end=max(2.0, dur - 0.5), words=caption_text.split(), active_idx=None)
            ]
        if advanced:
            cap_res = build_advanced_caption_track(
                effective_cues, dur, wdir / "compare_captions", w, caption_style, advanced.caption_animation,
            )
        else:
            cap_res = _build_compare_caption_track(effective_cues, dur, wdir, frame_width=w, style=caption_style)

        def _fit_panel(inp_idx: int, pw: int, ph: int, seg_dur: float, seg_off: float, out_lbl: str) -> str:
            return (
                f"[{inp_idx}:v]trim=start={seg_off:.3f}:end={seg_off + seg_dur:.3f},setpts=PTS-STARTPTS,fps={fps},setsar=1,split=2[{out_lbl}_s0][{out_lbl}_s1];"
                f"[{out_lbl}_s0]scale={pw}:{ph}:force_original_aspect_ratio=increase,"
                f"crop={pw}:{ph},boxblur=20:2,eq=brightness=-0.10[{out_lbl}_bg];"
                f"[{out_lbl}_s1]scale={pw}:{ph}:force_original_aspect_ratio=decrease[{out_lbl}_fg];"
                f"[{out_lbl}_bg][{out_lbl}_fg]overlay=(W-w)/2:(H-h)/2,setsar=1[{out_lbl}]"
            )

        filter_parts: List[str] = []
        extra_inputs: List[str] = [
            "-loop", "1", "-i", str(lbl_a),
            "-loop", "1", "-i", str(lbl_b),
        ]
        next_idx = 4

        if eff_layout == "top_bottom":
            filter_parts.append(_fit_panel(0, w, half_h, dur, 0.0, "top_p"))
            filter_parts.append(_fit_panel(1, w, half_h, dur, 0.0, "bot_p"))
            filter_parts.append(
                f"[top_p][bot_p]vstack=inputs=2,drawbox=x=0:y={half_h - 2}:w={w}:h=4:color=#8B5CF6@0.85:t=fill[stacked]"
            )
            filter_parts.append("[stacked][2:v]overlay=22:22[with_la]")
            filter_parts.append(f"[with_la][3:v]overlay=22:{half_h + 22}[v_labeled]")
            cap_center_y = half_h
            seg_a_dur = dur
            seg_b_dur = dur
            seg_b_src_off = 0.0
        elif eff_layout == "side_by_side":
            filter_parts.append(_fit_panel(0, half_w, h, dur, 0.0, "left_p"))
            filter_parts.append(_fit_panel(1, half_w, h, dur, 0.0, "right_p"))
            filter_parts.append(
                f"[left_p][right_p]hstack=inputs=2,drawbox=x={half_w - 2}:y=0:w=4:h={h}:color=#8B5CF6@0.85:t=fill[stacked]"
            )
            filter_parts.append("[stacked][2:v]overlay=20:28[with_la]")
            filter_parts.append(f"[with_la][3:v]overlay={half_w + 20}:28[v_labeled]")
            cap_center_y = int(h * 0.78)
            seg_a_dur = dur
            seg_b_dur = dur
            seg_b_src_off = 0.0
        else:  # before_after: A first half -> smooth xfade -> B second half, preserving exact total dur
            trans_d = min(0.40, dur * 0.08)
            half_dur = round(dur / 2.0, 3)
            # With xfade overlap = trans_d, len_a + len_b - trans_d == dur -> len_a = half_dur + trans_d/2, len_b = dur - half_dur + trans_d/2
            len_a = round(half_dur + trans_d / 2.0, 3)
            len_b = round(dur - half_dur + trans_d / 2.0, 3)
            seg_b_src_off = max(0.0, round(half_dur - trans_d / 2.0, 3))
            filter_parts.append(_fit_panel(0, w, h, len_a, 0.0, "ba_a"))
            filter_parts.append(_fit_panel(1, w, h, len_b, seg_b_src_off if dur >= len_b + seg_b_src_off else 0.0, "ba_b"))
            xf_offset = round(len_a - trans_d, 3)
            filter_parts.append(f"[ba_a][ba_b]xfade=transition=slideleft:duration={trans_d:.3f}:offset={xf_offset:.3f}[xf]")
            filter_parts.append(f"[xf][2:v]overlay=24:28:enable='lt(t,{half_dur:.2f})'[with_la]")
            filter_parts.append(f"[with_la][3:v]overlay=24:28:enable='gte(t,{half_dur:.2f})'[v_labeled]")
            cap_center_y = int(h * 0.79)
            seg_a_dur = half_dur
            seg_b_dur = dur - half_dur

        v_cur = "v_labeled"

        # Optional subtle smart zoom around synchronized comparison anchor
        if zoom_events:
            z_expr = build_zoom_scale_expression(zoom_events)
            filter_parts.append(
                f"[{v_cur}]scale=w='trunc(iw*({z_expr})/2)*2':h='trunc(ih*({z_expr})/2)*2':eval=frame,"
                f"crop={w}:{h}:'(iw-{w})/2':'(ih-{h})/2'[vz]"
            )
            v_cur = "vz"

        # Optional anchor comparison callout badge
        if callout_window is not None:
            cs, ce, ctext = callout_window
            co_png = render_anchor_callout_png(ctext, wdir / "callout.png", frame_width=w)
            extra_inputs += ["-loop", "1", "-i", str(co_png)]
            co_i = next_idx
            next_idx += 1
            co_y = max(120, cap_center_y - 140)
            filter_parts.append(
                f"[{v_cur}][{co_i}:v]overlay=(W-w)/2:{co_y}:eof_action=pass:enable='between(t,{cs:.2f},{ce:.2f})'[vco]"
            )
            v_cur = "vco"

        # Dynamic meme overlays (PNG / GIF) kept unobtrusive
        memes_list = list(meme_overlays or [])
        for m_idx, meme in enumerate(memes_list):
            if meme.media_format == "gif":
                extra_inputs += ["-ignore_loop", "0", "-i", meme.asset_path]
                m_chain = f"[{next_idx}:v]setpts=PTS-STARTPTS+{meme.start:.3f}/TB,scale={meme.width}:{meme.height}:force_original_aspect_ratio=decrease,format=rgba[cm_{m_idx}]"
            else:
                extra_inputs += ["-loop", "1", "-i", meme.asset_path]
                m_chain = f"[{next_idx}:v]scale={meme.width}:{meme.height}:force_original_aspect_ratio=decrease,format=rgba[cm_{m_idx}]"
            next_idx += 1
            filter_parts.append(m_chain)
            filter_parts.append(
                f"[{v_cur}][cm_{m_idx}]overlay={meme.x}:{meme.y}:eof_action=pass:enable='between(t,{meme.start:.2f},{meme.end:.2f})'[vm_{m_idx}]"
            )
            v_cur = f"vm_{m_idx}"

        # Synchronized captions overlay
        if cap_res is not None:
            cap_concat, cap_band_h = cap_res
            extra_inputs += ["-f", "concat", "-safe", "0", "-i", str(cap_concat)]
            cap_y = max(0, min(h - cap_band_h, cap_center_y - cap_band_h // 2))
            filter_parts.append(f"[{next_idx}:v]fps={fps},format=rgba[cap_s]")
            filter_parts.append(f"[{v_cur}][cap_s]overlay=0:{cap_y}:eof_action=pass,format=yuv420p[vout]")
            next_idx += 1
        else:
            filter_parts.append(f"[{v_cur}]format=yuv420p[vout]")

        # Clean Audio Pipeline + Contextual SFX mixing + Anti-Clipping Limiter
        if chosen_audio == "video_a":
            filter_parts.append(
                f"[0:a:0]atrim=start=0:end={dur:.3f},asetpts=PTS-STARTPTS,"
                f"aresample=44100:async=1:first_pts=0,aformat=channel_layouts=stereo[a_base]"
            )
        elif chosen_audio == "video_b":
            filter_parts.append(
                f"[1:a:0]atrim=start=0:end={dur:.3f},asetpts=PTS-STARTPTS,"
                f"aresample=44100:async=1:first_pts=0,aformat=channel_layouts=stereo[a_base]"
            )
        elif chosen_audio == "switch":
            split_t = round(dur / 2.0, 3)
            fade_d = min(0.35, dur * 0.05)
            filter_parts.append(
                f"[0:a:0]atrim=start=0:end={split_t + fade_d / 2:.3f},asetpts=PTS-STARTPTS,aresample=44100,aformat=channel_layouts=stereo[as0];"
                f"[1:a:0]atrim=start={max(0.0, split_t - fade_d / 2):.3f}:end={dur:.3f},asetpts=PTS-STARTPTS,aresample=44100,aformat=channel_layouts=stereo[as1];"
                f"[as0][as1]acrossfade=d={fade_d:.2f}:c1=tri:c2=tri,atrim=0:{dur:.3f},asetpts=PTS-STARTPTS[a_base]"
            )
        else:
            filter_parts.append(f"anullsrc=r=44100:cl=stereo:d={dur:.3f}[a_base]")

        sfx_list = [] if advanced and audio_mode == "muted" else list(sfx_events or [])
        if sfx_list:
            mix_lbls = ["[a_base]"]
            for s_idx, sfx in enumerate(sfx_list):
                extra_inputs += ["-i", sfx.asset_path]
                delay_ms = max(0, int(round(sfx.time * 1000)))
                lbl = f"csfx_{s_idx}"
                filter_parts.append(
                    f"[{next_idx}:a]aresample=44100,aformat=channel_layouts=stereo,adelay={delay_ms}|{delay_ms},volume={sfx.gain:.2f}[{lbl}]"
                )
                mix_lbls.append(f"[{lbl}]")
                next_idx += 1
            filter_parts.append(
                f"{''.join(mix_lbls)}amix=inputs={len(mix_lbls)}:duration=first:dropout_transition=0:normalize=0,"
                f"{audio_filter(advanced, dur)}[aout]"
            )
        else:
            filter_parts.append(f"[a_base]{audio_filter(advanced, dur)}[aout]")

        video_output = add_watermark(filter_parts, extra_inputs, next_idx, watermark_path, w)
        filter_complex = ";".join(filter_parts)

        def _build_cmd(use_enc: str) -> List[str]:
            return [
                ffmpeg, "-y", "-v", "error",
                "-ss", f"{max(0.0, start_a):.3f}", "-t", f"{dur + 0.6:.3f}", "-i", str(video_a_path),
                "-ss", f"{max(0.0, start_b):.3f}", "-t", f"{dur + 0.6:.3f}", "-i", str(video_b_path),
                *extra_inputs,
                "-filter_complex", filter_complex,
                "-map", video_output,
                "-map", "[aout]",
                "-t", f"{dur:.3f}",
                *encoder_args(use_enc, bitrate=profile.video_bitrate, crf=profile.x264_crf, preset=profile.x264_preset),
                "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", profile.audio_bitrate,
                "-movflags", "+faststart",
                str(output_mp4),
            ]

        res = subprocess.run(_build_cmd(enc), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        if res.returncode != 0 and enc == "h264_videotoolbox":
            logger.warning("h264_videotoolbox failed during comparison render (%s); falling back to libx264", res.stderr.strip())
            enc = "libx264"
            res = subprocess.run(_build_cmd(enc), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)

        if res.returncode != 0:
            raise RuntimeError(f"Comparison FFmpeg render failed ({enc}): {res.stderr.strip()}")

        return CompareRenderResult(
            output_mp4=output_mp4,
            layout=eff_layout,
            resolution=f"{w}x{h}",
            duration=round(dur, 2),
            encoder=enc,
            audio_source_used=chosen_audio,
            captions_rendered=cap_res is not None,
            memes_rendered=len(memes_list),
            sfx_rendered=len(sfx_list),
        )
    finally:
        if tmp_cleanup is not None:
            tmp_cleanup.cleanup()


def measure_rendered_event_sync(
    path: Path, layout: str, offset_a: float, offset_b: float, duration: float,
) -> dict:
    """Inspect visible motion onsets in both panes around the protected abrupt event."""
    if layout == "before_after":
        return {"status": "sequential_layout"}
    start = max(0.0, min(offset_a, offset_b) - 0.8)
    end = min(duration, max(offset_a, offset_b) + 0.8)
    width, height, fps = 90, 160, 30
    frames = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-i", str(path), "-t", f"{end - start:.3f}",
         "-an", "-vf", f"fps={fps},scale={width}:{height},format=gray",
         "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True, check=True, timeout=15,
    )
    data = np.frombuffer(frames.stdout, dtype=np.uint8).reshape(-1, height, width)
    if len(data) < 4:
        return {"status": "insufficient_frames"}

    if layout == "top_bottom":
        regions = (data[:, 26:54, 18:72], data[:, 106:134, 18:72])
    else:
        regions = (data[:, 68:92, 6:39], data[:, 68:92, 51:84])

    measured = []
    for region, anchor in zip(regions, (offset_a, offset_b)):
        differences = np.abs(np.diff(region.astype(np.int16), axis=0)).mean(axis=(1, 2))
        clock = start + (np.arange(len(differences)) + 1) / fps
        near = np.flatnonzero(np.abs(clock - anchor) <= 0.5)
        if not len(near):
            return {"status": "insufficient_frames"}
        threshold = max(4.0, np.median(differences) * 2.5, np.max(differences[near]) * 0.52)
        peaks = near[differences[near] >= threshold]
        if not len(peaks):
            return {"status": "no_reliable_visual_onset"}
        measured.append(float(clock[peaks[0]]))

    delta = round(abs(measured[0] - measured[1]), 3)
    return {"status": "measured", "pane_offsets": [round(t, 3) for t in measured], "delta_seconds": delta}
