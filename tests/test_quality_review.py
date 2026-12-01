"""Verify measured export quality and bounded repair with original synthetic media."""
import json
import subprocess

import pytest

from clipper.quality_review import review_mp4, saved_quality_summary


@pytest.mark.parametrize("fixture", ["clean", "black", "silent", "bad_captions", "wrong_fps", "damaged"])
def test_quality_review_measures_original_fixture(tmp_path, fixture):
    path = tmp_path / "clip.mp4"
    if fixture == "damaged":
        path.write_bytes(b"truncated synthetic MP4")
    else:
        color = "black" if fixture == "black" else "red"
        rate = 24 if fixture == "wrong_fps" else 30
        audio = "anullsrc=r=44100:cl=mono" if fixture == "silent" else "sine=frequency=440:sample_rate=44100"
        subprocess.run([
            "ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "lavfi", "-i",
            f"color={color}:s=180x320:r={rate}", "-f", "lavfi", "-i", audio,
            "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path),
        ], check=True, timeout=30)

    work = tmp_path / "internal"
    caption_times = [(0.1, 0.7), (0.6, 2.3)] if fixture == "bad_captions" else [(0.1, 0.7)]
    summary = review_mp4(path, work, width=180, height=320, fps=30, expected_duration=2,
                         caption_times=caption_times)
    assert saved_quality_summary(work) == summary
    report = json.loads((work / "quality_report.json").read_text())
    if fixture == "damaged":
        assert summary["status"] == "needs_review"
        assert not report["decoded"]
        assert report["contact_sheet"] is None
        assert path.read_bytes() == b"truncated synthetic MP4"
    else:
        assert report["duration"] == pytest.approx(2, abs=0.05)
        assert report["decoded"]
        assert (work / "quality_contact_sheet.jpg").stat().st_size > 0
        assert report["video"]["avg_frame_rate"] == "30/1"
        assert report["audio_codec"] == "aac"
        assert not list(tmp_path.glob("*.repair.mp4"))

    if fixture == "black":
        assert summary["status"] == "needs_review"
        start, end = report["black_ranges"][0]
        assert start == 0
        assert end == pytest.approx(2, abs=0.1)
    elif fixture == "silent":
        assert summary["status"] == "needs_review"
        start, end = report["silent_ranges"][0]
        assert start == 0
        assert end == pytest.approx(2, abs=0.1)
        assert review_mp4(path, work, width=180, height=320, fps=30, expected_duration=2,
                          intentional_silence=True)["status"] == "passed"
    elif fixture == "bad_captions":
        assert summary["status"] == "needs_review"
        assert report["captions"] == {"planned_cues": 2, "invalid_cues": 1}
    elif fixture == "wrong_fps":
        assert summary["status"] == "passed"
        assert summary["warnings"] == []
        assert summary["repair"] == "succeeded"
    elif fixture == "clean":
        assert summary["status"] == "passed"
        assert report["peak_dbfs"] < -0.1
