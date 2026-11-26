"""Independent multi-source meme providers with strict licensing, key masking, and safe fallbacks."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from PIL import Image, ImageDraw

from .assets_gen import (
    _bold_font,
    ensure_animated_meme_gifs,
    ensure_cutaway_meme_videos,
    ensure_meme_assets,
)
from .config import (
    DEFAULT_WORK_ROOT,
    MEMES_DIR,
    get_giphy_api_key,
    get_local_meme_dirs,
    get_vlipsy_api_key,
)
from .meme_history import compute_file_hash

logger = logging.getLogger("clipper.meme_providers")


@dataclass
class MemeCandidate:
    asset_id: str
    provider: str  # "vlipsy" | "giphy" | "kapwing" | "local"
    title: str
    category: str
    tags: List[str] = field(default_factory=list)
    media_format: str = "png"  # "mp4" | "gif" | "png" | "webp"
    local_path: Optional[Path] = None
    remote_url: str = ""
    duration: float = 1.8
    has_audio: bool = False
    chroma_key: bool = False
    reuse_permitted: bool = True
    attribution: str = "Original local asset"
    license_note: str = "Original generated asset"
    content_hash: str = ""
    width: int = 340
    height: int = 220


def _mask_secrets(text: str, secrets: List[str]) -> str:
    out = text
    for s in secrets:
        if s and len(s) >= 4:
            out = out.replace(s, "***")
    return out


def _http_get_json(url: str, params: Dict[str, Any], secrets: List[str], timeout: float = 10.0) -> Dict[str, Any]:
    qs = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    full = f"{url}?{qs}"
    req = urllib.request.Request(full, headers={"Accept": "application/json", "User-Agent": "AI-Viral-Clipper/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(_mask_secrets(f"HTTP {exc.code} from {url}", secrets)) from exc
    except Exception as exc:
        raise RuntimeError(_mask_secrets(f"Request error: {exc}", secrets)) from exc


def download_cached_media(url: str, dest_path: Path, secrets: List[str], timeout: float = 15.0) -> Path:
    if dest_path.exists() and dest_path.stat().st_size > 1024:
        return dest_path
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "AI-Viral-Clipper/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp, dest_path.open("wb") as f:
            f.write(resp.read())
        return dest_path
    except Exception as exc:
        dest_path.unlink(missing_ok=True)
        raise RuntimeError(_mask_secrets(f"Media download failed: {exc}", secrets)) from exc


class VlipsyProvider:
    """Official Vlipsy REST API v2 provider (https://docs.vlipsy.com)."""

    name = "vlipsy"
    API_BASE = "https://apiv2.vlipsy.com"

    def __init__(self) -> None:
        self._cooldown_until = 0.0
        self._last_error = ""

    def is_configured(self) -> bool:
        return bool(get_vlipsy_api_key())

    def status(self) -> Dict[str, Any]:
        if not self.is_configured():
            return {
                "id": "vlipsy",
                "name": "Vlipsy",
                "available": False,
                "state": "not_configured",
                "detail": "Set VLIPSY_API_KEY to enable Vlipsy reaction clips",
                "license": "Vlipsy Terms of Service (attribution required)",
            }
        if time.time() < self._cooldown_until:
            return {
                "id": "vlipsy",
                "name": "Vlipsy",
                "available": False,
                "state": "rate_limited",
                "detail": self._last_error or "Temporarily rate-limited",
                "license": "Vlipsy Terms of Service (attribution required)",
            }
        return {
            "id": "vlipsy",
            "name": "Vlipsy",
            "available": True,
            "state": "connected",
            "detail": "Official REST API configured (VLIPSY_API_KEY)",
            "license": "Vlipsy Terms of Service (watermarked + attribution)",
        }

    def search(self, query: str, limit: int = 6) -> List[MemeCandidate]:
        key = get_vlipsy_api_key()
        if not key or time.time() < self._cooldown_until:
            return []
        clean_q = re.sub(r"\s+", " ", re.sub(r"[^\w\s']", " ", query.lower())).strip()
        if not clean_q:
            return []
        try:
            payload = _http_get_json(
                f"{self.API_BASE}/v1/vlips/search",
                {"key": key, "q": clean_q, "limit": max(1, min(limit, 15)), "safesearch": "medium"},
                [key],
            )
            self._last_error = ""
        except Exception as exc:
            msg = str(exc)
            self._last_error = msg
            if "429" in msg or "401" in msg or "403" in msg:
                self._cooldown_until = time.time() + 300.0
            logger.warning("Vlipsy search failed (%s)", msg)
            return []

        allow_clean = get_vlipsy_api_key() and False  # default to watermarked rendition unless explicit license
        out: List[MemeCandidate] = []
        for raw in payload.get("data") or []:
            if not isinstance(raw, dict):
                continue
            vid = str(raw.get("id") or "")
            if not vid:
                continue
            media = raw.get("media") or {}
            mp4_info = media.get("mp4") or media.get("mp4_small") or {}
            gif_info = media.get("preview_small") or {}
            mp4_url = (mp4_info.get("url") if allow_clean else None) or mp4_info.get("watermark") or mp4_info.get("url") or ""
            gif_url = gif_info.get("gif") or ""
            title = str(raw.get("title") or vid)
            slug = str(raw.get("slug") or vid)
            tags = [str(t).lower() for t in (raw.get("tags") or [])]
            dur = float(raw.get("duration") or 2.5)
            page_url = f"https://vlipsy.com/vlip/{slug}"
            if mp4_url:
                out.append(
                    MemeCandidate(
                        asset_id=f"vlipsy:{vid}",
                        provider="vlipsy",
                        title=title,
                        category=tags[0] if tags else "reaction",
                        tags=tags,
                        media_format="mp4",
                        remote_url=mp4_url,
                        duration=min(3.5, max(0.8, dur)),
                        has_audio=True,
                        reuse_permitted=True,
                        attribution=f"Vlipsy: {title} ({page_url})",
                        license_note="Vlipsy official API (watermarked + attribution)",
                        content_hash=hashlib.sha1(f"vlipsy:{vid}".encode()).hexdigest()[:16],
                        width=int(mp4_info.get("width") or 480),
                        height=int(mp4_info.get("height") or 360),
                    )
                )
            elif gif_url:
                out.append(
                    MemeCandidate(
                        asset_id=f"vlipsy:{vid}:gif",
                        provider="vlipsy",
                        title=title,
                        category=tags[0] if tags else "reaction",
                        tags=tags,
                        media_format="gif",
                        remote_url=gif_url,
                        duration=min(3.0, max(0.8, dur)),
                        has_audio=False,
                        reuse_permitted=True,
                        attribution=f"Vlipsy: {title} ({page_url})",
                        license_note="Vlipsy official API preview GIF",
                        content_hash=hashlib.sha1(f"vlipsy:{vid}:gif".encode()).hexdigest()[:16],
                        width=int(gif_info.get("width") or 256),
                        height=int(gif_info.get("height") or 144),
                    )
                )
        return out

    def ensure_local(self, candidate: MemeCandidate, cache_dir: Optional[Path] = None) -> Path:
        if candidate.local_path and candidate.local_path.exists():
            return candidate.local_path
        root = cache_dir or (DEFAULT_WORK_ROOT / "cache" / "memes" / "vlipsy")
        ext = ".mp4" if candidate.media_format == "mp4" else ".gif"
        safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", candidate.asset_id)
        dest = root / f"{safe_id}{ext}"
        key = get_vlipsy_api_key()
        download_cached_media(candidate.remote_url, dest, [key])
        candidate.local_path = dest
        candidate.content_hash = compute_file_hash(dest) or candidate.content_hash
        return dest


class GiphyProvider:
    """Official GIPHY API v1 provider (https://developers.giphy.com)."""

    name = "giphy"
    API_BASE = "https://api.giphy.com/v1"

    def __init__(self) -> None:
        self._cooldown_until = 0.0
        self._last_error = ""

    def is_configured(self) -> bool:
        return bool(get_giphy_api_key())

    def status(self) -> Dict[str, Any]:
        if not self.is_configured():
            return {
                "id": "giphy",
                "name": "GIPHY",
                "available": False,
                "state": "not_configured",
                "detail": "Set GIPHY_API_KEY to enable GIPHY GIF & Sticker search",
                "license": "GIPHY API Terms ('Powered by GIPHY' attribution required)",
            }
        if time.time() < self._cooldown_until:
            return {
                "id": "giphy",
                "name": "GIPHY",
                "available": False,
                "state": "rate_limited",
                "detail": self._last_error or "Temporarily rate-limited",
                "license": "GIPHY API Terms ('Powered by GIPHY' attribution required)",
            }
        return {
            "id": "giphy",
            "name": "GIPHY",
            "available": True,
            "state": "connected",
            "detail": "Official v1 GIF/Sticker API configured (GIPHY_API_KEY)",
            "license": "GIPHY API Terms ('Powered by GIPHY' attribution)",
        }

    def search(self, query: str, limit: int = 6, stickers: bool = False) -> List[MemeCandidate]:
        key = get_giphy_api_key()
        if not key or time.time() < self._cooldown_until:
            return []
        clean_q = query.strip()[:50]
        if not clean_q:
            return []
        endpoint = f"{self.API_BASE}/{'stickers' if stickers else 'gifs'}/search"
        try:
            payload = _http_get_json(
                endpoint,
                {"api_key": key, "q": clean_q, "limit": max(1, min(limit, 15)), "rating": "pg-13", "lang": "en"},
                [key],
            )
            self._last_error = ""
        except Exception as exc:
            msg = str(exc)
            self._last_error = msg
            if "429" in msg or "401" in msg or "403" in msg:
                self._cooldown_until = time.time() + 300.0
            logger.warning("GIPHY search failed (%s)", msg)
            return []

        out: List[MemeCandidate] = []
        for raw in payload.get("data") or []:
            if not isinstance(raw, dict):
                continue
            gid = str(raw.get("id") or "")
            if not gid:
                continue
            title = str(raw.get("title") or gid)
            imgs = raw.get("images") or {}
            rend = imgs.get("fixed_height") or imgs.get("original") or {}
            gif_url = rend.get("url") or ""
            mp4_url = rend.get("mp4") or ""
            # Prefer GIF for transparent stickers/overlays; MP4 for video reactions
            use_url = gif_url if (stickers or not mp4_url) else mp4_url
            fmt = "gif" if (stickers or not mp4_url) else "mp4"
            if not use_url:
                continue
            tags = [w for w in re.findall(r"[a-z0-9]+", title.lower()) if len(w) > 2]
            out.append(
                MemeCandidate(
                    asset_id=f"giphy:{gid}",
                    provider="giphy",
                    title=title,
                    category="sticker" if stickers else "reaction",
                    tags=tags,
                    media_format=fmt,
                    remote_url=use_url,
                    duration=2.0,
                    has_audio=False,
                    reuse_permitted=True,
                    attribution=f"Powered by GIPHY — {title} ({raw.get('url') or 'https://giphy.com'})",
                    license_note="GIPHY API v1 GIF/Sticker (no commingling, Powered by GIPHY attribution)",
                    content_hash=hashlib.sha1(f"giphy:{gid}".encode()).hexdigest()[:16],
                    width=int(rend.get("width") or 320),
                    height=int(rend.get("height") or 240),
                )
            )
        return out

    def ensure_local(self, candidate: MemeCandidate, cache_dir: Optional[Path] = None) -> Path:
        if candidate.local_path and candidate.local_path.exists():
            return candidate.local_path
        root = cache_dir or (DEFAULT_WORK_ROOT / "cache" / "memes" / "giphy")
        ext = ".mp4" if candidate.media_format == "mp4" else ".gif"
        safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", candidate.asset_id)
        dest = root / f"{safe_id}{ext}"
        key = get_giphy_api_key()
        download_cached_media(candidate.remote_url, dest, [key])
        candidate.local_path = dest
        candidate.content_hash = compute_file_hash(dest) or candidate.content_hash
        return dest


def _make_text_meme_banner(path: Path, top_line: str, sub_line: str, accent: tuple[int, int, int, int]) -> Path:
    if path.exists():
        return path
    W, H = 640, 170
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((10, 10, W - 10, H - 10), radius=18, fill=(14, 16, 26, 232), outline=accent, width=4)
    f1 = _bold_font(34)
    f2 = _bold_font(22)
    tw = d.textlength(top_line, font=f1)
    d.text(((W - tw) / 2, 34), top_line, font=f1, fill=(255, 255, 255, 255), stroke_width=4, stroke_fill=(0, 0, 0, 255))
    sw = d.textlength(sub_line, font=f2)
    d.text(((W - sw) / 2, 92), sub_line, font=f2, fill=accent, stroke_width=3, stroke_fill=(0, 0, 0, 255))
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path)
    return path


