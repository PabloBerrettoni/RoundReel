"""Unit tests for the worker's in-game rendering gate and live clip creation."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from clipper.library import Library
from clipper.worker import Worker


class FakeCfg:
    def __init__(self, **values):
        self.values = values
        self.data_dir = None
        self.media_dir = None
        self.clips_dir = None

    def get(self, key, default=None):
        return self.values.get(key, default)

    def section(self, name):
        if name == "clips":
            return {
                "pre_roll": 4.0, "post_roll": 4.0, "merge_gap": 10.0,
                "max_duration": 45.0, "min_kills": 1, "video_mode": "vertical",
            }
        return {}


class FakeLib:
    def __init__(self, clips):
        self.clips = clips

    def all_clips(self):
        return [dict(c) for c in self.clips]


class WorkerRenderGateTests(unittest.TestCase):
    def make(self, **cfg):
        values = {
            "capture.game_exe": "cs2.exe",
            "clips.auto_render_min_kills": 2,
            "clips.render_in_game": False,
        }
        values.update(cfg)
        clips = [{
            "id": "c1", "kills_count": 2, "recording": "sessions/x.mkv",
            "variants": {}, "skipped": False,
        }]
        return Worker(FakeCfg(**values), FakeLib(clips), None)

    def test_render_blocking_respects_toggle(self):
        w = self.make()
        with patch("clipper.worker.is_process_running", return_value=True):
            self.assertTrue(w._render_blocked_by_game())
            self.assertTrue(w._cancel_auto_render())
        with patch("clipper.worker.is_process_running", return_value=False):
            self.assertFalse(w._render_blocked_by_game())
            self.assertFalse(w._cancel_auto_render())
        w = self.make(**{"clips.render_in_game": True})
        with patch("clipper.worker.is_process_running", return_value=True):
            self.assertFalse(w._render_blocked_by_game())
            self.assertFalse(w._cancel_auto_render())

    def test_backfill_runs_in_game_only_when_enabled(self):
        calls = []
        w = self.make()
        w._render_variant = lambda cid, fmt, audio, cancel_check=None: calls.append((cid, fmt, audio)) or Path("x")
        with patch("clipper.worker.is_process_running", return_value=True):
            w._backfill_variants()
        self.assertEqual(calls, [])

        w = self.make(**{"clips.render_in_game": True})
        w._render_variant = lambda cid, fmt, audio, cancel_check=None: calls.append((cid, fmt, audio)) or Path("x")
        with patch("clipper.worker.is_process_running", return_value=True):
            w._backfill_variants()
        self.assertEqual(calls, [("c1", "vertical", "mix"), ("c1", "horizontal", "mix")])


class LiveClipTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.cfg = FakeCfg(**{"clips.render_in_game": False, "capture.game_exe": "cs2.exe"})
        self.cfg.data_dir = self.root / "data"
        self.cfg.media_dir = self.root / "media"
        self.cfg.clips_dir = self.cfg.media_dir / "clips"
        self.cfg.sessions_dir = self.cfg.media_dir / "sessions"
        for d in (self.cfg.data_dir, self.cfg.clips_dir, self.cfg.sessions_dir,
                  self.cfg.data_dir / "sessions"):
            d.mkdir(parents=True, exist_ok=True)
        (self.cfg.sessions_dir / "rec.mkv").write_bytes(b"fake")
        self.lib = Library(self.cfg.data_dir / "library.json")
        self.worker = Worker(self.cfg, self.lib, None)
        self.sid = "20260101-000000-de_mirage"

    def tearDown(self):
        self.td.cleanup()

    def _kill(self, t, rnd, rk=1):
        return {"type": "kill", "t": 1000.0 + t, "round": rnd, "round_kills": rk,
                "headshot": False, "weapon": "AK-47", "clippable": True,
                "map": "de_mirage", "mode": "competitive", "kills_total": rk}
    def _round_end(self, t, rnd):
        return {"type": "round_end", "t": 1000.0 + t, "round": rnd, "player_won": True}

    def test_live_clips_wait_for_round_end_and_do_not_duplicate_or_resurrect(self):
        events = [self._kill(10.0, 1), self._kill(12.0, 1, 2), self._round_end(15.0, 1),
                  self._kill(30.0, 2)]
        base_job = {
            "type": "live_clips", "session_id": self.sid, "recording": "sessions/rec.mkv",
            "rec_started_at": 1000.0, "map": "de_mirage", "mode": "competitive",
        }
        with patch("clipper.worker.media.make_thumbnail", return_value=False), \
                patch("clipper.worker.media.probe", return_value={"duration": 40.0, "width": 1920, "height": 1080}):
            # Round 1 ended and its post-roll is fully written: clip 01 appears live.
            self.worker._live_clips({**base_job, "events": events[:3], "rec_now": 21.0})
            clips = self.lib.all_clips()
            self.assertEqual([c["id"] for c in clips], [f"{self.sid}-01"])
            self.assertEqual(clips[0]["round"], 1)
            # Running again does not duplicate it.
            self.worker._live_clips({**base_job, "events": events[:3], "rec_now": 22.0})
            self.assertEqual(len(self.lib.all_clips()), 1)
            # Round 2 has a kill but no round_end yet: must NOT appear live.
            self.worker._live_clips({**base_job, "events": events, "rec_now": 40.0})
            self.assertEqual(len(self.lib.all_clips()), 1)
            # User deletes the live clip -> it must not be recreated.
            self.worker.delete_clip(f"{self.sid}-01")
            self.worker._live_clips({**base_job, "events": events[:3], "rec_now": 23.0})
            self.assertEqual(self.lib.all_clips(), [])
            # Final session processing adds only the missing round 2 clip, not the deleted 01.
            (self.cfg.data_dir / "sessions" / f"{self.sid}.json").write_text(json.dumps({
                "id": self.sid, "status": "recorded", "recording": "sessions/rec.mkv",
                "rec_started_at": 1000.0, "map": "de_mirage", "mode": "competitive",
            }), encoding="utf-8")
            (self.cfg.data_dir / "sessions" / f"{self.sid}.events.jsonl").write_text(
                "\n".join(json.dumps(e) for e in events + [self._round_end(34.0, 2)]), encoding="utf-8")
            self.worker._process_session(self.sid)
            clips = self.lib.all_clips()
            self.assertEqual([c["id"] for c in clips], [f"{self.sid}-02"])
            self.assertEqual(clips[0]["round"], 2)

    def test_non_round_mode_waits_for_time_gap(self):
        dm_events = [
            {"type": "kill", "t": 1000.0 + 5, "round": 0, "round_kills": 1, "headshot": False,
             "weapon": "AK-47", "clippable": True, "map": "de_mirage", "mode": "deathmatch"},
        ]
        job = {
            "type": "live_clips", "session_id": "dm-session", "recording": "sessions/rec.mkv",
            "rec_started_at": 1000.0, "map": "de_mirage", "mode": "deathmatch",
            "events": dm_events,
        }
        with patch("clipper.worker.media.make_thumbnail", return_value=False):
            self.worker._live_clips({**job, "rec_now": 12.0})  # < merge_gap(10)+0.5 after kill
            self.assertEqual(self.lib.all_clips(), [])
            self.worker._live_clips({**job, "rec_now": 20.0})  # > merge_gap + margin
            self.assertEqual(len(self.lib.all_clips()), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
