"""Entry point for the packaged RoundReel.exe (PyInstaller)."""
from __future__ import annotations

import multiprocessing
import os
import sys
import traceback
from pathlib import Path


def _crash_report(exc: BaseException) -> None:
    """When running windowed there is no console: log + show a native message box."""
    try:
        local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        log_dir = Path(local) / "RoundReel" / "data" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_dir.joinpath("crash.log").write_text(traceback.format_exc(), encoding="utf-8")
    except Exception:
        pass
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(
            0, f"RoundReel no pudo iniciar:\n\n{exc}\n\nRevisá el log en %LOCALAPPDATA%\\RoundReel\\data\\logs.",
            "RoundReel", 0x10)
    except Exception:
        pass


def main() -> int:
    multiprocessing.freeze_support()
    try:
        from clipper.__main__ import main as cli_main
        return int(cli_main() or 0)
    except SystemExit as e:
        return int(e.code or 0)
    except BaseException as e:
        _crash_report(e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
