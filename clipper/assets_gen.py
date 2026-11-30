"""Generate original local reaction meme graphics (PNG, animated GIF, MP4 cutaway) and SFX WAVs."""
from __future__ import annotations

import math
import os
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .config import MEMES_DIR, SFX_DIR


def _bold_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for fp in [
        "/System/Library/Fonts/Supplemental/Impact.ttf",
        "/System/Library/Fonts/Supplemental/Arial Black.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    ]:
        if os.path.exists(fp):
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _draw_starburst(draw: ImageDraw.ImageDraw, cx: int, cy: int, r_outer: int, r_inner: int, spikes: int, fill, outline):
    pts = []
    for i in range(spikes * 2):
        ang = i * math.pi / spikes - math.pi / 2
        r = r_outer if i % 2 == 0 else r_inner
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    draw.polygon(pts, fill=fill, outline=outline)


def _draw_reaction_icon(d: ImageDraw.ImageDraw, cx: int, cy: int, kind: str, accent: Tuple[int, int, int, int]) -> None:
    if kind == "laugh":
        d.ellipse((cx - 34, cy - 34, cx + 34, cy + 34), fill=accent, outline=(0, 0, 0, 255), width=4)
        d.arc((cx - 20, cy - 16, cx - 4, cy - 2), 180, 360, fill=(0, 0, 0, 255), width=4)
        d.arc((cx + 4, cy - 16, cx + 20, cy - 2), 180, 360, fill=(0, 0, 0, 255), width=4)
        d.chord((cx - 20, cy - 2, cx + 20, cy + 24), 0, 180, fill=(255, 255, 255, 255), outline=(0, 0, 0, 255), width=3)
    elif kind == "shock":
        d.ellipse((cx - 34, cy - 34, cx + 34, cy + 34), fill=accent, outline=(0, 0, 0, 255), width=4)
        d.ellipse((cx - 20, cy - 16, cx - 6, cy - 2), fill=(255, 255, 255, 255), outline=(0, 0, 0, 255), width=3)
        d.ellipse((cx + 6, cy - 16, cx + 20, cy - 2), fill=(255, 255, 255, 255), outline=(0, 0, 0, 255), width=3)
        d.ellipse((cx - 14, cy - 10, cx - 10, cy - 6), fill=(0, 0, 0, 255))
        d.ellipse((cx + 10, cy - 10, cx + 14, cy - 6), fill=(0, 0, 0, 255))
        d.ellipse((cx - 10, cy + 4, cx + 10, cy + 24), fill=(30, 30, 30, 255), outline=(0, 0, 0, 255), width=3)
    elif kind == "fail":
        d.ellipse((cx - 34, cy - 34, cx + 34, cy + 34), fill=accent, outline=(0, 0, 0, 255), width=4)
        d.line((cx - 20, cy - 16, cx - 6, cy - 4), fill=(0, 0, 0, 255), width=4)
        d.line((cx - 6, cy - 16, cx - 20, cy - 4), fill=(0, 0, 0, 255), width=4)
        d.line((cx + 6, cy - 16, cx + 20, cy - 4), fill=(0, 0, 0, 255), width=4)
        d.line((cx + 20, cy - 16, cx + 6, cy - 4), fill=(0, 0, 0, 255), width=4)
        d.arc((cx - 16, cy + 6, cx + 16, cy + 24), 190, 350, fill=(0, 0, 0, 255), width=4)
    elif kind == "savage":
        d.ellipse((cx - 34, cy - 34, cx + 34, cy + 34), fill=accent, outline=(0, 0, 0, 255), width=4)
        # Pixel sunglasses look
        d.rectangle((cx - 26, cy - 14, cx - 4, cy + 2), fill=(15, 15, 25, 255), outline=(255, 255, 255, 220), width=2)
        d.rectangle((cx + 4, cy - 14, cx + 26, cy + 2), fill=(15, 15, 25, 255), outline=(255, 255, 255, 220), width=2)
        d.line((cx - 4, cy - 8, cx + 4, cy - 8), fill=(15, 15, 25, 255), width=4)
        d.arc((cx - 14, cy + 6, cx + 16, cy + 20), 10, 170, fill=(0, 0, 0, 255), width=4)
    elif kind == "confused":
        d.ellipse((cx - 34, cy - 34, cx + 34, cy + 34), fill=accent, outline=(0, 0, 0, 255), width=4)
        d.ellipse((cx - 19, cy - 14, cx - 7, cy - 2), fill=(0, 0, 0, 255))
        d.ellipse((cx + 7, cy - 18, cx + 19, cy - 6), fill=(0, 0, 0, 255))
        d.line((cx - 16, cy + 14, cx + 16, cy + 10), fill=(0, 0, 0, 255), width=4)
    else:
        _draw_starburst(d, cx, cy, 34, 16, 5, accent, (0, 0, 0, 255))


def _make_meme_sticker(
    out_path: Path,
    label: str,
    sublabel: str,
    bg_color: tuple[int, int, int, int],
    accent_color: tuple[int, int, int, int],
    kind: str,
    scale: float = 1.0,
    dy: int = 0,
) -> Image.Image:
    W, H = 340, 220
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    if kind == "burst":
        _draw_starburst(d, W // 2, 102 + dy, int(145 * scale), int(92 * scale), 12, bg_color, (0, 0, 0, 255))
    else:
        d.rounded_rectangle((18, 22 + dy, W - 10, H - 14 + dy), radius=28, fill=(0, 0, 0, 170))
        d.rounded_rectangle((12, 14 + dy, W - 16, H - 22 + dy), radius=28, fill=bg_color, outline=(255, 255, 255, 240), width=5)

    _draw_reaction_icon(d, W // 2, 68 + dy, kind, accent_color)

    f_big = _bold_font(int(42 * min(1.12, max(0.9, scale))))
    f_sub = _bold_font(22)
    tw = d.textlength(label, font=f_big)
    y_lbl = (112 if kind != "burst" else 74) + dy
    d.text(((W - tw) / 2, y_lbl), label, font=f_big, fill=(255, 255, 255, 255), stroke_width=5, stroke_fill=(0, 0, 0, 255))
    if sublabel:
        sw = d.textlength(sublabel, font=f_sub)
        d.text(((W - sw) / 2, y_lbl + 48), sublabel, font=f_sub, fill=(255, 240, 120, 255), stroke_width=3, stroke_fill=(0, 0, 0, 255))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)
    return img


def _make_animated_gif(
    out_path: Path,
    label: str,
    sublabel: str,
    bg_color: tuple[int, int, int, int],
    accent_color: tuple[int, int, int, int],
    kind: str,
) -> Path:
    """Render an original multi-frame animated reaction GIF locally."""
    frames: List[Image.Image] = []
    n_frames = 12
    tmp_png = out_path.with_suffix(".tmp.png")
    for i in range(n_frames):
        phase = i / n_frames * 2 * math.pi
        dy = int(round(6 * math.sin(phase)))
        sc = 1.0 + 0.06 * math.sin(phase * 2)
        im = _make_meme_sticker(tmp_png, label, sublabel, bg_color, accent_color, kind, scale=sc, dy=dy)
        frames.append(im)
    tmp_png.unlink(missing_ok=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    frames[0].save(
        out_path,
        save_all=True,
        append_images=frames[1:],
        duration=75,
        loop=0,
        disposal=2,
    )
    return out_path


def _make_cutaway_video(
    out_path: Path,
    top_text: str,
    bottom_text: str,
    bg_rgb: Tuple[int, int, int],
    accent_rgb: Tuple[int, int, int],
    sfx_wav: Path,
    duration: float = 1.35,
    kind: str = "shock",
) -> Path:
    """Create an original 720x1280 MP4 cutaway reaction clip with synthesized SFX audio."""
    if out_path.exists() and out_path.stat().st_size > 10_000:
        return out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    W, H, fps = 720, 1280, 30
    n_frames = int(duration * fps)
    f_top = _bold_font(58)
    f_bot = _bold_font(46)

    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    cmd = [
        ffmpeg, "-y", "-v", "error",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
        "-i", str(sfx_wav),
        "-af", f"apad=whole_dur={duration:.3f}",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "22", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-t", f"{duration:.3f}", str(out_path),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    try:
        for idx in range(n_frames):
            pulse = 1.0 + 0.08 * math.sin(idx / n_frames * math.pi * 4)
            im = Image.new("RGB", (W, H), bg_rgb)
            d = ImageDraw.Draw(im)
            # Subtle comic radial spotlight rings
            for r in (360, 260, 170):
                rr = int(r * pulse)
                d.ellipse((W // 2 - rr, H // 2 - rr, W // 2 + rr, H // 2 + rr), outline=accent_rgb, width=6)

            # Reaction emblem in center
            _draw_reaction_icon(d, W // 2, H // 2, kind, (*accent_rgb, 255))

            # Kapwing-style bold top & bottom meme caption bars
            tw = d.textlength(top_text, font=f_top)
            d.rounded_rectangle((40, 160, W - 40, 290), radius=18, fill=(0, 0, 0, 220))
            d.text(((W - tw) / 2, 190), top_text, font=f_top, fill=(255, 255, 255, 255), stroke_width=5, stroke_fill=(0, 0, 0, 255))

            bw = d.textlength(bottom_text, font=f_bot)
            d.rounded_rectangle((40, H - 300, W - 40, H - 180), radius=18, fill=(0, 0, 0, 220))
            d.text(((W - bw) / 2, H - 270), bottom_text, font=f_bot, fill=(*accent_rgb, 255), stroke_width=4, stroke_fill=(0, 0, 0, 255))

            rgb = np.asarray(im, dtype=np.uint8)
            bgr = rgb[:, :, ::-1]
            proc.stdin.write(bgr.tobytes())
        proc.stdin.close()
    except BrokenPipeError:
        pass
    err = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
    rc = proc.wait(timeout=60)
    if rc != 0:
        out_path.unlink(missing_ok=True)
        raise RuntimeError(f"Failed generating cutaway meme {out_path.name}: {err}")
    return out_path


def _write_wav(path: Path, samples: np.ndarray, sr: int = 44100) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(samples, -0.95, 0.95)
    pcm = (clipped * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return path


def ensure_sfx_assets(sfx_dir: Path = SFX_DIR) -> Dict[str, Path]:
    """Synthesize clean original WAV sound effects locally if missing."""
    sr = 44100
    rng = np.random.default_rng(42)
    out: Dict[str, Path] = {}

    def _build(name: str, fn) -> Path:
        p = sfx_dir / f"{name}.wav"
        if not p.exists():
            _write_wav(p, fn(), sr=sr)
        return p

    def _whoosh():
        t = np.linspace(0, 0.36, int(sr * 0.36), endpoint=False)
        env = np.sin(math.pi * t / 0.36) ** 1.6
        noise = rng.normal(0, 0.45, len(t))
        sweep = np.sin(2 * math.pi * (180 + 900 * (t / 0.36)) * t) * 0.25
        return (noise * 0.45 + sweep) * env

    def _impact():
        t = np.linspace(0, 0.45, int(sr * 0.45), endpoint=False)
        freq = 120 * np.exp(-t * 10.0) + 48.0
        sub = np.sin(2 * math.pi * np.cumsum(freq) / sr) * np.exp(-t * 7.5) * 0.85
        snap = rng.normal(0, 0.5, len(t)) * np.exp(-t * 32.0)
        return sub + snap

    def _surprise():
        t = np.linspace(0, 0.38, int(sr * 0.38), endpoint=False)
        freq = 520 + 680 * (t / 0.38) ** 0.7
        sig = np.sin(2 * math.pi * np.cumsum(freq) / sr)
        env = np.minimum(1.0, t / 0.015) * np.exp(-t * 7.5)
        return sig * env * 0.65

    def _funny():
        t = np.linspace(0, 0.45, int(sr * 0.45), endpoint=False)
        vib = 380 + 180 * np.sin(2 * math.pi * 14 * t) + 220 * (t / 0.45)
        sig = np.sin(2 * math.pi * np.cumsum(vib) / sr)
        env = np.minimum(1.0, t / 0.015) * np.exp(-t * 5.0)
        return sig * env * 0.55

    def _fail():
        t = np.linspace(0, 0.70, int(sr * 0.70), endpoint=False)
        sig = np.zeros_like(t)
        notes = [(0.0, 0.20, 311.0, 293.0), (0.21, 0.41, 277.0, 261.0), (0.42, 0.70, 247.0, 215.0)]
        for s, e, f0, f1 in notes:
            m = (t >= s) & (t < e)
            lt = t[m] - s
            dur = e - s
            f = f0 + (f1 - f0) * (lt / dur) + 6.0 * np.sin(2 * math.pi * 6 * lt)
            tone = np.sin(2 * math.pi * np.cumsum(f) / sr) + 0.35 * np.sin(4 * math.pi * np.cumsum(f) / sr)
            env = np.minimum(1.0, lt / 0.015) * np.exp(-lt * 2.5)
            sig[m] = tone * env * 0.50
        return sig

    def _celebration():
        t = np.linspace(0, 0.70, int(sr * 0.70), endpoint=False)
        sig = np.zeros_like(t)
        for idx, freq in enumerate((523.25, 659.25, 783.99, 1046.50)):
            s = idx * 0.08
            m = t >= s
            lt = t[m] - s
            tone = np.sin(2 * math.pi * freq * lt) + 0.25 * np.sin(4 * math.pi * freq * lt)
            env = np.minimum(1.0, lt / 0.01) * np.exp(-lt * 4.5)
            sig[m] += tone * env * 0.30
        return sig

    def _record_scratch():
        t = np.linspace(0, 0.42, int(sr * 0.42), endpoint=False)
        zip_f = 950 - 700 * (t / 0.42) + 180 * np.sin(2 * math.pi * 24 * t)
        sig = np.sin(2 * math.pi * np.cumsum(zip_f) / sr) * 0.45 + rng.normal(0, 0.25, len(t))
        env = np.sin(math.pi * t / 0.42) ** 0.8
        return sig * env

    out["whoosh"] = _build("whoosh", _whoosh)
    out["impact"] = _build("impact", _impact)
    out["surprise"] = _build("surprise", _surprise)
    out["funny"] = _build("funny", _funny)
    out["fail"] = _build("fail", _fail)
    out["celebration"] = _build("celebration", _celebration)
    out["record_scratch"] = _build("record_scratch", _record_scratch)
    return out


def ensure_meme_assets(memes_dir: Path = MEMES_DIR) -> Dict[str, Path]:
    """Create original transparent reaction stickers locally if missing."""
    specs = {
        "funny_lol": ("LMAO!", "WAIT WHAT?!", (255, 195, 25, 240), (255, 240, 90, 255), "laugh"),
        "epic_fail": ("EPIC FAIL", "RIP BRO", (215, 45, 55, 240), (255, 180, 110, 255), "fail"),
        "shock_omg": ("NO WAY!!", "WHAT JUST HAPPENED", (105, 45, 220, 240), (255, 225, 70, 255), "shock"),
        "crash_impact": ("BOOM!", "CRASHED!", (245, 85, 25, 245), (255, 235, 60, 255), "burst"),
        "clutch_gg": ("INSANE!", "CLUTCH MOMENT", (20, 175, 125, 240), (255, 225, 65, 255), "clutch"),
        "savage_burn": ("SAVAGE!", "NO MERCY", (139, 92, 246, 240), (56, 189, 248, 255), "savage"),
        "confused_huh": ("HUH?!", "WAIT A SECOND", (79, 70, 229, 240), (250, 204, 21, 255), "confused"),
        "panic_run": ("RUN!!", "POLICE CHASE", (220, 38, 38, 240), (253, 224, 71, 255), "shock"),
        "bhai_kya": ("AREY BHAI!", "YE KYA SCENE HAI", (234, 88, 12, 240), (254, 240, 138, 255), "laugh"),
    }
    paths: Dict[str, Path] = {}
    for key, (lbl, sub, bg, acc, kind) in specs.items():
        p = memes_dir / f"{key}.png"
        if not p.exists():
            _make_meme_sticker(p, lbl, sub, bg, acc, kind)
        paths[key] = p
    return paths


def ensure_animated_meme_gifs(memes_dir: Path = MEMES_DIR) -> Dict[str, Path]:
    """Create original multi-frame animated GIF reaction overlays locally."""
    gif_dir = memes_dir / "gifs"
    specs = {
        "gif_laugh": ("LMAO!!", "HAHAHA", (255, 190, 20, 242), (255, 245, 120, 255), "laugh"),
        "gif_shock": ("MIND BLOWN", "NO WAY!", (124, 58, 237, 242), (250, 204, 21, 255), "shock"),
        "gif_fail": ("OOF!!", "MISSION FAILED", (220, 38, 38, 242), (253, 186, 116, 255), "fail"),
        "gif_savage": ("DEAL WITH IT", "SAVAGE!", (30, 41, 59, 242), (99, 102, 241, 255), "savage"),
        "gif_clutch": ("GG EZ!", "UNBELIEVABLE", (16, 185, 129, 242), (250, 204, 21, 255), "clutch"),
    }
    out: Dict[str, Path] = {}
    for key, (lbl, sub, bg, acc, kind) in specs.items():
        p = gif_dir / f"{key}.gif"
        if not p.exists():
            _make_animated_gif(p, lbl, sub, bg, acc, kind)
        out[key] = p
    return out


def ensure_cutaway_meme_videos(memes_dir: Path = MEMES_DIR) -> Dict[str, Path]:
    """Create original Kapwing-inspired short vertical MP4 reaction cutaways with audio."""
    sfx = ensure_sfx_assets()
    vid_dir = memes_dir / "videos"
    specs = {
        "vid_wait_what": ("WAIT A MINUTE...", "WHAT JUST HAPPENED?!", (24, 18, 48), (139, 92, 246), sfx["record_scratch"], "shock"),
        "vid_mission_failed": ("MISSION FAILED", "WE'LL GET 'EM NEXT TIME", (42, 14, 18), (239, 68, 68), sfx["fail"], "fail"),
        "vid_crash_boom": ("DIRECT HIT!", "TOTAL WIPEOUT", (45, 24, 10), (249, 115, 22), sfx["impact"], "burst"),
        "vid_clutch_victory": ("INSANE STUNT!", "10/10 CLUTCH", (12, 38, 30), (34, 197, 94), sfx["celebration"], "clutch"),
        "vid_bhai_moment": ("AREY BHAI BHAI!", "KYA SCENE THA YE!", (38, 22, 12), (250, 204, 21), sfx["funny"], "laugh"),
        "vid_savage_reply": ("EMOTIONAL DAMAGE", "SAVAGE LEVEL 100", (20, 20, 45), (56, 189, 248), sfx["surprise"], "savage"),
    }
    out: Dict[str, Path] = {}
    for key, (top_t, bot_t, bg, acc, sfx_wav, kind) in specs.items():
        p = vid_dir / f"{key}.mp4"
        _make_cutaway_video(p, top_t, bot_t, bg, acc, sfx_wav, duration=1.35, kind=kind)
        out[key] = p
    return out
