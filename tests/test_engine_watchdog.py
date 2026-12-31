"""Tests for the GSI watchdog / config self-heal failsafes."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from clipper import i18n
from clipper.config import DEFAULTS
from clipper.engine import Engine


class FakeCfg:
    def __init__(self, root: Path):
        self.data_dir = root
        self.values = {"capture.game_exe": "cs2.exe"}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def section(self, name):
        if name == "capture":
            return dict(DEFAULTS["capture"])
        return {}


class GsiWatchdogTests(unittest.TestCase):
    def setUp(self):
        i18n.set_language("en")
        self.td = tempfile.TemporaryDirectory()
        self.eng = Engine(FakeCfg(Path(self.td.name)), None, None)
        self.alerts = []
        self.eng.alert_cb = lambda title, msg: self.alerts.append((title, msg))

    def tearDown(self):
        i18n.set_language("en")
        self.td.cleanup()

    def test_alerts_when_cs2_runs_without_gsi_data(self):
        eng = self.eng
        eng.cs2_running = True
        eng._check_gsi_watchdog(100.0)
        eng._check_gsi_watchdog(111.0)
        self.assertIsNone(eng.gsi_watchdog)
        self.assertEqual(self.alerts, [])
        eng._check_gsi_watchdog(112.5)  # >12s grace without any GSI payload
        self.assertIsNotNone(eng.gsi_watchdog)
        self.assertEqual(len(self.alerts), 1)
        self.assertIn("NOT be recorded", self.alerts[0][1])
        self.assertIn("Close CS2", self.alerts[0][1])
        # No alert spam while the condition persists.
        eng._check_gsi_watchdog(113.0)
        self.assertEqual(len(self.alerts), 1)
        # A GSI payload clears the warning.
        eng.last_gsi_at = 113.0
        eng._check_gsi_watchdog(113.2)
        self.assertIsNone(eng.gsi_watchdog)
        # Data stops again -> after 12s it warns again.
        eng._check_gsi_watchdog(126.0)
        self.assertIsNotNone(eng.gsi_watchdog)
        self.assertEqual(len(self.alerts), 2)
        # Closing CS2 clears the banner.
        eng.cs2_running = False
        eng._check_gsi_watchdog(127.0)
        self.assertIsNone(eng.gsi_watchdog)

    def test_warning_mentions_repaired_config(self):
        eng = self.eng
        eng.cs2_running = True
        eng._check_gsi_watchdog(200.0)
        eng._gsi_cfg_repaired_while_cs2 = True
        eng._check_gsi_watchdog(212.5)
        self.assertEqual(len(self.alerts), 1)
        self.assertIn("repaired", self.alerts[0][1])
        self.assertIn("restarted", self.alerts[0][1])

    def test_tick_repairs_stale_gsi_config(self):
        eng = self.eng
        with patch("clipper.engine.is_process_running", return_value=False), \
                patch("clipper.installer.find_cs2_csgo_dir", return_value=Path("C:/fake/csgo")), \
                patch("clipper.installer.gsi_cfg_current", return_value=False), \
                patch("clipper.installer.install_gsi_cfg", return_value=(True, "cfg-path")) as inst:
            eng.tick(20.0)
        inst.assert_called_once()
        self.assertFalse(eng.gsi_install_pending)
        self.assertEqual(eng._gsi_csgo_dir, Path("C:/fake/csgo"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
