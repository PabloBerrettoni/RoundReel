"""Desktop app entry point: local server + recorder + app window.

Only runs while the user opens the app (desktop shortcut / `python -m clipper app`).
Nothing is installed to run at Windows startup and nothing is hooked into CS2's launch.
When the app window is closed, the app finalizes any recording and exits.
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from . import APP_NAME, __version__
from .config import Config, media_path
from .i18n import t
from .dashboard import Dashboard
from .engine import Engine
from .gsi_server import GsiServer
from .library import Library
from .uploads.manager import UploadManager
from .util import atomic_write_json, ensure_dir, log, popen_low_priority, read_json, setup_logging
from .worker import Worker


def _http_json(url: str, timeout: float = 1.5):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def _http_post_json(url: str, data: dict | None = None, timeout: float = 1.5):
    try:
        req = urllib.request.Request(url, data=json.dumps(data or {}).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def _find_browser() -> str | None:
    env = os.environ
    cands: list[Path] = []
    for base in (env.get("ProgramFiles(x86)"), env.get("ProgramFiles"), env.get("LOCALAPPDATA")):
        if not base:
            continue
        b = Path(base)
        cands += [
            b / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            b / "Google" / "Chrome" / "Application" / "chrome.exe",
            b / "Chromium" / "Application" / "chrome.exe",
            b / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
        ]
    for c in cands:
        if c.exists():
            return str(c)
    return None


def open_app_window(url: str, size: tuple[int, int] = (980, 1020)) -> bool:
    """Open the UI in a dedicated chromeless browser app window (falls back to default browser)."""
    browser = _find_browser()
    if browser:
        try:
            args = [browser, f"--app={url}", f"--window-size={size[0]},{size[1]}"]
            popen_low_priority(args)
            return True
        except Exception as e:
            log.warning("Could not open app window with %s: %s", browser, e)
    try:
        webbrowser.open(url)
        return True
    except Exception as e:
        log.warning("Could not open browser: %s", e)
        return False


def show_error_box(title: str, text: str) -> None:
    """Windows message box for errors when running without a console (pythonw)."""
    try:
        if sys.platform == "win32":
            ctypes.windll.user32.MessageBoxW(0, text, title, 0x10)
    except Exception:
        pass


class Cs2ClipsApp:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.library: Library | None = None
        self.uploads: UploadManager | None = None
        self.worker: Worker | None = None
        self.engine: Engine | None = None
        self.dash: Dashboard | None = None
        self.gsi: GsiServer | None = None
        self.desktop = None
        self.on_show_window_cb = None
        self.shutdown_event = threading.Event()
        self._app_closed_at: float | None = None
        self._shut = False
        self._lock = threading.Lock()
        self.pid_path = Path(cfg.data_dir) / "app.pid"

    # ------------------------------------------------------------------ #
    def start_services(self) -> bool:
        cfg = self.cfg
        ensure_dir(cfg.data_dir)
        ensure_dir(cfg.secrets_dir)
        ensure_dir(cfg.sessions_dir)
        ensure_dir(cfg.clips_dir)
        self.library = Library(Path(cfg.data_dir) / "library.json")
        self.uploads = UploadManager(cfg)
        self.worker = Worker(cfg, self.library, self.uploads)
        self.engine = Engine(cfg, self.library, self.worker)
        self.engine.alert_cb = self._alert_user
        self.dash = Dashboard(cfg, self.library, self.engine, self.worker, self.uploads,
                              on_app_closed=self._on_app_closed, on_quit=self.request_shutdown,
                              on_show_window=self._on_show_window)
        if not self.dash.start():
            return False
        try:
            from . import obs_manager
            if obs_manager.managed_enabled(cfg) and not obs_manager.managed_obs_ready(cfg):
                self.engine.obs_setup = {"active": True, "state": "starting", "progress": 0,
                                         "message": t("setup.obs_preparing")}
        except Exception:
            pass
        self.worker.start()
        self.worker.enqueue({"type": "quota"})
        self.engine.start()
        self._enqueue_unprocessed_sessions()
        gsi_cfg = cfg.section("gsi")
        self.gsi = GsiServer(str(gsi_cfg.get("host", "127.0.0.1")), int(gsi_cfg.get("port", 32123)),
                             str(gsi_cfg.get("token", "") or ""), self.engine.on_gsi)
        if not self.gsi.start():
            self.engine.gsi_error = t("api.gsi_port_busy", port=gsi_cfg.get('port'), error=self.gsi.last_error)
        try:
            atomic_write_json(self.pid_path, {"pid": os.getpid(), "started_at": time.time(), "version": __version__})
        except Exception:
            pass
        log.info("%s %s started (pid %s)", APP_NAME, __version__, os.getpid())
        return True

    def _enqueue_unprocessed_sessions(self) -> None:
        """Process recordings left unprocessed by a crash, kill or mid-match app restart."""
        if self.worker is None or self.library is None:
            return
        sdir = Path(self.cfg.data_dir) / "sessions"
        if not sdir.is_dir():
            return
        for f in sorted(sdir.glob("*.json")):
            try:
                meta = read_json(f, None)
                if not isinstance(meta, dict):
                    continue
                if meta.get("status") not in ("recorded", "interrupted"):
                    continue
                rec = meta.get("recording")
                if not rec or not media_path(self.cfg, str(rec)).exists():
                    continue
                sid = str(meta.get("id") or "")
                if not sid:
                    continue
                log.info("Recovering unprocessed session %s (status=%s)", sid, meta.get("status"))
                self.worker.enqueue({"type": "process_session", "session_id": sid})
            except Exception as e:
                log.debug("Could not inspect session file %s: %s", f, e)

    def start_managed_obs_setup(self) -> None:
        """Download/configure the managed portable OBS in the background with UI progress."""
        if self.engine is not None:
            self.engine.obs_error = None
            self.engine.obs_setup = {"active": True, "state": "starting", "progress": 0,
                                     "message": t("setup.obs_preparing")}
        threading.Thread(target=self._managed_obs_setup_worker, name="obs-setup",
                         daemon=True).start()

    def _set_obs_setup(self, state: str, progress: int, message: str, active: bool = True) -> None:
        if self.engine is not None:
            self.engine.obs_setup = {"active": bool(active), "state": state,
                                     "progress": int(progress), "message": message}

    def _managed_obs_setup_worker(self) -> None:
        from . import obs_manager
        from .installer import auto_prepare

        last = [0.0]

        def progress(done: int, total: int, phase: str) -> None:
            now = time.time()
            if phase == "downloading":
                pct = int(done * 100 / total) if total else 0
                if now - last[0] < 0.4 and pct < 100:
                    return
                last[0] = now
                self._set_obs_setup("downloading", pct, t("setup.obs_downloading", pct=pct))
            elif phase == "extracting":
                if now - last[0] >= 0.4 or last[0] == 0.0:
                    last[0] = now
                    self._set_obs_setup("extracting", 100, t("setup.obs_extracting"))
            elif phase == "configuring":
                self._set_obs_setup("configuring", 100, t("setup.obs_configuring"))
            elif phase == "connecting":
                last[0] = now
                self._set_obs_setup("downloading", 0, t("setup.obs_preparing"))

        ok, msg = obs_manager.install_managed_obs(self.cfg, progress)
        if ok:
            self._set_obs_setup("configuring", 100, t("setup.obs_configuring"))
            try:
                res = auto_prepare(self.cfg)
            except Exception as e:
                log.exception("OBS setup after download failed")
                res = {"obs_ok": False, "obs_warning": t("setup.obs_config_failed", error=e)}
            if self.engine is not None:
                self.engine.obs_error = res.get("obs_warning")
            self._set_obs_setup("ready", 100, t("setup.obs_ready"), active=False)
            self._alert_user(APP_NAME, t("setup.obs_ready_notify"))
            log.info("Managed portable OBS ready: %s", msg)
            return

        log.warning("Managed OBS download/install failed: %s", msg)
        # Fall back to a user-installed OBS if one exists (legacy config).
        try:
            res = auto_prepare(self.cfg, force_system_obs=True)
        except Exception as e:
            log.exception("Fallback auto_prepare failed")
            res = {"obs_ok": False, "obs_warning": t("setup.obs_config_failed", error=e)}
        if res.get("obs_ok"):
            if self.engine is not None:
                self.engine.obs_error = None
            note = t("setup.obs_fallback_system", error=msg)
            self._set_obs_setup("fallback", 0, note, active=False)
            self._alert_user(APP_NAME, note)
        else:
            err = t("setup.obs_download_failed", error=msg)
            if self.engine is not None:
                self.engine.obs_error = err
            self._set_obs_setup("error", 0, err, active=False)
            self._alert_user(APP_NAME, err)

    def _alert_user(self, title: str, message: str) -> None:
        """Show a tray notification for critical warnings (e.g. GSI not arriving)."""
        log.warning("ALERT: %s - %s", title, message)
        desktop = self.desktop
        if desktop is not None:
            try:
                desktop.notify(message, title)
            except Exception:
                log.exception("Could not show tray notification")

    # ------------------------------------------------------------------ #
    def _on_app_closed(self) -> None:
        # Only used in browser-window fallback mode (pywebview hiding to tray does NOT unload the page).
        if self.shutdown_event.is_set():
            return
        if self.desktop is not None and getattr(self.desktop, "window", None) is not None:
            return
        with self._lock:
            if self._app_closed_at is None:
                self._app_closed_at = time.time()
                log.info("App window closed; waiting for grace period…")

    def _on_show_window(self) -> None:
        cb = self.on_show_window_cb
        if cb is not None:
            try:
                cb()
            except Exception:
                log.exception("show window")

    def request_shutdown(self) -> None:
        self.shutdown_event.set()

    def run(self) -> None:
        while not self.shutdown_event.is_set():
            with self._lock:
                closed_at = self._app_closed_at
            if closed_at is not None and self.dash is not None:
                # A reload also fires pagehide; if the UI polls again, cancel the shutdown.
                if self.dash.last_ui_seen > closed_at + 0.4:
                    with self._lock:
                        self._app_closed_at = None
                    log.info("UI came back (reload?); shutdown cancelled")
                elif time.time() - closed_at > 7.0:
                    log.info("App window gone; shutting down")
                    break
            time.sleep(0.2)
        self.shutdown()

    def shutdown(self) -> None:
        with self._lock:
            if self._shut:
                return
            self._shut = True
        log.info("Closing %s…", APP_NAME)
        try:
            if self.desktop is not None:
                self.desktop.quit()
        except Exception:
            pass
        try:
            if self.engine is not None:
                self.engine.shutdown(timeout=120.0)
        except Exception:
            log.exception("engine shutdown")
        try:
            if self.worker is not None:
                self.worker.stop(timeout=120.0)
        except Exception:
            log.exception("worker stop")
        try:
            if self.gsi is not None:
                self.gsi.stop()
        except Exception:
            pass
        try:
            if self.dash is not None:
                self.dash.stop()
        except Exception:
            pass
        try:
            pid = read_json(self.pid_path, {}) or {}
            if int(pid.get("pid") or 0) == os.getpid():
                self.pid_path.unlink(missing_ok=True)
        except Exception:
            pass
        log.info("%s closed", APP_NAME)


def app_url(cfg: Config) -> str:
    return f"http://{cfg.get('app.dashboard_host', '127.0.0.1')}:{int(cfg.get('app.dashboard_port', 8765))}/"


def run_app(open_window: bool = True) -> int:
    """Start (or focus the already-running) RoundReel app."""
    cfg = Config()
    ensure_dir(cfg.data_dir)
    setup_logging(cfg.data_dir, str(cfg.get("app.log_level", "INFO")), console=sys.stdout is not None)
    base = app_url(cfg)

    # Already running? Show its window again (works for the native tray window and the browser fallback).
    ping = _http_json(base + "api/ping", timeout=1.0)
    if isinstance(ping, dict) and ping.get("ok"):
        log.info("%s is already running; showing its window", APP_NAME)
        if open_window:
            res = _http_post_json(base + "api/show_window", {})
            if not (isinstance(res, dict) and res.get("has_window")):
                open_app_window(base)
        return 0

    # Zero-install onboarding: OBS profile/scene/WebSocket + CS2 GSI config.
    setup_result: dict = {}
    try:
        from .installer import auto_prepare
        setup_result = auto_prepare(cfg)
        log.info("Auto-setup: %s", "; ".join(setup_result.get("messages") or []) or "nothing to do")
    except Exception:
        log.exception("auto_prepare failed")
        setup_result = {"warnings": [t("api.auto_setup_failed")], "obs_warning": t("api.auto_setup_failed")}

    app = Cs2ClipsApp(cfg)
    if not app.start_services():
        msg = t("api.port_busy", app=APP_NAME, port=cfg.get('app.dashboard_port', 8765),
                log=Path(cfg.data_dir) / 'logs' / 'clipper.log')
        log.error(msg)
        if sys.stdout is None:
            show_error_box(APP_NAME, msg)
        return 1
    if app.engine is not None:
        if setup_result.get("obs_needs_download"):
            app.start_managed_obs_setup()
        elif setup_result.get("obs_warning"):
            app.engine.obs_error = setup_result["obs_warning"]
        if setup_result.get("gsi_warning"):
            app.engine.gsi_error = setup_result["gsi_warning"]
            app.engine.gsi_install_pending = True

    if open_window:
        # Preferred: native window (WebView2) with a tray icon; closing the window hides it to the tray.
        from .desktop import DesktopUI
        desktop = DesktopUI(app, base)
        app.desktop = desktop
        if desktop.available():
            app.on_show_window_cb = desktop.show

            def _watch_shutdown():
                app.shutdown_event.wait()
                desktop.quit()

            threading.Thread(target=_watch_shutdown, name="ui-watchdog", daemon=True).start()
            used = desktop.open_and_wait()
            if used:
                app.request_shutdown()
                app.shutdown()
                return 0
            # pywebview failed: remove tray/window and fall back to a browser app window
            app.on_show_window_cb = None
            try:
                desktop.quit()
            except Exception:
                pass
        open_app_window(base)
    else:
        log.info("Running without a window (Ctrl+C to stop)")
    try:
        app.run()
    except KeyboardInterrupt:
        app.request_shutdown()
        app.shutdown()
    return 0
