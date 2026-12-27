"""Upload platform base helpers."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any


class UploadError(RuntimeError):
    def __init__(self, message: str, *, code: str | None = None, retryable: bool = False,
                 raw: Any = None, hint: str | None = None):
        super().__init__(message)
        self.message = message
        self.code = code or ""
        self.retryable = retryable
        self.raw = raw
        self.hint = hint

    def user_message(self) -> str:
        if self.hint:
            return f"{self.message} — {self.hint}"
        return self.message


class BasePlatform:
    name = "base"

    def __init__(self, cfg):
        self.cfg = cfg

    # -- secrets ------------------------------------------------------------
    @property
    def secrets_path(self) -> Path:
        return Path(self.cfg.secrets_dir) / f"{self.name}.json"

    def load_secrets(self) -> dict:
        try:
            with open(self.secrets_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except Exception:
            return {}

    def save_secrets(self, data: dict) -> None:
        self.secrets_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.secrets_path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        tmp.replace(self.secrets_path)
        try:
            import os
            os.chmod(self.secrets_path, 0o600)
        except Exception:
            pass

    @staticmethod
    def _expired(ts: float | None, margin: float = 0.0) -> bool:
        return bool(ts) and (float(ts) - margin) <= time.time()

    # -- interface ----------------------------------------------------------
    def status(self) -> dict:
        raise NotImplementedError

    def is_configured(self) -> bool:
        return bool(self.status().get("configured"))

    def upload(self, video_path: str | Path, caption: str, progress=None) -> dict:
        raise NotImplementedError
