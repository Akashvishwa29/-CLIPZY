"""Controlled checks for V2's initial Create Clips modes."""

import json
import shutil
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


@pytest.mark.parametrize("mode, long_replay", [
    ("theme_based", False), ("story_mode", False), ("story_mode", True),
])
def test_sequence_generation_preserves_source_order_and_caption_clock(tmp_path, monkeypatch, mode, long_replay):
    from clipper import pipeline
    from clipper.transcribe import TranscriptSegment, WordTimestamp

    source = tmp_path / "source.mp4"
    # The selected ranges contain successively brighter cards. The omitted gaps
    # and repeated excerpt use different colours so a wrong stitch is detectable.
    colors = [
        ("0x303030", 5), ("purple", 2), ("0x606060", 5), ("purple", 2),
        ("0x909090", 5), ("blue", 5), ("green", 5),
    ]
    filters = ";".join(
        f"color=c={color}:s=320x180:r=30:d={duration}[v{index}]"
        for index, (color, duration) in enumerate(colors)
    )
    filters += ";" + "".join(f"[v{index}]" for index in range(len(colors)))
    filters += f"concat=n={len(colors)}:v=1:a=0[video]"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=29",
        "-filter_complex", filters, "-map", "[video]", "-map", "0:a",
        "-c:v", "libx264", "-c:a", "aac", str(source),
    ], check=True, timeout=30)

    def segment(start, line):
        words = [WordTimestamp(word, start + 0.2 + index * 0.4, start + 0.5 + index * 0.4)
                 for index, word in enumerate(line.split())]
        return TranscriptSegment(line, start, start + 5, words)

    segments = [
        segment(0, "Bridge route opens beside the checkpoint."),
        segment(7, "Bridge route reaches a blocked crossing."),
        segment(14, "Bridge route clears after the rescue."),
        segment(19, "The bridge route opens beside the checkpoint."),
        segment(24, "Lunch today includes rice and onions."),
    ]
    if mode == "theme_based":
        # Whisper can split a sentence before its topic-bearing continuation.
        opening = segment(0, "The bridge route")
        opening.end = 2.5
        continuation = segment(2.5, "opens beside the checkpoint.")
        continuation.end = 5.0
        segments[0:1] = [opening, continuation]
    transcript = TranscriptionResult(segments, "en", "", "fixture", "fixture", True)
    monkeypatch.setattr(pipeline, "transcribe_audio", lambda **kwargs: transcript)
    candidates = [HighlightCandidate(7, 12, 9, "impact", 85, "fixture", 0.8, {"audio_jump": 0.8})]
    monkeypatch.setattr(pipeline, "analyze_video_highlights", lambda **kwargs: candidates)
    options = JobOptions(
        clipping_mode=mode, clip_count=1, clip_duration=15, output_resolution="720p",
        caption_style="minimal", enable_captions=not long_replay, enable_memes=False,
        enable_zooms=False, enable_sound_effects=False,
    )
    output_dir, work_dir = tmp_path / "output", tmp_path / "work"
    if long_replay:
        fetched = []

        def fetch_section(*, start, end, out_mp4, **kwargs):
            fetched.append((start, end))
            shutil.copyfile(source, out_mp4)
            return out_mp4, 0.0

        monkeypatch.setattr(pipeline, "probe_youtube_metadata", lambda url: {"id": "fixture", "duration": 1201})
        monkeypatch.setattr(pipeline, "download_youtube_audio", lambda *args, **kwargs: source)
        monkeypatch.setattr(pipeline, "analyze_audio_and_heatmap_windows", lambda *args, **kwargs: candidates)
        monkeypatch.setattr(pipeline, "transcribe_audio_windows", lambda **kwargs: transcript)
        monkeypatch.setattr(pipeline, "fetch_youtube_section", fetch_section)
        result = pipeline.run_url_or_local_pipeline(
            "https://www.youtube.com/watch?v=abcdefghijk", output_dir=output_dir, work_dir=work_dir,
            low_resource=True, options=options,
        )
        assert fetched == [(0, 5), (7, 12), (14, 19)]
    else:
        result = run_local_pipeline(source, output_dir=output_dir, work_dir=work_dir,
                                    low_resource=True, options=options)
    clip, = result["clips"]
    assert clip["source_spans"] == ((0, 5), (7, 12), (14, 19))
    assert clip["duration"] == 15
    edl = json.loads(Path(clip["edl_path"]).read_text())
    assert edl["source_spans"] == [[0, 5], [7, 12], [14, 19]]
    assert edl["main_event_clip_time"] == (7 if mode == "story_mode" else 0)
    if long_replay:
        assert not edl["caption_timings"]
    else:
        assert any(5 <= cue["start"] < 6 and "reaches" in cue["text"] for cue in edl["caption_timings"])
        assert any(10 <= cue["start"] < 11 and "clears" in cue["text"] for cue in edl["caption_timings"])
        assert all("Lunch" not in cue["text"] for cue in edl["caption_timings"])
    output = Path(clip["output_mp4"])
    info = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(output)], text=True,
    )
    parsed = json.loads(info)
    assert float(parsed["format"]["duration"]) == pytest.approx(15, abs=0.1)
    assert [(stream["codec_type"], stream["codec_name"]) for stream in parsed["streams"]] == [
        ("video", "h264"), ("audio", "aac"),
    ]
    assert parsed["streams"][0]["avg_frame_rate"] == "30/1"
    subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(output), "-f", "null", "-"],
                   check=True, timeout=30)
    cap = cv2.VideoCapture(str(output))
    samples = []
    try:
        for second in (2, 7, 12):
            cap.set(cv2.CAP_PROP_POS_MSEC, second * 1000)
            ok, frame = cap.read()
            assert ok
            samples.append(float(frame[620, 360].mean()))
    finally:
        cap.release()
    assert samples[0] < samples[1] < samples[2]
    assert not (work_dir / "clip_01" / "joined_source.mkv").exists()
    if long_replay:
        assert not list((work_dir / "clip_01").glob("section_*.mp4"))
        return
    recovered = run_local_pipeline(
        source, output_dir=output_dir, work_dir=work_dir, low_resource=True, options=options,
    )
    assert recovered["clips"][0]["recovered"] is True

    # Outer bounds and total duration stay identical. The middle source range
    # differs, so the prior MP4 must not satisfy recovery.
    changed_index = 2 if mode == "theme_based" else 1
    segments[changed_index] = segment(8, "Bridge route reaches a blocked crossing.")
    changed = run_local_pipeline(
        source, output_dir=output_dir, work_dir=work_dir, low_resource=True, options=options,
    )
    assert changed["clips"][0]["source_spans"] == ((0, 5), (8, 13), (14, 19))
    assert changed["clips"][0].get("recovered") is not True


