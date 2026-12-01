"""End-to-end tests for Clipzy AI V2 Phases 5-8: Trend Radar, Planner & Analytics, Long Highlight 16:9, Optional Instagram."""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from clipper import v2_web, web
from clipper.branding import save_logo
from clipper.instagram import InstagramManager
from clipper.long_highlight import LongHighlightOptions, run_long_highlight_pipeline
from clipper.planner import PlannerAnalyticsStore
from clipper.trends import TrendRadarStore
from clipper.youtube_auth import StudioError
from tests.generate_test_video import generate_synthetic_gameplay_video


class _MemoryKeychain:
    def __init__(self):
        self.data = {}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value):
        self.data[key] = value

    def delete(self, key):
        self.data.pop(key, None)


def _sample_rss_fetcher(url: str) -> str:
    if "trends.google.com" in url:
        return """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0" xmlns:ht="https://trends.google.com/trending/rss">
          <channel>
            <item>
              <title>GTA 6 Trailer 2 Release Rumors</title>
              <link>https://trends.google.com/1</link>
              <pubDate>Mon, 01 Dec 2026 10:00:00 +0000</pubDate>
              <ht:approx_traffic>200K+</ht:approx_traffic>
            </item>
            <item>
              <title>Valorant Patch 10 Meta Shift</title>
              <link>https://trends.google.com/2</link>
              <pubDate>Mon, 01 Dec 2026 09:00:00 +0000</pubDate>
              <ht:approx_traffic>50K+</ht:approx_traffic>
            </item>
          </channel>
        </rss>"""
    if "news.google.com" in url or "feedburner.com" in url:
        return """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0">
          <channel>
            <item>
              <title>GTA 6 Trailer 2 Release Rumors</title>
              <link>https://example.com/gta6</link>
              <pubDate>Mon, 01 Dec 2026 10:30:00 +0000</pubDate>
            </item>
          </channel>
        </rss>"""
    if "topstories.json" in url:
        return "[101]"
    return '{"title": "Game engine update showcase", "score": 140, "url": "https://news.ycombinator.com/item?id=101"}'


def test_phase5_trend_radar_scoring_caching_and_fallback(tmp_path):
    store = TrendRadarStore(db_path=tmp_path / "v2.db", cache_ttl_sec=600)
    live = store.fetch_trends(category="gta", region="US", fetcher=_sample_rss_fetcher)
    assert live["provenance"] == "live"
    assert live["items"], "Expected scored trend items"
    top = live["items"][0]
    assert "GTA 6" in top["topic"]
    assert top["opportunity_score"] > 0
    assert top["confidence_score"] > 0
    assert top["competition_provenance"] == "estimated"
    assert top["score_inputs"]["source_count"] >= 2

    # Second read within TTL returns cached without failing
    cached = store.fetch_trends(category="gta", region="US", fetcher=lambda _u: (_ for _ in ()).throw(RuntimeError("network disabled")))
    assert cached["provenance"] == "cached"
    assert len(cached["items"]) == len(live["items"])

    # Force refresh on failing network records cooldown & degrades gracefully to cached snapshot
    degraded = store.fetch_trends(category="gta", region="US", force_refresh=True, fetcher=lambda _u: (_ for _ in ()).throw(OSError("offline")))
    assert degraded["provenance"] == "cached"
    assert degraded["errors"]
    assert len(store.list_history(category="gta")) == 1

    recs = store.recommend_today(live, channel_profile={"title": "Akash Gaming"}, recent_titles=["GTA V Stunts"])
    assert recs and recs[0]["suggested_workflow"] == "compare"


