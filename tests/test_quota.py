"""Unit tests for the clip storage quota (clips.max_total_gb)."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from clipper.library import Library
from clipper.quota import clips_dir_bytes, enforce_clip_quota


class FakeCfg:
    def __init__(self, media_dir, limit_gb):
        self.media_dir = Path(media_dir)
        self.clips_dir = self.media_dir / "clips"
        self.clips_dir.mkdir(parents=True, exist_ok=True)
        self._limit = limit_gb

    def get(self, key, default=None):
        if key == "clips.max_total_gb":
            return self._limit
        return default


def make_clip(lib: Library, clips_dir: Path, cid: str, created_at: float, size: int,
              results: dict | None = None):
    d = clips_dir / cid
    d.mkdir(parents=True, exist_ok=True)
    (d / "vertical_mix.mp4").write_bytes(b"x" * size)
    (d / "thumb.jpg").write_bytes(b"t" * 100)
    lib.add_clip({
        "id": cid, "session_id": "s", "created_at": created_at, "title": cid, "kills_count": 2,
        "variants": {"vertical:mix": {"file": f"clips/{cid}/vertical_mix.mp4"}},
        "post_results": results or {}, "platforms": [], "approved": False,
    })


class QuotaTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.dir = Path(self.td.name)
        self.lib = Library(self.dir / "library.json")
        self.cfg = FakeCfg(self.dir, 0.0003)  # ~322 KB -> only 3 of 5 clips fit
        for i in range(1, 6):
            make_clip(self.lib, self.cfg.clips_dir, f"c{i}", created_at=1000 + i, size=100_000)

    def tearDown(self):
        self.td.cleanup()

    def test_deletes_oldest_until_under_limit(self):
        total = clips_dir_bytes(self.cfg.clips_dir)
        self.assertAlmostEqual(total, 500_500, delta=50)
        res = enforce_clip_quota(self.cfg, self.lib)
        ids = [c["id"] for c in self.lib.all_clips()]
        used = clips_dir_bytes(self.cfg.clips_dir)
        self.assertLessEqual(used, int(0.0003 * 1024 ** 3))
        self.assertEqual(set(ids), {"c3", "c4", "c5"})
        self.assertEqual(set(res["deleted"]), {"c1", "c2"})
        for cid in ("c1", "c2"):
            self.assertFalse((self.cfg.clips_dir / cid).exists())
        self.assertEqual(res["total_bytes"], used)

    def test_protects_pending_upload_and_newest(self):
        self.lib.mutate_clip("c2", lambda c: c.update({
            "approved": True, "platforms": ["tiktok"],
            "post_results": {"tiktok": {"status": "uploading"}},
        }))
        res = enforce_clip_quota(self.cfg, self.lib)
        ids = {c["id"] for c in self.lib.all_clips()}
        # c1 deleted, c2 skipped (uploading), c3 deleted, then under limit with c2,c4,c5
        self.assertEqual(ids, {"c2", "c4", "c5"})
        self.assertEqual(set(res["deleted"]), {"c1", "c3"})
        self.assertTrue((self.cfg.clips_dir / "c2").exists())

    def test_zero_limit_does_nothing(self):
        self.cfg._limit = 0
        res = enforce_clip_quota(self.cfg, self.lib)
        self.assertEqual(res["deleted"], [])
        self.assertEqual(len(self.lib.all_clips()), 5)

    def test_under_limit_does_nothing(self):
        self.cfg._limit = 10.0
        res = enforce_clip_quota(self.cfg, self.lib)
        self.assertEqual(res["deleted"], [])
        self.assertEqual(len(self.lib.all_clips()), 5)

    def test_tiny_limit_keeps_newest(self):
        self.cfg._limit = 0.000005  # ~5 KB, less than a single clip
        res = enforce_clip_quota(self.cfg, self.lib)
        ids = [c["id"] for c in self.lib.all_clips()]
        self.assertEqual(ids, ["c5"])
        self.assertEqual(set(res["deleted"]), {"c1", "c2", "c3", "c4"})
        self.assertTrue((self.cfg.clips_dir / "c5").exists())

    def test_explicit_protect_set(self):
        # protect c1 (e.g. currently being rendered): c1 skipped, c2 & c3 deleted instead
        res = enforce_clip_quota(self.cfg, self.lib, protect={"c1"})
        ids = [c["id"] for c in self.lib.all_clips()]
        self.assertEqual(set(ids), {"c1", "c4", "c5"})
        self.assertEqual(set(res["deleted"]), {"c2", "c3"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
