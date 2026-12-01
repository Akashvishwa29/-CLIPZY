"""Phase 5 tests: YouTube validation/errors, Gemini fallback, CPU encode fallback, and failure handling."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from clipper.analyze import HighlightCandidate
from clipper.gemini_assist import evaluate_candidates_with_gemini, resolve_supported_gemini_model
from clipper.ingest import probe_youtube_metadata, validate_youtube_url
from clipper.pipeline import run_local_pipeline
from clipper.transcribe import TranscriptionResult
from tests.generate_test_video import generate_synthetic_gameplay_video


def test_youtube_url_validation_and_live_guard():
    assert validate_youtube_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ").startswith("https://")
    assert validate_youtube_url("https://youtu.be/dQw4w9WgXcQ").startswith("https://")

    with pytest.raises(ValueError):
        validate_youtube_url("https://evil.example.com/video.mp4")
    with pytest.raises(ValueError):
        validate_youtube_url("ftp://youtube.com/watch?v=12345")

    # Live stream must be rejected cleanly (no real-time recording)
    fake_live_stdout = json.dumps({"id": "abc123", "title": "Live Stream", "is_live": True, "live_status": "is_live"})
    with patch("clipper.ingest.subprocess.run") as m_run:
        m_run.return_value.returncode = 0
        m_run.return_value.stdout = fake_live_stdout
        m_run.return_value.stderr = ""
        with pytest.raises(ValueError, match="not supported"):
            probe_youtube_metadata("https://www.youtube.com/watch?v=abc123")


def test_youtube_retrieval_failure_reports_actual_error():
    with patch("clipper.ingest.subprocess.run") as m_run:
        m_run.return_value.returncode = 1
        m_run.return_value.stdout = ""
        m_run.return_value.stderr = "ERROR: [youtube] badid: Video unavailable"
        with pytest.raises(RuntimeError, match="this video is unavailable"):
            probe_youtube_metadata("https://www.youtube.com/watch?v=badid12345")


def test_gemini_unconfigured_and_quota_fallback(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    cands = [
        HighlightCandidate(
            start=10.0,
            end=50.0,
            main_event_time=30.0,
            category="impact_or_action",
            score=85.0,
            reason="sudden audio energy surge",
            confidence=0.8,
            signals={"audio_energy": 0.9},
        )
    ]
    tr = TranscriptionResult([], "en", "", "mlx_whisper", "tiny", False)

    # Without key -> clean None (local fallback)
    assert evaluate_candidates_with_gemini(cands, tr, tmp_path) is None

    # Runtime model discovery picks supported flash model
    class _FakeModel:
        def __init__(self, name, actions):
            self.name = name
            self.supported_actions = actions

    class _FakeModels:
        def list(self):
            return [
                _FakeModel("models/embedding-001", ["embedContent"]),
                _FakeModel("models/gemini-2.5-flash", ["generateContent"]),
            ]

    class _FakeClient:
        models = _FakeModels()

    assert resolve_supported_gemini_model(_FakeClient()) == "gemini-2.5-flash"

    # Quota error (429) falls back safely without crashing
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-test-key-never-logged")
    with patch("google.genai.Client") as m_client:
        m_client.return_value.models.list.return_value = [_FakeModel("models/gemini-2.5-flash", ["generateContent"])]
        m_client.return_value.models.generate_content.side_effect = RuntimeError("429 RESOURCE_EXHAUSTED quota")
        res = evaluate_candidates_with_gemini(cands, tr, tmp_path)
        assert res is None


def test_invalid_input_and_cpu_encoder_fallback(tmp_path: Path):
    # Invalid video must fail cleanly
    with pytest.raises(FileNotFoundError):
        run_local_pipeline(tmp_path / "does_not_exist.mp4", output_dir=tmp_path / "out", work_dir=tmp_path / "wk")

    bad_file = tmp_path / "corrupt.mp4"
    bad_file.write_bytes(b"not a real mp4")
    with pytest.raises(ValueError):
        run_local_pipeline(bad_file, output_dir=tmp_path / "out2", work_dir=tmp_path / "wk2")

    # CPU encoding fallback test (libx264) + operation without Gemini
    test_root = Path(__file__).resolve().parent / "output"
    src_video = generate_synthetic_gameplay_video(test_root / "synthetic_gameplay.mp4")
    out_dir = test_root / "phase5_cpu_clips"
    work_dir = test_root / "phase5_cpu_work"
    res = run_local_pipeline(
        video_path=src_video,
        output_dir=out_dir,
        work_dir=work_dir,
        low_resource=True,
        max_clips=1,
        force_cpu_encoder=True,
    )
    assert res["status"] == "completed"
    assert res["clips"][0]["encoder"] == "libx264"
    assert Path(res["clips"][0]["output_mp4"]).exists()
