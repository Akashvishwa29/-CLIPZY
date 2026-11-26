"""Developer mock YouTube protocol tests. No live service or real upload is used."""
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from clipper import youtube_web
from clipper.web import app
from clipper.youtube_auth import DesktopClient, StudioError, YouTubeAuth
from clipper.youtube_review import StudioLibrary
from clipper.youtube_upload import CHUNK_SIZE, INSERT, UploadEngine
from tests.test_youtube_auth import MockVault

ORIGIN = "http://127.0.0.1:8765"
CHANNEL = "UCmock"
MOCK_ID = "MOCK_VIDEO1"
SESSION = "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=mock-session"


@pytest.fixture
def mock_studio(tmp_path, monkeypatch):
    library = StudioLibrary(tmp_path / "studio")
    source = tmp_path / "video.mp4"
    source.write_bytes(b"x" * (CHUNK_SIZE + 40))
    clip_id = library.retain(source, {"duration": 20, "resolution": "720x1280"}, {"comparison": False}, "en")
    config = DesktopClient("desktop-test.apps.googleusercontent.com", "dummy", True)
    vault = MockVault()
    auth = YouTubeAuth(tmp_path / "credentials.json", vault=vault)
    monkeypatch.setattr(auth, "_settings", lambda: config)
    vault[auth._key(config)] = {"channel_id": CHANNEL, "expires_at": time.time() + 3600,
                                "access_token": "mock-access", "refresh_token": "mock-refresh"}
    engine = UploadEngine(library, auth, wait=lambda _: None)
    monkeypatch.setattr(youtube_web, "uploads", engine)
    monkeypatch.setattr(youtube_web, "library", library)
    monkeypatch.setattr(youtube_web, "auth", auth)
    client = TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    review = {"title": "Mock upload", "description": "Review fixture", "hashtags": ["#Highlight"], "tags": ["clip"],
              "category": "22", "language": "en", "audience": False, "disclosure": True, "confirmed": True,
              "visibility": "private", "channel_id": CHANNEL}
    return client, engine, auth, clip_id, review


def _channel():
    return 200, {}, {"items": [{"id": CHANNEL, "snippet": {"title": "Mock Channel"}}]}


def _video(visibility="private", processing="processing"):
    return 200, {}, {"items": [{
        "id": MOCK_ID, "snippet": {"channelId": CHANNEL},
        "status": {"privacyStatus": visibility, "uploadStatus": "uploaded"},
        "processingDetails": {"processingStatus": processing},
    }]}


def _submit(client, clip_id, review):
    base = f"/api/youtube/clips/{clip_id}"
    confirm = client.post(base + "/confirm", json=review)
    assert confirm.status_code == 200, confirm.text
    return client.post(base + "/upload", json={"review": review, **confirm.json()})


def _done(engine):
    until = time.monotonic() + 5
    while engine.active and time.monotonic() < until:
        time.sleep(0.005)
    assert not engine.active
    return engine._all()[0]


