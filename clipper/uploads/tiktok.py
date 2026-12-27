"""TikTok Content Posting API (Login Kit OAuth + Direct Post / Inbox upload)."""
from __future__ import annotations

import base64
import hashlib
import os
import secrets
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import requests

from .base import BasePlatform, UploadError
from ..util import log

AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"
API_BASE = "https://open.tiktokapis.com"
DEFAULT_SCOPES = "video.publish,video.upload,user.info.basic"


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)  # 86 chars, within 43..128
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    return verifier, challenge


class TikTokPlatform(BasePlatform):
    name = "tiktok"

    # ------------------------------------------------------------------ #
    # OAuth helpers (used by the CLI)
    # ------------------------------------------------------------------ #
    @staticmethod
    def build_authorize_url(client_key: str, redirect_uri: str, scopes: str = DEFAULT_SCOPES) -> tuple[str, str, str]:
        """Returns (url, state, code_verifier)."""
        verifier, challenge = _pkce_pair()
        state = secrets.token_urlsafe(16)
        params = {
            "client_key": client_key,
            "scope": scopes,
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        return AUTH_URL + "?" + urlencode(params), state, verifier

    @staticmethod
    def exchange_code(client_key: str, client_secret: str, code: str, redirect_uri: str,
                      code_verifier: str) -> dict:
        r = requests.post(TOKEN_URL, data={
            "client_key": client_key,
            "client_secret": client_secret,
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
            "code_verifier": code_verifier,
        }, headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=30)
        data = None
        try:
            data = r.json()
        except Exception:
            pass
        if r.status_code >= 400 or not isinstance(data, dict) or "access_token" not in data:
            msg = ""
            if isinstance(data, dict):
                msg = data.get("error_description") or data.get("error") or str(data)[:300]
            raise UploadError(f"TikTok rechazó el código de autorización: {msg or r.text[:300]}",
                              code="oauth_exchange_failed", raw=data)
        return data

    # ------------------------------------------------------------------ #
    # Token handling
    # ------------------------------------------------------------------ #
    def _scopes(self, sec: dict) -> set[str]:
        return set(str(sec.get("scope") or "").replace(",", " ").split())

    def _effective_mode(self, sec: dict) -> str:
        scopes = self._scopes(sec)
        want = str(self.cfg.get("tiktok.mode", "direct") or "direct").lower()
        if want == "direct" and "video.publish" in scopes:
            return "direct"
        if "video.upload" in scopes:
            return "inbox"
        return want

    def _refresh(self, sec: dict) -> dict:
        if not sec.get("refresh_token"):
            raise UploadError("La sesión de TikTok expiró y no hay refresh token.",
                              code="reauth", hint="Volvé a ejecutar: python -m clipper auth tiktok")
        r = requests.post(TOKEN_URL, data={
            "client_key": sec.get("client_key", ""),
            "client_secret": sec.get("client_secret", ""),
            "grant_type": "refresh_token",
            "refresh_token": sec["refresh_token"],
        }, headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=30)
        try:
            data = r.json()
        except Exception:
            data = {}
        if r.status_code >= 400 or "access_token" not in data:
            raise UploadError(
                "No se pudo renovar la sesión de TikTok.",
                code="reauth",
                hint="Volvé a ejecutar: python -m clipper auth tiktok",
            )
        now = time.time()
        sec["access_token"] = data["access_token"]
        sec["access_token_expires_at"] = now + float(data.get("expires_in") or 86400)
        if data.get("refresh_token"):
            sec["refresh_token"] = data["refresh_token"]
        if data.get("refresh_expires_in"):
            sec["refresh_token_expires_at"] = now + float(data["refresh_expires_in"])
        if data.get("scope"):
            sec["scope"] = data["scope"]
        self.save_secrets(sec)
        return sec

    def _ensure_token(self) -> dict:
        sec = self.load_secrets()
        if not sec.get("access_token"):
            raise UploadError("TikTok no está conectado.",
                              code="not_configured",
                              hint="Ejecutá: python -m clipper auth tiktok (ver SETUP-PLATAFORMAS.md)")
        if self._expired(sec.get("access_token_expires_at"), 120) or not sec.get("refresh_token"):
            if sec.get("refresh_token") and not self._expired(sec.get("refresh_token_expires_at"), 0):
                sec = self._refresh(sec)
            elif self._expired(sec.get("access_token_expires_at"), 0):
                raise UploadError("La sesión de TikTok expiró.",
                                  code="reauth", hint="Volvé a ejecutar: python -m clipper auth tiktok")
        return sec

    def _api(self, method: str, path: str, token: str, *, params: dict | None = None,
             json_body: dict | None = None, timeout: float = 60.0) -> dict:
        url = API_BASE + path
        try:
            r = requests.request(method, url, params=params, json=json_body, timeout=timeout,
                                 headers={"Authorization": f"Bearer {token}",
                                          "Content-Type": "application/json; charset=UTF-8"})
        except requests.RequestException as e:
            raise UploadError(f"No se pudo conectar con TikTok: {e}", code="network", retryable=True)
        try:
            body = r.json()
        except Exception:
            body = None
        if r.status_code >= 400:
            err = ((body or {}).get("error") or {}) if isinstance(body, dict) else {}
            code = str(err.get("code") or f"http_{r.status_code}")
            msg = str(err.get("message") or r.text[:300])
            raise UploadError(f"TikTok ({r.status_code}): {msg}", code=code, raw=body,
                              retryable=r.status_code >= 500 or r.status_code == 429 or code == "internal")
        if isinstance(body, dict):
            err = body.get("error") or {}
            code = str(err.get("code") or "ok")
            if code != "ok":
                raise UploadError(f"TikTok: {err.get('message') or code}", code=code, raw=body)
        if not isinstance(body, dict):
            raise UploadError("Respuesta inválida de TikTok", code="bad_response", retryable=True)
        return body

    # ------------------------------------------------------------------ #
    # Status
    # ------------------------------------------------------------------ #
    def status(self) -> dict:
        sec = self.load_secrets()
        st: dict[str, Any] = {"name": "tiktok", "label": "TikTok", "configured": False,
                              "username": sec.get("username") or sec.get("display_name") or "",
                              "mode": "direct", "detail": "", "expires_at": sec.get("access_token_expires_at")}
        scopes = self._scopes(sec)
        if not sec.get("client_key"):
            st["detail"] = "Falta configurar la app de TikTok (python -m clipper auth tiktok)"
            return st
        if not sec.get("access_token") and not sec.get("refresh_token"):
            st["detail"] = "Sin autorizar (python -m clipper auth tiktok)"
            return st
        if sec.get("refresh_token") and self._expired(sec.get("refresh_token_expires_at"), 0) and \
                self._expired(sec.get("access_token_expires_at"), 0):
            st["detail"] = "Sesión vencida: volvé a autorizar"
            return st
        mode = self._effective_mode(sec)
        st["mode"] = mode
        if mode == "direct":
            st["configured"] = True
            st["detail"] = "Publicación directa (requiere app auditada por TikTok)"
        elif mode == "inbox":
            st["configured"] = True
            st["detail"] = "Borradores: el clip llega a tu bandeja de TikTok y lo publicás desde la app"
        else:
            st["detail"] = "El token no tiene los permisos video.publish / video.upload"
            return st
        try:
            info = self._api("POST", "/v2/post/publish/creator_info/query/", sec["access_token"], json_body={}, timeout=15)
            data = info.get("data") or {}
            if data.get("creator_nickname"):
                st["username"] = data.get("creator_username") or st["username"]
                st["display_name"] = data.get("creator_nickname")
            st["privacy_options"] = data.get("privacy_level_options") or []
        except UploadError as e:
            if e.code in ("access_token_invalid",):
                st["detail"] = "Token inválido o vencido"
            else:
                st["detail"] = st["detail"]  # keep, connectivity hiccup shouldn't disconnect
        return st

    # ------------------------------------------------------------------ #
    # Upload
    # ------------------------------------------------------------------ #
    @staticmethod
    def _chunk_plan(size: int) -> tuple[int, int]:
        if size <= 64 * 1024 * 1024:
            return size, 1
        chunk = 10 * 1024 * 1024
        return chunk, max(1, size // chunk)

    def _source_info(self, size: int) -> dict:
        chunk, count = self._chunk_plan(size)
        return {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk, "total_chunk_count": count}

    def _upload_chunks(self, upload_url: str, video_path: Path, size: int, progress=None) -> None:
        chunk, count = self._chunk_plan(size)
        with open(video_path, "rb") as f:
            for i in range(count):
                first = i * chunk
                last = (first + chunk - 1) if i < count - 1 else (size - 1)
                length = last - first + 1
                f.seek(first)
                data = f.read(length)
                if len(data) != length:
                    raise UploadError("No se pudo leer el video completo para subirlo", code="read_error")
                r = requests.put(upload_url, data=data, timeout=180, headers={
                    "Content-Type": "video/mp4",
                    "Content-Length": str(length),
                    "Content-Range": f"bytes {first}-{last}/{size}",
                })
                if progress:
                    progress(i + 1, count)
                if r.status_code not in (200, 201, 206):
                    raise UploadError(
                        f"TikTok rechazó el chunk {i + 1}/{count} (HTTP {r.status_code}): {r.text[:200]}",
                        code=f"upload_http_{r.status_code}", retryable=r.status_code >= 500 or r.status_code == 429)
                if r.status_code == 206 and i == count - 1 and count > 1:
                    pass  # some servers answer 206 for the last partial chunk; poll will tell

    def _wait_status(self, token: str, publish_id: str, *, expect_inbox: bool,
                     timeout: float = 150.0) -> dict:
        deadline = time.time() + timeout
        delay = 2.0
        last = {}
        while time.time() < deadline:
            body = self._api("POST", "/v2/post/publish/status/fetch/", token,
                             json_body={"publish_id": publish_id}, timeout=30)
            data = body.get("data") or {}
            last = data
            status = data.get("status")
            if expect_inbox and status == "SEND_TO_USER_INBOX":
                return data
            if status == "PUBLISH_COMPLETE":
                return data
            if status == "FAILED":
                reason = data.get("fail_reason") or "unknown"
                raise UploadError(f"TikTok falló al publicar: {reason}", code=str(reason), raw=data,
                                  retryable=reason in ("internal", "video_pull_failed", "picture_pull_failed"))
            time.sleep(delay)
            delay = min(6.0, delay + 0.5)
        raise UploadError(f"TikTok sigue procesando el video ({last.get('status')}); revisá tu perfil en la app.",
                          code="timeout", retryable=True, raw=last)

    def upload(self, video_path: str | Path, caption: str, progress=None) -> dict:
        sec = self._ensure_token()
        token = sec["access_token"]
        video_path = Path(video_path)
        if not video_path.exists():
            raise UploadError("El archivo del clip no existe", code="missing_file")
        size = video_path.stat().st_size
        if size <= 0:
            raise UploadError("El archivo del clip está vacío", code="empty_file")
        scopes = self._scopes(sec)
        pref_mode = str(self.cfg.get("tiktok.mode", "direct") or "direct").lower()
        caption = (caption or "").strip()[:2200]

        if pref_mode == "direct":
            if "video.publish" not in scopes:
                if "video.upload" in scopes:
                    return self._upload_inbox(sec, video_path, size, progress)
                raise UploadError("El token de TikTok no tiene el permiso video.publish.",
                                  code="scope_not_authorized",
                                  hint="Volvé a autorizar incluyendo video.publish (o usá mode='inbox').")
            try:
                return self._upload_direct(sec, video_path, size, caption)
            except UploadError as e:
                unaudited = e.code in ("unaudited_client_can_only_post_to_private_accounts",)
                if unaudited and self.cfg.get("tiktok.fallback_to_inbox", True) and "video.upload" in scopes:
                    log.warning("TikTok direct post refused (unaudited app); falling back to inbox draft")
                    res = self._upload_inbox(sec, video_path, size, progress)
                    res["fallback_from"] = "direct_unaudited"
                    return res
                if unaudited:
                    raise UploadError(
                        "TikTok rechazó la publicación pública porque tu app todavía no pasó la auditoría de Content Posting.",
                        code=e.code,
                        hint=("Podés aplicar a la auditoría en developers.tiktok.com → Content Posting API, "
                              "o poner mode = \"inbox\" en config.toml y autorizar con video.upload para mandar borradores."),
                        raw=e.raw)
                if e.code == "privacy_level_option_mismatch":
                    raise UploadError(f"TikTok no permite el nivel de privacidad configurado ({self.cfg.get('tiktok.privacy_level')}).",
                                      code=e.code, hint="Revisá tiktok.privacy_level en config.toml.", raw=e.raw)
                raise
        return self._upload_inbox(sec, video_path, size, progress)

    def _upload_direct(self, sec: dict, video_path: Path, size: int, caption: str) -> dict:
        token = sec["access_token"]
        info = self._api("POST", "/v2/post/publish/creator_info/query/", token, json_body={}, timeout=30)
        data = info.get("data") or {}
        nickname = data.get("creator_nickname") or ""
        options = data.get("privacy_level_options") or ["SELF_ONLY"]
        wanted = str(self.cfg.get("tiktok.privacy_level", "PUBLIC_TO_EVERYONE") or "PUBLIC_TO_EVERYONE")
        if wanted not in options:
            raise UploadError(
                f"TikTok no ofrece el nivel '{wanted}' para esta cuenta (opciones: {', '.join(options)}).",
                code="privacy_level_option_mismatch", raw=data)
        post_info = {
            "title": caption,
            "privacy_level": wanted,
            "disable_duet": bool(self.cfg.get("tiktok.disable_duet", False)),
            "disable_comment": bool(self.cfg.get("tiktok.disable_comment", False)),
            "disable_stitch": bool(self.cfg.get("tiktok.disable_stitch", False)),
            "video_cover_timestamp_ms": 1000,
            "brand_content_toggle": False,
            "brand_organic_toggle": False,
        }
        body = {"post_info": post_info, "source_info": self._source_info(size)}
        init = self._api("POST", "/v2/post/publish/video/init/", token, json_body=body, timeout=30)
        d = init.get("data") or {}
        publish_id, upload_url = d.get("publish_id"), d.get("upload_url")
        if not publish_id or not upload_url:
            raise UploadError("TikTok no devolvió la URL de subida", code="bad_response", raw=init)
        self._upload_chunks(upload_url, video_path, size)
        status = self._wait_status(token, publish_id, expect_inbox=False)
        ids = status.get("publicaly_available_post_id") or status.get("publically_available_post_id") or []
        post_id = str(ids[0]) if ids else publish_id
        username = sec.get("username") or ""
        url = f"https://www.tiktok.com/@{username}/video/{post_id}" if username and ids else ""
        return {"post_id": post_id, "publish_id": publish_id, "url": url, "mode": "direct",
                "privacy": wanted, "account": nickname, "status": "posted"}

    def _upload_inbox(self, sec: dict, video_path: Path, size: int, progress=None) -> dict:
        token = sec["access_token"]
        body = {"source_info": self._source_info(size)}
        init = self._api("POST", "/v2/post/publish/inbox/video/init/", token, json_body=body, timeout=30)
        d = init.get("data") or {}
        publish_id, upload_url = d.get("publish_id"), d.get("upload_url")
        if not publish_id or not upload_url:
            raise UploadError("TikTok no devolvió la URL de subida (inbox)", code="bad_response", raw=init)
        self._upload_chunks(upload_url, video_path, size, progress)
        status = self._wait_status(token, publish_id, expect_inbox=True)
        return {"post_id": publish_id, "publish_id": publish_id, "url": "", "mode": "inbox",
                "privacy": "draft", "status": status.get("status") or "SEND_TO_USER_INBOX",
                "note": "El clip quedó en tu bandeja de TikTok: abrí la app y tocá Publicar."}
