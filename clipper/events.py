"""CS2 Game State Integration (GSI) parsing -> semantic match events.

Pure logic (no I/O) so it can be unit-tested with synthetic payloads.

Game mode / map gating:
  * Official match modes (Competitive, Premier, FACEIT, Wingman 2v2) on real maps are
    always clippable.
  * capture.record_extra enables workshop/custom maps and arcade modes (Deathmatch,
    Casual, Arms Race, Gun Game, etc.).
  * capture.record_community enables community-server/custom modes reported by GSI.
  * Kills are only counted while the match is actually live (never warmup / freeze time / halftime).
"""
from __future__ import annotations

import re
import time
from typing import Any

# GSI mode aliases / values used by CS2.
MODE_ALIASES = {
    "wingman": "scrimcomp2v2",
    "comp": "competitive",
}
# Non-match / arcade modes covered by the "Workshop maps, Deathmatch, etc." toggle.
EXTRA_MODES = {
    "casual", "deathmatch", "teamdeathmatch", "gungameprogressive", "gungametrbomb",
    "gungame", "armsrace", "arms_race", "training", "survival", "cooperative",
    "skirmish", "demolition",
}


def _norm_mode(mode: str | None) -> str:
    m = str(mode or "").strip().lower()
    return MODE_ALIASES.get(m, m)


def _standard_map(map_name: str, capture_cfg: dict) -> bool:
    name = str(map_name).strip().lower()
    if name.startswith("workshop/") or name.startswith("workshop\\"):
        return False
    for pat in capture_cfg.get("exclude_map_patterns") or []:
        try:
            if re.search(pat, name):
                return False
        except re.error:
            continue
    prefixes = [str(p).lower() for p in (capture_cfg.get("clip_map_prefixes") or [])]
    if prefixes and not any(name.startswith(p) for p in prefixes):
        return False
    return True


# --------------------------------------------------------------------------- #
# Map / mode gate
# --------------------------------------------------------------------------- #
def is_clippable_map(map_name: str | None, mode: str | None, capture_cfg: dict) -> bool:
    """True when this map/mode combination should produce clips under capture_cfg."""
    if not map_name or not mode:
        return False
    modes = {_norm_mode(m) for m in (capture_cfg.get("clip_modes") or [])}
    # Official Wingman (2v2) is always recorded, even with an older config.toml that
    # still lists only competitive/premier/faceit.
    modes.add("scrimcomp2v2")
    m = _norm_mode(mode)
    record_extra = bool(capture_cfg.get("record_extra", False))
    record_community = bool(capture_cfg.get("record_community", False))
    if m in modes:
        # Official modes: real maps always; workshop/custom maps only with the extra toggle.
        return _standard_map(map_name, capture_cfg) or record_extra
    if m in EXTRA_MODES:
        return record_extra
    # Any other mode reported by CS2 = community/custom server mode.
    return record_community


# --------------------------------------------------------------------------- #
# Weapon names
# --------------------------------------------------------------------------- #
WEAPON_DISPLAY = {
    "ak47": "AK-47",
    "m4a1": "M4A4",
    "m4a1_silencer": "M4A1-S",
    "awp": "AWP",
    "ssg08": "SSG 08",
    "aug": "AUG",
    "sg553": "SG 553",
    "famas": "FAMAS",
    "galilar": "Galil AR",
    "mp9": "MP9",
    "mp7": "MP7",
    "mp5sd": "MP5-SD",
    "mac10": "MAC-10",
    "ump45": "UMP-45",
    "p90": "P90",
    "bizon": "PP-Bizon",
    "nova": "Nova",
    "xm1014": "XM1014",
    "mag7": "MAG-7",
    "sawedoff": "Sawed-Off",
    "m249": "M249",
    "negev": "Negev",
    "deagle": "Desert Eagle",
    "elite": "Dual Berettas",
    "fiveseven": "Five-SeveN",
    "glock": "Glock-18",
    "hkp2000": "P2000",
    "p250": "P250",
    "tec9": "Tec-9",
    "cz75a": "CZ75-Auto",
    "revolver": "R8 Revolver",
    "usp_silencer": "USP-S",
    "taser": "Zeus x27",
    "hegrenade": "HE Grenade",
    "molotov": "Molotov",
    "incendiary": "Incendiary",
    "flashbang": "Flashbang",
    "smokegrenade": "Smoke",
    "decoy": "Decoy",
    "knife": "Knife",
    "knife_t": "Knife",
    "bayonet": "Bayonet",
    "knife_bayonet": "Bayonet",
    "knife_flip": "Flip Knife",
    "knife_gut": "Gut Knife",
    "knife_karambit": "Karambit",
    "knife_m9_bayonet": "M9 Bayonet",
    "knife_huntsman": "Huntsman Knife",
    "knife_falchion": "Falchion Knife",
    "knife_bowie": "Bowie Knife",
    "knife_butterfly": "Butterfly Knife",
    "knife_shadowdaggers": "Shadow Daggers",
    "knife_stiletto": "Stiletto Knife",
    "knife_nagant": "Talon Knife",
    "knife_ursus": "Ursus Knife",
    "knife_tactical": "Huntsman Knife",
    "knife_survival_bowie": "Bowie Knife",
}