def test_mock_upload_approval_server_progress_cancel_restart_and_duplicate(mock_studio, monkeypatch):
    client, engine, auth, clip_id, review = mock_studio
    calls, entered, proceed = [], threading.Event(), threading.Event()

    def google(method, url, **kwargs):
        assert kwargs.get("token") == "mock-access"
        assert url.startswith("https://www.googleapis.com/")
        calls.append((method, url, kwargs.get("headers", {}).get("Content-Range")))
        if "/channels?" in url:
            return _channel()
        if url == INSERT:
            body = json.loads(kwargs["body"])
            assert body["snippet"]["description"] == "Review fixture\n\n#Highlight"
            assert body["status"] == {"privacyStatus": "private", "selfDeclaredMadeForKids": False,
                                      "containsSyntheticMedia": True}
            return 200, {"Location": SESSION}, {}
        if "/youtube/v3/videos?" in url and method == "GET":
            return _video()
        assert url == SESSION and method == "PUT"
        content_range = kwargs["headers"]["Content-Range"]
        if content_range.startswith("bytes 0-"):
            entered.set()
            assert proceed.wait(5)
            return 308, {"Range": f"bytes=0-{CHUNK_SIZE - 1}"}, {}
        if content_range.startswith("bytes */"):
            return 308, {"Range": f"bytes=0-{CHUNK_SIZE - 1}"}, {}
        assert content_range == f"bytes {CHUNK_SIZE}-{CHUNK_SIZE+39}/{CHUNK_SIZE+40}"
        assert len(kwargs["body"]) == 40
        return 201, {}, {"id": MOCK_ID}

    monkeypatch.setattr(auth, "request", google)
    endpoint = f"/api/youtube/clips/{clip_id}"
    assert client.post(endpoint + "/confirm", json={**review, "confirmed": False}).status_code == 422
    assert client.post(endpoint + "/confirm", json={key: value for key, value in review.items() if key != "audience"}).status_code == 422
    assert not calls
    token = client.post(endpoint + "/confirm", json=review).json()["confirmation"]
    assert client.post(endpoint + "/upload", json={"review": {**review, "title": "Changed"}, "confirmation": token}).status_code == 409
    assert client.post(endpoint + "/upload", json={"review": review, "confirmation": token}).status_code == 409
    started = _submit(client, clip_id, review)
    assert started.status_code == 202, started.text
    assert entered.wait(5)
    try:
        job = client.get("/api/youtube/uploads").json()["uploads"][0]
        assert job["bytes"] == 0
        assert job["state"] == "uploading"
        assert engine._get(job["id"])["total"] == CHUNK_SIZE + 40
        assert SESSION not in json.dumps(engine._get(job["id"]))
        assert auth.vault.get("upload:" + job["id"]) == SESSION
        assert _submit(client, clip_id, review).status_code == 409
        assert client.post(f"/api/youtube/uploads/{job['id']}/pause").status_code == 200
    finally:
        proceed.set()
    assert _done(engine)["bytes"] == CHUNK_SIZE
    assert engine._get(job["id"])["state"] == "paused"

    # A new engine and process-lock acquisition simulate restarting the local app.
    restarted = UploadEngine(engine.library, auth, wait=lambda _: None)
    monkeypatch.setattr(youtube_web, "uploads", restarted)
    assert _submit(client, clip_id, review).status_code == 202
    final = _done(restarted)
    assert final["state"] == "uploaded" and final["bytes"] == CHUNK_SIZE + 40
    history = client.get("/api/youtube/uploads").json()["uploads"][0]
    assert history["url"] == f"https://www.youtube.com/watch?v={MOCK_ID}"
    assert history["actual_visibility"] == "private"
    assert history["processing"] == "processing"
    assert _submit(client, clip_id, review).status_code == 409
    assert len([call for call in calls if call[1] == INSERT]) == 1
    assert not auth.vault.get("upload:" + final["id"])


@pytest.mark.parametrize("available", [True, False])
def test_mock_lost_final_response_reconciles_or_blocks_replacement(mock_studio, monkeypatch, available):
    client, engine, auth, clip_id, review = mock_studio
    inserts = 0

    def google(method, url, **kwargs):
        nonlocal inserts
        if "/channels?" in url:
            return _channel()
        if url == INSERT:
            inserts += 1
            return 200, {"Location": SESSION}, {}
        if method == "GET":
            return _video()
        content_range = kwargs["headers"]["Content-Range"]
        if content_range.startswith("bytes 0-"):
            return 308, {"Range": f"bytes=0-{CHUNK_SIZE - 1}"}, {}
        if content_range.startswith("bytes */"):
            return (201, {}, {"id": MOCK_ID}) if available else (404, {}, {})
        raise StudioError("Mock network interruption", "network", 503)

    monkeypatch.setattr(auth, "request", google)
    assert _submit(client, clip_id, review).status_code == 202
    assert _done(engine)["state"] == ("uploaded" if available else "uncertain")
    assert _submit(client, clip_id, review).status_code == (409 if available else 202)
    assert _done(engine)["state"] == ("uploaded" if available else "uncertain")
    assert inserts == 1


