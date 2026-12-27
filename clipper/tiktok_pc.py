"""PC fallback for TikTok: open TikTok Studio with the caption copied and the clip selected."""
from __future__ import annotations

import ctypes
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

TIKTOK_STUDIO_URL = "https://www.tiktok.com/tiktokstudio/upload"


def copy_to_clipboard(text: str) -> bool:
    """Copy plain text to the system clipboard (Win32 API, no external deps)."""
    if not text:
        return False
    if sys.platform == "win32":
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            user32.OpenClipboard.argtypes = [ctypes.c_void_p]
            user32.OpenClipboard.restype = ctypes.c_bool
            user32.EmptyClipboard.restype = ctypes.c_bool
            user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
            user32.SetClipboardData.restype = ctypes.c_void_p
            user32.CloseClipboard.restype = ctypes.c_bool
            kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
            kernel32.GlobalAlloc.restype = ctypes.c_void_p
            kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalLock.restype = ctypes.c_void_p
            kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalUnlock.restype = ctypes.c_bool
            kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
            kernel32.GlobalFree.restype = ctypes.c_void_p

            opened = False
            for _ in range(12):
                if user32.OpenClipboard(None):
                    opened = True
                    break
                time.sleep(0.025)
            if not opened:
                return False
            try:
                user32.EmptyClipboard()
                data = (str(text) + "\0").encode("utf-16-le")
                GMEM_MOVEABLE = 0x0002
                CF_UNICODETEXT = 13
                handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
                if not handle:
                    return False
                ptr = kernel32.GlobalLock(handle)
                if not ptr:
                    kernel32.GlobalFree(handle)
                    return False
                ctypes.memmove(ptr, data, len(data))
                kernel32.GlobalUnlock(handle)
                if not user32.SetClipboardData(CF_UNICODETEXT, handle):
                    kernel32.GlobalFree(handle)
                    return False
                return True
            finally:
                user32.CloseClipboard()
        except Exception:
            pass
    # Non-Windows fallback: tkinter
    try:
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        root.clipboard_clear()
        root.clipboard_append(str(text))
        root.update()
        root.destroy()
        return True
    except Exception:
        return False


def open_tiktok_studio(video_path: str | Path, caption: str = "") -> dict:
    """Open TikTok Studio upload on the PC, copy the caption and select the clip in Explorer."""
    video = Path(video_path).resolve()
    result = {"clipboard": False, "browser": False, "explorer": False, "file": str(video)}
    if caption:
        result["clipboard"] = copy_to_clipboard(caption)
    try:
        result["browser"] = bool(webbrowser.open(TIKTOK_STUDIO_URL, new=2))
    except Exception:
        result["browser"] = False
    try:
        if sys.platform == "win32":
            subprocess.Popen(
                ["explorer.exe", f"/select,{video}"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(video)])
        else:
            subprocess.Popen(["xdg-open", str(video.parent)])
        result["explorer"] = True
    except Exception:
        result["explorer"] = False
    return result