def test_phase6_planner_isolation_limits_ics_and_analytics(tmp_path):
    planner = PlannerAnalyticsStore(db_path=tmp_path / "v2.db")
    planner.save_goals("UC_A", daily_limit=1, weekly_limit=3, preferred_time="19:30", reminder_enabled=True)

    r1 = planner.create_item("UC_A", title="GTA VI Comparison", format_type="compare", scheduled_date="2026-12-01", status="planned")
    assert r1["cadence_warning"] is None

    # Exceeding daily limit raises an honest cadence warning
    r2 = planner.create_item("UC_A", title="Bonus Short", format_type="short", scheduled_date="2026-12-01", status="planned")
    assert r2["cadence_warning"] and "Daily cadence limit" in r2["cadence_warning"]

    # Channel isolation: UC_B cannot see, edit, or delete UC_A items
    assert planner.list_items("UC_B") == []
    with pytest.raises(KeyError):
        planner.update_item(r1["item"]["id"], "UC_B", status="ready")
    assert planner.delete_item(r1["item"]["id"], "UC_B") is False

    # ICS export & due reminders
    ics = planner.export_ics("UC_A")
    assert "BEGIN:VCALENDAR" in ics and "GTA VI Comparison" in ics
    rems = planner.due_reminders("UC_A", on_date="2026-12-01")
    assert len(rems) == 2

    # Mocked YouTube Data API v3 channel analytics + explicit unavailable scope metrics
    def _mock_yt(url: str, _token: str):
        if "channels?" in url:
            return {"items": [{"id": "UC_A", "snippet": {"title": "Channel Alpha"}, "statistics": {"subscriberCount": "1200", "viewCount": "45000", "videoCount": "18"}, "contentDetails": {"relatedPlaylists": {"uploads": "UU_A"}}}]}
        if "playlistItems?" in url:
            return {"items": [{"contentDetails": {"videoId": "vid1"}}]}
        return {"items": [{"id": "vid1", "snippet": {"title": "Top Clutch", "channelId": "UC_A", "publishedAt": "2026-11-28T00:00:00Z"}, "statistics": {"viewCount": "9800", "likeCount": "620", "commentCount": "41"}}]}

    analytics = planner.fetch_channel_analytics("UC_A", oauth_access_token="tok_a", api_fetcher=_mock_yt)
    assert analytics["provenance"] == "live"
    assert analytics["youtube_stats"]["subscriber_count"] == 1200
    assert analytics["recent_videos"][0]["views"] == 9800
    missing_names = {m["metric"] for m in analytics["missing_metrics"]}
    assert {"watch_time_hours", "ctr_and_impressions", "audience_retention_curve"} <= missing_names
    recs = planner.build_recommendations(analytics, planner.list_items("UC_A"), [])
    assert all(r["kind"] != "performance" for r in recs)
    assert planner.fetch_channel_analytics("UC_A")["youtube_stats"] is None


def test_phase7_long_highlight_16x9_with_chapters_and_watermark(tmp_path):
    src = generate_synthetic_gameplay_video(tmp_path / "lh_source.mp4")

    # Save a valid static PNG watermark cleanly
    from PIL import Image
    import io

    img = Image.new("RGBA", (128, 128), (139, 92, 246, 220))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    wm_path = save_logo(tmp_path / "studio", "UC_TEST", buf.getvalue())

    out_dir = tmp_path / "lh_out"
    work_dir = tmp_path / "lh_work"
    res = run_long_highlight_pipeline(
        source=src,
        output_dir=out_dir,
        work_dir=work_dir,
        options=LongHighlightOptions(
            segment_count=2,
            segment_duration=10.0,
            output_resolution="720p",
            enable_captions=True,
            watermark_path=str(wm_path),
            low_resource=True,
        ),
    )
    mp4 = Path(res["output_mp4"])
    assert mp4.is_file()
    assert res["resolution"] == "1280x720"
    assert len(res["chapters"]) == 2
    assert "00:00" in res["chapters_text"]

    # Validate actual streams, horizontal dimensions, chapter metadata, and full decode
    probe = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_streams", "-show_chapters", "-of", "json", str(mp4)],
            text=True,
        )
    )
    v = next(s for s in probe["streams"] if s["codec_type"] == "video")
    a = next(s for s in probe["streams"] if s["codec_type"] == "audio")
    assert v["codec_name"] == "h264"
    assert (v["width"], v["height"]) == (1280, 720)
    assert a["codec_name"] == "aac"
    assert len(probe.get("chapters") or []) == 2
    dec = subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(mp4), "-f", "null", "-"], capture_output=True)
    assert dec.returncode == 0
    assert res["quality_review"]["status"] in {"passed", "needs_review"}


