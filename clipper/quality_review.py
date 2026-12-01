"""Measure exported MP4s locally and repair compatible delivery-format defects once."""
from __future__ import annotations

import json
import math
import re
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Iterable

_BLACK = re.compile(r"black_start:([\d.]+)\s+black_end:([\d.]+)")
_SILENCE = re.compile(r"silence_(start|end):\s*([\d.]+)")
_PEAK = re.compile(r"max_volume:\s*(-?(?:\d+(?:\.\d+)?|inf)) dB")


def _run(*args: str, timeout: int = 90) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def _media(path: Path) -> tuple[dict, dict, float]:
    result = _run("ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path), timeout=15)
    result.check_returncode()
    data = json.loads(result.stdout)
    video = next((stream for stream in data.get("streams", []) if stream.get("codec_type") == "video"), {})
    audio = next((stream for stream in data.get("streams", []) if stream.get("codec_type") == "audio"), {})
    return video, audio, float(data.get("format", {}).get("duration", 0))


def _format_issues(video: dict, audio: dict, width: int, height: int, fps: int) -> list[str]:
    rate = video.get("avg_frame_rate", "0/0")
    return [
        message for invalid, message in (
            (video.get("codec_name") != "h264", "Video is not H.264."),
            (audio.get("codec_name") != "aac", "Audio is missing or is not AAC."),
            ((video.get("width"), video.get("height")) != (width, height), "Unexpected frame dimensions."),
            (rate in ("0/0", "N/A") or Fraction(rate) != fps, "Unexpected frame rate."),
        ) if invalid
    ]


def _decode(path: Path, has_audio: bool, duration: float) -> dict:
    command = [
        "ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-v", "info", "-xerror",
        "-i", str(path), "-map", "0:v:0", "-map", "0:a:0?",
        "-vf", "scale=320:-2,blackdetect=d=0.5:pix_th=0.10",
    ]
    if has_audio:
        command += ["-af", "silencedetect=noise=-48dB:d=0.75,volumedetect"]
    result = _run(*command, "-f", "null", "-")
    black = [(float(start), float(end)) for start, end in _BLACK.findall(result.stderr)]
    silent = []
    opened = None
    for edge, time in _SILENCE.findall(result.stderr):
        if edge == "start":
            opened = float(time)
        elif opened is not None:
            silent.append((opened, float(time)))
            opened = None
    if opened is not None and duration > opened:
        silent.append((opened, duration))
    peak = _PEAK.search(result.stderr)
    return {
        "decoded": result.returncode == 0,
        "black_ranges": black,
        "silent_ranges": silent,
        "peak_dbfs": float(peak.group(1)) if peak and peak.group(1) != "-inf" else None,
    }


def _check_captions(cues: Iterable[tuple[float, float]], duration: float) -> dict:
    cues = list(cues)
    invalid = 0
    previous_end = 0.0
    for start, end in cues:
        if not (math.isfinite(start) and math.isfinite(end)
                and 0 <= start < end <= duration + 0.05 and start >= previous_end - 0.01):
            invalid += 1
        previous_end = end
    return {"planned_cues": len(cues), "invalid_cues": invalid}


def _repair(path: Path, width: int, height: int, fps: int, source_duration: float) -> bool:
    repaired = path.with_name(f".{path.stem}.repair.mp4")
    try:
        result = _run(
            "ffmpeg", "-nostdin", "-y", "-v", "error", "-xerror", "-i", str(path),
            "-map", "0:v:0", "-map", "0:a:0",
            "-vf", f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                   f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1",
            "-r", str(fps), "-fps_mode", "cfr", "-pix_fmt", "yuv420p", "-threads", "2",
            "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", "-movflags", "+faststart", str(repaired),
        )
        if result.returncode:
            return False
        video, audio, duration = _media(repaired)
        if (abs(duration - source_duration) <= 0.1 and not _format_issues(video, audio, width, height, fps)
                and _decode(repaired, bool(audio), duration)["decoded"]):
            repaired.replace(path)
            return True
        return False
    finally:
        repaired.unlink(missing_ok=True)


def review_mp4(
    path: Path, work: Path, *, width: int, height: int, fps: int, expected_duration: float,
    caption_times: Iterable[tuple[float, float]] = (), intentional_silence: bool = False,
) -> dict:
    """Return a public review summary. Keep measurements and the contact sheet in work storage."""
    work.mkdir(parents=True, exist_ok=True)
    sheet = work / "quality_contact_sheet.jpg"
    sheet.unlink(missing_ok=True)
    report: dict = {"status": "needs_review", "warnings": [], "repair": "not_needed"}
    warnings = report["warnings"]
    try:
        video, audio, duration = _media(path)
        issues = _format_issues(video, audio, width, height, fps)
        measurements = _decode(path, bool(audio), duration)
        if not measurements["decoded"]:
            warnings.append("FFmpeg could not decode the entire export.")
        if issues and video and audio and measurements["decoded"]:
            report["repair"] = "attempted"
            if _repair(path, width, height, fps, duration):
                report["repair"] = "succeeded"
                video, audio, duration = _media(path)
                issues = _format_issues(video, audio, width, height, fps)
                measurements = _decode(path, bool(audio), duration)
            else:
                report["repair"] = "failed"
        warnings.extend(issues)
        if not math.isfinite(duration) or duration <= 0 or abs(duration - expected_duration) > 0.25:
            warnings.append("Export duration differs from the selected duration.")
        if measurements["black_ranges"]:
            warnings.append("Black frames detected.")
        if measurements["silent_ranges"] and not intentional_silence:
            warnings.append("Low or silent audio detected.")
        peak = measurements["peak_dbfs"]
        if peak is not None and peak >= -0.1:
            warnings.append("Audio peak is near digital clipping.")
        timing = _check_captions(caption_times, duration)
        if timing["invalid_cues"]:
            warnings.append("Caption timing needs review.")
        if measurements["decoded"] and math.isfinite(duration) and duration > 0:
            contact = _run(
                "ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(path), "-an",
                "-vf", f"fps={6 / duration:.6f},scale=160:284:force_original_aspect_ratio=decrease,"
                       "pad=160:284:(ow-iw)/2:(oh-ih)/2,tile=3x2",
                "-frames:v", "1", "-update", "1", str(sheet), timeout=30,
            )
            if contact.returncode:
                sheet.unlink(missing_ok=True)
            if not sheet.is_file():
                warnings.append("The contact sheet could not be created.")
        report.update(
            duration=duration if math.isfinite(duration) else None,
            video={key: video.get(key) for key in ("codec_name", "width", "height", "avg_frame_rate")},
            audio_codec=audio.get("codec_name"), captions=timing, **measurements,
        )
        report["status"] = "needs_review" if warnings else "passed"
    except subprocess.CalledProcessError:
        warnings.append("FFprobe could not read the export.")
        report["decoded"] = False
    except (OSError, ValueError, TypeError, subprocess.SubprocessError, ZeroDivisionError):
        warnings.append("The local quality check could not finish.")
        report["status"] = "unavailable"
    report["contact_sheet"] = sheet.name if sheet.is_file() else None
    (work / "quality_report.json").write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    return _summary(report)


def _summary(report: dict) -> dict:
    summary = {key: report[key] for key in ("status", "warnings", "repair")}
    if "captions" in report:
        summary["metrics"] = {
            "black_seconds": round(sum(end - start for start, end in report["black_ranges"]), 2),
            "silent_seconds": round(sum(end - start for start, end in report["silent_ranges"]), 2),
            "peak_dbfs": report["peak_dbfs"],
            "invalid_caption_cues": report["captions"]["invalid_cues"],
        }
    return summary


def saved_quality_summary(work: Path) -> dict | None:
    try:
        report = json.loads((work / "quality_report.json").read_text(encoding="utf-8"))
        return _summary(report)
    except (OSError, ValueError, KeyError, TypeError):
        return None