class KapwingReferenceProvider:
    """
    Kapwing-inspired original local meme templates (no scraping; Kapwing has no public API).
    Provides original video cutaways and classic impact-style text meme banners.
    """

    name = "kapwing"

    def status(self) -> Dict[str, Any]:
        return {
            "id": "kapwing",
            "name": "Kapwing Templates (Original)",
            "available": True,
            "state": "ready",
            "detail": "Original local reaction & text templates inspired by Kapwing (no scraping)",
            "license": "100% original locally rendered templates",
        }

    def catalog(self) -> List[MemeCandidate]:
        videos = ensure_cutaway_meme_videos()
        banner_dir = MEMES_DIR / "kapwing_banners"

        video_specs = [
            ("vid_wait_what", "Record Scratch — Wait What?!", "shock", ["shocked", "unexpected", "wait", "confused", "record scratch", "what"], 1.35),
            ("vid_mission_failed", "Mission Failed", "fail", ["fail", "disappointed", "mission failed", "rip", "lost", "crash"], 1.35),
            ("vid_crash_boom", "Direct Hit — Total Wipeout", "crash", ["crash", "boom", "car crash", "explosion", "impact", "panic"], 1.35),
            ("vid_clutch_victory", "Insane Stunt — Clutch", "celebration", ["stunt", "mind blown", "victory", "celebration", "clutch", "insane"], 1.35),
            ("vid_bhai_moment", "Arey Bhai Bhai — Kya Scene", "hinglish", ["bhai", "kya", "arey", "hinglish", "funny", "laughing"], 1.35),
            ("vid_savage_reply", "Emotional Damage — Savage", "savage", ["savage", "roast", "emotional damage", "reply", "burn"], 1.35),
        ]
        out: List[MemeCandidate] = []
        for key, title, cat, tags, dur in video_specs:
            p = videos[key]
            out.append(
                MemeCandidate(
                    asset_id=f"kapwing:{key}",
                    provider="kapwing",
                    title=title,
                    category=cat,
                    tags=tags,
                    media_format="mp4",
                    local_path=p,
                    duration=dur,
                    has_audio=True,
                    reuse_permitted=True,
                    attribution="Original Kapwing-inspired template (local)",
                    license_note="Original locally synthesized MP4 template",
                    content_hash=compute_file_hash(p),
                    width=720,
                    height=1280,
                )
            )

        text_specs = [
            ("tb_awkward", "AWKWARD SILENCE...", "NOBODY MOVE", "awkward", ["awkward", "silence", "cringe", "oops"], (167, 139, 250, 255)),
            ("tb_panic", "PANIC MODE ACTIVATED", "POLICE ON THE WAY", "panic", ["panic", "police", "chase", "run", "scared"], (239, 68, 68, 255)),
            ("tb_iq", "1000 IQ PLAY", "WAIT FOR IT", "stunt", ["stunt", "smart", "mind blown", "clutch", "gaming"], (56, 189, 248, 255)),
            ("tb_hinglish", "AREY BHAI BHAI BHAI", "YE KYA KAR DIYA", "hinglish", ["bhai", "hinglish", "funny", "kya", "indian"], (250, 204, 21, 255)),
        ]
        for key, top_l, sub_l, cat, tags, acc in text_specs:
            p = _make_text_meme_banner(banner_dir / f"{key}.png", top_l, sub_l, acc)
            out.append(
                MemeCandidate(
                    asset_id=f"kapwing:{key}",
                    provider="kapwing",
                    title=top_l.title(),
                    category=cat,
                    tags=tags,
                    media_format="png",
                    local_path=p,
                    duration=2.1,
                    has_audio=False,
                    reuse_permitted=True,
                    attribution="Original text-meme banner (local)",
                    license_note="Original locally rendered RGBA PNG",
                    content_hash=compute_file_hash(p),
                    width=640,
                    height=170,
                )
            )
        return out

    def search(self, query: str, limit: int = 6) -> List[MemeCandidate]:
        return _filter_catalog(self.catalog(), query, limit)

    def ensure_local(self, candidate: MemeCandidate) -> Path:
        assert candidate.local_path is not None
        return candidate.local_path


