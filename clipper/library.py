"""Thread-safe JSON library of clips + session summaries (data/library.json)."""
from __future__ import annotations

import copy
import threading
from pathlib import Path

from .util import atomic_write_json, log, read_json


def compute_status(clip: dict) -> str:
    """Derive the clip status from its flags/results."""
    if clip.get("skipped"):
        return "skipped"
    results = clip.get("post_results") or {}
    platforms = clip.get("platforms") or []
    if platforms and clip.get("approved"):
        states = [results.get(p, {}).get("status", "pending") for p in platforms]
        if all(s == "posted" for s in states):
            return "posted"
        if any(s == "uploading" for s in states):
            return "posting"
        if any(s == "posted" for s in states):
            if any(s in ("pending", "not_configured") for s in states):
                return "posting"
            return "partial"
        if not any(s == "posted" for s in states) and all(s == "not_configured" for s in states):
            return "not_configured"
        if any(s in ("pending", "not_configured") for s in states):
            return "queued"
        return "failed"
    if clip.get("render_state") == "rendering":
        return "rendering"
    if clip.get("render_state") == "error":
        return "error"
    if clip.get("variants"):
        return "ready"
    return "candidate"


class Library:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.lock = threading.RLock()
        data = read_json(self.path, None)
        if not isinstance(data, dict):
            data = {"version": 1, "clips": [], "sessions": []}
        data.setdefault("clips", [])
        data.setdefault("sessions", [])
        self.data = data

    def _save(self) -> None:
        try:
            atomic_write_json(self.path, self.data)
        except Exception:
            log.exception("Could not save library")

    # -- clips --------------------------------------------------------------
    def _find(self, clip_id: str) -> dict | None:
        for c in self.data["clips"]:
            if c.get("id") == clip_id:
                return c
        return None

    def add_clip(self, clip: dict) -> dict:
        with self.lock:
            clip = copy.deepcopy(clip)
            clip["status"] = compute_status(clip)
            self.data["clips"].insert(0, clip)
            self._save()
            return copy.deepcopy(clip)

    def add_clips(self, clips: list[dict]) -> None:
        if not clips:
            return
        with self.lock:
            existing = {c.get("id") for c in self.data["clips"]}
            for clip in reversed(clips):
                if clip.get("id") in existing:
                    continue
                c = copy.deepcopy(clip)
                c["status"] = compute_status(c)
                self.data["clips"].insert(0, c)
                existing.add(c.get("id"))
            self._save()

    def get_clip(self, clip_id: str) -> dict | None:
        with self.lock:
            c = self._find(clip_id)
            return copy.deepcopy(c) if c else None

    def update_clip(self, clip_id: str, **fields) -> dict | None:
        with self.lock:
            c = self._find(clip_id)
            if c is None:
                return None
            c.update(fields)
            c["status"] = compute_status(c)
            self._save()
            return copy.deepcopy(c)

    def mutate_clip(self, clip_id: str, fn) -> dict | None:
        """Run fn(clip) under the library lock; recompute status and save."""
        with self.lock:
            c = self._find(clip_id)
            if c is None:
                return None
            fn(c)
            c["status"] = compute_status(c)
            self._save()
            return copy.deepcopy(c)

    def set_post_result(self, clip_id: str, platform: str, result: dict) -> dict | None:
        with self.lock:
            c = self._find(clip_id)
            if c is None:
                return None
            c.setdefault("post_results", {})[platform] = dict(result)
            c["status"] = compute_status(c)
            self._save()
            return copy.deepcopy(c)

    def delete_clip(self, clip_id: str) -> dict | None:
        with self.lock:
            for i, c in enumerate(self.data["clips"]):
                if c.get("id") == clip_id:
                    removed = self.data["clips"].pop(i)
                    self._save()
                    return copy.deepcopy(removed)
        return None

    def add_history(self, clip_id: str, event: str, **data) -> None:
        import time as _time
        def _fn(c):
            c.setdefault("history", []).append({"at": _time.time(), "event": event, **data})
            if len(c["history"]) > 40:
                c["history"] = c["history"][-40:]
        self.mutate_clip(clip_id, _fn)

    def all_clips(self) -> list[dict]:
        with self.lock:
            return copy.deepcopy(self.data["clips"])

    def clips_for_session(self, session_id: str) -> list[dict]:
        with self.lock:
            return [copy.deepcopy(c) for c in self.data["clips"] if c.get("session_id") == session_id]

    def clips_with_status(self, *statuses: str) -> list[dict]:
        with self.lock:
            return [copy.deepcopy(c) for c in self.data["clips"] if c.get("status") in statuses]

    # -- sessions -----------------------------------------------------------
    def add_session(self, summary: dict) -> None:
        with self.lock:
            self.data["sessions"] = [s for s in self.data["sessions"] if s.get("id") != summary.get("id")]
            self.data["sessions"].insert(0, copy.deepcopy(summary))
            self.data["sessions"] = self.data["sessions"][:200]
            self._save()

    def update_session(self, session_id: str, **fields) -> None:
        with self.lock:
            for s in self.data["sessions"]:
                if s.get("id") == session_id:
                    s.update(fields)
                    self._save()
                    return

    def all_sessions(self) -> list[dict]:
        with self.lock:
            return copy.deepcopy(self.data["sessions"])

    # -- housekeeping -------------------------------------------------------
    def prune(self, max_clips: int = 2000, max_age_days: float | None = None) -> int:
        """Drop very old skipped clips etc. (keeps rendered/posted ones)."""
        import time as _time
        removed = 0
        with self.lock:
            keep = []
            cutoff = (_time.time() - max_age_days * 86400) if max_age_days else None
            for c in self.data["clips"]:
                if (cutoff and c.get("created_at", 0) < cutoff and c.get("status") in ("candidate", "ready", "skipped", "error")
                        and not c.get("post_results")):
                    removed += 1
                    continue
                keep.append(c)
            if len(keep) > max_clips:
                removed += len(keep) - max_clips
                keep = keep[:max_clips]
            if removed:
                self.data["clips"] = keep
                self._save()
        return removed
