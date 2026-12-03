"""Local + authorized YouTube replay ingestion with live progress, audio-first mode, and cancellation."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import numpy as np

from .cloud_blob import cloud_streaming_enabled
from .config import SUPPORTED_VIDEO_EXTS

logger = logging.getLogger("clipper.ingest")

_YT_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "youtu.be",
    "www.youtu.be",
}

_DL_RE = re.compile(
    r"\[download\]\s+([\d.]+)%(?:\s+of\s+~?\s*([\d.]+\S+))?(?:.*?at\s+(\S+))?(?:.*?ETA\s+(\S+))?"
)


class JobCancelled(RuntimeError):
    """Raised when the user cancels a running job."""


class YouTubeRetrievalError(RuntimeError):
    """A stable, user-facing retrieval failure with no raw downloader diagnostics."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def _youtube_failure(diagnostics: str) -> YouTubeRetrievalError:
    errors = [line for line in diagnostics.splitlines() if line.lstrip().startswith("ERROR:")]
    text = ("\n".join(errors) if errors else diagnostics).lower().replace("’", "'")
    reason = None
    # Bot messages also contain "sign in". Classify them before account errors.
    if any(marker in text for marker in ("not a bot", "not a robot", "captcha", "unusual traffic", "bot verification")):
        code = "bot_verification"
        message = "YouTube requested bot verification. Clipzy stopped this URL retrieval."
    elif re.search(r"\bdrm\b|digital rights management", text):
        code = "restricted"
        message = "YouTube reports that this source is DRM-protected."
    elif re.search(r"\b(?:http(?: error)?|server returned)\D*(?:403|429)\b|too many requests|rate limit|"
                   r"not available in your country|geo.restrict|blocked in your country|forbidden", text):
        code = "restricted"
        message = "YouTube denied or rate-limited this request. Clipzy stopped retrieval."
    elif re.search(r"confirm your age|age[ -]restricted|age verification", text):
        code = "authentication_required"
        message = "YouTube requires age verification for this video."
        reason = "age_verification"
    elif re.search(r"sign[ -]in|log[ -]in|authenticat|private video|members.only|"
                   r"http(?: error)?\D*401\b|\bunauthorized\b", text):
        code = "authentication_required"
        message = "YouTube requires an authorized account for this video."
    elif "timed out" in text:
        code = "retrieval_failed"
        message = "YouTube retrieval timed out. Check your connection or use a local copy."
    elif "video unavailable" in text:
        code = "unavailable"
        message = "YouTube reports that this video is unavailable. Check the link or ask the owner for an authorized copy."
    else:
        code = "retrieval_failed"
        message = "Clipzy could not retrieve this YouTube video. Check the link and that the replay is available."

    logger.warning("YouTube retrieval stopped: category=%s reason=%s", code, reason or code)
    message += " For your own upload, export it from YouTube Studio. In Upload Video, choose an authorized MP4 or paste its cloud download link."
    return YouTubeRetrievalError(code, message)


@dataclass
class VideoInfo:
    path: Path
    title: str
    duration: float
    width: int
    height: int
    fps: float
    has_audio: bool
    video_codec: str
    audio_codec: str
    source_url: Optional[str] = None
    heatmap: Optional[List[Dict[str, float]]] = None


def is_url(source: str) -> bool:
    s = source.strip()
    return s.startswith("http://") or s.startswith("https://")


def validate_youtube_url(url: str) -> str:
    """Validate an HTTP(S) YouTube URL without bypassing any access controls."""
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Paste a valid YouTube link or select a local video.")
    host = parsed.netloc.lower()
    if host not in _YT_HOSTS:
        raise ValueError(
            "Use an authorized YouTube replay URL without embedded credentials or select a local video."
        )
    if host in ("youtu.be", "www.youtu.be") and len(parsed.path.strip("/")) < 5:
        raise ValueError("Incomplete youtu.be link. Please paste the full YouTube video URL.")
    if "youtube.com" in host and not (
        parsed.path == "/watch" or parsed.path.startswith(("/shorts/", "/live/"))
    ):
        raise ValueError("URL does not look like a YouTube video or replay link.")
    return cleaned


