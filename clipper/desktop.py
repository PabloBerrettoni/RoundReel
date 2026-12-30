"""Native desktop window (pywebview + Edge WebView2) with a system tray icon (pystray).

* Clicking the X button hides the window to the system tray; recording keeps running.
* Tray menu: "Abrir RoundReel" (default action: click / double-click) and "Salir" (really quits,
  finalizing any recording in progress).
* If pywebview/pystray aren't available, the app falls back to a chromeless Edge/Chrome window.
"""
from __future__ import annotations

import threading
from pathlib import Path

from . import APP_NAME, APP_USER_MODEL_ID
from .i18n import t
from .util import log

ICON_PATH = Path(__file__).resolve().parent.parent / "assets" / "icon.ico"


def set_windows_app_id() -> None:
    """Give the pythonw.exe process its own Windows taskbar identity (name/icon/grouping)."""
    import sys
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(str(APP_USER_MODEL_ID))
    except Exception as e:
        log.debug("SetCurrentProcessExplicitAppUserModelID: %s", e)


def tray_image():
    try:
        from PIL import Image, ImageDraw
        if ICON_PATH.exists():
            try:
                return Image.open(ICON_PATH).convert("RGBA")
            except Exception:
                pass
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle([2, 2, 62, 62], radius=14, fill=(15, 18, 23, 255), outline=(255, 122, 26, 255), width=4)
        d.rounded_rectangle([17, 17, 47, 47], radius=9, fill=(255, 122, 26, 255))
        d.polygon([(27, 21), (27, 43), (46, 32)], fill=(20, 10, 0, 255))
        return img
    except Exception as e:
        log.debug("tray icon: %s", e)
        return None


class DesktopUI:
    def __init__(self, app, url: str):
        self.app = app
        self.url = url
        self.window = None
        self.tray = None
        self._lock = threading.Lock()
        self._really_closing = False

    @staticmethod
    def available() -> bool:
        try:
            import webview  # noqa: F401
            import pystray  # noqa: F401
            return True
        except Exception as e:
            log.warning("pywebview/pystray no disponibles (%s); uso ventana de navegador", e)
            return False

    # -- callable from any thread -------------------------------------------
    def show(self):
        w = self.window
        if w is None:
            return
        try:
            w.show()
            try:
                w.restore()
            except Exception:
                pass
            try:
                w.on_top = True
                w.on_top = False
            except Exception:
                pass
        except Exception as e:
            log.debug("show window: %s", e)

    def hide(self):
        w = self.window
        if w is None:
            return
        try:
            w.hide()
        except Exception as e:
            log.debug("hide window: %s", e)

    def quit(self):
        """Really close the window (so webview.start returns) and remove the tray icon."""
        self._really_closing = True
        log.info("Desktop: closing window/tray…")
        with self._lock:
            tray, self.tray = self.tray, None
            w, self.window = self.window, None
        if tray is not None:
            try:
                tray.stop()
            except Exception:
                log.exception("tray.stop")
        log.info("Desktop: tray stopped")
        if w is not None:
            try:
                w.destroy()
            except Exception as e:
                log.debug("destroy window: %s", e)
        log.info("Desktop: window destroy requested")

    def notify(self, message: str, title: str = APP_NAME) -> bool:
        """Show a Windows tray notification (safe to call from any thread)."""
        tray = self.tray
        if tray is None:
            return False
        try:
            tray.notify(message, title)
            return True
        except Exception:
            log.exception("tray notify failed")
            return False

    # -- window/tray events --------------------------------------------------
    def _on_closing(self):
        if self._really_closing:
            return True  # real quit: let the window close
        # X button -> hide to tray instead of closing. Return False to cancel the close.
        # Hide from a short timer so the closing handler returns immediately (avoids UI-thread deadlocks).
        threading.Timer(0.05, self._hide_to_tray).start()
        return False

    def _hide_to_tray(self):
        try:
            self.hide()
            tray = self.tray
            if tray is not None:
                try:
                    tray.notify(t("desktop.hide_notify", app=APP_NAME), APP_NAME)
                except Exception:
                    pass
        except Exception:
            log.exception("hide to tray")

    def _build_tray(self):
        import pystray
        img = tray_image()

        def on_open(icon, item):
            self.show()

        def on_open_folder(icon, item):
            try:
                import os
                os.startfile(str(Path(self.app.cfg.clips_dir)))
            except Exception:
                pass

        def on_quit(icon, item):
            self.app.request_shutdown()

        items = [
            pystray.MenuItem(t("desktop.open"), on_open, default=True),
            pystray.MenuItem(t("desktop.open_folder"), on_open_folder),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(t("desktop.quit"), on_quit),
        ]
        self.tray = pystray.Icon("roundreel", img, t("desktop.tray_tip", app=APP_NAME), pystray.Menu(*items))
        self.tray.run_detached()
        log.info("Tray icon ready")

    def open_and_wait(self) -> bool:
        """Show the native window and block until it is destroyed. Returns False if pywebview failed."""
        if not self.available():
            return False
        import webview
        try:
            set_windows_app_id()
            self.window = webview.create_window(
                APP_NAME, self.url, width=1000, height=1040, min_size=(780, 820),
                background_color="#060708", text_select=True, confirm_close=False,
            )
            self.window.events.closing += self._on_closing

            def after_start():
                try:
                    self._build_tray()
                except Exception:
                    log.exception("No se pudo crear el ícono de la bandeja")

            kwargs: dict = {"gui": "edgechromium", "private_mode": False}
            if ICON_PATH.exists():
                kwargs["icon"] = str(ICON_PATH)
            webview.start(after_start, **kwargs)
            return True
        except Exception:
            log.exception("Falló la ventana pywebview; uso el navegador como respaldo")
            self.quit()
            return False
