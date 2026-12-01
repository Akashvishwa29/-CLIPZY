"""Local channel artwork and shared FFmpeg watermark compositing."""
from __future__ import annotations

import hashlib
import io
import os
import re
import tempfile
from pathlib import Path

from PIL import Image

MAX_LOGO_BYTES = 2 * 1024 * 1024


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


def watermark_digest(path: str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest() if path else ""


def add_watermark(filters: list[str], inputs: list[str], index: int, path: str, width: int) -> str:
    if not path:
        return "[vout]"
    inputs.extend(("-i", path))
    size = max(32, round(width * 0.16))
    margin = max(12, round(width * 0.04))
    filters.extend((
        f"[{index}:v]scale={size}:{size}:force_original_aspect_ratio=decrease,format=rgba[brand]",
        f"[vout][brand]overlay=W-w-{margin}:{margin}:eof_action=repeat[branded]",
    ))
    return "[branded]"