# Weapon types that are never the "kill weapon" even if briefly marked active.
_SKIP_ACTIVE_TYPES = {"knife", "grenade", "c4", "equipment", "stackableitem", "fists"}


def weapon_display(raw: str | None) -> str:
    if not raw:
        return "gun"
    key = str(raw).lower()
    if key.startswith("weapon_"):
        key = key[len("weapon_"):]
    if key in WEAPON_DISPLAY:
        return WEAPON_DISPLAY[key]
    pretty = key.replace("_", " ").strip().title()
    return pretty or "gun"


def active_weapon(player: dict) -> str | None:
    """Return the raw weapon name (e.g. 'weapon_ak47') the player is holding."""
    weapons = player.get("weapons") or {}
    if not isinstance(weapons, dict):
        return None
    active_any = None
    for key in sorted(weapons.keys()):
        w = weapons.get(key)
        if not isinstance(w, dict):
            continue
        name = w.get("name")
        if not name:
            continue
        wtype = str(w.get("type") or "").lower()
        state = str(w.get("state") or "").lower()
        if state == "active":
            if active_any is None:
                active_any = name
            if wtype not in _SKIP_ACTIVE_TYPES:
                return name
    return active_any


def _i(v, default: int = 0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _own_player_block(payload: dict, provider: dict, player: dict) -> dict | None:
    """Return OUR player block.

    CS2 replaces the `player` block with the spectated player's data after death; only
    `provider.steamid` is stable. Prefer our entry from `allplayers`, and otherwise accept
    `player` only while it is actually us.
    """
    prov_id = str(provider.get("steamid") or "")
    allplayers = payload.get("allplayers")
    if prov_id and isinstance(allplayers, dict):
        cand = allplayers.get(prov_id)
        if isinstance(cand, dict) and isinstance(cand.get("match_stats"), dict):
            return cand
        for k, v in allplayers.items():
            if (isinstance(v, dict) and isinstance(v.get("match_stats"), dict)
                    and str(v.get("steamid") or k) == prov_id):
                return v
    pid = str(player.get("steamid") or "")
    if not isinstance(player.get("match_stats"), dict):
        return None
    if not prov_id or not pid or pid == prov_id:
        return player
    return None


# --------------------------------------------------------------------------- #
# Tracker
# --------------------------------------------------------------------------- #
class GsiTracker:
    """Consumes GSI payloads in order and emits normalized highlight/match events."""

    def __init__(self, capture_cfg: dict | None = None):
        self.capture_cfg = capture_cfg or {}
        self.reset_all()

    # -- state reset helpers ------------------------------------------------
    def reset_all(self) -> None:
        self.last_gsi: float | None = None
        self.in_match: bool = False
        self.map_name: str | None = None
        self.mode: str | None = None
        self.phase: str = ""
        self.clippable: bool = False
        self.match_started: bool = False
        self.round_num: int | None = None
        self.round_phase: str = ""
        self.round_started_num: int | None = None
        self.last_round_ended: int | None = None
        self.last_bomb: str | None = None
        self.player_team: str | None = None
        self.player_name: str | None = None
        self.steamid: str | None = None
        self.score_ct: int = 0
        self.score_t: int = 0
        self.kills: int = 0
        self.deaths: int = 0
        self.assists: int = 0
        self.mvps: int = 0
        self.health: int | None = None
        self.round_kills: int = 0
        self.round_killhs: int = 0
        self.active_weapon: str = ""
        # baselines of the previous payload
        self._b_kills = 0
        self._b_deaths = 0
        self._b_assists = 0
        self._b_mvps = 0
        self._b_round_kills = 0
        self._b_round_hs = 0
        self._b_round_num: int | None = None
        self._prev_own_visible = False
        self._stats_synced = False
        self._last_weapon_raw = ""

    def _reset_match_counters(self) -> None:
        """Reset per-match counters (scores, round state) but keep player identity."""
        self.score_ct = self.score_t = 0
        self.kills = self.deaths = self.assists = self.mvps = 0
        self.round_num = None
        self.round_phase = ""
        self.round_started_num = None
        self.last_round_ended = None
        self.last_bomb = None
        self.health = None
        self.round_kills = self.round_killhs = 0
        self._b_kills = self._b_deaths = self._b_assists = self._b_mvps = 0
        self._b_round_kills = self._b_round_hs = 0
        self._b_round_num = None
        self._prev_own_visible = False
        self._stats_synced = False
        self._last_weapon_raw = ""
        self.match_started = False

    def _clear_match(self) -> None:
        self.reset_all()

    def clear(self) -> None:
        """Forget the current match (e.g. GSI went stale and CS2 is no longer running)."""
        self._clear_match()

    # -- public helpers -----------------------------------------------------
    def summary(self) -> dict:
        return {
            "connected": self.last_gsi is not None,
            "last_gsi": self.last_gsi,
            "in_match": self.in_match,
            "map": self.map_name,
            "mode": self.mode,
            "phase": self.phase,
            "clippable": self.clippable,
            "round": self.round_num,
            "round_phase": self.round_phase,
            "player_team": self.player_team,
            "player_name": self.player_name,
            "score_ct": self.score_ct,
            "score_t": self.score_t,
            "kills": self.kills,
            "deaths": self.deaths,
            "assists": self.assists,
            "mvps": self.mvps,
            "health": self.health,
            "round_kills": self.round_kills,
            "active_weapon": self.active_weapon,
        }

    # -- main entry ---------------------------------------------------------
    def feed(self, payload: dict, now: float | None = None) -> list[dict]:
        """Process one GSI payload; return the list of events it triggered."""
        now = time.time() if now is None else float(now)
        events: list[dict] = []
        if not isinstance(payload, dict):
            return events
        self.last_gsi = now

        provider = payload.get("provider") or {}
        map_obj = payload.get("map")
        player = payload.get("player") if isinstance(payload.get("player"), dict) else {}
        rnd = payload.get("round") or {}
        bomb = payload.get("bomb") or {}

        # CS2 occasionally sends a payload during a match without the `player` block (or
        # without `player.match_stats`), e.g. while dead/spectating or at a round transition.
        # That is NOT leaving the match: keep the session alive and preserve the last stats
        # until the next full payload arrives. Only a payload with no map data means menu/exit.
        has_map = (isinstance(map_obj, dict)
                   and bool(map_obj.get("name") or map_obj.get("mode") or map_obj.get("phase")))
        if not has_map:
            if self.in_match:
                events.append({"t": now, "type": "disconnected"})
            self._clear_match()
            return events

        # CS2 swaps the `player` block to the spectated player as soon as we die.
        # Always derive our stats from our own SteamID (allplayers when present).
        own = _own_player_block(payload, provider, player)
        own_visible = own is not None

        map_name = map_obj.get("name") or None
        mode = map_obj.get("mode") or None
        phase = str(map_obj.get("phase") or "")
        raw_round = map_obj.get("round")
        raw_round = _i(raw_round) if raw_round is not None else None
        round_phase_now = str(rnd.get("phase") or "")
        # CS2 bumps `map.round` as soon as a round is OVER. In normal round-ending payloads
        # round.phase == "over"; on the FINAL round of a match the payload can jump straight to
        # map.phase == "gameover" (sometimes without round.phase == "over"). In both cases the
        # kill belongs to the round that just ended: raw_round - 1.
        round_over = (round_phase_now == "over") or (phase == "gameover")
        rnd_num = (raw_round - 1) if (round_over and raw_round is not None and raw_round > 0) else raw_round
        if own_visible:
            own_team = own.get("team") or None
            if own_team:
                self.player_team = own_team
            own_name = own.get("name") or None
            if own_name:
                self.player_name = own_name
        team = self.player_team
        self.steamid = (str(provider.get("steamid") or "")
                        or (str(own.get("steamid") or "") if own_visible else "")
                        or self.steamid)

        ms = (own or {}).get("match_stats") or {}
        st = (own or {}).get("state") or {}
        k_now = _i(ms.get("kills"))
        d_now = _i(ms.get("deaths"))
        a_now = _i(ms.get("assists"))
        m_now = _i(ms.get("mvps"))
        rk_now = _i(st.get("round_kills"))
        hs_now = _i(st.get("round_killhs"))
        health_raw = st.get("health")
        health = _i(health_raw, -1) if health_raw is not None else None

        prev_phase = self.phase  # "" when coming from the menu
        prev_in_match = self.in_match
        prev_map, prev_mode = self.map_name, self.mode
        map_changed = (prev_in_match and (map_name != prev_map or mode != prev_mode))
        new_after_gameover = (prev_in_match and prev_phase == "gameover"
                              and phase in ("warmup", "live", "freezetime"))
        counters_reset = (own_visible and prev_in_match and prev_phase == "live"
                          and self._stats_synced
                          and (k_now < self._b_kills or d_now < self._b_deaths))
        starting_fresh = (not prev_in_match) or map_changed or new_after_gameover or counters_reset

        if map_changed:
            events.append({"t": now, "type": "map_change", "map": map_name, "mode": mode})

        if starting_fresh:
            if prev_in_match:
                self._reset_match_counters()
            else:
                self._reset_match_counters()

        self.in_match = True
        self.map_name = map_name
        self.mode = mode
        self.phase = phase
        self.clippable = is_clippable_map(map_name, mode, self.capture_cfg)

        team_ct = map_obj.get("team_ct") or {}
        team_t = map_obj.get("team_t") or {}
        if isinstance(team_ct, dict):
            self.score_ct = _i(team_ct.get("score"), self.score_ct)
        if isinstance(team_t, dict):
            self.score_t = _i(team_t.get("score"), self.score_t)

        # --- match lifecycle events ---------------------------------------
        if (self.clippable and not self.match_started
                and phase in ("warmup", "live", "freezetime")):
            self.match_started = True
            events.append({
                "t": now, "type": "match_start", "map": map_name, "mode": mode,
                "player_team": team, "player_name": self.player_name,
            })
        if (self.clippable and phase == "gameover" and prev_phase != "gameover"
                and not starting_fresh):
            winner = None
            if self.score_ct > self.score_t:
                winner = "CT"
            elif self.score_t > self.score_ct:
                winner = "T"
            events.append({
                "t": now, "type": "match_end", "map": map_name, "mode": mode,
                "score_ct": self.score_ct, "score_t": self.score_t, "winner": winner,
                "player_won": (winner == team) if (winner and team) else None,
            })
            self.match_started = False

        # --- round tracking ------------------------------------------------
        self.round_phase = round_phase_now
        if rnd_num is not None:
            self.round_num = rnd_num
        if phase == "warmup":
            self.round_started_num = None
            self.last_round_ended = None
            self.last_bomb = None
        # A new round only starts during freeze time / live play — NEVER in the "over" payload
        # (that payload belongs to the round that just ended, see rnd_num above).
        if (phase == "live" and not round_over and self.round_num is not None
                and self.round_phase in ("freezetime", "live", "")
                and self.round_num != self.round_started_num):
            self.round_started_num = self.round_num
            events.append({"t": now, "type": "round_start", "round": self.round_num})
        round_is_over = (self.round_phase == "over") or (phase == "gameover")
        if (round_is_over and phase in ("live", "gameover", "intermission")
                and not starting_fresh and self.round_num is not None
                and self.round_num != self.last_round_ended):
            win_team = rnd.get("win_team")
            player_won = None
            if win_team and team:
                player_won = str(win_team).upper() == str(team).upper()
            elif phase == "gameover" and team:
                # Fallback if the final gameover payload omits round.win_team: infer from the score.
                if self.score_ct > self.score_t:
                    player_won = str(team).upper() == "CT"
                elif self.score_t > self.score_ct:
                    player_won = str(team).upper() == "T"
            self.last_round_ended = self.round_num
            events.append({
                "t": now, "type": "round_end", "round": self.round_num,
                "winner": win_team, "player_won": player_won,
                "score_ct": self.score_ct, "score_t": self.score_t,
            })

        # --- bomb events ---------------------------------------------------
        bomb_flag = rnd.get("bomb")
        if isinstance(bomb_flag, str) and bomb_flag in ("planted", "exploded", "defused"):
            if bomb_flag != self.last_bomb and phase != "warmup":
                self.last_bomb = bomb_flag
                events.append({"t": now, "type": "bomb_" + bomb_flag, "round": self.round_num})
        else:
            bstate = bomb.get("state") if isinstance(bomb, dict) else None
            if bstate == "planted" and self.last_bomb is None and phase == "live":
                self.last_bomb = "planted"
                events.append({"t": now, "type": "bomb_planted", "round": self.round_num})
            elif not bstate or bstate in ("carried", "dropped"):
                self.last_bomb = None

        # --- stat deltas (kills / deaths / mvps) ---------------------------
        # Diffs are meaningful only for OUR stats and when the previous payload was from a live round.
        process_diffs = (prev_in_match and prev_phase == "live" and not starting_fresh
                         and own_visible and self._stats_synced)

        if process_diffs:
            same_round = (self._b_round_num == rnd_num)
            kills_delta = max(0, k_now - self._b_kills)
            deaths_delta = max(0, d_now - self._b_deaths)
            assists_delta = max(0, a_now - self._b_assists)
            mvps_delta = max(0, m_now - self._b_mvps)
            hs_delta = max(0, hs_now - (self._b_round_hs if same_round else 0))

            if kills_delta > 0:
                weapon_raw = active_weapon(own) if own is not None else None
                if not weapon_raw:
                    weapon_raw = self._last_weapon_raw
                if weapon_raw:
                    self.active_weapon = weapon_display(weapon_raw)
                hs_left = min(hs_delta, kills_delta)
                for i in range(kills_delta):
                    remaining = kills_delta - 1 - i
                    is_hs = hs_left > 0 and remaining == 0
                    if is_hs:
                        hs_left -= 1
                    if kills_delta == 1:
                        rk_after = rk_now if rk_now > 0 else max(1, self._b_round_kills + 1 if same_round else 1)
                    else:
                        rk_after = max(1, rk_now - remaining) if rk_now >= kills_delta else i + 1
                    events.append({
                        "t": now, "type": "kill", "round": self.round_num,
                        "round_kills": rk_after, "headshot": bool(is_hs),
                        "weapon": weapon_display(weapon_raw), "weapon_raw": weapon_raw or "",
                        "kills_total": self._b_kills + i + 1, "team": team,
                        "score_ct": self.score_ct, "score_t": self.score_t,
                        "player_team": team, "clippable": self.clippable,
                        "map": map_name, "mode": mode,
                        "smoked": _i(st.get("smoked")), "flashed": _i(st.get("flashed")),
                        "health": health,
                    })
            if deaths_delta > 0:
                for i in range(deaths_delta):
                    events.append({
                        "t": now, "type": "death", "round": self.round_num,
                        "deaths_total": self._b_deaths + i + 1,
                        "clippable": self.clippable, "map": map_name, "mode": mode,
                    })
            if assists_delta > 0:
                events.append({"t": now, "type": "assist", "count": assists_delta, "round": self.round_num})
            if mvps_delta > 0:
                for i in range(mvps_delta):
                    events.append({"t": now, "type": "mvp", "round": self.round_num,
                                   "mvps_total": self._b_mvps + i + 1, "clippable": self.clippable})

        # --- sync baselines / display state --------------------------------
        # Never overwrite our baselines with another player's stats while spectating.
        if own_visible:
            self._b_kills, self._b_deaths, self._b_assists, self._b_mvps = k_now, d_now, a_now, m_now
            self._b_round_kills, self._b_round_hs, self._b_round_num = rk_now, hs_now, rnd_num
            self.kills, self.deaths, self.assists, self.mvps = k_now, d_now, a_now, m_now
            self.round_kills, self.round_killhs = rk_now, hs_now
            self.health = health
            self._stats_synced = True
            wcur = active_weapon(own) if own is not None else None
            if wcur:
                self._last_weapon_raw = wcur
                self.active_weapon = weapon_display(wcur)
        self._prev_own_visible = own_visible
        return events
