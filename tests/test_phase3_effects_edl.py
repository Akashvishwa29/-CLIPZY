"""Phase 3 tests: independent + end-to-end validation of zooms, memes, SFX, audio mixing, and EDL."""
from __future__ import annotations

import json
import subprocess
import wave
from pathlib import Path

import cv2
import numpy as np
import pytest

from clipper.assets_gen import ensure_meme_assets, ensure_sfx_assets
from clipper.config import RenderProfile
from clipper.edl import EditDecisionList, ZoomEvent, validate_edl
from clipper.framing import LayoutInfo
from clipper.pipeline import run_local_pipeline
from clipper.render import render_vertical_clip
from tests.generate_test_video import generate_synthetic_gameplay_video


def test_assets_and_edl_validation(tmp_path: Path):
    memes = ensure_meme_assets()
    assert {"funny_lol", "epic_fail", "shock_omg", "crash_impact", "clutch_gg"}.issubset(set(memes.keys()))
    for p in memes.values():
        im = cv2.imread(str(p), cv2.IMREAD_UNCHANGED)
        assert im is not None and im.shape[2] == 4

    sfx = ensure_sfx_assets()
    assert {"whoosh", "impact", "surprise", "funny", "fail", "celebration"}.issubset(set(sfx.keys()))
    for p in sfx.values():
        with wave.open(str(p), "rb") as w:
            assert w.getnframes() > 4000

    # Invalid zoom timestamp should raise ValueError
    bad_edl = EditDecisionList(
        clip_id="clip_01",
        source_video="test.mp4",
        source_start=0.0,
        source_end=35.0,
        clip_duration=35.0,
        main_event_source_time=20.0,
        main_event_clip_time=20.0,
        layout="blurred_fit",
        output_resolution="720x1280",
        fps=30,
        encoder="libx264",
        zoom_events=[ZoomEvent(start=34.0, end=40.0, peak_scale=1.15, kind="punch_in")],
    )
    with pytest.raises(ValueError):
        validate_edl(bad_edl)


def test_independent_zoom_meme_and_sfx(tmp_path: Path):
    test_root = Path(__file__).resolve().parent / "output"
    src_video = generate_synthetic_gameplay_video(test_root / "synthetic_gameplay.mp4")
    profile = RenderProfile.from_flags(low_resource=True)
    layout = LayoutInfo(layout="blurred_fit", src_width=1280, src_height=720)

    # 1. Independent Zoom test: render 4s clip without zoom vs with 1.25x zoom at t=1.5..3.0s
    no_zoom_mp4 = tmp_path / "no_zoom.mp4"
    with_zoom_mp4 = tmp_path / "with_zoom.mp4"
    render_vertical_clip(src_video, 10.0, 14.0, no_zoom_mp4, profile, layout_info=layout)
    render_vertical_clip(
        src_video,
        10.0,
        14.0,
        with_zoom_mp4,
        profile,
        layout_info=layout,
        zoom_events=[ZoomEvent(start=1.0, end=3.2, peak_scale=1.25, kind="impact_zoom")],
    )
    c0, c1 = cv2.VideoCapture(str(no_zoom_mp4)), cv2.VideoCapture(str(with_zoom_mp4))
    c0.set(cv2.CAP_PROP_POS_MSEC, 2000)
    c1.set(cv2.CAP_PROP_POS_MSEC, 2000)
    _, f0 = c0.read()
    _, f1 = c1.read()
    c0.release()
    c1.release()
    # Compare the centered gameplay strip (438:842) where the zoom is applied
    g0 = f0[438:842, :]
    g1 = f1[438:842, :]
    assert float(np.abs(g1.astype(int) - g0.astype(int)).mean()) > 6.0, "Zoom effect did not alter center gameplay frame"

    # 2. Independent Meme overlay test
    memes = ensure_meme_assets()
    from clipper.edl import MemeOverlayEvent, SfxEvent

    meme_ev = MemeOverlayEvent(
        meme_key="shock_omg",
        asset_path=str(memes["shock_omg"]),
        start=1.0,
        end=3.0,
        x=480,
        y=120,
        width=200,
        height=130,
        reason="test",
    )
    meme_mp4 = tmp_path / "meme.mp4"
    render_vertical_clip(src_video, 10.0, 14.0, meme_mp4, profile, layout_info=layout, meme_overlays=[meme_ev])
    cm = cv2.VideoCapture(str(meme_mp4))
    cm.set(cv2.CAP_PROP_POS_MSEC, 300)
    _, fm_before = cm.read()
    cm.set(cv2.CAP_PROP_POS_MSEC, 2000)
    _, fm_during = cm.read()
    cm.release()
    roi_before = fm_before[120:250, 480:680]
    roi_during = fm_during[120:250, 480:680]
    assert float(np.abs(roi_during.astype(int) - roi_before.astype(int)).mean()) > 15.0, "Meme overlay not visible at target ROI"

    # 3. Independent SFX mix test (check audio energy spike at SFX timestamp & no clipping)
    sfx = ensure_sfx_assets()
    sfx_ev = SfxEvent(sfx_key="impact", asset_path=str(sfx["impact"]), time=1.5, gain=0.6, ducked_for_speech=False)
    sfx_mp4 = tmp_path / "sfx.mp4"
    render_vertical_clip(src_video, 45.0, 49.0, sfx_mp4, profile, layout_info=layout, sfx_events=[sfx_ev])
    wav_out = tmp_path / "sfx_out.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(sfx_mp4), "-ac", "1", "-ar", "16000", str(wav_out)], check=True)
    with wave.open(str(wav_out), "rb") as w:
        samples = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    assert float(np.max(np.abs(samples))) <= 0.99, "Audio clipped!"
    # Energy around t=1.5..1.9s should exceed quiet baseline at t=0.2..0.6s
    e_quiet = float(np.sqrt(np.mean(samples[3200:9600] ** 2)))
    e_sfx = float(np.sqrt(np.mean(samples[24000:30400] ** 2)))
    assert e_sfx > e_quiet * 2.0, f"Expected SFX boost at t=1.5s, got quiet={e_quiet:.4f}, sfx={e_sfx:.4f}"


