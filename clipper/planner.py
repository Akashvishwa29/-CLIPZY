"""V2 Phase 6 Content Planner, local calendar reminders, and channel-scoped Analytics."""
from __future__ import annotations

import json
import sqlite3
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .config import DEFAULT_WORK_ROOT

VALID_FORMATS = ("short", "compare", "long_highlight", "reel")
VALID_STATUSES = ("idea", "planned", "ready", "uploaded")
ANALYTICS_CACHE_TTL_SEC = 600


def _default_db_path() -> Path:
    return DEFAULT_WORK_ROOT / "v2_studio.db"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _norm_channel(channel_id: str) -> str:
    clean = (channel_id or "").strip()
    return clean if clean else "local_default"


def _week_bounds(date_str: str) -> tuple[str, str]:
    dt = datetime.strptime(date_str, "%Y-%m-%d").date()
    start = dt - timedelta(days=dt.weekday())
    end = start + timedelta(days=6)
    return start.isoformat(), end.isoformat()


class PlannerAnalyticsStore:
    """Channel-scoped content planner, goals/limits, ICS reminders, and analytics snapshots."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path or _default_db_path()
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
                CREATE TABLE IF NOT EXISTS planner_items (
                    id TEXT PRIMARY KEY,
                    channel_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    format_type TEXT NOT NULL,
                    scheduled_date TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    trend_topic TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    reminder_enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS channel_goals (
                    channel_id TEXT PRIMARY KEY,
                    daily_limit INTEGER NOT NULL DEFAULT 2,
                    weekly_limit INTEGER NOT NULL DEFAULT 7,
                    preferred_time TEXT NOT NULL DEFAULT '18:00',
                    reminder_enabled INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS analytics_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel_id TEXT NOT NULL,
                    captured_at REAL NOT NULL,
                    captured_iso TEXT NOT NULL,
                    provenance TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                """
            )

    def get_goals(self, channel_id: str) -> Dict[str, Any]:
        cid = _norm_channel(channel_id)
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM channel_goals WHERE channel_id = ?", (cid,)).fetchone()
        if not row:
            return {
                "channel_id": cid,
                "daily_limit": 2,
                "weekly_limit": 7,
                "preferred_time": "18:00",
                "reminder_enabled": True,
            }
        return {
            "channel_id": row["channel_id"],
            "daily_limit": int(row["daily_limit"]),
            "weekly_limit": int(row["weekly_limit"]),
            "preferred_time": row["preferred_time"],
            "reminder_enabled": bool(row["reminder_enabled"]),
        }

    def save_goals(
        self,
        channel_id: str,
        daily_limit: int,
        weekly_limit: int,
        preferred_time: str = "18:00",
        reminder_enabled: bool = True,
    ) -> Dict[str, Any]:
        cid = _norm_channel(channel_id)
        if daily_limit < 1 or daily_limit > 20:
            raise ValueError("Daily posting limit must be between 1 and 20.")
        if weekly_limit < daily_limit or weekly_limit > 100:
            raise ValueError("Weekly posting limit must be between daily limit and 100.")
        time_clean = (preferred_time or "18:00").strip()[:5] or "18:00"
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO channel_goals(channel_id, daily_limit, weekly_limit, preferred_time, reminder_enabled, updated_at)
                VALUES(?, ?, ?, ?, ?, ?)
                ON CONFLICT(channel_id) DO UPDATE SET
                    daily_limit=excluded.daily_limit,
                    weekly_limit=excluded.weekly_limit,
                    preferred_time=excluded.preferred_time,
                    reminder_enabled=excluded.reminder_enabled,
                    updated_at=excluded.updated_at
                """,
                (cid, daily_limit, weekly_limit, time_clean, int(bool(reminder_enabled)), _utc_now_iso()),
            )
        return self.get_goals(cid)

    def list_items(self, channel_id: str, status: str = "") -> List[Dict[str, Any]]:
        cid = _norm_channel(channel_id)
        with self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM planner_items WHERE channel_id = ? AND status = ? ORDER BY CASE WHEN scheduled_date='' THEN 1 ELSE 0 END, scheduled_date ASC, created_at DESC",
                    (cid, status),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM planner_items WHERE channel_id = ? ORDER BY CASE WHEN scheduled_date='' THEN 1 ELSE 0 END, scheduled_date ASC, created_at DESC",
                    (cid,),
                ).fetchall()
        return [dict(r) | {"reminder_enabled": bool(r["reminder_enabled"])} for r in rows]

    def _cadence_check(self, channel_id: str, scheduled_date: str, exclude_id: str = "") -> Optional[str]:
        if not scheduled_date:
            return None
        try:
            week_start, week_end = _week_bounds(scheduled_date)
        except ValueError as exc:
            raise ValueError("Scheduled date must use YYYY-MM-DD format.") from exc
        goals = self.get_goals(channel_id)
        with self._connect() as conn:
            day_count = conn.execute(
                "SELECT COUNT(*) FROM planner_items WHERE channel_id = ? AND scheduled_date = ? AND status IN ('planned', 'ready', 'uploaded') AND id != ?",
                (channel_id, scheduled_date, exclude_id),
            ).fetchone()[0]
            week_count = conn.execute(
                "SELECT COUNT(*) FROM planner_items WHERE channel_id = ? AND scheduled_date BETWEEN ? AND ? AND status IN ('planned', 'ready', 'uploaded') AND id != ?",
                (channel_id, week_start, week_end, exclude_id),
            ).fetchone()[0]
        if day_count >= goals["daily_limit"]:
            return f"Daily cadence limit reached ({day_count}/{goals['daily_limit']} items already planned for {scheduled_date})."
        if week_count >= goals["weekly_limit"]:
            return f"Weekly cadence limit reached ({week_count}/{goals['weekly_limit']} items planned for {week_start}..{week_end})."
        return None

    def create_item(
        self,
        channel_id: str,
        title: str,
        topic: str = "",
        format_type: str = "short",
        scheduled_date: str = "",
        status: str = "idea",
        trend_topic: str = "",
        notes: str = "",
        reminder_enabled: bool = True,
        enforce_limit: bool = False,
    ) -> Dict[str, Any]:
        cid = _norm_channel(channel_id)
        clean_title = " ".join((title or "").split())[:140]
        if not clean_title:
            raise ValueError("Planner item title is required.")
        fmt = format_type.strip().lower()
        if fmt not in VALID_FORMATS:
            raise ValueError(f"Unsupported format '{format_type}'.")
        st = status.strip().lower()
        if st not in VALID_STATUSES:
            raise ValueError(f"Unsupported status '{status}'.")
        sched = scheduled_date.strip()
        warning = self._cadence_check(cid, sched) if sched and st in {"planned", "ready"} else None
        if warning and enforce_limit:
            raise ValueError(warning)
        item_id = f"plan_{uuid.uuid4().hex[:10]}"
        now_iso = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO planner_items(id, channel_id, title, topic, format_type, scheduled_date, status, trend_topic, notes, reminder_enabled, created_at, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item_id,
                    cid,
                    clean_title,
                    " ".join((topic or clean_title).split())[:140],
                    fmt,
                    sched,
                    st,
                    " ".join((trend_topic or "").split())[:140],
                    (notes or "").strip()[:1000],
                    int(bool(reminder_enabled)),
                    now_iso,
                    now_iso,
                ),
            )
        items = [it for it in self.list_items(cid) if it["id"] == item_id]
        return {"item": items[0], "cadence_warning": warning}

    def update_item(
        self,
        item_id: str,
        channel_id: str,
        status: Optional[str] = None,
        scheduled_date: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> Dict[str, Any]:
        cid = _norm_channel(channel_id)
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM planner_items WHERE id = ?", (item_id,)).fetchone()
            if not row or row["channel_id"] != cid:
                raise KeyError("Planner item not found for the active channel.")
            new_status = row["status"] if status is None else status.strip().lower()
            if new_status not in VALID_STATUSES:
                raise ValueError(f"Unsupported status '{status}'.")
            new_date = row["scheduled_date"] if scheduled_date is None else scheduled_date.strip()
            warning = self._cadence_check(cid, new_date, exclude_id=item_id) if new_date and new_status in {"planned", "ready"} else None
            new_notes = row["notes"] if notes is None else notes.strip()[:1000]
            conn.execute(
                "UPDATE planner_items SET status = ?, scheduled_date = ?, notes = ?, updated_at = ? WHERE id = ? AND channel_id = ?",
                (new_status, new_date, new_notes, _utc_now_iso(), item_id, cid),
            )
            updated = conn.execute("SELECT * FROM planner_items WHERE id = ?", (item_id,)).fetchone()
        return {"item": dict(updated) | {"reminder_enabled": bool(updated["reminder_enabled"])}, "cadence_warning": warning}

    def delete_item(self, item_id: str, channel_id: str) -> bool:
        cid = _norm_channel(channel_id)
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM planner_items WHERE id = ? AND channel_id = ?", (item_id, cid))
        return cur.rowcount > 0

    def due_reminders(self, channel_id: str, on_date: str = "") -> List[Dict[str, Any]]:
        cid = _norm_channel(channel_id)
        goals = self.get_goals(cid)
        if not goals["reminder_enabled"]:
            return []
        today = on_date.strip() or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        items = self.list_items(cid)
        due = []
        for it in items:
            if it["reminder_enabled"] and it["scheduled_date"] and it["scheduled_date"] <= today and it["status"] in {"planned", "ready"}:
                due.append({
                    "id": it["id"],
                    "title": it["title"],
                    "scheduled_date": it["scheduled_date"],
                    "preferred_time": goals["preferred_time"],
                    "format_type": it["format_type"],
                    "status": it["status"],
                })
        return due

    def export_ics(self, channel_id: str) -> str:
        cid = _norm_channel(channel_id)
        goals = self.get_goals(cid)
        hh, mm = (goals["preferred_time"].split(":") + ["00"])[:2]
        lines = [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//Clipzy AI//Content Planner//EN",
        ]
        for it in self.list_items(cid):
            if not it["scheduled_date"]:
                continue
            ymd = it["scheduled_date"].replace("-", "")
            lines.extend([
                "BEGIN:VEVENT",
                f"UID:{it['id']}@clipzy.local",
                f"DTSTART:{ymd}T{hh.zfill(2)}{mm.zfill(2)}00",
                f"SUMMARY:[Clipzy {it['format_type']}] {it['title']}",
                f"DESCRIPTION:Status: {it['status']} | Topic: {it['topic']}",
                "END:VEVENT",
            ])
        lines.append("END:VCALENDAR")
        return "\r\n".join(lines) + "\r\n"

    def fetch_channel_analytics(
        self,
        channel_id: str,
        local_library: Any = None,
        local_uploads: Any = None,
        oauth_access_token: str = "",
        api_fetcher: Optional[Callable[[str, str], Dict[str, Any]]] = None,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        """Collect local Studio telemetry + official YouTube Data API v3 stats (never fabricated)."""
        cid = _norm_channel(channel_id)
        # 1. Local measured telemetry from StudioLibrary & UploadEngine
        local_clips = []
        if local_library is not None:
            local_clips = local_library.list() if hasattr(local_library, "list") else local_library.list_clips()
        all_history = (local_uploads.poll() if local_uploads is not None else [])
        local_history = [h for h in all_history if (not h.get("channel_id") or h.get("channel_id") == cid or cid == "local_default")]
        uploaded_count = sum(1 for h in local_history if str(h.get("status") or h.get("state") or "").lower() in {"uploaded", "complete", "completed"})
        local_telemetry = {
            "provenance": "local",
            "retained_drafts_count": len(local_clips),
            "channel_uploads_recorded": len(local_history),
            "channel_uploads_completed": uploaded_count,
            "recent_titles": [
                str((c.get("metadata") or {}).get("title") or c.get("filename") or "")
                for c in local_clips[:6]
                if c.get("metadata") or c.get("filename")
            ],
        }

        missing_metrics = [
            {
                "metric": "watch_time_hours",
                "status": "unavailable",
                "reason": "Requires YouTube Analytics API (yt-analytics.readonly) OAuth authorization.",
            },
            {
                "metric": "ctr_and_impressions",
                "status": "unavailable",
                "reason": "Impressions & CTR are not exposed by YouTube Data API v3 channels/videos endpoints.",
            },
            {
                "metric": "audience_retention_curve",
                "status": "unavailable",
                "reason": "Requires YouTube Analytics API (yt-analytics.readonly) report access.",
            },
        ]

        now = time.time()
        if not force_refresh:
            with self._connect() as conn:
                cached = conn.execute(
                    "SELECT captured_at, captured_iso, provenance, payload_json FROM analytics_snapshots WHERE channel_id = ? ORDER BY captured_at DESC LIMIT 1",
                    (cid,),
                ).fetchone()
            if cached and (now - float(cached["captured_at"])) <= ANALYTICS_CACHE_TTL_SEC:
                payload = json.loads(cached["payload_json"])
                return {
                    "channel_id": cid,
                    "captured_iso": cached["captured_iso"],
                    "provenance": "cached" if payload.get("youtube_stats") else "local",
                    "local_telemetry": local_telemetry,
                    "youtube_stats": payload.get("youtube_stats"),
                    "recent_videos": payload.get("recent_videos", []),
                    "missing_metrics": missing_metrics,
                }

        youtube_stats = None
        recent_videos: List[Dict[str, Any]] = []
        provenance = "local"

        if cid != "local_default" and oauth_access_token:
            def _default_get(url: str, token: str) -> Dict[str, Any]:
                req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
                with urllib.request.urlopen(req, timeout=10) as resp:
                    return json.loads(resp.read(1024 * 1024).decode("utf-8"))

            getter = api_fetcher or _default_get
            try:
                ch_resp = getter(
                    "https://www.googleapis.com/youtube/v3/channels?part=snippet,statistics,contentDetails&mine=true",
                    oauth_access_token,
                )
                items = ch_resp.get("items") or []
                if items:
                    ch = items[0]
                    st = ch.get("statistics") or {}
                    youtube_stats = {
                        "channel_title": (ch.get("snippet") or {}).get("title", ""),
                        "subscriber_count": int(st.get("subscriberCount") or 0),
                        "view_count": int(st.get("viewCount") or 0),
                        "video_count": int(st.get("videoCount") or 0),
                        "hidden_subscriber_count": bool(st.get("hiddenSubscriberCount", False)),
                    }
                    uploads_pl = (((ch.get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads") or "")
                    if uploads_pl:
                        pl_resp = getter(
                            f"https://www.googleapis.com/youtube/v3/playlistItems?part=snippet,contentDetails&maxResults=8&playlistId={urllib.parse.quote(uploads_pl)}",
                            oauth_access_token,
                        )
                        v_ids = [
                            (it.get("contentDetails") or {}).get("videoId")
                            for it in (pl_resp.get("items") or [])
                            if (it.get("contentDetails") or {}).get("videoId")
                        ]
                        if v_ids:
                            v_resp = getter(
                                f"https://www.googleapis.com/youtube/v3/videos?part=snippet,statistics&id={urllib.parse.quote(','.join(v_ids))}",
                                oauth_access_token,
                            )
                            for vit in (v_resp.get("items") or []):
                                vst = vit.get("statistics") or {}
                                vsn = vit.get("snippet") or {}
                                recent_videos.append({
                                    "video_id": vit.get("id", ""),
                                    "title": vsn.get("title", ""),
                                    "published_at": vsn.get("publishedAt", ""),
                                    "views": int(vst.get("viewCount") or 0),
                                    "likes": int(vst.get("likeCount") or 0),
                                    "comments": int(vst.get("commentCount") or 0),
                                })
                    provenance = "live"
                    with self._connect() as conn:
                        conn.execute(
                            "INSERT INTO analytics_snapshots(channel_id, captured_at, captured_iso, provenance, payload_json) VALUES(?, ?, ?, ?, ?)",
                            (cid, now, _utc_now_iso(), provenance, json.dumps({"youtube_stats": youtube_stats, "recent_videos": recent_videos})),
                        )
            except Exception as exc:
                missing_metrics.append({"metric": "youtube_channel_statistics", "status": "error", "reason": str(exc)})

        return {
            "channel_id": cid,
            "captured_iso": _utc_now_iso(),
            "provenance": provenance,
            "local_telemetry": local_telemetry,
            "youtube_stats": youtube_stats,
            "recent_videos": recent_videos,
            "missing_metrics": missing_metrics,
        }

    def build_recommendations(
        self,
        analytics: Dict[str, Any],
        planner_items: List[Dict[str, Any]],
        trend_recs: List[Dict[str, Any]],
    ) -> List[Dict[str, str]]:
        """Generate grounded performance & cadence recommendations without fabrication."""
        recs: List[Dict[str, str]] = []
        yt = analytics.get("youtube_stats")
        videos = analytics.get("recent_videos") or []
        loc = analytics.get("local_telemetry") or {}
        if yt and videos:
            best = max(videos, key=lambda v: v.get("views", 0))
            avg_views = round(sum(v.get("views", 0) for v in videos) / len(videos), 1)
            recs.append({
                "kind": "performance",
                "title": f"Top recent performer: {best.get('title', '')[:64]}",
                "detail": f"Measured {best.get('views', 0)} views vs {avg_views} recent average. Consider a follow-up Compare or Long Highlight compilation.",
            })
        elif not yt:
            recs.append({
                "kind": "setup",
                "title": "Connect a YouTube channel for live channel metrics",
                "detail": f"Currently showing local telemetry only ({loc.get('retained_drafts_count', 0)} Studio drafts, {loc.get('channel_uploads_completed', 0)} completed uploads).",
            })

        planned_count = sum(1 for it in planner_items if it.get("status") in {"planned", "ready"})
        if planned_count < 2:
            recs.append({
                "kind": "cadence",
                "title": "Schedule upcoming clips in your Content Planner",
                "detail": f"Only {planned_count} planned/ready item(s) for this channel. Add topics from Trend Radar to maintain weekly cadence.",
            })
        if trend_recs:
            top = trend_recs[0]
            recs.append({
                "kind": "trend",
                "title": f"High-opportunity trend: {top.get('topic', '')[:64]}",
                "detail": f"Opportunity {top.get('opportunity_score', 0)}/100 ({top.get('provenance', 'cached')}). Suggested workflow: {top.get('suggested_workflow', 'create')}.",
            })
        return recs