def test_phase8_optional_instagram_gates_and_mock_publish():
    kc = _MemoryKeychain()
    mgr = InstagramManager(keychain=kc)
    assert mgr.status()["connected"] is False
    assert "BUSINESS" in mgr.status()["requirements"]["account_types"]

    # Personal accounts are rejected per official Meta Content Publishing rules
    with pytest.raises(StudioError) as personal_err:
        mgr.save_credentials(
            "178900",
            "tok_personal",
            transport=lambda _m, _u, _d: {"id": "178900", "username": "me", "account_type": "PERSONAL"},
        )
    assert personal_err.value.code == "ineligible_account"

    # Business account saves cleanly
    saved = mgr.save_credentials(
        "178901",
        "tok_biz_secret",
        transport=lambda _m, _u, _d: {"id": "178901", "username": "clipzy_creator", "account_type": "BUSINESS"},
    )
    assert saved["connected"] is True and saved["eligible"] is True

    # Must approve rights & Professional check, and provide public HTTPS video_url
    with pytest.raises(StudioError):
        mgr.publish_reel(video_url="https://cdn.example.com/r.mp4", caption="hi", confirmed_rights=False, confirmed_professional=True)
    with pytest.raises(StudioError) as local_err:
        mgr.publish_reel(video_url="http://127.0.0.1:8765/api/clips/x.mp4", caption="hi", confirmed_rights=True, confirmed_professional=True)
    assert local_err.value.code == "public_url_required"

    calls = []

    def _mock_graph(method, url, data):
        calls.append((method, url))
        if url.endswith("/media"):
            return {"id": "cont_999"}
        if "fields=status_code" in url:
            return {"status_code": "FINISHED"}
        if url.endswith("/media_publish"):
            return {"id": "ig_media_777"}
        raise AssertionError(url)

    pub = mgr.publish_reel(
        video_url="https://cdn.example.com/clip.mp4",
        caption="GTA 6 vs GTA V #gaming",
        confirmed_rights=True,
        confirmed_professional=True,
        transport=_mock_graph,
    )
    assert pub["status"] == "published"
    assert pub["media_id"] == "ig_media_777"
    assert len(calls) == 3

    mgr.disconnect()
    assert mgr.status()["connected"] is False


def test_v2_routes_end_to_end_and_long_highlight_web(tmp_path):
    orig_db = v2_web._V2_DB_OVERRIDE
    orig_out = v2_web._LONG_OUT_OVERRIDE
    orig_work = v2_web._LONG_WORK_OVERRIDE
    v2_web._V2_DB_OVERRIDE = tmp_path / "web_v2.db"
    v2_web._LONG_OUT_OVERRIDE = tmp_path / "web_lh_out"
    v2_web._LONG_WORK_OVERRIDE = tmp_path / "web_lh_work"

    try:
        client = TestClient(web.app, base_url="http://127.0.0.1:8765")
        assert client.get("/trends").status_code == 200
        assert client.get("/planner").status_code == 200
        assert client.get("/api/trends/sources").status_code == 200
        assert client.post("/api/planner/items", json={"title": "Web Plan", "format_type": "short", "scheduled_date": "2026-12-01"}).status_code == 200
        assert "Web Plan" in client.get("/api/planner").text
        assert client.get("/api/analytics").status_code == 200
        assert client.get("/api/instagram/status").status_code == 200
        # Non-loopback host rejected for Instagram
        bad_client = TestClient(web.app, base_url="http://evil.example.com")
        assert bad_client.get("/api/instagram/status").status_code == 403
    finally:
        v2_web._V2_DB_OVERRIDE = orig_db
        v2_web._LONG_OUT_OVERRIDE = orig_out
        v2_web._LONG_WORK_OVERRIDE = orig_work


