"""Configuration, paths, job options, and resource-mode defaults for AI Viral Clipper."""
from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .advanced_editing import AdvancedSettings
from .editing_job import cloud_enabled


def _env_flag(name: str) -> bool:
    val = os.environ.get(name, "").strip().lower()
    return bool(val) and val not in {"0", "false", "no", "off"}


IS_VERCEL = _env_flag("VERCEL") or _env_flag("VERCEL_ENV")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_ASSETS_DIR = PROJECT_ROOT / "assets"
ASSETS_DIR = (
    _DEFAULT_ASSETS_DIR
    if (_DEFAULT_ASSETS_DIR.exists() or not IS_VERCEL)
    else (Path(tempfile.gettempdir()) / "clipzy_assets")
)
MEMES_DIR = ASSETS_DIR / "memes"
SFX_DIR = ASSETS_DIR / "sfx"
STATIC_DIR = PROJECT_ROOT / "static"

# Final user-facing output folder for CLI mode (MP4 files only inside Project_NNN subfolders)
DEFAULT_OUTPUT_ROOT = (
    Path(tempfile.gettempdir()) / "clipzy_outputs"
    if IS_VERCEL
    else (Path.home() / "Movies" / "AI_Viral_Clips")
)

# Internal working directory for logs, transcripts, caches, EDLs, and temp media
DEFAULT_WORK_ROOT = (
    Path(tempfile.gettempdir()) / "clipzy_work"
    if IS_VERCEL
    else (PROJECT_ROOT / ".work")
)

# Development test outputs (never mixed with user output)
TEST_OUTPUT_ROOT = PROJECT_ROOT / "tests" / "output"

SUPPORTED_VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm"}

# Clip duration constraints (seconds)
CLIP_MIN_SEC = 30.0
CLIP_MAX_SEC = 50.0
CLIP_TARGET_SEC = 40.0
MIN_GAP_BETWEEN_CLIPS_SEC = 4.0

# Video chunking for long videos (seconds)
ANALYSIS_CHUNK_SEC = 300.0  # 5-minute chunks

VALID_CAPTION_LANGUAGES = {"auto", "en", "hi", "hinglish"}
VALID_CAPTION_STYLES = {"gaming", "bold", "karaoke", "minimal"}
VALID_EDITING_STYLES = {"auto", "funny", "gaming", "cinematic", "clean"}
VALID_RESOLUTIONS = {"720p", "1080p"}

VALID_MEME_SOURCES = {"auto", "vlipsy", "giphy", "local", "kapwing"}
VALID_MEME_INTENSITIES = {"off", "low", "medium", "high"}
VALID_MEME_FORMATS = {"auto", "video", "gif", "overlay", "cutaway"}
VALID_MEME_STYLES = {"auto", "funny", "gaming", "hinglish", "shock", "fail", "savage", "reaction"}
CLIPPING_MODES = ("smart_auto", "viral_moments", "theme_based", "story_mode")