def test_viral_mode_skips_repeated_motion_across_disjoint_ranges(tmp_path):
    from clipper.analyze import _compute_visual_signals_chunked
    from clipper.config import RenderProfile

    source = tmp_path / "repeats.mp4"
    writer = cv2.VideoWriter(str(source), cv2.VideoWriter_fourcc(*"mp4v"), 10, (160, 90))
    assert writer.isOpened()
    levels = {9: 55, 10: 115, 11: 175, 34: 55, 35: 115, 36: 175, 59: 170, 60: 105, 61: 45}
    try:
        for frame_index in range(70 * 10):
            writer.write(np.full((90, 160, 3), levels.get(frame_index // 10, 40), dtype=np.uint8))
    finally:
        writer.release()
    probes = {}
    _compute_visual_signals_chunked(source, 70, RenderProfile.from_flags(low_resource=True),
                                    visual_fingerprints=probes)
    candidates = [
        HighlightCandidate(time - 5, time + 5, time, "motion", 90, "", 0.7, {"visual_motion": score})
        for time, score in ((10, 0.9), (35, 0.8), (60, 0.7))
    ]
    clips, note = select_clips_with_report(
        candidates, TranscriptionResult([], "en", "", "none", "none", False),
        70, max_clips=2, target_duration=15, automatic_duration=False,
        clipping_mode="viral_moments", visual_fingerprints=probes,
    )
    assert [clip.main_event_time for clip in clips] == [10, 60]
    assert "Skipped 1 repeated visual moments" in note
