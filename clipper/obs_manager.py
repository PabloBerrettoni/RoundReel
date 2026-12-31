"""Managed portable OBS: download/extract, isolated config, process helpers.

RoundReel owns its own portable OBS installation (official Windows x64 ZIP) and runs it with
``--portable`` so its profile/scenes/WebSocket config live inside RoundReel's folder. This
avoids depending on a user-installed OBS and its global config.
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import socket
import tempfile
import time
import uuid
import zipfile
from pathlib import Path
from typing import Callable

from .config import is_frozen
from .util import atomic_write_text, kill_process, list_processes, log, read_json

# Pinned fallback if the GitHub API is unavailable/rate-limited.
OBS_ZIP_FALLBACK = (
    "https://github.com/obsproject/obs-studio/releases/download/33.1.0/"
    "OBS-Studio-33.1.0-Windows-x64.zip"
)
OBS_ZIP_API = "https://api.github.com/repos/obsproject/obs-studio/releases/latest"

ProgressCb = Callable[[int, int, str], None] | None


def managed_obs_root(cfg) -> Path:
    env = os.environ.get("ROUNDREEL_OBS_DIR")
    if env:
        return Path(os.path.expandvars(os.path.expanduser(env)))
    home = os.environ.get("ROUNDREEL_HOME")
    if home:
        return Path(os.path.expandvars(os.path.expanduser(home))) / "obs-portable"
    if is_frozen():
        # Portable exe: beside the exe (data dir parent). Normal exe: %LOCALAPPDATA%\RoundReel.
        return Path(cfg.data_dir).parent / "obs-portable"
    # Source checkout: keep the ~600 MB OBS tree out of OneDrive / the repo.
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "RoundReel" / "obs-portable"


def managed_obs_config_dir(cfg) -> Path:
    return managed_obs_root(cfg) / "config" / "obs-studio"


def managed_obs_exe(cfg) -> Path:
    return managed_obs_root(cfg) / "bin" / "64bit" / "obs64.exe"


def managed_obs_ready(cfg) -> bool:
    return managed_obs_exe(cfg).is_file()


def is_managed_obs_exe(cfg, exe) -> bool:
    try:
        return Path(exe).resolve() == managed_obs_exe(cfg).resolve()
    except Exception:
        return False


def managed_enabled(cfg) -> bool:
    val = cfg.get("obs.managed", True)
    if isinstance(val, str):
        return val.strip().lower() not in ("0", "false", "no", "off")
    return bool(val)


# --------------------------------------------------------------------------- #
# WebSocket port/password (isolated config)
# --------------------------------------------------------------------------- #
def port_in_use(port: int) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.25)
            return s.connect_ex(("127.0.0.1", int(port))) == 0
    except OSError:
        return False


def free_port(preferred: int = 4456) -> int:
    candidates = [preferred] + list(range(preferred + 1, preferred + 30)) + [0]
    for port in candidates:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", int(port)))
                return int(s.getsockname()[1])
        except OSError:
            continue
    return preferred


def ensure_managed_ws_config(cfg, *, running: bool = False) -> dict:
    """Ensure the isolated portable OBS has WebSocket enabled on a free local port."""
    from . import obs_config

    path = obs_config.obs_ws_config_path()
    data = read_json(path, None)
    if not isinstance(data, dict):
        data = {
            "alerts_enabled": False,
            "auth_required": True,
            "first_load": False,
            "server_enabled": True,
            "server_password": uuid.uuid4().hex[:16],
            "server_port": free_port(4456),
        }
    else:
        data["server_enabled"] = True
        data.setdefault("alerts_enabled", False)
        data.setdefault("auth_required", True)
        data.setdefault("first_load", False)
        if not data.get("server_password"):
            data["server_password"] = uuid.uuid4().hex[:16]
        try:
            port = int(data.get("server_port") or 0)
        except (TypeError, ValueError):
            port = 0
        if port <= 0 or (not running and port_in_use(port)):
            # 4455 may be used by the user's own OBS; pick a free one in our range.
            data["server_port"] = free_port(4456)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(data, indent=2))
    return data


# --------------------------------------------------------------------------- #
# Process detection (only our managed obs64.exe, not a user's OBS)
# --------------------------------------------------------------------------- #
def _process_image_path(pid: int) -> Path | None:
    try:
        from ctypes import wintypes

        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                   wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return None
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buf))
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return Path(buf.value)
        finally:
            k32.CloseHandle(h)
    except Exception:
        return None
    return None


def managed_obs_pids(cfg) -> list[int]:
    target = str(managed_obs_exe(cfg)).lower()
    out: list[int] = []
    try:
        for pid in list_processes(["obs64.exe"]).get("obs64.exe", []):
            p = _process_image_path(pid)
            if p is not None and str(p).lower() == target:
                out.append(int(pid))
    except Exception:
        pass
    return out


def is_managed_obs_running(cfg) -> bool:
    return bool(managed_obs_pids(cfg))


def obs_is_running(cfg) -> bool:
    """True if the OBS instance controlled by this app is running.

    In managed mode a user's own OBS Studio process is ignored.
    """
    if managed_enabled(cfg):
        return is_managed_obs_running(cfg)
    from .util import is_process_running
    return is_process_running("obs64.exe")


def kill_managed_obs(cfg, wait_seconds: float = 5.0) -> bool:
    pids = managed_obs_pids(cfg)
    for pid in pids:
        try:
            kill_process(pid)
        except Exception:
            pass
    deadline = time.time() + max(0.5, wait_seconds)
    while time.time() < deadline:
        if not managed_obs_pids(cfg):
            return True
        time.sleep(0.25)
    for pid in managed_obs_pids(cfg):
        try:
            kill_process(pid, force=True)
        except Exception:
            pass
    return not managed_obs_pids(cfg)


# --------------------------------------------------------------------------- #
# Download + extract
# --------------------------------------------------------------------------- #
def download_candidates() -> list[str]:
    urls: list[str] = []
    try:
        import requests
        r = requests.get(OBS_ZIP_API, headers={"User-Agent": "RoundReel"}, timeout=12)
        if r.ok:
            for a in r.json().get("assets", []):
                name = str(a.get("name") or "")
                low = name.lower()
                if (low.startswith("obs-studio-") and low.endswith("windows-x64.zip")
                        and "pdb" not in low):
                    url = str(a.get("browser_download_url") or "")
                    if url:
                        urls.append(url)
                        break
    except Exception as e:
        log.debug("OBS download URL lookup failed: %s", e)
    urls.append(OBS_ZIP_FALLBACK)
    return list(dict.fromkeys(u for u in urls if u))


def _download_to(url: str, dest: Path, progress_cb: ProgressCb = None) -> None:
    import requests

    dest.parent.mkdir(parents=True, exist_ok=True)
    existing = dest.stat().st_size if dest.exists() else 0
    headers = {"User-Agent": "RoundReel"}
    mode = "wb"
    if existing > 0:
        headers["Range"] = f"bytes={existing}-"
        mode = "ab"
    with requests.get(url, stream=True, headers=headers, timeout=(15, 90)) as r:
        if r.status_code == 416:
            return
        if existing and r.status_code != 206:
            existing = 0
            mode = "wb"
        r.raise_for_status()
        total = 0
        try:
            total = int(r.headers.get("Content-Length") or 0) + existing
        except (TypeError, ValueError):
            total = 0
        downloaded = existing
        with open(dest, mode) as f:
            for chunk in r.iter_content(chunk_size=1024 * 1024):
                if not chunk:
                    continue
                f.write(chunk)
                downloaded += len(chunk)
                if progress_cb:
                    progress_cb(downloaded, total, "downloading")


def extract_managed_obs_zip(zip_path: str | Path, cfg, progress_cb: ProgressCb = None) -> tuple[bool, str]:
    """Extract the official OBS ZIP into the managed folder (keeps existing config/)."""
    root = managed_obs_root(cfg)
    root.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="rr_obs_extract_", dir=str(root.parent)))
    try:
        with zipfile.ZipFile(zip_path) as z:
            names = z.namelist()
            suffix = "bin/64bit/obs64.exe"
            match = next((n for n in names if n.replace("\\", "/").lower().endswith(suffix)), None)
            if not match:
                return False, "OBS zip does not contain bin/64bit/obs64.exe"
            norm_match = match.replace("\\", "/")
            prefix = norm_match[: norm_match.lower().rfind(suffix)]
            for member in z.infolist():
                name = member.filename.replace("\\", "/")
                if prefix and name.startswith(prefix):
                    rel = name[len(prefix):]
                elif not prefix:
                    rel = name
                else:
                    continue
                if not rel or rel.endswith("/"):
                    continue
                parts = [p for p in rel.split("/") if p not in ("", ".")]
                if not parts or any(p == ".." for p in parts) or ":" in parts[0]:
                    continue
                out = tmp.joinpath(*parts)
                out.parent.mkdir(parents=True, exist_ok=True)
                with z.open(member) as src, open(out, "wb") as dst:
                    shutil.copyfileobj(src, dst)
            if progress_cb:
                progress_cb(0, 0, "configuring")
        if not (tmp / "bin" / "64bit" / "obs64.exe").is_file():
            return False, "extracted OBS is missing bin/64bit/obs64.exe"
        (tmp / "portable_mode.txt").write_text("", encoding="utf-8")
        root.mkdir(parents=True, exist_ok=True)
        for child in list(tmp.iterdir()):
            if child.name in ("config", "portable_mode.txt"):
                continue
            dest = root / child.name
            if dest.exists():
                if dest.is_dir():
                    shutil.rmtree(dest, ignore_errors=True)
                else:
                    try:
                        dest.unlink()
                    except OSError:
                        pass
            shutil.move(str(child), str(dest))
        (root / "portable_mode.txt").write_text("", encoding="utf-8")
        return True, str(managed_obs_exe(cfg))
    except Exception as e:
        return False, f"OBS extract failed: {e}"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def install_managed_obs(cfg, progress_cb: ProgressCb = None) -> tuple[bool, str]:
    """Download + extract the official portable OBS into the managed folder."""
    if managed_obs_ready(cfg):
        return True, str(managed_obs_exe(cfg))
    root = managed_obs_root(cfg)
    root.mkdir(parents=True, exist_ok=True)
    dl_dir = root.parent / "obs-download"
    dl_dir.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    urls = download_candidates()
    # Try each URL; retry the same URL once on transient network errors.
    for url in urls:
        name = url.rsplit("/", 1)[-1] or "OBS-Studio-Windows-x64.zip"
        part = dl_dir / (name + ".part")
        for attempt in range(2):
            try:
                if progress_cb:
                    progress_cb(0, 0, "connecting")
                _download_to(url, part, progress_cb)
                if progress_cb:
                    progress_cb(part.stat().st_size, part.stat().st_size, "extracting")
                ok, msg = extract_managed_obs_zip(part, cfg, progress_cb)
                if ok:
                    try:
                        part.unlink()
                    except OSError:
                        pass
                    try:
                        dl_dir.rmdir()
                    except OSError:
                        pass
                    return True, msg
                errors.append(msg)
                try:
                    part.unlink()
                except OSError:
                    pass
                break  # extraction failure: try next URL
            except Exception as e:
                errors.append(f"{name}: {e}")
                if attempt == 0:
                    time.sleep(1.5)
    return False, "; ".join(errors)[-800:]


def find_system_obs_exe(cfg=None) -> Path | None:
    """Locate a user-installed OBS Studio (legacy fallback / managed=false)."""
    cands: list[Path] = []
    if cfg is not None:
        configured = str(cfg.get("obs.exe", "") or "").strip()
        if configured:
            cands.append(Path(os.path.expandvars(configured.strip('"'))))
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if base:
            cands.append(Path(base) / "obs-studio" / "bin" / "64bit" / "obs64.exe")
    local = os.environ.get("LOCALAPPDATA")
    if local:
        cands.append(Path(local) / "Programs" / "obs-studio" / "bin" / "64bit" / "obs64.exe")
        cands.append(Path(local) / "obs-studio" / "bin" / "64bit" / "obs64.exe")
    try:
        import winreg
        roots = [
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        ]
        for hive, path in roots:
            try:
                with winreg.OpenKey(hive, path) as root:
                    i = 0
                    while True:
                        try:
                            sub = winreg.EnumKey(root, i)
                            i += 1
                        except OSError:
                            break
                        try:
                            with winreg.OpenKey(root, sub) as k:
                                name = str(winreg.QueryValueEx(k, "DisplayName")[0] or "")
                                if "obs studio" not in name.lower():
                                    continue
                                loc = ""
                                try:
                                    loc = str(winreg.QueryValueEx(k, "InstallLocation")[0] or "")
                                except OSError:
                                    pass
                                if loc:
                                    cands.append(Path(loc) / "bin" / "64bit" / "obs64.exe")
                                try:
                                    icon = str(winreg.QueryValueEx(k, "DisplayIcon")[0] or "")
                                except OSError:
                                    icon = ""
                                if icon:
                                    # e.g. "C:\Program Files\obs-studio\bin\64bit\obs64.exe" or with ,0
                                    icon_path = icon.split(",")[0].strip().strip('"')
                                    if icon_path.lower().endswith(".exe"):
                                        cands.append(Path(icon_path))
                        except OSError:
                            continue
            except OSError:
                continue
    except Exception:
        pass
    for p in cands:
        try:
            if p.is_file():
                return p
        except OSError:
            continue
    return None