@dataclass
class JobOptions:
    """Validated user editing & export options shared across CLI and Web UI."""

    clip_count: Optional[int] = 5  # None = Auto; 1..30 = fixed max count
    clip_duration: float = 40.0  # 15..90s when automatic_duration is False
    automatic_duration: bool = False  # True = Auto (30-50s)
    caption_language: str = "auto"
    caption_style: str = "gaming"
    editing_style: str = "auto"
    output_resolution: str = "1080p"
    enable_captions: bool = True
    enable_memes: bool = True
    enable_zooms: bool = True
    enable_sound_effects: bool = True
    meme_source: str = "auto"
    meme_intensity: str = "medium"
    meme_format: str = "auto"
    meme_style: str = "auto"
    advanced_editing_enabled: bool = False
    processing_mode: str = "local"
    advanced: AdvancedSettings = field(default_factory=AdvancedSettings)
    clipping_mode: str = "smart_auto"
    watermark_channel_id: str = ""
    watermark_path: str = ""

    def validate(self) -> "JobOptions":
        if self.clipping_mode not in CLIPPING_MODES:
            raise ValueError("Unsupported clipping mode.")
        if self.advanced_editing_enabled:
            self.advanced.validate()
        if self.processing_mode not in ("local", "hybrid"):
            raise ValueError("Processing mode must be local or hybrid.")
        if self.clip_count is not None and not (1 <= int(self.clip_count) <= 30):
            raise ValueError("clip_count must be between 1 and 30 (or 'auto').")
        if not self.automatic_duration and not (15.0 <= float(self.clip_duration) <= 90.0):
            raise ValueError("clip_duration must be between 15 and 90 seconds.")
        if self.caption_language not in VALID_CAPTION_LANGUAGES:
            raise ValueError(f"Unsupported caption_language '{self.caption_language}'.")
        if self.caption_style not in VALID_CAPTION_STYLES:
            raise ValueError(f"Unsupported caption_style '{self.caption_style}'.")
        if self.editing_style not in VALID_EDITING_STYLES:
            raise ValueError(f"Unsupported editing_style '{self.editing_style}'.")
        if self.output_resolution not in VALID_RESOLUTIONS:
            raise ValueError(f"Unsupported output_resolution '{self.output_resolution}'.")
        if self.meme_source not in VALID_MEME_SOURCES:
            raise ValueError(f"Unsupported meme_source '{self.meme_source}'.")
        if self.meme_intensity not in VALID_MEME_INTENSITIES:
            raise ValueError(f"Unsupported meme_intensity '{self.meme_intensity}'.")
        if self.meme_format not in VALID_MEME_FORMATS:
            raise ValueError(f"Unsupported meme_format '{self.meme_format}'.")
        if self.meme_style not in VALID_MEME_STYLES:
            raise ValueError(f"Unsupported meme_style '{self.meme_style}'.")
        return self


@dataclass
class RenderProfile:
    """Runtime profile adjusted for normal, 720p, or --low-resource mode."""

    low_resource: bool = False
    output_width: int = 1080
    output_height: int = 1920
    fps: int = 30
    analysis_width: int = 640
    analysis_fps: float = 2.0
    max_concurrency: int = 1
    mlx_model_repo: str = "mlx-community/whisper-small-mlx"
    faster_whisper_model: str = "small"
    video_bitrate: str = "5M"
    x264_crf: int = 21
    x264_preset: str = "veryfast"
    audio_bitrate: str = "160k"

    @classmethod
    def from_flags(
        cls,
        low_resource: bool = False,
        ram_gb: float = 16.0,
        output_resolution: str = "1080p",
    ) -> "RenderProfile":
        if low_resource or ram_gb < 10.0:
            return cls(
                low_resource=True,
                output_width=720,
                output_height=1280,
                fps=30,
                analysis_width=320,
                analysis_fps=1.0,
                max_concurrency=1,
                mlx_model_repo="mlx-community/whisper-tiny-mlx",
                faster_whisper_model="tiny",
                video_bitrate="3M",
                x264_crf=23,
                x264_preset="ultrafast",
                audio_bitrate="128k",
            )
        if output_resolution == "720p":
            return cls(
                low_resource=False,
                output_width=720,
                output_height=1280,
                video_bitrate="3.5M",
            )
        return cls()


def _read_env_or_dotenv(var_name: str) -> str:
    """Read an environment variable or .env entry securely without logging it."""
    val = os.environ.get(var_name, "").strip()
    if val:
        return val
    env_path = PROJECT_ROOT / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == var_name:
                return v.strip().strip('"').strip("'")
    return ""


def get_gemini_api_key() -> str:
    return _read_env_or_dotenv("GEMINI_API_KEY") if cloud_enabled() else ""


def get_vlipsy_api_key() -> str:
    return _read_env_or_dotenv("VLIPSY_API_KEY") if cloud_enabled() else ""


def get_giphy_api_key() -> str:
    return _read_env_or_dotenv("GIPHY_API_KEY") if cloud_enabled() else ""


def get_local_meme_dirs() -> list[Path]:
    raw = _read_env_or_dotenv("LOCAL_MEME_DIRS")
    if not raw:
        return []
    return [Path(p).expanduser() for p in raw.split(os.pathsep) if p.strip()]


def next_project_output_dir(output_root: Path = DEFAULT_OUTPUT_ROOT) -> Path:
    """Create and return ~/Movies/AI_Viral_Clips/Project_NNN."""
    output_root.mkdir(parents=True, exist_ok=True)
    idx = 1
    while (output_root / f"Project_{idx:03d}").exists():
        idx += 1
    project_dir = output_root / f"Project_{idx:03d}"
    project_dir.mkdir(parents=True, exist_ok=True)
    return project_dir
