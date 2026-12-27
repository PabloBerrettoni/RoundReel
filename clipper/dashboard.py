"""Local HTTP server for the RoundReel app: JSON API, media streaming and the web UI."""
from __future__ import annotations

import json
import math
import mimetypes
import re
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import APP_NAME, __version__, obs_config
from .ai_titles import generate_title
from .config import PROJECT_DIR, media_path
from .media import highlight_segments, output_dims
from .quota import clips_dir_bytes
from .tiktok_pc import open_tiktok_studio
from .util import is_process_running, log

WEB_DIR = Path(__file__).resolve().parent / "web"

VALID_FORMATS = ("vertical", "horizontal")
VALID_AUDIO = ("game", "mic", "mix", "mix_music")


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
        if path == "/api/ping":
            return self._send_json({"ok": True, "app": APP_NAME})
        if path == "/api/mics":
            selected = obs_config.resolve_mic_device_id(self.ctx.cfg)
            return self._send_json({
                "ok": True,
                "devices": obs_config.list_capture_devices(),
                "selected": selected,
                "selected_name": obs_config.mic_device_name(selected),
                "obs_running": is_process_running("obs64.exe"),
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
            if path == "/api/settings":
                resp: dict = {"ok": True}
                if "max_total_gb" in body:
                    try:
                        v = float(body.get("max_total_gb"))
                    except (TypeError, ValueError):
                        return self._error(400, "Número inválido")
                    if not math.isfinite(v) or v < 0:
                        return self._error(400, "El límite debe ser 0 o mayor")
                    v = min(v, 100000.0)
                    self.ctx.cfg.set_override("clips.max_total_gb", round(v, 2))
                    self.ctx.worker.enqueue({"type": "quota"})
                if "mic_device_id" in body:
                    mic = str(body.get("mic_device_id") or "").strip()
                    if mic != obs_config.MIC_DEFAULT and not obs_config._MIC_ENDPOINT_RE.match(mic):
                        return self._error(400, "Micrófono inválido")
                    self.ctx.cfg.set_override("obs.mic_device_id", mic or obs_config.MIC_DEFAULT)
                    resp["mic_id"] = obs_config.resolve_mic_device_id(self.ctx.cfg)
                    resp["mic_name"] = obs_config.mic_device_name(resp["mic_id"])
                    if is_process_running("obs64.exe"):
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
                            log.warning("No se pudo aplicar el micrófono: %s", e)
                            resp["mic_applied"] = False
                            resp["mic_error"] = str(e)
                resp["quota"] = self.ctx.quota_info()
                return self._send_json(resp)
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

    # -- clip actions ------------------------------------------------------
    def _get_clip_or_404(self, clip_id: str) -> dict | None:
        clip = self.ctx.library.get_clip(clip_id)
        if clip is None:
            self._error(404, "Clip no encontrado")
            return None
        return clip

    def _action_preview(self, clip_id: str, body: dict):
        clip = self._get_clip_or_404(clip_id)
        if clip is None:
            return
        fmt = body.get("format") if body.get("format") in VALID_FORMATS else (clip.get("format") or "vertical")
        audio = body.get("audio") if body.get("audio") in VALID_AUDIO else (clip.get("audio") or "mix")
        key = f"{fmt}:{audio}"
        variants = clip.get("variants") or {}
        var = variants.get(key)
        if var:
            p = media_path(self.ctx.cfg, var.get("file", ""))
            ew, eh, _ = output_dims(self.ctx.cfg.section("clips"), fmt)
            fresh = (var.get("width") == ew and var.get("height") == eh
                     and bool(var.get("highlight_cut")) == bool(clip.get("highlight_cut")))
            if p.exists() and fresh:
                return self._send_json({"ok": True, "ready": True, "url": "/media/" + var["file"],
                                        "key": key})
        if clip.get("render_state") == "error" and body.get("retry") is not True:
            return self._send_json({"ok": True, "ready": False, "key": key,
                                    "error": clip.get("render_error") or "No se pudo renderizar el clip"})
        rec = clip.get("recording")
        if not rec or not media_path(self.ctx.cfg, rec).exists():
            return self._send_json({"ok": False, "error": "La grabación original de este clip ya no está disponible."})
        if is_process_running(str(self.ctx.cfg.get("capture.game_exe", "cs2.exe"))):
            return self._send_json({"ok": True, "ready": False, "key": key,
                                    "error": "Cerrá CS2 para renderizar este clip (así no te baja los FPS)."})
        self.ctx.worker.request_render(clip_id, fmt, audio)
        return self._send_json({"ok": True, "ready": False, "key": key})

    def _action_caption(self, clip_id: str, body: dict):
        clip = self._get_clip_or_404(clip_id)
        if clip is None:
            return
        caption = str(body.get("caption") or "").strip()[:2200]
        if not caption:
            return self._error(400, "El título no puede estar vacío")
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
        """Prepare the chosen clip variant and open TikTok Studio on the PC (web upload)."""
        clip = self._get_clip_or_404(clip_id)
        if clip is None:
            return
        fmt = body.get("format") if body.get("format") in VALID_FORMATS else (clip.get("format") or "vertical")
        audio = body.get("audio") if body.get("audio") in VALID_AUDIO else (clip.get("audio") or "mix")
        caption = str(body.get("caption") or "").strip()[:2200] or (clip.get("caption") or "")
        if not caption:
            return self._error(400, "Escribí un título antes de abrir TikTok Studio")

        def _mut(c: dict):
            c["caption"] = caption
            c["audio"] = audio
            c["format"] = fmt

        self.ctx.library.mutate_clip(clip_id, _mut)
        clip = self.ctx.library.get_clip(clip_id) or clip
        var = (clip.get("variants") or {}).get(f"{fmt}:{audio}")
        if var:
            video = media_path(self.ctx.cfg, var.get("file", ""))
            if video.exists():
                res = open_tiktok_studio(video, caption)
                self.ctx.library.add_history(clip_id, "tiktok_studio", platform="tiktok",
                                             file=str(video), clipboard=bool(res.get("clipboard")))
                clip = self.ctx.library.get_clip(clip_id) or clip
                return self._send_json({"ok": True, "opened": True, "clip": clip, **res})
        # Variant not rendered yet: let the worker render it and then open TikTok Studio.
        self.ctx.worker.enqueue({"type": "studio", "clip_id": clip_id, "format": fmt,
                                 "audio": audio, "caption": caption})
        return self._send_json({"ok": True, "opened": False, "queued": True, "clip": clip})

    def _action_upload(self, clip_id: str, body: dict):
        clip = self._get_clip_or_404(clip_id)
        if clip is None:
            return
        platform = str(body.get("platform") or "").lower()
        if platform not in ("tiktok", "instagram"):
            return self._error(400, "Plataforma inválida")
        fmt = body.get("format") if body.get("format") in VALID_FORMATS else (clip.get("format") or "vertical")
        audio = body.get("audio") if body.get("audio") in VALID_AUDIO else (clip.get("audio") or "mix")
        caption = str(body.get("caption") or "").strip()[:2200] or (clip.get("caption") or "")
        if not caption:
            return self._error(400, "Escribí un título antes de publicar")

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
            return self._error(404, "Clip no encontrado")
        return self._send_json({"ok": True})
