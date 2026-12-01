"""Settings and shared rendering foundations for optional editing."""
from __future__ import annotations

import json
import subprocess
from math import floor
from dataclasses import dataclass, fields
from fractions import Fraction
from pathlib import Path

from .editing_job import record_job
from .edl import MemeOverlayEvent, SfxEvent, ZoomEvent


@dataclass(frozen=True)
class EditingPreset:
    label: str
    zooms: int
    memes: int
    sfx: int
    transitions: int
    max_zoom: float


PRESETS = {
    "smart_auto": EditingPreset("Smart Auto", 4, 2, 5, 3, 1.20),
    "viral_gaming": EditingPreset("Viral Gaming", 6, 3, 8, 4, 1.25),
    "funny_meme": EditingPreset("Funny & Meme", 4, 4, 6, 3, 1.20),
    "cinematic": EditingPreset("Cinematic", 2, 0, 3, 4, 1.15),
    "clean_professional": EditingPreset("Clean Professional", 2, 0, 2, 2, 1.10),
    "high_energy": EditingPreset("High Energy", 8, 3, 10, 5, 1.30),
    "minimal": EditingPreset("Minimal Editing", 0, 0, 0, 0, 1.00),
}


def effect_budget(preset: str, duration: float, compare: bool = False) -> EditingPreset:
    selected = PRESETS[preset]
    cap = EditingPreset("Compare", 2, 1, 2, 1, 1.05) if compare else selected
    return EditingPreset(
        selected.label,
        floor(min(selected.zooms, cap.zooms) * duration / 60),
        floor(min(selected.memes, cap.memes) * duration / 60),
        floor(min(selected.sfx, cap.sfx) * duration / 60),
        floor(min(selected.transitions, cap.transitions) * duration / 60),
        min(selected.max_zoom, cap.max_zoom),
    )


@dataclass(frozen=True)
class Transition:
    start: float
    duration: float
    reason: str


def validate_effect_plan(
    duration: float, budget: EditingPreset, protected: tuple[float, float],
    zooms: list[ZoomEvent], memes: list[MemeOverlayEvent], sfx: list[SfxEvent],
    transitions: tuple[Transition, ...] = (),
) -> None:
    if any(len(items) > limit for items, limit in (
        (zooms, budget.zooms), (memes, budget.memes), (sfx, budget.sfx), (transitions, budget.transitions),
    )):
        raise ValueError("Advanced effects exceed the selected preset limits.")
    if not 0 <= protected[0] <= protected[1] <= duration:
        raise ValueError("Protected event outside clip.")
    if any(not (0 <= z.start < z.end <= duration and 1 < z.peak_scale <= budget.max_zoom) for z in zooms):
        raise ValueError("Invalid advanced zoom.")
    if any(
        not (0 <= m.start < m.end <= duration and 0.49 <= m.end - m.start <= 2.01)
        or m.mode == "cutaway" or not Path(m.asset_path).is_file()
        for m in memes
    ):
        raise ValueError("Invalid advanced meme overlay.")
    if any(not 0 <= s.time < duration or not Path(s.asset_path).is_file() for s in sfx):
        raise ValueError("Invalid advanced audio effect.")
    if any(not 0 <= t.start < t.start + t.duration <= protected[0] for t in transitions):
        raise ValueError("Transition obscures a protected event.")


@dataclass(frozen=True)
class AdvancedSettings:
    preset: str = "smart_auto"
    caption_animation: str = "pop"
    smart_zooms: bool | None = None
    meme_intensity: str = "low"
    cinematic_transitions: bool = False
    motion_graphics: bool = False
    color_correction: bool = False
    smart_reframing: bool = True
    audio_enhancement: bool = True
    noise_reduction: bool = False
    word_boundary_cuts: bool = False
    spoken_hooks: bool = False

    def validate(self) -> AdvancedSettings:
        if self.caption_animation not in ("off", "pop", "bounce", "fade"):
            raise ValueError("Caption animation must be off, pop, bounce or fade.")
        if not isinstance(self.preset, str) or self.preset not in PRESETS:
            raise ValueError("Unknown advanced editing preset.")
        if self.meme_intensity not in ("off", "low", "medium", "high"):
            raise ValueError("Meme intensity must be off, low, medium or high.")
        if self.smart_zooms is not None and type(self.smart_zooms) is not bool:
            raise ValueError("smart_zooms must be a boolean.")
        for key in ("smart_reframing", "audio_enhancement", "noise_reduction",
                    "cinematic_transitions", "motion_graphics", "color_correction", "word_boundary_cuts", "spoken_hooks"):
            if type(getattr(self, key)) is not bool:
                raise ValueError(f"{key} must be a boolean.")
        return self

    @classmethod
    def from_form(cls, raw: str, enabled: bool) -> AdvancedSettings:
        if not enabled:
            return cls()
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise ValueError("Advanced settings must be a JSON object.") from exc
        if not isinstance(data, dict) or data.keys() - {f.name for f in fields(cls)}:
            raise ValueError("Unsupported advanced editing settings.")
        return cls(**data).validate()


