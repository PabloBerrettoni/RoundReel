"""YouTube Shorts publishing via YouTube Data API v3 (OAuth 2.0 + resumable upload)."""
from __future__ import annotations

import re
import secrets
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import requests

from .base import BasePlatform, UploadError
from ..i18n import t
from ..util import log

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API_BASE = "https://www.googleapis.com/youtube/v3"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
DEFAULT_SCOPES = ("https://www.googleapis.com/auth/youtube.upload "
                  "https://www.googleapis.com/auth/youtube.readonly")
DEFAULT_REDIRECT_URI = "http://localhost:8765/oauth/youtube/callback"


def default_redirect_uri(cfg=None) -> str:
    port = 8765
    if cfg is not None:
        try:
            port = int(cfg.get("app.dashboard_port", 8765) or 8765)
        except (TypeError, ValueError):
            port = 8765
    return f"http://localhost:{port}/oauth/youtube/callback"


def build_video_metadata(caption: str, *, privacy_status: str = "public",
                         category_id: str = "20", made_for_kids: bool = False) -> dict[str, Any]:
    """Build a YouTube video snippet/status payload from the clip caption.

    First line becomes the title (max 100 chars), full caption the description;
    #Shorts is added for Shorts classification. Tags are extracted from hashtags
    plus a few defaults, within YouTube's limits.
    """
    caption = (caption or "").strip()[:5000]
    first = next((ln.strip() for ln in caption.splitlines() if ln.strip()), "") or "CS2 clip"
    title = first[:100].strip() or "CS2 clip"
    desc = caption
    if "#shorts" not in desc.lower():
        desc = (desc + "\n\n#Shorts").strip() if desc else "#Shorts"
    desc = desc[:5000]
    if "#shorts" not in title.lower():
        if len(title) <= 92:
            title = f"{title} #Shorts"
        else:
            title = title[:92].rstrip() + " #Shorts"
    title = title[:100]

    tags: list[str] = []
    seen: set[str] = set()
    for match in re.findall(r"#([\w]+)", caption, flags=re.UNICODE):
        tag = match.strip()[:30]
        key = tag.lower()
        if tag and key not in seen:
            tags.append(tag)
            seen.add(key)
    for tag in ("CS2", "Counter-Strike 2", "Shorts", "Gaming"):
        if tag.lower() not in seen:
            tags.append(tag)
            seen.add(tag.lower())
    out_tags: list[str] = []
    total = 0
    for tag in tags[:15]:
        if total + len(tag) + 1 > 500:
            break
        out_tags.append(tag)
        total += len(tag) + 1

    privacy = privacy_status if privacy_status in ("public", "unlisted", "private") else "public"
    return {
        "title": title,
        "description": desc,
        "tags": out_tags,
        "privacy_status": privacy,
        "category_id": str(category_id or "20"),
        "made_for_kids": bool(made_for_kids),
    }


def _google_error(resp: requests.Response) -> tuple[str, str]:
    try:
        data = resp.json()
    except Exception:
        data = None
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            msg = str(err.get("message") or err.get("status") or resp.text[:250])
            code = str(err.get("status") or err.get("code") or f"http_{resp.status_code}")
            return msg, code
        if isinstance(err, str):
            desc = data.get("error_description") or err
            return str(desc), err
    return (resp.text or f"HTTP {resp.status_code}")[:300], f"http_{resp.status_code}"


