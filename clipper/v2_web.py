"""V2 FastAPI routers for Trend Radar, Content Planner, Analytics, Long Highlight, and Optional Instagram."""
from __future__ import annotations

import logging
import os
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from dataclasses import replace
from .branding import logo_path
from .cloud_blob import blob_enabled, download_blob_to_file, upload_clip_to_blob
from .config import DEFAULT_WORK_ROOT, SUPPORTED_VIDEO_EXTS
from .ingest import YouTubeRetrievalError, validate_youtube_url
from .instagram import InstagramManager
from .long_highlight import LongHighlightOptions, run_long_highlight_pipeline
from .planner import PlannerAnalyticsStore
from .trends import CATEGORIES, TrendRadarStore
from .youtube_auth import API, StudioError, google_error, google_request
from .youtube_review import make_context
from . import youtube_web

logger = logging.getLogger("clipper.v2_web")

router = APIRouter()
ig_router = APIRouter(prefix="/api/instagram", dependencies=[Depends(youtube_web.require_studio_origin)])

_V2_DB_OVERRIDE: Optional[Path] = None
_LONG_OUT_OVERRIDE: Optional[Path] = None
_LONG_WORK_OVERRIDE: Optional[Path] = None
_LONG_SESSION_ROOT = Path(tempfile.mkdtemp(prefix="clipzy_v2_long_"))
_LONG_LOCK = threading.Lock()
_LONG_STATE: Dict[str, Any] = {
    "status": "idle",
    "stage": "Ready",
    "progress": 0.0,
    "message": "Ready to compile horizontal 16:9 Long Highlight videos",
    "started_at": None,
    "elapsed_sec": 0.0,
    "clips": [],
    "error": "",
}
_LONG_STREAM_FN: Any = None  # injected from web.py to reuse _stream_worker_events cleanly

instagram_manager = InstagramManager()


def _trend_store() -> TrendRadarStore:
    return TrendRadarStore(db_path=_V2_DB_OVERRIDE)


def _planner_store() -> PlannerAnalyticsStore:
    return PlannerAnalyticsStore(db_path=_V2_DB_OVERRIDE)


def _active_channel_id(requested: str = "") -> str:
    clean = (requested or "").strip()
    if clean:
        return clean
    try:
        ch = (youtube_web.auth.status() or {}).get("channel") or {}
        if ch.get("id"):
            return str(ch["id"])
    except Exception:
        pass
    return "local_default"


def _active_channel_profile() -> Dict[str, Any]:
    try:
        ch = (youtube_web.auth.status() or {}).get("channel")
        return ch if isinstance(ch, dict) else {}
    except Exception:
        return {}


def _long_dirs() -> tuple[Path, Path]:
    out_dir = _LONG_OUT_OVERRIDE or (_LONG_SESSION_ROOT / "clips")
    work_dir = _LONG_WORK_OVERRIDE or (_LONG_SESSION_ROOT / "work")
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    return out_dir, work_dir


# --- Phase 5: Trend Radar ---

@router.get("/api/trends")
def api_get_trends(
    category: str = Query("gaming"),
    region: str = Query("US"),
    query: str = Query(""),
    refresh: int = Query(0),
):
    store = _trend_store()
    try:
        payload = store.fetch_trends(category=category, region=region, query=query, force_refresh=bool(refresh))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    recent_titles = [
        str((c.get("metadata") or {}).get("title") or c.get("filename") or "")
        for c in youtube_web.library.list()[:8]
    ]
    recs = store.recommend_today(payload, channel_profile=_active_channel_profile(), recent_titles=recent_titles)
    payload["recommendations"] = recs
    payload["categories"] = list(CATEGORIES)
    payload["history"] = store.list_history(category=payload["category"], limit=6)
    return payload


@router.get("/api/trends/history")
def api_trend_history(category: str = Query(""), limit: int = Query(10)):
    return {"history": _trend_store().list_history(category=category, limit=limit)}


