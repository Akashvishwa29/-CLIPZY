"""Mandatory verification for clip quantity, duration controls, summary & FFprobe output."""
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


def _run_web_job(client: TestClient, out_dir: Path, payload: dict, timeout_sec: float = 180.0) -> tuple[dict, dict]:
    import shutil

    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    r = client.post("/api/generate", data=payload)
    assert r.status_code == 200, f"Failed to start job: {r.text}"
    start_body = r.json()
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        st = client.get("/api/status").json()
        if st["status"] in ("completed", "failed"):
            return start_body, st
        time.sleep(0.5)
    raise AssertionError("Job timed out")


def test_mandatory_quantity_and_duration_combinations(tmp_path: Path):
    test_root = Path(__file__).resolve().parent / "output"
    long_video = generate_long_synthetic_gameplay_video(test_root / "synthetic_gameplay_long.mp4")
    short_video = generate_synthetic_gameplay_video(test_root / "synthetic_gameplay.mp4")

    out_dir = tmp_path / "clips"
    work_dir = tmp_path / "work"
    web._TEST_CONFIG["low_resource"] = True
    web._TEST_CONFIG["output_dir_override"] = out_dir
    web._TEST_CONFIG["work_dir_override"] = work_dir

    client = TestClient(web.app)

    # Validation checks: single source of truth rejects non-numeric / out-of-range / NaN
    assert client.post("/api/generate", data={"local_path": str(long_video), "clip_count": "0"}).status_code == 400
    assert client.post("/api/generate", data={"local_path": str(long_video), "clip_count": "31"}).status_code == 400
    assert client.post("/api/generate", data={"local_path": str(long_video), "clip_count": "custom"}).status_code == 400
    assert client.post("/api/generate", data={"local_path": str(long_video), "clip_duration": "14", "automatic_duration": "false"}).status_code == 400
    assert client.post("/api/generate", data={"local_path": str(long_video), "clip_duration": "91", "automatic_duration": "false"}).status_code == 400
    assert client.post("/api/generate", data={"local_path": str(long_video), "clip_duration": "nan", "automatic_duration": "false"}).status_code == 400

    # 1. Preset 1 clip + preset 40 seconds
    s1, st1 = _run_web_job(
        client,
        out_dir,
        {
            "local_path": str(long_video),
            "clip_count": "1",
            "clip_duration": "40",
            "automatic_duration": "false",
            "output_resolution": "720p",
        },
    )
    assert s1["effective_settings"]["clip_count"] == 1
    assert s1["effective_settings"]["clip_duration"] == 40.0
    assert st1["status"] == "completed", st1
    assert len(st1["clips"]) == 1
    dur1, w1, h1 = _ffprobe_duration_res(out_dir / st1["clips"][0]["filename"])
    assert 38.5 <= dur1 <= 41.5, f"Expected ~40s, got {dur1}s"
    assert (w1, h1) == (720, 1280)

    # 2. Custom 2 clips + custom 48 seconds
    s2, st2 = _run_web_job(
        client,
        out_dir,
        {
            "local_path": str(long_video),
            "clip_count": "2",
            "clip_duration": "48",
            "automatic_duration": "false",
            "output_resolution": "720p",
        },
    )
    assert s2["effective_settings"]["clip_count"] == 2
    assert s2["effective_settings"]["clip_duration"] == 48.0
    assert st2["status"] == "completed", st2
    assert len(st2["clips"]) == 2
    for c in st2["clips"]:
        dur, _, _ = _ffprobe_duration_res(out_dir / c["filename"])
        assert 46.5 <= dur <= 49.5, f"Expected ~48s custom duration, got {dur}s"

    # 3. Preset 3 clips + custom 45 seconds
    s3, st3 = _run_web_job(
        client,
        out_dir,
        {
            "local_path": str(long_video),
            "clip_count": "3",
            "clip_duration": "45",
            "automatic_duration": "false",
            "output_resolution": "720p",
        },
    )
    assert s3["effective_settings"]["clip_count"] == 3
    assert s3["effective_settings"]["clip_duration"] == 45.0
    assert st3["status"] == "completed", st3
    assert len(st3["clips"]) == 3
    for c in st3["clips"]:
        dur, _, _ = _ffprobe_duration_res(out_dir / c["filename"])
        assert 43.5 <= dur <= 46.5, f"Expected ~45s custom duration, got {dur}s"

    # 4. Custom 4 clips + preset 30 seconds
    s4, st4 = _run_web_job(
        client,
        out_dir,
        {
            "local_path": str(long_video),
            "clip_count": "4",
            "clip_duration": "30",
            "automatic_duration": "false",
            "output_resolution": "720p",
        },
    )
    assert s4["effective_settings"]["clip_count"] == 4
    assert s4["effective_settings"]["clip_duration"] == 30.0
    assert st4["status"] == "completed", st4
    assert len(st4["clips"]) == 4
    for c in st4["clips"]:
        dur, _, _ = _ffprobe_duration_res(out_dir / c["filename"])
        assert 28.5 <= dur <= 31.5, f"Expected ~30s preset duration, got {dur}s"

    # 5. Auto quantity + Auto duration (30-50s)
    s5, st5 = _run_web_job(
        client,
        out_dir,
        {
            "local_path": str(long_video),
            "clip_count": "auto",
            "clip_duration": "40",
            "automatic_duration": "true",
            "output_resolution": "720p",
        },
    )
    assert s5["effective_settings"]["clip_count"] == "auto"
    assert s5["effective_settings"]["automatic_duration"] is True
    assert st5["status"] == "completed", st5
    assert len(st5["clips"]) >= 2
    for c in st5["clips"]:
        dur, _, _ = _ffprobe_duration_res(out_dir / c["filename"])
        assert 29.5 <= dur <= 50.5, f"Expected 30-50s auto duration, got {dur}s"

    # 6. Insufficient suitable source footage report (6 clips x 45s on 115s video)
    _, st_short = _run_web_job(
        client,
        out_dir,
        {
            "local_path": str(short_video),
            "clip_count": "6",
            "clip_duration": "45",
            "automatic_duration": "false",
            "output_resolution": "720p",
        },
    )
    assert st_short["status"] == "completed", st_short
    assert len(st_short["clips"]) < 6
    assert "of 6 requested clips" in st_short["selection_note"]
