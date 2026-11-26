"""Runtime hardware, FFmpeg, encoder, subtitle-filter, and Whisper capability probes."""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from functools import lru_cache
from typing import Any, Dict, List


@dataclass
class EnvironmentReport:
    os_name: str
    macos_version: str
    arch: str
    python_version: str
    ram_gb: float
    free_disk_gb: float
    ffmpeg_path: str
    ffprobe_path: str
    ffmpeg_version: str
    videotoolbox_available: bool
    libx264_available: bool
    selected_encoder: str
    has_libass: bool
    has_subtitles_filter: bool
    has_drawtext_filter: bool
    has_overlay_filter: bool
    has_zoompan_filter: bool
    mlx_whisper_available: bool
    faster_whisper_available: bool
    ytdlp_available: bool


def _run_cmd(cmd: List[str], timeout: int = 15) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)


def _get_ram_gb() -> float:
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGESIZE")
        if pages > 0 and page_size > 0:
            return round(pages * page_size / (1024 ** 3), 2)
    except (OSError, ValueError):
        pass
    try:
        res = _run_cmd(["sysctl", "-n", "hw.memsize"])
        if res.returncode == 0 and res.stdout.strip().isdigit():
            return round(int(res.stdout.strip()) / (1024 ** 3), 2)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return 8.0


def _get_free_disk_gb() -> float:
    try:
        usage = shutil.disk_usage("/")
        return round(usage.free / (1024 ** 3), 2)
    except Exception:
        return 0.0


def test_encoder(encoder: str) -> bool:
    """Actually test encoding a short 0.5s synthetic stream with `encoder`."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return False
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=black:s=256x256:r=30:d=0.5",
        "-c:v",
        encoder,
        "-pix_fmt",
        "yuv420p",
        "-f",
        "null",
        "-",
    ]
    try:
        res = _run_cmd(cmd, timeout=15)
        return res.returncode == 0
    except Exception:
        return False


def test_mlx_whisper_runtime() -> bool:
    """Verify mlx-whisper AND Apple Metal GPU are usable in the current runtime."""
    try:
        import mlx.core as mx
        import mlx_whisper  # noqa: F401

        _ = mx.default_device()
        # Run a tiny tensor op to verify Metal command buffer creation works
        arr = mx.zeros((4,))
        mx.eval(arr)
        return True
    except Exception:
        return False


def test_faster_whisper_runtime() -> bool:
    try:
        import faster_whisper  # noqa: F401

        return True
    except Exception:
        return False


@lru_cache(maxsize=1)
def probe_environment() -> EnvironmentReport:
    """Inspect system, FFmpeg filters/encoders, and transcription backends once."""
    ffmpeg = shutil.which("ffmpeg") or ""
    ffprobe = shutil.which("ffprobe") or ""

    ff_ver = ""
    filters_out = ""
    encoders_out = ""
    if ffmpeg:
        v_res = _run_cmd([ffmpeg, "-version"])
        ff_ver = v_res.stdout.splitlines()[0] if v_res.stdout else ""
        filters_out = _run_cmd([ffmpeg, "-filters"]).stdout
        encoders_out = _run_cmd([ffmpeg, "-encoders"]).stdout

    def _has_filter(name: str) -> bool:
        for line in filters_out.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1] == name:
                return True
        return False

    vt_ok = ("h264_videotoolbox" in encoders_out) and test_encoder("h264_videotoolbox")
    x264_ok = ("libx264" in encoders_out) and test_encoder("libx264")
    selected = "h264_videotoolbox" if vt_ok else ("libx264" if x264_ok else "")

    mac_ver = platform.mac_ver()[0] or ""
    try:
        import yt_dlp  # noqa: F401

        ytdlp_ok = True
    except Exception:
        ytdlp_ok = bool(shutil.which("yt-dlp"))

    return EnvironmentReport(
        os_name=platform.system(),
        macos_version=mac_ver,
        arch=platform.machine(),
        python_version=f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        ram_gb=_get_ram_gb(),
        free_disk_gb=_get_free_disk_gb(),
        ffmpeg_path=ffmpeg,
        ffprobe_path=ffprobe,
        ffmpeg_version=ff_ver,
        videotoolbox_available=vt_ok,
        libx264_available=x264_ok,
        selected_encoder=selected,
        has_libass=_has_filter("ass"),
        has_subtitles_filter=_has_filter("subtitles"),
        has_drawtext_filter=_has_filter("drawtext"),
        has_overlay_filter=_has_filter("overlay"),
        has_zoompan_filter=_has_filter("zoompan"),
        mlx_whisper_available=test_mlx_whisper_runtime(),
        faster_whisper_available=test_faster_whisper_runtime(),
        ytdlp_available=ytdlp_ok,
    )


def encoder_args(encoder: str, bitrate: str = "5M", crf: int = 21, preset: str = "veryfast") -> List[str]:
    if encoder == "h264_videotoolbox":
        return ["-c:v", "h264_videotoolbox", "-b:v", bitrate, "-allow_sw", "1"]
    return ["-c:v", "libx264", "-preset", preset, "-crf", str(crf)]


def probe_summary_dict() -> Dict[str, Any]:
    return asdict(probe_environment())
