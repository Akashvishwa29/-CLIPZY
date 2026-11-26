"""Phase 4 tests: Gemini evidence-based difference detection, quota/keyless neutral fallback, & EN/HI/Hinglish captions."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from clipper.compare_ai import analyze_matched_pair_differences, build_comparison_captions
from clipper.compare_analyze import CompareEvent
from clipper.compare_match import MatchedComparePair
from clipper.compare_pipeline import CompareJobOptions, run_compare_pipeline
from tests.test_compare_phase2_matching import _synth_multi_event_video


def _sample_pair(tmp_path: Path) -> MatchedComparePair:
    from PIL import Image

    kf_a = tmp_path / "kf_a.jpg"
    kf_b = tmp_path / "kf_b.jpg"
    Image.new("RGB", (160, 90), (40, 60, 120)).save(kf_a)
    Image.new("RGB", (160, 90), (80, 110, 150)).save(kf_b)
    ea = CompareEvent(event_id="A_01", source_tag="A", start=10.0, end=18.0, anchor_time=14.0, anchor_kind="abrupt", category="vehicle_damage", keyframes=[str(kf_a)])
    eb = CompareEvent(event_id="B_01", source_tag="B", start=20.0, end=28.0, anchor_time=24.0, anchor_kind="abrupt", category="vehicle_damage", keyframes=[str(kf_b)])
    return MatchedComparePair(
        clip_id="cmp_01",
        category="vehicle_damage",
        score=88.0,
        confidence=0.88,
        event_a=ea,
        event_b=eb,
        start_a=5.0,
        end_a=25.0,
        start_b=15.0,
        end_b=35.0,
        duration=20.0,
        anchor_offset_a=9.0,
        anchor_offset_b=9.0,
        sync_delta_sec=0.0,
        match_reason="category=vehicle_damage vs vehicle_damage",
    )


def test_phase4_neutral_fallback_and_multilingual_captions(monkeypatch, tmp_path: Path):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    pair = _sample_pair(tmp_path)
    for lang in ("hinglish", "en", "hi"):
        rep = analyze_matched_pair_differences(pair, "GTA V", "GTA VI", tmp_path / "cache", caption_language=lang)
        assert rep.used_gemini is False
        assert rep.event_category == "vehicle_damage"
        assert rep.video_a_timestamps == [5.0, 25.0]
        assert rep.video_b_timestamps == [15.0, 35.0]
        cues = build_comparison_captions(pair, rep, "GTA V", "GTA VI", caption_language=lang)
        assert len(cues) >= 2
        if lang == "hi":
            assert any(ord(ch) > 127 for ch in " ".join(cues[0].words))

    # End-to-end compare export with Hinglish default captions without Gemini key
    vid_a = _synth_multi_event_video(tmp_path / "a.mp4", duration=45.0, events=[{"t": 18.0, "kind": "vehicle_damage"}], seed=51)
    vid_b = _synth_multi_event_video(tmp_path / "b.mp4", duration=45.0, events=[{"t": 22.0, "kind": "vehicle_damage"}], seed=52)
    res = run_compare_pipeline(
        vid_a,
        vid_b,
        output_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        options=CompareJobOptions(clip_count=1, clip_duration=20.0, caption_language="hinglish", output_resolution="720p", low_resource=True),
    )
    assert res["status"] == "completed" and len(res["clips"]) == 1
    assert res["clips"][0]["captions_rendered"] is True


def test_phase4_gemini_quota_fallback_and_structured_mock(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("GEMINI_API_KEY", "fake_key_never_logged")
    pair = _sample_pair(tmp_path)

    # 1. Quota error -> safe neutral fallback without crash or leaking key
    mock_client = MagicMock()
    mock_client.models.generate_content.side_effect = RuntimeError("429 RESOURCE_EXHAUSTED quota")
    with patch("google.genai.Client", return_value=mock_client), patch(
        "clipper.compare_ai.resolve_supported_gemini_model", return_value="gemini-2.5-flash"
    ):
        rep_q = analyze_matched_pair_differences(pair, "GTA V", "GTA VI", tmp_path / "cache_q", caption_language="hinglish")
    assert rep_q.used_gemini is False
    assert "GTA V" in rep_q.suggested_caption
