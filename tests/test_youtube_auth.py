"""Developer mocks. These tests never authenticate or send anything to Google."""
import hashlib
import base64
import json
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from clipper import youtube_web
from clipper.web import app
from clipper.youtube_auth import YouTubeAuth, SCOPES, TOKEN_URL, REVOKE_URL


class MockVault(dict):
    set = dict.__setitem__

    def delete(self, key):
        self.pop(key, None)


def test_mock_google_oauth_callback_channel_refresh_and_revoke(tmp_path, monkeypatch):
    config = tmp_path / "credentials.json"
    config.write_text(json.dumps({"installed": {
        "client_id": "desktop-test.apps.googleusercontent.com", "client_secret": "mock-fixture",
    }}))
    requests = []
    revoked = False

    def google(method, url, **kwargs):
        requests.append((method, url, kwargs))
        if url == TOKEN_URL:
            params = parse_qs(kwargs["body"].decode())
            if revoked:
                return 400, {}, {"error": "invalid_grant"}
            return 200, {}, {"access_token": "mock-access", "refresh_token": "mock-refresh",
                             "scope": " ".join(SCOPES), "expires_in": 3600}
        if url == REVOKE_URL:
            assert parse_qs(kwargs["body"].decode()) == {"token": ["mock-refresh"]}
            return 200, {}, {}
        assert url.startswith("https://www.googleapis.com/youtube/v3/channels?")
        return 200, {}, {"items": [{"id": "UCmock", "snippet": {
            "title": "Mock Channel", "thumbnails": {"default": {"url": "https://yt3.googleusercontent.com/mock"}},
        }}]}

    vault = MockVault()
    monkeypatch.setattr(youtube_web, "auth", YouTubeAuth(config, vault=vault, transport=google))
    origin = "http://127.0.0.1:8765"
    client = TestClient(app, base_url=origin, follow_redirects=False)
    headers = {"Origin": origin}

    assert client.post("/api/youtube/connect", headers={"Origin": "https://example.org"}).status_code == 403
    assert client.get("/api/youtube/account", headers={"Host": "rebind.example"}).status_code == 403
    assert client.get("/api/youtube/account").json()["channel"] is None
    response = client.post("/api/youtube/connect", headers=headers, data={"accepted": "true"})
    assert response.status_code == 303 and "HttpOnly" in response.headers["set-cookie"]
    params = parse_qs(urlsplit(response.headers["location"]).query)
    state = params["state"][0]
    assert params["redirect_uri"] == [origin + "/"]
    assert params["code_challenge_method"] == ["S256"]
    assert "client_secret" not in params and not requests
    other_browser = TestClient(app, base_url=origin, follow_redirects=False)
    assert other_browser.get("/", params={"state": state, "code": "mock-code"}).headers["location"].endswith("failed")
    assert not requests
    response = client.get("/", params={"state": state, "code": "mock-code"})
    assert response.headers["location"] == "/youtube?connection=connected"
    sent = parse_qs(requests[0][2]["body"].decode())
    challenge = base64.urlsafe_b64encode(hashlib.sha256(sent["code_verifier"][0].encode()).digest()).decode().rstrip("=")
    assert challenge == params["code_challenge"][0]
    assert client.get("/", params={"state": state, "code": "replay"}).headers["location"].endswith("failed")

    saved = next(iter(vault.values()))["channels"]["UCmock"]["tokens"]
    saved["expires_at"] = 0
    account = client.get("/api/youtube/account").json()
    assert account["channel"]["name"] == "Mock Channel"
    assert "mock-access" not in json.dumps(account)
    assert any(b"grant_type=refresh_token" in args.get("body", b"") for _, _, args in requests)
    assert client.post("/api/youtube/disconnect", headers=headers).status_code == 200
    assert not vault and requests[-1][1] == REVOKE_URL

    response = client.post("/api/youtube/connect", headers=headers, data={"accepted": "true"})
    state = parse_qs(urlsplit(response.headers["location"]).query)["state"][0]
    client.get("/", params={"state": state, "code": "another-code"})
    next(iter(vault.values()))["channels"]["UCmock"]["tokens"]["expires_at"] = 0
    revoked = True
    assert client.get("/api/youtube/account").json()["error_code"] == "authorization"
    assert not vault


def test_saved_channels_migrate_switch_and_retain_separate_authorizations(tmp_path, monkeypatch):
    config = tmp_path / "credentials.json"
    client_id = "desktop-test.apps.googleusercontent.com"
    config.write_text(json.dumps({"installed": {"client_id": client_id, "client_secret": "mock-fixture"}}))
    vault = MockVault({f"authorization:{client_id}": {
        "channel_id": "UCfirst", "access_token": "access-first", "refresh_token": "refresh-first",
        "expires_at": 4_000_000_000,
    }})
    revoked = []

    def google(method, url, **kwargs):
        if url == TOKEN_URL:
            return 200, {}, {"access_token": "access-second", "refresh_token": "refresh-second",
                             "scope": " ".join(SCOPES), "expires_in": 3600}
        if url == REVOKE_URL:
            revoked.extend(parse_qs(kwargs["body"].decode())["token"])
            return 200, {}, {}
        token = kwargs["token"]
        assert token in ("access-first", "access-second")
        which = token.split("-")[1]
        return 200, {}, {"items": [{"id": f"UC{which}", "snippet": {"title": which}}]}

    auth = YouTubeAuth(config, vault=vault, transport=google)
    monkeypatch.setattr(youtube_web, "auth", auth)
    origin = "http://127.0.0.1:8765"
    client = TestClient(app, base_url=origin, follow_redirects=False)
    headers = {"Origin": origin}
    assert client.get("/api/youtube/account").json()["channel"]["id"] == "UCfirst"
    bind = client.post("/api/youtube/connect", headers=headers, data={"accepted": "true"})
    state = parse_qs(urlsplit(bind.headers["location"]).query)["state"][0]
    assert client.get("/", params={"state": state, "code": "second"}).headers["location"].endswith("connected")
    account = client.get("/api/youtube/account").json()
    assert account["channel"]["id"] == "UCfirst"
    assert [item["id"] for item in account["channels"]] == ["UCfirst", "UCsecond"]
    assert "refresh-first" not in json.dumps(account) and "refresh-second" not in json.dumps(account)
    assert client.post("/api/youtube/select-channel", json={"channel_id": "UCsecond"}).status_code == 403
    chosen = client.post("/api/youtube/select-channel", headers=headers, json={"channel_id": "UCsecond"})
    assert chosen.json()["channel"]["id"] == "UCsecond"
    assert auth.token() == ("access-second", "UCsecond")
    assert client.post("/api/youtube/disconnect", headers=headers).status_code == 200
    assert revoked == ["refresh-second"]
    assert client.get("/api/youtube/account").json()["channels"] == [{"id": "UCfirst", "name": "first", "avatar": ""}]
    assert client.post("/api/youtube/select-channel", headers=headers, json={"channel_id": "UCfirst"}).status_code == 200
    assert auth.token() == ("access-first", "UCfirst")
