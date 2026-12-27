"""Clip storage quota: keep the clips folder under a size limit by deleting the OLDEST clips."""
from __future__ import annotations

import shutil
from pathlib import Path

from .util import log


def _dir_bytes(d: Path) -> int:
    total = 0
    if not d.exists():
        return 0
    for f in d.rglob("*"):
        try:
            if f.is_file():
                total += f.stat().st_size
        except OSError:
            pass
    return total


def clips_dir_bytes(clips_dir: str | Path) -> int:
    return _dir_bytes(Path(clips_dir))


def _protected_ids(library, protect: set[str] | None) -> set[str]:
    protected: set[str] = set(protect or ())
    clips = library.all_clips()
    # never delete a clip that is currently being uploaded / waiting to be uploaded
    for c in clips:
        for r in (c.get("post_results") or {}).values():
            if r.get("status") in ("pending", "uploading"):
                protected.add(c.get("id"))
                break
    # always keep the newest clip (so a tiny limit can never empty the whole gallery)
    dated = [c for c in clips if c.get("created_at")]
    if dated:
        newest = max(dated, key=lambda c: c.get("created_at") or 0)
        protected.add(newest.get("id"))
    return protected


def enforce_clip_quota(cfg, library, protect: set[str] | None = None) -> dict:
    """Delete the oldest clips while the clips folder is over clips.max_total_gb.

    Returns {"limit_gb", "total_bytes", "deleted": [clip_ids]}.
    A limit <= 0 disables the quota.
    """
    limit_gb = float(cfg.get("clips.max_total_gb", 0) or 0)
    clips_dir = Path(cfg.clips_dir)
    total = _dir_bytes(clips_dir)
    result = {"limit_gb": limit_gb, "total_bytes": total, "deleted": []}
    if limit_gb <= 0:
        return result
    limit = int(limit_gb * (1024 ** 3))
    if total <= limit:
        return result

    clips = library.all_clips()
    protected = _protected_ids(library, protect)
    # oldest first; deterministic tie-breaker by id
    for c in sorted(clips, key=lambda x: (x.get("created_at") or 0, x.get("id") or "")):
        if total <= limit:
            break
        cid = c.get("id")
        if not cid or cid in protected:
            continue
        d = clips_dir / cid
        size = _dir_bytes(d)
        if library.delete_clip(cid) is not None:
            shutil.rmtree(d, ignore_errors=True)
            total = max(0, total - size)
            result["deleted"].append(cid)
            log.info("Límite de clips: borrado el clip viejo %s (%.1f MB) para no pasar de %.1f GB",
                     cid, size / (1024 * 1024), limit_gb)

    total = _dir_bytes(clips_dir)
    result["total_bytes"] = total
    if result["deleted"]:
        log.info("Límite de clips: %d clip(s) eliminados; ahora %.2f GB de %.1f GB",
                 len(result["deleted"]), total / (1024 ** 3), limit_gb)
    return result
