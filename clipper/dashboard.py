"""Local HTTP server for the RoundReel app: JSON API, media streaming and the web UI."""
from __future__ import annotations

import json
import math
import mimetypes
import os
import re
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import APP_NAME, __version__, obs_config, obs_manager
from .ai_titles import _resolve_api_key, generate_title
from .config import PROJECT_DIR, media_path
from .i18n import get_language, messages as i18n_messages, normalize_lang, set_language, t
from .media import RESOLUTIONS, highlight_segments, normalize_resolution, output_dims
from .quota import clips_dir_bytes
from .instagram_pc import open_instagram_pc
from .tiktok_pc import open_tiktok_studio
from .uploads.base import UploadError
from .uploads.tiktok import DEFAULT_SCOPES, TikTokPlatform
from .uploads.youtube import DEFAULT_SCOPES as YOUTUBE_SCOPES, YouTubePlatform, default_redirect_uri as youtube_redirect_uri
from .util import is_process_running, log

WEB_DIR = Path(__file__).resolve().parent / "web"

VALID_FORMATS = ("vertical", "horizontal")
VALID_AUDIO = ("game", "mic", "mix", "mix_music")


def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return False


def _render_blocked(cfg) -> bool:
    """Rendering is blocked while CS2 runs unless clips.render_in_game is enabled."""
    if _as_bool(cfg.get("clips.render_in_game", False)):
        return False
    return is_process_running(str(cfg.get("capture.game_exe", "cs2.exe")))


def _fresh_variant_path(cfg, clip: dict, fmt: str, audio: str):
    """Absolute path of an up-to-date cached variant, or None if it must be rendered."""
    var = (clip.get("variants") or {}).get(f"{fmt}:{audio}")
    if not var:
        return None
    p = media_path(cfg, var.get("file", ""))
    ew, eh, _ = output_dims(cfg.section("clips"), fmt)
    fresh = (var.get("width") == ew and var.get("height") == eh
             and bool(var.get("highlight_cut")) == bool(clip.get("highlight_cut")))
    return p if (p.exists() and fresh) else None

