"""Unit tests for the stateless local MCP (Streamable HTTP) endpoint."""
from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from clipper import mcp_server


class FakeCfg:
    def __init__(self, root: Path):
        self.root = root
        self.overrides = {}
        self.media_dir = root / "media"
        self.clips_dir = self.media_dir / "clips"
        self.sessions_dir = self.media_dir / "sessions"
        self.data_dir = root / "data"
        for d in (self.clips_dir, self.sessions_dir, self.data_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.values = {"obs.profile": "RoundReel", "obs.collection": "RoundReel",
                       "obs.mic_device_id": "default", "clips.max_total_gb": 50.0,
                       "clips.resolution": "1080p", "clips.render_in_game": False,
                       "capture.record_community": False, "capture.record_extra": False,
                       "capture.game_exe": "cs2.exe", "app.language": "en"}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set_override(self, key, value):
        self.overrides[key] = value
        self.values[key] = value

    def section(self, name):
        if name == "clips":
            return {"highlight_pre": 2.5, "highlight_post": 2.0, "highlight_merge_gap": 0.6,
                    "resolution": self.values.get("clips.resolution"),
                    "vertical_width": 1080, "vertical_height": 1920,
                    "horizontal_width": 1280, "horizontal_height": 720, "fps": 60}
        return {}


class FakeLibrary:
    def __init__(self):
        now = time.time()
        self.clips = [{
            "id": "clip1", "session_id": "s", "created_at": now, "title": "3K", "kind": "multi3",
            "kills_count": 3, "headshots": 1, "weapon": "AK-47", "map": "de_mirage",
            "mode": "competitive", "duration": 10.0, "caption": "old", "audio": "mix",
            "format": "vertical", "highlight_cut": False, "variants": {},
            "recording": "sessions/test.mkv",
            "post_results": {}, "platforms": [], "status": "candidate", "render_state": None,
        }]

    def all_clips(self):
        return [dict(c) for c in self.clips]

    def get_clip(self, cid):
        c = next((x for x in self.clips if x["id"] == cid), None)
        return dict(c) if c else None

    def update_clip(self, cid, **fields):
        c = next((x for x in self.clips if x["id"] == cid), None)
        if not c:
            return None
        c.update(fields)
        return dict(c)

    def mutate_clip(self, cid, fn):
        c = next((x for x in self.clips if x["id"] == cid), None)
        if not c:
            return None
        fn(c)
        return dict(c)

    def add_history(self, cid, event, **data):
        pass


class FakeWorker:
    def __init__(self):
        self.render_calls = []
        self.enqueued = []

    def pending(self):
        return 0

    def current(self):
        return None

    def request_render(self, cid, fmt, audio):
        self.render_calls.append((cid, fmt, audio))

    def enqueue(self, job):
        self.enqueued.append(job)


class FakeEngine:
    def get_status(self):
        return {"cs2_running": False, "recording_active": False, "obs_state": "idle"}


class FakeCache:
    def get(self, force=False):
        return {"tiktok": {"configured": False, "detail": "x", "mode": "direct"},
                "instagram": {"configured": False, "detail": "y", "mode": "reels"}}


class FakeCtx:
    def __init__(self, root: Path):
        self.cfg = FakeCfg(root)
        self.library = FakeLibrary()
        self.worker = FakeWorker()
        self.engine = FakeEngine()
        self.platform_cache = FakeCache()

    def quota_info(self):
        return {"max_gb": 50.0, "used_bytes": 0, "used_gb": 0.0}

    def integrations_payload(self):
        return {"ai": {"api_base": "", "model": "", "has_key": False},
                "platforms": self.platform_cache.get()}

    def refresh_platform_status(self):
        return self.platform_cache.get()


class McpTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.ctx = FakeCtx(Path(self.td.name))
        (self.ctx.cfg.sessions_dir / "test.mkv").write_bytes(b"fake recording")

    def tearDown(self):
        self.td.cleanup()

    def rpc(self, method, params=None, id_=1):
        msg = {"jsonrpc": "2.0", "method": method}
        if id_ is not None:
            msg["id"] = id_
        if params is not None:
            msg["params"] = params
        return mcp_server.handle_rpc(self.ctx, msg)

    def test_initialize_and_tools_list(self):
        r = self.rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                    "clientInfo": {"name": "test", "version": "1"}})
        self.assertEqual(r["result"]["protocolVersion"], "2024-11-05")
        self.assertEqual(r["result"]["serverInfo"]["name"], "roundreel")
        self.assertIsNone(self.rpc("notifications/initialized", id_=None))
        tools = self.rpc("tools/list")["result"]["tools"]
        names = {t["name"] for t in tools}
        self.assertIn("list_clips", names)
        self.assertIn("render_clip", names)
        self.assertIn("update_settings", names)
        self.assertEqual(self.rpc("ping")["result"], {})
        err = self.rpc("does/not/exist")
        self.assertEqual(err["error"]["code"], -32601)

    def test_list_clips_and_set_caption(self):
        r = self.rpc("tools/call", {"name": "list_clips", "arguments": {"limit": 5}})
        self.assertFalse(r["result"]["isError"])
        text = r["result"]["content"][0]["text"]
        self.assertIn("clip1", text)
        r = self.rpc("tools/call", {"name": "set_caption", "arguments": {"id": "clip1", "caption": "new title"}})
        self.assertFalse(r["result"]["isError"])
        self.assertEqual(self.ctx.library.get_clip("clip1")["caption"], "new title")

    def test_render_blocked_while_cs2_runs(self):
        with patch("clipper.mcp_server.is_process_running", return_value=True):
            r = self.rpc("tools/call", {"name": "render_clip",
                                        "arguments": {"id": "clip1", "format": "vertical", "audio": "mix"}})
        self.assertTrue(r["result"]["isError"])
        self.assertEqual(self.ctx.worker.render_calls, [])
        # Enabling in-game rendering allows rendering while CS2 is open.
        self.ctx.cfg.set_override("clips.render_in_game", True)
        with patch("clipper.mcp_server.is_process_running", return_value=True):
            r = self.rpc("tools/call", {"name": "render_clip",
                                        "arguments": {"id": "clip1", "format": "vertical", "audio": "mix"}})
        self.assertFalse(r["result"]["isError"])
        self.assertEqual(len(self.ctx.worker.render_calls), 1)
        self.ctx.cfg.set_override("clips.render_in_game", False)
        with patch("clipper.mcp_server.is_process_running", return_value=False):
            r = self.rpc("tools/call", {"name": "render_clip",
                                        "arguments": {"id": "clip1", "format": "vertical", "audio": "mix"}})
        self.assertFalse(r["result"]["isError"])
        self.assertEqual(len(self.ctx.worker.render_calls), 2)

    def test_settings_tools(self):
        r = self.rpc("tools/call", {"name": "get_settings", "arguments": {}})
        self.assertFalse(r["result"]["isError"])
        self.assertIn("languages", r["result"]["content"][0]["text"])
        r = self.rpc("tools/call", {"name": "update_settings", "arguments": {"language": "pt"}})
        self.assertFalse(r["result"]["isError"])
        self.assertEqual(self.ctx.cfg.overrides.get("app.language"), "pt")
        r = self.rpc("tools/call", {"name": "update_settings", "arguments": {
            "resolution": "720p", "render_in_game": True,
            "record_community": True, "record_extra": True}})
        self.assertFalse(r["result"]["isError"])
        self.assertEqual(self.ctx.cfg.overrides.get("clips.resolution"), "720p")
        self.assertEqual(self.ctx.cfg.overrides.get("clips.render_in_game"), True)
        self.assertEqual(self.ctx.cfg.overrides.get("capture.record_community"), True)
        self.assertEqual(self.ctx.cfg.overrides.get("capture.record_extra"), True)
        text = self.rpc("tools/call", {"name": "get_settings", "arguments": {}})["result"]["content"][0]["text"]
        self.assertIn('"resolution": "720p"', text)
        self.assertIn('"render_in_game": true', text)
        bad = self.rpc("tools/call", {"name": "update_settings", "arguments": {"resolution": "4k"}})
        self.assertTrue(bad["result"]["isError"])
        from clipper import i18n
        i18n.set_language("en")


if __name__ == "__main__":
    unittest.main(verbosity=2)
