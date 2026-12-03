"""FastAPI local server bound to 127.0.0.1 with full option validation & ephemeral downloads."""
from __future__ import annotations

import atexit
import json
import logging
import math
import platform
import queue
import shutil
import sys
import tempfile
import threading
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .cloud_blob import (
    blob_enabled,
    cloud_streaming_enabled,
    download_blob_to_file,
    upload_clip_to_blob,
)

from .compare_analyze import SUPPORTED_COMPARE_CATEGORIES
from .compare_pipeline import CompareJobOptions, run_compare_pipeline
from .advanced_editing import PRESETS, AdvancedSettings
from .config import DEFAULT_WORK_ROOT, STATIC_DIR, JobOptions, SUPPORTED_VIDEO_EXTS
from .env_probe import probe_environment
from .ingest import JobCancelled, YouTubeRetrievalError, probe_local_video, probe_youtube_metadata, validate_youtube_url, youtube_runtime_status
from .meme_history import MemeHistoryStore
from .meme_providers import get_provider_statuses
from .pipeline import run_local_pipeline, run_url_or_local_pipeline
from . import youtube_web
from . import v2_web
from .youtube_review import make_context

logger = logging.getLogger("clipper.web")

_JOB_LOCK = threading.Lock()
_CANCEL_EVENT = threading.Event()
_SESSION_ROOT = Path(tempfile.mkdtemp(prefix="ai_viral_clipper_"))


def _cleanup_session_dir() -> None:
    shutil.rmtree(_SESSION_ROOT, ignore_errors=True)
    shutil.rmtree(DEFAULT_WORK_ROOT / "uploads", ignore_errors=True)


atexit.register(_cleanup_session_dir)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    try:
        yield
    finally:
        _cleanup_session_dir()


app = FastAPI(title="AI Viral Clipper", lifespan=_lifespan)
app.include_router(youtube_web.router)
app.include_router(v2_web.router)
app.include_router(v2_web.ig_router)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

_JOB_STATE: Dict[str, Any] = {
    "status": "idle",
    "stage": "Ready",
    "progress": 0.0,
    "message": "Ready (temporary session: download clips before closing)",
    "started_at": None,
    "elapsed_sec": 0.0,
    "completed_clips": 0,
    "requested_clips": 0,
    "selection_note": "",
    "clips": [],
    "error": "",
}
_TEST_CONFIG: Dict[str, Any] = {
    "low_resource": False,
    "output_dir_override": None,
    "work_dir_override": None,
    "compare_output_dir_override": None,
    "compare_work_dir_override": None,
}

_COMPARE_LOCK = threading.Lock()
_COMPARE_CANCEL = threading.Event()
_COMPARE_STATE: Dict[str, Any] = {
    "status": "idle",
    "stage": "Ready",
    "progress": 0.0,
    "message": "Ready to compare two gameplay videos",
    "started_at": None,
    "elapsed_sec": 0.0,
    "completed_clips": 0,
    "requested_clips": 0,
    "selection_note": "",
    "clips": [],
    "error": "",
}


def _active_dirs() -> tuple[Path, Path]:
    out_dir = Path(_TEST_CONFIG["output_dir_override"]) if _TEST_CONFIG["output_dir_override"] else (_SESSION_ROOT / "clips")
    work_dir = Path(_TEST_CONFIG["work_dir_override"]) if _TEST_CONFIG["work_dir_override"] else (_SESSION_ROOT / "work")
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    return out_dir, work_dir


def _wipe_ephemeral_job_files() -> None:
    if not _TEST_CONFIG["output_dir_override"]:
        shutil.rmtree(_SESSION_ROOT / "clips", ignore_errors=True)
    if not _TEST_CONFIG["work_dir_override"]:
        shutil.rmtree(_SESSION_ROOT / "work", ignore_errors=True)


def _set_state(**kwargs: Any) -> None:
    with _JOB_LOCK:
        _JOB_STATE.update(kwargs)


def _prepare_youtube_review(clip_ui, rendered, mp4, language, *, labels=None, comparison=False):
    try:
        context = make_context(rendered, labels, comparison=comparison)
        clip_ui["youtube_review_id"] = youtube_web.library.retain(
            mp4, clip_ui, context, language if language in ("en", "hi", "hinglish") else "en",
        )
    except Exception:
        # Publishing storage is independent of rendering and the existing download endpoints.
        logger.warning("Could not prepare a YouTube Studio draft for a generated MP4.")


def _compute_session_stats(clips: List[Dict[str, Any]]) -> Dict[str, Any]:
    total_dur = round(sum(float(c.get("duration") or 0.0) for c in clips), 2)
    total_mb = round(sum(float(c.get("size_mb") or 0.0) for c in clips), 2)
    return {
        "total_clips": len(clips),
        "total_duration_sec": total_dur,
        "total_size_mb": total_mb,
    }


