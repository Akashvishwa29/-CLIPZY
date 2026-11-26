"""Phase 1 tests: Comparison MP4 renderer validation (1080p, 720p, mixed formats, no audio, frames)."""
from __future__ import annotations

import json
import math
import subprocess
import wave
from pathlib import Path

import cv2
import numpy as np

from clipper.captions import CaptionCue
from clipper.compare_render import render_comparison_clip


def _make_synthetic_source(
    out_mp4: Path,
    width: int,
    height: int,
    fps: int,
    duration: float,
    bg_bgr: tuple[int, int, int],
    accent_bgr: tuple[int, int, int],
    with_audio: bool = True,
    tone_hz: float = 220.0,
) -> Path:
    if out_mp4.exists() and out_mp4.stat().st_size > 20_000:
        return out_mp4
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    n_frames = int(duration * fps)
    extra_audio = []
    wav_path = out_mp4.with_suffix(".wav")
    if with_audio:
        sr = 16000
        t = np.linspace(0, duration, int(sr * duration), endpoint=False)
        sig = (0.25 * np.sin(2 * np.pi * tone_hz * t)).astype(np.float32)
        with wave.open(str(wav_path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes((sig * 32767.0).astype(np.int16).tobytes())
        extra_audio = ["-i", str(wav_path), "-c:a", "aac", "-b:a", "96k"]

    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{width}x{height}", "-r", str(fps), "-i", "-",
        *extra_audio,
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24", "-pix_fmt", "yuv420p",
        "-t", f"{duration:.2f}",
        str(out_mp4),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    assert proc.stdin is not None
    for idx in range(n_frames):
        frame = np.full((height, width, 3), bg_bgr, dtype=np.uint8)
        cx = int(width * 0.5 + math.sin(idx / fps * 2.0) * (width * 0.2))
        cy = height // 2
        cv2.circle(frame, (cx, cy), max(24, min(width, height) // 7), accent_bgr, -1)
        proc.stdin.write(frame.tobytes())
    proc.stdin.close()
    assert proc.wait(timeout=60) == 0
    wav_path.unlink(missing_ok=True)
    return out_mp4


def _ffprobe_verify(mp4: Path, expected_w: int, expected_h: int, expected_dur: float) -> dict:
    assert mp4.exists() and mp4.stat().st_size > 20_000
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(mp4)],
        capture_output=True,
        text=True,
        check=True,
    )
    info = json.loads(res.stdout)
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    a = next(s for s in info["streams"] if s["codec_type"] == "audio")
    assert v["codec_name"] == "h264"
    assert a["codec_name"] == "aac"
    assert (int(v["width"]), int(v["height"])) == (expected_w, expected_h)
    num, den = v["avg_frame_rate"].split("/")
    assert abs(float(num) / float(den) - 30.0) < 0.5
    dur = float(info["format"]["duration"])
    assert abs(dur - expected_dur) <= 0.35, f"Expected ~{expected_dur}s, got {dur}s"

    # Full decode integrity check
    dec = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(mp4), "-f", "null", "-"],
        capture_output=True,
        text=True,
    )
    assert dec.returncode == 0, f"Decode check failed: {dec.stderr}"
    return info


def test_phase1_top_bottom_1080p_and_720p_mixed_sources(tmp_path: Path):
    src_a = _make_synthetic_source(
        tmp_path / "src_a_24fps_16x9_noaudio.mp4",
        width=1280,
        height=720,
        fps=24,
        duration=16.0,
        bg_bgr=(180, 70, 20),  # strong blue channel in BGR
        accent_bgr=(255, 220, 80),
        with_audio=False,
    )
    src_b = _make_synthetic_source(
        tmp_path / "src_b_60fps_4x5_audio.mp4",
        width=720,
        height=900,
        fps=60,
        duration=16.0,
        bg_bgr=(25, 130, 35),  # strong green channel in BGR
        accent_bgr=(90, 255, 160),
        with_audio=True,
        tone_hz=330.0,
    )

    out_1080 = tmp_path / "compare_1080.mp4"
    cues = [
        CaptionCue(start=0.5, end=3.5, words=["GTA", "V", "vs", "GTA", "VI"], active_idx=None),
        CaptionCue(start=3.8, end=7.2, words=["Compare", "both", "scenes"], active_idx=1),
    ]
    res1 = render_comparison_clip(
        video_a_path=src_a,
        video_b_path=src_b,
        start_a=1.0,
        start_b=2.0,
        duration=8.0,
        output_mp4=out_1080,
        game_a="GTA V",
        game_b="GTA VI",
        resolution="1080p",
        audio_mode="auto",
        captions=cues,
    )
    assert res1.resolution == "1080x1920"
    assert res1.audio_source_used == "video_b"  # automatically picked B since A lacks audio
    assert res1.captions_rendered is True
    _ffprobe_verify(out_1080, 1080, 1920, 8.0)

    # Inspect rendered frames: verify top half is blue-dominant (src_a) & bottom half is green-dominant (src_b)
    cap = cv2.VideoCapture(str(out_1080))
    cap.set(cv2.CAP_PROP_POS_MSEC, 2000)
    ok, frame = cap.read()
    cap.release()
    assert ok and frame is not None
    top_mean = frame[150:800, 100:980].mean(axis=(0, 1))   # B, G, R
    bot_mean = frame[1120:1760, 100:980].mean(axis=(0, 1))
    assert top_mean[0] > top_mean[1] + 20, f"Top pane should match src_a blue tone, got BGR={top_mean}"
    assert bot_mean[1] > bot_mean[0] + 20, f"Bottom pane should match src_b green tone, got BGR={bot_mean}"

    # 720p low-resource test with muted audio mode
    out_720 = tmp_path / "compare_720_muted.mp4"
    res2 = render_comparison_clip(
        video_a_path=src_a,
        video_b_path=src_b,
        start_a=0.5,
        start_b=0.5,
        duration=6.0,
        output_mp4=out_720,
        game_a="Game A",
        game_b="Game B",
        resolution="720p",
        audio_mode="muted",
        caption_text="Same situation. Different games.",
    )
    assert res2.resolution == "720x1280"
    assert res2.audio_source_used == "muted"
    _ffprobe_verify(out_720, 720, 1280, 6.0)
