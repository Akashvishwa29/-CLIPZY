"""Phase 4 tests: FastAPI lightweight web UI with browser-downloadable ephemeral clips."""
from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from clipper import web
from tests.generate_test_video import generate_synthetic_gameplay_video


def test_phase4_web_ui_and_local_workflow():
    test_root = Path(__file__).resolve().parent / "output"
    src_video = generate_synthetic_gameplay_video(test_root / "synthetic_gameplay.mp4")

    out_dir = test_root / "phase4_clips"
    work_dir = test_root / "phase4_work"
    web._TEST_CONFIG["low_resource"] = True
    web._TEST_CONFIG["output_dir_override"] = out_dir
    web._TEST_CONFIG["work_dir_override"] = work_dir

    client = TestClient(web.app, base_url="http://127.0.0.1:8765")

    # 1. Serve upgraded UI HTML & system status
    r_home = client.get("/")
    assert r_home.status_code == 200
    assert "Generate Viral Clips" in r_home.text
    assert "YouTube URL" in r_home.text
    assert client.get("/api/system").status_code == 200

    # 2. Invalid input returns real 400 error
    r_bad = client.post("/api/generate", data={"local_path": "/nonexistent/missing.mp4"})
    assert r_bad.status_code == 400

    # 3. Trigger real local pipeline via /api/generate
    with src_video.open("rb") as source:
        r_start = client.post("/api/generate", files={"video_file": (src_video.name, source, "video/mp4")})
    assert r_start.status_code == 200
    assert r_start.json()["status"] == "started"

    # Poll /api/status until completed (timeout 90s)
    deadline = time.monotonic() + 90.0
    final_st = None
    while time.monotonic() < deadline:
        st = client.get("/api/status").json()
        if st["status"] in ("completed", "failed"):
            final_st = st
            break
        time.sleep(0.5)

    assert final_st is not None, "Job did not finish within 90s"
    assert final_st["status"] == "completed", f"Web job failed: {final_st}"
    assert len(final_st["clips"]) >= 1
    assert all(p.suffix == ".mp4" for p in out_dir.iterdir())

    # 4. Verify clips are downloadable over HTTP from http://127.0.0.1:8765
    clip0 = final_st["clips"][0]
    r_dl = client.get(clip0["download_url"])
    assert r_dl.status_code == 200
    assert r_dl.headers["content-type"].startswith("video/mp4")
    assert len(r_dl.content) > 50_000

    studio_clip = f"/api/youtube/clips/{clip0['youtube_review_id']}"
    draft = client.get(studio_clip).json()
    assert draft["kind"] == "Create Clips"
    assert draft["resolution"] == clip0["resolution"]
    assert draft["metadata"]["title"]
    assert client.get(studio_clip + "/video", headers={"Range": "bytes=0-31"}).status_code == 206

    # 5. Path traversal guard
    assert client.get("/api/clips/../secret.mp4").status_code in (400, 404)

    # 6. Clear endpoint resets state cleanly
    r_clr = client.post("/api/clear")
    assert r_clr.status_code == 200
    assert client.get("/api/status").json()["clips"] == []
    assert client.get(studio_clip + "/video?download=true").content == r_dl.content
