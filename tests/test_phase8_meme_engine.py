"""Phase 8 tests: multi-source context-aware meme engine, diversity, formats, and UI API."""
from __future__ import annotations

import json
import subprocess
import time
import urllib.error
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from clipper import web
from clipper.assets_gen import (
    ensure_animated_meme_gifs,
    ensure_cutaway_meme_videos,
    ensure_meme_assets,
)
from clipper.clips import SelectedClip
from clipper.config import JobOptions
from clipper.edl import MemeOverlayEvent, ShakeEvent
from clipper.effects import apply_cutaway_timeline_shifts, plan_memes_and_sfx, plan_shake_events, plan_zoom_events
from clipper.framing import detect_layout
from clipper.meme_context import MemeMomentContext, analyze_meme_moments
from clipper.meme_history import MemeHistoryStore
from clipper.meme_providers import (
    GiphyProvider,
    VlipsyProvider,
    get_provider_statuses,
)
from clipper.meme_ranker import select_best_meme_for_moment
from clipper.pipeline import run_local_pipeline
from clipper.transcribe import TranscriptSegment, TranscriptionResult
from tests.generate_test_video import generate_synthetic_gameplay_video


def _ffprobe_info(mp4: Path) -> dict:
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(mp4)],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(res.stdout)


def test_context_understanding_and_hinglish_queries(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    from clipper.framing import LayoutInfo

    layout = LayoutInfo(layout="blurred_fit", src_width=1280, src_height=720)

    scenarios = [
        ("Bhai massive car crash explosion right now!", "crash"),
        ("Wait the police are chasing us sirens everywhere panic!", "panic"),
        ("Mission failed totally wasted what a disaster rip", "fail"),
        ("1000 IQ insane clutch stunt unbelievable headshot!", "stunt"),
        ("Arey bhai ye kya scene hai wait omg!", "shocked"),
    ]
    detected_emotions = []
    for text, expected_emotion in scenarios:
        clip = SelectedClip(
            clip_id="c1",
            start=10.0,
            end=45.0,
            duration=35.0,
            main_event_time=24.0,
            score=90.0,
            confidence=0.9,
            category="funny",
            title=text,
            reason=text,
        )
        tr = TranscriptionResult(
            segments=[TranscriptSegment(start=15.0, end=23.0, text=text, words=[])],
            language="en",
            full_text=text,
            backend="mock",
            model_name="mock",
            has_word_timestamps=False,
        )
        moments = analyze_meme_moments(clip, tr, None, 14.0, layout, meme_intensity="high")
        assert moments, f"Expected moments for scenario: {text}"
        detected_emotions.append(moments[0].emotion)
        assert moments[0].emotion == expected_emotion, (
            f"Expected {expected_emotion} for '{text}', got {moments[0].emotion}"
        )
        assert moments[0].queries, "Expected non-empty contextual search queries"

    assert len(set(detected_emotions)) == len(scenarios)


def test_meme_diversity_and_history_deduplication(tmp_path: Path):
    ensure_meme_assets()
    ensure_animated_meme_gifs()
    ensure_cutaway_meme_videos()

    hist = MemeHistoryStore(path=tmp_path / "meme_history.json")
    hist.reset_project_session()

    moments = [
        MemeMomentContext(clip_time=4.0, emotion="crash", queries=["car crash", "explosion boom"], recommended_technique="cutaway"),
        MemeMomentContext(clip_time=11.0, emotion="panic", queries=["panic reaction", "police chase"], recommended_technique="pip"),
        MemeMomentContext(clip_time=19.0, emotion="fail", queries=["mission failed", "epic fail"], recommended_technique="cutaway"),
        MemeMomentContext(clip_time=27.0, emotion="stunt", queries=["mind blown", "clutch victory"], recommended_technique="gif_overlay"),
    ]

    picked = []
    for m in moments:
        cand = select_best_meme_for_moment(m, meme_source="auto", meme_format="auto", meme_style="auto", history=hist)
        assert cand is not None
        assert cand.local_path and cand.local_path.exists()
        assert cand.reuse_permitted is True
        picked.append(cand)

    ids = [p.asset_id for p in picked]
    assert len(set(ids)) == len(picked), f"Repeated meme inside same project: {ids}"
    hashes = [p.content_hash for p in picked if p.content_hash]
    assert len(set(hashes)) == len(hashes), f"Duplicate content hash inside same project: {hashes}"

    recs = hist.recent_attributions(limit=10)
    assert len(recs) == len(picked)
    assert all(r["attribution"] for r in recs)


def test_provider_status_masking_and_fallback(monkeypatch, tmp_path: Path):
    monkeypatch.delenv("VLIPSY_API_KEY", raising=False)
    monkeypatch.delenv("GIPHY_API_KEY", raising=False)

    statuses = {s["id"]: s for s in get_provider_statuses()}
    assert statuses["vlipsy"]["available"] is False
    assert statuses["giphy"]["available"] is False
    assert statuses["kapwing"]["available"] is True
    assert statuses["local"]["available"] is True

    # Verify masked secret when provider key is present but HTTP fails (429 / timeout)
    secret_v = "vlipsy_secret_token_987654"
    secret_g = "giphy_secret_token_123456"
    monkeypatch.setenv("VLIPSY_API_KEY", secret_v)
    monkeypatch.setenv("GIPHY_API_KEY", secret_g)

    def _raise_429(*args, **kwargs):
        raise urllib.error.HTTPError("https://api.example.com", 429, "Rate Limited", {}, None)

    vp = VlipsyProvider()
    gp = GiphyProvider()
    with patch("clipper.meme_providers.urllib.request.urlopen", side_effect=_raise_429):
        assert vp.search("car crash") == []
        assert gp.search("car crash") == []

    assert secret_v not in vp.status()["detail"]
    assert secret_g not in gp.status()["detail"]

    # Fallback ranker should still return a permitted local/kapwing candidate
    hist = MemeHistoryStore(path=tmp_path / "hist_fb.json")
    hist.reset_project_session()
    m = MemeMomentContext(clip_time=5.0, emotion="panic", queries=["panic reaction"], recommended_technique="pip")
    cand = select_best_meme_for_moment(m, meme_source="auto", meme_format="auto", meme_style="auto", history=hist)
    assert cand is not None
    assert cand.provider in ("kapwing", "local")


def test_render_cutaway_gif_pip_and_caption_shift(tmp_path: Path):
    test_root = Path(__file__).resolve().parent / "output"
    src_video = generate_synthetic_gameplay_video(test_root / "synthetic_gameplay.mp4")

    # Render a single 32s vertical 720p clip through pipeline with memes_intensity='high'
    out_dir = tmp_path / "mp4_out"
    work_dir = tmp_path / "work"
    res = run_local_pipeline(
        video_path=src_video,
        output_dir=out_dir,
        work_dir=work_dir,
        low_resource=True,
        options=JobOptions(
            clip_count=1,
            clip_duration=32.0,
            automatic_duration=False,
            output_resolution="720p",
            editing_style="funny",
            meme_source="auto",
            meme_intensity="high",
            meme_format="auto",
            meme_style="gaming",
        ),
    )
    assert res["status"] == "completed"
    rec = res["clips"][0]
    mp4 = Path(rec["output_mp4"])
    assert mp4.exists() and rec["memes_count"] >= 2

    info = _ffprobe_info(mp4)
    dur = float(info["format"]["duration"])
    assert 30.0 <= dur <= 34.0, f"Unexpected clip duration after cutaway/PiP/GIF: {dur}s"
    v_stream = next(s for s in info["streams"] if s["codec_type"] == "video")
    a_stream = next(s for s in info["streams"] if s["codec_type"] == "audio")
    assert (int(v_stream["width"]), int(v_stream["height"])) == (720, 1280)
    assert a_stream["codec_name"] == "aac"

    edl = json.loads(Path(rec["edl_path"]).read_text(encoding="utf-8"))
    modes = {m["mode"] for m in edl["meme_overlays"]}
    assert modes, "Expected meme modes recorded in EDL"
    assert edl["caption_cues_count"] > 0

    # Also explicitly check cutaway timeline shift helper keeps duration exact & shifts cues
    from clipper.captions import CaptionCue
    from clipper.edl import SfxEvent, ZoomEvent

    cues = [CaptionCue(start=2.0, end=3.2, words=["Before"], active_idx=None), CaptionCue(start=10.0, end=12.0, words=["After"], active_idx=None)]
    memes = [
        MemeOverlayEvent(
            meme_key="k1",
            asset_path="/tmp/fake.mp4",
            start=6.0,
            end=7.5,
            x=0,
            y=0,
            width=720,
            height=1280,
            reason="crash",
            mode="cutaway",
            media_format="mp4",
        )
    ]
    trim_d, shifted_cues, _, _, _ = apply_cutaway_timeline_shifts(
        clip_duration=20.0,
        cues=cues,
        zoom_events=[ZoomEvent(start=10.0, end=11.0, peak_scale=1.1, kind="punch_in")],
        shake_events=[ShakeEvent(start=10.0, end=10.4, intensity=12)],
        meme_overlays=memes,
        sfx_events=[SfxEvent(sfx_key="whoosh", asset_path="/tmp/w.wav", time=10.0, gain=0.4, ducked_for_speech=False)],
    )
    assert trim_d == 18.5
    assert shifted_cues[0].start == 2.0
    assert shifted_cues[1].start == 11.5


def test_web_meme_endpoints_and_generation(tmp_path: Path):
    test_root = Path(__file__).resolve().parent / "output"
    src_video = generate_synthetic_gameplay_video(test_root / "synthetic_gameplay.mp4")

    out_dir = tmp_path / "web_clips"
    work_dir = tmp_path / "web_work"
    web._TEST_CONFIG["low_resource"] = True
    web._TEST_CONFIG["output_dir_override"] = out_dir
    web._TEST_CONFIG["work_dir_override"] = work_dir

    client = TestClient(web.app)

    status_resp = client.get("/api/memes/status")
    assert status_resp.status_code == 200
    body = status_resp.json()
    assert len(body["providers"]) == 4

    # Invalid meme parameter validation
    bad = client.post("/api/generate", data={"local_path": str(src_video), "meme_source": "invalid_src"})
    assert bad.status_code == 400

    start = client.post(
        "/api/generate",
        data={
            "local_path": str(src_video),
            "clip_count": "2",
            "clip_duration": "30",
            "automatic_duration": "false",
            "output_resolution": "720p",
            "meme_source": "auto",
            "meme_intensity": "high",
            "meme_format": "auto",
            "meme_style": "funny",
        },
    )
    assert start.status_code == 200

    deadline = time.monotonic() + 180.0
    final_st = None
    while time.monotonic() < deadline:
        st = client.get("/api/status").json()
        if st["status"] in ("completed", "failed"):
            final_st = st
            break
        time.sleep(0.5)

    assert final_st is not None and final_st["status"] == "completed", final_st
    assert len(final_st["clips"]) >= 1
    for c in final_st["clips"]:
        dl = client.get(c["download_url"])
        assert dl.status_code == 200
        assert dl.headers["content-type"].startswith("video/mp4")
        assert c.get("memes_count", 0) >= 1
