"""Chunked full-video multimodal highlight analysis (audio, visual motion/scenes, speech)."""
from __future__ import annotations

import logging
import math
import re
import subprocess
from bisect import bisect_left, bisect_right
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np

from .config import ANALYSIS_CHUNK_SEC, RenderProfile
from .transcribe import TranscriptionResult, load_wav_float32

logger = logging.getLogger("clipper.analyze")

# Reaction / excitement words (English + Hinglish) used as supporting speech evidence
_EXCITEMENT_WORDS = {
    "what", "omg", "bro", "dude", "wait", "watch", "look", "insane", "crazy", "no", "way",
    "holy", "boom", "crash", "police", "cops", "fail", "dead", "killed", "clutch", "haha",
    "lol", "wtf", "bhai", "yaar", "arey", "arre", "kya", "abe", "dekho", "mast", "op",
    "गाड़ी", "पुलिस", "भाई", "क्या", "अरे", "देखो",
}


@dataclass
class HighlightCandidate:
    start: float
    end: float
    main_event_time: float
    category: str
    score: float
    reason: str
    confidence: float
    signals: Dict[str, float]
    scene_cuts: tuple[float, ...] = ()

    def to_dict(self) -> Dict:
        return asdict(self)


def _norm_array(arr: np.ndarray) -> np.ndarray:
    if len(arr) == 0:
        return arr
    span = float(np.max(arr) - np.min(arr))
    if span < 1e-9:
        return np.zeros_like(arr, dtype=np.float32)
    return ((arr - np.min(arr)) / span).astype(np.float32)


