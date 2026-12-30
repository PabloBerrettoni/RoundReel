"""Unit tests for GSI event extraction and the match-mode/map gate."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from clipper.config import DEFAULTS
from clipper.events import GsiTracker, is_clippable_map

CAPTURE = DEFAULTS["capture"]


def payload(
    *,
    map_name="de_mirage",
    mode="competitive",
    phase="live",
    round_num=1,
    round_phase="live",
    win_team=None,
    bomb=None,
    team="CT",
    kills=0,
    deaths=0,
    assists=0,
    mvps=0,
    round_kills=0,
    round_killhs=0,
    health=100,
    weapon="weapon_ak47",
    weapon_state="active",
    score_ct=0,
    score_t=0,
    win_field=None,
):
    p = {
        "provider": {"name": "Counter-Strike: Global Offensive", "appid": 730, "steamid": "76561198000000001"},
        "map": {
            "name": map_name, "mode": mode, "phase": phase, "round": round_num,
            "team_ct": {"score": score_ct}, "team_t": {"score": score_t},
        },
        "round": {"phase": round_phase},
        "player": {
            "steamid": "76561198000000001", "name": "Tester", "team": team,
            "state": {
                "health": health, "round_kills": round_kills, "round_killhs": round_killhs,
                "money": 800, "armor": 100,
            },
            "match_stats": {"kills": kills, "deaths": deaths, "assists": assists, "mvps": mvps, "score": 10},
            "weapons": {
                "weapon_0": {"name": weapon, "type": "Rifle" if "ak" in weapon or "m4" in weapon else "Pistol",
                             "state": weapon_state},
                "weapon_1": {"name": "weapon_knife", "type": "Knife", "state": "holstered"},
            },
        },
    }
    if win_team:
        p["round"]["win_team"] = win_team
    if bomb:
        p["round"]["bomb"] = bomb
    return p


class GateTests(unittest.TestCase):
    def test_modes(self):
        self.assertTrue(is_clippable_map("de_mirage", "competitive", CAPTURE))
        self.assertTrue(is_clippable_map("de_inferno", "premier", CAPTURE))
        self.assertTrue(is_clippable_map("de_nuke", "faceit", CAPTURE))
        self.assertTrue(is_clippable_map("cs_office", "competitive", CAPTURE))
        # Wingman (2v2) on official servers is recorded by default.
        self.assertTrue(is_clippable_map("de_inferno", "scrimcomp2v2", CAPTURE))
        self.assertTrue(is_clippable_map("de_inferno", "wingman", CAPTURE))
        # Wingman stays enabled even with an older config that only lists competitive/premier/faceit.
        old_cfg = {**CAPTURE, "clip_modes": ["competitive", "premier", "faceit"]}
        self.assertTrue(is_clippable_map("de_inferno", "scrimcomp2v2", old_cfg))
        for mode in ("deathmatch", "casual", "gungameprogressive", "custom", ""):
            self.assertFalse(is_clippable_map("de_mirage", mode, CAPTURE), mode)

    def test_extra_and_community_toggles(self):
        extra = {**CAPTURE, "record_extra": True}
        self.assertTrue(is_clippable_map("de_mirage", "deathmatch", extra))
        self.assertTrue(is_clippable_map("de_mirage", "casual", extra))
        self.assertTrue(is_clippable_map("de_mirage", "gungameprogressive", extra))
        self.assertTrue(is_clippable_map("workshop/3070244468", "competitive", extra))
        self.assertTrue(is_clippable_map("aim_botz", "competitive", extra))
        self.assertFalse(is_clippable_map("de_mirage", "custom", extra))
        community = {**CAPTURE, "record_community": True}
        self.assertTrue(is_clippable_map("de_mirage", "custom", community))
        self.assertTrue(is_clippable_map("retakes_office", "retakes", community))
        self.assertFalse(is_clippable_map("workshop/3070244468", "competitive", community))
        self.assertFalse(is_clippable_map("de_mirage", "deathmatch", community))
        both = {**CAPTURE, "record_extra": True, "record_community": True}
        self.assertTrue(is_clippable_map("workshop/123/aim_map", "custom", both))

    def test_maps(self):
        for name in ("workshop/3070244468", "am_redline", "aim_botz", "awp_lego_2", "1v1_mid", "training_aim", "de_mirage_practice", "fy_pool_day"):
            self.assertFalse(is_clippable_map(name, "competitive", CAPTURE), name)
        self.assertFalse(is_clippable_map("de_mirage", "competitive", {}))  # no modes configured


class TrackerTests(unittest.TestCase):
    def setUp(self):
        self.tr = GsiTracker(CAPTURE)
        self.t = 1000.0

    def feed(self, **kw):
        self.t += 0.2
        return self.tr.feed(payload(**kw), self.t)

    def types(self, events):
        return [e["type"] for e in events]

    def test_warmup_kills_ignored_then_live_kill(self):
        ev = self.feed(phase="warmup", round_num=0, round_phase="live", kills=2)  # warmup kills
        self.assertNotIn("kill", self.types(ev))
        self.assertIn("match_start", self.types(ev))
        ev = self.feed(phase="live", round_num=1, round_phase="freezetime", kills=2)  # freeze time: synced
        self.assertNotIn("kill", self.types(ev))
        # first real kill of the round
        ev = self.feed(phase="live", round_num=1, round_phase="live", kills=3, round_kills=1, round_killhs=1)
        kills = [e for e in ev if e["type"] == "kill"]
        self.assertEqual(len(kills), 1)
        k = kills[0]
        self.assertEqual(k["weapon"], "AK-47")
        self.assertTrue(k["headshot"])
        self.assertEqual(k["round_kills"], 1)
        self.assertEqual(k["round"], 1)
        self.assertTrue(k["clippable"])
        # next kill: no headshot delta -> body shot
        ev = self.feed(phase="live", round_num=1, round_phase="live", kills=4, round_kills=2, round_killhs=1)
        k2 = [e for e in ev if e["type"] == "kill"][0]
        self.assertFalse(k2["headshot"])
        self.assertEqual(k2["round_kills"], 2)

    def test_death_mvp_round_end_and_half(self):
        self.feed(phase="live", round_num=1, round_phase="live", kills=4, round_kills=2, score_ct=1, score_t=0)
        # CS2 bumps map.round as soon as the round is over: the ending payload carries round_num=2
        # but belongs to round 1.
        ev = self.feed(phase="live", round_num=2, round_phase="over", kills=4, deaths=1, round_kills=2,
                       win_team="CT", score_ct=2, score_t=0)
        self.assertIn("death", self.types(ev))
        self.assertIn("round_end", self.types(ev))
        re_ = [e for e in ev if e["type"] == "round_end"][0]
        self.assertTrue(re_["player_won"])
        self.assertEqual(re_["round"], 1)
        # the "over" payload must NOT be mistaken for the start of round 2
        self.assertNotIn("round_start", self.types(ev))
        # intermission: final mvp arrives here -> should still be detected (prev was live)
        ev = self.feed(phase="intermission", round_num=2, round_phase="over", kills=4, deaths=1, mvps=1,
                       win_team="CT", score_ct=2, score_t=0)
        self.assertIn("mvp", self.types(ev))
        self.assertEqual([e for e in ev if e["type"] == "mvp"][0]["round"], 1)
        # mvp repeated in every subsequent payload -> no duplicates
        ev = self.feed(phase="intermission", round_num=2, round_phase="over", kills=4, deaths=1, mvps=1,
                       win_team="CT", score_ct=2, score_t=0)
        self.assertNotIn("mvp", self.types(ev))
        # second half begins: no bogus kills
        ev = self.feed(phase="live", round_num=13, round_phase="freezetime", kills=4, deaths=1, mvps=1,
                       round_kills=0, team="T", score_ct=2, score_t=0)
        self.assertNotIn("kill", self.types(ev))
        ev = self.feed(phase="live", round_num=13, round_phase="live", kills=4, deaths=1, mvps=1, team="T",
                       score_ct=2, score_t=0)
        self.assertNotIn("kill", self.types(ev))

    def test_round_ending_kill_stays_in_same_round(self):
        # Real CS2 behaviour: while a round is live map.round = R; the payload that reports the
        # round-ending kill has round.phase="over" and map.round already bumped to R+1.
        self.feed(phase="live", round_num=2, round_phase="live", kills=10, round_kills=0)
        for i in (1, 2, 3):
            ev = self.feed(phase="live", round_num=2, round_phase="live", kills=10 + i, round_kills=i)
            self.assertEqual([e for e in ev if e["type"] == "kill"][0]["round"], 2)
        # 4th kill ends the round (e.g. after planting the bomb): raw round is now 3
        ev = self.feed(phase="live", round_num=3, round_phase="over", kills=14, round_kills=4,
                       win_team="CT", score_ct=3, score_t=0, mvps=1)
        kills = [e for e in ev if e["type"] == "kill"]
        self.assertEqual(len(kills), 1)
        self.assertEqual(kills[0]["round"], 2)           # same round as the other 3 kills
        self.assertEqual(kills[0]["round_kills"], 4)
        re_ = [e for e in ev if e["type"] == "round_end"]
        self.assertEqual(len(re_), 1)
        self.assertEqual(re_[0]["round"], 2)
        self.assertTrue(re_[0]["player_won"])
        self.assertNotIn("round_start", self.types(ev))  # round 3 hasn't started yet
        # the real start of round 3 happens in the next round's freeze time
        ev = self.feed(phase="live", round_num=3, round_phase="freezetime", kills=14, round_kills=0)
        rs = [e for e in ev if e["type"] == "round_start"]
        self.assertEqual(len(rs), 1)
        self.assertEqual(rs[0]["round"], 3)
        # and round 3 kills are labelled round 3
        self.feed(phase="live", round_num=3, round_phase="live", kills=14, round_kills=0)
        ev = self.feed(phase="live", round_num=3, round_phase="live", kills=15, round_kills=1)
        self.assertEqual([e for e in ev if e["type"] == "kill"][0]["round"], 3)

    def test_final_round_kills_at_gameover_stay_in_same_round(self):
        # Final round of a match: CS2 may report map.phase=gameover with map.round bumped and
        # round.phase NOT "over". The final kill must stay in the previous round.
        self.feed(phase="live", round_num=15, round_phase="live", kills=19, round_kills=0, team="T")
        self.feed(phase="live", round_num=15, round_phase="live", kills=20, round_kills=1, team="T")
        ev = self.feed(phase="gameover", round_num=16, round_phase="", kills=21, round_kills=2,
                       team="T", score_ct=5, score_t=13)
        ks = [e for e in ev if e["type"] == "kill"]
        self.assertEqual(len(ks), 1)
        self.assertEqual(ks[0]["round"], 15)
        self.assertEqual(ks[0]["round_kills"], 2)
        re_ = [e for e in ev if e["type"] == "round_end"]
        self.assertEqual(len(re_), 1)
        self.assertEqual(re_[0]["round"], 15)
        self.assertTrue(re_[0]["player_won"])  # inferred from the final score (T won)
        self.assertIn("match_end", self.types(ev))
        # Repeated gameover payloads don't duplicate events.
        ev = self.feed(phase="gameover", round_num=16, round_phase="", kills=21, round_kills=2,
                       team="T", score_ct=5, score_t=13)
        self.assertNotIn("round_end", self.types(ev))
        self.assertNotIn("kill", self.types(ev))

    def test_ace_five_kills_in_round(self):
        self.feed(phase="live", round_num=3, round_phase="live", kills=10, round_kills=0)
        total = 0
        for i in range(1, 6):
            ev = self.feed(phase="live", round_num=3, round_phase="live", kills=10 + i, round_kills=i,
                           round_killhs=0)
            ks = [e for e in ev if e["type"] == "kill"]
            self.assertEqual(len(ks), 1)
            self.assertEqual(ks[0]["round_kills"], i)
            total += 1
        self.assertEqual(total, 5)

    def test_gameover_then_rematch_same_map(self):
        self.feed(phase="live", round_num=24, round_phase="live", kills=20, deaths=10, score_ct=12, score_t=10)
        ev = self.feed(phase="gameover", round_num=25, round_phase="over", kills=20, deaths=10,
                       win_team="CT", score_ct=13, score_t=10)
        self.assertIn("match_end", self.types(ev))
        me = [e for e in ev if e["type"] == "match_end"][0]
        self.assertEqual(me["winner"], "CT")
        self.assertTrue(me["player_won"])
        re_ = [e for e in ev if e["type"] == "round_end"]
        self.assertEqual(re_[0]["round"], 24)  # the final round is 24, not 25
        # repeated gameover payloads don't emit again
        ev = self.feed(phase="gameover", round_num=25, round_phase="over", kills=20, deaths=10,
                       win_team="CT", score_ct=13, score_t=10)
        self.assertNotIn("match_end", self.types(ev))
        # new match on the same map: warmup with fresh counters
        ev = self.feed(phase="warmup", round_num=0, round_phase="live", kills=0, deaths=0, score_ct=0, score_t=0)
        self.assertIn("match_start", self.types(ev))
        self.assertNotIn("kill", self.types(ev))
        ev = self.feed(phase="live", round_num=1, round_phase="freezetime", kills=0, deaths=0)
        self.assertNotIn("kill", self.types(ev))
        ev = self.feed(phase="live", round_num=1, round_phase="live", kills=0, round_kills=0)
        self.assertNotIn("kill", self.types(ev))
        ev = self.feed(phase="live", round_num=1, round_phase="live", kills=1, round_kills=1)
        self.assertEqual(len([e for e in ev if e["type"] == "kill"]), 1)

    def test_practice_modes_still_track_but_flagged_not_clippable(self):
        ev = self.feed(mode="deathmatch", map_name="de_mirage", phase="live", round_num=1, kills=0)
        self.assertFalse(self.tr.clippable)
        self.assertNotIn("match_start", self.types(ev))
        self.feed(mode="deathmatch", map_name="de_mirage", phase="live", round_num=1, kills=0)
        ev = self.feed(mode="deathmatch", map_name="de_mirage", phase="live", round_num=1, kills=1, round_kills=1)
        ks = [e for e in ev if e["type"] == "kill"]
        self.assertEqual(len(ks), 1)
        self.assertFalse(ks[0]["clippable"])

    def test_workshop_map_not_clippable(self):
        ev = self.feed(map_name="workshop/12345", mode="competitive", phase="live", round_num=1, kills=0)
        self.assertFalse(self.tr.clippable)
        self.assertNotIn("match_start", self.types(ev))

    def test_partial_payload_without_player_does_not_end_match(self):
        # Regression: CS2 can emit payloads without player.match_stats around round
        # transitions/death. This used to clear the match -> left_match -> stop/restart OBS.
        self.feed(phase="live", round_num=2, round_phase="live", kills=1, deaths=0, round_kills=0)
        self.assertTrue(self.tr.in_match)
        partial = payload(phase="live", round_num=2, round_phase="live")
        partial.pop("player", None)
        self.t += 0.2
        ev = self.tr.feed(partial, self.t)
        self.assertNotIn("disconnected", self.types(ev))
        self.assertTrue(self.tr.in_match)
        # player present but match_stats missing is also still the same match
        partial2 = payload(phase="live", round_num=2, round_phase="live")
        partial2["player"].pop("match_stats", None)
        self.t += 0.2
        ev = self.tr.feed(partial2, self.t)
        self.assertNotIn("disconnected", self.types(ev))
        self.assertTrue(self.tr.in_match)
        # next full payload still detects the kill since baselines were preserved
        ev = self.feed(phase="live", round_num=2, round_phase="live", kills=2, round_kills=1)
        ks = [e for e in ev if e["type"] == "kill"]
        self.assertEqual(len(ks), 1)

    def test_menu_disconnect(self):
        self.feed(phase="live", round_num=1, round_phase="live", kills=0)
        self.t += 0.2
        ev = self.tr.feed({"provider": {"appid": 730, "timestamp": 123}}, self.t)
        self.assertEqual(self.types(ev), ["disconnected"])
        self.assertFalse(self.tr.in_match)

    def test_bomb_events(self):
        self.feed(phase="live", round_num=5, round_phase="live", kills=3)
        ev = self.feed(phase="live", round_num=5, round_phase="live", kills=3, bomb="planted")
        self.assertIn("bomb_planted", self.types(ev))
        ev = self.feed(phase="live", round_num=5, round_phase="live", kills=3, bomb="planted")
        self.assertNotIn("bomb_planted", self.types(ev))
        ev = self.feed(phase="live", round_num=6, round_phase="over", kills=3, bomb="defused", win_team="CT")
        self.assertIn("bomb_defused", self.types(ev))
        self.assertEqual([e for e in ev if e["type"] == "bomb_defused"][0]["round"], 5)
        # next round: bomb absent -> resets, can plant again
        self.feed(phase="live", round_num=6, round_phase="freezetime", kills=3)
        ev = self.feed(phase="live", round_num=6, round_phase="live", kills=3, bomb="planted")
        self.assertIn("bomb_planted", self.types(ev))
        self.assertEqual([e for e in ev if e["type"] == "bomb_planted"][0]["round"], 6)

    def test_spectated_player_does_not_add_kills_when_allplayers_present(self):
        import copy
        p = payload(phase="live", round_num=2, round_phase="live", kills=2, round_kills=0)
        p["allplayers"] = {"76561198000000001": copy.deepcopy(p["player"])}
        self.tr.feed(p, self.t)
        self.t += 0.2
        # Same round: we got a kill (own stats: 2->3), while `player` points at a teammate with 8 kills.
        mate = copy.deepcopy(p["player"])
        mate.update({"steamid": "76561198000000002", "name": "Mate", "team": "T"})
        mate["match_stats"]["kills"] = 8
        mate["state"]["round_kills"] = 4
        own = copy.deepcopy(p["player"])
        own["match_stats"]["kills"] = 3
        own["state"]["round_kills"] = 1
        p2 = payload(phase="live", round_num=2, round_phase="live", kills=8, round_kills=4, team="T")
        p2["player"] = mate
        p2["allplayers"] = {"76561198000000001": own, "76561198000000002": mate}
        ev = self.tr.feed(p2, self.t)
        self.t += 0.2
        ks = [e for e in ev if e["type"] == "kill"]
        self.assertEqual(len(ks), 1)
        self.assertEqual(ks[0]["round_kills"], 1)
        self.assertEqual(ks[0]["kills_total"], 3)
        self.assertEqual(ks[0]["weapon"], "AK-47")
        self.assertEqual(self.tr.player_name, "Tester")
        self.assertEqual(self.tr.kills, 3)

    def test_spectating_other_without_allplayers_is_ignored(self):
        self.feed(phase="live", round_num=2, round_phase="live", kills=2, round_kills=0)
        p = payload(phase="live", round_num=2, round_phase="live", kills=8, round_kills=4, team="T", weapon="weapon_m4a1")
        p["player"]["steamid"] = "76561198000000002"
        p["player"]["name"] = "Mate"
        ev = self.tr.feed(p, self.t)
        self.t += 0.2
        self.assertNotIn("kill", self.types(ev))
        self.assertEqual(self.tr.player_name, "Tester")
        self.assertEqual(self.tr.kills, 2)
        # back to our own block: the only kill is ours
        ev = self.feed(phase="live", round_num=2, round_phase="live", kills=3, round_kills=1)
        ks = [e for e in ev if e["type"] == "kill"]
        self.assertEqual(len(ks), 1)
        self.assertEqual(ks[0]["kills_total"], 3)
        self.assertEqual(ks[0]["round_kills"], 1)

    def test_app_starts_while_spectating_other_then_own_stats_sync_without_burst(self):
        p = payload(phase="live", round_num=3, round_phase="live", kills=9, round_kills=2)
        p["player"]["steamid"] = "76561198000000002"
        p["player"]["name"] = "Mate"
        ev = self.tr.feed(p, self.t)
        self.assertNotIn("kill", self.types(ev))
        ev = self.feed(phase="live", round_num=3, round_phase="live", kills=9, round_kills=2)
        self.assertNotIn("kill", self.types(ev))  # synced baseline, no bogus burst
        ev = self.feed(phase="live", round_num=3, round_phase="live", kills=10, round_kills=3)
        ks = [e for e in ev if e["type"] == "kill"]
        self.assertEqual(len(ks), 1)
        self.assertEqual(ks[0]["kills_total"], 10)

    def test_premier_mode_is_clippable(self):
        ev = self.feed(mode="premier", map_name="de_anubis", phase="live", round_num=1, kills=0)
        self.assertTrue(self.tr.clippable)
        self.assertIn("match_start", self.types(ev))

    def test_wingman_2v2_is_clippable(self):
        ev = self.feed(mode="scrimcomp2v2", map_name="de_inferno", phase="live", round_num=1, kills=0)
        self.assertTrue(self.tr.clippable)
        self.assertIn("match_start", self.types(ev))

    def test_toggle_capture_categories_live(self):
        self.feed(map_name="workshop/3070244468", mode="competitive", phase="live", round_num=1, kills=0)
        self.assertFalse(self.tr.clippable)
        self.tr.capture_cfg = {**self.tr.capture_cfg, "record_extra": True}
        ev = self.feed(map_name="workshop/3070244468", mode="competitive", phase="live", round_num=1, kills=0)
        self.assertTrue(self.tr.clippable)
        self.assertIn("match_start", self.types(ev))
        self.tr.capture_cfg = {**self.tr.capture_cfg, "record_community": True}
        ev = self.feed(map_name="de_mirage", mode="custom", phase="live", round_num=1, kills=0)
        self.assertTrue(self.tr.clippable)


class RoundClipIntegrationTest(unittest.TestCase):
    """GSI payloads -> tracker -> clips: a full round (including the round-ending kill) = ONE clip."""

    def test_round_with_cs2_bumped_round_is_one_clip(self):
        from clipper.config import DEFAULTS
        from clipper.highlights import build_clip_defs
        tr = GsiTracker(CAPTURE)
        base = 1000.0
        t = [base]
        evs: list[dict] = []

        def feed(**kw):
            t[0] += 1.0
            evs.extend(tr.feed(payload(**kw), t[0]))

        feed(phase="live", round_num=2, round_phase="freezetime", kills=0)
        feed(phase="live", round_num=2, round_phase="live", kills=0, round_kills=0)
        for i in (1, 2, 3):
            feed(phase="live", round_num=2, round_phase="live", kills=i, round_kills=i)
        # round-ending payload: CS2 already reports map.round = 3 (next round) with round.phase = over
        feed(phase="live", round_num=3, round_phase="over", kills=4, round_kills=4,
             win_team="CT", score_ct=3, score_t=0, mvps=1)
        kills = [e for e in evs if e["type"] == "kill"]
        self.assertEqual(len(kills), 4)
        self.assertEqual({k["round"] for k in kills}, {2})
        clips = build_clip_defs(evs, session_id="s", rec_started_at=base, rec_duration=60.0,
                                clips_cfg=DEFAULTS["clips"], recording="x.mkv")
        self.assertEqual(len(clips), 1)
        self.assertEqual(clips[0]["kills_count"], 4)
        self.assertEqual(clips[0]["kind"], "multi4")
        self.assertTrue(clips[0]["player_won"])
        self.assertEqual([k["offset"] for k in clips[0]["kills"]], [3.0, 4.0, 5.0, 6.0])

    def test_final_round_kill_in_gameover_payload_is_one_3k_clip(self):
        from clipper.highlights import build_clip_defs
        tr = GsiTracker(CAPTURE)
        base = 1000.0
        t = [base]
        evs = []
        def feed(**kw):
            t[0] += 1.0
            evs.extend(tr.feed(payload(**kw), t[0]))
        feed(phase="live", round_num=15, round_phase="live", kills=19, round_kills=0, team="T")
        feed(phase="live", round_num=15, round_phase="live", kills=20, round_kills=1, team="T")
        feed(phase="live", round_num=15, round_phase="live", kills=21, round_kills=2, team="T")
        # final kill ends the match: gameover payload, map.round bumped, round.phase empty
        feed(phase="gameover", round_num=16, round_phase="", kills=22, round_kills=3,
             team="T", score_ct=5, score_t=13)
        clips = build_clip_defs(evs, session_id="s", rec_started_at=base, rec_duration=60.0,
                                clips_cfg=DEFAULTS["clips"], recording="x.mkv")
        self.assertEqual(len(clips), 1)
        self.assertEqual(clips[0]["kills_count"], 3)
        self.assertEqual(clips[0]["kind"], "multi3")
        self.assertEqual(clips[0]["round"], 15)
        self.assertTrue(clips[0]["player_won"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
