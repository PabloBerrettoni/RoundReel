"""Check GitHub Releases for a newer RoundReel version.

Runs only when the dashboard asks for /api/update (once at UI startup) and caches
the result in memory; there is no background polling thread.
"""
from __future__ import annotations

import re
import time
from typing import Any

import requests

from . import __version__
from .util import log

GITHUB_REPO = "PabloBerrettoni/RoundReel"
RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases"
LATEST_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
CACHE_SECONDS = 6 * 3600
_CACHE: dict[str, Any] | None = None
_CACHE_AT = 0.0


def parse_version(value: str | None) -> tuple[int, ...]:
    """Parse 'v0.3.1' / '0.3.1-beta' into a comparable numeric tuple."""
    text = str(value or "").strip().lstrip("vV")
    m = re.match(r"^(\d+(?:\.\d+)*)", text)
    if not m:
        return (0,)
    try:
        return tuple(int(part) for part in m.group(1).split("."))
    except ValueError:
        return (0,)


def is_newer(latest: str | None, current: str | None) -> bool:
    a = list(parse_version(latest))
    b = list(parse_version(current))
    n = max(len(a), len(b))
    a += [0] * (n - len(a))
    b += [0] * (n - len(b))
    return tuple(a) > tuple(b)


def check_for_update(*, force: bool = False, current: str | None = None) -> dict[str, Any]:
    global _CACHE, _CACHE_AT
    cur = str(current or __version__)
    now = time.time()
    if not force and _CACHE is not None and (now - _CACHE_AT) < CACHE_SECONDS:
        return dict(_CACHE)

    result: dict[str, Any] = {
        "current": cur,
        "latest": None,
        "update_available": False,
        "tag": None,
        "name": None,
        "html_url": RELEASES_PAGE,
        "download_url": None,
        "published_at": None,
    }
    try:
        r = requests.get(LATEST_API, headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"RoundReel/{cur}",
        }, timeout=4)
        if r.status_code == 200:
            data = r.json() if isinstance(r.json(), dict) else {}
            tag = str(data.get("tag_name") or "").strip()
            latest = tag.lstrip("vV") or None
            assets = data.get("assets") or []
            download_url = None
            for asset in assets:
                if str(asset.get("name") or "").lower() == "roundreel.exe":
                    download_url = asset.get("browser_download_url")
                    break
            result.update({
                "latest": latest,
                "tag": tag or None,
                "name": data.get("name"),
                "html_url": data.get("html_url") or RELEASES_PAGE,
                "download_url": download_url,
                "published_at": data.get("published_at"),
                "update_available": bool(latest and is_newer(latest, cur)),
            })
        elif r.status_code != 404:
            result["error"] = f"GitHub API HTTP {r.status_code}"
    except Exception as e:
        log.debug("Update check failed: %s", e)
        result["error"] = str(e)

    _CACHE = dict(result)
    _CACHE_AT = time.time()
    return dict(result)
