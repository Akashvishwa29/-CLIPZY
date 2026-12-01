"""Internal Edit Decision List (EDL) schema, validation, and serialization."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List


@dataclass
class ZoomEvent:
    start: float
    end: float
    peak_scale: float
    kind: str  # "punch_in" | "impact_zoom" | "hook_zoom"


@dataclass
class ShakeEvent:
    start: float
    end: float
    intensity: int = 10


@dataclass
class MemeOverlayEvent:
    meme_key: str
    asset_path: str
    start: float
    end: float
    x: int
    y: int
    width: int
    height: int
    reason: str
    mode: str = "overlay"  # "overlay" | "gif_overlay" | "pip" | "cutaway" | "freeze_frame"
    media_format: str = "png"  # "png" | "gif" | "mp4" | "webp"
    provider: str = "local"
    has_audio: bool = False
    chroma_key: bool = False
    attribution: str = ""
    license_note: str = ""


@dataclass
class SfxEvent:
    sfx_key: str
    asset_path: str
    time: float
    gain: float
    ducked_for_speech: bool


@dataclass
class EditDecisionList:
    clip_id: str
    source_video: str
    source_start: float
    source_end: float
    clip_duration: float
    main_event_source_time: float
    main_event_clip_time: float
    layout: str
    output_resolution: str
    fps: int
    encoder: str
    caption_cues_count: int = 0
    caption_timings: List[Dict[str, Any]] = field(default_factory=list)
    zoom_events: List[ZoomEvent] = field(default_factory=list)
    shake_events: List[ShakeEvent] = field(default_factory=list)
    meme_overlays: List[MemeOverlayEvent] = field(default_factory=list)
    sfx_events: List[SfxEvent] = field(default_factory=list)
    audio_mixing: Dict[str, Any] = field(default_factory=dict)
    advanced_editing_enabled: bool = False
    source_spans: tuple[tuple[float, float], ...] = ()
    branding_digest: str = ""

    def to_dict(self) -> Dict[str, Any]:
        record = asdict(self)
        if not self.source_spans:
            record.pop("source_spans")
        if not self.branding_digest:
            record.pop("branding_digest")
        return record

    def save(self, path: Path) -> Path:
        validate_edl(self)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        return path


def validate_edl(edl: EditDecisionList) -> None:
    """Validate all timestamps, durations, and bounds before FFmpeg rendering."""
    if edl.clip_duration <= 0:
        raise ValueError(f"Invalid clip_duration: {edl.clip_duration}")
    if edl.source_start < 0 or edl.source_end <= edl.source_start:
        raise ValueError(f"Invalid source range [{edl.source_start}, {edl.source_end}]")
    if not (0.0 <= edl.main_event_clip_time <= edl.clip_duration + 0.05):
        raise ValueError(
            f"main_event_clip_time {edl.main_event_clip_time} outside [0, {edl.clip_duration}]"
        )

    if edl.source_spans:
        previous = edl.source_start
        length = 0.0
        for start, end in edl.source_spans:
            if start < previous or end <= start or end > edl.source_end:
                raise ValueError("Invalid ordered source spans.")
            previous = end
            length += end - start
        if abs(length - edl.clip_duration) > 0.05:
            raise ValueError("Source spans do not match the clip duration.")

    for z in edl.zoom_events:
        if z.start < 0 or z.end <= z.start or z.end > edl.clip_duration + 0.1:
            raise ValueError(f"Invalid zoom timing [{z.start}, {z.end}] for duration {edl.clip_duration}")
        if z.peak_scale < 1.0 or z.peak_scale > 1.5:
            raise ValueError(f"Invalid zoom peak_scale: {z.peak_scale}")

    for sh in edl.shake_events:
        if sh.start < 0 or sh.end <= sh.start or sh.end > edl.clip_duration + 0.1:
            raise ValueError(f"Invalid shake timing [{sh.start}, {sh.end}]")

    for m in edl.meme_overlays:
        if m.start < 0 or m.end <= m.start or m.end > edl.clip_duration + 0.1:
            raise ValueError(f"Invalid meme timing [{m.start}, {m.end}] for duration {edl.clip_duration}")
        if not Path(m.asset_path).exists():
            raise FileNotFoundError(f"Missing meme asset: {m.asset_path}")

    for s in edl.sfx_events:
        if s.time < 0 or s.time > edl.clip_duration + 0.05:
            raise ValueError(f"Invalid SFX timestamp {s.time} for duration {edl.clip_duration}")
        if s.gain <= 0 or s.gain > 1.5:
            raise ValueError(f"Invalid SFX gain: {s.gain}")
        if not Path(s.asset_path).exists():
            raise FileNotFoundError(f"Missing SFX asset: {s.asset_path}")
