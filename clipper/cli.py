"""Command-line interface for AI Viral Clipper."""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

from .config import CLIPPING_MODES, JobOptions
from .env_probe import probe_summary_dict
from .pipeline import run_url_or_local_pipeline


def _configure_macos_tool_path() -> None:
    if sys.platform != "darwin":
        return
    paths = os.get_exec_path()
    for directory in ("/opt/homebrew/bin", "/usr/local/bin"):
        if directory not in paths:
            paths.append(directory)
    os.environ["PATH"] = os.pathsep.join(paths)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI Viral Clipper — Local Apple Silicon MP4 generator")
    parser.add_argument("video", nargs="?", help="Path to local video (.mp4, .mov, .mkv, .webm) or authorized YouTube URL")
    parser.add_argument("--probe", action="store_true", help="Print detected system/FFmpeg/Whisper capabilities and exit")
    parser.add_argument("--serve", action="store_true", help="Launch local FastAPI web interface at http://127.0.0.1:8765")
    parser.add_argument("--port", type=int, default=8765, help="Port for local web interface (default: 8765)")
    parser.add_argument("--low-resource", action="store_true", help="Use smaller Whisper model, reduced analysis res, and 720x1280 export")
    parser.add_argument("--language", choices=["auto", "en", "hi", "hinglish"], default="auto", help="Caption transcription language mode")
    parser.add_argument("--max-clips", type=int, default=None, help="Optional cap on number of generated clips")
    parser.add_argument("--clipping-mode", choices=CLIPPING_MODES, default="smart_auto")
    parser.add_argument("--output-dir", type=Path, default=None, help="Custom output folder for generated MP4 files")
    parser.add_argument("--cpu-encode", action="store_true", help="Force libx264 CPU encoding instead of VideoToolbox")
    args = parser.parse_args(argv)
    _configure_macos_tool_path()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    if args.probe:
        print(json.dumps(probe_summary_dict(), indent=2))
        return 0

    if args.serve:
        from .web import _TEST_CONFIG, serve

        _TEST_CONFIG["low_resource"] = bool(args.low_resource)
        serve(host="127.0.0.1", port=args.port)
        return 0

    if not args.video:
        parser.error("Provide a video path/URL, --serve, or --probe")

    result = run_url_or_local_pipeline(
        source=args.video,
        output_dir=args.output_dir,
        low_resource=args.low_resource,
        options=JobOptions(clip_count=args.max_clips, caption_language=args.language, clipping_mode=args.clipping_mode),
        force_cpu_encoder=args.cpu_encode,
    )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
