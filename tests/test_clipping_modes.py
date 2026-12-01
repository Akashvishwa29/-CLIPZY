"""Controlled checks for V2's initial Create Clips modes."""

import json
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from clipper.analyze import HighlightCandidate
from clipper.clips import select_clips_with_report
from clipper.config import JobOptions
from clipper.pipeline import run_local_pipeline
from clipper.transcribe import TranscriptionResult
from clipper.web import app


def test_create_clips_rejects_unknown_clipping_mode():
    response = TestClient(app).post("/api/generate", data={"clipping_mode": "unknown"})
    assert response.status_code == 400
    assert response.json()["detail"] == "Unsupported clipping mode."


def test_viral_mode_filters_silent_spectral_noise_and_ranks_motion():
    candidates = [
        HighlightCandidate(0, 20, 10, "highlight", 96, "", 0.7, {"vocal_hype": 1.0}),
        HighlightCandidate(30, 50, 40, "highlight", 80, "", 0.7, {"audio_energy": 0.2, "vocal_hype": 0.4}),
        HighlightCandidate(60, 80, 70, "highlight", 75, "", 0.7, {"visual_motion": 0.9}),
    ]
    transcript = TranscriptionResult([], "en", "", "none", "none", False)
    clips, note = select_clips_with_report(
        candidates, transcript, 85, max_clips=1, target_duration=15, automatic_duration=False,
        clipping_mode="viral_moments",
    )
    assert note == ""
    assert [clip.main_event_time for clip in clips] == [70]


@pytest.fixture(scope="module")
def silent_motion_source(tmp_path_factory):
    path = tmp_path_factory.mktemp("clipping_modes") / "source.mp4"
    fps = 15
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (320, 180))
    assert writer.isOpened()
    base = np.random.default_rng(602).integers(42, 125, (180, 320, 3), dtype=np.uint8)
    try:
        for frame_index in range(44 * fps):
            if 24 * fps <= frame_index < 30 * fps:
                frame = np.roll(base, (frame_index - 24 * fps) * 13, axis=1)
                cv2.rectangle(frame, (10, 55), (100, 125), (40, 210, 240), -1)
            else:
                frame = base
            writer.write(frame)
    finally:
        writer.release()
    return path


@pytest.mark.parametrize("mode", ["smart_auto", "viral_moments"])
def test_clipping_mode_exports_silent_motion(silent_motion_source, tmp_path, mode):
    options = JobOptions(
        clipping_mode=mode, clip_count=1, clip_duration=15, output_resolution="720p",
        enable_captions=False, enable_memes=False, enable_zooms=False, enable_sound_effects=False,
    )
    result = run_local_pipeline(
        silent_motion_source, output_dir=tmp_path / "output", work_dir=tmp_path / "work",
        low_resource=True, options=options,
    )
    assert result["status"] == "completed"
    clip, = result["clips"]
    assert 24 <= clip["main_event_time"] < 30
    assert clip["start"] <= 24 and clip["end"] >= 30
    output = Path(clip["output_mp4"])
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(output)],
        check=True, capture_output=True, text=True, timeout=15,
    )
    media = json.loads(probe.stdout)
    assert float(media["format"]["duration"]) == pytest.approx(15, abs=0.1)
    video, audio = media["streams"]
    assert (video["codec_name"], video["width"], video["height"], video["avg_frame_rate"]) == (
        "h264", 720, 1280, "30/1",
    )
    assert audio["codec_name"] == "aac"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", str(output), "-f", "null", "-"],
        check=True, capture_output=True, timeout=45,
    )
