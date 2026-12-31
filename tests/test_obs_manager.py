"""Tests for managed portable OBS download/extract/config helpers."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from clipper import obs_config, obs_manager


class FakeCfg:
    def __init__(self, data_dir: Path, **vals):
        self.data_dir = data_dir
        self.vals = vals

    def get(self, key, default=None):
        return self.vals.get(key, default)

    def section(self, name):
        if name == "gsi":
            return {"host": "127.0.0.1", "port": 32123, "token": "tok"}
        return {}


class ObsManagerTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.cfg = FakeCfg(self.root / "data", **{"obs.managed": True})
        obs_config.set_obs_config_dir(None)

    def tearDown(self):
        obs_config.set_obs_config_dir(None)
        self.td.cleanup()

    def _make_zip(self, path: Path, prefix: str = "") -> None:
        with zipfile.ZipFile(path, "w") as z:
            base = prefix.strip("/") + "/" if prefix.strip("/") else ""
            z.writestr(base + "bin/64bit/obs64.exe", b"fake obs exe")
            z.writestr(base + "data/obs-studio/foo.txt", "data")
            z.writestr(base + "core/obs.dll", b"dll")
            # Path traversal attempt (must be skipped)
            z.writestr(base + "../evil.txt", "evil")

    def test_extract_preserves_config_and_portable_marker(self):
        with patch.dict(os.environ, {"ROUNDREEL_OBS_DIR": str(self.root / "obs")}):
            zpath = self.root / "obs.zip"
            self._make_zip(zpath, prefix="OBS-Studio-Test-Windows-x64")
            # Pre-existing managed config (e.g. settings changed before download finished)
            keep = obs_manager.managed_obs_config_dir(self.cfg) / "basic" / "keep.txt"
            keep.parent.mkdir(parents=True, exist_ok=True)
            keep.write_text("keep", encoding="utf-8")
            ok, msg = obs_manager.extract_managed_obs_zip(zpath, self.cfg)
            self.assertTrue(ok, msg)
            self.assertTrue(obs_manager.managed_obs_ready(self.cfg))
            self.assertTrue((obs_manager.managed_obs_root(self.cfg) / "portable_mode.txt").is_file())
            self.assertTrue(keep.is_file())
            self.assertFalse((self.root / "evil.txt").exists())
            self.assertTrue((obs_manager.managed_obs_root(self.cfg) / "core" / "obs.dll").is_file())

    def test_extract_rejects_zip_without_exe(self):
        with patch.dict(os.environ, {"ROUNDREEL_OBS_DIR": str(self.root / "obs")}):
            zpath = self.root / "bad.zip"
            with zipfile.ZipFile(zpath, "w") as z:
                z.writestr("readme.txt", "no obs")
            ok, msg = obs_manager.extract_managed_obs_zip(zpath, self.cfg)
            self.assertFalse(ok)
            self.assertIn("obs64.exe", msg)

    def test_managed_ws_config_picks_free_port_and_keeps_password(self):
        with patch.dict(os.environ, {"ROUNDREEL_OBS_DIR": str(self.root / "obs")}):
            obs_config.set_obs_config_dir(obs_manager.managed_obs_config_dir(self.cfg))
            with patch("clipper.obs_manager.free_port", return_value=4567):
                ws1 = obs_manager.ensure_managed_ws_config(self.cfg)
            self.assertEqual(ws1["server_port"], 4567)
            self.assertTrue(ws1["server_enabled"])
            self.assertTrue(ws1["server_password"])
            # Existing free port + password are preserved.
            with patch("clipper.obs_manager.port_in_use", return_value=False), \
                    patch("clipper.obs_manager.free_port", return_value=4999):
                ws2 = obs_manager.ensure_managed_ws_config(self.cfg)
            self.assertEqual(ws2["server_port"], 4567)
            self.assertEqual(ws2["server_password"], ws1["server_password"])
            # If the old port is busy (e.g. another OBS), pick a new free port.
            with patch("clipper.obs_manager.port_in_use", return_value=True), \
                    patch("clipper.obs_manager.free_port", return_value=4568):
                ws3 = obs_manager.ensure_managed_ws_config(self.cfg)
            self.assertEqual(ws3["server_port"], 4568)
            self.assertEqual(ws3["server_password"], ws1["server_password"])

    def test_obs_is_running_ignores_user_obs_in_managed_mode(self):
        with patch("clipper.obs_manager.is_managed_obs_running", return_value=False) as managed, \
                patch("clipper.util.is_process_running", return_value=True) as any_obs:
            self.assertFalse(obs_manager.obs_is_running(self.cfg))
            managed.assert_called_once()
            any_obs.assert_not_called()
        with patch("clipper.obs_manager.is_managed_obs_running", return_value=True), \
                patch("clipper.util.is_process_running", return_value=False):
            self.assertTrue(obs_manager.obs_is_running(self.cfg))

    def test_auto_prepare_managed_pending_does_not_use_system_obs(self):
        from clipper.installer import auto_prepare
        cfg = FakeCfg(self.root / "data", **{
            "obs.managed": True,
            "capture.cs2_dir": str(self.root / "no-cs2"),
            "obs.profile": "RoundReel",
            "obs.collection": "RoundReel",
        })
        with patch.dict(os.environ, {"ROUNDREEL_OBS_DIR": str(self.root / "obs")}):
            res = auto_prepare(cfg)
            self.assertTrue(res.get("obs_needs_download"))
            self.assertFalse(res.get("obs_ok"))
            self.assertEqual(Path(res["obs_exe"]), obs_manager.managed_obs_exe(cfg))
            self.assertEqual(obs_config.obs_config_dir(), obs_manager.managed_obs_config_dir(cfg))

    def test_managed_root_resolution(self):
        with patch.dict(os.environ, {"ROUNDREEL_OBS_DIR": str(self.root / "explicit")}):
            self.assertEqual(obs_manager.managed_obs_root(self.cfg), self.root / "explicit")
        with patch.dict(os.environ, {"ROUNDREEL_HOME": str(self.root / "home")}):
            os.environ.pop("ROUNDREEL_OBS_DIR", None)
            self.assertEqual(obs_manager.managed_obs_root(self.cfg), self.root / "home" / "obs-portable")


if __name__ == "__main__":
    unittest.main(verbosity=2)
