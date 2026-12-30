"""Instagram Reels publishing via the Instagram Graph API (Facebook Login for Business).

Needs:
  * an Instagram professional (Creator/Business) account linked to a Facebook Page
  * a Meta app with the Instagram product (Facebook Login for Business) and permissions
    instagram_basic, instagram_content_publish, pages_show_list, pages_read_engagement, business_management
  * a Page access token + the IG user id (obtained by `python -m clipper auth instagram --token ...`)
Uploads the video straight from disk with the resumable upload API (no public URL needed).
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import requests

from .base import BasePlatform, UploadError
from ..i18n import t
from ..util import log

GRAPH = "https://graph.facebook.com"
UPLOAD_HOST = "https://rupload.facebook.com"


class InstagramPlatform(BasePlatform):
    name = "instagram"

    def __init__(self, cfg):
        super().__init__(cfg)
        self.version = str(cfg.get("instagram.api_version", "v23.0") or "v23.0")

    # ------------------------------------------------------------------ #
    # Graph helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _parse(resp: requests.Response) -> dict:
        try:
            data = resp.json()
        except Exception:
            data = None
        if resp.status_code >= 400 or (isinstance(data, dict) and data.get("error")):
            err = (data or {}).get("error") if isinstance(data, dict) else None
            if isinstance(err, dict):
                msg = err.get("message") or t("instagram.graph_error")
                code = err.get("code")
                sub = err.get("error_subcode")
                low = str(msg).lower()
                hint = None
                if (code == 200 and sub == 5258005) or "api access blocked" in low:
                    hint = t("instagram.meta_blocked_hint")
                elif code == 190 and ("impersonating" in low or "permission" in low):
                    hint = t("instagram.meta_checkpoint_hint")
                raise UploadError(f"Instagram: {msg}", code=f"{code}/{sub}", raw=data,
                                  retryable=resp.status_code >= 500 or resp.status_code == 429 or code in (1, 2, 17, 4, 32),
                                  hint=hint)
            raise UploadError(f"Instagram (HTTP {resp.status_code}): {resp.text[:250]}", code=f"http_{resp.status_code}",
                              retryable=resp.status_code >= 500 or resp.status_code == 429, raw=data)
        if not isinstance(data, dict):
            raise UploadError(t("instagram.bad_response"), code="bad_response", retryable=True)
        return data

    def _graph(self, method: str, path: str, *, token: str | None = None, params: dict | None = None,
               json_body: dict | None = None, data: dict | None = None, timeout: float = 60.0) -> dict:
        headers = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            r = requests.request(method, GRAPH + path, params=params, json=json_body, data=data,
                                 headers=headers, timeout=timeout)
        except requests.RequestException as e:
            raise UploadError(t("instagram.network_error", error=e), code="network", retryable=True)
        return self._parse(r)

    # ------------------------------------------------------------------ #
    # Authorization / token refresh
    # ------------------------------------------------------------------ #
    @staticmethod
    def _fetch_page_and_ig(token: str, version: str, page_id: str | None = None) -> dict:
        """Using a user token, find the Page linked to an IG professional account and get its Page token."""
        url = f"{GRAPH}/{version}/me/accounts"
        params = {"fields": "id,name,access_token,instagram_business_account{id,username}", "access_token": token}
        try:
            r = requests.get(url, params=params, timeout=30)
        except requests.RequestException as e:
            raise UploadError(t("instagram.network_error", error=e).replace("Instagram", "Facebook"), code="network", retryable=True)
        data = InstagramPlatform._parse(r)
        pages = data.get("data") or []
        candidates = [p for p in pages if (p.get("instagram_business_account") or {}).get("id") and p.get("access_token")]
        if page_id:
            preferred = [p for p in candidates if str(p.get("id")) == str(page_id)]
            candidates = preferred or candidates
        if not candidates:
            raise UploadError(
                t("instagram.no_linked_ig"),
                code="no_linked_ig",
                hint=t("instagram.no_linked_ig_hint"),
                raw=data,
            )
        p = candidates[0]
        ig = p["instagram_business_account"]
        return {
            "page_id": str(p["id"]), "page_name": p.get("name") or "",
            "page_token": p["access_token"],
            "ig_user_id": str(ig["id"]), "username": ig.get("username") or "",
        }

    @staticmethod
    def build_secrets_from_short_token(short_token: str, app_id: str, app_secret: str,
                                       version: str = "v23.0", page_id: str | None = None) -> dict:
        # 1) short-lived user token -> long-lived user token (~60 days)
        try:
            r = requests.get(f"{GRAPH}/{version}/oauth/access_token", params={
                "grant_type": "fb_exchange_token", "client_id": app_id, "client_secret": app_secret,
                "fb_exchange_token": short_token,
            }, timeout=30)
        except requests.RequestException as e:
            raise UploadError(t("instagram.network_error", error=e).replace("Instagram", "Facebook"), code="network")
        data = InstagramPlatform._parse(r)
        user_token = data.get("access_token")
        if not user_token:
            raise UploadError(t("instagram.no_user_token"), code="no_token", raw=data)
        expires_at = time.time() + float(data.get("expires_in") or 0) if data.get("expires_in") else None
        info = InstagramPlatform._fetch_page_and_ig(user_token, version, page_id=page_id)
        return {
            "app_id": str(app_id), "app_secret": str(app_secret), "api_version": version,
            "user_token": user_token, "user_token_expires_at": expires_at,
            **info,
        }

    def _refresh(self, sec: dict) -> dict:
        app_id, app_secret = sec.get("app_id"), sec.get("app_secret")
        user_token = sec.get("user_token")
        if not (app_id and app_secret and user_token):
            raise UploadError(t("instagram.session_expired"), code="reauth",
                              hint=t("instagram.hint_open_creds"))
        try:
            r = requests.get(f"{GRAPH}/{self.version}/oauth/access_token", params={
                "grant_type": "fb_exchange_token", "client_id": app_id, "client_secret": app_secret,
                "fb_exchange_token": user_token,
            }, timeout=30)
            data = self._parse(r)
        except UploadError:
            raise
        except requests.RequestException as e:
            raise UploadError(t("instagram.network_error", error=e).replace("Instagram", "Facebook"), code="network", retryable=True)
        new_token = data.get("access_token")
        if not new_token:
            raise UploadError(t("instagram.refresh_failed"), code="reauth",
                              hint=t("instagram.hint_open_creds"))
        info = self._fetch_page_and_ig(new_token, self.version, page_id=sec.get("page_id"))
        sec.update(info)
        sec["user_token"] = new_token
        sec["user_token_expires_at"] = time.time() + float(data.get("expires_in") or 0) if data.get("expires_in") else sec.get("user_token_expires_at")
        self.save_secrets(sec)
        return sec

    def _ensure_token(self) -> dict:
        sec = self.load_secrets()
        if not (sec.get("page_token") and sec.get("ig_user_id")):
            raise UploadError(t("instagram.not_configured"), code="not_configured",
                              hint=t("instagram.hint_open_creds"))
        exp = sec.get("user_token_expires_at")
        if exp and float(exp) - time.time() < 5 * 86400:
            try:
                sec = self._refresh(sec)
            except UploadError as e:
                log.warning("Instagram token refresh failed: %s", e)
                if float(exp) < time.time():
                    raise
        return sec

    # ------------------------------------------------------------------ #
    # Status
    # ------------------------------------------------------------------ #
    def status(self) -> dict:
        sec = self.load_secrets()
        st: dict[str, Any] = {"name": "instagram", "label": "Instagram", "configured": False,
                              "username": sec.get("username") or "", "mode": "reels",
                              "detail": "", "expires_at": sec.get("user_token_expires_at")}
        if not sec.get("app_id"):
            st["detail"] = t("instagram.need_app")
            return st
        if not (sec.get("page_token") and sec.get("ig_user_id")):
            st["detail"] = t("instagram.need_auth")
            return st
        st["configured"] = True
        exp = sec.get("user_token_expires_at")
        if exp and float(exp) < time.time():
            st["detail"] = t("instagram.expired_reauth")
            st["configured"] = False
        else:
            st["detail"] = t("instagram.detail", page=sec.get('page_name') or '-')
        return st

    # ------------------------------------------------------------------ #
    # Upload (resumable)
    # ------------------------------------------------------------------ #
    def upload(self, video_path: str | Path, caption: str, progress=None) -> dict:
        sec = self._ensure_token()
        token = sec["page_token"]
        ig_id = sec["ig_user_id"]
        video_path = Path(video_path)
        if not video_path.exists():
            raise UploadError(t("instagram.file_missing"), code="missing_file")
        size = video_path.stat().st_size
        caption = (caption or "").strip()[:2200]

        # 1) create a resumable REELS container
        body: dict[str, Any] = {"media_type": "REELS", "upload_type": "resumable", "caption": caption}
        created = self._graph("POST", f"/{self.version}/{ig_id}/media", token=token, json_body=body)
        container_id = created.get("id")
        if not container_id:
            raise UploadError(t("instagram.no_container"), code="bad_response", raw=created)
        upload_uri = created.get("uri") or f"{UPLOAD_HOST}/ig-api-upload/{self.version}/{container_id}"

        # 2) upload the bytes
        if progress:
            progress(1, 2)
        try:
            with open(video_path, "rb") as fh:
                r = requests.post(upload_uri, data=fh, timeout=300, headers={
                    "Authorization": f"OAuth {token}",
                    "offset": "0",
                    "file_size": str(size),
                })
        except requests.RequestException as e:
            raise UploadError(t("instagram.upload_cut", error=e), code="network", retryable=True)
        up = self._parse(r)
        if up.get("success") is False or (up.get("debug_info") and not up.get("success")):
            dbg = up.get("debug_info") or {}
            raise UploadError(t("instagram.rejected_file", message=dbg.get('message') or up),
                              code="upload_failed", raw=up, retryable=bool(dbg.get("retriable")))

        # 3) wait until the container is FINISHED
        if progress:
            progress(2, 2)
        deadline = time.time() + 360
        delay = 3.0
        status_code = ""
        while time.time() < deadline:
            st = self._graph("GET", f"/{self.version}/{container_id}", token=token,
                             params={"fields": "status_code,status"}, timeout=30)
            status_code = st.get("status_code") or ""
            if status_code == "FINISHED" or status_code == "PUBLISHED":
                break
            if status_code in ("ERROR", "EXPIRED"):
                raise UploadError(t("instagram.processing_failed", status=status_code) + (": " + str(st.get("status") or "") if st.get("status") else ""),
                                  code=f"container_{status_code.lower()}", raw=st)
            time.sleep(delay)
            delay = min(10.0, delay + 1.0)
        else:
            raise UploadError(t("instagram.timeout"), code="timeout", retryable=True)

        # 4) publish
        pub = self._graph("POST", f"/{self.version}/{ig_id}/media_publish", token=token,
                          data={"creation_id": container_id}, timeout=60)
        media_id = pub.get("id")
        if not media_id:
            raise UploadError(t("instagram.no_media_id"), code="bad_response", raw=pub)

        # 5) permalink (best effort)
        url = ""
        try:
            pl = self._graph("GET", f"/{self.version}/{media_id}", token=token, params={"fields": "permalink"}, timeout=20)
            url = pl.get("permalink") or ""
        except UploadError:
            pass
        if not url:
            url = f"https://www.instagram.com/reel/{media_id}/"
        return {"post_id": str(media_id), "url": url, "container_id": str(container_id),
                "mode": "reel", "status": "posted", "account": sec.get("username") or ""}
