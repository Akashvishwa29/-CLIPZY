"""V2 Phase 8: Optional Instagram Reels review and Graph API client (Business/Creator only)."""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, Optional

from .youtube_auth import MacKeychain, StudioError

GRAPH_API_BASE = "https://graph.facebook.com/v20.0"
KEYCHAIN_INSTAGRAM_KEY = "instagram_credentials_v1"

INSTAGRAM_REQUIREMENTS = {
    "optional": True,
    "account_types": ["BUSINESS", "MEDIA_CREATOR", "CREATOR"],
    "requirements": [
        "Instagram Business or Creator Professional account (Personal accounts are unsupported by Meta Content Publishing API).",
        "Linked Facebook Page & approved Meta App permissions: instagram_content_publish / instagram_business_content_publish.",
        "Publicly reachable HTTPS video_url for Meta Graph API ingestion (use Manual Download MP4 for private local files).",
        "Meta enforces a 50 posts per rolling 24-hour publishing limit.",
    ],
    "manual_fallback": "Download your 9:16 MP4 directly and copy the prepared Reels caption & hashtags into Instagram.",
}


def _default_graph_transport(method: str, url: str, data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    encoded = urllib.parse.urlencode(data or {}).encode("utf-8") if method.upper() == "POST" else None
    req = urllib.request.Request(url, data=encoded, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read(1024 * 1024).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read(512).decode("utf-8", errors="replace")
        raise StudioError(f"Instagram Graph API error ({exc.code}): {body}", "instagram_api", exc.code) from exc


class InstagramManager:
    """Optional user-initiated Instagram Reels integration with macOS Keychain storage."""

    def __init__(self, keychain: Optional[MacKeychain] = None):
        self.keychain = keychain or MacKeychain()

    def _read_creds(self) -> Optional[Dict[str, Any]]:
        if sys.platform != "darwin" and isinstance(self.keychain, MacKeychain) and type(self.keychain) is MacKeychain:
            return None
        try:
            return self.keychain.get(KEYCHAIN_INSTAGRAM_KEY)
        except StudioError:
            return None

    def status(self) -> Dict[str, Any]:
        creds = self._read_creds()
        connected = bool(creds and creds.get("ig_user_id") and creds.get("access_token"))
        return {
            "connected": connected,
            "username": (creds or {}).get("username", ""),
            "account_type": (creds or {}).get("account_type", ""),
            "ig_user_id": (creds or {}).get("ig_user_id", ""),
            "eligible": bool(connected and str((creds or {}).get("account_type", "")).upper() in INSTAGRAM_REQUIREMENTS["account_types"]),
            "requirements": INSTAGRAM_REQUIREMENTS,
        }

    def save_credentials(
        self,
        ig_user_id: str,
        access_token: str,
        username: str = "",
        account_type: str = "",
        transport: Optional[Callable[[str, str, Optional[Dict[str, Any]]], Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        uid = (ig_user_id or "").strip()
        tok = (access_token or "").strip()
        if not uid or not tok:
            raise StudioError("Instagram User ID and Access Token are required.", "validation", 400)
        call = transport or _default_graph_transport
        # Verify account type from Meta Graph API if not explicitly passed by a test fixture
        profile = call(
            "GET",
            f"{GRAPH_API_BASE}/{urllib.parse.quote(uid)}?fields=id,username,account_type&access_token={urllib.parse.quote(tok)}",
            None,
        )
        acct = str(profile.get("account_type") or account_type or "").upper()
        if acct not in INSTAGRAM_REQUIREMENTS["account_types"]:
            raise StudioError(
                f"Account type '{acct or 'PERSONAL'}' is ineligible. Instagram Content Publishing requires Business or Creator.",
                "ineligible_account",
                400,
            )
        payload = {
            "ig_user_id": str(profile.get("id") or uid),
            "username": str(profile.get("username") or username or uid),
            "account_type": acct,
            "access_token": tok,
        }
        self.keychain.set(KEYCHAIN_INSTAGRAM_KEY, payload)
        return self.status()

    def disconnect(self) -> Dict[str, Any]:
        try:
            self.keychain.delete(KEYCHAIN_INSTAGRAM_KEY)
        except StudioError:
            pass
        return self.status()

    def publish_reel(
        self,
        *,
        video_url: str,
        caption: str,
        confirmed_rights: bool,
        confirmed_professional: bool,
        share_to_feed: bool = True,
        transport: Optional[Callable[[str, str, Optional[Dict[str, Any]]], Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Explicit user-approved 2-step Reel container + status check + publish."""
        if not confirmed_rights or not confirmed_professional:
            raise StudioError("Confirm publishing rights and Professional account eligibility before uploading.", "approval", 400)
        creds = self._read_creds()
        if not creds or not creds.get("access_token") or not creds.get("ig_user_id"):
            raise StudioError("No Instagram Business/Creator authorization saved. Download MP4 and post manually.", "not_connected", 401)
        clean_url = (video_url or "").strip()
        if not clean_url.startswith("https://"):
            raise StudioError(
                "Meta Graph API requires a publicly reachable HTTPS video_url (e.g., Blob/CDN link). Local 127.0.0.1 paths require manual Instagram upload.",
                "public_url_required",
                400,
            )
        call = transport or _default_graph_transport
        uid = creds["ig_user_id"]
        tok = creds["access_token"]
        container = call(
            "POST",
            f"{GRAPH_API_BASE}/{urllib.parse.quote(uid)}/media",
            {
                "media_type": "REELS",
                "video_url": clean_url,
                "caption": (caption or "")[:2200],
                "share_to_feed": "true" if share_to_feed else "false",
                "access_token": tok,
            },
        )
        creation_id = container.get("id")
        if not creation_id:
            raise StudioError("Instagram did not return a media container ID.", "instagram_api", 502)

        status_resp = call(
            "GET",
            f"{GRAPH_API_BASE}/{urllib.parse.quote(str(creation_id))}?fields=status_code&access_token={urllib.parse.quote(tok)}",
            None,
        )
        code = str(status_resp.get("status_code") or "").upper()
        if code and code not in {"FINISHED", "PUBLISHED"}:
            return {
                "status": "processing",
                "creation_id": str(creation_id),
                "container_status": code,
                "message": f"Container created ({code}). Retry publish once Meta finishes processing.",
            }
        published = call(
            "POST",
            f"{GRAPH_API_BASE}/{urllib.parse.quote(uid)}/media_publish",
            {"creation_id": str(creation_id), "access_token": tok},
        )
        return {
            "status": "published",
            "creation_id": str(creation_id),
            "media_id": str(published.get("id") or ""),
            "username": creds.get("username", ""),
        }
