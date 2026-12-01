"""Local channel profiles and rendered watermark checks with no Google access."""
import io
import json
from types import SimpleNamespace

import cv2
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from clipper import web, youtube_web
from tests.test_compare_phase2_matching import _synth_multi_event_video


def _logo(color):
    buffer = io.BytesIO()
    Image.new("RGBA", (104, 104), color).save(buffer, "PNG")
    return buffer.getvalue()


def _finished(response):
    assert response.status_code == 200, response.text
    states = [event["state"] for line in response.text.splitlines() if (event := json.loads(line))["type"] == "status"]
    assert states[-1]["status"] == "completed", states[-1]
    clip, = states[-1]["clips"]
    return clip


def _check_logo(path, channel, *, bottom_left=False):
    capture = cv2.VideoCapture(str(path))
    try:
        for timestamp in (1500, 5500):
            capture.set(cv2.CAP_PROP_POS_MSEC, timestamp)
            ok, frame = capture.read()
            assert ok
            region = frame[1150:1170, 85:105] if bottom_left else frame[84:100, 620:640]
            color = region.mean(axis=(0, 1))
            assert color[channel] > 180
            assert max(value for index, value in enumerate(color) if index != channel) < 70
    finally:
        capture.release()


def test_channel_watermarks_remain_isolated_and_export_on_both_routes(tmp_path, monkeypatch):
    active = {"id": "UCfirst", "name": "First fixture"}
    monkeypatch.setattr(youtube_web, "auth", SimpleNamespace(active_profile=lambda: active))
    monkeypatch.setitem(web._TEST_CONFIG, "low_resource", True)
    for key in ("output_dir_override", "work_dir_override", "compare_output_dir_override", "compare_work_dir_override"):
        monkeypatch.setitem(web._TEST_CONFIG, key, tmp_path / key)
    origin = "http://127.0.0.1:8765"
    client = TestClient(web.app, base_url=origin)
    headers = {"Origin": origin}
    config = {"clip_count": "1", "clip_duration": "20", "output_resolution": "720p", "stream": "1",
              "enable_memes": "false", "enable_zooms": "false", "enable_sound_effects": "false"}
    a = _synth_multi_event_video(tmp_path / "a.mp4", 40, [{"t": 16, "kind": "vehicle_damage"}], seed=51)
    b = _synth_multi_event_video(tmp_path / "b.mp4", 40, [{"t": 20, "kind": "vehicle_damage"}], seed=52)

    response = client.post("/api/youtube/branding", headers=headers, data={"channel_id": "UCfirst"},
                           files={"watermark": ("logo.png", _logo((255, 0, 0, 255)), "image/png")})
    assert response.status_code == 200 and response.json()["available"]
    preview = client.get("/api/youtube/branding/preview", params={"channel_id": "UCfirst"})
    assert Image.open(io.BytesIO(preview.content)).getpixel((10, 10)) == (255, 0, 0, 255)
    item = _finished(client.post("/api/generate", data={
        **config, "local_path": str(a), "watermark_channel_id": "UCfirst",
    }))
    _check_logo(web._TEST_CONFIG["output_dir_override"] / item["filename"], channel=2)

    active.update(id="UCsecond", name="Second fixture")
    assert client.get("/api/youtube/branding").json()["available"] is False
    assert client.get("/api/youtube/branding/preview", params={"channel_id": "UCfirst"}).status_code == 404
    with pytest.raises(ValueError, match="channel changed"):
        youtube_web.snapshot_branding("UCfirst", tmp_path)
    denied = client.post("/api/youtube/branding", headers=headers, data={"channel_id": "UCfirst"},
                         files={"watermark": ("logo.png", _logo((0, 255, 0, 255)), "image/png")})
    assert denied.status_code == 409
    response = client.post("/api/youtube/branding", headers=headers, data={"channel_id": "UCsecond"},
                           files={"watermark": ("logo.png", _logo((0, 255, 0, 255)), "image/png")})
    assert response.status_code == 200
    placement = {"channel_id": "UCsecond", "position": "bottom_left", "size_percent": 20, "opacity_percent": 85}
    assert client.put("/api/youtube/branding/placement", headers=headers, json=placement).status_code == 200
    assert client.put("/api/youtube/branding/placement", headers=headers,
                      json={**placement, "channel_id": "UCfirst"}).status_code == 409
    assert client.put("/api/youtube/branding/placement", headers=headers,
                      json={**placement, "opacity_percent": 0}).status_code == 422
    item = _finished(client.post("/api/compare/generate", data={
        **config, "local_path_a": str(a), "local_path_b": str(b), "category": "destruction",
        "watermark_channel_id": "UCsecond",
    }))
    _check_logo(web._TEST_CONFIG["compare_output_dir_override"] / item["filename"], channel=1, bottom_left=True)
    assert client.delete("/api/youtube/branding?channel_id=UCsecond", headers=headers).json()["available"] is False
    active.update(id="UCfirst", name="First fixture")
    assert client.get("/api/youtube/branding").json()["available"] is True
