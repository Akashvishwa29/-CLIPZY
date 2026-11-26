"""Generate an original synthetic gameplay + speech + facecam test video for automated verification."""
from __future__ import annotations

import math
import subprocess
import tempfile
import wave
from pathlib import Path

import cv2
import numpy as np


def _synthesize_speech_wav(text: str, out_wav: Path) -> bool:
    """Use macOS `say` to generate real spoken PCM16 16kHz mono WAV."""
    try:
        aiff_path = out_wav.with_suffix(".aiff")
        r1 = subprocess.run(["say", "-o", str(aiff_path), text], capture_output=True, timeout=25)
        if r1.returncode != 0 or not aiff_path.exists():
            return False
        r2 = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(aiff_path), "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(out_wav)],
            capture_output=True,
            timeout=20,
        )
        aiff_path.unlink(missing_ok=True)
        return r2.returncode == 0 and out_wav.exists()
    except Exception:
        return False


def _read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        pcm = w.readframes(w.getnframes())
    return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0


def generate_synthetic_gameplay_video(out_path: Path, duration: float = 115.0, fps: int = 30) -> Path:
    """
    Create a 1280x720 MP4 with:
    - Loading black frames at 0-2s
    - Moving gameplay elements throughout
    - Major visual+audio highlight bursts at t=24s and t=80s
    - Spoken English narration via macOS `say` (for real Whisper transcription)
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists() and out_path.stat().st_size > 100_000:
        return out_path

    sr = 16000
    n_samples = int(duration * sr)
    audio = np.zeros(n_samples, dtype=np.float32)

    # Subtle ambient background tone
    t_arr = np.arange(n_samples, dtype=np.float32) / sr
    audio += 0.01 * np.sin(2 * np.pi * 110.0 * t_arr)

    speech_events = [
        (5.0, "Alright everyone, we are cruising down the highway in the game right now."),
        (17.5, "Wait, hold on, why is that police truck turning right toward us?"),
        (23.5, "Oh no! Watch out! Massive crash into the helicopter! That was insane!"),
        (33.0, "Okay, that was wild, let us keep driving down the street carefully."),
        (52.0, "Nothing crazy happening yet, just checking the map and steering straight."),
        (73.0, "Wait wait wait, look at that ramp ahead! Full speed right now!"),
        (79.5, "No way! We cleared the entire building! What an unbelievable stunt!"),
        (90.0, "Alright, landing smoothly on the other side. That is definitely a clip."),
    ]

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        synthesized = 0
        for idx, (ts, text) in enumerate(speech_events):
            wav_file = tmp / f"speech_{idx}.wav"
            if _synthesize_speech_wav(text, wav_file):
                synthesized += 1
                seg = _read_wav(wav_file)
                s_idx = int(ts * sr)
                e_idx = min(n_samples, s_idx + len(seg))
                gain = 0.90 if ts in (23.5, 79.5) else 0.65
                audio[s_idx:e_idx] += gain * seg[: e_idx - s_idx]
        if synthesized == 0:
            raise RuntimeError("macOS `say` failed to synthesize any speech segments")

        # Add synthesized impact bursts at t=24.0s and t=80.0s
        for peak_t in (24.0, 80.0):
            s_idx = int(peak_t * sr)
            burst_len = int(1.2 * sr)
            bt = np.arange(burst_len, dtype=np.float32) / sr
            env = np.exp(-bt * 4.0)
            noise = np.random.default_rng(int(peak_t)).normal(0, 0.35, burst_len).astype(np.float32)
            thump = 0.45 * np.sin(2 * np.pi * 75.0 * bt) * env
            e_idx = min(n_samples, s_idx + burst_len)
            audio[s_idx:e_idx] += (noise * env + thump)[: e_idx - s_idx]

        audio = np.clip(audio, -0.95, 0.95)
        wav_all = tmp / "full_audio.wav"
        with wave.open(str(wav_all), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes((audio * 32767.0).astype(np.int16).tobytes())

        # Stream raw BGR frames to FFmpeg to build video + mux audio cleanly
        w_px, h_px = 1280, 720
        total_frames = int(duration * fps)
        cmd = [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-s",
            f"{w_px}x{h_px}",
            "-r",
            str(fps),
            "-i",
            "-",
            "-i",
            str(wav_all),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-shortest",
            str(out_path),
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        assert proc.stdin is not None

        for f in range(total_frames):
            t = f / fps
            frame = np.zeros((h_px, w_px, 3), dtype=np.uint8)
            if t < 2.0:
                # Intentional black loading screen
                proc.stdin.write(frame.tobytes())
                continue

            is_peak = (23.5 <= t <= 26.0) or (79.5 <= t <= 82.0)
            # Dynamic road / horizon background
            frame[:, :] = (32, 38, 52) if not is_peak else (45, 30, 85)
            cv2.rectangle(frame, (0, 0), (w_px, 260), (85, 60, 40) if not is_peak else (30, 50, 140), -1)

            # Moving grid lines for motion signal
            scroll = int((t * (420 if is_peak else 140)) % 120)
            for y in range(260, h_px, 60):
                cv2.line(frame, (0, y), (w_px, y), (70, 80, 95), 2)
            for x in range(-scroll, w_px, 120):
                cv2.line(frame, (x, 260), (x - 160, h_px), (90, 100, 115), 2)

            # Player car box
            car_x = int(580 + 180 * math.sin(t * (3.5 if is_peak else 0.8)))
            car_y = 470 + int(30 * math.cos(t * 2.0))
            cv2.rectangle(frame, (car_x, car_y), (car_x + 120, car_y + 70), (30, 190, 255), -1)
            cv2.rectangle(frame, (car_x + 10, car_y + 10), (car_x + 110, car_y + 35), (220, 245, 255), -1)

            # Flash/explosion circles on highlight peaks
            if is_peak:
                rad = int(40 + ((t * 10) % 10) * 14)
                cv2.circle(frame, (car_x + 60, car_y), rad, (0, 140, 255), 8)
                cv2.putText(frame, "CRASH!", (450, 200), cv2.FONT_HERSHEY_SIMPLEX, 2.5, (0, 220, 255), 6)

            # HUD bar (must stay visible in non-cropped gameplay)
            cv2.rectangle(frame, (30, h_px - 70), (330, h_px - 25), (20, 20, 20), -1)
            cv2.putText(frame, f"SCORE: {int(t * 100):05d}", (45, h_px - 38), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (80, 255, 120), 2)

            proc.stdin.write(frame.tobytes())

        proc.stdin.close()
        ret = proc.wait(timeout=120)
        if ret != 0:
            raise RuntimeError(f"Failed generating synthetic test video (ffmpeg exit {ret})")
    return out_path


def generate_long_synthetic_gameplay_video(out_path: Path, duration: float = 290.0, fps: int = 30) -> Path:
    """
    Create a 290s 1280x720 MP4 with 6 distinct highlight peaks at t=24, 72, 120, 168, 216, 264s
    so 5x40s and 3x30s non-overlapping clip tests have plenty of genuine candidate moments.
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists() and out_path.stat().st_size > 200_000:
        return out_path

    sr = 16000
    n_samples = int(duration * sr)
    audio = np.zeros(n_samples, dtype=np.float32)
    t_arr = np.arange(n_samples, dtype=np.float32) / sr
    audio += 0.01 * np.sin(2 * np.pi * 110.0 * t_arr)

    peak_times = [24.0, 72.0, 120.0, 168.0, 216.0, 264.0]
    lines = [
        (6.0, "Cruising down the city road, searching for action in the game."),
        (23.5, "Oh no! Watch out! Massive crash into the police helicopter!"),
        (52.0, "Continuing smoothly down the coast highway right now."),
        (71.5, "Wait wait wait! No way! We cleared the entire bridge stunt!"),
        (100.0, "Checking the map and turning toward the mountain tunnel."),
        (119.5, "Boom! That truck just exploded right in front of us! Insane!"),
        (148.0, "Driving carefully past the downtown intersection."),
        (167.5, "What?! Look at that crazy jump off the skyscraper roof!"),
        (196.0, "Steering around the curve at medium speed."),
        (215.5, "Haha! Epic fail! We flipped upside down into the fountain!"),
        (244.0, "Heading toward the final checkpoint near the pier."),
        (263.5, "Clutch finish! Unbelievable landing right on the target!"),
    ]

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        synthesized = 0
        for idx, (ts, text) in enumerate(lines):
            wav_file = tmp / f"long_sp_{idx}.wav"
            if _synthesize_speech_wav(text, wav_file):
                synthesized += 1
                seg = _read_wav(wav_file)
                s_idx = int(ts * sr)
                e_idx = min(n_samples, s_idx + len(seg))
                gain = 0.90 if any(abs(ts - p) < 1.5 for p in peak_times) else 0.55
                audio[s_idx:e_idx] += gain * seg[: e_idx - s_idx]
        if synthesized == 0:
            raise RuntimeError("macOS `say` failed to synthesize speech for long test video")

        for pt in peak_times:
            s_idx = int(pt * sr)
            burst_len = int(1.2 * sr)
            bt = np.arange(burst_len, dtype=np.float32) / sr
            env = np.exp(-bt * 4.0)
            noise = np.random.default_rng(int(pt)).normal(0, 0.35, burst_len).astype(np.float32)
            thump = 0.45 * np.sin(2 * np.pi * 75.0 * bt) * env
            e_idx = min(n_samples, s_idx + burst_len)
            audio[s_idx:e_idx] += (noise * env + thump)[: e_idx - s_idx]

        audio = np.clip(audio, -0.95, 0.95)
        wav_all = tmp / "long_audio.wav"
        with wave.open(str(wav_all), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes((audio * 32767.0).astype(np.int16).tobytes())

        w_px, h_px = 1280, 720
        total_frames = int(duration * fps)
        cmd = [
            "ffmpeg", "-y", "-v", "error",
            "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w_px}x{h_px}", "-r", str(fps), "-i", "-",
            "-i", str(wav_all),
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-shortest", str(out_path),
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        assert proc.stdin is not None
        for f in range(total_frames):
            t = f / fps
            frame = np.zeros((h_px, w_px, 3), dtype=np.uint8)
            if t < 2.0:
                proc.stdin.write(frame.tobytes())
                continue
            is_peak = any(p - 0.5 <= t <= p + 2.0 for p in peak_times)
            frame[:, :] = (32, 38, 52) if not is_peak else (55, 28, 92)
            cv2.rectangle(frame, (0, 0), (w_px, 260), (85, 60, 40) if not is_peak else (30, 50, 145), -1)
            car_x = int(580 + 190 * math.sin(t * (3.4 if is_peak else 0.8)))
            car_y = 470 + int(30 * math.cos(t * 2.0))
            cv2.rectangle(frame, (car_x, car_y), (car_x + 120, car_y + 70), (30, 190, 255), -1)
            if is_peak:
                cv2.circle(frame, (car_x + 60, car_y), 75, (0, 160, 255), 8)
                cv2.putText(frame, "ACTION!", (450, 200), cv2.FONT_HERSHEY_SIMPLEX, 2.3, (0, 225, 255), 6)
            cv2.putText(frame, f"SCORE: {int(t * 100):05d}", (45, h_px - 38), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (80, 255, 120), 2)
            proc.stdin.write(frame.tobytes())
        proc.stdin.close()
        ret = proc.wait(timeout=180)
        if ret != 0:
            raise RuntimeError(f"Failed generating long synthetic test video (ffmpeg exit {ret})")
    return out_path


if __name__ == "__main__":
    out = Path(__file__).resolve().parent / "output" / "synthetic_gameplay.mp4"
    generate_synthetic_gameplay_video(out)
    print(f"Generated: {out}")