class LocalMemeProvider:
    """Offline library of original PNG stickers, animated GIFs, and optional user LOCAL_MEME_DIRS."""

    name = "local"

    def status(self) -> Dict[str, Any]:
        custom_dirs = [str(d) for d in get_local_meme_dirs() if d.is_dir()]
        extra = f" + {len(custom_dirs)} custom folder(s)" if custom_dirs else ""
        return {
            "id": "local",
            "name": "Local Library",
            "available": True,
            "state": "ready",
            "detail": f"Offline original stickers & animated GIFs{extra}",
            "license": "100% original / user-provided local assets",
        }

    def catalog(self) -> List[MemeCandidate]:
        stickers = ensure_meme_assets()
        gifs = ensure_animated_meme_gifs()

        sticker_meta = {
            "funny_lol": ("LMAO Laughing", "funny", ["funny", "laughing", "lol", "haha", "joke", "comedy"]),
            "epic_fail": ("Epic Fail", "fail", ["fail", "disappointed", "rip", "missed", "lost", "oof"]),
            "shock_omg": ("No Way Shocked", "shock", ["shocked", "omg", "unexpected", "surprise", "whoa"]),
            "crash_impact": ("Crash Boom Impact", "crash", ["crash", "car crash", "boom", "explosion", "hit"]),
            "clutch_gg": ("Insane Clutch", "celebration", ["stunt", "victory", "celebration", "clutch", "insane", "mind blown"]),
            "savage_burn": ("Savage Reaction", "savage", ["savage", "roast", "burn", "cool", "deal with it"]),
            "confused_huh": ("Confused Huh?!", "confused", ["confused", "huh", "what", "weird", "question"]),
            "panic_run": ("Panic Police Chase", "panic", ["panic", "police", "chase", "run", "scared"]),
            "bhai_kya": ("Arey Bhai Hinglish", "hinglish", ["bhai", "kya", "arey", "hinglish", "indian", "funny"]),
        }
        gif_meta = {
            "gif_laugh": ("Animated LMAO", "funny", ["funny", "laughing", "lol", "haha", "animated"]),
            "gif_shock": ("Animated Mind Blown", "shock", ["shocked", "mind blown", "stunt", "unexpected", "wow"]),
            "gif_fail": ("Animated Mission Failed", "fail", ["fail", "disappointed", "oof", "crash"]),
            "gif_savage": ("Animated Deal With It", "savage", ["savage", "cool", "reply", "roast"]),
            "gif_clutch": ("Animated GG Clutch", "celebration", ["victory", "celebration", "clutch", "win", "gaming"]),
        }

        out: List[MemeCandidate] = []
        for k, p in stickers.items():
            title, cat, tags = sticker_meta.get(k, (k, "reaction", [k]))
            out.append(
                MemeCandidate(
                    asset_id=f"local:{k}",
                    provider="local",
                    title=title,
                    category=cat,
                    tags=tags,
                    media_format="png",
                    local_path=p,
                    duration=2.1,
                    has_audio=False,
                    reuse_permitted=True,
                    attribution="Original local reaction graphic",
                    license_note="Original locally generated RGBA PNG",
                    content_hash=compute_file_hash(p),
                    width=340,
                    height=220,
                )
            )
        for k, p in gifs.items():
            title, cat, tags = gif_meta.get(k, (k, "reaction", [k]))
            out.append(
                MemeCandidate(
                    asset_id=f"local:{k}",
                    provider="local",
                    title=title,
                    category=cat,
                    tags=tags,
                    media_format="gif",
                    local_path=p,
                    duration=2.0,
                    has_audio=False,
                    reuse_permitted=True,
                    attribution="Original local animated GIF",
                    license_note="Original locally generated GIF",
                    content_hash=compute_file_hash(p),
                    width=340,
                    height=220,
                )
            )

        # Optional user custom local directories via LOCAL_MEME_DIRS
        for folder in get_local_meme_dirs():
            if not folder.is_dir():
                continue
            for item in sorted(folder.iterdir()):
                ext = item.suffix.lower()
                if ext not in (".mp4", ".mov", ".gif", ".png", ".webp"):
                    continue
                sidecar = item.with_suffix(".meme.json")
                meta = {}
                if sidecar.exists():
                    try:
                        meta = json.loads(sidecar.read_text(encoding="utf-8"))
                    except Exception:
                        meta = {}
                title = str(meta.get("title") or item.stem.replace("_", " ").replace("-", " "))
                tags = [str(t).lower() for t in (meta.get("tags") or title.lower().split())]
                out.append(
                    MemeCandidate(
                        asset_id=f"local_dir:{item.name}",
                        provider="local",
                        title=title,
                        category=str(meta.get("category") or (tags[0] if tags else "reaction")),
                        tags=tags,
                        media_format=ext.lstrip(".") if ext != ".mov" else "mp4",
                        local_path=item,
                        duration=float(meta.get("duration") or 2.0),
                        has_audio=ext in (".mp4", ".mov"),
                        reuse_permitted=True,
                        attribution=str(meta.get("credit") or f"Local clip: {item.name}"),
                        license_note="User local meme directory",
                        content_hash=compute_file_hash(item),
                    )
                )
        return out

    def search(self, query: str, limit: int = 8) -> List[MemeCandidate]:
        return _filter_catalog(self.catalog(), query, limit)

    def ensure_local(self, candidate: MemeCandidate) -> Path:
        assert candidate.local_path is not None
        return candidate.local_path


def _filter_catalog(items: List[MemeCandidate], query: str, limit: int) -> List[MemeCandidate]:
    tokens = set(re.findall(r"[a-z0-9']+", query.lower()))
    if not tokens:
        return items[:limit]
    scored = []
    for it in items:
        hay = set(it.tags) | set(re.findall(r"[a-z0-9']+", it.title.lower())) | {it.category.lower()}
        overlap = len(tokens & hay)
        partial = sum(1 for t in tokens for h in hay if t in h or h in t)
        scored.append((overlap * 3 + partial, it))
    scored.sort(key=lambda x: x[0], reverse=True)
    hits = [it for sc, it in scored if sc > 0]
    return (hits or items)[:limit]


def get_provider_statuses() -> List[Dict[str, Any]]:
    """Accurately report connection & licensing status of all meme providers."""
    return [
        VlipsyProvider().status(),
        GiphyProvider().status(),
        KapwingReferenceProvider().status(),
        LocalMemeProvider().status(),
    ]
