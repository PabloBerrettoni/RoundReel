"""Tests for the generated OBS scene (mic selection + valid filter ids)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from clipper import obs_config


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

    def test_mic_endpoint_validation(self):
        good = "{0.0.1.00000000}.{60bc2b2c-3e0d-46ea-8b9a-23f3ad998860}"
        self.assertTrue(obs_config._MIC_ENDPOINT_RE.match(good))
        self.assertFalse(obs_config._MIC_ENDPOINT_RE.match("default"))
        self.assertFalse(obs_config._MIC_ENDPOINT_RE.match('bad"; rm -rf'))


if __name__ == "__main__":
    unittest.main(verbosity=2)
