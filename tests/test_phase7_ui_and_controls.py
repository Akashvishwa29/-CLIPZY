"""Phase 7 tests: clip quantity, clip duration (Tests 1-4), advanced styles, and UI API."""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

from fastapi.testclient import TestClient

from clipper import web
from tests.generate_test_video import generate_long_synthetic_gameplay_video, generate_synthetic_gameplay_video


def _ffprobe_duration_res(mp4: Path) -> tuple[float, int, int]:
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(mp4)],
        capture_output=True,
        text=True,
        check=True,
    )
    info = json.loads(res.stdout)
    dur = float(info["format"]["duration"])
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    return dur, int(v["width"]), int(v["height"])


def _run_web_job(client: TestClient, out_dir: Path, payload: dict, timeout_sec: float = 180.0) -> dict:
    import shutil
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    r = client.post("/api/generate", data=payload)
    assert r.status_code == 200, f"Failed to start job: {r.text}"
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        st = client.get("/api/status").json()
        if st["status"] in ("completed", "failed"):
            return st
        time.sleep(0.5)
    raise AssertionError("Job timed out")


def test_tests_1_to_4_quantity_and_duration_controls():
    test_root = Path(__file__).resolve().parent / "output"
    long_video = generate_long_synthetic_gameplay_video(test_root / "synthetic_gameplay_long.mp4")

    out_dir = test_root / "phase7_clips"
    work_dir = test_root / "phase7_work"
    web._TEST_CONFIG["low_resource"] = True
    web._TEST_CONFIG["output_dir_override"] = out_dir
    web._TEST_CONFIG["work_dir_override"] = work_dir

    client = TestClient(web.app)

    # Validation checks on invalid quantity & duration
    assert client.post("/api/generate", data={"local_path": str(long_video), "clip_count": "35"}).status_code == 400
    assert client.post("/api/generate", data={"local_path": str(long_video), "clip_duration": "5", "automatic_duration": "false"}).status_code == 400

    # Test 1: 3 clips, 30 seconds each
    st1 = _run_web_job(
        client,
        out_dir,
        {
            "local_path": str(long_video),
            "clip_count": "3",
            "clip_duration": "30",
            "automatic_duration": "false",
            "caption_style": "karaoke",
            "editing_style": "gaming",
            "output_resolution": "720p",
        },
    )
    assert st1["status"] == "completed", st1
    assert len(st1["clips"]) == 3, f"Test 1 expected 3 clips, got {len(st1['clips'])}: {st1.get('selection_note')}"
    for c in st1["clips"]:
        dur, w, h = _ffprobe_duration_res(out_dir / c["filename"])
        assert 28.5 <= dur <= 31.5, f"Test 1 expected ~30s clip, got {dur}s"
        assert (w, h) == (720, 1280)

    # Test 2: 5 clips, 40 seconds each
    st2 = _run_web_job(
        client,
        out_dir,
        {
            "local_path": str(long_video),
            "clip_count": "5",
            "clip_duration": "40",
            "automatic_duration": "false",
            "caption_style": "bold",
            "editing_style": "funny",
        },
    )
    assert st2["status"] == "completed", st2
    assert len(st2["clips"]) == 5, f"Test 2 expected 5 clips, got {len(st2['clips'])}: {st2.get('selection_note')}"
    for c in st2["clips"]:
        dur, _, _ = _ffprobe_duration_res(out_dir / c["filename"])
        assert 38.5 <= dur <= 41.5, f"Test 2 expected ~40s clip, got {dur}s"

    # Test 3: 1 clip, Custom duration of 45 seconds + minimal captions + clean style
    st3 = _run_web_job(
        client,
        out_dir,
        {
            "local_path": str(long_video),
            "clip_count": "1",
            "clip_duration": "45",
            "automatic_duration": "false",
            "caption_style": "minimal",
            "editing_style": "clean",
            "enable_memes": "false",
            "enable_sound_effects": "false",
        },
    )
    assert st3["status"] == "completed", st3
    assert len(st3["clips"]) == 1
    dur3, _, _ = _ffprobe_duration_res(out_dir / st3["clips"][0]["filename"])
    assert 43.5 <= dur3 <= 46.5, f"Test 3 expected ~45s clip, got {dur3}s"

    # Test 4: Auto quantity, Auto duration (30-50s)
    st4 = _run_web_job(
        client,
        out_dir,
        {
            "local_path": str(long_video),
            "clip_count": "auto",
            "automatic_duration": "true",
        },
    )
    assert st4["status"] == "completed", st4
    assert len(st4["clips"]) >= 2
    for c in st4["clips"]:
        dur, _, _ = _ffprobe_duration_res(out_dir / c["filename"])
        assert 29.5 <= dur <= 50.5, f"Test 4 expected 30-50s auto clip, got {dur}s"

    # Short source / insufficient moments explanation check (10 clips requested on 115s video)
    short_video = generate_synthetic_gameplay_video(test_root / "synthetic_gameplay.mp4")
    st_short = _run_web_job(
        client,
        out_dir,
        {
            "local_path": str(short_video),
            "clip_count": "10",
            "clip_duration": "40",
            "automatic_duration": "false",
        },
    )
    assert st_short["status"] == "completed", st_short
    assert len(st_short["clips"]) < 10
    assert st_short["selection_note"], "Expected explanation when fewer clips than requested are produced"
