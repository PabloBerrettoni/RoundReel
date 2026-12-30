"""Tests for Instagram manual PC upload helper + Meta error hints + worker routing."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from clipper import i18n
from clipper.instagram_pc import INSTAGRAM_UPLOAD_URL, open_instagram_pc
from clipper.uploads.base import UploadError
from clipper.uploads.instagram import InstagramPlatform
from clipper.worker import Worker


class FakeCfg:
    def __init__(self):
        self.values = {}

    def get(self, key, default=None):
        return self.values.get(key, default)


class FakeLib:
    def __init__(self):
        self.history = []
        self.clip = {"id": "c1", "caption": "cap"}

    def get_clip(self, cid):
        return dict(self.clip) if cid == "c1" else None

    def add_history(self, cid, event, **data):
        self.history.append((cid, event, data))


class InstagramTests(unittest.TestCase):
    def tearDown(self):
        i18n.set_language("en")

    def test_meta_api_access_blocked_error_has_helpful_hint(self):
        i18n.set_language("en")
        resp = MagicMock(status_code=400)
        resp.json.return_value = {"error": {
            "message": "API access blocked.", "type": "OAuthException",
            "code": 200, "error_subcode": 5258005,
        }}
        with self.assertRaises(UploadError) as cm:
            InstagramPlatform._parse(resp)
        err = cm.exception
        self.assertEqual(err.code, "200/5258005")
        self.assertIn("developers.facebook.com", err.user_message())
        self.assertIn("Open Instagram (PC)", err.user_message())

    def test_meta_page_impersonation_error_has_helpful_hint(self):
        i18n.set_language("en")
        resp = MagicMock(status_code=400)
        resp.json.return_value = {"error": {
            "message": "Any of the pages_read_engagement permission(s) must be granted before impersonating a user's page.",
            "type": "OAuthException", "code": 190,
        }}
        with self.assertRaises(UploadError) as cm:
            InstagramPlatform._parse(resp)
        self.assertIn("Confirm Account", cm.exception.user_message())
        self.assertIn("Open Instagram (PC)", cm.exception.user_message())

    def test_open_instagram_pc_copies_caption_opens_browser_and_explorer(self):
        with tempfile.TemporaryDirectory() as td:
            video = Path(td) / "clip.mp4"
            video.write_bytes(b"x")
            with patch("clipper.instagram_pc.copy_to_clipboard", return_value=True) as cp, \
                    patch("clipper.instagram_pc.webbrowser.open", return_value=True) as wb, \
                    patch("clipper.instagram_pc.subprocess.Popen") as pop:
                res = open_instagram_pc(video, "2K en Mirage")
        cp.assert_called_once_with("2K en Mirage")
        wb.assert_called_once_with(INSTAGRAM_UPLOAD_URL, new=2)
        self.assertTrue(res["clipboard"])
        self.assertTrue(res["browser"])
        self.assertTrue(res["explorer"])
        self.assertEqual(res["file"], str(video.resolve()))
        pop.assert_called_once()

    def test_worker_studio_job_routes_instagram(self):
        lib = FakeLib()
        w = Worker(FakeCfg(), lib, None)
        w._render_variant = lambda *a, **k: Path("video.mp4")
        fake_res = {"clipboard": True, "browser": True, "explorer": True, "file": "video.mp4"}
        with patch("clipper.worker.open_instagram_pc", return_value=fake_res) as op:
            w._studio_job({"clip_id": "c1", "platform": "instagram",
                           "caption": "Hola", "format": "vertical", "audio": "mix"})
        op.assert_called_once_with(Path("video.mp4"), "Hola")
        self.assertEqual(lib.history[0][1], "instagram_manual")
        self.assertEqual(lib.history[0][2]["platform"], "instagram")


if __name__ == "__main__":
    unittest.main(verbosity=2)
