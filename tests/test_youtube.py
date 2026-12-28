"""Unit tests for YouTube Shorts metadata and upload flow."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from clipper.uploads.base import UploadError
from clipper.uploads.youtube import (YouTubePlatform, build_video_metadata,
                                     default_redirect_uri)


class FakeCfg:
    def __init__(self, secrets_dir: Path):
        self.secrets_dir = secrets_dir
        self.port = 8765

    def get(self, key, default=None):
        vals = {"app.dashboard_port": self.port, "youtube.privacy_status": "public",
                "youtube.category_id": "20", "youtube.made_for_kids": False}
        return vals.get(key, default)


class YouTubeTests(unittest.TestCase):
    def test_metadata_title_description_tags(self):
        meta = build_video_metadata("3K en Ancient 🔥\n\nMás info #cs2 #clutch",
                                    privacy_status="unlisted")
        self.assertLessEqual(len(meta["title"]), 100)
        self.assertIn("#Shorts", meta["title"])
        self.assertIn("#Shorts", meta["description"])
        self.assertEqual(meta["privacy_status"], "unlisted")
        self.assertIn("cs2", [t.lower() for t in meta["tags"]])
        self.assertIn("shorts", [t.lower() for t in meta["tags"]])
        self.assertEqual(meta["category_id"], "20")

    def test_long_title_is_truncated_with_shorts(self):
        meta = build_video_metadata("x" * 150)
        self.assertLessEqual(len(meta["title"]), 100)
        self.assertTrue(meta["title"].endswith("#Shorts"))

    def test_default_redirect_uri(self):
        self.assertEqual(default_redirect_uri(FakeCfg(Path("."))),
                         "http://localhost:8765/oauth/youtube/callback")

    def test_status_not_configured(self):
        with tempfile.TemporaryDirectory() as td:
            plat = YouTubePlatform(FakeCfg(Path(td)))
            st = plat.status()
            self.assertFalse(st["configured"])
            self.assertEqual(st["label"], "YouTube Shorts")

    def test_upload_flow_with_mock(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            plat = YouTubePlatform(FakeCfg(root))
            plat.save_secrets({
                "client_id": "cid", "client_secret": "sec",
                "access_token": "tok", "access_token_expires_at": 9999999999,
                "refresh_token": "ref", "channel_title": "My Channel",
            })
            video = root / "clip.mp4"
            video.write_bytes(b"video-bytes")
            init_resp = MagicMock(status_code=200, headers={"Location": "https://upload.example/session"})
            put_resp = MagicMock(status_code=200)
            put_resp.json.return_value = {"id": "abc123", "status": {"privacyStatus": "unlisted"}}
            with patch("clipper.uploads.youtube.requests.post", return_value=init_resp) as rp, \
                    patch("clipper.uploads.youtube.requests.put", return_value=put_resp) as rput:
                res = plat.upload(video, "3K en Ancient #cs2")
            self.assertEqual(res["post_id"], "abc123")
            self.assertEqual(res["url"], "https://www.youtube.com/shorts/abc123")
            self.assertEqual(res["privacy"], "unlisted")
            self.assertEqual(res["mode"], "short")
            # requested unlisted in cfg? we used default public in FakeCfg -> public
            self.assertEqual(rp.call_args.kwargs["json"]["status"]["privacyStatus"], "public")
            self.assertTrue(rput.call_args.kwargs["headers"]["Content-Range"].startswith("bytes 0-"))

    def test_exchange_code_error(self):
        resp = MagicMock(status_code=400)
        resp.json.return_value = {"error": "invalid_grant", "error_description": "Bad code"}
        with patch("clipper.uploads.youtube.requests.post", return_value=resp):
            with self.assertRaises(UploadError):
                YouTubePlatform.exchange_code("cid", "sec", "bad", "http://localhost/cb")


if __name__ == "__main__":
    unittest.main(verbosity=2)