def _parse_fps(rate_str: str) -> float:
    if not rate_str or rate_str == "0/0":
        return 30.0
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        try:
            d = float(den)
            return round(float(num) / d, 3) if d > 0 else 30.0
        except ValueError:
            return 30.0
    try:
        return float(rate_str)
    except ValueError:
        return 30.0


def probe_local_video(video_path: str | Path) -> VideoInfo:
    """Validate a local video file and extract stream metadata via ffprobe."""
    p = Path(video_path).expanduser().resolve()
    if not p.exists() or not p.is_file():
        raise FileNotFoundError(f"Video file not found: {video_path}")
    if p.suffix.lower() not in SUPPORTED_VIDEO_EXTS:
        raise ValueError(
            f"Unsupported video format '{p.suffix}'. Supported: {sorted(SUPPORTED_VIDEO_EXTS)}"
        )

    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("ffprobe not found in PATH")

    cmd = [
        ffprobe,
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-of",
        "json",
        str(p),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    if res.returncode != 0:
        raise ValueError(f"Invalid or unreadable video file: {res.stderr.strip()}")

    try:
        data = json.loads(res.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Failed to parse ffprobe output for {p.name}") from exc

    streams = data.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not v_stream:
        raise ValueError(f"No video stream found in {p.name}")

    fmt_dur = float(data.get("format", {}).get("duration") or 0.0)
    v_dur = float(v_stream.get("duration") or 0.0)
    duration = fmt_dur if fmt_dur > 0 else v_dur
    if duration <= 0:
        raise ValueError(f"Video has invalid duration ({duration}s): {p.name}")

    width = int(v_stream.get("width") or 0)
    height = int(v_stream.get("height") or 0)
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid video dimensions ({width}x{height}): {p.name}")

    fps = _parse_fps(v_stream.get("avg_frame_rate") or v_stream.get("r_frame_rate") or "30/1")
    return VideoInfo(
        path=p,
        title=p.stem,
        duration=round(duration, 3),
        width=width,
        height=height,
        fps=fps,
        has_audio=a_stream is not None,
        video_codec=str(v_stream.get("codec_name") or ""),
        audio_codec=str(a_stream.get("codec_name") or "") if a_stream else "",
    )


def youtube_runtime_status() -> dict[str, str | bool | None]:
    packages = {}
    for key, package in (("yt_dlp", "yt-dlp"), ("ejs", "yt-dlp-ejs")):
        try:
            packages[key] = version(package)
        except PackageNotFoundError:
            packages[key] = None
    return {
        **packages,
        "mode": "cloud" if cloud_streaming_enabled() else "local",
        "node_available": bool(shutil.which("node")),
        "ffmpeg_available": bool(shutil.which("ffmpeg")),
        "ffprobe_available": bool(shutil.which("ffprobe")),
    }


def _ytdlp_cmd() -> List[str]:
    socket_timeout = "15" if cloud_streaming_enabled() else "30"
    cmd = [
        sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-plugin-dirs",
        "--no-warnings", "--no-playlist", "--socket-timeout", socket_timeout,
        "--extractor-retries", "0", "--retries", "0", "--fragment-retries", "0",
        "--abort-on-unavailable-fragments",
    ]
    if shutil.which("node"):
        cmd += ["--js-runtimes", "node"]
    return cmd


def _run_cancellable(
    cmd: List[str],
    on_line: Optional[Callable[[str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    timeout: int = 3600,
) -> Tuple[int, str]:
    """Stream progress, enforcing the deadline even when a child holds stdout open."""
    deadline = time.monotonic() + timeout
    isolated = os.name == "posix"
    with subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        encoding="utf-8", errors="replace", bufsize=1, start_new_session=isolated,
    ) as proc:
        finished = threading.Event()
        timed_out = threading.Event()
        lines: List[str] = []

        def stop_processes() -> None:
            try:
                if isolated:
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
            except ProcessLookupError:
                pass

        def watch() -> None:
            while not finished.is_set():
                if cancel_event and cancel_event.is_set():
                    stop_processes()
                    return
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out.set()
                    stop_processes()
                    return
                finished.wait(min(remaining, 0.25))

        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        try:
            assert proc.stdout is not None
            for raw in proc.stdout:
                line = raw.strip()
                if line:
                    lines.append(line)
                    if len(lines) > 20:
                        lines.pop(0)
                    if on_line:
                        on_line(line)
            rc = proc.wait()
        except BaseException:
            stop_processes()
            raise
        finally:
            finished.set()
            watcher.join()

    if cancel_event and cancel_event.is_set():
        raise JobCancelled("Job cancelled by user.")
    if timed_out.is_set():
        raise _youtube_failure("timed out")
    return rc, "\n".join(lines)


def _parse_heatmap(info: Dict[str, Any]) -> Optional[List[Dict[str, float]]]:
    heatmap_raw = info.get("heatmap")
    if isinstance(heatmap_raw, list) and heatmap_raw:
        return [
            {
                "start": float(item.get("start_time", 0.0)),
                "end": float(item.get("end_time", 0.0)),
                "value": float(item.get("value", 0.0)),
            }
            for item in heatmap_raw
        ]
    return None


def probe_youtube_metadata(url: str) -> Dict[str, Any]:
    """Validate source availability and fetch metadata via yt-dlp without bypassing controls."""
    cleaned = validate_youtube_url(url)
    fields = "id,title,duration,is_live,live_status,filesize_approx,heatmap,width,height,fps"
    cmd = _ytdlp_cmd() + ["--skip-download", "--print", f"%(.{{{fields}}})j", cleaned]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
    except subprocess.TimeoutExpired as exc:
        raise _youtube_failure("timed out") from exc

    if res.returncode != 0:
        raise _youtube_failure(f"{res.stderr}\n{res.stdout}")

    try:
        info = json.loads(res.stdout.strip().splitlines()[-1])
    except Exception as exc:
        raise RuntimeError("Could not parse YouTube metadata JSON. Try selecting a local video file.") from exc

    is_live = bool(info.get("is_live")) or info.get("live_status") == "is_live"
    if is_live:
        raise ValueError(
            "This stream is currently live. Real-time livestream recording is not supported in this version; "
            "please use a finished replay URL or a local video file."
        )
    if info.get("live_status") == "post_live":
        raise ValueError(
            "This livestream ended recently and YouTube is still processing the replay. "
            "Try again later or select a local video file."
        )
    return info


def _stream_ytdlp_download(
    cmd: List[str],
    label: str,
    on_progress: Optional[Callable[[float, str], None]],
    cancel_event: Optional[threading.Event],
) -> None:
    def _on_line(line: str) -> None:
        if not on_progress:
            return
        if line.startswith("[Merger]") or line.startswith("[Fixup"):
            on_progress(0.98, f"{label}: finalizing media...")
            return
        m = _DL_RE.search(line)
        if m:
            pct = max(0.0, min(1.0, float(m.group(1)) / 100.0))
            parts = [x for x in (m.group(2), m.group(3), m.group(4) and f"ETA {m.group(4)}") if x and x != "Unknown"]
            extra = f" ({' · '.join(parts)})" if parts else ""
            on_progress(pct, f"{label}: {pct * 100:.0f}%{extra}")

    rc, tail = _run_cancellable(cmd, on_line=_on_line, cancel_event=cancel_event, timeout=3600)
    if rc != 0:
        raise _youtube_failure(tail)


def download_youtube_audio(
    url: str,
    info: Dict[str, Any],
    cache_root: Path,
    on_progress: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Path:
    """Download only the audio track for long YouTube replays (fast audio-first workflow)."""
    url = validate_youtube_url(url)
    vid_id = re.sub(r"[^A-Za-z0-9_-]", "_", str(info.get("id") or "video"))
    vid_dir = cache_root / f"yt_{vid_id}"
    vid_dir.mkdir(parents=True, exist_ok=True)
    existing = [p for p in vid_dir.glob("audio_src.*") if p.suffix not in (".part", ".ytdl") and p.stat().st_size > 10_000]
    if existing:
        return existing[0]

    cmd = _ytdlp_cmd() + [
        "--newline",
        "--concurrent-fragments",
        "8",
        "-f",
        "bestaudio[ext=m4a]/bestaudio",
        "-o",
        str(vid_dir / "audio_src.%(ext)s"),
        url.strip(),
    ]
    _stream_ytdlp_download(cmd, "Downloading YouTube audio", on_progress, cancel_event)
    files = [p for p in vid_dir.glob("audio_src.*") if p.suffix not in (".part", ".ytdl")]
    if not files:
        raise RuntimeError("YouTube audio download produced no file. Try a local video file instead.")
    return files[0]


def fetch_youtube_section(
    url: str,
    start: float,
    end: float,
    out_mp4: Path,
    full_wav_16k: np.ndarray,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[Path, float]:
    """
    Download only [start-3s, end+3s] in up to 1080p quality for a selected clip,
    returning `(section_path, aligned_start_in_source_timeline)`.
    """
    url = validate_youtube_url(url)
    if out_mp4.exists() and out_mp4.stat().st_size > 20_000:
        # Read sidecar offset if already aligned
        off_file = out_mp4.with_suffix(".offset")
        if off_file.exists():
            return out_mp4, float(off_file.read_text(encoding="utf-8").strip())

    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    req_start = max(0.0, start - 3.0)
    req_dur = (end - req_start) + 3.5

    fmt = (
        "bestvideo[ext=mp4][vcodec^=avc1][height<=1080]+bestaudio[ext=m4a]/"
        "bestvideo[ext=mp4][height<=1080]+bestaudio[ext=m4a]/best[ext=mp4]/best"
    )
    try:
        g_res = subprocess.run(
            _ytdlp_cmd() + ["-g", "-f", fmt, url],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
    except subprocess.TimeoutExpired as exc:
        raise _youtube_failure("timed out") from exc
    urls = [u.strip() for u in g_res.stdout.splitlines() if u.strip().startswith("http")]
    if g_res.returncode != 0 or not urls:
        raise _youtube_failure(g_res.stderr)

    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    cmd = [ffmpeg, "-y", "-v", "error", "-ss", f"{req_start:.3f}", "-i", urls[0]]
    if len(urls) > 1:
        cmd += ["-ss", f"{req_start:.3f}", "-i", urls[1], "-map", "0:v:0", "-map", "1:a:0"]
    cmd += ["-t", f"{req_dur:.3f}", "-c", "copy", "-avoid_negative_ts", "make_zero", str(out_mp4)]

    rc, err = _run_cancellable(cmd, cancel_event=cancel_event, timeout=300)
    if rc != 0 or not out_mp4.exists() or out_mp4.stat().st_size < 10_000:
        # Fallback: yt-dlp --download-sections
        out_mp4.unlink(missing_ok=True)
        failure = _youtube_failure(err)
        if failure.code != "retrieval_failed":
            raise failure
        fb_cmd = _ytdlp_cmd() + [
            "-f",
            fmt,
            "--download-sections",
            f"*{req_start:.2f}-{req_start + req_dur:.2f}",
            "--merge-output-format",
            "mp4",
            "-o",
            str(out_mp4),
            url.strip(),
        ]
        rc2, err2 = _run_cancellable(fb_cmd, cancel_event=cancel_event, timeout=300)
        if rc2 != 0 or not out_mp4.exists() or out_mp4.stat().st_size < 10_000:
            out_mp4.unlink(missing_ok=True)
            raise _youtube_failure(err2 or err)

    aligned = _align_section_to_audio(out_mp4, req_start, full_wav_16k)
    out_mp4.with_suffix(".offset").write_text(f"{aligned:.4f}", encoding="utf-8")
    return out_mp4, aligned


def _align_section_to_audio(section_mp4: Path, estimate: float, full_wav_16k: np.ndarray) -> float:
    """Align stream-copied keyframe start against full 16kHz mono audio via FFT cross-correlation."""
    sr = 16000
    pr = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=start_time", "-of", "csv=p=0", str(section_mp4)],
        capture_output=True,
        text=True,
    )
    try:
        a_start = max(0.0, float(pr.stdout.strip().splitlines()[0]))
    except Exception:
        a_start = 0.0
    fallback = max(0.0, estimate - a_start)

    t_in = a_start + 0.3
    snip_sec = 6.0
    res = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{t_in:.3f}", "-i", str(section_mp4), "-t", str(snip_sec), "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"],
        capture_output=True,
    )
    if res.returncode != 0 or not res.stdout:
        return fallback
    snip = np.frombuffer(res.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    if len(snip) < sr * 2 or float(np.abs(snip).mean()) < 1e-4:
        return fallback

    center = fallback + t_in
    w0 = max(0, int((center - 4.0) * sr))
    w1 = min(len(full_wav_16k), int((center + 4.0) * sr) + len(snip))
    win = full_wav_16k[w0:w1]
    if len(win) <= len(snip):
        return fallback

    n_fft = 1 << int(np.ceil(np.log2(len(win) + len(snip))))
    corr = np.fft.irfft(np.fft.rfft(win, n_fft) * np.conj(np.fft.rfft(snip, n_fft)), n_fft)[: len(win) - len(snip) + 1]
    csum = np.concatenate([[0.0], np.cumsum(win.astype(np.float64) ** 2)])
    energy = np.sqrt(np.maximum(1e-12, csum[len(snip) :] - csum[: len(win) - len(snip) + 1])) * (np.linalg.norm(snip) + 1e-9)
    score = corr / energy
    lag = int(np.argmax(score))
    if score[lag] < 0.45:
        return fallback
    return max(0.0, round((w0 + lag) / sr - t_in, 4))


def fetch_youtube_replay(
    url: str,
    cache_root: Path,
    info: Optional[Dict[str, Any]] = None,
    on_progress: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> VideoInfo:
    """
    Download an authorized YouTube replay (<=20 min) to internal cache with live progress.
    Preserves source quality up to 1080p H.264/MP4 for final rendering.
    """
    url = validate_youtube_url(url)
    info = info or probe_youtube_metadata(url)
    vid_id = re.sub(r"[^A-Za-z0-9_-]", "_", str(info.get("id") or "video"))
    vid_dir = cache_root / f"yt_{vid_id}"
    vid_dir.mkdir(parents=True, exist_ok=True)
    target_mp4 = vid_dir / "source.mp4"

    if not target_mp4.exists() or target_mp4.stat().st_size < 10_000:
        fmt = (
            "bestvideo[ext=mp4][vcodec^=avc1][height<=1080]+bestaudio[ext=m4a]/"
            "bestvideo[ext=mp4][height<=1080]+bestaudio[ext=m4a]/best[ext=mp4]/best"
        )
        cmd = _ytdlp_cmd() + [
            "--newline",
            "--concurrent-fragments",
            "8",
            "-f",
            fmt,
            "--merge-output-format",
            "mp4",
            "-o",
            str(target_mp4),
            url.strip(),
        ]
        _stream_ytdlp_download(cmd, "Downloading YouTube video", on_progress, cancel_event)
        if not target_mp4.exists():
            raise RuntimeError("YouTube download produced no MP4 file. Try selecting a local video file.")

    v_info = probe_local_video(target_mp4)
    v_info.title = str(info.get("title") or v_info.title)
    v_info.source_url = url.strip()
    v_info.heatmap = _parse_heatmap(info)
    return v_info
