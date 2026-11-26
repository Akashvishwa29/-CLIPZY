"""Phase 0 verification tests for Mac M2 environment and FFmpeg capabilities."""
from clipper.env_probe import probe_environment


def test_environment_probe():
    env = probe_environment()
    assert env.os_name == "Darwin"
    assert env.arch == "arm64"
    assert env.python_version.startswith("3.11.")
    assert env.ffmpeg_path
    assert env.ffprobe_path
    assert env.libx264_available is True
    assert env.selected_encoder in ("h264_videotoolbox", "libx264")
    assert env.has_overlay_filter is True
    assert env.has_zoompan_filter is True
    assert env.faster_whisper_available is True
    assert env.ytdlp_available is True
