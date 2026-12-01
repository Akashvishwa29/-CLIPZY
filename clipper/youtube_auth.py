"""Desktop Google OAuth and private macOS Keychain storage for YouTube Studio."""
from __future__ import annotations

import base64
import ctypes as ct
import hashlib
import json
import re
import secrets
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

SCOPES = tuple("https://www.googleapis.com/auth/" + scope for scope in (
    "youtube.upload", "youtube.readonly",
))
API = "https://www.googleapis.com/youtube/v3/"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"


class StudioError(Exception):
    def __init__(self, message: str, code: str = "studio_error", status: int = 400):
        super().__init__(message)
        self.code = code
        self.status = status


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def google_request(method, url, *, token=None, body=None, headers=None):
    # A 308 is part of the upload protocol. Never forward secrets on redirects.
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    req = Request(url, data=body, headers=headers or {}, method=method)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        try:
            response = opener.open(req, timeout=20)
        except HTTPError as exc:
            response = exc
        with response:
            raw = response.read(1024 * 1024 + 1)
            try:
                data = json.loads(raw) if raw else {}
            except (ValueError, UnicodeError):
                data = {}
            return response.code, response.headers, data if isinstance(data, dict) else {}
    except (OSError, TimeoutError) as exc:
        raise StudioError("Could not reach Google. Check your connection and retry.", "network", 503) from exc


def google_error(status, data):
    error = data.get("error", {})
    entries = error.get("errors", []) if isinstance(error, dict) else []
    reasons = {entry.get("reason") for entry in entries if isinstance(entry, dict)}
    if reasons & {"quotaExceeded", "dailyLimitExceeded", "dailyLimitExceededUnreg", "uploadLimitExceeded"}:
        return StudioError("YouTube quota or channel upload limit reached. You can upload manually in YouTube Studio.", "quota", 429)
    if status == 401:
        return StudioError("Google authorization expired or was revoked. Reconnect your channel.", "authorization", 401)
    if reasons & {"invalidPrivacySetting", "forbiddenPrivacySetting"}:
        return StudioError("YouTube rejected this visibility. Review your project restrictions or use manual upload.", "visibility", 403)
    if reasons & {"accessNotConfigured", "serviceDisabled", "insufficientPermissions"}:
        return StudioError("Check that YouTube Data API v3 is enabled and both YouTube permissions were granted.", "configuration", 403)
    return StudioError(f"YouTube rejected the request (HTTP {status}).", "youtube_api", 502)


class MacKeychain:
    """Calls Security.framework directly so secrets stay out of process arguments."""

    def __init__(self):
        self._security = None

    def _load(self):
        if self._security is not None:
            return self._security
        if sys.platform != "darwin":
            raise StudioError("macOS Keychain is required for Google authorization.", "keychain", 503)
        sec = ct.CDLL("/System/Library/Frameworks/Security.framework/Security")
        cf = ct.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        ptr, size, string = ct.c_void_p, ct.c_uint32, ct.c_char_p
        signatures = {
            "SecKeychainFindGenericPassword": [ptr, size, string, size, string, ct.POINTER(size), ct.POINTER(ptr), ct.POINTER(ptr)],
            "SecKeychainAddGenericPassword": [ptr, size, string, size, string, size, string, ct.POINTER(ptr)],
            "SecKeychainItemModifyAttributesAndData": [ptr, ptr, size, string],
            "SecKeychainItemFreeContent": [ptr, ptr],
            "SecKeychainItemDelete": [ptr],
        }
        for name, signature in signatures.items():
            function = getattr(sec, name)
            function.argtypes, function.restype = signature, ct.c_int32
        cf.CFRelease.argtypes, cf.CFRelease.restype = [ptr], None
        self._cf, self._security = cf, sec
        return sec

    @staticmethod
    def _check(result):
        if result:
            raise StudioError(f"macOS Keychain returned error {result}. Unlock your login keychain and allow Clipzy access.", "keychain", 503)

    def _entry(self, key, operation, value=None):
        sec = self._load()
        service, account = b"Clipzy AI YouTube Studio", key.encode()
        args = (None, len(service), service, len(account), account)
        item, content, length = ct.c_void_p(), ct.c_void_p(), ct.c_uint32()
        read = operation == "get"
        result = sec.SecKeychainFindGenericPassword(
            *args, ct.byref(length) if read else None, ct.byref(content) if read else None, ct.byref(item),
        )
        if result == -25300:  # errSecItemNotFound
            if operation == "set":
                self._check(sec.SecKeychainAddGenericPassword(*args, len(value), value, None))
            return None
        self._check(result)
        try:
            if read:
                return json.loads(ct.string_at(content, length.value))
            if operation == "set":
                self._check(sec.SecKeychainItemModifyAttributesAndData(item, None, len(value), value))
            else:
                self._check(sec.SecKeychainItemDelete(item))
        finally:
            if content:
                sec.SecKeychainItemFreeContent(None, content)
            if item:
                self._cf.CFRelease(item)

    def get(self, key):
        return self._entry(key, "get")

    def set(self, key, value):
        self._entry(key, "set", json.dumps(value).encode())

    def delete(self, key):
        self._entry(key, "delete")


