"""Local channel artwork and shared FFmpeg watermark compositing."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import tempfile
from pathlib import Path

from PIL import Image

MAX_LOGO_BYTES = 2 * 1024 * 1024
DEFAULT_PLACEMENT = {"position": "top_right", "size_percent": 16, "opacity_percent": 100}
POSITIONS = ("top_left", "top_right", "bottom_left", "bottom_right")


def logo_path(root: Path, channel_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", channel_id):
        raise ValueError("Invalid channel.")
    return root / "branding" / f"{channel_id}.png"


def save_logo(root: Path, channel_id: str, data: bytes) -> Path:
    if not data or len(data) > MAX_LOGO_BYTES:
        raise ValueError("Choose a PNG smaller than 2 MB.")
    try:
        with Image.open(io.BytesIO(data), formats=["PNG"]) as original:
            if max(original.size) > 4096 or getattr(original, "is_animated", False):
                raise ValueError("Choose a static PNG no larger than 4096×4096.")
            logo = original.convert("RGBA")
    except Image.DecompressionBombError:
        raise ValueError("Choose a static PNG no larger than 4096×4096.") from None
    if logo.getchannel("A").getbbox() is None:
        raise ValueError("The watermark is fully transparent.")
    logo.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
    target = logo_path(root, channel_id)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".png", delete=False) as temp:
        pending = Path(temp.name)
        try:
            logo.save(temp, format="PNG")
            temp.flush()
            os.replace(pending, target)
        finally:
            pending.unlink(missing_ok=True)
    return target


def read_placement(path: Path) -> dict:
    try:
        settings = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
        if (settings["position"] in POSITIONS and 8 <= settings["size_percent"] <= 30
                and 15 <= settings["opacity_percent"] <= 100):
            return settings
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return DEFAULT_PLACEMENT.copy()


def save_placement(path: Path, settings: dict) -> None:
    destination = path.with_suffix(".json")
    with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".json", mode="w",
                                     encoding="utf-8", delete=False) as temp:
        candidate = Path(temp.name)
        try:
            json.dump(settings, temp)
            temp.flush()
            candidate.replace(destination)
        finally:
            candidate.unlink(missing_ok=True)


def watermark_digest(path: str) -> str:
    if not path:
        return ""
    source = Path(path)
    digest = hashlib.sha256(source.read_bytes())
    digest.update(json.dumps(read_placement(source), sort_keys=True).encode())
    return digest.hexdigest()


def add_watermark(filters: list[str], inputs: list[str], index: int, path: str, width: int) -> str:
    if not path:
        return "[vout]"
    inputs.extend(("-i", path))
    placement = read_placement(Path(path))
    size = max(32, round(width * placement["size_percent"] / 100))
    margin = max(12, round(width * 0.04))
    y = str(margin) if placement["position"].startswith("top") else f"H-h-{margin}"
    x = str(margin) if placement["position"].endswith("left") else f"W-w-{margin}"
    opacity = placement["opacity_percent"] / 100
    filters.extend((
        f"[{index}:v]scale={size}:{size}:force_original_aspect_ratio=decrease,"
        f"format=rgba,colorchannelmixer=aa={opacity:.2f}[brand]",
        f"[vout][brand]overlay={x}:{y}:eof_action=repeat[branded]",
    ))
    return "[branded]"