def test_direct_youtube_research_is_separate_cached_and_read_only(tmp_path, monkeypatch):
    from urllib.parse import parse_qs, urlsplit

    from fastapi.testclient import TestClient

    from clipper import v2_web, youtube_web
    from clipper.web import app

    monkeypatch.setattr(v2_web, "_V2_DB_OVERRIDE", tmp_path / "research.sqlite")
    monkeypatch.delenv("CLIPZY_YOUTUBE_RESEARCH_API_KEY", raising=False)
    monkeypatch.setattr(youtube_web, "_selected_branding", lambda: None)
    origin = "http://127.0.0.1:8765"
    client = TestClient(app, base_url=origin)
    route = "/api/trends/youtube"
    headers = {"Origin": origin}
    assert client.post(route, json={"topic": "GTA"}).status_code == 403
    assert client.post(route, headers=headers, json={"topic": "GTA"}).json()["provenance"] == "unavailable"

    requests = []

    def google(method, url, **kwargs):
        assert method == "GET"
        assert kwargs["headers"] == {"X-Goog-Api-Key": "test-restricted-key"}
        parts = urlsplit(url)
        assert parts.netloc == "www.googleapis.com"
        query = parse_qs(parts.query)
        assert "key" not in query and query["regionCode"] == ["IN"]
        requests.append((parts.path, query))
        return 200, {}, {"items": [{
            "id": {"videoId": "AbC1234xyZ0"} if parts.path.endswith("/search") else "AbC1234xyZ0",
            "snippet": {"title": "Original test observation", "channelTitle": "Fixture", "publishedAt": "2026-11-30"},
        }]}

    monkeypatch.setenv("CLIPZY_YOUTUBE_RESEARCH_API_KEY", "test-restricted-key")
    monkeypatch.setattr(v2_web, "google_request", google)
    body = {"region": "IN", "topic": "GTA"}
    live = client.post(route, headers=headers, json=body).json()
    assert live["mode"] == "search" and live["provenance"] == "live"
    assert live["items"][0]["url"].endswith("AbC1234xyZ0")
    assert "opportunity_score" not in live["items"][0]
    assert requests[0][1]["order"] == ["viewCount"]
    assert "publishedAfter" in requests[0][1]
    assert client.post(route, headers=headers, json=body).json()["provenance"] == "cached"
    chart = client.post(route, headers=headers, json={"region": "IN"}).json()
    assert chart["mode"] == "chart" and requests[1][1]["chart"] == ["mostPopular"]
    assert len(requests) == 2


def test_live_analytics_route_uses_verified_active_token(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from clipper import planner as planner_module
    from clipper import youtube_web

    monkeypatch.setattr(v2_web, "_V2_DB_OVERRIDE", tmp_path / "authorized.sqlite")
    monkeypatch.setattr(youtube_web, "auth", SimpleNamespace(
        status=lambda: {"channel": {"id": "UC_A"}},
        token=lambda: ("fixture-access", "UC_A"),
    ))
    monkeypatch.setattr(youtube_web, "uploads", SimpleNamespace(poll=lambda: [
        {"channel": {"id": "UC_A"}, "state": "uploaded"},
        {"channel": {"id": "UC_B"}, "state": "uploaded"},
        {"channel": {}, "state": "uploaded"},
    ]))
    calls = []

    def google(method, url, *, token):
        calls.append((method, url, token))
        return 200, {}, {"items": [{"id": "UC_A", "snippet": {"title": "Fixture channel"},
                                    "statistics": {"viewCount": "73", "hiddenSubscriberCount": True}}]}

    monkeypatch.setattr(planner_module, "google_request", google)
    client = TestClient(web.app, base_url="http://127.0.0.1:8765")
    data = client.get("/api/analytics").json()
    assert data["provenance"] == "live"
    assert data["youtube_stats"]["view_count"] == 73
    assert data["youtube_stats"]["subscriber_count"] is None
    assert data["local_telemetry"]["channel_uploads_completed"] == 1
    assert calls[0][0] == "GET" and calls[0][2] == "fixture-access"
    assert client.get("/api/analytics?channel_id=UC_B").json()["youtube_stats"] is None
    assert TestClient(web.app, base_url="http://rebind.example").get("/api/analytics").status_code == 403
