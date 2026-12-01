"""Materialize a bounded excerpt timeline for the existing Create Clips renderer."""
from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path

from .clips import SelectedClip
from .transcribe import TranscriptionResult

SourceSection = tuple[Path, float, float]


def join_sections(sections: list[SourceSection], output: Path, fps: int, has_audio: bool) -> None:
    # Seek each input before decoding so the gaps between excerpts need no processing.
    command = ["ffmpeg", "-nostdin", "-y", "-v", "error", "-filter_complex_threads", "1"]
    filters = []
    labels = []
    for index, (source, start, duration) in enumerate(sections):
        command += ["-threads", "2", "-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(source)]
        filters.append(
            f"[{index}:v:0]setpts=PTS-STARTPTS,fps={fps},"
            f"scale=w='min(iw,1920)':h='min(ih,1920)':force_original_aspect_ratio=decrease:"
            f"force_divisible_by=2,setsar=1,format=yuv420p[v{index}]"
        )
        labels.append(f"[v{index}]")
        if has_audio:
            filters.append(
                f"[{index}:a:0]asetpts=PTS-STARTPTS,aresample=44100:async=1:first_pts=0,"
                f"aformat=channel_layouts=stereo,apad,atrim=duration={duration:.3f}[a{index}]"
            )
            labels.append(f"[a{index}]")

    filters.append(f"{''.join(labels)}concat=n={len(sections)}:v=1:a={int(has_audio)}[video]"
                   + ("[audio]" if has_audio else ""))
    command += ["-filter_complex", ";".join(filters), "-map", "[video]"]
    if has_audio:
        command += ["-map", "[audio]", "-c:a", "pcm_s16le"]
    command += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "17", "-threads", "2",
                "-r", str(fps), "-fps_mode", "cfr", str(output)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=180)
    if result.returncode:
        raise RuntimeError("Could not assemble the selected video excerpts.")


def remap_timeline(clip: SelectedClip, transcript: TranscriptionResult) -> tuple[SelectedClip, TranscriptionResult]:
    elapsed = 0.0
    anchor = 0.0
    segments = []
    for start, end in clip.source_spans:
        shift = elapsed - start
        if start <= clip.main_event_time < end:
            anchor = round(clip.main_event_time + shift, 2)
        for segment in transcript.segments:
            if (round(max(0.0, segment.start), 2) < start or round(segment.end, 2) > end
                    or segment.start >= end):
                continue
            # Preserve measured words within the selected excerpt, without carrying text across a cut.
            words = [
                replace(word, start=round(max(start, word.start) + shift, 2),
                        end=round(min(end, word.end) + shift, 2))
                for word in segment.words if word.end > start and word.start < end
            ]
            text = " ".join(word.word for word in words) if segment.words else segment.text
            if text:
                segments.append(replace(
                    segment, start=round(max(start, segment.start) + shift, 2),
                    end=round(min(end, segment.end) + shift, 2), words=words, text=text,
                ))
        elapsed += end - start
    return (
        replace(clip, start=0.0, end=clip.duration, main_event_time=anchor),
        replace(transcript, segments=segments, full_text=" ".join(part.text for part in segments),
                has_word_timestamps=any(part.words for part in segments)),
    )