YOUTUBE_CALLBACK_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>RoundReel - YouTube</title>
<style>body{background:#0b0f14;color:#e9eef5;font-family:Segoe UI,Arial,sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;padding:24px}
.card{max-width:560px;background:#121821;border:1px solid rgba(255,122,26,.4);border-radius:18px;padding:26px 28px;line-height:1.55}
h1{font-size:20px;margin:0 0 10px;color:#ff9a4a}b{color:#fff}code{background:#0a0e13;padding:2px 6px;border-radius:6px}</style></head>
<body><div class="card"><h1>YouTube authorization received</h1>
<p>Copy the <b>full URL</b> from your browser's address bar (it contains <code>code=...</code>)
and paste it into <b>RoundReel &rarr; Accounts &amp; AI &rarr; YouTube Shorts &rarr; Finish connection</b>.</p>
<p>You can close this tab afterwards.</p></div></body></html>"""


class PlatformStatusCache:
    """Cached platform connection status (avoids hammering the platform APIs on every poll)."""

    def __init__(self, uploads, max_age: float = 30.0):
        self.uploads = uploads
        self.max_age = max_age
        self._data: dict = {}
        self._at = 0.0
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._first = threading.Event()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="platform-status", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                data = self.uploads.status()
                with self._lock:
                    self._data = data
                    self._at = time.time()
            except Exception as e:
                log.debug("platform status refresh failed: %s", e)
            self._first.set()
            self._event.wait(self.max_age if self.max_age else 30.0)
            self._event.clear()

    def get(self, force: bool = False) -> dict:
        if force:
            self._event.set()
        with self._lock:
            if self._data:
                return self._data
        self._first.wait(5.0)
        with self._lock:
            return self._data

    def refresh(self, data: dict) -> None:
        with self._lock:
            self._data = data
            self._at = time.time()
        self._event.set()

    def stop(self) -> None:
        self._stop.set()
        self._event.set()


class Dashboard:
    def __init__(self, cfg, library, engine, worker, uploads, *, on_app_closed=None, on_quit=None,
                 on_show_window=None):
        self.cfg = cfg
        self.library = library
        self.engine = engine
        self.worker = worker
        self.uploads = uploads
        self.on_app_closed = on_app_closed
        self.on_quit = on_quit
        self.on_show_window = on_show_window
        self.platform_cache = PlatformStatusCache(uploads)
        self.tiktok_oauth: dict | None = None
        self.youtube_oauth: dict | None = None
        self.httpd: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.last_ui_seen = time.time()
        self.started_at = time.time()
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ #
    # Server lifecycle
    # ------------------------------------------------------------------ #
    def start(self) -> bool:
        host = str(self.cfg.get("app.dashboard_host", "127.0.0.1"))
        port = int(self.cfg.get("app.dashboard_port", 8765))
        dash = self

        class Handler(ApiHandler):
            ctx = dash

        try:
            self.httpd = ThreadingHTTPServer((host, port), Handler)
            self.httpd.daemon_threads = True
        except OSError as e:
            log.error("Dashboard port %s:%s unavailable: %s", host, port, e)
            self.httpd = None
            return False
        self.platform_cache.start()
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       kwargs={"poll_interval": 0.25}, name="dashboard", daemon=True)
        self.thread.start()
        log.info("Dashboard on http://%s:%s", host, port)
        return True

    def stop(self) -> None:
        try:
            self.platform_cache.stop()
        except Exception:
            pass
        if self.httpd is not None:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass

    @property
    def url(self) -> str:
        host = str(self.cfg.get("app.dashboard_host", "127.0.0.1"))
        port = int(self.cfg.get("app.dashboard_port", 8765))
        return f"http://{host}:{port}/"

    # ------------------------------------------------------------------ #
    # State
    # ------------------------------------------------------------------ #
    def build_state(self, force_platforms: bool = False) -> dict:
        # Always show the newest clips first (sessions may finish processing out of order).
        clips = sorted(self.library.all_clips(),
                       key=lambda c: float(c.get("created_at") or 0), reverse=True)
        out_clips = []
        for c in clips:
            variants = c.get("variants") or {}
            segs = highlight_segments(c, self.cfg.section("clips")) if c.get("highlight_cut") else None
            out_clips.append({
                "id": c.get("id"), "session_id": c.get("session_id"), "title": c.get("title"),
                "kind": c.get("kind"), "kills_count": c.get("kills_count"),
                "headshots": c.get("headshots"), "weapon": c.get("weapon"),
                "map": c.get("map"), "mode": c.get("mode"), "score": c.get("score"),
                "player_won": c.get("player_won"), "round": c.get("round"),
                "duration": c.get("duration"), "created_at": c.get("created_at"),
                "highlight_cut": bool(c.get("highlight_cut")),
                "highlight_duration": round(sum(d for _, d in segs), 3) if segs else None,
                "thumb": c.get("thumb"), "caption": c.get("caption"),
                "audio": c.get("audio") or "mix", "format": c.get("format") or "vertical",
                "status": c.get("status"), "render_state": c.get("render_state"),
                "render_error": c.get("render_error"),
                "variants": {k: {"file": v.get("file"), "rendered_at": v.get("rendered_at")}
                             for k, v in variants.items()},
                "platforms": c.get("platforms") or [], "post_results": c.get("post_results") or {},
                "source_deleted": bool(c.get("source_deleted")), "skipped": bool(c.get("skipped")),
                "approved": bool(c.get("approved")),
            })
        try:
            free_gb = round(shutil_free_gb(self.cfg), 1)
        except Exception:
            free_gb = None
        quota = self.quota_info()
        return {
            "ok": True,
            "app": APP_NAME,
            "version": __version__,
            "language": get_language(),
            "capture_mode": obs_config.normalize_capture_mode(self.cfg.get("obs.capture_mode", "game")),
            "resolution": normalize_resolution(self.cfg.get("clips.resolution", "1080p")),
            "render_in_game": _as_bool(self.cfg.get("clips.render_in_game", False)),
            "record_community": _as_bool(self.cfg.get("capture.record_community", False)),
            "record_extra": _as_bool(self.cfg.get("capture.record_extra", False)),
            "now": time.time(),
            "engine": self.engine.get_status(),
            "platforms": self.platform_cache.get(force=force_platforms),
            "clips": out_clips,
            "sessions": self.library.all_sessions()[:30],
            "worker": {"pending": self.worker.pending(), "current": self.worker.current()},
            "storage": {"free_gb": free_gb, "media_dir": str(self.cfg.media_dir)},
            "quota": quota,
            "defaults": {"audio": "mix", "format": str(self.cfg.get("clips.video_mode", "vertical")),
                         "music_available": bool(self.cfg.get("audio.music_file")) and Path(str(self.cfg.get("audio.music_file"))).exists()},
        }

    def quota_info(self) -> dict:
        used = clips_dir_bytes(self.cfg.clips_dir)
        return {
            "max_gb": float(self.cfg.get("clips.max_total_gb", 0) or 0),
            "used_bytes": used,
            "used_gb": round(used / (1024 ** 3), 3),
        }

    def integrations_payload(self) -> dict:
        """Non-sensitive view of AI / TikTok / Instagram / YouTube configuration."""
        cfg = self.cfg
        ai = cfg.section("ai")
        try:
            tt_sec = self.uploads.get("tiktok").load_secrets()
        except Exception:
            tt_sec = {}
        try:
            ig_sec = self.uploads.get("instagram").load_secrets()
        except Exception:
            ig_sec = {}
        try:
            yt_sec = self.uploads.get("youtube").load_secrets()
        except Exception:
            yt_sec = {}
        return {
            "language": get_language(),
            "ai": {
                "api_base": str(ai.get("api_base") or ""),
                "model": str(ai.get("model") or ""),
                "has_key": bool(_resolve_api_key(ai)),
            },
            "tiktok": {
                "client_key": str(tt_sec.get("client_key") or ""),
                "redirect_uri": str(tt_sec.get("redirect_uri") or "https://localhost/callback"),
                "has_secret": bool(tt_sec.get("client_secret")),
                "has_token": bool(tt_sec.get("access_token") or tt_sec.get("refresh_token")),
                "mode": str(cfg.get("tiktok.mode", "direct") or "direct"),
            },
            "instagram": {
                "app_id": str(ig_sec.get("app_id") or ""),
                "page_id": str(ig_sec.get("page_id") or ""),
                "has_secret": bool(ig_sec.get("app_secret")),
                "has_token": bool(ig_sec.get("user_token") or ig_sec.get("page_token")),
                "username": str(ig_sec.get("username") or ""),
                "page_name": str(ig_sec.get("page_name") or ""),
            },
            "youtube": {
                "client_id": str(yt_sec.get("client_id") or ""),
                "redirect_uri": str(yt_sec.get("redirect_uri") or youtube_redirect_uri(cfg)),
                "has_secret": bool(yt_sec.get("client_secret")),
                "has_token": bool(yt_sec.get("access_token") or yt_sec.get("refresh_token")),
                "privacy_status": str(cfg.get("youtube.privacy_status", "public") or "public"),
                "channel_title": str(yt_sec.get("channel_title") or ""),
            },
            "platforms": self.platform_cache.get(force=False),
        }

    def refresh_platform_status(self) -> dict:
        data = self.uploads.status()
        self.platform_cache.refresh(data)
        return data


def shutil_free_gb(cfg) -> float:
    import shutil
    return shutil.disk_usage(cfg.media_dir).free / (1024 ** 3)


class ApiHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    ctx: Dashboard = None  # set in subclass

    # -- low level helpers ---------------------------------------------------
    def log_message(self, fmt, *args):
        pass

    def _headers(self, code: int, ctype: str, length: int, extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def _send_json(self, obj: dict, code: int = 200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._headers(code, "application/json; charset=utf-8", len(body))
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _send_empty(self, code: int = 204, extra: dict | None = None):
        self.send_response(code)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _send_html(self, html: str, code: int = 200):
        body = html.encode("utf-8")
        self._headers(code, "text/html; charset=utf-8", len(body))
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _error(self, code: int, message: str):
        self._send_json({"ok": False, "error": message}, code=code)

    def _read_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        if length > 2 * 1024 * 1024:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _path(self) -> tuple[str, dict]:
        u = urlparse(self.path)
        return unquote(u.path), parse_qs(u.query)

    # -- routing -------------------------------------------------------------
    def do_GET(self):
        self.ctx.last_ui_seen = time.time()
        try:
            return self._do_get_inner()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except Exception as e:
            log.exception("GET %s failed", self.path)
            try:
                self._error(500, str(e))
            except Exception:
                pass

    def _do_get_inner(self):
        path, query = self._path()
        if path == "/" or path == "/index.html":
            return self._serve_static("index.html")
        if path.startswith("/static/"):
            return self._serve_static(path[len("/static/"):])
        if path == "/favicon.ico":
            return self._serve_static("favicon.ico")
        if path == "/oauth/youtube/callback":
            # Google redirects here after consent. We keep the URL intact so the user can
            # copy it into RoundReel (paste flow); this page only shows instructions.
            return self._send_html(YOUTUBE_CALLBACK_HTML)
        if path == "/mcp":
            # MCP uses POST /mcp (stateless Streamable HTTP). We do not offer an SSE stream.
            return self._send_empty(405, {"Allow": "POST"})
        if path == "/api/update":
            from .updates import check_for_update
            force = query.get("force", ["0"])[0] in ("1", "true")
            return self._send_json({"ok": True, **check_for_update(force=force)})
        if path == "/api/ping":
            return self._send_json({"ok": True, "app": APP_NAME})
        if path == "/api/i18n":
            lang = normalize_lang(query.get("lang", [get_language()])[0])
            return self._send_json({"ok": True, "lang": lang, "messages": i18n_messages(lang)})
        if path == "/api/integrations":
            return self._send_json({"ok": True, **self.ctx.integrations_payload()})
        if path == "/api/mics":
            selected = obs_config.resolve_mic_device_id(self.ctx.cfg)
            return self._send_json({
                "ok": True,
                "devices": obs_config.list_capture_devices(),
                "selected": selected,
                "selected_name": obs_config.mic_device_name(selected),
                "obs_running": obs_manager.obs_is_running(self.ctx.cfg),
            })
        if path == "/api/state":
            force = (query.get("force_platforms", ["0"])[0] in ("1", "true"))
            return self._send_json(self.ctx.build_state(force_platforms=force))
        if path.startswith("/media/"):
            return self._serve_media(path[len("/media/"):])
        return self._error(404, "not found")

    def do_POST(self):
        self.ctx.last_ui_seen = time.time()
        try:
            path, _ = self._path()
            body = self._read_json()
            if path == "/mcp":
                # Stateless MCP (Model Context Protocol) over Streamable HTTP.
                # Lazy import: no module/thread/process exists while MCP is not used.
                from .mcp_server import handle_rpc
                resp = handle_rpc(self.ctx, body)
                if resp is None:
                    return self._send_empty(202)
                return self._send_json(resp)
            if path == "/api/app_closed":
                if self.ctx.on_app_closed:
                    threading.Thread(target=self.ctx.on_app_closed, daemon=True).start()
                return self._send_json({"ok": True})
            if path == "/api/quit":
                if self.ctx.on_quit:
                    threading.Thread(target=self.ctx.on_quit, daemon=True).start()
                return self._send_json({"ok": True})
            if path == "/api/show_window":
                if self.ctx.on_show_window:
                    threading.Thread(target=self.ctx.on_show_window, daemon=True).start()
                return self._send_json({"ok": True, "has_window": bool(self.ctx.on_show_window)})
            if path == "/api/open_folder":
                which = str(body.get("folder") or "clips").strip().lower()
                target = {
                    "clips": self.ctx.cfg.clips_dir,
                    "media": self.ctx.cfg.media_dir,
                    "sessions": self.ctx.cfg.sessions_dir,
                    "data": self.ctx.cfg.data_dir,
                }.get(which)
                if target is None:
                    return self._error(400, t("api.invalid_folder"))
                try:
                    target.mkdir(parents=True, exist_ok=True)
                    if os.name == "nt":
                        os.startfile(str(target))  # type: ignore[attr-defined]
                    else:
                        webbrowser.open(target.as_uri())
                except Exception as e:
                    return self._error(500, str(e))
                return self._send_json({"ok": True, "path": str(target)})
            if path == "/api/integrations/ai":
                return self._save_ai_settings(body)
            if path == "/api/auth/instagram":
                return self._auth_instagram(body)
            if path == "/api/auth/tiktok/start":
                return self._auth_tiktok_start(body)
            if path == "/api/auth/tiktok/complete":
                return self._auth_tiktok_complete(body)
            if path == "/api/auth/youtube/start":
                return self._auth_youtube_start(body)
            if path == "/api/auth/youtube/complete":
                return self._auth_youtube_complete(body)
            if path == "/api/update/open":
                from .updates import check_for_update
                info = check_for_update()
                url = info.get("html_url") or "https://github.com/PabloBerrettoni/RoundReel/releases"
                try:
                    webbrowser.open(url, new=2)
                except Exception as e:
                    return self._error(500, str(e))
                return self._send_json({"ok": True, "url": url})
            if path == "/api/settings":
                resp: dict = {"ok": True}
                if "max_total_gb" in body:
                    try:
                        v = float(body.get("max_total_gb"))
                    except (TypeError, ValueError):
                        return self._error(400, t("api.invalid_number"))
                    if not math.isfinite(v) or v < 0:
                        return self._error(400, t("api.limit_nonneg"))
                    v = min(v, 100000.0)
                    self.ctx.cfg.set_override("clips.max_total_gb", round(v, 2))
                    self.ctx.worker.enqueue({"type": "quota"})
                if "mic_device_id" in body:
                    mic = str(body.get("mic_device_id") or "").strip()
                    if mic != obs_config.MIC_DEFAULT and not obs_config._MIC_ENDPOINT_RE.match(mic):
                        return self._error(400, t("api.invalid_mic"))
                    old_mic = obs_config.resolve_mic_device_id(self.ctx.cfg)
                    new_mic = mic or obs_config.MIC_DEFAULT
                    self.ctx.cfg.set_override("obs.mic_device_id", new_mic)
                    resp["mic_id"] = obs_config.resolve_mic_device_id(self.ctx.cfg)
                    resp["mic_name"] = obs_config.mic_device_name(resp["mic_id"])
                    if new_mic == old_mic:
                        resp["mic_applied"] = False
                        resp["mic_changed"] = False
                    elif obs_manager.obs_is_running(self.ctx.cfg):
                        resp["mic_needs_obs_restart"] = True
                        resp["mic_applied"] = False
                    else:
                        try:
                            exists, changed, _want = obs_config.sync_mic_to_scene(self.ctx.cfg)
                            if not exists:
                                obs_config.install_obs_config(self.ctx.cfg)
                                exists = True
                            resp["mic_applied"] = bool(exists)
                            resp["mic_changed"] = bool(changed)
                        except Exception as e:
                            log.warning("Could not apply microphone: %s", e)
                            resp["mic_applied"] = False
                            resp["mic_error"] = str(e)
                if "capture_mode" in body:
                    cap = str(body.get("capture_mode") or "").strip().lower()
                    if cap not in obs_config.CAPTURE_MODES:
                        return self._error(400, t("api.invalid_capture"))
                    old_cap = obs_config.normalize_capture_mode(self.ctx.cfg.get("obs.capture_mode", "game"))
                    self.ctx.cfg.set_override("obs.capture_mode", cap)
                    resp["capture_mode"] = cap
                    if cap == old_cap:
                        resp["capture_applied"] = False
                        resp["capture_changed"] = False
                    elif obs_manager.obs_is_running(self.ctx.cfg):
                        resp["capture_needs_obs_restart"] = True
                        resp["capture_applied"] = False
                    else:
                        try:
                            exists, changed, _mode = obs_config.sync_capture_to_scene(self.ctx.cfg)
                            if not exists:
                                obs_config.install_obs_config(self.ctx.cfg)
                                exists = True
                            resp["capture_applied"] = bool(exists)
                            resp["capture_changed"] = bool(changed)
                        except Exception as e:
                            log.warning("Could not apply capture mode: %s", e)
                            resp["capture_applied"] = False
                            resp["capture_error"] = str(e)
                if "resolution" in body:
                    res = str(body.get("resolution") or "").strip().lower()
                    if res not in RESOLUTIONS:
                        return self._error(400, t("api.invalid_resolution"))
                    self.ctx.cfg.set_override("clips.resolution", res)
                    resp["resolution"] = res
                if "render_in_game" in body:
                    val = _as_bool(body.get("render_in_game"))
                    self.ctx.cfg.set_override("clips.render_in_game", val)
                    resp["render_in_game"] = val
                if "record_community" in body:
                    val = _as_bool(body.get("record_community"))
                    self.ctx.cfg.set_override("capture.record_community", val)
                    resp["record_community"] = val
                if "record_extra" in body:
                    val = _as_bool(body.get("record_extra"))
                    self.ctx.cfg.set_override("capture.record_extra", val)
                    resp["record_extra"] = val
                if "language" in body:
                    old_lang = get_language()
                    lang = normalize_lang(body.get("language"))
                    self.ctx.cfg.set_override("app.language", lang)
                    set_language(lang)
                    try:
                        self.ctx.refresh_platform_status()
                    except Exception:
                        pass
                    resp["language"] = lang
                    resp["language_changed"] = (lang != old_lang)
                resp["quota"] = self.ctx.quota_info()
                return self._send_json(resp)
            if path == "/api/clips/delete":
                raw_ids = body.get("ids")
                if not isinstance(raw_ids, list):
                    return self._error(400, t("api.invalid_ids"))
                ids: list[str] = []
                for raw in raw_ids[:1000]:
                    if isinstance(raw, str) and raw and raw not in ids:
                        ids.append(raw)
                deleted = [cid for cid in ids if self.ctx.worker.delete_clip(cid)]
                return self._send_json({"ok": True, "deleted": deleted, "count": len(deleted)})
            m = re.match(r"^/api/clip/([^/]+)/(preview|caption|ai_title|upload|studio|highlight|delete)$", path)
            if not m:
                return self._error(404, "not found")
            clip_id, action = m.group(1), m.group(2)
            fn = getattr(self, "_action_" + action)
            return fn(clip_id, body)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as e:
            log.exception("POST %s failed", self.path)
            try:
                self._error(500, str(e))
            except Exception:
                pass

    # -- static + media ------------------------------------------------------
    def _serve_static(self, rel: str):
        p = (WEB_DIR / rel).resolve()
        if not p.is_relative_to(WEB_DIR.resolve()) or not p.is_file():
            return self._error(404, "not found")
        ctype = mimetypes.guess_type(str(p))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        data = p.read_bytes()
        self._headers(200, ctype, len(data))
        self.wfile.write(data)

    def _serve_media(self, rel: str):
        base = Path(self.ctx.cfg.media_dir).resolve()
        p = (base / rel.replace("\\", "/").lstrip("/")).resolve()
        if not p.is_relative_to(base) or not p.is_file():
            return self._error(404, "not found")
        size = p.stat().st_size
        ctype = mimetypes.guess_type(str(p))[0] or "application/octet-stream"
        start, end, status = 0, size - 1, 200
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            spec = rng[6:].split(",")[0].strip()
            try:
                a, b = spec.split("-", 1)
                if a == "":
                    length = int(b)
                    start = max(0, size - length)
                else:
                    start = int(a)
                    end = int(b) if b else size - 1
                if start < 0 or start >= size or end < start:
                    raise ValueError
                end = min(end, size - 1)
                status = 206
            except Exception:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            with open(p, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(128 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return  # browser cancelled/seeked the video: normal

    # -- credentials / integrations -----------------------------------------
    def _save_ai_settings(self, body: dict):
        base = str(body.get("api_base") or "").strip()
        model = str(body.get("model") or "").strip()
        key = str(body.get("api_key") or "").strip()
        if len(base) > 500 or len(model) > 200 or len(key) > 500:
            return self._error(400, t("api.invalid_number"))
        if base and not (base.startswith("http://") or base.startswith("https://")):
            return self._error(400, t("api.invalid_ai_base"))
        cfg = self.ctx.cfg
        cfg.set_override("ai.api_base", base)
        cfg.set_override("ai.model", model)
        if key:
            cfg.set_override("ai.api_key", key)
        elif body.get("clear_key"):
            cfg.set_override("ai.api_key", "")
        ai = self.ctx.integrations_payload()["ai"]
        return self._send_json({"ok": True, "message": t("api.ai_saved"), "ai": ai})

    def _auth_instagram(self, body: dict):
        plat = self.ctx.uploads.get("instagram")
        sec = plat.load_secrets()
        app_id = str(body.get("app_id") or "").strip() or str(sec.get("app_id") or "")
        app_secret = str(body.get("app_secret") or "").strip() or str(sec.get("app_secret") or "")
        token = str(body.get("token") or "").strip()
        page_id = str(body.get("page_id") or "").strip() or str(sec.get("page_id") or "")
        if not (app_id and app_secret and token):
            return self._error(400, t("api.instagram_required"))
        version = str(self.ctx.cfg.get("instagram.api_version", "v23.0") or "v23.0")
        try:
            data = plat.build_secrets_from_short_token(token, app_id, app_secret, version, page_id=page_id or None)
        except UploadError as e:
            return self._error(400, e.user_message())
        except Exception as e:
            return self._error(400, str(e))
        sec.update(data)
        sec["api_version"] = version
        plat.save_secrets(sec)
        fresh = self.ctx.refresh_platform_status()
        return self._send_json({"ok": True, "message": t("creds.ig_connected"),
                                "platform": fresh.get("instagram"), "platforms": fresh})

    def _auth_tiktok_start(self, body: dict):
        plat = self.ctx.uploads.get("tiktok")
        sec = plat.load_secrets()
        client_key = str(body.get("client_key") or "").strip() or str(sec.get("client_key") or "")
        client_secret = str(body.get("client_secret") or "").strip() or str(sec.get("client_secret") or "")
        redirect_uri = (str(body.get("redirect_uri") or "").strip()
                        or str(sec.get("redirect_uri") or "https://localhost/callback"))
        scopes = str(body.get("scopes") or sec.get("scopes") or DEFAULT_SCOPES)
        mode = str(body.get("mode") or "").strip().lower()
        if mode in ("direct", "inbox"):
            self.ctx.cfg.set_override("tiktok.mode", mode)
        if not (client_key and client_secret):
            return self._error(400, t("api.tiktok_start_required"))
        try:
            url, state, verifier = TikTokPlatform.build_authorize_url(client_key, redirect_uri, scopes)
        except Exception as e:
            return self._error(400, str(e))
        sec.update({"client_key": client_key, "client_secret": client_secret,
                    "redirect_uri": redirect_uri, "scopes": scopes})
        plat.save_secrets(sec)
        self.ctx.tiktok_oauth = {
            "state": state, "verifier": verifier, "client_key": client_key,
            "client_secret": client_secret, "redirect_uri": redirect_uri,
            "scopes": scopes, "at": time.time(),
        }
        try:
            opened = bool(webbrowser.open(url, new=2))
        except Exception:
            opened = False
        return self._send_json({"ok": True, "auth_url": url, "redirect_uri": redirect_uri, "opened": opened})

    def _auth_tiktok_complete(self, body: dict):
        pasted = str(body.get("redirect") or body.get("url") or body.get("code") or "").strip()
        if not pasted:
            return self._error(400, t("api.tiktok_redirect_required"))
        pending = getattr(self.ctx, "tiktok_oauth", None)
        if not isinstance(pending, dict) or time.time() - float(pending.get("at") or 0) > 1200:
            return self._error(400, t("api.tiktok_no_pending"))
        code = pasted
        if "code=" in pasted or "error=" in pasted or pasted.startswith("http"):
            qs = parse_qs(urlparse(pasted).query)
            if qs.get("error"):
                detail = (qs.get("error_description") or qs.get("error") or ["error"])[0]
                return self._error(400, t("tiktok.oauth_rejected", msg=detail))
            code = (qs.get("code") or [""])[0]
        if not code:
            return self._error(400, t("api.tiktok_redirect_required"))
        plat = self.ctx.uploads.get("tiktok")
        try:
            data = TikTokPlatform.exchange_code(pending["client_key"], pending["client_secret"], code,
                                                pending["redirect_uri"], pending["verifier"])
        except UploadError as e:
            return self._error(400, e.user_message())
        except Exception as e:
            return self._error(400, str(e))
        now = time.time()
        sec = plat.load_secrets()
        sec.update({
            "client_key": pending["client_key"], "client_secret": pending["client_secret"],
            "redirect_uri": pending["redirect_uri"], "scopes": pending["scopes"],
            "access_token": data["access_token"],
            "access_token_expires_at": now + float(data.get("expires_in") or 86400),
            "refresh_token": data.get("refresh_token"),
            "refresh_token_expires_at": now + float(data.get("refresh_expires_in") or 31536000),
            "open_id": data.get("open_id"),
            "scope": data.get("scope") or pending["scopes"],
            "token_type": data.get("token_type"),
        })
        plat.save_secrets(sec)
        self.ctx.tiktok_oauth = None
        fresh = self.ctx.refresh_platform_status()
        return self._send_json({"ok": True, "message": t("creds.tt_connected"),
                                "platform": fresh.get("tiktok"), "platforms": fresh})

    def _auth_youtube_start(self, body: dict):
        plat = self.ctx.uploads.get("youtube")
        sec = plat.load_secrets()
        client_id = str(body.get("client_id") or "").strip() or str(sec.get("client_id") or "")
        client_secret = str(body.get("client_secret") or "").strip() or str(sec.get("client_secret") or "")
        redirect_uri = (str(body.get("redirect_uri") or "").strip()
                        or str(sec.get("redirect_uri") or youtube_redirect_uri(self.ctx.cfg)))
        privacy = str(body.get("privacy_status") or "").strip().lower()
        if privacy in ("public", "unlisted", "private"):
            self.ctx.cfg.set_override("youtube.privacy_status", privacy)
        if not (client_id and client_secret):
            return self._error(400, t("api.youtube_start_required"))
        try:
            url, state = YouTubePlatform.build_authorize_url(client_id, redirect_uri, YOUTUBE_SCOPES)
        except Exception as e:
            return self._error(400, str(e))
        sec.update({"client_id": client_id, "client_secret": client_secret,
                    "redirect_uri": redirect_uri, "scopes": YOUTUBE_SCOPES})
        plat.save_secrets(sec)
        self.ctx.youtube_oauth = {
            "state": state, "client_id": client_id, "client_secret": client_secret,
            "redirect_uri": redirect_uri, "scopes": YOUTUBE_SCOPES, "at": time.time(),
        }
        try:
            opened = bool(webbrowser.open(url, new=2))
        except Exception:
            opened = False
        return self._send_json({"ok": True, "auth_url": url, "redirect_uri": redirect_uri, "opened": opened})

    def _auth_youtube_complete(self, body: dict):
        pasted = str(body.get("redirect") or body.get("url") or body.get("code") or "").strip()
        if not pasted:
            return self._error(400, t("api.youtube_redirect_required"))
        pending = getattr(self.ctx, "youtube_oauth", None)
        if not isinstance(pending, dict) or time.time() - float(pending.get("at") or 0) > 1200:
            return self._error(400, t("api.youtube_no_pending"))
        code = pasted
        if "code=" in pasted or "error=" in pasted or pasted.startswith("http"):
            qs = parse_qs(urlparse(pasted).query)
            if qs.get("error"):
                detail = (qs.get("error_description") or qs.get("error") or ["error"])[0]
                return self._error(400, t("youtube.oauth_rejected", msg=detail))
            code = (qs.get("code") or [""])[0]
        if not code:
            return self._error(400, t("api.youtube_redirect_required"))
        plat = self.ctx.uploads.get("youtube")
        try:
            data = YouTubePlatform.exchange_code(pending["client_id"], pending["client_secret"],
                                                 code, pending["redirect_uri"])
        except UploadError as e:
            return self._error(400, e.user_message())
        except Exception as e:
            return self._error(400, str(e))
        now = time.time()
        sec = plat.load_secrets()
        sec.update({
            "client_id": pending["client_id"], "client_secret": pending["client_secret"],
            "redirect_uri": pending["redirect_uri"], "scopes": pending["scopes"],
            "access_token": data["access_token"],
            "access_token_expires_at": now + float(data.get("expires_in") or 3600),
            "refresh_token": data.get("refresh_token") or sec.get("refresh_token"),
            "scope": data.get("scope") or pending["scopes"],
            "token_type": data.get("token_type"),
        })
        try:
            info = YouTubePlatform.fetch_channel(sec["access_token"])
            sec.update({k: v for k, v in info.items() if v})
        except Exception as e:
            log.warning("YouTube channel lookup failed: %s", e)
        plat.save_secrets(sec)
        self.ctx.youtube_oauth = None
        fresh = self.ctx.refresh_platform_status()
        return self._send_json({"ok": True, "message": t("creds.yt_connected"),
                                "platform": fresh.get("youtube"), "platforms": fresh})

    # -- clip actions ------------------------------------------------------
    def _get_clip_or_404(self, clip_id: str) -> dict | None:
        clip = self.ctx.library.get_clip(clip_id)
        if clip is None:
            self._error(404, t("api.clip_not_found"))
            return None
        return clip

    def _action_preview(self, clip_id: str, body: dict):
        clip = self._get_clip_or_404(clip_id)
        if clip is None:
            return
        fmt = body.get("format") if body.get("format") in VALID_FORMATS else (clip.get("format") or "vertical")
        audio = body.get("audio") if body.get("audio") in VALID_AUDIO else (clip.get("audio") or "mix")
        key = f"{fmt}:{audio}"
        var = (clip.get("variants") or {}).get(key)
        if _fresh_variant_path(self.ctx.cfg, clip, fmt, audio) is not None:
            return self._send_json({"ok": True, "ready": True, "url": "/media/" + var["file"],
                                    "key": key})
        if clip.get("render_state") == "error" and body.get("retry") is not True:
            return self._send_json({"ok": True, "ready": False, "key": key,
                                    "error": clip.get("render_error") or t("api.render_failed_default")})
        rec = clip.get("recording")
        if not rec or not media_path(self.ctx.cfg, rec).exists():
            return self._send_json({"ok": False, "error": t("api.recording_unavailable")})
        if _render_blocked(self.ctx.cfg):
            return self._send_json({"ok": True, "ready": False, "key": key,
                                    "error": t("api.cs2_running_render_blocked")})
        self.ctx.worker.request_render(clip_id, fmt, audio)
        return self._send_json({"ok": True, "ready": False, "key": key})

    def _action_caption(self, clip_id: str, body: dict):
        clip = self._get_clip_or_404(clip_id)
        if clip is None:
            return
        caption = str(body.get("caption") or "").strip()[:2200]
        if not caption:
            return self._error(400, t("api.caption_required"))
        c = self.ctx.library.update_clip(clip_id, caption=caption)
        return self._send_json({"ok": True, "caption": c.get("caption") if c else caption})

    def _action_ai_title(self, clip_id: str, body: dict):
        clip = self._get_clip_or_404(clip_id)
        if clip is None:
            return
        current = str(body.get("current") or clip.get("caption") or "")
        extra = str(body.get("context") or "").strip()[:300]
        res = generate_title(self.ctx.cfg, clip, current=current, context=extra or None)
        return self._send_json({"ok": True, "caption": res.get("caption"), "source": res.get("source")})

    def _action_highlight(self, clip_id: str, body: dict):
        """Enable/disable the tight highlight cut for this clip (re-rendered on demand)."""
        clip = self._get_clip_or_404(clip_id)
        if clip is None:
            return
        enabled = body.get("enabled")
        enabled = (not bool(clip.get("highlight_cut"))) if enabled is None else bool(enabled)

        def _mut(c: dict):
            c["highlight_cut"] = enabled
            c["variants"] = {}
            c["render_state"] = None
            c["render_error"] = None

        clip = self.ctx.library.mutate_clip(clip_id, _mut) or clip
        # Drop cached renders so the next preview/upload uses the new (trimmed/full) cut.
        clip_dir = Path(self.ctx.cfg.clips_dir) / clip_id
        try:
            if clip_dir.is_dir():
                for pattern in ("*.mp4", "*.part.mp4"):
                    for f in clip_dir.glob(pattern):
                        try:
                            f.unlink()
                        except OSError:
                            pass
        except OSError:
            pass
        self.ctx.library.add_history(clip_id, "highlight_cut", enabled=enabled)
        segs = highlight_segments(clip, self.ctx.cfg.section("clips")) if enabled else None
        return self._send_json({
            "ok": True,
            "highlight_cut": enabled,
            "highlight_duration": round(sum(d for _, d in segs), 3) if segs else None,
            "clip": self.ctx.library.get_clip(clip_id),
        })

    def _action_studio(self, clip_id: str, body: dict):
        """Prepare the chosen clip variant and open TikTok Studio or Instagram on the PC."""
        clip = self._get_clip_or_404(clip_id)
        if clip is None:
            return
        platform = str(body.get("platform") or "tiktok").strip().lower()
        if platform not in ("tiktok", "instagram"):
            return self._error(400, t("api.platform_invalid"))
        fmt = body.get("format") if body.get("format") in VALID_FORMATS else (clip.get("format") or "vertical")
        audio = body.get("audio") if body.get("audio") in VALID_AUDIO else (clip.get("audio") or "mix")
        caption = str(body.get("caption") or "").strip()[:2200] or (clip.get("caption") or "")
        if not caption:
            return self._error(400, t("api.title_required_studio"))
        if _fresh_variant_path(self.ctx.cfg, clip, fmt, audio) is None and _render_blocked(self.ctx.cfg):
            return self._error(400, t("api.cs2_running_render_blocked"))

        def _mut(c: dict):
            c["caption"] = caption
            c["audio"] = audio
            c["format"] = fmt

        self.ctx.library.mutate_clip(clip_id, _mut)
        clip = self.ctx.library.get_clip(clip_id) or clip
        video = _fresh_variant_path(self.ctx.cfg, clip, fmt, audio)
        if video is not None:
            if platform == "instagram":
                res = open_instagram_pc(video, caption)
                event = "instagram_manual"
            else:
                res = open_tiktok_studio(video, caption)
                event = "tiktok_studio"
            self.ctx.library.add_history(clip_id, event, platform=platform,
                                         file=str(video), clipboard=bool(res.get("clipboard")))
            clip = self.ctx.library.get_clip(clip_id) or clip
            return self._send_json({"ok": True, "opened": True, "platform": platform,
                                    "clip": clip, **res})
        # Variant not rendered yet: let the worker render it and then open the PC upload page.
        self.ctx.worker.enqueue({"type": "studio", "clip_id": clip_id, "format": fmt,
                                 "audio": audio, "caption": caption, "platform": platform})
        return self._send_json({"ok": True, "opened": False, "queued": True,
                                "platform": platform, "clip": clip})

    def _action_upload(self, clip_id: str, body: dict):
        clip = self._get_clip_or_404(clip_id)
        if clip is None:
            return
        platform = str(body.get("platform") or "").lower()
        if platform not in ("tiktok", "instagram", "youtube"):
            return self._error(400, t("api.platform_invalid"))
        fmt = body.get("format") if body.get("format") in VALID_FORMATS else (clip.get("format") or "vertical")
        audio = body.get("audio") if body.get("audio") in VALID_AUDIO else (clip.get("audio") or "mix")
        caption = str(body.get("caption") or "").strip()[:2200] or (clip.get("caption") or "")
        if not caption:
            return self._error(400, t("api.title_required_publish"))
        # Only block when the worker would have to render the variant while CS2 is running.
        if _fresh_variant_path(self.ctx.cfg, clip, fmt, audio) is None and _render_blocked(self.ctx.cfg):
            return self._error(400, t("api.cs2_running_render_blocked"))

        def _mut(c: dict):
            c["caption"] = caption
            c["audio"] = audio
            c["format"] = fmt
            plats = list(c.get("platforms") or [])
            if platform not in plats:
                plats.append(platform)
            c["platforms"] = plats
            c["approved"] = True
            c.setdefault("post_results", {})[platform] = {"status": "pending", "at": time.time()}

        self.ctx.library.mutate_clip(clip_id, _mut)
        self.ctx.worker.enqueue({"type": "publish", "clip_id": clip_id, "platform": platform,
                                 "format": fmt, "audio": audio, "caption": caption})
        return self._send_json({"ok": True, "clip": self.ctx.library.get_clip(clip_id)})

    def _action_delete(self, clip_id: str, body: dict):
        ok = self.ctx.worker.delete_clip(clip_id)
        if not ok:
            return self._error(404, t("api.clip_not_found"))
        return self._send_json({"ok": True})