def test_phase3_complete_edited_mp4_end_to_end():
    test_root = Path(__file__).resolve().parent / "output"
    src_video = generate_synthetic_gameplay_video(test_root / "synthetic_gameplay.mp4")

    out_dir = test_root / "phase3_clips"
    work_dir = test_root / "phase3_work"
    result = run_local_pipeline(
        video_path=src_video,
        output_dir=out_dir,
        work_dir=work_dir,
        low_resource=True,
        language="en",
        max_clips=2,
    )
    assert result["status"] == "completed"
    assert len(result["clips"]) >= 1
    assert all(p.suffix == ".mp4" for p in out_dir.iterdir()), "Final output dir must contain only MP4 files"

    # Confirm at least one clip applied captions, zooms, meme overlays, SFX, and generated a valid EDL
    clip0 = result["clips"][0]
    assert clip0["captions_rendered"] is True
    assert clip0["zooms_count"] >= 1
    assert clip0["memes_count"] >= 1
    assert clip0["sfx_count"] >= 1

    edl_path = Path(clip0["edl_path"])
    assert edl_path.exists()
    edl_data = json.loads(edl_path.read_text(encoding="utf-8"))
    assert edl_data["clip_duration"] == clip0["duration"]
    assert len(edl_data["zoom_events"]) >= 1
    assert len(edl_data["meme_overlays"]) >= 1
    assert len(edl_data["sfx_events"]) >= 1

    # Verify meme overlay actually rendered onto video frame inside its scheduled window
    m = edl_data["meme_overlays"][0]
    mp4 = Path(clip0["output_mp4"])
    cap = cv2.VideoCapture(str(mp4))
    cap.set(cv2.CAP_PROP_POS_MSEC, (m["start"] + 0.5) * 1000.0)
    ok, frame = cap.read()
    cap.release()
    assert ok and frame is not None
    roi = frame[m["y"] : m["y"] + m["height"], m["x"] : m["x"] + m["width"]]
    assert float(roi.std()) > 15.0, "Expected non-uniform meme graphic pixels in scheduled overlay box"

    # Full decode test
    dec = subprocess.run(["ffmpeg", "-v", "error", "-i", str(mp4), "-f", "null", "-"], capture_output=True, text=True)
    assert dec.returncode == 0, dec.stderr