@dataclass(frozen=True)
class DesktopClient:
    client_id: str
    client_secret: str = field(repr=False)
    allow_public: bool = True

    @classmethod
    def load(cls, path: Path):
        try:
            data = json.loads(path.read_text())
            installed = data["installed"]
            client_id, secret = installed["client_id"], installed["client_secret"]
            if not re.fullmatch(r"[\w-]+\.apps\.googleusercontent\.com", client_id) or not isinstance(secret, str) or not secret:
                raise ValueError
            return cls(client_id, secret, data.get("clipzy_private_only") is not True)
        except (OSError, AttributeError, KeyError, TypeError, ValueError):
            raise StudioError("Set up a Google Desktop OAuth client using the README instructions.", "configuration", 503) from None


class YouTubeAuth:
    def __init__(self, config_path, vault=None, transport=google_request):
        self.config_path = config_path
        self.vault = vault if vault is not None else MacKeychain()
        self.request = transport
        self.lock = threading.RLock()
        self.pending = None
        self._cached_channel = None
        self.revoked_channels = set()

    def _settings(self):
        return DesktopClient.load(self.config_path)

    def _key(self, config):
        return "authorization:" + config.client_id

    def _registry(self, config):
        saved = self.vault.get(self._key(config))
        if not saved:
            return {"active": None, "channels": {}}
        if "channels" in saved:
            changed = False
            for channel_id, entry in saved["channels"].items():
                if (entry.get("profile_checked_at", 0) < time.time() - 29 * 86400
                        and (entry["profile"]["name"] or entry["profile"]["avatar"])):
                    entry["profile"] = {"id": channel_id, "name": "", "avatar": ""}
                    entry.pop("profile_checked_at", None)
                    changed = True
            if changed:
                self._save_registry(config, saved)
            return saved
        # Existing installs stored one authorization under this same Keychain key.
        channel_id = saved["channel_id"]
        return {"active": channel_id, "channels": {channel_id: {"tokens": saved, "profile": {
            "id": channel_id, "name": "", "avatar": "",
        }}}}

    def _save_registry(self, config, registry):
        if registry["channels"]:
            self.vault.set(self._key(config), registry)
        else:
            self.vault.delete(self._key(config))

    def active_profile(self):
        with self.lock:
            registry = self._registry(self._settings())
            return registry["channels"].get(registry["active"], {}).get("profile")

    def select(self, channel_id):
        with self.lock:
            config = self._settings()
            registry = self._registry(config)
            if channel_id not in registry["channels"]:
                raise StudioError("Choose a saved YouTube channel.", "authorization", 404)
            registry["active"] = channel_id
            self._save_registry(config, registry)
            self._cached_channel = None

    def begin(self, redirect):
        with self.lock:
            config = self._settings()
            self._registry(config)
            state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
            self.pending = (state, verifier, redirect, time.monotonic() + 600, config)
            url = GOOGLE_AUTH + "?" + urlencode({
                "client_id": config.client_id, "redirect_uri": redirect, "response_type": "code",
                "scope": " ".join(SCOPES), "state": state, "code_challenge": challenge,
                "code_challenge_method": "S256", "access_type": "offline", "prompt": "select_account consent",
            })
            return url, state

    def _exchange(self, config, params):
        status, _, data = self.request("POST", TOKEN_URL, body=urlencode({
            "client_id": config.client_id, "client_secret": config.client_secret, **params,
        }).encode(), headers={"Content-Type": "application/x-www-form-urlencoded"})
        if data.get("error") == "invalid_grant":
            raise StudioError("Google authorization expired or was revoked. Connect again.", "authorization", 401)
        if status != 200 or not data.get("access_token") or not isinstance(data.get("expires_in"), (int, float)):
            raise StudioError("Google could not issue authorization. Check your Desktop OAuth configuration.", "authorization_exchange", 502)
        if "scope" in data and not set(SCOPES).issubset(data["scope"].split()):
            raise StudioError("Grant both YouTube permissions to connect.", "authorization")
        return {key: data[key] for key in ("access_token", "refresh_token") if key in data} | {
            "expires_at": time.time() + data["expires_in"],
        }

    def finish(self, redirect, state, cookie_state, code, error):
        with self.lock:
            pending = self.pending
            if (not pending or time.monotonic() >= pending[3] or redirect != pending[2]
                    or not secrets.compare_digest(state.encode(), pending[0].encode())
                    or not secrets.compare_digest(cookie_state.encode(), pending[0].encode())):
                raise StudioError("The Google sign-in link expired or did not match this browser. Connect again.")
            self.pending = None
            if error or not code:
                raise StudioError("Google authorization was declined or cancelled.")
            config = pending[4]
            tokens = self._exchange(config, {
                "grant_type": "authorization_code", "code": code,
                "redirect_uri": redirect, "code_verifier": pending[1],
            })
            if not tokens.get("refresh_token"):
                raise StudioError("Google did not return offline authorization. Connect again.")
            channel = self.channel(tokens["access_token"])
            registry = self._registry(config)
            registry["channels"][channel["id"]] = {
                "tokens": tokens, "profile": channel, "profile_checked_at": time.time(),
            }
            if registry["active"] is None and len(registry["channels"]) == 1:
                registry["active"] = channel["id"]
            self._save_registry(config, registry)
            self._cached_channel = None

    def token(self, *, replace=None):
        with self.lock:
            config = self._settings()
            registry = self._registry(config)
            channel_id = registry["active"]
            channel = registry["channels"].get(channel_id)
            if not channel:
                raise StudioError("Select a saved YouTube channel or connect one first.", "authorization", 401)
            saved = channel["tokens"]
            if saved["expires_at"] <= time.time() + 60 or saved["access_token"] == replace:
                try:
                    fresh = self._exchange(config, {
                        "grant_type": "refresh_token", "refresh_token": saved["refresh_token"],
                    })
                except StudioError as exc:
                    if exc.code == "authorization":
                        registry["channels"].pop(channel_id)
                        registry["active"] = None
                        self._save_registry(config, registry)
                        self.revoked_channels.add(channel_id)
                        self._cached_channel = None
                    raise
                saved.update(fresh)
                self._save_registry(config, registry)
            return saved["access_token"], channel_id

    def authorized_request(self, channel_id, method, url, **kwargs):
        token, actual = self.token()
        if actual != channel_id:
            raise StudioError("The connected channel changed. Review the destination again.", "authorization", 409)
        result = self.request(method, url, token=token, **kwargs)
        if result[0] == 401:
            token, actual = self.token(replace=token)
            if actual != channel_id:
                raise StudioError("The connected channel changed. Review the destination again.", "authorization", 409)
            result = self.request(method, url, token=token, **kwargs)
        return result

    def channel(self, token=None, *, expected_id=None):
        url = API + "channels?" + urlencode({
            "part": "snippet", "mine": "true", "maxResults": 2,
            "fields": "nextPageToken,items(id,snippet(title,thumbnails(default(url))))",
        })
        if token is None:
            status, _, data = self.authorized_request(expected_id, "GET", url)
        else:
            status, _, data = self.request("GET", url, token=token)
        if status != 200:
            raise google_error(status, data)
        items = data.get("items", [])
        if len(items) != 1 or data.get("nextPageToken") or not items[0].get("id"):
            raise StudioError("Google must authorize exactly one YouTube channel. Choose the intended channel during sign-in.")
        item = items[0]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", item["id"]):
            raise StudioError("Google returned an invalid channel identifier.")
        if expected_id and item["id"] != expected_id:
            raise StudioError("Google returned a different channel. Reconnect and review the destination.")
        snippet = item.get("snippet", {})
        avatar = snippet.get("thumbnails", {}).get("default", {}).get("url", "")
        if not re.fullmatch(r"https://[\w.-]+\.googleusercontent\.com/[^\s]+", avatar):
            avatar = ""
        return {"id": item["id"], "name": snippet.get("title", ""), "avatar": avatar}

    def status(self, *, refresh=False):
        with self.lock:
            registry = {"active": None, "channels": {}}
            try:
                config = self._settings()
                registry = self._registry(config)
                _, channel_id = self.token()
                cached = self._cached_channel
                if refresh or not cached or cached[0] != channel_id or cached[2] < time.monotonic():
                    cached = (channel_id, self.channel(expected_id=channel_id), time.monotonic() + 120)
                    self._cached_channel = cached
                    registry = self._registry(config)
                    registry["channels"][channel_id]["profile"] = cached[1]
                    registry["channels"][channel_id]["profile_checked_at"] = time.time()
                    self._save_registry(config, registry)
                return {
                    "configured": True, "channel": cached[1], "allow_public": config.allow_public,
                    "channels": [item["profile"] for item in registry["channels"].values()],
                }
            except StudioError as exc:
                if exc.code not in ("configuration", "keychain"):
                    registry = self._registry(config)
                return {
                    "configured": exc.code != "configuration", "channel": None,
                    "allow_public": False, "message": str(exc), "error_code": exc.code,
                    "authorization_saved": registry["active"] is not None,
                    "channels": [item["profile"] for item in registry["channels"].values()],
                }

    def disconnect(self):
        with self.lock:
            config = self._settings()
            registry = self._registry(config)
            channel_id = registry["active"]
            channel = registry["channels"].get(channel_id)
            if channel:
                status, _, data = self.request("POST", REVOKE_URL,
                    body=urlencode({"token": channel["tokens"]["refresh_token"]}).encode(),
                    headers={"Content-Type": "application/x-www-form-urlencoded"})
                if status != 200 and not (status == 400 and data.get("error") == "invalid_token"):
                    raise StudioError("Google did not confirm revocation. Retry disconnection.", "revocation", 502)
                registry["channels"].pop(channel_id)
                registry["active"] = None
                self._save_registry(config, registry)
            self.pending = self._cached_channel = None
            return channel_id if channel else None
