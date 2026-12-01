"""Vercel Blob storage and cloud runtime helpers (no-op locally when unconfigured)."""
from __future__ import annotations

import logging
import os
import re
import urllib.request
from pathlib import Path
from typing import Dict, Optional
from urllib.parse import urlparse

logger = logging.getLogger("clipper.cloud_blob")

_BLOB_HOST_RE = re.compile(r"^[a-z0-9-]+\.(?:public|private)\.blob\.vercel-storage\.com$", re.IGNORECASE)


def _env_flag(name: str) -> bool:
    val = os.environ.get(name, "").strip().lower()
    return bool(val) and val not in {"0", "false", "no", "off"}


def cloud_streaming_enabled() -> bool:
    """Return True when running on stateless serverless/container cloud (e.g. Vercel)."""
    return _env_flag("VERCEL") or _env_flag("VERCEL_ENV") or _env_flag("CLOUD_STREAMING")


def blob_enabled() -> bool:
    """Return True when a Vercel Blob read-write token is configured."""
    return bool(os.environ.get("BLOB_READ_WRITE_TOKEN", "").strip())


def validate_vercel_blob_url(url: str) -> str:
    """Validate that an external input URL belongs strictly to Vercel Blob HTTPS storage."""
    clean = (url or "").strip()
    parsed = urlparse(clean)
    if parsed.scheme != "https" or not parsed.netloc or not _BLOB_HOST_RE.match(parsed.hostname or ""):
        raise ValueError("Invalid Vercel Blob URL.")
    return clean


def download_blob_to_file(blob_url: str, dest: Path, max_bytes: int = 512 * 1024 * 1024) -> Path:
    """Download an input video from a validated Vercel Blob HTTPS URL into a temp file."""
    safe_url = validate_vercel_blob_url(blob_url)
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(safe_url, headers={"User-Agent": "Clipzy-AI/1.0"})
    written = 0
    with urllib.request.urlopen(req, timeout=60) as resp, dest.open("wb") as out:
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            written += len(chunk)
            if written > max_bytes:
                raise ValueError("Remote blob exceeds maximum allowed size for cloud processing.")
            out.write(chunk)
    return dest


def upload_clip_to_blob(local_path: Path, prefix: str = "clips") -> Optional[Dict[str, str]]:
    """Upload a generated MP4 to Vercel Blob when BLOB_READ_WRITE_TOKEN is configured.

    Returns ``{"url": ..., "download_url": ..., "pathname": ...}`` or ``None`` if
    Blob storage is unconfigured or upload fails (never aborts local file output).
    """
    if not blob_enabled() or not local_path.exists():
        return None
    try:
        from vercel.blob import sync as vercel_blob  # type: ignore[import-not-found]
    except Exception as exc:
        logger.warning("vercel.blob SDK unavailable (%s); falling back to ephemeral file routes.", exc)
        return None

    access = os.environ.get("BLOB_STORE_ACCESS", "public").strip().lower()
    if access not in {"public", "private"}:
        access = "public"

    pathname = f"{prefix.strip('/')}/{local_path.name}"
    try:
        size = local_path.stat().st_size
        with local_path.open("rb") as fh:
            res = vercel_blob.put_blob(
                pathname,
                fh,
                access=access,
                content_type="video/mp4",
                content_length=size,
                add_random_suffix=True,
            )
        return {
            "url": getattr(res, "url", "") or "",
            "download_url": getattr(res, "download_url", "") or getattr(res, "url", "") or "",
            "pathname": getattr(res, "pathname", "") or pathname,
        }
    except Exception as exc:
        logger.warning("Vercel Blob upload failed for %s: %s", local_path.name, exc)
        return None