@app.get("/")
@app.get("/compare")
@app.get("/overview")
@app.get("/trends")
@app.get("/planner")
@app.get("/analytics")
@app.get("/clips")
@app.get("/settings")
@app.get("/youtube")
def index(request: Request):
    if request.url.path == "/" and ("code" in request.query_params or "error" in request.query_params):
        return youtube_web.oauth_callback(request)
    idx = STATIC_DIR / "index.html"
    if not idx.exists():
        raise HTTPException(status_code=404, detail="UI not found")
    return FileResponse(str(idx))


@app.get("/api/system")
def get_system_info():
    """Return real detected hardware, FFmpeg, Whisper engine, and cloud runtime status."""
    env = probe_environment()
    os_label = (
        f"macOS {env.macos_version}".strip()
        if env.os_name == "Darwin"
        else f"{env.os_name} {platform.release()}".strip()
    )
    streaming = cloud_streaming_enabled()
    blob_on = blob_enabled()
    storage_mode = (
        "Vercel Blob + ephemeral /tmp"
        if blob_on
        else ("Ephemeral cloud /tmp (streamed)" if streaming else "Ephemeral session (auto-cleaned on close)")
    )
    return {
        "os": os_label,
        "arch": env.arch,
        "ram_gb": env.ram_gb,
        "free_disk_gb": env.free_disk_gb,
        "encoder": env.selected_encoder or "libx264",
        "videotoolbox": env.videotoolbox_available,
        "whisper_backend": "MLX Whisper (Metal)" if env.mlx_whisper_available else "faster-whisper (CPU INT8)",
        "supported_formats": sorted(SUPPORTED_VIDEO_EXTS),
        "storage_mode": storage_mode,
        "low_resource": bool(_TEST_CONFIG["low_resource"]),
        "cloud_streaming": streaming,
        "blob_enabled": blob_on,
        "youtube_runtime": youtube_runtime_status(),
    }


@app.get("/api/memes/status")
def get_meme_status():
    """Return real meme provider availability, licensing notes, and internal usage/attribution history."""
    history = MemeHistoryStore()
    return {
        "providers": get_provider_statuses(),
        "attributions": history.recent_attributions(limit=25),
    }


@app.get("/api/status")
def get_status():
    with _JOB_LOCK:
        st = dict(_JOB_STATE)
        if st["status"] == "running" and st.get("started_at"):
            st["elapsed_sec"] = round(time.time() - float(st["started_at"]), 1)
        st["session_stats"] = _compute_session_stats(st.get("clips") or [])
        return JSONResponse(st)


@app.get("/api/clips/{filename}")
def download_clip(filename: str, download: int = Query(0)):
    """Stream or download a generated MP4 clip directly from http://127.0.0.1:8765."""
    safe_name = Path(filename).name
    if safe_name != filename or not safe_name.endswith(".mp4"):
        raise HTTPException(status_code=400, detail="Invalid clip filename")
    out_dir, _ = _active_dirs()
    clip_path = (out_dir / safe_name).resolve()
    if clip_path.parent != out_dir.resolve() or not clip_path.exists():
        raise HTTPException(status_code=404, detail="Clip not found or already cleared")
    if download:
        return FileResponse(str(clip_path), media_type="video/mp4", filename=safe_name)
    return FileResponse(str(clip_path), media_type="video/mp4")


@app.post("/api/pick-file")
def pick_local_file():
    """Open native macOS Finder file dialog to pick a local video without copying gigabytes."""
    if sys.platform != "darwin":
        raise HTTPException(
            status_code=400,
            detail="Native Finder picker is only available locally on macOS. Use YouTube URL or Upload Video.",
        )
    import subprocess

    script = (
        'POSIX path of (choose file with prompt "Select gameplay or livestream video" '
        'of type {"public.movie", "public.mpeg-4", "com.apple.quicktime-movie", "org.matroska.mkv"})'
    )
    try:
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=120)
        if res.returncode != 0:
            return {"path": "", "cancelled": True}
        return {"path": res.stdout.strip(), "cancelled": False}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"File picker unavailable: {exc}") from exc


def _attach_blob_urls(clip_ui: Dict[str, Any], mp4: Path, prefix: str) -> None:
    uploaded = upload_clip_to_blob(mp4, prefix=prefix)
    if uploaded:
        if uploaded.get("url"):
            clip_ui["preview_url"] = uploaded["url"]
            clip_ui["blob_url"] = uploaded["url"]
        if uploaded.get("download_url"):
            clip_ui["download_url"] = uploaded["download_url"]