def audio_filter(settings: AdvancedSettings | None, duration: float) -> str:
    """Normalize with AAC headroom after mixing and use opt-in cleanup."""
    if settings is None:
        return "alimiter=limit=0.92,loudnorm=I=-16:TP=-1.5:LRA=11"
    chain = []
    if settings.noise_reduction:
        chain.append("afftdn=nr=8:nf=-45")
    if settings.audio_enhancement:
        chain.extend([
            "highpass=f=60",
            "equalizer=f=2600:t=q:w=1.3:g=1.6",
            "acompressor=threshold=0.16:ratio=1.6:attack=18:release=125",
            "afade=t=in:d=0.06",
            f"afade=t=out:st={duration - 0.09:.3f}:d=0.09",
        ])
    if not chain:
        return "alimiter=limit=0.92,loudnorm=I=-16:TP=-1.5:LRA=11"
    chain.append("alimiter=limit=0.92:level=false:latency=true")
    if settings.audio_enhancement:
        chain.append("loudnorm=I=-14:TP=-1.8:LRA=8")
    return ",".join(chain)


def validate_advanced_mp4(path: Path, duration: float, width: int, height: int, fps: int) -> dict:
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        capture_output=True, text=True, check=True, timeout=20,
    )
    info = json.loads(probe.stdout)
    video = next((s for s in info["streams"] if s["codec_type"] == "video"), {})
    audio = next((s for s in info["streams"] if s["codec_type"] == "audio"), {})
    actual_duration = float(info["format"]["duration"])
    if (
        video.get("codec_name") != "h264" or audio.get("codec_name") != "aac"
        or (video.get("width"), video.get("height")) != (width, height)
        or Fraction(video.get("avg_frame_rate", "0")) != fps
        or abs(actual_duration - duration) > 0.25
    ):
        raise RuntimeError("Advanced MP4 failed codec, frame rate, resolution or duration validation.")
    return {"duration": actual_duration, "video": "h264", "audio": "aac", "fps": fps, "resolution": [width, height]}


def measure_audio(path: Path) -> dict:
    """Measure decoded AAC so encoder overshoot is included."""
    analysis = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn",
         "-af", "loudnorm=I=-14:TP=-1:print_format=json", "-f", "null", "-"],
        capture_output=True, text=True, check=True, timeout=30,
    )
    stats = json.loads(analysis.stderr[analysis.stderr.rindex("{"):analysis.stderr.rindex("}") + 1])
    return {
        "lufs": None if stats["input_i"] == "-inf" else float(stats["input_i"]),
        "dbtp": None if stats["input_tp"] == "-inf" else float(stats["input_tp"]),
    }


def verify_audio_ceiling(path: Path) -> dict:
    measured = measure_audio(path)
    peak = measured["dbtp"]
    if peak is None or peak <= -1.0:
        return measured

    # AAC can overshoot the filter target. Attenuate only audio and copy the video bitstream.
    corrected = path.with_name(f".{path.stem}-audio-safe.mp4")
    try:
        gain = -1.6 - peak
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(path), "-map", "0:v:0", "-map", "0:a:0",
             "-c:v", "copy", "-af", f"volume={gain:.2f}dB", "-c:a", "aac", "-b:a", "160k",
             "-movflags", "+faststart", str(corrected)],
            check=True, timeout=40, capture_output=True,
        )
        verified = measure_audio(corrected)
        if verified["dbtp"] is not None and verified["dbtp"] > -1.0:
            raise RuntimeError("Edited audio failed the decoded true-peak safety limit.")
        corrected.replace(path)
        record_job("warnings", "Attenuated AAC to meet the decoded true-peak ceiling.")
        return verified
    finally:
        corrected.unlink(missing_ok=True)
