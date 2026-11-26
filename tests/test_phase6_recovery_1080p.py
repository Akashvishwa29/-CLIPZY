"""Phase 6 tests: 1080x1920 default export and interrupted-job recovery."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from clipper.pipeline import run_local_pipeline
from tests.generate_test_video import generate_synthetic_gameplay_video


def test_phase6_1080p_and_interrupted_recovery():
    test_root = Path(__file__).resolve().parent / "output"
    src_video = generate_synthetic_gameplay_video(test_root / "synthetic_gameplay.mp4")

    out_dir = test_root / "phase6_1080p_clips"
    work_dir = test_root / "phase6_1080p_work"

    # 1. Full 1080x1920 run
    res1 = run_local_pipeline(
        video_path=src_video,
        output_dir=out_dir,
        work_dir=work_dir,
        low_resource=False,
        language="en",
        max_clips=2,
    )
    assert res1["status"] == "completed"
    assert res1["resolution"] == "1080x1920"
    assert len(res1["clips"]) >= 1
    assert all(p.suffix == ".mp4" for p in out_dir.iterdir())

    mp4 = Path(res1["clips"][0]["output_mp4"])
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,codec_name", "-of", "json", str(mp4)],
        capture_output=True,
        text=True,
        check=True,
    )
    stream = json.loads(probe.stdout)["streams"][0]
    assert (int(stream["width"]), int(stream["height"])) == (1080, 1920)
    assert stream["codec_name"] == "h264"

    # 2. Interrupted-job recovery: remove clip_02.mp4 (if present) or verify clip_01.mp4 is recovered without re-rendering
    res2 = run_local_pipeline(
        video_path=src_video,
        output_dir=out_dir,
        work_dir=work_dir,
        low_resource=False,
        language="en",
        max_clips=2,
    )
    assert res2["status"] == "completed"
    assert res2["clips"][0].get("recovered") is True
