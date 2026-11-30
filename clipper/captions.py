"""Synchronized burned-in caption generator supporting 4 styles and multilingual scripts."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

from .transcribe import TranscriptionResult, WordTimestamp, has_devanagari

logger = logging.getLogger("clipper.captions")

_SENTENCE_END = (".", "!", "?", ",", "।", "॥")


@dataclass
class CaptionCue:
    start: float
    end: float
    words: List[str]
    active_idx: Optional[int]


def _load_font(size: int, needs_devanagari: bool, style: str = "gaming") -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if needs_devanagari:
        for fp, idx in [
            ("/System/Library/Fonts/Kohinoor.ttc", 3),
            ("/System/Library/Fonts/Kohinoor.ttc", 2),
            ("/System/Library/Fonts/Supplemental/Devanagari Sangam MN.ttc", 1),
            ("/System/Library/Fonts/Supplemental/ITFDevanagari.ttc", 0),
            ("/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf", 0),
            ("/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf", 0),
        ]:
            if os.path.exists(fp):
                try:
                    return ImageFont.truetype(fp, size, index=idx)
                except Exception:
                    pass

    candidates = (
        [
            "/System/Library/Fonts/HelveticaNeue.ttc",
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
        ]
        if style == "minimal"
        else [
            "/System/Library/Fonts/Supplemental/Impact.ttf" if style == "bold" else "/System/Library/Fonts/Supplemental/Arial Black.ttf",
            "/System/Library/Fonts/Supplemental/Arial Black.ttf",
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
            "/System/Library/Fonts/HelveticaNeue.ttc",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
        ]
    )
    for fp in candidates:
        if os.path.exists(fp):
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                pass
    return ImageFont.load_default()


def build_caption_cues(
    transcript: TranscriptionResult,
    clip_start: float,
    clip_end: float,
    max_chars: int = 24,
    max_block_sec: float = 1.6,
) -> List[CaptionCue]:
    """Build synchronized caption cues relative to clip_start (0.0 .. clip_dur)."""
    clip_dur = max(0.5, clip_end - clip_start)
    all_words = [
        w
        for seg in transcript.segments
        for w in seg.words
        if w.end >= clip_start and w.start <= clip_end and w.word.strip()
    ]

    if transcript.has_word_timestamps and all_words:
        blocks: List[List[WordTimestamp]] = []
        cur: List[WordTimestamp] = []
        for w in all_words:
            if not cur:
                cur = [w]
                continue
            cur_len = sum(len(x.word) + 1 for x in cur)
            dur = w.end - cur[0].start
            gap = w.start - cur[-1].end
            prev_end = cur[-1].word.endswith(_SENTENCE_END)
            if len(cur) >= 4 or cur_len + len(w.word) > max_chars or dur > max_block_sec or gap > 0.65 or prev_end:
                blocks.append(cur)
                cur = [w]
            else:
                cur.append(w)
        if cur:
            blocks.append(cur)

        cues: List[CaptionCue] = []
        for b_idx, blk in enumerate(blocks):
            words_txt = [w.word.strip() for w in blk]
            next_blk_start = max(0.0, blocks[b_idx + 1][0].start - clip_start) if b_idx + 1 < len(blocks) else clip_dur
            for w_idx, w in enumerate(blk):
                ws = max(0.0, w.start - clip_start)
                if w_idx + 1 < len(blk):
                    we = max(ws + 0.08, blk[w_idx + 1].start - clip_start)
                else:
                    we = min(clip_dur, min(next_blk_start, max(ws + 0.15, w.end - clip_start + 0.12)))
                we = min(clip_dur, we)
                if we > ws + 0.03:
                    if cues and ws < cues[-1].end:
                        ws = cues[-1].end
                    if we > ws + 0.03:
                        cues.append(CaptionCue(start=round(ws, 3), end=round(we, 3), words=words_txt, active_idx=w_idx))
        return cues

    cues = []
    for seg in transcript.segments:
        if seg.end < clip_start or seg.start > clip_end:
            continue
        s = max(0.0, seg.start - clip_start)
        e = min(clip_dur, seg.end - clip_start)
        if e - s < 0.15:
            continue
        words_txt = seg.text.strip().split()
        if not words_txt:
            continue
        chunks = [words_txt[i : i + 4] for i in range(0, len(words_txt), 4)]
        step = (e - s) / len(chunks)
        for idx, ch in enumerate(chunks):
            cs = round(s + idx * step, 3)
            ce = round(min(clip_dur, cs + step), 3)
            if cues and cs < cues[-1].end:
                cs = cues[-1].end
            if ce > cs + 0.05:
                cues.append(CaptionCue(start=cs, end=ce, words=ch, active_idx=None))
    return cues


def render_caption_png(
    words: List[str],
    active_idx: Optional[int],
    out_path: Path,
    frame_width: int = 1080,
    band_height: int = 220,
    style: str = "gaming",
) -> Path:
    """Render a transparent RGBA PNG in one of 4 styles: gaming | bold | karaoke | minimal."""
    display_words = [w.upper() for w in words] if style == "bold" and not any(has_devanagari(w) for w in words) else words
    full_line = " ".join(display_words)
    use_dev = has_devanagari(full_line)

    scale_f = 0.060 if style == "bold" else (0.044 if style == "minimal" else 0.054)
    base_size = max(32, int(frame_width * scale_f))
    font = _load_font(base_size, needs_devanagari=use_dev, style=style)

    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    max_text_w = frame_width - int(frame_width * 0.12)
    while base_size > 24 and probe.textlength(full_line, font=font) > max_text_w:
        base_size -= 4
        font = _load_font(base_size, needs_devanagari=use_dev, style=style)

    space_w = probe.textlength(" ", font=font)
    word_widths = [probe.textlength(w, font=font) for w in display_words]
    total_w = sum(word_widths) + space_w * max(0, len(display_words) - 1)

    stroke_w = 2 if style == "minimal" else max(3, int(base_size * 0.09))
    bbox = probe.textbbox((0, 0), full_line, font=font, stroke_width=stroke_w)
    text_h = bbox[3] - bbox[1]
    x_cursor = (frame_width - total_w) / 2.0
    y_top = (band_height - text_h) / 2.0 - bbox[1]

    img = Image.new("RGBA", (frame_width, band_height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    if style in ("gaming", "karaoke"):
        pad_x, pad_y = 24, 14
        pill_x0 = max(12, int(x_cursor - pad_x))
        pill_x1 = min(frame_width - 12, int(x_cursor + total_w + pad_x))
        pill_y0 = max(8, int((band_height - text_h) / 2.0 - pad_y))
        pill_y1 = min(band_height - 8, int((band_height + text_h) / 2.0 + pad_y))
        bg_rgba = (16, 19, 36, 165) if style == "karaoke" else (0, 0, 0, 138)
        draw.rounded_rectangle((pill_x0, pill_y0, pill_x1, pill_y1), radius=18, fill=bg_rgba)

    for idx, (word, ww) in enumerate(zip(display_words, word_widths)):
        is_active = active_idx is not None and idx == active_idx
        is_sung = active_idx is not None and idx <= active_idx

        if style == "karaoke":
            fill_col = (192, 132, 252, 255) if is_active else ((255, 225, 53, 255) if is_sung else (248, 250, 252, 255))
        elif style == "bold":
            fill_col = (56, 189, 248, 255) if is_active else (255, 255, 255, 255)
        elif style == "minimal":
            fill_col = (167, 139, 250, 255) if is_active else (248, 250, 252, 245)
        else:  # gaming
            fill_col = (255, 225, 53, 255) if is_active else (255, 255, 255, 255)

        if style != "minimal":
            draw.text((x_cursor + 2, y_top + 4), word, font=font, fill=(0, 0, 0, 200))
        draw.text(
            (x_cursor, y_top),
            word,
            font=font,
            fill=fill_col,
            stroke_width=stroke_w,
            stroke_fill=(0, 0, 0, 255),
        )
        x_cursor += ww + space_w

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)
    return out_path


def build_caption_overlay_track(
    transcript: TranscriptionResult,
    clip_start: float,
    clip_end: float,
    work_dir: Path,
    frame_width: int,
    style: str = "gaming",
    cues_override: Optional[List[CaptionCue]] = None,
) -> Optional[Tuple[Path, int]]:
    """Generate caption cue PNGs + ffconcat manifest covering [0, clip_dur]."""
    clip_dur = max(0.5, clip_end - clip_start)
    cues = cues_override if cues_override is not None else build_caption_cues(transcript, clip_start, clip_end)
    if not cues:
        return None

    band_h = max(140, int(frame_width * 0.20) // 2 * 2)
    cap_dir = work_dir / "captions"
    cap_dir.mkdir(parents=True, exist_ok=True)

    blank_png = cap_dir / "blank.png"
    Image.new("RGBA", (frame_width, band_h), (0, 0, 0, 0)).save(blank_png)

    lines = ["ffconcat version 1.0"]
    cursor = 0.0
    srt_lines: List[str] = []

    def _fmt_srt(sec: float) -> str:
        ms = int(round((sec - int(sec)) * 1000))
        s = int(sec) % 60
        m = (int(sec) // 60) % 60
        h = int(sec) // 3600
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    for idx, cue in enumerate(cues):
        if cue.start > cursor + 0.02:
            gap = cue.start - cursor
            lines.append(f"file '{blank_png}'")
            lines.append(f"duration {gap:.3f}")
        png_path = cap_dir / f"cue_{idx:04d}.png"
        render_caption_png(
            cue.words,
            cue.active_idx,
            png_path,
            frame_width=frame_width,
            band_height=band_h,
            style=style,
        )
        dur = max(0.04, cue.end - cue.start)
        lines.append(f"file '{png_path}'")
        lines.append(f"duration {dur:.3f}")
        cursor = cue.end
        srt_lines.append(f"{idx + 1}\n{_fmt_srt(cue.start)} --> {_fmt_srt(cue.end)}\n{' '.join(cue.words)}\n")

    if cursor < clip_dur + 0.5:
        tail = (clip_dur + 0.5) - cursor
        lines.append(f"file '{blank_png}'")
        lines.append(f"duration {tail:.3f}")
    lines.append(f"file '{blank_png}'")

    concat_path = cap_dir / "captions_concat.txt"
    concat_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (cap_dir / "captions.srt").write_text("\n".join(srt_lines), encoding="utf-8")
    return concat_path, band_h


def _advanced_caption_image(
    cue: CaptionCue, frame_width: int, band_height: int, style: str,
) -> Image.Image:
    """Fit readable, outlined text in up to two rows without splitting words."""
    words = cue.words
    needs_dev = any(has_devanagari(w) for w in words)
    if style == "bold" and not needs_dev:
        words = [word.upper() for word in words]
    image = Image.new("RGBA", (frame_width, band_height))
    draw = ImageDraw.Draw(image)
    width_limit = round(frame_width * 0.78)
    size = int(frame_width * (0.047 if style == "minimal" else 0.054))
    while True:
        font = _load_font(size, needs_dev, style)
        space = draw.textlength(" ", font=font)
        rows = [[]]
        row_width = 0.0
        for index, word in enumerate(words):
            width = draw.textlength(word, font=font)
            if rows[-1] and row_width + space + width > width_limit:
                rows.append([])
                row_width = 0
            row_width += (space if rows[-1] else 0) + width
            rows[-1].append((index, word, width))
        if (len(rows) <= 2 and row_width <= width_limit
                and max(draw.textlength(w, font=font) for w in words) <= width_limit) or size <= 12:
            break
        size -= 2

    accent = {"karaoke": "#c084fc", "bold": "#38bdf8", "minimal": "#a78bfa"}.get(style, "#ffe135")
    keywords = {"clutch", "police", "crash", "boom", "stunt", "fail", "bhai", "पुलिस", "भाई"}
    row_height = size * 1.23
    y = (band_height - len(rows) * row_height) / 2
    for row in rows:
        total = sum(width for _, _, width in row) + space * (len(row) - 1)
        x = (frame_width - total) / 2
        if style in ("gaming", "karaoke"):
            draw.rounded_rectangle((x - 18, y, x + total + 18, y + row_height), 12, fill=(8, 9, 18, 160))
        for index, word, width in row:
            important = word.casefold().strip(".,!?।") in keywords
            color = accent if index == cue.active_idx else ("#ffe9a1" if important else "#ffffff")
            draw.text((x + 2, y + 3), word, font=font, fill="#000000b0")
            draw.text((x, y), word, font=font, fill=color, stroke_width=max(1, size // 13), stroke_fill="#000000")
            x += width + space
        y += row_height
    return image


def build_advanced_caption_track(
    cues: List[CaptionCue], duration: float, work_dir: Path, frame_width: int,
    style: str, animation: str,
) -> Optional[Tuple[Path, int]]:
    """Render compact timed caption frames, retaining phrase timings without word alignment."""
    fps = 30
    total = round(duration * fps)
    if not cues or total < 1:
        return None
    band = max(160, round(frame_width * 0.26 / 2) * 2)
    work_dir.mkdir(parents=True, exist_ok=True)
    blank = work_dir / "empty.png"
    Image.new("RGBA", (frame_width, band)).save(blank)
    manifest = ["ffconcat version 1.0"]

    def entry(path: Path, frames: int) -> None:
        manifest.extend([f"file '{path.name}'", f"option framerate {fps}", f"duration {frames / fps:.6f}"])

    cursor = 0
    frames_by_style = {
        "pop": [(0.92, 1), (1.08, 1)],
        "bounce": [(0.92, 1), (1.10, 1), (0.98, 1)],
        "fade": [(1, 0.35), (1, 0.7)],
        "off": [],
    }
    for index, cue in enumerate(cues):
        start = max(cursor, round(cue.start * fps))
        end = min(total, round(cue.end * fps))
        if end <= start or not cue.words:
            continue
        if start > cursor:
            entry(blank, start - cursor)
        image = _advanced_caption_image(cue, frame_width, band, style)
        for step, (scale, opacity) in enumerate(frames_by_style[animation][:max(0, end - start - 2)]):
            animated = image.resize((round(frame_width * scale), round(band * scale)), Image.Resampling.LANCZOS)
            if opacity < 1:
                animated.putalpha(animated.getchannel("A").point(lambda value: round(value * opacity)))
            canvas = Image.new("RGBA", image.size)
            canvas.paste(animated, ((frame_width - animated.width) // 2, (band - animated.height) // 2))
            path = work_dir / f"cue_{index:04d}_{step}.png"
            canvas.save(path, compress_level=1)
            entry(path, 1)
            start += 1
        path = work_dir / f"cue_{index:04d}.png"
        image.save(path, compress_level=1)
        entry(path, end - start)
        cursor = end
    if cursor == 0:
        return None
    entry(blank, max(1, total - cursor + 1))
    manifest.extend([f"file '{blank.name}'", f"option framerate {fps}"])
    concat = work_dir / "captions.ffconcat"
    concat.write_text("\n".join(manifest) + "\n", encoding="utf-8")
    return concat, band
