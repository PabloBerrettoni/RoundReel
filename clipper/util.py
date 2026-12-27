"""Small helpers shared across the project."""
from __future__ import annotations

import ctypes
import json
import logging
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

log = logging.getLogger("clipper")


def now() -> float:
    return time.time()


def ensure_dir(path: str | Path) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def read_json(path: str | Path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except Exception as e:  # corrupted file -> keep a copy and use default
        log.warning("Could not read %s: %s", path, e)
        return default


def atomic_write_json(path: str | Path, obj) -> None:
    path = Path(path)
    ensure_dir(path.parent)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass


def atomic_write_text(path: str | Path, text: str) -> None:
    path = Path(path)
    ensure_dir(path.parent)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass


# --------------------------------------------------------------------------- #
# Windows process helpers
# --------------------------------------------------------------------------- #
def list_processes(names: list[str] | tuple[str, ...]) -> dict[str, list[int]]:
    """Return {lower_name: [pids]} for the requested executable names (no deps)."""
    wanted = {n.lower() for n in names}
    result: dict[str, list[int]] = {}
    if sys.platform != "win32":
        return result

    TH32CS_SNAPPROCESS = 0x00000002

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", ctypes.c_uint32),
            ("cntUsage", ctypes.c_uint32),
            ("th32ProcessID", ctypes.c_uint32),
            ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", ctypes.c_uint32),
            ("cntThreads", ctypes.c_uint32),
            ("th32ParentProcessID", ctypes.c_uint32),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", ctypes.c_uint32),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap in (None, 0) or snap == ctypes.c_void_p(-1).value:
        return result
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if kernel32.Process32FirstW(ctypes.c_void_p(snap), ctypes.byref(entry)):
            while True:
                exe = entry.szExeFile.lower()
                if exe in wanted:
                    result.setdefault(exe, []).append(int(entry.th32ProcessID))
                if not kernel32.Process32NextW(ctypes.c_void_p(snap), ctypes.byref(entry)):
                    break
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(snap))
    return result


def is_process_running(exe_name: str) -> bool:
    return bool(list_processes([exe_name]).get(exe_name.lower()))


def kill_process(pid: int, force: bool = False) -> None:
    """Ask a Windows process to close gracefully (taskkill without /F), or force it."""
    args = ["taskkill", "/PID", str(pid)]
    if force:
        args.append("/F")
    subprocess.run(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   creationflags=CREATE_NO_WINDOW)


def pid_alive(pid: int) -> bool:
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    kernel32 = ctypes.windll.kernel32
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return False
    try:
        code = ctypes.c_uint32(0)
        if not kernel32.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code)):
            return False
        return code.value == STILL_ACTIVE
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(h))


CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000 if sys.platform == "win32" else 0


def run_cmd(args: list[str], *, timeout: float | None = None, low_priority: bool = False,
            cwd: str | None = None, check: bool = False, binary: bool = False) -> subprocess.CompletedProcess:
    """Run a command without flashing a console window when possible."""
    kwargs: dict = dict(stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd, timeout=timeout)
    if sys.platform == "win32":
        flags = CREATE_NO_WINDOW
        if low_priority:
            flags |= BELOW_NORMAL_PRIORITY_CLASS
        kwargs["creationflags"] = flags
    if binary:
        kwargs.pop("text", None)
    p = subprocess.run(args, **kwargs)
    if check and p.returncode != 0:
        err = p.stderr.decode("utf-8", "replace") if isinstance(p.stderr, bytes) else p.stderr
        raise RuntimeError(f"Command failed ({p.returncode}): {' '.join(args[:3])}...\n{err[-1500:]}")
    return p


def popen_low_priority(args: list[str], **kwargs) -> subprocess.Popen:
    if sys.platform == "win32":
        kwargs.setdefault("creationflags", CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS)
    kwargs.setdefault("stdout", subprocess.DEVNULL)
    kwargs.setdefault("stderr", subprocess.DEVNULL)
    kwargs.setdefault("stdin", subprocess.DEVNULL)
    return subprocess.Popen(args, **kwargs)


def fmt_duration(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def fmt_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} TB"


def setup_logging(data_dir: Path, level: str = "INFO", console: bool = True) -> None:
    logs = ensure_dir(Path(data_dir) / "logs")
    root = logging.getLogger()
    root.setLevel(getattr(logging, str(level).upper(), logging.INFO))
    for h in list(root.handlers):
        root.removeHandler(h)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = logging.FileHandler(logs / "clipper.log", encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    if console and sys.stdout is not None:
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        root.addHandler(sh)
    # keep noisy third-party loggers quiet
    logging.getLogger("websocket").setLevel(logging.WARNING)
