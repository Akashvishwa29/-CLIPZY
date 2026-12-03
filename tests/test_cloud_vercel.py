"""Tests for Vercel cloud streaming, Blob storage helpers, and serverless safety."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from clipper import cloud_blob, ingest, web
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


def test_hosted_publishing_keeps_desktop_routes_disabled(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    client = TestClient(web.app, base_url="http://127.0.0.1:8765")
    with patch.object(web.youtube_web.auth, "begin") as begin, patch.object(
        web.youtube_web.auth, "finish"
    ) as finish:
        assert client.post("/api/youtube/connect", data={"accepted": "true"}).status_code == 403
        assert client.get("/?code=fixture&state=fixture").status_code == 403
        assert client.get("/api/instagram/status").status_code == 403
        begin.assert_not_called()
        finish.assert_not_called()


@pytest.mark.parametrize(("diagnostic", "code", "message"), [
    ("Sign in to confirm you’re not a bot", "bot_verification", "requested bot verification"),
    ("Sign in if you've been granted access to this private video", "authentication_required", "authorized account"),
    ("This video is DRM protected", "restricted", "DRM-protected"),
    ("HTTP Error 429: Too Many Requests", "restricted", "rate-limited"),
])
def test_cloud_youtube_failures_are_actionable_and_sanitized(monkeypatch, diagnostic, code, message):
    monkeypatch.setenv("VERCEL", "1")
    url = "https://www.youtube.com/watch?v=fixture1234"
    client = TestClient(web.app, base_url="https://clipzy.example")
    with patch.object(ingest.subprocess, "run", return_value=subprocess.CompletedProcess(
        [], 1, "", f"ERROR: {diagnostic}\nhttps://example.com/signed-media?private=fixture",
    )) as command:
        response = client.post("/api/compare/probe", data={"youtube_url": url})
        assert response.status_code == 400
        assert response.json()["code"] == code
        assert message in response.json()["detail"]
        assert "./run_mac.sh" in response.json()["detail"]
        assert "Upload Video" in response.json()["detail"]
        assert "signed-media" not in response.text
        command.assert_called_once()
        args = command.call_args.args[0]
        assert "--ignore-config" in args and "--no-plugin-dirs" in args
        assert not any("cookies" in arg for arg in args)

        stream = client.post("/api/generate", data={"youtube_url": url, "stream": "1"})
        assert stream.status_code == 200
        final = [event["state"] for line in stream.text.splitlines() if (event := json.loads(line))["type"] == "status"][-1]
        assert final["status"] == "failed"
        assert final["error"] == response.json()["detail"]
        assert command.call_count == 2  # One lookup per independent request.


def test_youtube_section_access_denial_does_not_trigger_fallback(tmp_path):
    with patch.object(ingest.subprocess, "run", return_value=subprocess.CompletedProcess(
        [], 0, "https://example.com/signed-media?private=fixture", "",
    )), patch.object(ingest, "_run_cancellable", return_value=(1, "Server returned 403 Forbidden")) as run:
        with pytest.raises(ingest.YouTubeRetrievalError, match="denied") as exc:
            ingest.fetch_youtube_section(
                "https://youtu.be/fixture1234", 0, 15, tmp_path / "section.mp4", None,
            )
        assert exc.value.code == "restricted"
        run.assert_called_once()
        assert not (tmp_path / "section.mp4").exists()


def test_youtube_url_rejects_embedded_credentials():
    with pytest.raises(ValueError, match="without embedded credentials") as exc:
        ingest.validate_youtube_url("https://youtube.com:private@evil.example/watch?v=fixture1234")
    assert "private@" not in str(exc.value)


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