@pytest.mark.parametrize(("reason", "code"), [("quotaExceeded", "quota"), ("invalidPrivacySetting", "visibility")])
def test_mock_quota_and_visibility_stop_upload(mock_studio, monkeypatch, reason, code):
    client, engine, auth, clip_id, review = mock_studio
    attempts = []

    def google(method, url, **kwargs):
        if "/channels?" in url:
            return _channel()
        assert url == INSERT and method == "POST"
        attempts.append(url)
        return 403, {}, {"error": {"errors": [{"reason": reason}]}}

    monkeypatch.setattr(auth, "request", google)
    review["visibility"] = "public"
    assert _submit(client, clip_id, review).status_code == 202
    final = _done(engine)
    assert final["error_code"] == code
    assert final["video_id"] is None and len(attempts) == 1
    if code == "visibility":
        assert client.get("/api/youtube/account").json()["restricted"] == ["public"]
        response = client.post(f"/api/youtube/clips/{clip_id}/confirm", json=review)
        assert response.status_code == 403


def test_mock_queue_pauses_after_quota_with_no_extra_insert(mock_studio, monkeypatch, tmp_path):
    client, engine, auth, clip_id, review = mock_studio
    entered, proceed = threading.Event(), threading.Event()
    inserts = []

    def google(method, url, **kwargs):
        if "/channels?" in url:
            return _channel()
        assert url == INSERT and method == "POST"
        inserts.append(url)
        entered.set()
        assert proceed.wait(5)
        return 403, {}, {"error": {"errors": [{"reason": "dailyLimitExceeded"}]}}

    monkeypatch.setattr(auth, "request", google)
    other = tmp_path / "another.mp4"
    other.write_bytes(b"another media digest")
    other_id = engine.library.retain(other, {"duration": 20, "resolution": "720x1280"}, {"comparison": False}, "en")
    assert _submit(client, clip_id, review).status_code == 202
    assert entered.wait(5)
    try:
        assert _submit(client, other_id, {**review, "title": "Second approved mock upload"}).status_code == 202
        jobs = client.get("/api/youtube/uploads").json()["uploads"]
        assert {job["state"] for job in jobs} == {"uploading", "queued"}
    finally:
        proceed.set()
    _done(engine)
    jobs = {job["clip_id"]: job for job in engine._all()}
    assert jobs[clip_id]["error_code"] == "quota"
    assert jobs[other_id]["state"] == "paused"
    assert len(inserts) == 1


def test_mock_history_refresh_keeps_upload_and_processing_distinct(mock_studio, monkeypatch):
    client, engine, auth, clip_id, review = mock_studio
    processing = "processing"
    visibility = "private"

    def google(method, url, **kwargs):
        if "/channels?" in url:
            return _channel()
        if url == INSERT:
            return 200, {"Location": SESSION}, {}
        if method == "GET":
            return _video(visibility, processing)
        if kwargs["headers"]["Content-Range"].startswith("bytes 0-"):
            return 308, {"Range": f"bytes=0-{CHUNK_SIZE - 1}"}, {}
        return 201, {}, {"id": MOCK_ID}

    monkeypatch.setattr(auth, "request", google)
    assert _submit(client, clip_id, review).status_code == 202
    job = _done(engine)
    assert job["processing"] == "processing" and job["state"] == "uploaded"
    processing, visibility = "succeeded", "unlisted"
    result = client.post(f"/api/youtube/uploads/{job['id']}/refresh").json()
    assert result["processing"] == "succeeded"
    assert result["requested_visibility"] == "private"
    assert result["actual_visibility"] == "unlisted"
    assert result["uploaded_at"] == job["uploaded_at"]
    assert client.delete(f"/api/youtube/clips/{clip_id}").json() == {"removed": True}
    assert client.get(f"/api/youtube/clips/{clip_id}").status_code == 404
    assert client.get("/api/youtube/uploads").json()["uploads"][0]["video_id"] == MOCK_ID