class YouTubePlatform(BasePlatform):
    name = "youtube"

    # ------------------------------------------------------------------ #
    # OAuth helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def build_authorize_url(client_id: str, redirect_uri: str, scopes: str = DEFAULT_SCOPES) -> tuple[str, str]:
        state = secrets.token_urlsafe(16)
        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": scopes,
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": state,
        }
        return AUTH_URL + "?" + urlencode(params), state

    @staticmethod
    def exchange_code(client_id: str, client_secret: str, code: str, redirect_uri: str) -> dict:
        try:
            r = requests.post(TOKEN_URL, data={
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": redirect_uri,
            }, headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=30)
        except requests.RequestException as e:
            raise UploadError(t("youtube.network_error", error=e), code="network", retryable=True)
        try:
            data = r.json()
        except Exception:
            data = None
        if r.status_code >= 400 or not isinstance(data, dict) or "access_token" not in data:
            msg, _code = _google_error(r)
            raise UploadError(t("youtube.oauth_rejected", msg=msg), code="oauth_exchange_failed", raw=data)
        return data

    @staticmethod
    def fetch_channel(access_token: str) -> dict:
        try:
            r = requests.get(f"{API_BASE}/channels", params={"part": "snippet", "mine": "true"},
                             headers={"Authorization": f"Bearer {access_token}"}, timeout=30)
        except requests.RequestException as e:
            raise UploadError(t("youtube.network_error", error=e), code="network", retryable=True)
        if r.status_code >= 400:
            msg, code = _google_error(r)
            raise UploadError(t("youtube.api_error", status=r.status_code, message=msg), code=code)
        try:
            data = r.json()
        except Exception:
            raise UploadError(t("youtube.bad_response"), code="bad_response", retryable=True)
        items = data.get("items") or []
        if not items:
            return {}
        item = items[0]
        sn = item.get("snippet") or {}
        return {
            "channel_id": str(item.get("id") or ""),
            "channel_title": str(sn.get("title") or ""),
            "channel_handle": str(sn.get("customUrl") or ""),
        }

    # ------------------------------------------------------------------ #
    # Token handling
    # ------------------------------------------------------------------ #
    def _refresh(self, sec: dict) -> dict:
        if not sec.get("refresh_token"):
            raise UploadError(t("youtube.reauth_needed"), code="reauth", hint=t("youtube.hint_open_creds"))
        try:
            r = requests.post(TOKEN_URL, data={
                "client_id": sec.get("client_id", ""),
                "client_secret": sec.get("client_secret", ""),
                "grant_type": "refresh_token",
                "refresh_token": sec["refresh_token"],
            }, headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=30)
        except requests.RequestException as e:
            raise UploadError(t("youtube.network_error", error=e), code="network", retryable=True)
        try:
            data = r.json()
        except Exception:
            data = {}
        if r.status_code >= 400 or "access_token" not in data:
            msg, _code = _google_error(r)
            log.warning("YouTube token refresh failed: %s", msg)
            raise UploadError(t("youtube.session_expired"), code="reauth", hint=t("youtube.hint_open_creds"))
        now = time.time()
        sec["access_token"] = data["access_token"]
        sec["access_token_expires_at"] = now + float(data.get("expires_in") or 3600)
        if data.get("refresh_token"):
            sec["refresh_token"] = data["refresh_token"]
        if data.get("scope"):
            sec["scope"] = data["scope"]
        try:
            info = self.fetch_channel(sec["access_token"])
            sec.update({k: v for k, v in info.items() if v})
        except Exception as e:
            log.debug("YouTube channel info refresh skipped: %s", e)
        self.save_secrets(sec)
        return sec

    def _ensure_token(self) -> dict:
        sec = self.load_secrets()
        if not (sec.get("client_id") and sec.get("client_secret")):
            raise UploadError(t("youtube.not_connected"), code="not_configured", hint=t("youtube.hint_open_creds"))
        if not (sec.get("access_token") or sec.get("refresh_token")):
            raise UploadError(t("youtube.not_connected"), code="not_configured", hint=t("youtube.hint_open_creds"))
        exp = sec.get("access_token_expires_at")
        expired = (not sec.get("access_token")) or self._expired(exp, 120)
        if expired:
            if sec.get("refresh_token"):
                sec = self._refresh(sec)
            else:
                raise UploadError(t("youtube.session_expired"), code="reauth", hint=t("youtube.hint_open_creds"))
        return sec

    # ------------------------------------------------------------------ #
    # Status
    # ------------------------------------------------------------------ #
    def status(self) -> dict:
        sec = self.load_secrets()
        privacy = str(self.cfg.get("youtube.privacy_status", "public") or "public")
        st: dict[str, Any] = {
            "name": "youtube", "label": "YouTube Shorts", "configured": False,
            "username": sec.get("channel_title") or "", "mode": "short",
            "detail": "", "expires_at": sec.get("access_token_expires_at"),
        }
        if not sec.get("client_id"):
            st["detail"] = t("youtube.need_app")
            return st
        if not (sec.get("access_token") or sec.get("refresh_token")):
            st["detail"] = t("youtube.need_auth")
            return st
        if not sec.get("refresh_token") and self._expired(sec.get("access_token_expires_at"), 0):
            st["detail"] = t("youtube.expired_reauth")
            return st
        st["configured"] = True
        st["detail"] = t("youtube.detail", channel=sec.get("channel_title") or "-", privacy=privacy)
        return st

    # ------------------------------------------------------------------ #
    # Upload (resumable)
    # ------------------------------------------------------------------ #
    def _init_upload(self, token: str, body: dict, size: int) -> str:
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Length": str(size),
            "X-Upload-Content-Type": "video/mp4",
        }
        try:
            r = requests.post(f"{UPLOAD_URL}?uploadType=resumable&part=snippet,status",
                              headers=headers, json=body, timeout=60)
        except requests.RequestException as e:
            raise UploadError(t("youtube.network_error", error=e), code="network", retryable=True)
        if r.status_code >= 400:
            msg, code = _google_error(r)
            raise UploadError(t("youtube.api_error", status=r.status_code, message=msg), code=code, raw=None)
        loc = r.headers.get("Location") or r.headers.get("location")
        if not loc:
            raise UploadError(t("youtube.no_upload_url"), code="bad_response")
        return loc

    def upload(self, video_path: str | Path, caption: str, progress=None) -> dict:
        sec = self._ensure_token()
        token = sec["access_token"]
        video_path = Path(video_path)
        if not video_path.exists():
            raise UploadError(t("youtube.file_missing"), code="missing_file")
        size = video_path.stat().st_size
        if size <= 0:
            raise UploadError(t("youtube.file_empty"), code="empty_file")

        meta = build_video_metadata(
            caption,
            privacy_status=str(self.cfg.get("youtube.privacy_status", "public") or "public"),
            category_id=str(self.cfg.get("youtube.category_id", "20") or "20"),
            made_for_kids=bool(self.cfg.get("youtube.made_for_kids", False)),
        )
        body = {
            "snippet": {
                "title": meta["title"],
                "description": meta["description"],
                "tags": meta["tags"],
                "categoryId": meta["category_id"],
            },
            "status": {
                "privacyStatus": meta["privacy_status"],
                "selfDeclaredMadeForKids": meta["made_for_kids"],
            },
        }
        try:
            location = self._init_upload(token, body, size)
        except UploadError as e:
            if e.code in ("UNAUTHENTICATED", "401", "http_401", "invalid_token"):
                sec = self._refresh(sec)
                location = self._init_upload(sec["access_token"], body, size)
            else:
                raise

        if progress:
            progress(1, 2)
        try:
            with open(video_path, "rb") as fh:
                r2 = requests.put(
                    location, data=fh, timeout=600,
                    headers={
                        "Content-Type": "video/mp4",
                        "Content-Length": str(size),
                        "Content-Range": f"bytes 0-{size - 1}/{size}",
                    },
                )
        except requests.RequestException as e:
            raise UploadError(t("youtube.network_error", error=e), code="network", retryable=True)
        if progress:
            progress(2, 2)
        try:
            data = r2.json()
        except Exception:
            data = None
        if r2.status_code >= 400 or not isinstance(data, dict) or not data.get("id"):
            msg, _code = _google_error(r2)
            raise UploadError(t("youtube.upload_failed", reason=msg), code="upload_failed", raw=data)
        vid = str(data["id"])
        out_privacy = ((data.get("status") or {}).get("privacyStatus")
                       or meta["privacy_status"])
        return {
            "post_id": vid,
            "url": f"https://www.youtube.com/shorts/{vid}",
            "mode": "short",
            "privacy": out_privacy,
            "account": sec.get("channel_title") or "",
            "status": "posted",
            "title": meta["title"],
        }
