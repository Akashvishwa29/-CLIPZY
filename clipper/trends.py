"""V2 Phase 5 Trend Radar: permitted free feeds, caching, scoring, and recommendations."""
from __future__ import annotations

import json
import re
import threading
import sqlite3
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence
from xml.etree.ElementTree import Element

from .config import DEFAULT_WORK_ROOT
from .youtube_auth import StudioError

CATEGORIES = ("gaming", "gta", "movies", "news", "memes", "custom")
MAX_DAILY_REQUESTS_PER_SOURCE = 120
DEFAULT_CACHE_TTL_SEC = 900
DEFAULT_COOLDOWN_SEC = 300
YOUTUBE_RESEARCH = "youtube_data_api"
YOUTUBE_DAILY_LIMIT = 12
_YOUTUBE_LOCK = threading.Lock()

_CATEGORY_QUERIES: Dict[str, str] = {
    "gaming": "gaming viral OR esports OR stream highlights",
    "gta": "GTA 6 OR GTA V OR Rockstar Games",
    "movies": "movie trailer OR box office OR cinema",
    "news": "breaking tech gaming entertainment news",
    "memes": "viral meme trend internet reaction",
}

_SOURCE_CATALOG: List[Dict[str, str]] = [
    {"id": "google_trends_rss", "name": "Google Trends Daily RSS", "license": "Public Google Trends RSS"},
    {"id": "google_news_rss", "name": "Google News Topic RSS", "license": "Public Google News RSS"},
    {"id": "ign_games_rss", "name": "IGN Games RSS", "license": "Public IGN RSS feed"},
    {"id": YOUTUBE_RESEARCH, "name": "YouTube Data API", "license": "YouTube API Services"},
    {"id": "hackernews_json", "name": "Hacker News Official API", "license": "Public Firebase Read API"},
]


def _default_db_path() -> Path:
    return DEFAULT_WORK_ROOT / "v2_studio.db"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _today_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _parse_approx_traffic(raw: str) -> int:
    clean = (raw or "").upper().replace(",", "").replace("+", "").strip()
    if not clean:
        return 0
    mult = 1
    if clean.endswith("K"):
        mult = 1000
        clean = clean[:-1]
    elif clean.endswith("M"):
        mult = 1_000_000
        clean = clean[:-1]
    try:
        return int(float(clean) * mult)
    except ValueError:
        return 0


def _local_tag(el: Element) -> str:
    return el.tag.split("}")[-1] if "}" in el.tag else el.tag


