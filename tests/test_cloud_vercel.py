"""Tests for Vercel cloud streaming, Blob storage helpers, and serverless safety."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from clipper import cloud_blob, web
from tests.generate_test_video import generate_synthetic_gameplay_video


def test_validate_vercel_blob_url_accepts_official_and_rejects_arbitrary():
    ok = cloud_blob.validate_vercel_blob_url(
        "https://abc123def456.public.blob.vercel-storage.com/clips/video.mp4"
    )
    assert ok.startswith("https://")
    ok_priv = cloud_blob.validate_vercel_blob_url(
        "https://abc123def456.private.blob.vercel-storage.com/uploads/raw.mp4"
    )
    assert ok_priv.startswith("https://")

    for bad in [
        "",
        "http://abc123.public.blob.vercel-storage.com/clips/v.mp4",
        "https://127.0.0.1:8765/api/clips/v.mp4",
        "https://evil.example.com/public.blob.vercel-storage.com/v.mp4",
        "file:///etc/passwd",
    ]:
        with pytest.raises(ValueError):
            cloud_blob.validate_vercel_blob_url(bad)


def test_system_info_reports_cloud_flags(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("BLOB_READ_WRITE_TOKEN", raising=False)
    client = TestClient(web.app, base_url="http://127.0.0.1:8765")
    sys_info = client.get("/api/system").json()
    assert sys_info["cloud_streaming"] is True
    assert sys_info["blob_enabled"] is False

    monkeypatch.setenv("BLOB_READ_WRITE_TOKEN", "vercel_blob_rw_test_token")
    sys_info2 = client.get("/api/system").json()
    assert sys_info2["blob_enabled"] is True


def test_ndjson_streaming_generate_and_blob_attachment(tmp_path):
    src_video = generate_synthetic_gameplay_video(tmp_path / "stream_src.mp4")
    out_dir = tmp_path / "stream_out"
    work_dir = tmp_path / "stream_work"

    orig = dict(web._TEST_CONFIG)
    web._TEST_CONFIG["low_resource"] = True
    web._TEST_CONFIG["output_dir_override"] = out_dir
    web._TEST_CONFIG["work_dir_override"] = work_dir

    fake_blob = {
        "url": "https://demo123.public.blob.vercel-storage.com/clips/clip_01.mp4",
        "download_url": "https://demo123.public.blob.vercel-storage.com/clips/clip_01.mp4?download=1",
        "pathname": "clips/clip_01.mp4",
    }

    try:
        client = TestClient(web.app, base_url="http://127.0.0.1:8765")
        with patch("clipper.web.upload_clip_to_blob", return_value=fake_blob):
            resp = client.post(
                "/api/generate",
                data={
                    "local_path": str(src_video),
                    "clip_count": "1",
                    "clip_duration": "15",
                    "output_resolution": "720p",
                    "stream": "1",
                },
            )
        assert resp.status_code == 200
        assert "application/x-ndjson" in resp.headers.get("content-type", "")

        events = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
        status_events = [ev for ev in events if ev.get("type") == "status"]
        assert status_events, "Expected at least one streamed status frame"
        final_state = status_events[-1]["state"]
        assert final_state["status"] == "completed", final_state
        assert len(final_state["clips"]) == 1
        c0 = final_state["clips"][0]
        assert c0["preview_url"] == fake_blob["url"]
        assert c0["download_url"] == fake_blob["download_url"]
    finally:
        web._TEST_CONFIG.update(orig)


def test_env_flag_literal_false_and_v2_gap_fixes(monkeypatch):
    from clipper import clips, framing

    for falsy in ("", "0", "false", "FALSE", "no", "off"):
        monkeypatch.setenv("VERCEL", falsy)
        monkeypatch.setenv("CLOUD_STREAMING", falsy)
        monkeypatch.delenv("VERCEL_ENV", raising=False)
        assert cloud_blob.cloud_streaming_enabled() is False

    monkeypatch.setenv("VERCEL", "1")
    assert cloud_blob.cloud_streaming_enabled() is True

    # Brightness-shifted & 1s shifted repeat visual event detection
    seq_a = [
        bytes([10 if i < 32 else 90 for i in range(64)]),
        bytes([30 if i < 32 else 110 for i in range(64)]),
        bytes([60 if i < 32 else 140 for i in range(64)]),
    ]
    fps = {
        1: seq_a[0], 2: seq_a[1], 3: seq_a[2],
        21: bytes(min(255, b + 20) for b in seq_a[0]),
        22: bytes(min(255, b + 20) for b in seq_a[1]),
        23: bytes(min(255, b + 20) for b in seq_a[2]),
    }
    assert clips._repeat_visual_event(2, 21, fps) is True

    # Multi-corner (>=3) facecam_track filter expression
    info = framing.LayoutInfo(
        layout="split_cam",
        src_width=1920,
        src_height=1080,
        face_box=(0, 0, 320, 240),
        facecam_track=((0.0, 40, 20), (4.0, 1560, 20), (8.0, 1560, 820)),
    )
    graph, _ = framing.build_base_vertical_graph(info, 720, 1280, 30)
    assert "if(lt(t,4.000),40,if(lt(t,8.000),1560,1560))" in graph
    assert "if(lt(t,4.000),20,if(lt(t,8.000),20,820))" in graph
