"""Integration coverage for optional editing using controlled local sources."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from clipper.advanced_editing import AdvancedSettings, validate_advanced_mp4
from clipper.compare_pipeline import CompareJobOptions, run_compare_pipeline
from clipper.config import JobOptions
from clipper.pipeline import run_local_pipeline
from clipper.transcribe import to_hinglish
from tests.generate_test_video import generate_synthetic_gameplay_video
from tests.test_compare_phase2_matching import _synth_multi_event_video


def _decode(path: Path) -> None:
    subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"],
        check=True, capture_output=True, timeout=60,
    )


def _assert_trace(work: Path, enabled: bool, kind: str) -> dict:
    trace = json.loads((work / "editing_job.json").read_text())
    assert trace["mode"] == ("advanced" if enabled else "standard")
    assert trace["workflow"] == kind
    assert trace["cloud_requests"] == []
    assert bool(trace["advanced_stages"]) is enabled
    if enabled:
        assert "caption animation" in trace["advanced_stages"]
        assert "noise reduction" not in trace["advanced_stages"]
        assert trace["clips"][0]["validation"]["video"] == "h264"
    return trace


@pytest.mark.parametrize("enabled", (False, True))
def test_create_clips_advanced_workflow(enabled, tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "must-not-be-used")
    source = generate_synthetic_gameplay_video(Path(__file__).parent / "output" / "synthetic_gameplay.mp4")
    work = tmp_path / "create_work"
    options = JobOptions(
        clip_count=1, clip_duration=20, caption_language="en", output_resolution="720p",
        enable_memes=False, enable_sound_effects=False, enable_zooms=False,
        advanced_editing_enabled=enabled,
    )
    result = run_local_pipeline(source, output_dir=tmp_path / "out", work_dir=work, low_resource=True, options=options)
    path = Path(result["clips"][0]["output_mp4"])
    validate_advanced_mp4(path, 20, 720, 1280, 30)
    _decode(path)
    trace = _assert_trace(work, enabled, "create_clips")
    for effect in ("zoom_events", "meme_overlays", "sfx_events"):
        assert trace["clips"][0][effect] == []


@pytest.mark.parametrize("enabled", (False, True))
def test_compare_advanced_workflow(enabled, tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "must-not-be-used")
    source_a = _synth_multi_event_video(tmp_path / "a.mp4", 40.0, [{"t": 16.0, "kind": "vehicle_damage"}], seed=51)
    source_b = _synth_multi_event_video(tmp_path / "b.mp4", 40.0, [{"t": 20.0, "kind": "vehicle_damage"}], seed=52)
    work = tmp_path / "compare_work"
    options = CompareJobOptions(
        clip_count=1, clip_duration=20, output_resolution="720p", low_resource=True, category="destruction",
        enable_memes=False, enable_sound_effects=False, enable_zooms=False,
        advanced_editing_enabled=enabled,
    )
    result = run_compare_pipeline(source_a, source_b, output_dir=tmp_path / "out", work_dir=work, options=options)
    clip = result["clips"][0]
    assert clip["category"] == "destruction"
    assert clip["sync_delta_sec"] <= 0.5
    path = Path(clip["output_mp4"])
    validate_advanced_mp4(path, 20, 720, 1280, 30)
    _decode(path)
    import cv2
    cap = cv2.VideoCapture(str(path))
    onsets = [None, None]
    for frame_index in range(600):
        ok, frame = cap.read()
        if not ok:
            break
        for index, y in enumerate((320, 960)):
            if onsets[index] is None and frame[y - 35:y + 35, 280:440, 2].mean() > 135:
                onsets[index] = frame_index / 30
        if all(onset is not None for onset in onsets):
            break
    cap.release()
    assert all(onset is not None for onset in onsets)
    assert abs(onsets[0] - onsets[1]) <= 0.5
    trace = _assert_trace(work, enabled, "compare")
    if enabled:
        assert trace["clips"][0]["validation"]["anchor_offset_delta"] <= 0.5


def test_transliteration_and_advanced_settings():
    assert to_hinglish("भाई, पुलिस! GTA VI में १२ FPS") == "bhai, police! GTA VI mein 12 FPS"
    assert to_hinglish("फ़ोन और गेम") == "fon aur game"
    assert AdvancedSettings.from_form("broken", False) == AdvancedSettings()
    with pytest.raises(ValueError):
        AdvancedSettings.from_form('{"noise_reduction": "false"}', True)


def test_caption_render_timing(tmp_path):
    import cv2
    import numpy as np

    from clipper.captions import CaptionCue, build_advanced_caption_track
    from clipper.config import RenderProfile
    from clipper.framing import LayoutInfo
    from clipper.render import render_vertical_clip

    source = tmp_path / "plain.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=360x640:r=30:d=4",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source)],
        check=True, capture_output=True, timeout=20,
    )
    for animation in ("pop", "bounce", "fade", "off"):
        cues = [CaptionCue(0.52, 1.18, ["GTA", "clutch"], 1), CaptionCue(2.11, 2.72, ["देखो", "पुलिस"], None)]
        concat, band = build_advanced_caption_track(cues, 4, tmp_path / animation, 720, "gaming", animation)
        path = tmp_path / f"{animation}.mp4"
        render_vertical_clip(
            source, 0, 4, path, RenderProfile.from_flags(low_resource=True),
            layout_info=LayoutInfo("blurred_fit", 360, 640), caption_concat=concat,
            caption_band_h=band, has_audio=False, advanced=AdvancedSettings(),
        )
        _decode(path)
        validate_advanced_mp4(path, 4, 720, 1280, 30)
        cap = cv2.VideoCapture(str(path))
        observed = []
        index = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if np.count_nonzero(frame[800:1050, 80:640].max(axis=2) > 45) > 50:
                observed.append(index)
            index += 1
        cap.release()
        edges = [value for value in observed if value - 1 not in observed]
        assert len(edges) == len(cues)
        assert all(abs(frame / 30 - cue.start) <= 0.15 for frame, cue in zip(edges, cues))



def test_presets_on_controlled_impact(tmp_path):
    from clipper.advanced_editing import PRESETS, effect_budget
    from clipper.clips import SelectedClip
    from clipper.config import RenderProfile
    from clipper.pipeline import _render_single_clip
    from clipper.transcribe import TranscriptionResult, TranscriptSegment

    source = _synth_multi_event_video(
        tmp_path / "impact.mp4", 34, [{"t": 16.0, "kind": "vehicle_damage"}], seed=66,
    )
    clip = SelectedClip(
        "impact", 0, 32, 32, 16, "impact_or_action", 80, "controlled motion and audio jump",
        0.82, "Impact", {"audio_jump": 0.86, "visual_motion": 0.83, "scene_cut": 1},
    )
    transcript = TranscriptionResult(
        [TranscriptSegment(text="Bhai what a crash!", start=15.8, end=17.1, words=[])],
        "en", "Bhai what a crash!", "fixture", "none", False,
    )
    for name in PRESETS:
        options = JobOptions(advanced_editing_enabled=True, advanced=AdvancedSettings(
            preset=name, smart_reframing=False, cinematic_transitions=True, motion_graphics=True,
        ))
        output = tmp_path / f"{name}.mp4"
        result = _render_single_clip(
            clip, 1, 1, source, 0, 32, transcript, tmp_path / name,
            output, RenderProfile.from_flags(low_resource=True), options,
            True, False, "controlled fixture", None, 0,
        )
        budget = effect_budget(name, 32)
        assert result["zooms_count"] <= budget.zooms
        assert result["memes_count"] <= budget.memes
        assert result["sfx_count"] <= budget.sfx
        assert result["shakes_count"] == 0
        if name == "minimal":
            assert result["zooms_count"] == result["memes_count"] == result["sfx_count"] == 0
        elif name == "smart_auto":
            assert result["zooms_count"] == 1 and result["sfx_count"] > 0
        _decode(output)


def test_silent_standard_and_opt_in_cleanup(tmp_path):
    from clipper.advanced_editing import measure_audio
    from clipper.config import RenderProfile
    from clipper.framing import LayoutInfo, suggest_exposure_gamma
    from clipper.render import render_vertical_clip

    source = tmp_path / "dark.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=0x393939:s=540x360:r=30:d=4",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source)],
        check=True, capture_output=True,
    )
    gamma = suggest_exposure_gamma(source, 0, 4)
    assert gamma == 1.06
    profile = RenderProfile.from_flags(low_resource=True)
    for name, settings in (("silent-standard", None), ("optional-cleanup", AdvancedSettings(
        noise_reduction=True, color_correction=True,
    ))):
        path = tmp_path / f"{name}.mp4"
        render_vertical_clip(
            source, 0, 4, path, profile, layout_info=LayoutInfo("blurred_fit", 540, 360),
            has_audio=False, advanced=settings, exposure_gamma=gamma if settings else None,
        )
        _decode(path)
        validate_advanced_mp4(path, 4, 720, 1280, 30)
        assert measure_audio(path)["dbtp"] is None


def test_spoken_boundary_controls_keep_the_event_and_duration():
    from clipper.clips import _refine_spoken_cut
    from clipper.transcribe import WordTimestamp

    words = [
        WordTimestamp("Earlier.", 3.0, 3.3),
        WordTimestamp("Watch", 5.2, 5.5),
        WordTimestamp("the", 5.55, 5.7),
        WordTimestamp("bridge!", 5.75, 6.1),
        WordTimestamp("stop", 20.15, 20.34),
    ]
    start, end, edit = _refine_spoken_cut(4, 19, 12, 30, words, AdvancedSettings(spoken_hooks=True))
    # The nearest usable hook keeps the end outside speech. If the exact
    # duration would cut the closing word, the original timing wins.
    assert (start, end, edit) == (4, 19, "")
    start, end, edit = _refine_spoken_cut(4, 19, 12, 30, words[:-1], AdvancedSettings(spoken_hooks=True))
    assert (start, end, edit) == (5.2, 20.2, "spoken_hook")
    start, end, edit = _refine_spoken_cut(5.3, 20.3, 12, 30, words, AdvancedSettings(word_boundary_cuts=True))
    assert edit == "word_boundary_cut"
    assert end - start == pytest.approx(15)
    assert not any(word.start + 0.01 < boundary < word.end - 0.01 for word in words for boundary in (start, end))


def test_advanced_facecam_switch_follows_controlled_positions(tmp_path, monkeypatch):
    import cv2
    import numpy as np

    from clipper import framing
    from clipper.config import RenderProfile
    from clipper.render import render_vertical_clip

    source = tmp_path / "switch.mp4"
    writer = cv2.VideoWriter(str(source), cv2.VideoWriter_fourcc(*"mp4v"), 30, (640, 360))
    assert writer.isOpened()
    try:
        for index in range(240):
            frame = np.full((360, 640, 3), 40, dtype=np.uint8)
            x = 100 if index < 120 else 540
            cv2.rectangle(frame, (x - 50, 36), (x + 50, 116), (0, 0, 245), -1)
            writer.write(frame)
    finally:
        writer.release()

    def fixture_face_detector(gray):
        _, mask = cv2.threshold(gray, 55, 255, cv2.THRESH_BINARY)
        points = cv2.findNonZero(mask)
        if points is None:
            return []
        x, y, width, height = cv2.boundingRect(points)
        return [(x + width // 4, y + height // 4, width // 2, height // 2)]

    monkeypatch.setattr(framing, "_detect_faces_in_frame", fixture_face_detector)
    layout = framing.detect_layout(source, 0, 8, 720, 1280, track_subject=True)
    assert layout.layout == "split_cam"
    assert layout.facecam_track[1][0] == 4
    assert layout.facecam_track[1][1] > layout.facecam_track[0][1]
    assert not framing.detect_layout(source, 0, 8, 720, 1280).facecam_track
    output = tmp_path / "switch-vertical.mp4"
    render_vertical_clip(source, 0, 8, output, RenderProfile.from_flags(low_resource=True),
                         layout_info=layout, has_audio=False, advanced=AdvancedSettings())
    _decode(output)
    capture = cv2.VideoCapture(str(output))
    try:
        for timestamp in (2, 6):
            capture.set(cv2.CAP_PROP_POS_MSEC, timestamp * 1000)
            ok, frame = capture.read()
            assert ok
            assert np.count_nonzero(frame[:400, :, 2] > 170) > 20_000
    finally:
        capture.release()


@pytest.mark.parametrize("enabled", [False, True])
def test_create_spoken_hook_changes_the_rendered_opening(tmp_path, monkeypatch, enabled):
    from clipper import pipeline
    from clipper.analyze import HighlightCandidate
    from clipper.transcribe import TranscriptSegment, TranscriptionResult, WordTimestamp

    source = _synth_multi_event_video(tmp_path / "source.mp4", 24, [{"t": 13.25, "kind": "vehicle_damage"}], seed=40)
    words = [
        WordTimestamp("Watch", 6.6, 6.9), WordTimestamp("the", 7, 7.2),
        WordTimestamp("bridge!", 7.3, 7.7),
    ]
    transcript = TranscriptionResult(
        [TranscriptSegment("Watch the bridge!", 6.6, 7.7, words)], "en", "", "fixture", "fixture", True,
    )
    monkeypatch.setattr(pipeline, "transcribe_audio", lambda **kwargs: transcript)
    monkeypatch.setattr(pipeline, "analyze_video_highlights", lambda **kwargs: [
        HighlightCandidate(0, 24, 13.25, "impact", 90, "fixture", 0.8, {"audio_jump": 0.8}),
    ])
    opts = JobOptions(
        clip_count=1, clip_duration=15, output_resolution="720p", enable_memes=False,
        enable_sound_effects=False, enable_zooms=False, advanced_editing_enabled=enabled,
        advanced=AdvancedSettings(spoken_hooks=True, smart_reframing=False),
    )
    result = run_local_pipeline(source, tmp_path / "out", tmp_path / "work", low_resource=True, options=opts)
    clip, = result["clips"]
    assert clip["start"] == (6.6 if enabled else 5.0)
    assert clip["duration"] == 15
    assert clip["main_event_time"] == 13.25
    trace = json.loads((tmp_path / "work" / "editing_job.json").read_text())
    assert ("spoken hook" in trace["advanced_stages"]) is enabled
    _decode(Path(clip["output_mp4"]))


@pytest.mark.parametrize("windowed", [False, True])
def test_multilingual_cached_model_and_word_time_fallback(tmp_path, monkeypatch, windowed):
    from types import SimpleNamespace

    import huggingface_hub
    import numpy as np

    from clipper import transcribe
    from clipper.config import RenderProfile

    profile = RenderProfile.from_flags(low_resource=True)
    monkeypatch.setattr(huggingface_hub, "try_to_load_from_cache", lambda repo, name: str(tmp_path / "cached" / name))
    monkeypatch.setattr(transcribe, "probe_environment", lambda: SimpleNamespace(mlx_whisper_available=True, ram_gb=16))
    monkeypatch.setattr(transcribe, "load_wav_float32", lambda path: np.ones(32_000, dtype=np.float32))
    used = []

    def local_model(samples, path, language, prompt):
        used.append(path)
        return {"language": "hi", "segments": [{"start": 0.2, "end": 0.8, "text": "जीटीए",
            "words": [{"word": "जीटीए", "start": 0.2}]}]}

    monkeypatch.setattr(transcribe, "_transcribe_chunk_mlx", local_model)
    args = (tmp_path / "source.wav",)
    if windowed:
        result = transcribe.transcribe_audio_windows(*args, [(1, 2)], tmp_path / "transcript.json",
                                                     profile, "hinglish")
    else:
        result = transcribe.transcribe_audio(*args, tmp_path / "transcript.json", profile, "hinglish", chunk_sec=1)
    word = result.segments[-1].words[0]
    assert (word.word, word.start, word.end) == ("GTA", 1.2, 1.3)
    assert set(used) == {str(tmp_path / "cached")}
    assert transcribe._preferred_mlx_model(profile, "hi", 8)[0] == profile.mlx_model_repo
