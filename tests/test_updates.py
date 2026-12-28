"""Tests for version parsing and the GitHub update check."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from clipper import updates


class UpdateTests(unittest.TestCase):
    def setUp(self):
        updates._CACHE = None
        updates._CACHE_AT = 0.0

    def test_version_compare(self):
        self.assertTrue(updates.is_newer("0.3.0", "0.2.0"))
        self.assertTrue(updates.is_newer("v0.2.10", "0.2.9"))
        self.assertFalse(updates.is_newer("0.2.0", "0.2.0"))
        self.assertFalse(updates.is_newer("0.1.9", "0.2.0"))
        self.assertEqual(updates.parse_version("v1.2.3-beta"), (1, 2, 3))

    def test_check_for_update_found(self):
        resp = MagicMock(status_code=200)
        resp.json.return_value = {
            "tag_name": "v0.3.0", "name": "RoundReel v0.3.0",
            "html_url": "https://github.com/PabloBerrettoni/RoundReel/releases/tag/v0.3.0",
            "published_at": "2027-01-01T00:00:00Z",
            "assets": [{"name": "RoundReel.exe", "browser_download_url": "https://example.com/RoundReel.exe"}],
        }
        with patch("clipper.updates.requests.get", return_value=resp):
            info = updates.check_for_update(current="0.2.0", force=True)
        self.assertTrue(info["update_available"])
        self.assertEqual(info["latest"], "0.3.0")
        self.assertEqual(info["download_url"], "https://example.com/RoundReel.exe")

    def test_check_for_update_up_to_date_and_errors(self):
        resp = MagicMock(status_code=200)
        resp.json.return_value = {"tag_name": "v0.2.0", "html_url": "https://example.com/rel"}
        with patch("clipper.updates.requests.get", return_value=resp):
            info = updates.check_for_update(current="0.2.0", force=True)
        self.assertFalse(info["update_available"])
        updates._CACHE = None
        with patch("clipper.updates.requests.get", side_effect=OSError("offline")):
            info = updates.check_for_update(current="0.2.0", force=True)
        self.assertFalse(info["update_available"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
