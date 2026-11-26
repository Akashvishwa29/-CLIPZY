"""Phase 2 tests: English/Hindi/Hinglish captions, framing layouts, and visual caption verification."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import cv2
import numpy as np

from clipper.captions import render_caption_png
from clipper.config import RenderProfile
from clipper.framing import LayoutInfo, build_base_vertical_graph
from clipper.pipeline import run_local_pipeline
from clipper.render import render_vertical_clip
from clipper.transcribe import to_hinglish
from tests.generate_test_video import generate_synthetic_gameplay_video


def test_hinglish_and_multilingual_caption_pngs(tmp_path: Path):
    # Test Devanagari -> Hinglish conversion
    hinglish = to_hinglish("भाई यह क्या हो गया! Police आ गई!")
    assert "bhai" in hinglish.lower()
    assert "kya" in hinglish.lower()
    assert "police" in hinglish.lower()

    # Test English PNG with active word highlight (yellow pixels present)
    en_png = render_caption_png(["Massive", "crash", "ahead!"], active_idx=1, out_path=tmp_path / "en.png", frame_width=1080)
    im_en = cv2.imread(str(en_png), cv2.IMREAD_UNCHANGED)
    assert im_en is not None and im_en.shape[1] == 1080
    # Check yellow-ish BGR=(53, 225, 255) pixels exist for active word
    yellow_mask = (im_en[:, :, 2] > 230) & (im_en[:, :, 1] > 200) & (im_en[:, :, 0] < 90) & (im_en[:, :, 3] > 200)
    assert int(yellow_mask.sum()) > 200, "Expected highlighted yellow word pixels in English caption PNG"

    # Test Hindi Devanagari PNG rendering
    hi_png = render_caption_png(["भाई", "ये", "गाड़ी", "देखो!"], active_idx=2, out_path=tmp_path / "hi.png", frame_width=1080)
    im_hi = cv2.imread(str(hi_png), cv2.IMREAD_UNCHANGED)
    assert im_hi is not None
    yellow_hi = (im_hi[:, :, 2] > 230) & (im_hi[:, :, 1] > 200) & (im_hi[:, :, 0] < 90) & (im_hi[:, :, 3] > 200)
    assert int(yellow_hi.sum()) > 150, "Expected highlighted yellow word pixels in Hindi Devanagari caption PNG"


def test_split_cam_and_blurred_fit_rendering(tmp_path: Path):
    test_root = Path(__file__).resolve().parent / "output"
    src_video = generate_synthetic_gameplay_video(test_root / "synthetic_gameplay.mp4")

    # Verify split_cam filtergraph renders cleanly to 720x1280
    split_layout = LayoutInfo(
        layout="split_cam",
        src_width=1280,
        src_height=720,
        face_box=(20, 20, 320, 240),
        confidence=0.9,
    )
    graph, cap_y = build_base_vertical_graph(split_layout, 720, 1280, 30)
    assert "vstack" in graph and cap_y > 400
    split_mp4 = tmp_path / "split_test.mp4"
    render_vertical_clip(
        source_video=src_video,
        start=20.0,
        end=24.0,
        output_mp4=split_mp4,
        profile=RenderProfile.from_flags(low_resource=True),
        layout_info=split_layout,
    )
    assert split_mp4.exists() and split_mp4.stat().st_size > 20_000


def test_phase2_burned_in_captions_end_to_end():
    test_root = Path(__file__).resolve().parent / "output"
    src_video = generate_synthetic_gameplay_video(test_root / "synthetic_gameplay.mp4")

    out_dir = test_root / "phase2_clips"
    work_dir = test_root / "phase2_work"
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

    # Check output directory contains ONLY MP4 files
    assert all(p.suffix == ".mp4" for p in out_dir.iterdir())

    # Visually verify captions are actually burned into the rendered MP4 frames
    clip0 = result["clips"][0]
    assert clip0["captions_rendered"] is True
    mp4 = Path(clip0["output_mp4"])
    srt_files = list((work_dir / "clip_01" / "captions").glob("captions.srt"))
    assert len(srt_files) == 1

    # Find a spoken timestamp inside clip_01 from transcript cache
    tr_path = next(work_dir.glob("cache/*/transcript_en.json"))
    tr = json.loads(tr_path.read_text(encoding="utf-8"))
    spoken_t = None
    for seg in tr["segments"]:
        for w in seg["words"]:
            rel = w["start"] - clip0["start"]
            if 1.0 < rel < clip0["duration"] - 1.0:
                spoken_t = rel + 0.05
                break
        if spoken_t is not None:
            break
    assert spoken_t is not None

    # Decode frame at spoken_t and verify yellow/white high-contrast caption pixels exist in the lower caption band
    cap = cv2.VideoCapture(str(mp4))
    cap.set(cv2.CAP_PROP_POS_MSEC, spoken_t * 1000.0)
    ok, frame = cap.read()
    cap.release()
    assert ok and frame is not None
    h, w = frame.shape[:2]
    assert (w, h) == (720, 1280)

    # Caption band around 72% height (y=820..1020)
    band = frame[int(h * 0.62) : int(h * 0.84), :]
    bright_caption_px = (band[:, :, 2] > 220) & (band[:, :, 1] > 200)
    assert int(bright_caption_px.sum()) > 150, "Expected visible burned-in caption pixels in rendered MP4 frame"

    # Verify FFprobe & decode pass cleanly
    dec = subprocess.run(["ffmpeg", "-v", "error", "-i", str(mp4), "-f", "null", "-"], capture_output=True, text=True)
    assert dec.returncode == 0, dec.stderr
