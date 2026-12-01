"""Phase 3 tests: Dedicated Compare UI routes, /api/compare/* endpoints, metadata probe, and isolation from Create Clips."""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

from fastapi.testclient import TestClient

from clipper import web
from tests.test_compare_phase2_matching import _synth_multi_event_video


def test_phase3_compare_routes_probe_and_generation(tmp_path: Path):
    events_a = [
        {"t": 18.0, "kind": "vehicle_damage"},
        {"t": 44.0, "kind": "water_physics"},
    ]
    events_b = [
        {"t": 40.0, "kind": "vehicle_damage"},
        {"t": 16.0, "kind": "water_physics"},
    ]
    vid_a = _synth_multi_event_video(tmp_path / "gtav_src.mp4", duration=60.0, events=events_a, seed=31)
    vid_b = _synth_multi_event_video(tmp_path / "gtavi_src.mp4", duration=60.0, events=events_b, seed=41)

    cmp_out = tmp_path / "cmp_clips"
    cmp_work = tmp_path / "cmp_work"
    web._TEST_CONFIG["low_resource"] = True
    web._TEST_CONFIG["compare_output_dir_override"] = cmp_out
    web._TEST_CONFIG["compare_work_dir_override"] = cmp_work

    client = TestClient(web.app, base_url="http://127.0.0.1:8765")

    # 1. Dedicated routes & category discovery
    page = client.get("/compare")
    assert page.status_code == 200
    assert "view-compare" in page.text
    assert "/static/compare.js" in page.text

    cats = client.get("/api/compare/categories")
    assert cats.status_code == 200
    assert any(c["id"] == "vehicle_damage" for c in cats.json()["categories"])

    # 2. Real metadata probe (no fake data)
    pr = client.post("/api/compare/probe", data={"local_path": str(vid_a)})
    assert pr.status_code == 200
    pdata = pr.json()
    assert pdata["resolution"] == "640x360"
    assert abs(float(pdata["duration"]) - 60.0) <= 1.0
    assert pdata["title"] == "gtav_src"

    # 3. Validation checks
    assert client.post("/api/compare/generate", data={"local_path_a": str(vid_a)}).status_code == 400
    assert client.post(
        "/api/compare/generate",
        data={"local_path_a": str(vid_a), "local_path_b": str(vid_b), "clip_count": "0"},
    ).status_code == 400
    assert client.post(
        "/api/compare/generate",
        data={"local_path_a": str(vid_a), "local_path_b": str(vid_b), "layout": "invalid_layout"},
    ).status_code == 400

    # 4. Run real Compare Web job (1 clip x 20 seconds)
    with vid_b.open("rb") as source:
        start = client.post(
            "/api/compare/generate",
            files={"video_file_b": (vid_b.name, source, "video/mp4")},
            data={
                "local_path_a": str(vid_a),
                "game_a": "GTA V",
                "game_b": "GTA VI",
                "clip_count": "1",
                "clip_duration": "20",
                "automatic_duration": "false",
                "caption_language": "hinglish",
                "output_resolution": "720p",
                "low_resource": "true",
            },
        )
    assert start.status_code == 200, start.text
    eff = start.json()["effective_settings"]
    assert eff["clip_count"] == 1
    assert eff["clip_duration"] == 20.0

    deadline = time.time() + 120.0
    final_st = None
    while time.time() < deadline:
        st = client.get("/api/compare/status").json()
        if st["status"] in ("completed", "failed"):
            final_st = st
            break
        time.sleep(0.4)

    assert final_st is not None and final_st["status"] == "completed", final_st
    assert len(final_st["clips"]) == 1
    c0 = final_st["clips"][0]
    assert c0["clip_type"] == "comparison"
    assert c0["filename"].endswith(".mp4")

    # Verify Create Clips state remained completely untouched & idle/independent
    cc_st = client.get("/api/status").json()
    assert cc_st["status"] != "running"
    assert all(c.get("clip_type") != "comparison" for c in cc_st.get("clips", []))

    # Verify downloadable MP4 stream
    dl = client.get(c0["download_url"])
    assert dl.status_code == 200
    assert dl.headers["content-type"].startswith("video/mp4")
    studio_clip = f"/api/youtube/clips/{c0['youtube_review_id']}"
    draft = client.get(studio_clip).json()
    assert draft["kind"] == "Compare"
    assert draft["resolution"] == c0["resolution"]
    assert draft["metadata"]["title"]
    assert client.get(studio_clip + "/video", headers={"Range": "bytes=0-31"}).status_code == 206

    probe = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_format", "-of", "json", str(cmp_out / c0["filename"])],
            text=True,
        )
    )
    assert abs(float(probe["format"]["duration"]) - 20.0) <= 0.25
