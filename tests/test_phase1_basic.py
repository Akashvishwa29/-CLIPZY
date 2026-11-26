"""Phase 1 validation tests: synthetic video -> vertical MP4 clips via local pipeline."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from clipper.pipeline import run_local_pipeline
from tests.generate_test_video import generate_synthetic_gameplay_video


def _ffprobe_info(mp4_path: Path) -> dict:
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(mp4_path)],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(res.stdout)


def _decode_test(mp4_path: Path) -> None:
    res = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(mp4_path), "-f", "null", "-"],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"Decode failed: {res.stderr}"


def test_phase1_basic_mp4_generation():
    test_root = Path(__file__).resolve().parent / "output"
    src_video = generate_synthetic_gameplay_video(test_root / "synthetic_gameplay.mp4")

    out_dir = test_root / "phase1_clips"
    work_dir = test_root / "phase1_work"
    result = run_local_pipeline(
        video_path=src_video,
        output_dir=out_dir,
        work_dir=work_dir,
        low_resource=True,
        language="en",
        max_clips=2,
    )

    assert result["status"] == "completed"
    assert len(result["clips"]) == 2, f"Expected 2 clips from 115s video, got {len(result['clips'])}"

    # Verify real speech transcription cache exists and captured actual spoken words
    transcript_files = list(work_dir.glob("cache/*/transcript_en.json"))
    assert len(transcript_files) == 1
    tr_data = json.loads(transcript_files[0].read_text(encoding="utf-8"))
    assert tr_data["has_word_timestamps"] is True
    assert len(tr_data["segments"]) >= 3
    assert "police" in tr_data["full_text"].lower() or "highway" in tr_data["full_text"].lower() or "stunt" in tr_data["full_text"].lower()

    # Output dir must contain ONLY .mp4 files
    files = list(out_dir.iterdir())
    assert all(f.suffix == ".mp4" for f in files), f"Non-MP4 files found in output dir: {files}"

    for clip in result["clips"]:
        mp4 = Path(clip["output_mp4"])
        assert mp4.exists() and mp4.stat().st_size > 50_000
        info = _ffprobe_info(mp4)
        dur = float(info["format"]["duration"])
        assert 30.0 <= dur <= 50.0, f"Unexpected clip duration {dur}s"

        v_stream = next(s for s in info["streams"] if s["codec_type"] == "video")
        a_stream = next(s for s in info["streams"] if s["codec_type"] == "audio")
        assert v_stream["codec_name"] == "h264"
        assert a_stream["codec_name"] == "aac"
        assert int(v_stream["width"]) == 720
        assert int(v_stream["height"]) == 1280
        _decode_test(mp4)