@router.get("/api/trends/sources")
def api_trend_sources():
    return {"sources": _trend_store().source_health(), "categories": list(CATEGORIES)}


class YouTubeResearch(BaseModel):
    region: str = Field(default="US", pattern=r"^[A-Za-z]{2}$")
    topic: str = Field(default="", max_length=80)


@router.post("/api/trends/youtube", dependencies=[Depends(youtube_web.require_studio_origin)])
def api_youtube_research(payload: YouTubeResearch):
    key = os.environ.get("CLIPZY_YOUTUBE_RESEARCH_API_KEY", "").strip()
    profile = youtube_web._selected_branding() if not key else None
    if not key and not profile:
        return {"provenance": "unavailable", "items": [],
                "notice": "Connect YouTube Studio or configure a restricted YouTube Data API key on the local server."}

    def request(path):
        url = API + path
        if key:
            status, _, data = google_request("GET", url, headers={"X-Goog-Api-Key": key})
        else:
            status, _, data = youtube_web.auth.authorized_request(profile["id"], "GET", url)
        if status != 200:
            raise google_error(status, data)
        return data

    try:
        return _trend_store().research_youtube(payload.region, payload.topic, request)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


# --- Phase 6: Content Planner & Channel Analytics ---

class PlannerItemIn(BaseModel):
    channel_id: str = ""
    title: str = Field(min_length=1, max_length=140)
    topic: str = ""
    format_type: str = "short"
    scheduled_date: str = ""
    status: str = "planned"
    trend_topic: str = ""
    notes: str = ""
    reminder_enabled: bool = True
    enforce_limit: bool = False


class PlannerItemPatch(BaseModel):
    channel_id: str = ""
    status: Optional[str] = None
    scheduled_date: Optional[str] = None
    notes: Optional[str] = None


class ChannelGoalsIn(BaseModel):
    channel_id: str = ""
    daily_limit: int = Field(2, ge=1, le=20)
    weekly_limit: int = Field(7, ge=1, le=100)
    preferred_time: str = "18:00"
    reminder_enabled: bool = True


@router.get("/api/planner")
def api_planner_list(channel_id: str = Query(""), status: str = Query("")):
    cid = _active_channel_id(channel_id)
    store = _planner_store()
    return {
        "channel_id": cid,
        "items": store.list_items(cid, status=status),
        "goals": store.get_goals(cid),
        "reminders": store.due_reminders(cid),
    }


