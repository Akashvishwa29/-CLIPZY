"""Serial resumable YouTube uploads with durable, channel-bound duplicate protection."""
from __future__ import annotations

import fcntl
import hashlib
import json
import re
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from .youtube_auth import API, StudioError, google_error
from .youtube_review import file_digest

INSERT = "https://www.googleapis.com/upload/youtube/v3/videos?" + urlencode({
    "uploadType": "resumable", "part": "snippet,status", "notifySubscribers": "false",
})
CHUNK_SIZE = 4 * 1024 * 1024
RETRYABLE = {408, 429, 500, 502, 503, 504}
MAX_ATTEMPTS = 4
API_DATA_LIFETIME = 30 * 24 * 60 * 60
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")


def _upload_url(location):
    try:
        parsed = urlsplit(location)
        if (parsed.scheme == "https" and parsed.netloc in {
            "www.googleapis.com", "youtube.googleapis.com", "content-youtube.googleapis.com",
        } and parsed.path == "/upload/youtube/v3/videos" and parsed.query and not parsed.fragment):
            return location
    except ValueError:
        pass
    raise StudioError("Google did not return a usable resumable upload session.", "upload_session", 502)


class UploadEngine:
    def __init__(self, library, auth, *, wait=time.sleep):
        self.library = library
        self.auth = auth
        self.wait = wait
        self.active = None
        self.pending = []
        self.cancel = threading.Event()
        self.guard = threading.Lock()

    @contextmanager
    def database(self):
        with self.library.database() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS uploads (
                id TEXT PRIMARY KEY, job TEXT NOT NULL
            )""")
            yield db

    def _process_lock(self):
        self.library.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        lock = (self.library.root / "uploader.lock").open("a")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return lock
        except BlockingIOError:
            lock.close()
            raise StudioError("Another YouTube upload is in progress. Wait or pause it before continuing.", "busy", 409) from None

    @contextmanager
    def idle(self):
        with self._process_lock():
            yield

    def _get(self, job_id):
        with self.database() as db:
            row = db.execute("SELECT job FROM uploads WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise StudioError("Upload record was not found.", "not_found", 404)
        return json.loads(row["job"])

    def _save(self, job, **updates):
        job.update(updates)
        with self.database() as db:
            db.execute("INSERT OR REPLACE INTO uploads VALUES (?, ?)", (job["id"], json.dumps(job)))

    def _all(self):
        with self.database() as db:
            return [json.loads(row["job"]) for row in db.execute("SELECT job FROM uploads ORDER BY rowid DESC")]

    def _recover(self):
        # Holding the cross-process lock proves that no worker owns these records.
        for job in self._all():
            if job["state"] in ("queued", "uploading", "verifying"):
                self._save(job, state="interrupted", error="Clipzy closed during the upload. Reopen the review to resume.")

    def check(self, clip_id, review):
        draft, _, digest = self.library.get(clip_id)
        account = self.auth.status()
        channel = account.get("channel")
        if not channel or channel["id"] != review.channel_id:
            raise StudioError(account.get("message") or "The destination channel changed. Review it again.", "authorization", 409)
        if review.visibility != "private" and (not account["allow_public"] or review.visibility in self.restricted(review.channel_id)):
            raise StudioError("The selected visibility is unavailable for this destination. Choose an available option or upload in YouTube Studio.", "visibility", 403)
        return draft, digest, channel

    def start(self, clip_id, review):
        draft, digest, channel = self.check(clip_id, review)
        path = self.library.path(clip_id)
        if file_digest(path) != digest:
            raise StudioError("The retained video has changed. Generate it again before uploading.", "media_changed", 409)
        job_id = hashlib.sha256(f"{digest}:{channel['id']}".encode()).hexdigest()
        with self.guard:
            if self.active == job_id or any(job["id"] == job_id for job, _ in self.pending):
                raise StudioError("This exact MP4 is already in the upload queue for this channel.", "duplicate", 409)
            lock = None if self.active else self._process_lock()
            try:
                if lock:
                    self._recover()
                job = self._prepare(job_id, draft, clip_id, channel, review)
                if lock:
                    self.active = job_id
                    self.cancel.clear()
                    threading.Thread(target=self._drain, args=(job, path, lock), daemon=True).start()
                else:
                    self.pending.append((job, path))
                return self.public(job)
            except BaseException:
                if lock:
                    self.active = None
                    lock.close()
                raise

    def _prepare(self, job_id, draft, clip_id, channel, review):
        approved = review.resource()
        try:
            job = self._get(job_id)
        except StudioError as exc:
            if exc.code != "not_found":
                raise
            job = {
                "id": job_id, "clip_id": clip_id, "filename": draft["filename"], "channel": channel,
                "review": approved, "bytes": 0, "total": draft["bytes"], "final_sent": False,
                "created_at": time.time(), "video_id": None,
            }
        if job.get("state") in ("uploaded", "recorded") or (job.get("state") == "removed" and job.get("final_sent")):
            raise StudioError("This exact MP4 already has an upload record for this channel. Check Upload history.", "duplicate", 409)
        if job["review"] != approved:
            if job["bytes"] or job["final_sent"] or self.auth.vault.get("upload:" + job_id):
                raise StudioError("The resumable session uses different metadata. Resume with the original settings from the upload queue.", "review_changed", 409)
        self._save(job, clip_id=clip_id, channel=channel, review=approved,
                   form=review.model_dump(exclude={"confirmed"}), state="queued", api_at=time.time(), error="", error_code="")
        return job

    def pause(self, job_id):
        with self.guard:
            if self.active == job_id:
                self.cancel.set()
                return
            for index, (job, _) in enumerate(self.pending):
                if job["id"] == job_id:
                    self._save(job, state="paused")
                    self.pending.pop(index)
                    return
            raise StudioError("This upload is no longer active in this Clipzy instance.", "inactive", 409)

    def _drain(self, job, path, lock):
        try:
            while True:
                self._run(job, path)
                with self.guard:
                    if job.get("error_code") in ("quota", "authorization", "configuration"):
                        for pending, _ in self.pending:
                            self._save(pending, state="paused", error="The queue paused after a YouTube quota or authorization error.")
                        self.pending.clear()
                    if not self.pending:
                        self.active = None
                        lock.close()
                        return
                    job, path = self.pending.pop(0)
                    self.active = job["id"]
                    self.cancel.clear()
        finally:
            if not lock.closed:
                with self.guard:
                    self.active = None
                    self.pending.clear()
                    lock.close()

    def _request(self, job, method, url, **kwargs):
        return self.auth.authorized_request(job["channel"]["id"], method, url, **kwargs)

    def _retry(self, operation):
        for attempt in range(MAX_ATTEMPTS):
            try:
                status, headers, data = operation()
                exc = google_error(status, data)
                if status not in RETRYABLE or exc.code == "quota":
                    return status, headers, data
                if attempt == MAX_ATTEMPTS - 1:
                    raise exc
                retry_after = headers.get("Retry-After", "")
            except StudioError as err:
                if err.code != "network" or attempt == MAX_ATTEMPTS - 1:
                    raise
                retry_after = ""
            self.wait(min(15, int(retry_after)) if retry_after.isdecimal() else 2 ** attempt)
        raise AssertionError("Retry loop exited without a response")

    def _new_session(self, job, secret_key):
        status, headers, data = self._retry(lambda: self._request(
            job, "POST", INSERT, body=json.dumps(job["review"]).encode(), headers={
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Length": str(job["total"]), "X-Upload-Content-Type": "video/mp4",
            },
        ))
        if status not in (200, 201):
            raise google_error(status, data)
        url = _upload_url(headers.get("Location", ""))
        self.auth.vault.set(secret_key, url)
        self._save(job, bytes=0)
        return url

    def _put(self, job, url, content_range, body=b""):
        return self._request(job, "PUT", url, body=body, headers={
            "Content-Range": content_range, "Content-Type": "video/mp4",
            "Content-Length": str(len(body)),
        })

    def _probe(self, job, url):
        return self._retry(lambda: self._put(job, url, f"bytes */{job['total']}"))

    def _progress(self, job, headers):
        received = headers.get("Range", "")
        match = re.fullmatch(r"bytes=0-([0-9]+)", received)
        count = int(match[1]) + 1 if match else 0
        if (received and not match) or not 0 <= count < job["total"]:
            raise StudioError("YouTube did not return a valid resume position.", "range", 502)
        self._save(job, bytes=count)
        return count

    def _transfer(self, job, path, key):
        total = job["total"]
        session = self.auth.vault.get(key)
        if session:
            url = _upload_url(session)
            status, headers, data = self._probe(job, url)
            if status in (200, 201):
                return data
            if status == 308:
                offset = self._progress(job, headers)
            elif status in (404, 410) and not job["final_sent"]:
                url, offset = self._new_session(job, key), 0
            elif status in (404, 410):
                raise StudioError("The session expired after the final bytes were sent. Check YouTube Studio for the original upload.", "uncertain", 409)
            else:
                raise google_error(status, data)
        else:
            if job["final_sent"]:
                raise StudioError("The original session is unavailable. Check YouTube Studio for the original upload.", "uncertain", 409)
            url, offset = self._new_session(job, key), 0

        stalled = 0
        with path.open("rb") as source:
            while not self.cancel.is_set():
                source.seek(offset)
                chunk = source.read(min(CHUNK_SIZE, total - offset))
                if not chunk:
                    raise StudioError("The retained MP4 changed during upload.", "media_changed", 409)
                end = offset + len(chunk)
                if end == total and not job["final_sent"]:
                    self._save(job, final_sent=True)
                try:
                    result = self._put(job, url, f"bytes {offset}-{end - 1}/{total}", chunk)
                except StudioError as exc:
                    if exc.code != "network":
                        raise
                    result = (503, {}, {})
                status, headers, data = result
                if status in RETRYABLE and google_error(status, data).code != "quota":
                    # The server may have the chunk or even the final response. Probe before resending.
                    retry_after = headers.get("Retry-After", "")
                    self.wait(min(15, int(retry_after)) if retry_after.isdecimal() else 2 ** min(stalled, 3))
                    status, headers, data = self._probe(job, url)
                if status in (200, 201):
                    return data
                if status != 308:
                    if status in (404, 410) and job["final_sent"]:
                        raise StudioError("YouTube's final response is uncertain. Check YouTube Studio before retrying this MP4.", "uncertain", 409)
                    raise google_error(status, data)
                next_offset = self._progress(job, headers)
                stalled = stalled + 1 if next_offset <= offset else 0
                if stalled >= MAX_ATTEMPTS:
                    raise StudioError("YouTube stopped confirming new bytes. Reopen the review to resume.", "network", 503)
                offset = next_offset
        return None

    def _verify(self, job):
        query = urlencode({"part": "snippet,status,processingDetails", "id": job["video_id"],
                           "fields": "items(id,snippet(channelId),status(privacyStatus,uploadStatus),processingDetails(processingStatus))"})
        status, _, data = self._retry(lambda: self._request(job, "GET", API + "videos?" + query))
        if status != 200:
            raise google_error(status, data)
        items = data.get("items", [])
        if not items:
            raise StudioError("YouTube returned an ID but the video is not yet visible to the channel. Check its status again.", "verification_pending", 409)
        item = items[0]
        if item.get("id") != job["video_id"] or item.get("snippet", {}).get("channelId") != job["channel"]["id"]:
            raise StudioError("YouTube could not verify the video on the requested channel.", "uncertain", 409)
        status = item.get("status", {})
        self._save(job, state="uploaded", uploaded_at=job.get("uploaded_at") or time.time(),
                   actual_visibility=status.get("privacyStatus"),
                   youtube_status=status.get("uploadStatus"), checked_at=time.time(), error="", error_code="",
                   processing=item.get("processingDetails", {}).get("processingStatus"))

    def _run(self, job, path: Path):
        key = "upload:" + job["id"]
        try:
            if not job["video_id"]:
                self._save(job, state="uploading")
                self.auth.channel(expected_id=job["channel"]["id"])
                if hashlib.sha256(f"{file_digest(path)}:{job['channel']['id']}".encode()).hexdigest() != job["id"]:
                    raise StudioError("The retained MP4 has changed. Generate it again before uploading.", "media_changed", 409)
                response = self._transfer(job, path, key)
                if response is None:
                    self._save(job, state="paused")
                    return
                video_id = response.get("id", "")
                if not isinstance(video_id, str) or not VIDEO_ID.fullmatch(video_id):
                    raise StudioError("YouTube did not return a verifiable video ID. Check YouTube Studio.", "uncertain", 409)
                self._save(job, video_id=video_id, bytes=job["total"], state="verifying")
            self._verify(job)
            self.auth.vault.delete(key)
        except StudioError as exc:
            self._save(job, state=self._error_state(job, exc), error=str(exc), error_code=exc.code)
        except (OSError, ValueError):
            self._save(job, state="interrupted", error="Clipzy could not read or save the upload state. Check local storage before retrying.")

    @staticmethod
    def _error_state(job, exc):
        if job["state"] == "uploaded":
            return "uploaded"
        if exc.code == "uncertain":
            return "uncertain"
        return "verification_pending" if job["video_id"] else "interrupted"

    def poll(self):
        try:
            with self.idle():
                self._recover()
                with self.auth.lock:
                    for channel_id in self.auth.revoked_channels.copy():
                        self.forget_channel(channel_id)
                        self.auth.revoked_channels.discard(channel_id)
                for job in self._all():
                    last_seen = job.get("checked_at") or job.get("api_at") or job["created_at"]
                    if job.get("channel") and time.time() - last_seen >= API_DATA_LIFETIME:
                        self._forget(job)
        except StudioError as exc:
            if exc.code != "busy":
                raise
        return [self.public(job) for job in self._all()]

    def remove_clip(self, clip_id):
        with self.idle():
            self.library.get(clip_id)
            for job in self._all():
                if job["clip_id"] == clip_id and job["state"] not in ("uploaded", "recorded"):
                    self._forget(job)
                    self._save(job, state="removed", error="")
            self.library.remove(clip_id)

    def forget_channel(self, channel_id):
        for job in self._all():
            if job.get("channel", {}).get("id") == channel_id:
                self._forget(job)

    def _forget(self, job):
        self.auth.vault.delete("upload:" + job["id"])
        job.get("form", {}).pop("channel_id", None)
        state = job["state"]
        if state == "uploaded":
            state = "recorded"
        elif job.get("final_sent"):
            state = "uncertain"
        self._save(job, state=state, channel={}, video_id=None, checked_at=None, youtube_status=None,
                   actual_visibility=None, processing=None)

    def refresh(self, job_id):
        with self.idle():
            job = self._get(job_id)
            if job["state"] not in ("uploaded", "verification_pending") or not job.get("video_id"):
                raise StudioError("There is no verified YouTube video to check for this record.", "not_found", 404)
            self._verify(job)
            self.auth.vault.delete("upload:" + job_id)
            return self.public(job)

    def restricted(self, channel_id):
        restrictions = set()
        for job in self._all():
            visibility = job["review"]["status"]["privacyStatus"]
            if job.get("channel", {}).get("id") != channel_id or visibility == "private":
                continue
            if job.get("error_code") == "visibility" or job.get("actual_visibility") == "private":
                restrictions.add(visibility)
        return sorted(restrictions)

    @staticmethod
    def public(job):
        payload = {key: job[key] for key in (
            "id", "clip_id", "filename", "state", "bytes", "total", "created_at",
        )}
        payload.update({key: job.get(key) for key in (
            "error", "error_code", "actual_visibility", "youtube_status", "processing", "checked_at", "uploaded_at",
        )})
        payload["channel"] = {key: job["channel"].get(key) for key in ("id", "name")}
        review = job["review"]
        payload["title"] = review["snippet"]["title"]
        payload["requested_visibility"] = review["status"]["privacyStatus"]
        if (job["state"] == "uploaded" and job["video_id"] and job.get("checked_at")
                and time.time() - job["checked_at"] < API_DATA_LIFETIME):
            payload["video_id"] = job["video_id"]
            payload["url"] = "https://www.youtube.com/watch?v=" + job["video_id"]
            payload["studio_url"] = "https://studio.youtube.com/video/" + job["video_id"] + "/edit"
        return payload