def _http_get_text(url: str, timeout: float = 8.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Clipzy-TrendRadar/2.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(1024 * 1024)
    return raw.decode("utf-8", errors="replace")


def _parse_rss_items(xml_text: str, source_id: str, limit: int = 12) -> List[Dict[str, Any]]:
    root = ET.fromstring(xml_text)
    items: List[Dict[str, Any]] = []
    for item in root.iter():
        if _local_tag(item) != "item":
            continue
        title = ""
        link = ""
        pub_date = ""
        traffic = ""
        for child in list(item):
            tag = _local_tag(child)
            val = (child.text or "").strip()
            if tag == "title" and not title:
                title = val
            elif tag == "link" and not link:
                link = val
            elif tag == "pubDate" and not pub_date:
                pub_date = val
            elif tag == "approx_traffic" and not traffic:
                traffic = val
        if not title:
            continue
        items.append({
            "title": title,
            "url": link,
            "published": pub_date,
            "approx_traffic": _parse_approx_traffic(traffic),
            "source_id": source_id,
        })
        if len(items) >= limit:
            break
    return items


def _fetch_google_trends_rss(region: str, _category: str, _query: str, fetcher: Callable[[str], str]) -> List[Dict[str, Any]]:
    geo = (region or "US").strip().upper()[:2] or "US"
    url = f"https://trends.google.com/trending/rss?geo={urllib.parse.quote(geo)}"
    return _parse_rss_items(fetcher(url), "google_trends_rss", limit=14)


def _fetch_google_news_rss(region: str, category: str, query: str, fetcher: Callable[[str], str]) -> List[Dict[str, Any]]:
    geo = (region or "US").strip().upper()[:2] or "US"
    q = (query or "").strip() if category == "custom" else _CATEGORY_QUERIES.get(category, _CATEGORY_QUERIES["gaming"])
    if not q:
        q = _CATEGORY_QUERIES["gaming"]
    if category == "movies" and not query.strip():
        url = f"https://news.google.com/rss/headlines/section/topic/ENTERTAINMENT?hl=en-{geo}&gl={geo}&ceid={geo}:en"
    else:
        url = (
            "https://news.google.com/rss/search?"
            f"q={urllib.parse.quote_plus(q)}&hl=en-{geo}&gl={geo}&ceid={geo}:en"
        )
    return _parse_rss_items(fetcher(url), "google_news_rss", limit=12)


def _fetch_ign_games_rss(_region: str, _category: str, _query: str, fetcher: Callable[[str], str]) -> List[Dict[str, Any]]:
    return _parse_rss_items(fetcher("https://feeds.feedburner.com/ign/games-all"), "ign_games_rss", limit=10)


def _fetch_hackernews_json(_region: str, _category: str, _query: str, fetcher: Callable[[str], str]) -> List[Dict[str, Any]]:
    ids_raw = json.loads(fetcher("https://hacker-news.firebaseio.com/v0/topstories.json"))
    out: List[Dict[str, Any]] = []
    for story_id in (ids_raw or [])[:8]:
        detail = json.loads(fetcher(f"https://hacker-news.firebaseio.com/v0/item/{int(story_id)}.json"))
        if isinstance(detail, dict) and detail.get("title"):
            out.append({
                "title": str(detail["title"]),
                "url": str(detail.get("url") or f"https://news.ycombinator.com/item?id={int(story_id)}"),
                "published": "",
                "approx_traffic": int(detail.get("score") or 0) * 100,
                "source_id": "hackernews_json",
            })
    return out


_SOURCE_FETCHERS = {
    "google_trends_rss": _fetch_google_trends_rss,
    "google_news_rss": _fetch_google_news_rss,
    "ign_games_rss": _fetch_ign_games_rss,
    "hackernews_json": _fetch_hackernews_json,
}


def _category_sources(category: str) -> List[str]:
    if category in {"gaming", "gta"}:
        return ["google_trends_rss", "google_news_rss", "ign_games_rss"]
    if category in {"movies", "memes"}:
        return ["google_trends_rss", "google_news_rss"]
    if category == "news":
        return ["google_trends_rss", "google_news_rss", "hackernews_json"]
    return ["google_news_rss", "google_trends_rss"]


def _keyword_matches_category(text: str, category: str, query: str) -> float:
    low = text.lower()
    if category == "custom" and query.strip():
        terms = [t.lower() for t in query.split() if len(t) >= 2]
        hits = sum(1 for t in terms if t in low)
        return min(1.0, hits / max(1, len(terms))) if terms else 0.5
    hints = {
        "gaming": ("game", "gaming", "xbox", "playstation", "ps5", "nintendo", "steam", "esports", "valorant", "fortnite", "gta", "minecraft", "twitch"),
        "gta": ("gta", "rockstar", "vice city", "grand theft auto", "trailer", "fivem", "online"),
        "movies": ("movie", "film", "trailer", "box office", "marvel", "netflix", "disney", "cinema", "actor", "season"),
        "news": ("ai", "update", "launch", "release", "announce", "official", "report", "breaking"),
        "memes": ("meme", "viral", "trend", "reaction", "clip", "reel", "short"),
    }.get(category, ())
    if not hints:
        return 0.4
    hits = sum(1 for h in hints if h in low)
    return min(1.0, 0.35 + hits * 0.22) if hits else 0.25


def _score_items(
    raw_items: List[Dict[str, Any]],
    category: str,
    query: str,
    provenance: str,
) -> List[Dict[str, Any]]:
    # Deduplicate normalized titles while merging source coverage for confidence/competition
    merged: Dict[str, Dict[str, Any]] = {}
    token_freq: Dict[str, int] = {}
    for item in raw_items:
        title = " ".join(str(item.get("title") or "").split())
        if not title:
            continue
        words = [w.strip(".,!?:;\"'()[]").lower() for w in title.split() if len(w) >= 4]
        for w in set(words):
            token_freq[w] = token_freq.get(w, 0) + 1
        key = title.lower()
        existing = merged.get(key)
        src = str(item.get("source_id") or "")
        traffic = int(item.get("approx_traffic") or 0)
        if existing:
            if src and src not in existing["sources"]:
                existing["sources"].append(src)
            existing["approx_traffic"] = max(existing["approx_traffic"], traffic)
        else:
            merged[key] = {
                "title": title,
                "url": str(item.get("url") or ""),
                "published": str(item.get("published") or ""),
                "approx_traffic": traffic,
                "sources": [src] if src else [],
                "words": words,
            }

    scored: List[Dict[str, Any]] = []
    for entry in merged.values():
        relevance = _keyword_matches_category(entry["title"], category, query)
        traffic = entry["approx_traffic"]
        traffic_component = min(40.0, (traffic / 5000.0) if traffic > 0 else 12.0)
        source_count = len(entry["sources"])
        saturation_hits = max((token_freq.get(w, 1) for w in entry["words"]), default=1)
        # Disclosed competition estimate based on saturated keyword repeats across feeds
        competition_estimate = round(min(95.0, 22.0 + saturation_hits * 12.5 + (source_count - 1) * 10.0), 1)
        opportunity_score = round(
            max(10.0, min(98.0, 28.0 * relevance + traffic_component + (100.0 - competition_estimate) * 0.32)),
            1,
        )
        confidence_score = round(
            min(96.0, 42.0 + source_count * 18.0 + (16.0 if traffic > 0 else 4.0) + (8.0 if relevance >= 0.5 else 0.0)),
            1,
        )
        competition_label = "High" if competition_estimate >= 68 else ("Medium" if competition_estimate >= 44 else "Low")
        scored.append({
            "topic": entry["title"],
            "url": entry["url"],
            "published": entry["published"],
            "category": category,
            "sources": entry["sources"],
            "provenance": provenance,
            "opportunity_score": opportunity_score,
            "confidence_score": confidence_score,
            "competition_estimate": competition_estimate,
            "competition_label": competition_label,
            "competition_provenance": "estimated",
            "score_inputs": {
                "relevance": round(relevance, 2),
                "approx_traffic": traffic,
                "source_count": source_count,
                "feed_keyword_repeats": saturation_hits,
            },
        })

    scored.sort(key=lambda x: (x["score_inputs"]["relevance"], x["opportunity_score"], x["confidence_score"]), reverse=True)
    return scored[:20]


class TrendRadarStore:
    """SQLite-backed Trend Radar with source health, quota caps, and snapshots."""

    def __init__(self, db_path: Optional[Path] = None, cache_ttl_sec: int = DEFAULT_CACHE_TTL_SEC):
        self.db_path = db_path or _default_db_path()
        self.cache_ttl_sec = cache_ttl_sec
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS trend_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    fetched_at REAL NOT NULL,
                    fetched_iso TEXT NOT NULL,
                    region TEXT NOT NULL,
                    category TEXT NOT NULL,
                    query TEXT NOT NULL,
                    provenance TEXT NOT NULL,
                    items_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS youtube_research_cache (
                    region TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    fetched_at REAL NOT NULL,
                    data_json TEXT NOT NULL,
                    PRIMARY KEY (region, topic)
                );
                CREATE TABLE IF NOT EXISTS trend_source_health (
                    source_id TEXT PRIMARY KEY,
                    last_ok_at REAL DEFAULT 0,
                    last_ok_iso TEXT DEFAULT '',
                    last_error TEXT DEFAULT '',
                    consecutive_failures INTEGER DEFAULT 0,
                    cooldown_until REAL DEFAULT 0,
                    quota_date TEXT DEFAULT '',
                    quota_used INTEGER DEFAULT 0
                );
                """
            )

    def source_health(self) -> List[Dict[str, Any]]:
        now = time.time()
        today = _today_key()
        with self._connect() as conn:
            rows = {r["source_id"]: dict(r) for r in conn.execute("SELECT * FROM trend_source_health")}
        out: List[Dict[str, Any]] = []
        for meta in _SOURCE_CATALOG:
            sid = meta["id"]
            r = rows.get(sid, {})
            used = r.get("quota_used", 0) if r.get("quota_date") == today else 0
            cooldown = max(0.0, float(r.get("cooldown_until") or 0) - now)
            limit = YOUTUBE_DAILY_LIMIT if sid == YOUTUBE_RESEARCH else MAX_DAILY_REQUESTS_PER_SOURCE
            state = "cooldown" if cooldown > 0 else ("quota_limited" if used >= limit else ("degraded" if r.get("last_error") else "ready"))
            out.append({
                "id": sid,
                "name": meta["name"],
                "license": meta["license"],
                "state": state,
                "last_ok_iso": r.get("last_ok_iso") or "",
                "last_error": r.get("last_error") or "",
                "quota_used_today": used,
                "quota_daily_limit": limit,
                "cooldown_remaining_sec": round(cooldown),
            })
        return out

    def _record_source_result(self, source_id: str, ok: bool, error: str = "") -> None:
        now = time.time()
        today = _today_key()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM trend_source_health WHERE source_id = ?", (source_id,)).fetchone()
            used = (row["quota_used"] + 1) if (row and row["quota_date"] == today) else 1
            fails = 0 if ok else ((row["consecutive_failures"] + 1) if row else 1)
            cooldown = 0.0 if ok else (now + min(1800, DEFAULT_COOLDOWN_SEC * fails))
            last_ok_at = now if ok else (row["last_ok_at"] if row else 0)
            last_ok_iso = _utc_now_iso() if ok else (row["last_ok_iso"] if row else "")
            conn.execute(
                """
                INSERT INTO trend_source_health(source_id, last_ok_at, last_ok_iso, last_error, consecutive_failures, cooldown_until, quota_date, quota_used)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_id) DO UPDATE SET
                    last_ok_at=excluded.last_ok_at,
                    last_ok_iso=excluded.last_ok_iso,
                    last_error=excluded.last_error,
                    consecutive_failures=excluded.consecutive_failures,
                    cooldown_until=excluded.cooldown_until,
                    quota_date=excluded.quota_date,
                    quota_used=excluded.quota_used
                """,
                (source_id, last_ok_at, last_ok_iso, "" if ok else error[:240], fails, cooldown, today, used),
            )

    def _can_query_source(self, source_id: str) -> tuple[bool, str]:
        now = time.time()
        today = _today_key()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM trend_source_health WHERE source_id = ?", (source_id,)).fetchone()
        if not row:
            return True, ""
        if float(row["cooldown_until"] or 0) > now:
            return False, "source in error cooldown"
        limit = YOUTUBE_DAILY_LIMIT if source_id == YOUTUBE_RESEARCH else MAX_DAILY_REQUESTS_PER_SOURCE
        if row["quota_date"] == today and int(row["quota_used"] or 0) >= limit:
            return False, "daily quota limit reached"
        return True, ""

    def list_history(self, category: str = "", limit: int = 10) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if category:
                rows = conn.execute(
                    "SELECT id, fetched_iso, region, category, query, provenance, items_json FROM trend_snapshots WHERE category = ? ORDER BY fetched_at DESC LIMIT ?",
                    (category, max(1, min(30, limit))),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, fetched_iso, region, category, query, provenance, items_json FROM trend_snapshots ORDER BY fetched_at DESC LIMIT ?",
                    (max(1, min(30, limit)),),
                ).fetchall()
        history: List[Dict[str, Any]] = []
        for r in rows:
            items = json.loads(r["items_json"])
            history.append({
                "id": r["id"],
                "fetched_iso": r["fetched_iso"],
                "region": r["region"],
                "category": r["category"],
                "query": r["query"],
                "provenance": r["provenance"],
                "item_count": len(items),
                "top_topic": items[0]["topic"] if items else "",
            })
        return history

    def fetch_trends(
        self,
        category: str = "gaming",
        region: str = "US",
        query: str = "",
        force_refresh: bool = False,
        fetcher: Optional[Callable[[str], str]] = None,
        provenance_override: str = "",
    ) -> Dict[str, Any]:
        cat = category.strip().lower()
        if cat not in CATEGORIES:
            raise ValueError(f"Unsupported trend category '{category}'. Choose from {CATEGORIES}.")
        reg = (region or "US").strip().upper()[:2] or "US"
        clean_q = " ".join((query or "").split())[:80]
        now = time.time()

        if not force_refresh:
            with self._connect() as conn:
                cached = conn.execute(
                    """
                    SELECT fetched_at, fetched_iso, provenance, items_json
                    FROM trend_snapshots
                    WHERE category = ? AND region = ? AND query = ?
                    ORDER BY fetched_at DESC LIMIT 1
                    """,
                    (cat, reg, clean_q),
                ).fetchone()
            if cached and (now - float(cached["fetched_at"])) <= self.cache_ttl_sec:
                items = json.loads(cached["items_json"])
                for it in items:
                    it["provenance"] = "cached"
                return {
                    "category": cat,
                    "region": reg,
                    "query": clean_q,
                    "provenance": "cached",
                    "fetched_iso": cached["fetched_iso"],
                    "items": items,
                    "sources": self.source_health(),
                    "errors": [],
                }

        raw_items: List[Dict[str, Any]] = []
        errors: List[str] = []
        used_sources: List[str] = []
        http_fn = fetcher or _http_get_text

        for sid in _category_sources(cat):
            allowed, reason = self._can_query_source(sid)
            if not allowed:
                errors.append(f"{sid}: skipped ({reason})")
                continue
            try:
                fetched = _SOURCE_FETCHERS[sid](reg, cat, clean_q, http_fn)
                self._record_source_result(sid, ok=True)
                raw_items.extend(fetched)
                used_sources.append(sid)
            except Exception as exc:
                self._record_source_result(sid, ok=False, error=str(exc))
                errors.append(f"{sid}: {exc}")

        if raw_items:
            prov = provenance_override or "live"
            scored = _score_items(raw_items, cat, clean_q, provenance=prov)
            iso = _utc_now_iso()
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO trend_snapshots(fetched_at, fetched_iso, region, category, query, provenance, items_json)
                    VALUES(?, ?, ?, ?, ?, ?, ?)
                    """,
                    (now, iso, reg, cat, clean_q, prov, json.dumps(scored)),
                )
            return {
                "category": cat,
                "region": reg,
                "query": clean_q,
                "provenance": prov,
                "fetched_iso": iso,
                "items": scored,
                "sources": self.source_health(),
                "errors": errors,
            }

        # Network/source failure fallback: serve most recent cached snapshot honestly labeled cached
        with self._connect() as conn:
            stale = conn.execute(
                """
                SELECT fetched_iso, items_json
                FROM trend_snapshots
                WHERE category = ? AND region = ? AND query = ?
                ORDER BY fetched_at DESC LIMIT 1
                """,
                (cat, reg, clean_q),
            ).fetchone()
        if stale:
            items = json.loads(stale["items_json"])
            for it in items:
                it["provenance"] = "cached"
            return {
                "category": cat,
                "region": reg,
                "query": clean_q,
                "provenance": "cached",
                "fetched_iso": stale["fetched_iso"],
                "items": items,
                "sources": self.source_health(),
                "errors": errors,
            }

        return {
            "category": cat,
            "region": reg,
            "query": clean_q,
            "provenance": "unavailable",
            "fetched_iso": _utc_now_iso(),
            "items": [],
            "sources": self.source_health(),
            "errors": errors,
        }

    def research_youtube(self, region: str, topic: str, request: Callable[[str], dict]) -> dict:
        """Read YouTube observations separately from the independently scored feeds."""
        region = region.strip().upper()
        topic = " ".join(topic.split())
        if not re.fullmatch(r"[A-Z]{2}", region) or len(topic) > 80:
            raise ValueError("Choose a two-letter region and a topic of up to 80 characters.")
        mode = "search" if topic else "chart"
        with _YOUTUBE_LOCK:
            now = time.time()
            with self._connect() as conn:
                conn.execute("DELETE FROM youtube_research_cache WHERE fetched_at < ?", (now - 86400,))
                cached = conn.execute(
                    "SELECT fetched_at, data_json FROM youtube_research_cache WHERE region = ? AND topic = ?",
                    (region, topic),
                ).fetchone()
            if cached and now - cached["fetched_at"] <= self.cache_ttl_sec:
                return {**json.loads(cached["data_json"]), "provenance": "cached"}

            allowed, reason = self._can_query_source(YOUTUBE_RESEARCH)
            if not allowed:
                error = reason
            else:
                params = {"part": "snippet", "regionCode": region, "maxResults": 10}
                if topic:
                    params.update(q=topic, type="video", order="viewCount", publishedAfter=(
                        datetime.now(timezone.utc) - timedelta(days=7)
                    ).strftime("%Y-%m-%dT%H:%M:%SZ"))
                else:
                    params["chart"] = "mostPopular"
                path = ("search" if topic else "videos") + "?" + urllib.parse.urlencode(params)
                try:
                    response = request(path)
                except (StudioError, OSError) as exc:
                    self._record_source_result(YOUTUBE_RESEARCH, ok=False, error="YouTube request failed")
                    error = str(exc) if isinstance(exc, StudioError) else "Could not reach the YouTube API."
                else:
                    observations = []
                    for row in response.get("items", []):
                        raw_id = row.get("id")
                        video_id = raw_id.get("videoId") if isinstance(raw_id, dict) else raw_id
                        if not isinstance(video_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
                            continue
                        snippet = row.get("snippet") or {}
                        observations.append({
                            "title": str(snippet.get("title", "")),
                            "channel": str(snippet.get("channelTitle", "")),
                            "published": str(snippet.get("publishedAt", "")),
                            "url": "https://www.youtube.com/watch?v=" + video_id,
                        })
                    self._record_source_result(YOUTUBE_RESEARCH, ok=True)
                    result = {
                        "mode": mode, "provenance": "live", "fetched_iso": _utc_now_iso(), "items": observations,
                    }
                    with self._connect() as conn:
                        conn.execute("INSERT OR REPLACE INTO youtube_research_cache VALUES(?, ?, ?, ?)",
                                     (region, topic, now, json.dumps(result)))
                    return result
            if cached:
                return {**json.loads(cached["data_json"]), "provenance": "cached", "notice": error}
            return {"mode": mode, "provenance": "unavailable", "notice": error, "items": []}

    def recommend_today(
        self,
        trends_payload: Dict[str, Any],
        channel_profile: Optional[Dict[str, Any]] = None,
        recent_titles: Sequence[str] = (),
    ) -> List[Dict[str, Any]]:
        """Generate 'What Should I Post Today?' recommendations from actual trend items & channel context."""
        items = trends_payload.get("items") or []
        profile = channel_profile or {}
        channel_title = profile.get("title") or profile.get("name") or "your channel"
        recent_joined = " ".join(recent_titles).lower()
        recs: List[Dict[str, Any]] = []
        for idx, item in enumerate(items[:5]):
            topic = str(item.get("topic") or "")
            low = topic.lower()
            is_compare = any(k in low for k in ("vs", "gta", "trailer", "update", "patch", "remake", "fps"))
            suggested_workflow = "compare" if is_compare else ("long_highlight" if idx == 1 else "create")
            overlap_note = (
                f"Matches a term in recent local clip titles for {channel_title}."
                if any(w in recent_joined for w in low.split() if len(w) >= 5)
                else f"No match in the recent local clip titles checked for {channel_title}."
            )
            recs.append({
                "topic": topic,
                "category": item.get("category", "gaming"),
                "provenance": item.get("provenance", trends_payload.get("provenance", "cached")),
                "opportunity_score": item.get("opportunity_score", 0.0),
                "confidence_score": item.get("confidence_score", 0.0),
                "competition_label": item.get("competition_label", "Medium"),
                "suggested_workflow": suggested_workflow,
                "hook_en": f"{topic[:62]} — Here is what actually matters!",
                "hook_hinglish": f"{topic[:52]} — Asli scene dekho abhi!",
                "rationale": f"{overlap_note} Score {item.get('opportunity_score', 0)}/100 (sources: {', '.join(item.get('sources', []))}).",
                "score_inputs": item.get("score_inputs", {}),
            })
        return recs
