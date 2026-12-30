"""PC fallback for Instagram: open Instagram with the caption copied and the clip selected."""
from __future__ import annotations

import subprocess
import sys
import webbrowser
from pathlib import Path

from .tiktok_pc import copy_to_clipboard

INSTAGRAM_UPLOAD_URL = "https://www.instagram.com/"


def open_instagram_pc(video_path: str | Path, caption: str = "") -> dict:
    """Open Instagram in the browser, copy the caption and reveal the clip in Explorer.

    Works without Meta API credentials (useful when the Graph API is blocked or the
    account is not connected); the user drags the clip into Instagram's Create/Reel dialog.
    """
    video = Path(video_path).resolve()
    result = {"clipboard": False, "browser": False, "explorer": False, "file": str(video)}
    if caption:
        result["clipboard"] = copy_to_clipboard(caption)
    try:
        result["browser"] = bool(webbrowser.open(INSTAGRAM_UPLOAD_URL, new=2))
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
