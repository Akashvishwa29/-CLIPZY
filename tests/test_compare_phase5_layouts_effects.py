"""Phase 5 tests: All Compare layouts (top_bottom, before_after, side_by_side, smart_auto), effects, memes, SFX & audio modes."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import cv2

from clipper.assets_gen import ensure_meme_assets, ensure_sfx_assets
from clipper.captions import CaptionCue
from clipper.compare_pipeline import CompareJobOptions, run_compare_pipeline
from clipper.compare_render import render_comparison_clip
from clipper.edl import MemeOverlayEvent, SfxEvent, ZoomEvent
from tests.test_compare_phase1_render import _ffprobe_verify, _make_synthetic_source
from tests.test_compare_phase2_matching import _synth_multi_event_video


def test_phase5_all_layouts_effects_and_audio_modes(tmp_path: Path):
    src_a = _make_synthetic_source(tmp_path / "a.mp4", 1280, 720, 30, 12.0, (180, 70, 20), (255, 220, 80), True, 220.0)
    src_b = _make_synthetic_source(tmp_path / "b.mp4", 1280, 720, 30, 12.0, (25, 130, 35), (90, 255, 160), True, 330.0)
    memes = ensure_meme_assets()
    sfx = ensure_sfx_assets()

    # 1. Before and After with crossfade, switch audio, callout, zoom, meme & SFX
    out_ba = tmp_path / "before_after.mp4"
    res_ba = render_comparison_clip(
        src_a,
        src_b,
        start_a=1.0,
        start_b=1.0,
        duration=8.0,
        output_mp4=out_ba,
        layout="before_after",
        audio_mode="switch",
        resolution="720p",
        captions=[CaptionCue(0.5, 6.5, ["Before", "and", "After", "Test"], active_idx=1)],
        zoom_events=[ZoomEvent(start=1.5, end=3.5, peak_scale=1.12, kind="impact_zoom")],
        meme_overlays=[MemeOverlayEvent(meme_key="shock_omg", asset_path=str(memes["shock_omg"]), start=4.2, end=6.0, x=500, y=40, width=180, height=110, reason="shock")],
        sfx_events=[SfxEvent(sfx_key="impact", asset_path=str(sfx["impact"]), time=3.9, gain=0.35, ducked_for_speech=True)],
        callout_window=(1.5, 3.2, "COMPARE MOMENT"),
    )
    assert res_ba.layout == "before_after"
    assert res_ba.audio_source_used == "switch"
    assert res_ba.memes_rendered == 1
    assert res_ba.sfx_rendered == 1
    _ffprobe_verify(out_ba, 720, 1280, 8.0)

    # Check frame t=1.5s shows Blue (A) and t=6.5s shows Green (B)
    cap = cv2.VideoCapture(str(out_ba))
    cap.set(cv2.CAP_PROP_POS_MSEC, 1500)
    _, f_first = cap.read()
    cap.set(cv2.CAP_PROP_POS_MSEC, 6500)
    _, f_second = cap.read()
    cap.release()
    assert f_first[:, :, 0].mean() > f_first[:, :, 1].mean() + 15
    assert f_second[:, :, 1].mean() > f_second[:, :, 0].mean() + 15

    # 2. Side by Side + Smart Auto
    out_sbs = tmp_path / "side_by_side.mp4"
    res_sbs = render_comparison_clip(src_a, src_b, 0.5, 0.5, 6.0, out_sbs, layout="side_by_side", resolution="720p", audio_mode="video_a")
    assert res_sbs.layout == "side_by_side"
    _ffprobe_verify(out_sbs, 720, 1280, 6.0)

    cap2 = cv2.VideoCapture(str(out_sbs))
    cap2.set(cv2.CAP_PROP_POS_MSEC, 2000)
    _, f_sbs = cap2.read()
    cap2.release()
    assert f_sbs[300:900, 40:320, 0].mean() > f_sbs[300:900, 40:320, 1].mean() + 15  # left pane is Blue (A)
    assert f_sbs[300:900, 400:680, 1].mean() > f_sbs[300:900, 400:680, 0].mean() + 15  # right pane is Green (B)

    out_smart = tmp_path / "smart_auto.mp4"
    res_smart = render_comparison_clip(src_a, src_b, 0.5, 0.5, 6.0, out_smart, layout="smart_auto", resolution="720p")
    assert res_smart.layout == "top_bottom"  # landscape inputs resolve to top_bottom
    _ffprobe_verify(out_smart, 720, 1280, 6.0)


def test_phase5_end_to_end_pipeline_with_effects_and_low_memes(tmp_path: Path):
    va = _synth_multi_event_video(tmp_path / "pa.mp4", duration=45.0, events=[{"t": 18.0, "kind": "vehicle_damage"}], seed=61)
    vb = _synth_multi_event_video(tmp_path / "pb.mp4", duration=45.0, events=[{"t": 22.0, "kind": "vehicle_damage"}], seed=62)
    res = run_compare_pipeline(
        va,
        vb,
        output_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        options=CompareJobOptions(
            clip_count=1,
            clip_duration=20.0,
            layout="side_by_side",
            audio_mode="switch",
            meme_intensity="low",
            enable_memes=True,
            enable_zooms=True,
            enable_sound_effects=True,
            enable_compare_effects=True,
            output_resolution="720p",
            low_resource=True,
        ),
    )
    assert res["status"] == "completed" and len(res["clips"]) == 1
    c = res["clips"][0]
    assert c["layout"] == "side_by_side"
    assert c["audio_source_used"] == "switch"
    assert c["sfx_rendered"] == 1
    _ffprobe_verify(Path(c["output_mp4"]), 720, 1280, 20.0)