@router.post("/api/planner/items")
def api_planner_create(body: PlannerItemIn):
    cid = _active_channel_id(body.channel_id)
    try:
        return _planner_store().create_item(
            channel_id=cid,
            title=body.title,
            topic=body.topic,
            format_type=body.format_type,
            scheduled_date=body.scheduled_date,
            status=body.status,
            trend_topic=body.trend_topic,
            notes=body.notes,
            reminder_enabled=body.reminder_enabled,
            enforce_limit=body.enforce_limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/api/planner/items/{item_id}")
def api_planner_update(item_id: str, body: PlannerItemPatch):
    cid = _active_channel_id(body.channel_id)
    try:
        return _planner_store().update_item(
            item_id=item_id,
            channel_id=cid,
            status=body.status,
            scheduled_date=body.scheduled_date,
            notes=body.notes,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/api/planner/items/{item_id}")
def api_planner_delete(item_id: str, channel_id: str = Query("")):
    cid = _active_channel_id(channel_id)
    deleted = _planner_store().delete_item(item_id, cid)
    if not deleted:
        raise HTTPException(status_code=404, detail="Planner item not found for this channel.")
    return {"deleted": True, "channel_id": cid}


@router.post("/api/planner/goals")
def api_planner_save_goals(body: ChannelGoalsIn):
    cid = _active_channel_id(body.channel_id)
    try:
        return {"goals": _planner_store().save_goals(cid, body.daily_limit, body.weekly_limit, body.preferred_time, body.reminder_enabled)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/planner/export.ics")
def api_planner_ics(channel_id: str = Query("")):
    cid = _active_channel_id(channel_id)
    ics = _planner_store().export_ics(cid)
    return PlainTextResponse(
        ics,
        media_type="text/calendar",
        headers={"Content-Disposition": f'attachment; filename="clipzy-{cid[:24]}.ics"'},
    )


@router.get("/api/analytics", dependencies=[Depends(youtube_web.require_studio_origin)])
def api_channel_analytics(channel_id: str = Query(""), refresh: int = Query(0)):
    cid = _active_channel_id(channel_id)
    token = ""
    if cid != "local_default":
        try:
            active_ch = _active_channel_profile()
            if active_ch.get("id") == cid:
                candidate, actual_id = youtube_web.auth.token()
                if actual_id == cid:
                    token = candidate
        except Exception:
            token = ""
    planner = _planner_store()
    analytics = planner.fetch_channel_analytics(
        channel_id=cid,
        local_library=youtube_web.library,
        local_uploads=youtube_web.uploads,
        oauth_access_token=token,
        force_refresh=bool(refresh),
    )
    items = planner.list_items(cid)
    # Use cached trends only so analytics tab never stalls on network
    trends_store = _trend_store()
    hist = trends_store.list_history(limit=1)
    trend_recs: List[Dict[str, Any]] = []
    if hist:
        cached = trends_store.fetch_trends(category=hist[0]["category"], region=hist[0]["region"], query=hist[0]["query"], force_refresh=False)
        trend_recs = trends_store.recommend_today(cached, channel_profile=_active_channel_profile(), recent_titles=analytics["local_telemetry"]["recent_titles"])
    analytics["recommendations"] = planner.build_recommendations(analytics, items, trend_recs)
    return analytics


# --- Phase 7: Long Highlight Horizontal 16:9 Videos ---

def _set_long_state(**kwargs: Any) -> None:
    with _LONG_LOCK:
        _LONG_STATE.update(kwargs)


@router.get("/api/long-highlight/status")
def api_long_highlight_status():
    with _LONG_LOCK:
        st = dict(_LONG_STATE)
        if st["status"] == "running" and st.get("started_at"):
            st["elapsed_sec"] = round(time.time() - float(st["started_at"]), 1)
        return st


@router.get("/api/long-highlight/clips/{filename}")
def api_long_highlight_download(filename: str, download: int = Query(0)):
    safe = Path(filename).name
    if safe != filename or not safe.endswith(".mp4"):
        raise HTTPException(status_code=400, detail="Invalid clip filename.")
    out_dir, _ = _long_dirs()
    target = (out_dir / safe).resolve()
    if target.parent != out_dir.resolve() or not target.exists():
        raise HTTPException(status_code=404, detail="Long highlight video not found.")
    if download:
        return FileResponse(str(target), media_type="video/mp4", filename=safe)
    return FileResponse(str(target), media_type="video/mp4")


@router.post("/api/long-highlight/clear")
def api_long_highlight_clear():
    with _LONG_LOCK:
        if _LONG_STATE["status"] == "running":
            raise HTTPException(status_code=409, detail="Long highlight job is running.")
    if not _LONG_OUT_OVERRIDE:
        shutil.rmtree(_LONG_SESSION_ROOT / "clips", ignore_errors=True)
    if not _LONG_WORK_OVERRIDE:
        shutil.rmtree(_LONG_SESSION_ROOT / "work", ignore_errors=True)
    _set_long_state(status="idle", stage="Ready", progress=0.0, elapsed_sec=0.0, clips=[], error="", message="Cleared")
    return {"cleared": True}


def _run_long_worker(source: str | Path, uploaded_temp: Optional[Path], opts: LongHighlightOptions, emit: Any = None) -> None:
    out_dir, work_dir = _long_dirs()
    t0 = time.time()

    def _emit_snap() -> None:
        if emit is not None:
            with _LONG_LOCK:
                emit({"type": "status", "state": dict(_LONG_STATE)})

    def _on_status(pct: float, msg: str, stage: str) -> None:
        _set_long_state(progress=round(float(pct), 3), message=msg, stage=stage, elapsed_sec=round(time.time() - t0, 1))
        _emit_snap()

    try:
        if opts.watermark_channel_id:
            opts = replace(opts, watermark_path=youtube_web.snapshot_branding(opts.watermark_channel_id, work_dir))
        res = run_long_highlight_pipeline(source=source, output_dir=out_dir, work_dir=work_dir, options=opts, on_status=_on_status)
        mp4 = Path(res["output_mp4"])
        size_mb = round(mp4.stat().st_size / (1024 * 1024), 2) if mp4.exists() else 0.0
        entry: Dict[str, Any] = {
            "clip_id": res["clip_id"],
            "clip_type": "long_highlight",
            "title": res["title"],
            "filename": mp4.name,
            "duration": res["duration"],
            "resolution": res["resolution"],
            "size_mb": size_mb,
            "encoder": res["encoder"],
            "chapters": res["chapters"],
            "chapters_text": res["chapters_text"],
            "quality_review": res["quality_review"],
            "download_url": f"/api/long-highlight/clips/{mp4.name}?download=1",
            "preview_url": f"/api/long-highlight/clips/{mp4.name}",
        }
        if blob_enabled():
            uploaded = upload_clip_to_blob(mp4, prefix="long_highlights")
            if uploaded:
                entry["preview_url"] = uploaded.get("url") or entry["preview_url"]
                entry["download_url"] = uploaded.get("download_url") or entry["download_url"]
                entry["blob_url"] = uploaded.get("url") or ""
        try:
            ctx = make_context({"category": "highlight"})
            entry["youtube_review_id"] = youtube_web.library.retain(mp4, entry, ctx, opts.caption_language if opts.caption_language in ("en", "hi", "hinglish") else "en")
        except Exception:
            logger.warning("Could not create YouTube Studio draft for long highlight video.")

        _set_long_state(
            status="completed",
            stage="Completed",
            progress=1.0,
            elapsed_sec=round(time.time() - t0, 1),
            message=f"Generated 16:9 highlight video ({len(res['chapters'])} chapters).",
            clips=[entry],
            error="",
        )
        _emit_snap()
    except Exception as exc:
        if not isinstance(exc, YouTubeRetrievalError):
            logger.exception("Long highlight failed")
        _set_long_state(status="failed", stage="Failed", elapsed_sec=round(time.time() - t0, 1), message="Failed", error=str(exc))
        _emit_snap()
    finally:
        if uploaded_temp is not None:
            uploaded_temp.unlink(missing_ok=True)


@router.post("/api/long-highlight/generate")
async def api_long_highlight_generate(
    youtube_url: str = Form(""),
    local_path: str = Form(""),
    blob_url: str = Form(""),
    video_file: Optional[UploadFile] = File(None),
    segment_count: int = Form(4),
    segment_duration: float = Form(20.0),
    output_resolution: str = Form("1080p"),
    caption_language: str = Form("en"),
    caption_style: str = Form("gaming"),
    enable_captions: str = Form("true"),
    watermark_channel_id: str = Form(""),
    title: str = Form(""),
    low_resource: str = Form("false"),
    stream: str = Form("0"),
):
    with _LONG_LOCK:
        if _LONG_STATE["status"] == "running":
            raise HTTPException(status_code=409, detail="A long highlight job is already running.")

    wm_path = ""
    wm_cid = watermark_channel_id.strip()
    if wm_cid:
        candidate = logo_path(youtube_web.library.root, wm_cid)
        if not candidate.is_file():
            raise HTTPException(status_code=400, detail="Selected channel watermark was not found.")
        wm_path = str(candidate)

    try:
        opts = LongHighlightOptions(
            segment_count=int(segment_count),
            segment_duration=float(segment_duration),
            output_resolution=output_resolution.strip().lower(),
            caption_language=caption_language.strip().lower(),
            caption_style=caption_style.strip().lower(),
            enable_captions=enable_captions.strip().lower() in {"1", "true", "yes", "on"},
            watermark_path=wm_path,
            watermark_channel_id=wm_cid,
            title=title,
            low_resource=low_resource.strip().lower() in {"1", "true", "yes", "on"},
        ).validate()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    uploaded_temp: Optional[Path] = None
    source: str | Path
    if video_file is not None and video_file.filename:
        suffix = Path(video_file.filename).suffix.lower() or ".mp4"
        if suffix not in SUPPORTED_VIDEO_EXTS:
            raise HTTPException(status_code=400, detail=f"Unsupported video format '{suffix}'.")
        up_dir = _LONG_SESSION_ROOT / "uploads"
        up_dir.mkdir(parents=True, exist_ok=True)
        dest = up_dir / f"lh_{uuid.uuid4().hex[:8]}{suffix}"
        with dest.open("wb") as fh:
            shutil.copyfileobj(video_file.file, fh)
        source = dest
        uploaded_temp = dest
    elif blob_url.strip():
        dest = _LONG_SESSION_ROOT / "uploads" / f"lh_{uuid.uuid4().hex[:8]}.mp4"
        try:
            source = download_blob_to_file(blob_url.strip(), dest)
            uploaded_temp = dest
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except Exception:
            dest.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail="Cloud MP4 transfer did not complete.") from None
    elif local_path.strip():
        p = Path(local_path.strip().strip('"').strip("'")).expanduser()
        if not p.is_file():
            raise HTTPException(status_code=400, detail=f"Local video not found: {local_path}")
        source = p
    elif youtube_url.strip():
        try:
            source = validate_youtube_url(youtube_url.strip())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    else:
        raise HTTPException(status_code=400, detail="Provide a YouTube URL or upload/select a local video.")

    _set_long_state(status="running", stage="Preparing video", progress=0.02, started_at=time.time(), elapsed_sec=0.0, message="Starting 16:9 highlight compilation...", clips=[], error="")
    if stream.strip().lower() in {"1", "true", "yes"} and _LONG_STREAM_FN is not None:
        return StreamingResponse(
            _LONG_STREAM_FN(lambda emit: _run_long_worker(source, uploaded_temp, opts, emit=emit)),
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
    threading.Thread(target=_run_long_worker, args=(source, uploaded_temp, opts), daemon=True).start()
    return {"status": "started"}


# --- Phase 8: Optional Instagram Reels (Loopback-protected + explicit review) ---

class InstagramCredsIn(BaseModel):
    ig_user_id: str = Field(min_length=2, max_length=64)
    access_token: str = Field(min_length=8, max_length=512)


class InstagramPublishIn(BaseModel):
    video_url: str = Field(min_length=8, max_length=1024)
    caption: str = Field(max_length=2200)
    confirmed_rights: bool = False
    confirmed_professional: bool = False
    share_to_feed: bool = True


@ig_router.get("/status")
def api_instagram_status():
    return instagram_manager.status()


@ig_router.post("/connect")
def api_instagram_connect(body: InstagramCredsIn):
    try:
        return instagram_manager.save_credentials(body.ig_user_id, body.access_token)
    except StudioError as exc:
        raise HTTPException(exc.status, {"message": str(exc), "code": exc.code}) from None


@ig_router.post("/disconnect")
def api_instagram_disconnect():
    return instagram_manager.disconnect()


@ig_router.post("/publish")
def api_instagram_publish(body: InstagramPublishIn):
    try:
        return instagram_manager.publish_reel(
            video_url=body.video_url,
            caption=body.caption,
            confirmed_rights=body.confirmed_rights,
            confirmed_professional=body.confirmed_professional,
            share_to_feed=body.share_to_feed,
        )
    except StudioError as exc:
        raise HTTPException(exc.status, {"message": str(exc), "code": exc.code}) from None
