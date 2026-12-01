"""FFmpeg vertical MP4 rendering with framing, zooms, shakes, GIF/PiP/cutaway memes, captions, and SFX."""
from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path
from typing import List, Optional

from .advanced_editing import AdvancedSettings, Transition, audio_filter
from .branding import add_watermark
from .config import RenderProfile
from .edl import MemeOverlayEvent, SfxEvent, ShakeEvent, ZoomEvent
from .effects import build_zoom_scale_expression
from .env_probe import encoder_args, probe_environment
from .framing import LayoutInfo, build_base_vertical_graph

logger = logging.getLogger("clipper.render")


def _probe_has_audio(path: Path) -> bool:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe or not path.exists():
        return False
    res = subprocess.run(
        [ffprobe, "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
        timeout=10,
    )
    return res.returncode == 0 and "audio" in res.stdout


def render_vertical_clip(
    source_video: Path,
    start: float,
    end: float,
    output_mp4: Path,
    profile: RenderProfile,
    layout_info: Optional[LayoutInfo] = None,
    caption_concat: Optional[Path] = None,
    caption_band_h: int = 200,
    zoom_events: Optional[List[ZoomEvent]] = None,
    shake_events: Optional[List[ShakeEvent]] = None,
    meme_overlays: Optional[List[MemeOverlayEvent]] = None,
    sfx_events: Optional[List[SfxEvent]] = None,
    has_audio: bool = True,
    force_cpu_encoder: bool = False,
    main_trim_dur: Optional[float] = None,
    advanced: AdvancedSettings | None = None,
    transitions: tuple[Transition, ...] = (),
    exposure_gamma: float | None = None,
    graphic_window: tuple[float, float] | None = None,
    watermark_path: str = "",
) -> str:
    """
    Render a vertical 9:16 MP4 clip with layout framing, smooth event zooms,
    subtle screen shakes, PNG/GIF/PiP/cutaway memes, captions, and anti-clipping SFX mix.
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found in PATH")

    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    dur = max(1.0, end - start)
    main_src_dur = max(1.0, min(dur, main_trim_dur or dur))
    w, h = profile.output_width, profile.output_height

    env = probe_environment()
    enc = "libx264" if force_cpu_encoder else (env.selected_encoder or "libx264")

    if layout_info is None:
        layout_info = LayoutInfo(layout="blurred_fit", src_width=1920, src_height=1080)

    all_memes = list(meme_overlays or [])
    cutaway = next((m for m in all_memes if m.mode == "cutaway"), None)
    overlay_memes = [m for m in all_memes if m is not cutaway]

    zoom_expr = build_zoom_scale_expression(zoom_events or [])
    filter_parts: List[str] = []
    base_graph, cap_center_y = build_base_vertical_graph(
        layout_info=layout_info,
        out_width=w,
        out_height=h,
        fps=profile.fps,
        zoom_expr=zoom_expr,
        preserve_gameplay=advanced is not None,
    )
    filter_parts.append(base_graph)
    v_label = "vbase"

    # Optional subtle screen shake on impact bursts
    shakes = shake_events or []
    if shakes:
        conds = "+".join(
            f"if(between(t,{sh.start:.2f},{sh.end:.2f}),{sh.intensity},0)"
            for sh in shakes
        )
        filter_parts.append(
            f"[{v_label}]pad=iw+32:ih+32:16:16:color=black,"
            f"crop={w}:{h}:'16+({conds})*sin(t*45)':'16+({conds})*cos(t*38)'[vshk]"
        )
        v_label = "vshk"

    extra_inputs: List[str] = []
    next_input_idx = 1
    meme_audio_labels: List[str] = []

    # Prepare base audio stream
    if has_audio:
        filter_parts.append(f"[0:a:0]asetpts=PTS-STARTPTS,aresample=44100:async=1:first_pts=0,aformat=channel_layouts=stereo[a_main_raw]")
    else:
        filter_parts.append(f"anullsrc=r=44100:cl=stereo:d={main_src_dur:.3f}[a_main_raw]")

    # Optional full-screen cutaway splice (maintaining exact final duration = dur)
    if cutaway is not None and cutaway.start < main_src_dur - 0.5:
        cut_at = cutaway.start
        cut_dur = round(cutaway.end - cutaway.start, 3)
        extra_inputs += ["-i", cutaway.asset_path]
        cut_i = next_input_idx
        next_input_idx += 1

        filter_parts.append(
            f"[{v_label}]split=2[vc_pre][vc_post];"
            f"[vc_pre]trim=start=0:end={cut_at:.3f},setpts=PTS-STARTPTS[vseg0];"
            f"[vc_post]trim=start={cut_at:.3f}:end={main_src_dur:.3f},setpts=PTS-STARTPTS[vseg2];"
            f"[{cut_i}:v]trim=start=0:end={cut_dur:.3f},setpts=PTS-STARTPTS,"
            f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,"
            f"fps={profile.fps},setsar=1,format=yuv420p[vseg1]"
        )

        cut_has_a = cutaway.has_audio and _probe_has_audio(Path(cutaway.asset_path))
        if cut_has_a:
            filter_parts.append(
                f"[{cut_i}:a]atrim=start=0:end={cut_dur:.3f},asetpts=PTS-STARTPTS,"
                f"aresample=44100,aformat=channel_layouts=stereo,volume=0.80,"
                f"afade=t=in:st=0:d=0.05,afade=t=out:st={max(0.05, cut_dur - 0.08):.3f}:d=0.08[aseg1]"
            )
        else:
            filter_parts.append(f"anullsrc=r=44100:cl=stereo:d={cut_dur:.3f}[aseg1]")

        filter_parts.append(
            f"[a_main_raw]asplit=2[ac_pre][ac_post];"
            f"[ac_pre]atrim=start=0:end={cut_at:.3f},asetpts=PTS-STARTPTS[aseg0];"
            f"[ac_post]atrim=start={cut_at:.3f}:end={main_src_dur:.3f},asetpts=PTS-STARTPTS[aseg2];"
            f"[vseg0][aseg0][vseg1][aseg1][vseg2][aseg2]concat=n=3:v=1:a=1[vcut][a_base]"
        )
        v_label = "vcut"
        main_audio_label = "a_base"
    else:
        main_audio_label = "a_main_raw"

    # Non-cutaway meme overlays: static PNG, animated GIF, or PiP video
    for m_idx, meme in enumerate(overlay_memes):
        m_dur = max(0.3, meme.end - meme.start)
        if meme.media_format == "gif":
            extra_inputs += ["-ignore_loop", "0", "-i", meme.asset_path]
        elif meme.media_format == "mp4":
            extra_inputs += ["-i", meme.asset_path]
        else:
            extra_inputs += ["-loop", "1", "-i", meme.asset_path]
        in_i = next_input_idx
        next_input_idx += 1

        m_scaled = f"m_sc_{m_idx}"
        v_next = f"vm_{m_idx}"

        if meme.media_format == "mp4":
            chain = f"[{in_i}:v]trim=start=0:end={m_dur:.3f},setpts=PTS-STARTPTS+{meme.start:.3f}/TB,scale={meme.width}:{meme.height}:force_original_aspect_ratio=decrease,pad={meme.width}:{meme.height}:(ow-iw)/2:(oh-ih)/2:color=black,pad=iw+6:ih+6:3:3:color=white@0.85,format=rgba"
            if meme.chroma_key:
                chain += ",colorkey=0x00FF00:0.25:0.10"
            filter_parts.append(f"{chain}[{m_scaled}]")
            if meme.has_audio and _probe_has_audio(Path(meme.asset_path)):
                delay_ms = max(0, int(round(meme.start * 1000)))
                a_lbl = f"ma_{m_idx}"
                filter_parts.append(
                    f"[{in_i}:a]atrim=start=0:end={m_dur:.3f},asetpts=PTS-STARTPTS,"
                    f"aresample=44100,aformat=channel_layouts=stereo,volume=0.35,"
                    f"afade=t=in:st=0:d=0.05,afade=t=out:st={max(0.05, m_dur - 0.08):.3f}:d=0.08,"
                    f"adelay={delay_ms}|{delay_ms}[{a_lbl}]"
                )
                meme_audio_labels.append(f"[{a_lbl}]")
        elif meme.media_format == "gif":
            filter_parts.append(
                f"[{in_i}:v]setpts=PTS-STARTPTS+{meme.start:.3f}/TB,scale={meme.width}:{meme.height}:force_original_aspect_ratio=decrease,format=rgba[{m_scaled}]"
            )
        else:
            filter_parts.append(
                f"[{in_i}:v]scale={meme.width}:{meme.height}:force_original_aspect_ratio=decrease,format=rgba[{m_scaled}]"
            )

        filter_parts.append(
            f"[{v_label}][{m_scaled}]overlay={meme.x}:{meme.y}:eof_action=pass:enable='between(t,{meme.start:.2f},{meme.end:.2f})'[{v_next}]"
        )
        v_label = v_next

    if exposure_gamma is not None:
        filter_parts.append(f"[{v_label}]eq=gamma={exposure_gamma:.3f}[vgraded]")
        v_label = "vgraded"
    for transition in transitions:
        filter_parts.append(
            f"[{v_label}]fade=t=in:st={transition.start:.3f}:d={transition.duration:.3f}[vtransition]"
        )
        v_label = "vtransition"
    if graphic_window:
        graphic_start, graphic_end = graphic_window
        filter_parts.append(
            f"[{v_label}]drawbox=x={int(w * 0.32)}:y={int(h * 0.29)}:w={int(w * 0.36)}:h=3:"
            f"color=0xC4A6FF@0.7:t=fill:enable='between(t,{graphic_start:.3f},{graphic_end:.3f})'[vgraphic]"
        )
        v_label = "vgraphic"

    # Synchronized RGBA caption track
    if caption_concat and caption_concat.exists():
        extra_inputs += ["-f", "concat", "-safe", "0", "-i", str(caption_concat)]
        in_i = next_input_idx
        next_input_idx += 1
        cap_y = max(0, min(h - caption_band_h, cap_center_y - caption_band_h // 2))
        filter_parts.append(f"[{in_i}:v]fps={profile.fps},format=rgba[cap_stream]")
        filter_parts.append(f"[{v_label}][cap_stream]overlay=0:{cap_y}:eof_action=pass,format=yuv420p[vout]")
    else:
        filter_parts.append(f"[{v_label}]format=yuv420p[vout]")

    # Audio mixing (dialogue + permitted video meme audio + SFX + anti-clipping limiter)
    sfx_list = sfx_events or []
    mix_labels = [f"[{main_audio_label}]"] + meme_audio_labels
    for s_idx, sfx in enumerate(sfx_list):
        extra_inputs += ["-i", sfx.asset_path]
        in_i = next_input_idx
        next_input_idx += 1
        delay_ms = max(0, int(round(sfx.time * 1000)))
        lbl = f"sfx_{s_idx}"
        filter_parts.append(
            f"[{in_i}:a]aresample=44100,aformat=channel_layouts=stereo,adelay={delay_ms}|{delay_ms},volume={sfx.gain:.2f}[{lbl}]"
        )
        mix_labels.append(f"[{lbl}]")

    if len(mix_labels) > 1:
        filter_parts.append(
            f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:dropout_transition=0:normalize=0,"
            f"{audio_filter(advanced, dur)}[aout]"
        )
    else:
        filter_parts.append(f"{mix_labels[0]}{audio_filter(advanced, dur)}[aout]")

    video_output = add_watermark(filter_parts, extra_inputs, next_input_idx, watermark_path, w)
    filter_complex = ";".join(filter_parts)

    def _build_cmd(use_encoder: str) -> List[str]:
        cmd = [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-ss",
            f"{start:.3f}",
            "-t",
            f"{main_src_dur:.3f}",
            "-i",
            str(source_video),
            *extra_inputs,
            "-filter_complex",
            filter_complex,
            "-map",
            video_output,
        ]
        cmd += ["-map", "[aout]", "-c:a", "aac", "-b:a", profile.audio_bitrate]

        cmd += [
            "-t",
            f"{dur:.3f}",
            "-r",
            str(profile.fps),
            "-fps_mode",
            "cfr",
            *encoder_args(
                use_encoder,
                bitrate=profile.video_bitrate,
                crf=profile.x264_crf,
                preset=profile.x264_preset,
            ),
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(output_mp4),
        ]
        return cmd

    res = subprocess.run(_build_cmd(enc), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    if res.returncode != 0 and enc == "h264_videotoolbox":
        logger.warning("h264_videotoolbox failed during render (%s); falling back to libx264", res.stderr.strip())
        enc = "libx264"
        res = subprocess.run(_build_cmd(enc), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)

    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg render failed ({enc}): {res.stderr.strip()}")
    return enc