def _stream_worker_events(start_worker: Callable[[Callable[[Dict[str, Any]], None]], None]) -> Iterator[bytes]:
    q: queue.Queue[Optional[Dict[str, Any]]] = queue.Queue()

    def _emit(payload: Dict[str, Any]) -> None:
        q.put(payload)

    def _runner() -> None:
        try:
            start_worker(_emit)
        finally:
            q.put(None)

    threading.Thread(target=_runner, daemon=True).start()
    while True:
        try:
            item = q.get(timeout=4.0)
        except queue.Empty:
            yield (json.dumps({"type": "heartbeat"}) + "\n").encode("utf-8")
            continue
        if item is None:
            break
        yield (json.dumps(item) + "\n").encode("utf-8")


v2_web._LONG_STREAM_FN = _stream_worker_events


def _run_job_worker(
    source_path: Optional[Path],
    youtube_url: str,
    uploaded_temp: Optional[Path],
    opts: JobOptions,
    emit: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> None:
    out_dir, work_dir = _active_dirs()
    t0 = time.time()

    def _emit_snapshot() -> None:
        if emit is None:
            return
        with _JOB_LOCK:
            snap = dict(_JOB_STATE)
            snap["session_stats"] = _compute_session_stats(snap.get("clips") or [])
        emit({"type": "status", "state": snap})

    def _on_status(
        pct: float,
        msg: str,
        stage: str = "",
        completed_clips: int = 0,
        requested_clips: Optional[int] = None,
    ) -> None:
        _set_state(
            progress=round(float(pct), 3),
            message=msg,
            stage=stage or _JOB_STATE.get("stage", "Processing"),
            completed_clips=completed_clips,
            requested_clips=requested_clips if requested_clips is not None else (_JOB_STATE.get("requested_clips") or 0),
            elapsed_sec=round(time.time() - t0, 1),
        )
        _emit_snapshot()

    try:
        if opts.watermark_channel_id:
            opts = replace(opts, watermark_path=youtube_web.snapshot_branding(opts.watermark_channel_id, work_dir))
        if youtube_url:
            result = run_url_or_local_pipeline(
                source=youtube_url,
                output_dir=out_dir,
                work_dir=work_dir,
                low_resource=bool(_TEST_CONFIG["low_resource"]),
                options=opts,
                on_status=_on_status,
                cancel_event=_CANCEL_EVENT,
            )
        else:
            assert source_path is not None
            result = run_local_pipeline(
                video_path=source_path,
                output_dir=out_dir,
                work_dir=work_dir,
                low_resource=bool(_TEST_CONFIG["low_resource"]),
                options=opts,
                on_status=_on_status,
                cancel_event=_CANCEL_EVENT,
            )

        if not _TEST_CONFIG["work_dir_override"]:
            shutil.rmtree(work_dir / "cache", ignore_errors=True)

        clips_ui: List[Dict[str, Any]] = []
        for c in result["clips"]:
            mp4 = Path(c["output_mp4"])
            size_mb = round(mp4.stat().st_size / (1024 * 1024), 2) if mp4.exists() else 0.0
            clip_entry = {
                "clip_id": c["clip_id"],
                "title": c.get("title") or c["clip_id"],
                "filename": mp4.name,
                "duration": c["duration"],
                "resolution": c.get("resolution", "1080x1920"),
                "size_mb": size_mb,
                "quality_review": c.get("quality_review"),
                "category": c.get("category", "highlight"),
                "score": c.get("score", 0),
                "encoder": c.get("encoder", ""),
                "layout": c.get("layout", ""),
                "memes_count": c.get("memes_count", 0),
                "meme_providers": c.get("meme_providers", []),
                "download_url": f"/api/clips/{mp4.name}?download=1",
                "preview_url": f"/api/clips/{mp4.name}",
            }
            _attach_blob_urls(clip_entry, mp4, prefix="clips")
            clips_ui.append(clip_entry)
            _prepare_youtube_review(clips_ui[-1], c, mp4, opts.caption_language)

        _set_state(
            status="completed",
            stage="Completed",
            progress=1.0,
            elapsed_sec=round(time.time() - t0, 1),
            completed_clips=len(clips_ui),
            requested_clips=opts.clip_count if opts.clip_count is not None else len(clips_ui),
            selection_note=result.get("selection_note", ""),
            message=f"Generated {len(clips_ui)} clip(s). Download before closing the app.",
            clips=clips_ui,
            error="",
        )
        _emit_snapshot()
    except JobCancelled:
        _wipe_ephemeral_job_files()
        _set_state(
            status="idle",
            stage="Cancelled",
            progress=0.0,
            elapsed_sec=0.0,
            completed_clips=0,
            requested_clips=0,
            selection_note="",
            message="Cancelled & temporary files cleared",
            clips=[],
            error="",
        )
        _emit_snapshot()
    except Exception as exc:
        if not isinstance(exc, YouTubeRetrievalError):
            logger.exception("Job failed")
        _set_state(
            status="failed",
            stage="Failed",
            elapsed_sec=round(time.time() - t0, 1),
            message="Processing failed",
            error=str(exc),
        )
        _emit_snapshot()
    finally:
        if uploaded_temp is not None:
            uploaded_temp.unlink(missing_ok=True)


@app.post("/api/cancel")
def cancel_job():
    _CANCEL_EVENT.set()
    _set_state(message="Cancelling current job...")
    return {"cancelling": True}


@app.post("/api/clear")
def clear_session_clips():
    with _JOB_LOCK:
        if _JOB_STATE["status"] == "running":
            raise HTTPException(status_code=409, detail="Cannot clear while a job is running.")
    _wipe_ephemeral_job_files()
    _set_state(
        status="idle",
        stage="Ready",
        progress=0.0,
        elapsed_sec=0.0,
        completed_clips=0,
        requested_clips=0,
        selection_note="",
        message="Temporary clips cleared from storage",
        clips=[],
        error="",
    )
    return {"cleared": True}


def _parse_bool(val: str) -> bool:
    return str(val).strip().lower() in ("1", "true", "yes", "on")


@app.get("/api/editing/presets")
def editing_presets():
    return {"presets": {key: asdict(preset) for key, preset in PRESETS.items()}}


@app.post("/api/generate")
async def generate_clips(
    youtube_url: str = Form(""),
    local_path: str = Form(""),
    blob_url: str = Form(""),
    video_file: Optional[UploadFile] = File(None),
    clip_count: str = Form("5"),
    clip_duration: str = Form("40"),
    automatic_duration: str = Form("false"),
    caption_language: str = Form("auto"),
    caption_style: str = Form("gaming"),
    editing_style: str = Form("auto"),
    clipping_mode: str = Form("smart_auto"),
    output_resolution: str = Form("1080p"),
    advanced_editing_enabled: str = Form("false"),
    advanced_settings: str = Form("{}"),
    processing_mode: str = Form("local"),
    enable_captions: str = Form("true"),
    enable_memes: str = Form("true"),
    enable_zooms: str = Form("true"),
    enable_sound_effects: str = Form("true"),
    meme_source: str = Form("auto"),
    meme_intensity: str = Form("medium"),
    meme_format: str = Form("auto"),
    meme_style: str = Form("auto"),
    stream: str = Form("0"),
    watermark_channel_id: str = Form(""),
):
    with _JOB_LOCK:
        if _JOB_STATE["status"] == "running":
            raise HTTPException(status_code=409, detail="A clipping job is already running.")

    # Parse & validate options strictly on backend (single resolved source of truth)
    raw_count = clip_count.strip().lower()
    if raw_count == "auto":
        parsed_count: Optional[int] = None
    else:
        try:
            parsed_count = int(raw_count)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Clip quantity must be 'auto' or an integer between 1 and 30.") from exc

    auto_dur = _parse_bool(automatic_duration)
    if auto_dur:
        parsed_dur = 40.0
    else:
        try:
            parsed_dur = float(clip_duration)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Clip duration must be a number between 15 and 90 seconds.") from exc
        if not math.isfinite(parsed_dur):
            raise HTTPException(status_code=400, detail="Clip duration must be a finite number between 15 and 90 seconds.")

    try:
        opts = JobOptions(
            clip_count=parsed_count,
            watermark_channel_id=watermark_channel_id.strip(),
            clip_duration=parsed_dur,
            automatic_duration=auto_dur,
            caption_language=caption_language.strip().lower(),
            caption_style=caption_style.strip().lower(),
            editing_style=editing_style.strip().lower(),
            clipping_mode=clipping_mode.strip().lower(),
            output_resolution=output_resolution.strip().lower(),
            advanced_editing_enabled=_parse_bool(advanced_editing_enabled),
            advanced=AdvancedSettings.from_form(advanced_settings, _parse_bool(advanced_editing_enabled)),
            processing_mode=processing_mode.strip().lower(),
            enable_captions=_parse_bool(enable_captions),
            enable_memes=_parse_bool(enable_memes),
            enable_zooms=_parse_bool(enable_zooms),
            enable_sound_effects=_parse_bool(enable_sound_effects),
            meme_source=meme_source.strip().lower(),
            meme_intensity=meme_intensity.strip().lower(),
            meme_format=meme_format.strip().lower(),
            meme_style=meme_style.strip().lower(),
        ).validate()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    url_clean = youtube_url.strip()
    path_clean = local_path.strip().strip('"').strip("'")
    blob_clean = blob_url.strip()
    chosen_file: Optional[Path] = None
    uploaded_temp: Optional[Path] = None

    if video_file is not None and video_file.filename:
        suffix = Path(video_file.filename).suffix.lower() or ".mp4"
        if suffix not in SUPPORTED_VIDEO_EXTS:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported video format '{suffix}'. Supported: {sorted(SUPPORTED_VIDEO_EXTS)}",
            )
        uploads_dir = _SESSION_ROOT / "create_uploads"
        uploads_dir.mkdir(parents=True, exist_ok=True)
        dest = uploads_dir / f"upload_{uuid.uuid4().hex[:8]}{suffix}"
        with dest.open("wb") as f:
            shutil.copyfileobj(video_file.file, f)
        chosen_file = dest
        uploaded_temp = dest
    elif blob_clean:
        uploads_dir = _SESSION_ROOT / "create_uploads"
        dest = uploads_dir / f"blob_{uuid.uuid4().hex[:8]}.mp4"
        try:
            chosen_file = download_blob_to_file(blob_clean, dest)
            uploaded_temp = dest
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except Exception:
            dest.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail="Cloud MP4 transfer did not complete.") from None
    elif path_clean:
        p = Path(path_clean).expanduser()
        if not p.exists() or not p.is_file():
            raise HTTPException(status_code=400, detail=f"Local video not found: {path_clean}")
        chosen_file = p
    elif url_clean:
        try:
            url_clean = validate_youtube_url(url_clean)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    else:
        raise HTTPException(status_code=400, detail="Paste a YouTube URL or upload/select a local video.")

    _wipe_ephemeral_job_files()
    _CANCEL_EVENT.clear()
    _set_state(
        status="running",
        stage="Preparing video",
        progress=0.01,
        started_at=time.time(),
        elapsed_sec=0.0,
        completed_clips=0,
        requested_clips=opts.clip_count or 0,
        selection_note="",
        message="Starting video processing...",
        clips=[],
        error="",
    )

    if _parse_bool(stream):
        return StreamingResponse(
            _stream_worker_events(lambda emit: _run_job_worker(chosen_file, url_clean, uploaded_temp, opts, emit=emit)),
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    t = threading.Thread(target=_run_job_worker, args=(chosen_file, url_clean, uploaded_temp, opts), daemon=True)
    t.start()
    return {
        "status": "started",
        "effective_settings": {
            "clip_count": opts.clip_count if opts.clip_count is not None else "auto",
            "clip_duration": None if opts.automatic_duration else opts.clip_duration,
            "automatic_duration": opts.automatic_duration,
            "output_resolution": opts.output_resolution,
            "advanced_editing_enabled": opts.advanced_editing_enabled,
            "processing_mode": opts.processing_mode,
            "clipping_mode": opts.clipping_mode,
            "editing_preset": opts.advanced.preset if opts.advanced_editing_enabled else None,
        },
        "options": {key: value for key, value in asdict(opts).items() if key != "watermark_path"},
    }


def serve(host: str = "127.0.0.1", port: int = 8765) -> None:
    """Launch the local web UI bound strictly to 127.0.0.1."""
    if host != "127.0.0.1":
        raise ValueError("Server must bind strictly to 127.0.0.1")
    try:
        uvicorn.run(app, host=host, port=port, log_level="info", access_log=False, proxy_headers=False)
    finally:
        _cleanup_session_dir()


# --- Independent Compare API Routes (/api/compare/*) ---

def _compare_dirs() -> tuple[Path, Path]:
    out_dir = (
        Path(_TEST_CONFIG["compare_output_dir_override"])
        if _TEST_CONFIG["compare_output_dir_override"]
        else (_SESSION_ROOT / "compare_clips")
    )
    work_dir = (
        Path(_TEST_CONFIG["compare_work_dir_override"])
        if _TEST_CONFIG["compare_work_dir_override"]
        else (_SESSION_ROOT / "compare_work")
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    return out_dir, work_dir


def _wipe_compare_ephemeral() -> None:
    if not _TEST_CONFIG["compare_output_dir_override"]:
        shutil.rmtree(_SESSION_ROOT / "compare_clips", ignore_errors=True)
    if not _TEST_CONFIG["compare_work_dir_override"]:
        shutil.rmtree(_SESSION_ROOT / "compare_work", ignore_errors=True)


def _set_compare_state(**kwargs: Any) -> None:
    with _COMPARE_LOCK:
        _COMPARE_STATE.update(kwargs)


@app.get("/api/compare/categories")
def compare_categories():
    return {"categories": SUPPORTED_COMPARE_CATEGORIES}


@app.get("/api/compare/status")
def compare_status():
    with _COMPARE_LOCK:
        st = dict(_COMPARE_STATE)
        if st["status"] == "running" and st.get("started_at"):
            st["elapsed_sec"] = round(time.time() - float(st["started_at"]), 1)
        st["session_stats"] = _compute_session_stats(st.get("clips") or [])
        return JSONResponse(st)


@app.post("/api/compare/probe")
def compare_probe_source(
    youtube_url: str = Form(""),
    local_path: str = Form(""),
):
    yt = youtube_url.strip()
    lp = local_path.strip().strip('"').strip("'")
    if lp:
        try:
            info = probe_local_video(lp)
            return {
                "source_type": "local",
                "title": info.title,
                "duration": info.duration,
                "resolution": f"{info.width}x{info.height}",
                "fps": info.fps,
                "has_audio": info.has_audio,
                "status": "Ready (local video)",
                "preview_url": f"/api/compare/source-preview?path={lp}",
            }
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if yt:
        try:
            clean_yt = validate_youtube_url(yt)
            meta = probe_youtube_metadata(clean_yt)
            dur = float(meta.get("duration") or 0.0)
            w = int(meta.get("width") or 0)
            h = int(meta.get("height") or 0)
            return {
                "source_type": "youtube",
                "title": str(meta.get("title") or "YouTube Video"),
                "duration": round(dur, 1),
                "resolution": f"{w}x{h}" if w and h else "Remote stream",
                "fps": float(meta.get("fps") or 30),
                "has_audio": True,
                "status": "Ready (YouTube verified)",
                "preview_url": "",
            }
        except YouTubeRetrievalError as exc:
            return JSONResponse({"detail": str(exc), "code": exc.code}, status_code=400)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    raise HTTPException(status_code=400, detail="Provide a YouTube URL or local file path.")


@app.get("/api/compare/source-preview")
def compare_source_preview(path: str = Query(...)):
    p = Path(path).expanduser().resolve()
    if not p.exists() or not p.is_file() or p.suffix.lower() not in SUPPORTED_VIDEO_EXTS:
        raise HTTPException(status_code=404, detail="Preview video not found")
    return FileResponse(str(p), media_type="video/mp4")


@app.get("/api/compare/clips/{filename}")
def download_compare_clip(filename: str, download: int = Query(0)):
    safe_name = Path(filename).name
    if safe_name != filename or not safe_name.endswith(".mp4"):
        raise HTTPException(status_code=400, detail="Invalid clip filename")
    out_dir, _ = _compare_dirs()
    clip_path = (out_dir / safe_name).resolve()
    if clip_path.parent != out_dir.resolve() or not clip_path.exists():
        raise HTTPException(status_code=404, detail="Comparison clip not found or cleared")
    if download:
        return FileResponse(str(clip_path), media_type="video/mp4", filename=safe_name)
    return FileResponse(str(clip_path), media_type="video/mp4")


@app.post("/api/compare/cancel")
def cancel_compare_job():
    _COMPARE_CANCEL.set()
    _set_compare_state(message="Cancelling comparison job...")
    return {"cancelling": True}


@app.post("/api/compare/clear")
def clear_compare_clips():
    with _COMPARE_LOCK:
        if _COMPARE_STATE["status"] == "running":
            raise HTTPException(status_code=409, detail="Cannot clear while a comparison job is running.")
    _wipe_compare_ephemeral()
    _set_compare_state(
        status="idle",
        stage="Ready",
        progress=0.0,
        elapsed_sec=0.0,
        completed_clips=0,
        requested_clips=0,
        selection_note="",
        message="Comparison clips cleared from temporary storage",
        clips=[],
        error="",
    )
    return {"cleared": True}


def _run_compare_worker(
    src_a: str | Path,
    src_b: str | Path,
    temps_to_clean: List[Path],
    opts: CompareJobOptions,
    emit: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> None:
    out_dir, work_dir = _compare_dirs()
    t0 = time.time()

    def _emit_snapshot() -> None:
        if emit is None:
            return
        with _COMPARE_LOCK:
            snap = dict(_COMPARE_STATE)
        emit({"type": "status", "state": snap})

    def _on_status(
        pct: float,
        msg: str,
        stage: str = "",
        completed_clips: int = 0,
        requested_clips: Optional[int] = None,
    ) -> None:
        _set_compare_state(
            progress=round(float(pct), 3),
            message=msg,
            stage=stage or _COMPARE_STATE.get("stage", "Preparing Video A"),
            completed_clips=completed_clips,
            requested_clips=requested_clips if requested_clips is not None else (_COMPARE_STATE.get("requested_clips") or 0),
            elapsed_sec=round(time.time() - t0, 1),
        )
        _emit_snapshot()

    try:
        if opts.watermark_channel_id:
            opts = replace(opts, watermark_path=youtube_web.snapshot_branding(opts.watermark_channel_id, work_dir))
        res = run_compare_pipeline(
            source_a=src_a,
            source_b=src_b,
            output_dir=out_dir,
            work_dir=work_dir,
            options=opts,
            on_status=_on_status,
            cancel_event=_COMPARE_CANCEL,
        )
        if not _TEST_CONFIG["compare_work_dir_override"]:
            shutil.rmtree(work_dir / "cache", ignore_errors=True)

        clips_ui: List[Dict[str, Any]] = []
        for c in res.get("clips", []):
            mp4 = Path(c["output_mp4"])
            size_mb = round(mp4.stat().st_size / (1024 * 1024), 2) if mp4.exists() else 0.0
            clip_entry = {
                "clip_id": c["clip_id"],
                "clip_type": "comparison",
                "title": c.get("title") or mp4.stem,
                "filename": mp4.name,
                "duration": c["duration"],
                "resolution": c.get("resolution", "1080x1920"),
                "size_mb": size_mb,
                "quality_review": c.get("quality_review"),
                "category": c.get("category", "auto"),
                "score": c.get("score", 0),
                "layout": c.get("layout", opts.layout),
                "sync_delta_sec": c.get("sync_delta_sec", 0.0),
                "download_url": f"/api/compare/clips/{mp4.name}?download=1",
                "preview_url": f"/api/compare/clips/{mp4.name}",
            }
            _attach_blob_urls(clip_entry, mp4, prefix="compare_clips")
            clips_ui.append(clip_entry)
            _prepare_youtube_review(clips_ui[-1], c, mp4, opts.caption_language,
                                    labels=(opts.game_a, opts.game_b), comparison=True)

        _set_compare_state(
            status="completed",
            stage="Completed",
            progress=1.0,
            elapsed_sec=round(time.time() - t0, 1),
            completed_clips=len(clips_ui),
            requested_clips=opts.clip_count if opts.clip_count is not None else len(clips_ui),
            selection_note=res.get("selection_note", ""),
            message=f"Generated {len(clips_ui)} comparison MP4(s)." if clips_ui else (res.get("selection_note") or "No comparable moments found."),
            clips=clips_ui,
            error="",
        )
        _emit_snapshot()
    except JobCancelled:
        _wipe_compare_ephemeral()
        _set_compare_state(
            status="idle",
            stage="Cancelled",
            progress=0.0,
            elapsed_sec=0.0,
            completed_clips=0,
            requested_clips=0,
            selection_note="",
            message="Comparison job cancelled",
            clips=[],
            error="",
        )
        _emit_snapshot()
    except Exception as exc:
        if not isinstance(exc, YouTubeRetrievalError):
            logger.exception("Compare job failed")
        _set_compare_state(
            status="failed",
            stage="Failed",
            elapsed_sec=round(time.time() - t0, 1),
            message="Comparison failed",
            error=str(exc),
        )
        _emit_snapshot()
    finally:
        for tp in temps_to_clean:
            tp.unlink(missing_ok=True)


def _resolve_compare_source(
    yt_url: str,
    local_path: str,
    upload: Optional[UploadFile],
    tag: str,
    uploads_dir: Path,
    temps: List[Path],
    blob_url: str = "",
) -> str | Path:
    if upload is not None and upload.filename:
        suffix = Path(upload.filename).suffix.lower() or ".mp4"
        if suffix not in SUPPORTED_VIDEO_EXTS:
            raise HTTPException(status_code=400, detail=f"Video {tag}: unsupported format '{suffix}'.")
        uploads_dir.mkdir(parents=True, exist_ok=True)
        dest = uploads_dir / f"cmp_{tag}_{uuid.uuid4().hex[:8]}{suffix}"
        with dest.open("wb") as f:
            shutil.copyfileobj(upload.file, f)
        temps.append(dest)
        return dest
    bu = blob_url.strip()
    if bu:
        dest = uploads_dir / f"cmp_{tag}_{uuid.uuid4().hex[:8]}.mp4"
        try:
            download_blob_to_file(bu, dest)
            temps.append(dest)
            return dest
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Video {tag}: {exc}") from None
        except Exception:
            dest.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail=f"Video {tag}: cloud MP4 transfer did not complete.") from None
    lp = local_path.strip().strip('"').strip("'")
    if lp:
        p = Path(lp).expanduser()
        if not p.exists() or not p.is_file():
            raise HTTPException(status_code=400, detail=f"Video {tag} file not found: {lp}")
        return p
    yt = yt_url.strip()
    if yt:
        try:
            return validate_youtube_url(yt)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Video {tag}: {exc}") from exc
    raise HTTPException(status_code=400, detail=f"Video {tag} is missing. Provide a YouTube URL or upload a local video.")


@app.post("/api/compare/generate")
async def generate_compare_clips(
    youtube_url_a: str = Form(""),
    local_path_a: str = Form(""),
    blob_url_a: str = Form(""),
    video_file_a: Optional[UploadFile] = File(None),
    game_a: str = Form("GTA V"),
    youtube_url_b: str = Form(""),
    local_path_b: str = Form(""),
    blob_url_b: str = Form(""),
    video_file_b: Optional[UploadFile] = File(None),
    game_b: str = Form("GTA VI"),
    clip_count: str = Form("5"),
    clip_duration: str = Form("40"),
    automatic_duration: str = Form("false"),
    category: str = Form("auto"),
    layout: str = Form("top_bottom"),
    caption_language: str = Form("hinglish"),
    caption_style: str = Form("gaming"),
    audio_mode: str = Form("auto"),
    output_resolution: str = Form("1080p"),
    advanced_editing_enabled: str = Form("false"),
    advanced_settings: str = Form("{}"),
    processing_mode: str = Form("local"),
    enable_captions: str = Form("true"),
    enable_memes: str = Form("true"),
    enable_zooms: str = Form("true"),
    enable_sound_effects: str = Form("true"),
    enable_compare_effects: str = Form("true"),
    meme_source: str = Form("auto"),
    meme_intensity: str = Form("low"),
    low_resource: str = Form("false"),
    stream: str = Form("0"),
    watermark_channel_id: str = Form(""),
):
    with _COMPARE_LOCK:
        if _COMPARE_STATE["status"] == "running":
            raise HTTPException(status_code=409, detail="A comparison job is already running.")

    raw_count = clip_count.strip().lower()
    if raw_count == "auto":
        parsed_count: Optional[int] = None
    else:
        try:
            parsed_count = int(raw_count)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Comparison clip quantity must be 'auto' or an integer 1..30.") from exc

    auto_dur = _parse_bool(automatic_duration)
    if auto_dur:
        parsed_dur = 40.0
    else:
        try:
            parsed_dur = float(clip_duration)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Clip duration must be a number between 15 and 90 seconds.") from exc
        if not math.isfinite(parsed_dur):
            raise HTTPException(status_code=400, detail="Clip duration must be finite.")

    try:
        opts = CompareJobOptions(
            clip_count=parsed_count,
            watermark_channel_id=watermark_channel_id.strip(),
            clip_duration=parsed_dur,
            automatic_duration=auto_dur,
            category=category.strip().lower(),
            layout=layout.strip().lower(),
            caption_language=caption_language.strip().lower(),
            caption_style=caption_style.strip().lower(),
            audio_mode=audio_mode.strip().lower(),
            output_resolution=output_resolution.strip().lower(),
            advanced_editing_enabled=_parse_bool(advanced_editing_enabled),
            advanced=AdvancedSettings.from_form(advanced_settings, _parse_bool(advanced_editing_enabled)),
            processing_mode=processing_mode.strip().lower(),
            low_resource=bool(_TEST_CONFIG["low_resource"]) or _parse_bool(low_resource),
            game_a=game_a,
            game_b=game_b,
            enable_captions=_parse_bool(enable_captions),
            enable_memes=_parse_bool(enable_memes),
            enable_zooms=_parse_bool(enable_zooms),
            enable_sound_effects=_parse_bool(enable_sound_effects),
            enable_compare_effects=_parse_bool(enable_compare_effects),
            meme_source=meme_source.strip().lower(),
            meme_intensity=meme_intensity.strip().lower(),
        ).validate()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    uploads_dir = _SESSION_ROOT / "compare_uploads"
    temps: List[Path] = []
    try:
        src_a = _resolve_compare_source(youtube_url_a, local_path_a, video_file_a, "A", uploads_dir, temps, blob_url=blob_url_a)
        src_b = _resolve_compare_source(youtube_url_b, local_path_b, video_file_b, "B", uploads_dir, temps, blob_url=blob_url_b)
    except (HTTPException, OSError):
        for temp in temps:
            temp.unlink(missing_ok=True)
        raise

    _wipe_compare_ephemeral()
    _COMPARE_CANCEL.clear()
    _set_compare_state(
        status="running",
        stage="Preparing Video A",
        progress=0.01,
        started_at=time.time(),
        elapsed_sec=0.0,
        completed_clips=0,
        requested_clips=opts.clip_count or 0,
        selection_note="",
        message="Starting dual-video comparison...",
        clips=[],
        error="",
    )
    if _parse_bool(stream):
        return StreamingResponse(
            _stream_worker_events(lambda emit: _run_compare_worker(src_a, src_b, temps, opts, emit=emit)),
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
    t = threading.Thread(target=_run_compare_worker, args=(src_a, src_b, temps, opts), daemon=True)
    t.start()
    return {
        "status": "started",
        "effective_settings": {
            "clip_count": opts.clip_count if opts.clip_count is not None else "auto",
            "clip_duration": None if opts.automatic_duration else opts.clip_duration,
            "automatic_duration": opts.automatic_duration,
            "category": opts.category,
            "layout": opts.layout,
            "output_resolution": opts.output_resolution,
            "advanced_editing_enabled": opts.advanced_editing_enabled,
            "processing_mode": opts.processing_mode,
            "editing_preset": opts.advanced.preset if opts.advanced_editing_enabled else None,
        },
    }
