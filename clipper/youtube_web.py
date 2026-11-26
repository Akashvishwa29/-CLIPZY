"""Loopback-only FastAPI routes for the YouTube Studio integration."""
from __future__ import annotations

import hashlib
import os
import secrets
import threading
import time
import re
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from pydantic import BaseModel, Field
from fastapi.responses import FileResponse, RedirectResponse

from .config import DEFAULT_WORK_ROOT
from .youtube_auth import StudioError, YouTubeAuth
from .youtube_review import CATEGORIES, Language, PublishReview, ReviewMetadata, StudioLibrary, local_metadata
from .youtube_upload import UploadEngine

COOKIE = "clipzy_youtube_oauth"
CONFIG = Path(os.environ.get("CLIPZY_YOUTUBE_CREDENTIALS", DEFAULT_WORK_ROOT / "youtube-credentials.json"))
auth = YouTubeAuth(CONFIG)
library = StudioLibrary(DEFAULT_WORK_ROOT / "youtube-studio")
uploads = UploadEngine(library, auth)
approvals = {}
approval_lock = threading.Lock()


class UploadApproval(BaseModel):
    review: PublishReview
    confirmation: str = Field(min_length=20, max_length=80)


def _approval_digest(clip_id, digest, review):
    return hashlib.sha256(f"{clip_id}:{digest}:{review.model_dump_json()}".encode()).hexdigest()


def loopback_origin(request: Request):
    host = request.headers.get("host", "")
    if not re.fullmatch(r"127\.0\.0\.1(?::[0-9]{1,5})?", host):
        raise HTTPException(403, "Open YouTube Studio through 127.0.0.1.")
    return "http://" + host


def require_studio_origin(request: Request):
    origin = loopback_origin(request)
    if request.method != "GET" and request.headers.get("origin") != origin:
        raise HTTPException(403, "YouTube Studio requires a same-origin request.")
    if request.headers.get("sec-fetch-site") not in (None, "same-origin", "none"):
        raise HTTPException(403, "Open YouTube Studio in the local Clipzy dashboard.")


router = APIRouter(prefix="/api/youtube", dependencies=[Depends(require_studio_origin)])


def http_error(exc: StudioError):
    return HTTPException(exc.status, {"message": str(exc), "code": exc.code})


@router.get("/account")
def account(refresh: bool = False):
    info = auth.status(refresh=refresh)
    if info["channel"]:
        info["restricted"] = uploads.restricted(info["channel"]["id"])
    return info


@router.post("/connect")
def connect(request: Request, accepted: bool = Form(False)):
    if not accepted:
        raise HTTPException(400, "Accept the YouTube Studio terms and privacy policy before connecting.")
    try:
        url, state = auth.begin(loopback_origin(request) + "/")
    except StudioError as exc:
        raise http_error(exc) from None
    response = RedirectResponse(url, status_code=303, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
    response.set_cookie(COOKIE, state, max_age=600, httponly=True, samesite="lax")
    return response


def oauth_callback(request: Request):
    origin = loopback_origin(request)
    params = request.query_params
    try:
        auth.finish(origin + "/", params.get("state", ""), request.cookies.get(COOKIE, ""),
                    params.get("code", ""), params.get("error", ""))
        result = "connected"
    except StudioError as exc:
        result = {
            "keychain": "keychain",
            "network": "network",
            "configuration": "configuration",
            "authorization_exchange": "exchange",
        }.get(exc.code, "failed")
    response = RedirectResponse("/youtube?connection=" + result, status_code=303,
                                headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
    response.delete_cookie(COOKIE)
    return response


@router.post("/disconnect")
def disconnect():
    try:
        with uploads.idle():
            channel_id = auth.disconnect()
            if channel_id:
                uploads.forget_channel(channel_id)
            with approval_lock:
                approvals.clear()
    except StudioError as exc:
        raise http_error(exc) from None
    return {"channel": None}


@router.get("/clips")
def list_clips():
    return {"clips": library.list(), "categories": CATEGORIES}


@router.get("/clips/{clip_id}")
def get_clip(clip_id: str):
    try:
        draft, _, _ = library.get(clip_id)
        return draft
    except StudioError as exc:
        raise http_error(exc) from None


@router.get("/clips/{clip_id}/video")
def preview_clip(clip_id: str, download: bool = False):
    try:
        draft, _, _ = library.get(clip_id)
        return FileResponse(library.path(clip_id), media_type="video/mp4",
                            filename=draft["filename"] if download else None)
    except StudioError as exc:
        raise http_error(exc) from None


@router.delete("/clips/{clip_id}")
def remove_clip(clip_id: str):
    try:
        uploads.remove_clip(clip_id)
    except StudioError as exc:
        raise http_error(exc) from None
    return {"removed": True}


@router.put("/clips/{clip_id}")
def save_metadata(clip_id: str, metadata: ReviewMetadata):
    try:
        return library.save(clip_id, metadata.model_dump())
    except StudioError as exc:
        raise http_error(exc) from None


@router.post("/clips/{clip_id}/regenerate")
def regenerate(clip_id: str, language: Language):
    try:
        draft, context, _ = library.get(clip_id)
        return local_metadata(context, draft["duration"], language)
    except StudioError as exc:
        raise http_error(exc) from None


@router.post("/clips/{clip_id}/confirm")
def confirm_upload(clip_id: str, review: PublishReview):
    try:
        _, digest, _ = uploads.check(clip_id, review)
    except StudioError as exc:
        raise http_error(exc) from None
    token = secrets.token_urlsafe(24)
    now = time.monotonic()
    with approval_lock:
        for key, (_, expiry) in list(approvals.items()):
            if expiry <= now:
                del approvals[key]
        if len(approvals) >= 128:
            approvals.pop(next(iter(approvals)))
        approvals[token] = (_approval_digest(clip_id, digest, review), now + 600)
    return {"confirmation": token}


@router.post("/clips/{clip_id}/upload", status_code=202)
def upload_clip(clip_id: str, approval: UploadApproval):
    try:
        _, _, digest = library.get(clip_id)
        with approval_lock:
            saved = approvals.pop(approval.confirmation, None)
        if not saved or time.monotonic() > saved[1] or not secrets.compare_digest(
                saved[0], _approval_digest(clip_id, digest, approval.review)):
            raise StudioError("This review has changed or expired. Confirm it again before uploading.", "confirmation", 409)
        return uploads.start(clip_id, approval.review)
    except StudioError as exc:
        raise http_error(exc) from None


@router.get("/uploads")
def upload_jobs():
    try:
        return {"uploads": uploads.poll()}
    except StudioError as exc:
        raise http_error(exc) from None


@router.get("/uploads/{job_id}/review")
def upload_review(job_id: str):
    try:
        job = uploads._get(job_id)
        return {"clip_id": job["clip_id"], "form": job["form"]}
    except StudioError as exc:
        raise http_error(exc) from None


@router.post("/uploads/{job_id}/pause")
def pause_upload(job_id: str):
    try:
        uploads.pause(job_id)
    except StudioError as exc:
        raise http_error(exc) from None
    return {"message": "Pausing after YouTube responds to the current chunk."}


@router.post("/uploads/{job_id}/refresh")
def refresh_upload(job_id: str):
    try:
        return uploads.refresh(job_id)
    except StudioError as exc:
        raise http_error(exc) from None
