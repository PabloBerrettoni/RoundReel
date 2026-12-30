"""Tests for the generated OBS scene (mic selection + valid filter ids)."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from clipper import media, obs_config
from clipper.installer import (_parse_library_folders, find_cs2_csgo_dir, gsi_cfg_current,
                               install_gsi_cfg)


class ObsSceneTests(unittest.TestCase):
    def test_microphone_filters_use_existing_obs_ids(self):
        scene = obs_config.build_scene_collection("Test", mic_device_id="default")
        mic = next(s for s in scene["sources"] if s["name"] == "Microphone")
        self.assertEqual(mic["settings"]["device_id"], "default")
        ids = {f["id"] for f in mic["filters"]}
        vids = {f["versioned_id"] for f in mic["filters"]}
        # OBS <= 31 does NOT have compressor_filter_v2 / limiter_filter_v2.
        self.assertIn("compressor_filter", ids)
        self.assertIn("limiter_filter", ids)
        self.assertNotIn("compressor_filter_v2", vids)
        self.assertNotIn("limiter_filter_v2", vids)

    def test_capture_modes(self):
        display = obs_config.build_scene_collection("Test", capture_mode="display")
        src = next(s for s in display["sources"] if s["id"] == "monitor_capture")
        self.assertEqual(src["name"], "Display Capture")
        self.assertTrue(src["settings"].get("monitor_id"))
        scene = next(s for s in display["sources"] if s["id"] == "scene")
        names = [i["name"] for i in scene["settings"]["items"]]
        self.assertIn("Display Capture", names)
        window = obs_config.build_scene_collection("Test", capture_mode="window")
        self.assertTrue(any(s["id"] == "window_capture" for s in window["sources"]))
        game = obs_config.build_scene_collection("Test", capture_mode="game")
        gsrc = next(s for s in game["sources"] if s["id"] == "game_capture")
        self.assertEqual(gsrc["name"], "Game Capture")
        self.assertEqual(obs_config.normalize_capture_mode("nope"), "game")
        self.assertTrue(obs_config.primary_monitor_id().startswith("\\\\.\\DISPLAY"))

    def test_find_cs2_custom_dir_and_vdf_parse(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            csgo = root / "Counter-Strike Global Offensive" / "game" / "csgo"
            (csgo / "cfg").mkdir(parents=True)
            cfg = {"capture.cs2_dir": str(root / "Counter-Strike Global Offensive")}
            class C:
                def get(self, k, d=None): return cfg.get(k, d)
            self.assertEqual(find_cs2_csgo_dir(C()), csgo)
            # An explicit but invalid cs2_dir must NOT fall back to the real Steam install.
            bad = {"capture.cs2_dir": str(root / "does-not-exist")}
            class Bad:
                def get(self, k, d=None): return bad.get(k, d)
            self.assertIsNone(find_cs2_csgo_dir(Bad()))
            vdf = root / "libraryfolders.vdf"
            vdf.write_text('"libraryfolders" { "1" { "path" "D:\\\\SteamLibrary" } }', encoding="utf-8")
            libs = _parse_library_folders(vdf)
            self.assertEqual(libs[0], Path(r"D:\SteamLibrary"))

    def test_gsi_cfg_install_and_current(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            csgo = root / "game" / "csgo"
            (csgo / "cfg").mkdir(parents=True)
            class C:
                def get(self, k, default=None):
                    return {"capture.cs2_dir": str(csgo)}.get(k, default)
                def section(self, name):
                    if name == "gsi":
                        return {"host": "127.0.0.1", "port": 32123, "token": "tok"}
                    if name == "capture":
                        return {"cs2_dir": str(csgo)}
                    return {}
            c = C()
            self.assertFalse(gsi_cfg_current(c))
            ok, _msg = install_gsi_cfg(c)
            self.assertTrue(ok)
            self.assertTrue(gsi_cfg_current(c))
            target = csgo / "cfg" / "gamestate_integration_roundreel.cfg"
            self.assertIn('"uri" "http://127.0.0.1:32123"', target.read_text(encoding="utf-8"))
            target.write_text("stale", encoding="utf-8")
            self.assertFalse(gsi_cfg_current(c))
            ok, _msg = install_gsi_cfg(c)
            self.assertTrue(ok)
            self.assertTrue(gsi_cfg_current(c))

    def test_mic_endpoint_validation(self):
        good = "{0.0.1.00000000}.{60bc2b2c-3e0d-46ea-8b9a-23f3ad998860}"
        self.assertTrue(obs_config._MIC_ENDPOINT_RE.match(good))
        self.assertFalse(obs_config._MIC_ENDPOINT_RE.match("default"))
        self.assertFalse(obs_config._MIC_ENDPOINT_RE.match('bad"; rm -rf'))


if __name__ == "__main__":
    unittest.main(verbosity=2)