def _compute_audio_signals(wav_path: Optional[Path], duration: float) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Compute 1-second resolution signals across the ENTIRE audio track:
    - energy: normalized RMS loudness
    - delta: silence-to-action / sudden jump above local baseline
    - hype: high-band spectral burst + flatness (laughter/shouting/impact)
    """
    n_sec = max(1, int(math.ceil(duration)))
    zeros = np.zeros(n_sec, dtype=np.float32)
    if wav_path is None or not wav_path.exists():
        return zeros, zeros, zeros

    samples = load_wav_float32(wav_path)
    sr = 16000
    usable = min(len(samples), n_sec * sr)
    if usable < sr:
        return zeros, zeros, zeros

    sec_count = usable // sr
    frames = samples[: sec_count * sr].reshape(sec_count, sr)
    rms = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1) + 1e-12)
    db = 20.0 * np.log10(rms + 1e-7)

    # Local 12-second trailing baseline for silence-to-action transitions
    baseline = np.copy(db)
    for i in range(sec_count):
        lo = max(0, i - 12)
        hi = max(1, i)
        baseline[i] = np.median(db[lo:hi])
    jump = np.maximum(0.0, db - baseline)

    # Spectral hype (2-6.5 kHz ratio + spectral flatness)
    n_fft = 2048
    hann = np.hanning(n_fft).astype(np.float32)
    freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)
    band = (freqs >= 2000) & (freqs <= 6500)
    sub_count = sr // n_fft
    sub = frames[:, : sub_count * n_fft].reshape(sec_count, sub_count, n_fft)
    spec = np.abs(np.fft.rfft(sub * hann, axis=2)).mean(axis=1) + 1e-9
    high_share = spec[:, band].sum(axis=1) / spec.sum(axis=1)
    flatness = np.exp(np.mean(np.log(spec), axis=1)) / np.mean(spec, axis=1)
    hype_raw = _norm_array(high_share) * 0.4 + _norm_array(flatness) * 0.25 + _norm_array(rms) * 0.35

    def _pad(v: np.ndarray) -> np.ndarray:
        out = np.zeros(n_sec, dtype=np.float32)
        out[: min(n_sec, len(v))] = v[: min(n_sec, len(v))]
        return out

    return _pad(_norm_array(rms)), _pad(_norm_array(jump)), _pad(_norm_array(hype_raw))


def _compute_visual_signals_chunked(
    video_path: Path,
    duration: float,
    profile: RenderProfile,
    on_progress: Optional[Callable[[float, str], None]] = None,
    visual_fingerprints: Optional[dict[int, bytes]] = None,
) -> Tuple[np.ndarray, np.ndarray, List[float]]:
    """
    Analyze the ENTIRE video in manageable chunks via downscaled FFmpeg raw gray frames:
    - motion_per_sec: frame-to-frame pixel difference (action/crashes/stunts)
    - dark_per_sec: fraction of near-black/loading frames per second
    - scene_cuts: timestamps of sharp visual transitions
    """
    n_sec = max(1, int(math.ceil(duration)))
    motion = np.zeros(n_sec, dtype=np.float32)
    dark = np.zeros(n_sec, dtype=np.float32)
    scene_cuts: List[float] = []

    fps = profile.analysis_fps
    w = profile.analysis_width
    # Compute even height preserving ~16:9 or probe exact? Use scale=w:-2 and read frame size?
    # Using fixed square/16:9 height makes rawvideo parsing trivial & fast:
    h = max(90, (int(w * 9 / 16) // 2) * 2)
    frame_bytes = w * h
    if visual_fingerprints is not None:
        row_edges = np.linspace(0, h, 10, dtype=int)
        col_edges = np.linspace(0, w, 17, dtype=int)
        grid_sizes = np.diff(row_edges)[:, None] * np.diff(col_edges)[None, :]

    num_chunks = max(1, int(math.ceil(duration / ANALYSIS_CHUNK_SEC)))
    for c_idx in range(num_chunks):
        t0 = c_idx * ANALYSIS_CHUNK_SEC
        t_dur = min(ANALYSIS_CHUNK_SEC, duration - t0)
        if t_dur <= 0.2:
            continue
        if on_progress:
            on_progress(c_idx / num_chunks, f"Analyzing video chunk {c_idx + 1}/{num_chunks}")

        cmd = [
            "ffmpeg",
            "-v",
            "error",
            "-ss",
            f"{t0:.2f}",
            "-t",
            f"{t_dur:.2f}",
            "-i",
            str(video_path),
            "-an",
            "-sn",
            "-vf",
            f"fps={fps},scale={w}:{h}",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            "-",
        ]
        res = subprocess.run(cmd, capture_output=True, timeout=180)
        if res.returncode != 0 or not res.stdout:
            continue

        buf = res.stdout
        n_frames = len(buf) // frame_bytes
        prev: Optional[np.ndarray] = None
        for f_idx in range(n_frames):
            frame = np.frombuffer(
                buf[f_idx * frame_bytes : (f_idx + 1) * frame_bytes], dtype=np.uint8
            ).reshape(h, w)
            sec = min(n_sec - 1, int(t0 + f_idx / fps))
            if visual_fingerprints is not None and sec not in visual_fingerprints:
                # Keep a small grayscale grid per sampled second, not decoded frames.
                grid = np.add.reduceat(np.add.reduceat(frame, row_edges[:-1], axis=0), col_edges[:-1], axis=1)
                visual_fingerprints[sec] = (grid // grid_sizes).astype(np.uint8).tobytes()
            mean_luma = float(frame.mean())
            if mean_luma < 14.0:
                dark[sec] = max(dark[sec], 1.0)
            if prev is not None:
                diff = float(np.mean(np.abs(frame.astype(np.int16) - prev.astype(np.int16)))) / 255.0
                motion[sec] = max(motion[sec], diff)
                if diff > 0.22:
                    scene_cuts.append(round(t0 + f_idx / fps, 2))
            prev = frame

    return _norm_array(motion), dark, scene_cuts


def _compute_speech_signals(transcript: TranscriptionResult, duration: float) -> Tuple[np.ndarray, np.ndarray]:
    """Compute speech density (WPM) and reaction keyword density per second."""
    n_sec = max(1, int(math.ceil(duration)))
    wpm_arr = np.zeros(n_sec, dtype=np.float32)
    kw_arr = np.zeros(n_sec, dtype=np.float32)

    for seg in transcript.segments:
        s_idx = max(0, min(n_sec - 1, int(seg.start)))
        e_idx = max(s_idx + 1, min(n_sec, int(math.ceil(seg.end))))
        dur = max(0.3, seg.end - seg.start)
        words = re.findall(r"[\w\u0900-\u097F']+", seg.text.lower())
        rate = len(words) / dur
        hits = sum(1 for w in words if w in _EXCITEMENT_WORDS)
        if "!" in seg.text or "?" in seg.text:
            hits += 1
        for i in range(s_idx, e_idx):
            wpm_arr[i] = max(wpm_arr[i], rate)
            kw_arr[i] = max(kw_arr[i], float(hits))

    return _norm_array(wpm_arr), _norm_array(kw_arr)


def _classify_event(
    audio_e: float,
    audio_jump: float,
    hype: float,
    motion: float,
    speech_rate: float,
    kw_score: float,
    near_scene_cut: bool,
) -> Tuple[str, str]:
    """Assign an evidence-backed category and human-readable reason (never fabricated)."""
    reasons: List[str] = []
    if audio_jump > 0.55:
        reasons.append("sudden audio energy surge")
    elif audio_e > 0.65:
        reasons.append("sustained high audio energy")
    if hype > 0.60:
        reasons.append("excited vocal/reaction burst")
    if motion > 0.60 or near_scene_cut:
        reasons.append("rapid visual action/scene change")
    if kw_score > 0.45:
        reasons.append("expressive reaction speech")
    elif speech_rate > 0.55:
        reasons.append("fast-paced commentary")

    # Conservative evidence-backed categorization
    if audio_jump > 0.60 and (motion > 0.55 or near_scene_cut):
        category = "impact_or_action"
    elif hype > 0.60 and (kw_score > 0.40 or speech_rate > 0.50):
        category = "streamer_reaction"
    elif motion > 0.65 and near_scene_cut:
        category = "visual_action"
    elif kw_score > 0.55:
        category = "funny_or_notable_speech"
    else:
        category = "highlight"

    reason_text = "; ".join(reasons) if reasons else "combined multimodal peak"
    return category, reason_text


def analyze_video_highlights(
    video_path: Path,
    wav_path: Optional[Path],
    transcript: TranscriptionResult,
    duration: float,
    profile: RenderProfile,
    heatmap: Optional[List[Dict[str, float]]] = None,
    on_progress: Optional[Callable[[float, str], None]] = None,
    visual_fingerprints: Optional[dict[int, bytes]] = None,
) -> List[HighlightCandidate]:
    """
    Scan the entire source video in chunks and produce non-overlapping highlight candidates
    scored from audio energy, silence-to-action jumps, spectral hype, visual motion,
    scene cuts, speech signals, and optional YouTube heatmap replay spikes.
    """
    energy, jump, hype = _compute_audio_signals(wav_path, duration)
    motion, dark, scene_cuts = _compute_visual_signals_chunked(
        video_path, duration, profile, on_progress, visual_fingerprints,
    )
    speech_rate, kw_score = _compute_speech_signals(transcript, duration)

    n_sec = len(energy)
    # 5-second smoothed window so isolated single-frame clicks don't dominate
    kernel = np.ones(5, dtype=np.float32) / 5.0
    s_energy = np.convolve(energy, kernel, mode="same")
    s_jump = np.convolve(jump, np.ones(3, dtype=np.float32) / 3.0, mode="same")
    s_hype = np.convolve(hype, kernel, mode="same")
    s_motion = np.convolve(motion, kernel, mode="same")
    s_speech = np.convolve(speech_rate, kernel, mode="same")
    s_kw = np.convolve(kw_score, kernel, mode="same")

    scene_arr = np.zeros(n_sec, dtype=np.float32)
    for sc in scene_cuts:
        idx = max(0, min(n_sec - 1, int(sc)))
        scene_arr[max(0, idx - 1) : min(n_sec, idx + 2)] = 1.0

    heatmap_arr = np.zeros(n_sec, dtype=np.float32)
    if heatmap:
        for item in heatmap:
            s_i = max(0, min(n_sec - 1, int(item.get("start", 0))))
            e_i = max(s_i + 1, min(n_sec, int(math.ceil(item.get("end", s_i + 1)))))
            val = max(0.0, min(1.0, float(item.get("value", 0.0))))
            heatmap_arr[s_i:e_i] = np.maximum(heatmap_arr[s_i:e_i], val)

    # Multimodal weighted score (never loudness alone)
    raw_score = (
        0.22 * s_energy
        + 0.18 * s_jump
        + 0.18 * s_hype
        + 0.20 * s_motion
        + 0.08 * scene_arr
        + 0.07 * s_speech
        + 0.07 * s_kw
    )
    if heatmap:
        raw_score = 0.82 * raw_score + 0.18 * heatmap_arr

    # Penalize dark / loading-screen seconds
    raw_score = raw_score * (1.0 - 0.85 * dark)

    # Pick distinct peaks spaced across the full video
    min_peak_sep = max(14, min(18, int(duration // 12))) if duration >= 60 else 10
    order = np.argsort(raw_score)[::-1]
    peaks: List[int] = []
    for sec in order:
        sec_i = int(sec)
        if dark[sec_i] > 0.5:
            continue
        if raw_score[sec_i] < 0.12 and len(peaks) >= 1:
            break
        if all(abs(sec_i - p) >= min_peak_sep for p in peaks):
            peaks.append(sec_i)
        if len(peaks) >= 36:
            break

    if not peaks and n_sec > 0:
        peaks = [min(n_sec - 1, n_sec // 2)]

    candidates: List[HighlightCandidate] = []
    max_raw = float(np.max(raw_score)) if len(raw_score) else 1.0
    max_raw = max(max_raw, 1e-6)

    for sec_i in sorted(peaks):
        norm_s = float(raw_score[sec_i] / max_raw)
        est_score = round(min(98.0, max(20.0, 35.0 + norm_s * 60.0)), 1)
        near_cut = bool(scene_arr[sec_i] > 0.5)
        cat, reason = _classify_event(
            float(s_energy[sec_i]),
            float(s_jump[sec_i]),
            float(s_hype[sec_i]),
            float(s_motion[sec_i]),
            float(s_speech[sec_i]),
            float(s_kw[sec_i]),
            near_cut,
        )
        # Confidence rises when multiple independent modalities agree
        active_mods = sum(
            1
            for val in (s_energy[sec_i], s_jump[sec_i], s_hype[sec_i], s_motion[sec_i], s_speech[sec_i] + s_kw[sec_i])
            if val > 0.35
        )
        conf = round(min(0.95, 0.35 + 0.12 * active_mods), 2)

        win_start = max(0.0, float(sec_i) - 20.0)
        win_end = min(duration, win_start + 40.0)
        candidates.append(
            HighlightCandidate(
                start=round(win_start, 2),
                end=round(win_end, 2),
                main_event_time=round(float(sec_i), 2),
                category=cat,
                score=est_score,
                reason=reason,
                confidence=conf,
                scene_cuts=tuple(scene_cuts[
                    bisect_left(scene_cuts, sec_i - 55):bisect_right(scene_cuts, sec_i + 55)
                ]),
                signals={
                    "audio_energy": round(float(s_energy[sec_i]), 3),
                    "audio_jump": round(float(s_jump[sec_i]), 3),
                    "vocal_hype": round(float(s_hype[sec_i]), 3),
                    "visual_motion": round(float(s_motion[sec_i]), 3),
                    "scene_cut": 1.0 if near_cut else 0.0,
                    "speech_excitement": round(float(max(s_speech[sec_i], s_kw[sec_i])), 3),
                },
            )
        )

    candidates.sort(key=lambda c: c.score, reverse=True)
    return candidates


def analyze_audio_and_heatmap_windows(
    wav_path: Path,
    duration: float,
    heatmap: Optional[List[Dict[str, float]]] = None,
    top_k: int = 12,
    window_pad: float = 30.0,
) -> List[HighlightCandidate]:
    """
    Fast full-stream scan across multi-hour audio + YouTube heatmap (no video download needed).
    Returns top candidate windows spread across the entire recording.
    """
    energy, jump, hype = _compute_audio_signals(wav_path, duration)
    n_sec = len(energy)
    kernel = np.ones(5, dtype=np.float32) / 5.0
    s_energy = np.convolve(energy, kernel, mode="same")
    s_jump = np.convolve(jump, np.ones(3, dtype=np.float32) / 3.0, mode="same")
    s_hype = np.convolve(hype, kernel, mode="same")

    heatmap_arr = np.zeros(n_sec, dtype=np.float32)
    if heatmap:
        for item in heatmap:
            s_i = max(0, min(n_sec - 1, int(item.get("start", 0))))
            e_i = max(s_i + 1, min(n_sec, int(math.ceil(item.get("end", s_i + 1)))))
            val = max(0.0, min(1.0, float(item.get("value", 0.0))))
            heatmap_arr[s_i:e_i] = np.maximum(heatmap_arr[s_i:e_i], val)

    raw = 0.35 * s_energy + 0.30 * s_jump + 0.35 * s_hype
    if heatmap:
        raw = 0.65 * raw + 0.35 * heatmap_arr

    order = np.argsort(raw)[::-1]
    peaks: List[int] = []
    for sec in order:
        sec_i = int(sec)
        # Skip extreme edges of multi-hour streams when enough middle content exists
        if duration > 300 and (sec_i < 15 or sec_i > duration - 15):
            continue
        if all(abs(sec_i - p) >= 65 for p in peaks):
            peaks.append(sec_i)
        if len(peaks) >= top_k:
            break

    max_raw = max(float(np.max(raw)) if len(raw) else 1.0, 1e-6)
    out: List[HighlightCandidate] = []
    for sec_i in sorted(peaks):
        norm_s = float(raw[sec_i] / max_raw)
        score = round(min(97.0, max(30.0, 40.0 + norm_s * 55.0)), 1)
        hm_val = float(heatmap_arr[sec_i])
        reason_parts = []
        if s_jump[sec_i] > 0.5:
            reason_parts.append("sudden audio energy surge")
        if s_hype[sec_i] > 0.5:
            reason_parts.append("excited vocal/reaction burst")
        if hm_val > 0.5:
            reason_parts.append("YouTube Most Replayed peak")
        out.append(
            HighlightCandidate(
                start=round(max(0.0, sec_i - window_pad), 2),
                end=round(min(duration, sec_i + window_pad), 2),
                main_event_time=round(float(sec_i), 2),
                category="streamer_reaction" if s_hype[sec_i] > 0.55 else "highlight",
                score=score,
                reason="; ".join(reason_parts) or "audio energy + replay peak",
                confidence=round(min(0.92, 0.45 + 0.15 * sum(v > 0.45 for v in (s_energy[sec_i], s_jump[sec_i], s_hype[sec_i], hm_val))), 2),
                signals={
                    "audio_energy": round(float(s_energy[sec_i]), 3),
                    "audio_jump": round(float(s_jump[sec_i]), 3),
                    "vocal_hype": round(float(s_hype[sec_i]), 3),
                    "heatmap": round(hm_val, 3),
                },
            )
        )
    out.sort(key=lambda c: c.score, reverse=True)
    return out
