"""Phases 6 & 7 validation matrix: recovery, error cases, fixed/auto counts & durations, and Create Clips regression."""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

from fastapi.testclient import TestClient

from clipper import web
from clipper.compare_pipeline import CompareJobOptions, run_compare_pipeline
from tests.generate_test_video import generate_synthetic_gameplay_video
from tests.test_compare_phase2_matching import _synth_multi_event_video


def _ffprobe_check(mp4: Path, expected_dur: float | None = None, tol: float = 0.25) -> dict:
    assert mp4.exists() and mp4.stat().st_size > 15_000
    info = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(mp4)],
            text=True,
        )
    )
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    a = next(s for s in info["streams"] if s["codec_type"] == "audio")
    assert v["codec_name"] == "h264"
    assert a["codec_name"] == "aac"
    dur = float(info["format"]["duration"])
    if expected_dur is not None:
        assert abs(dur - expected_dur) <= tol, f"Expected {expected_dur}±{tol}s, got {dur}s"
    return {"duration": dur, "width": int(v["width"]), "height": int(v["height"])}


def test_phase6_checkpoint_recovery_missing_audio_and_cleanup(tmp_path: Path):
    events = [{"t": 20.0, "kind": "vehicle_damage"}, {"t": 55.0, "kind": "water_physics"}]
    va = _synth_multi_event_video(tmp_path / "no_audio_a.mp4", duration=75.0, events=events, seed=71, with_audio=False)
    vb = _synth_multi_event_video(tmp_path / "audio_b.mp4", duration=75.0, events=events, seed=72, with_audio=True)

    out_dir = tmp_path / "out_rec"
    work_dir = tmp_path / "work_rec"
    opts = CompareJobOptions(clip_count=2, clip_duration=22.0, output_resolution="720p", low_resource=True, meme_intensity="off")

    res1 = run_compare_pipeline(va, vb, output_dir=out_dir, work_dir=work_dir, options=opts)
    assert res1["status"] == "completed" and len(res1["clips"]) == 2
    assert res1["clips"][0]["audio_source_used"] == "video_b"
    # Verify temporary PNGs cleaned & output folder strictly contains MP4s only
    assert all(p.suffix == ".mp4" for p in out_dir.iterdir())
    assert list((work_dir / "cmp_01").glob("compare_captions/*.png")) == []

    # Resume exact same job -> should recover completed clips fast without re-rendering
    t0 = time.time()
    res2 = run_compare_pipeline(va, vb, output_dir=out_dir, work_dir=work_dir, options=opts)
    elapsed = time.time() - t0
    assert res2["status"] == "completed" and len(res2["clips"]) == 2
    assert all(c.get("recovered") is True for c in res2["clips"])
    assert elapsed < 3.0, f"Recovery should skip rendering quickly, took {elapsed:.2f}s"


def test_phase7_complete_validation_matrix(tmp_path: Path):
    # Long 210s source pair with 4 distinct spread-out matching events so 1x40s, 3x30s, 2x48s & Auto all fit cleanly
    events_a = [
        {"t": 25.0, "kind": "vehicle_damage"},
        {"t": 75.0, "kind": "water_physics"},
        {"t": 125.0, "kind": "destruction"},
        {"t": 175.0, "kind": "police_behaviour"},
    ]
    events_b = [
        {"t": 170.0, "kind": "police_behaviour"},
        {"t": 120.0, "kind": "destruction"},
        {"t": 70.0, "kind": "water_physics"},
        {"t": 30.0, "kind": "vehicle_damage"},
    ]
    va = _synth_multi_event_video(tmp_path / "long_a.mp4", duration=210.0, events=events_a, seed=81)
    vb = _synth_multi_event_video(tmp_path / "long_b.mp4", duration=210.0, events=events_b, seed=82)

    out_dir = tmp_path / "matrix_out"
    work_dir = tmp_path / "matrix_work"

    # Matrix Case 1: 1 clip x 40s
    r1 = run_compare_pipeline(va, vb, out_dir / "c1", work_dir / "w1", CompareJobOptions(clip_count=1, clip_duration=40.0, output_resolution="720p", low_resource=True))
    assert len(r1["clips"]) == 1
    _ffprobe_check(Path(r1["clips"][0]["output_mp4"]), expected_dur=40.0)

    # Matrix Case 2: 3 clips x 30s
    r2 = run_compare_pipeline(va, vb, out_dir / "c2", work_dir / "w2", CompareJobOptions(clip_count=3, clip_duration=30.0, output_resolution="720p", low_resource=True))
    assert len(r2["clips"]) == 3
    for c in r2["clips"]:
        _ffprobe_check(Path(c["output_mp4"]), expected_dur=30.0)

    # Matrix Case 3: Custom 2 clips x 48s
    r3 = run_compare_pipeline(va, vb, out_dir / "c3", work_dir / "w3", CompareJobOptions(clip_count=2, clip_duration=48.0, output_resolution="720p", low_resource=True))
    assert len(r3["clips"]) == 2
    for c in r3["clips"]:
        _ffprobe_check(Path(c["output_mp4"]), expected_dur=48.0)

    # Matrix Case 4: Auto quantity x Auto duration (30-50s)
    r4 = run_compare_pipeline(va, vb, out_dir / "c4", work_dir / "w4", CompareJobOptions(clip_count=None, automatic_duration=True, output_resolution="720p", low_resource=True))
    assert len(r4["clips"]) >= 2
    for c in r4["clips"]:
        info = _ffprobe_check(Path(c["output_mp4"]), expected_dur=None)
        assert 29.5 <= info["duration"] <= 50.5

    # Matrix Case 5: Insufficient footage for requested duration -> clean explanation, zero filler
    short_a = _synth_multi_event_video(tmp_path / "short_a.mp4", duration=25.0, events=[{"t": 12.0, "kind": "vehicle_damage"}], seed=91)
    short_b = _synth_multi_event_video(tmp_path / "short_b.mp4", duration=25.0, events=[{"t": 12.0, "kind": "vehicle_damage"}], seed=92)
    r_short = run_compare_pipeline(short_a, short_b, out_dir / "cs", work_dir / "ws", CompareJobOptions(clip_count=3, clip_duration=40.0, output_resolution="720p", low_resource=True))
    assert len(r_short["clips"]) == 0
    assert r_short["selection_note"]

    # Matrix Case 6: Create Clips Web API & UI Regression Check alongside Compare
    client = TestClient(web.app)
    assert client.get("/").status_code == 200
    assert client.get("/compare").status_code == 200
    assert client.get("/api/system").status_code == 200
    assert client.get("/api/memes/status").status_code == 200
    assert client.get("/api/status").status_code == 200
    assert client.get("/api/compare/status").status_code == 200
    assert client.post("/api/generate", data={"youtube_url": "https://notyoutube.com/watch?v=123"}).status_code == 400
    assert client.post("/api/compare/generate", data={"youtube_url_a": "https://bad.example.com/123", "youtube_url_b": str(vb)}).status_code == 400
