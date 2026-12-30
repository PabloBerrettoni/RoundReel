"""Tests for highlight grouping + ffmpeg rendering on a synthetic recording."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from clipper.captions import build_caption
from clipper.config import Config, DEFAULTS
from clipper.highlights import build_clip_defs, group_kills
from clipper import media


def kill(t, rnd=1, rk=1, weapon="AK-47", hs=False, clippable=True):
    return {"type": "kill", "t": t, "round": rnd, "round_kills": rk, "weapon": weapon,
            "headshot": hs, "clippable": clippable, "map": "de_mirage", "mode": "competitive"}


class HighlightTests(unittest.TestCase):
    def test_grouping_same_round_and_gap(self):
        ks = [kill(100.0, rnd=1, rk=1), kill(103.0, rnd=1, rk=2), kill(112.0, rnd=1, rk=3),
              kill(130.0, rnd=2, rk=1)]
        groups = group_kills(ks, merge_gap=10.0)
        self.assertEqual([len(g) for g in groups], [3, 1])

    def test_one_clip_per_round_even_with_big_gaps(self):
        # 4 kills in the SAME round, 15 s apart each (old logic made two 2K clips)
        ks = [kill(100.0 + i * 15.0, rnd=7, rk=i + 1) for i in range(4)]
        groups = group_kills(ks, merge_gap=10.0)
        self.assertEqual([len(g) for g in groups], [4])
        clips = build_clip_defs(ks, session_id="s", rec_started_at=90.0, rec_duration=200.0,
                                clips_cfg=DEFAULTS["clips"], recording="x.mkv", map_name="de_dust2")
        self.assertEqual(len(clips), 1)
        self.assertEqual(clips[0]["kind"], "multi4")
        self.assertEqual(clips[0]["kills_count"], 4)
        self.assertLessEqual(clips[0]["start_offset"], 10.0)   # includes first kill (offset 10)
        self.assertGreaterEqual(clips[0]["end_offset"], 55.0)  # includes last kill (offset 55)

    def test_same_round_number_far_apart_is_two_matches(self):
        # always_record sessions can span several matches: same round number much later -> new clip
        ks = [kill(100.0, rnd=5), kill(104.0, rnd=5), kill(1000.0, rnd=5), kill(1003.0, rnd=5)]
        groups = group_kills(ks, merge_gap=10.0)
        self.assertEqual([len(g) for g in groups], [2, 2])

    def test_kills_spread_beyond_max_duration_stay_in_one_clip(self):
        base = 500.0
        # 4 kills spread over 65 s in one round; max_duration 30 s must NOT drop any kill
        offs = [5.0, 25.0, 45.0, 70.0]
        ks = [kill(base + o, rnd=3, rk=i + 1) for i, o in enumerate(offs)]
        clips = build_clip_defs(ks, session_id="s", rec_started_at=base, rec_duration=120.0,
                                clips_cfg={**DEFAULTS["clips"], "max_duration": 30.0},
                                recording="x.mkv")
        self.assertEqual(len(clips), 1)
        c = clips[0]
        self.assertEqual(c["kills_count"], 4)
        self.assertEqual(c["kind"], "multi4")
        self.assertLessEqual(c["start_offset"], 5.0)
        self.assertGreaterEqual(c["end_offset"], 70.0)
        self.assertGreater(c["duration"], 30.0)  # long round -> long single clip is fine

    def test_long_round_squeezes_padding_to_fit_max_duration(self):
        base = 600.0
        ks = [kill(base + 10.0, rnd=1, rk=1), kill(base + 30.0, rnd=1, rk=2)]  # span 20 s
        clips = build_clip_defs(ks, session_id="s", rec_started_at=base, rec_duration=100.0,
                                clips_cfg={**DEFAULTS["clips"], "pre_roll": 10.0, "post_roll": 10.0, "max_duration": 30.0},
                                recording="x.mkv")
        self.assertEqual(len(clips), 1)
        c = clips[0]
        self.assertLessEqual(c["start_offset"], 10.0)
        self.assertGreaterEqual(c["end_offset"], 30.0)
        self.assertLessEqual(c["duration"], 30.0 + 1e-6)

    def test_non_round_modes_group_by_time_gap(self):
        # Deathmatch/community kills all share round 0; they must not merge into a giant clip.
        base = 100.0
        dm = [dict(kill(base + t, rnd=0, rk=i + 1), mode="deathmatch")
              for i, t in enumerate((0.0, 4.0, 8.0, 30.0))]
        groups = group_kills(dm, merge_gap=10.0)
        self.assertEqual([len(g) for g in groups], [3, 1])
        # A round-based mode still merges all kills of the same round across long gaps.
        comp = [kill(base + t, rnd=3, rk=i + 1) for i, t in enumerate((0.0, 20.0, 50.0))]
        self.assertEqual([len(g) for g in group_kills(comp, merge_gap=10.0)], [3])

    def test_split_kills_across_two_rounds_are_two_clips(self):
        ks = [kill(100.0, rnd=1, rk=1), kill(102.0, rnd=1, rk=2), kill(110.0, rnd=2, rk=1), kill(112.0, rnd=2, rk=2)]
        groups = group_kills(ks, merge_gap=10.0)
        self.assertEqual([len(g) for g in groups], [2, 2])

    def test_clip_windows_and_kinds(self):
        base = 1000.0
        events = [
            {"type": "round_end", "t": base + 14.0, "round": 1, "player_won": True},
            kill(base + 10.0, rnd=1, rk=1, weapon="AK-47", hs=True),
            kill(base + 12.0, rnd=1, rk=2, weapon="AK-47", hs=True),
            kill(base + 60.0, rnd=2, rk=1, weapon="AWP", hs=False),
            kill(base + 200.0, rnd=3, rk=1, clippable=False),  # practice kill, must be ignored
        ]
        rec_started = base - 10.0
        clips = build_clip_defs(events, session_id="s1", rec_started_at=rec_started, rec_duration=500.0,
                                clips_cfg=DEFAULTS["clips"], recording="sessions/x.mkv", map_name="de_mirage")
        self.assertEqual(len(clips), 2)
        c1, c2 = clips
        self.assertEqual(c1["kind"], "multi2")
        self.assertEqual(c1["title"], "2K")
        self.assertEqual(c1["kills_count"], 2)
        self.assertEqual(c1["headshots"], 2)
        self.assertEqual(c1["start_offset"], 20.0 - 4.0 + 10.0 - 10.0 + 0.0)  # kill at offset 20; pre 4 -> 16
        self.assertAlmostEqual(c1["start_offset"], 16.0)
        self.assertAlmostEqual(c1["end_offset"], 22.0 + 4.0)
        self.assertTrue(c1["player_won"])
        self.assertGreater(c1["score"], 30)
        self.assertEqual(c2["kind"], "kill")
        self.assertEqual(c2["weapon"], "AWP")
        self.assertIn("AWP", c2["caption"])
        self.assertIn("Mirage", c2["caption"])

    def test_ace_and_max_duration(self):
        base = 2000.0
        ks = [kill(base + 5 + i * 3, rnd=7, rk=i + 1, hs=(i == 0)) for i in range(5)]
        clips = build_clip_defs(ks, session_id="s2", rec_started_at=base, rec_duration=60.0,
                                clips_cfg={**DEFAULTS["clips"], "max_duration": 15.0}, recording="x.mkv")
        self.assertEqual(len(clips), 1)
        c = clips[0]
        self.assertEqual(c["kind"], "ace")
        self.assertEqual(c["title"], "ACE")
        self.assertLessEqual(c["duration"], 15.0 + 1e-6)
        self.assertGreaterEqual(c["start_offset"], 0.0)
        self.assertIn("ACE en", c["caption"])

    def test_kills_before_recording_are_skipped(self):
        events = [kill(900.0, rnd=1, rk=1)]  # before rec started at 1000
        clips = build_clip_defs(events, session_id="s3", rec_started_at=1000.0, rec_duration=100.0,
                                clips_cfg=DEFAULTS["clips"], recording="x.mkv")
        self.assertEqual(clips, [])


class MediaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.cfg = Config()
        cls.rec = cls.dir / "rec.mkv"
        ff = media.ffmpeg_path(cls.cfg)
        # 6 seconds, 1920x1080@60 testsrc + two audio tracks (game = 440Hz on Track1, mic = silence on Track2)
        cmd = [ff, "-y", "-hide_banner", "-loglevel", "error",
               "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=60:duration=6",
               "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=6",
               "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000:d=6",
               "-map", "0:v", "-map", "1:a", "-map", "2:a",
               "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "128k", "-ac", "2",
               "-metadata:s:a:0", "title=Track1", "-metadata:s:a:1", "title=Track2",
               str(cls.rec)]
        p = subprocess.run(cmd, capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError(p.stderr)
        cls.prob = media.probe(cls.cfg, cls.rec)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_probe(self):
        p = self.prob
        self.assertEqual((p["width"], p["height"]), (1920, 1080))
        self.assertEqual(p["audio_streams"], 2)
        self.assertAlmostEqual(p["fps"], 60.0, places=1)
        self.assertAlmostEqual(p["duration"], 6.0, delta=0.2)

    def test_render_vertical_mix(self):
        out = self.dir / "v_mix.mp4"
        media.render_variant(self.cfg, recording=self.rec, prob=self.prob, start=0.5, duration=2.0,
                             fmt="vertical", audio_mode="mix", out_path=out)
        p = media.probe(self.cfg, out)
        self.assertEqual((p["width"], p["height"]), (1080, 1920))
        self.assertAlmostEqual(p["duration"], 2.0, delta=0.15)
        self.assertEqual(p["audio_streams"], 1)
        self.assertEqual(p["video_codec"], "h264")
        self.assertEqual(p["audio_codecs"], ["aac"])
        # moov atom at the front (faststart)
        head = out.read_bytes()[:4096]
        self.assertIn(b"ftyp", head)

    def test_render_horizontal_game(self):
        out = self.dir / "h_game.mp4"
        media.render_variant(self.cfg, recording=self.rec, prob=self.prob, start=2.0, duration=1.5,
                             fmt="horizontal", audio_mode="game", out_path=out)
        p = media.probe(self.cfg, out)
        self.assertEqual((p["width"], p["height"]), (1920, 1080))
        self.assertAlmostEqual(p["duration"], 1.5, delta=0.15)
        # audio should contain the 440Hz sine (mean volume not -inf)
        ff = media.ffmpeg_path(self.cfg)
        r = subprocess.run([ff, "-hide_banner", "-i", str(out), "-af", "volumedetect", "-f", "null", "-"],
                           capture_output=True, text=True)
        self.assertIn("mean_volume", r.stderr)
        line = [l for l in r.stderr.splitlines() if "mean_volume" in l][0]
        val = float(line.split("mean_volume:")[1].split("dB")[0])
        self.assertGreater(val, -40.0)

    def test_render_mic_only_is_quiet_and_missing_mic_falls_back(self):
        out = self.dir / "h_mic.mp4"
        media.render_variant(self.cfg, recording=self.rec, prob=self.prob, start=1.0, duration=1.0,
                             fmt="horizontal", audio_mode="mic", out_path=out)
        ff = media.ffmpeg_path(self.cfg)
        r = subprocess.run([ff, "-hide_banner", "-i", str(out), "-af", "volumedetect", "-f", "null", "-"],
                           capture_output=True, text=True)
        line = [l for l in r.stderr.splitlines() if "mean_volume" in l][0]
        val = float(line.split("mean_volume:")[1].split("dB")[0])
        self.assertLess(val, -60.0)  # mic track is silence
        # fake single-audio recording -> mix falls back to game
        graph, used = media.audio_graph(DEFAULTS["audio"], "mix", n_streams=1, has_music=False)
        self.assertIn("[0:a:0]volume", graph)
        self.assertNotIn("[0:a:1]", graph)
        self.assertFalse(used)

    def test_multi_segment_audio_keeps_each_segment(self):
        # Regression: ffmpeg reused segment 1's audio in later highlight segments.
        # 4 s recording: 440 Hz for 0-2 s, 880 Hz for 2-4 s.
        ff = media.ffmpeg_path(self.cfg)
        rec = self.dir / "tones.mkv"
        cmd = [ff, "-y", "-hide_banner", "-loglevel", "error",
               "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=60:duration=4",
               "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
               "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=2",
               "-filter_complex", "[1:a][2:a]concat=n=2:v=0:a=1,pan=stereo|c0=c0|c1=c0[a]",
               "-map", "0:v", "-map", "[a]",
               "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "128k", str(rec)]
        p = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr[-500:])
        prob = media.probe(self.cfg, rec)
        out = self.dir / "hl_audio.mp4"
        ref = self.dir / "seg2_ref.mp4"
        segs = [(0.5, 1.0), (2.5, 1.0)]
        media.render_variant(self.cfg, recording=rec, prob=prob, start=0.5, duration=1.0,
                             fmt="vertical", audio_mode="game", out_path=out, segments=segs)
        media.render_variant(self.cfg, recording=rec, prob=prob, start=2.5, duration=1.0,
                             fmt="vertical", audio_mode="game", out_path=ref)
        pr = media.probe(self.cfg, out)
        self.assertEqual((pr["width"], pr["height"]), (1080, 1920))
        self.assertAlmostEqual(pr["duration"], 2.0, delta=0.2)
        import array
        def pcm(path, start, dur, rate=8000):
            raw = subprocess.run([ff, "-v", "error", "-ss", str(start), "-t", str(dur), "-i", str(path),
                                  "-vn", "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"],
                                 capture_output=True).stdout
            a = array.array("h"); a.frombytes(raw); return a
        # 0.4-0.9 s inside each segment (avoid cut boundaries)
        a = pcm(out, 0.4, 0.5); b = pcm(out, 1.4, 0.5); r = pcm(ref, 0.4, 0.5)
        def corr(x, y):
            n = min(len(x), len(y)); x = x[:n]; y = y[:n]
            mx = sum(x) / n; my = sum(y) / n
            num = sum((xi - mx) * (yi - my) for xi, yi in zip(x, y))
            dx = sum((xi - mx) ** 2 for xi in x) ** 0.5
            dy = sum((yi - my) ** 2 for yi in y) ** 0.5
            return num / (dx * dy) if dx and dy else 0.0
        # second segment must match its true source (880 Hz), not the first segment (440 Hz)
        self.assertGreater(corr(b, r), 0.9)
        self.assertLess(corr(a, b), 0.3)

    def test_resolution_presets(self):
        self.assertEqual(media.output_dims({"resolution": "1080p"}, "vertical"), (1080, 1920, "vertical"))
        self.assertEqual(media.output_dims({"resolution": "1080p"}, "horizontal"), (1920, 1080, "horizontal"))
        self.assertEqual(media.output_dims({"resolution": "720p"}, "vertical"), (720, 1280, "vertical"))
        self.assertEqual(media.output_dims({"resolution": "720p"}, "horizontal"), (1280, 720, "horizontal"))
        self.assertEqual(media.output_dims({"resolution": "480p"}, "vertical"), (480, 854, "vertical"))
        self.assertEqual(media.output_dims({"resolution": "480p"}, "horizontal"), (854, 480, "horizontal"))
        self.assertEqual(media.normalize_resolution("nope"), "1080p")
        legacy = {"vertical_width": 540, "vertical_height": 960}
        self.assertEqual(media.output_dims(legacy, "vertical"), (540, 960, "vertical"))

    def test_mix_audio_keeps_microphone_with_ducking(self):
        # Regression: with duck_game=true the mic filter label was reused for the sidechain
        # and the mix, so ffmpeg dropped the mic and "Game + Microphone" clips had game only.
        ff = media.ffmpeg_path(self.cfg)
        rec = self.dir / "two_tones.mkv"
        subprocess.run([ff, "-y", "-hide_banner", "-loglevel", "error",
                        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
                        "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=2",
                        "-map", "0:a", "-map", "1:a", "-c:a", "pcm_s16le", str(rec)], check=True)
        graph, used = media.audio_graph(DEFAULTS["audio"], "mix", n_streams=2, has_music=False)
        self.assertFalse(used)
        self.assertIn("asplit", graph)
        out = self.dir / "mix_tones.wav"
        p = subprocess.run([ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(rec),
                            "-filter_complex", graph, "-map", "[aout]", "-t", "1.0", str(out)],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr[-500:])
        raw = subprocess.run([ff, "-v", "error", "-i", str(out), "-ac", "1", "-ar", "8000",
                              "-f", "s16le", "-"], capture_output=True).stdout
        import array
        import math
        a = array.array("h")
        a.frombytes(raw[:len(raw) // 2 * 2])
        a = a[1000:5000]

        def energy(freq):
            w = 2 * math.pi * freq / 8000.0
            re = sum(x * math.cos(w * i) for i, x in enumerate(a))
            im = sum(x * math.sin(w * i) for i, x in enumerate(a))
            return (re * re + im * im) / max(1, len(a) * len(a))

        e440, e880 = energy(440.0), energy(880.0)
        self.assertGreater(e440, 0.0)
        self.assertGreater(e880, e440 * 0.2)  # mic tone is really present in the mix

    def test_black_video_detection(self):
        ff = media.ffmpeg_path(self.cfg)
        black = self.dir / "black.mp4"
        subprocess.run([ff, "-y", "-v", "error", "-f", "lavfi",
                        "-i", "color=c=black:s=640x360:r=60:d=2", "-c:v", "libx264",
                        "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(black)], check=True)
        self.assertTrue(media.is_black_video(self.cfg, black, 2.0))
        self.assertFalse(media.is_black_video(self.cfg, self.rec, 4.0))

    def test_thumbnail(self):
        out = self.dir / "thumb.jpg"
        self.assertTrue(media.make_thumbnail(self.cfg, self.rec, 1.5, out))
        self.assertTrue(out.exists() and out.stat().st_size > 1000)

    def test_caption(self):
        c = build_caption("ace", map_name="de_mirage", kills_count=5, headshots=3, weapon="AK-47")
        self.assertIn("ACE en Mirage", c)
        self.assertIn("#cs2", c)
        self.assertLessEqual(len(c), 2200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
