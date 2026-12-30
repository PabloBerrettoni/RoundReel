"""Turn timestamped match events into highlight clip definitions."""
from __future__ import annotations

from typing import Any

from .captions import build_caption

TITLES = {"kill": "Kill", "multi2": "2K", "multi3": "3K", "multi4": "4K", "ace": "ACE"}
BASE_SCORE = {1: 8, 2: 30, 3: 55, 4: 80, 5: 100}


def kind_for_kills(n: int) -> str:
    if n >= 5:
        return "ace"
    if n <= 1:
        return "kill"
    return f"multi{min(n, 4)}"


def score_for(kills_count: int, headshots: int, player_won: bool | None) -> int:
    score = BASE_SCORE.get(min(kills_count, 5), 100)
    if player_won:
        score += 8
    if kills_count >= 1 and headshots >= kills_count:
        score += 2 if kills_count == 1 else 5
    return score


def _most_common_weapon(kills: list[dict]) -> str:
    counts: dict[str, int] = {}
    for k in kills:
        w = k.get("weapon") or "gun"
        counts[w] = counts.get(w, 0) + 1
    if not counts:
        return "gun"
    return max(counts.items(), key=lambda kv: (kv[1], -list(counts).index(kv[0])))[0]


# Safety limit: with capture.always_record=true a single recording can span several matches, and the
# same round number can repeat much later. A real CS2 round never lasts this long.
ROUND_MAX_GAP = 200.0
# Modes that actually have rounds. Other recorded modes (Deathmatch, Gun Game, community/custom
# modes, etc.) use time-gap grouping so a whole deathmatch doesn't become one giant clip.
ROUND_MODES = {
    "competitive", "premier", "faceit", "scrimcomp2v2", "wingman",
    "casual", "gungametrbomb", "demolition",
}


def is_round_mode(mode) -> bool:
    m = str(mode or "").strip().lower()
    return m in ROUND_MODES or m == "comp"


def group_kills(kills: list[dict], merge_gap: float = 10.0,
                round_gap_limit: float = ROUND_MAX_GAP) -> list[list[dict]]:
    """ONE clip per round (at most): every kill of the same round belongs to the same group,
    no matter how many seconds apart they happened (e.g. 2 kills, a 12 s gap, 2 more kills = one 4K).
    Kills without a round number, or from non-round modes, fall back to time-gap grouping."""
    groups: list[list[dict]] = []
    for ev in sorted(kills, key=lambda e: e["t"]):
        if groups:
            last = groups[-1][-1]
            gap = ev["t"] - last["t"]
            r_now, r_prev = ev.get("round"), last.get("round")
            round_based = is_round_mode(ev.get("mode")) and is_round_mode(last.get("mode"))
            if round_based and r_now is not None and r_prev is not None:
                same = (r_now == r_prev) and gap <= round_gap_limit
            else:
                same = gap <= merge_gap
            if same:
                groups[-1].append(ev)
                continue
        groups.append([ev])
    return groups


def build_highlight_groups(events: list[dict], *, rec_started_at: float, rec_duration: float,
                           clips_cfg: dict, include_deaths: bool = False,
                           round_gap_limit: float = ROUND_MAX_GAP) -> list[dict]:
    """Return raw highlight window specs (offsets in the recording, kills, scores...)."""
    pre = float(clips_cfg.get("pre_roll", 4.0))
    post = float(clips_cfg.get("post_roll", 4.0))
    merge_gap = float(clips_cfg.get("merge_gap", 10.0))
    max_dur = float(clips_cfg.get("max_duration", 45.0))
    min_kills = int(clips_cfg.get("min_kills", 1))

    def to_offset(ev: dict) -> float:
        return float(ev["t"]) - float(rec_started_at)

    kills = []
    for ev in events:
        if ev.get("type") != "kill":
            continue
        if not ev.get("clippable", True):
            continue
        off = to_offset(ev)
        if off < -0.2 or off > rec_duration - 0.15:
            continue
        kills.append({**ev, "_off": max(0.0, off)})

    # round results so we can reward round-winning clips
    round_won: dict[Any, bool] = {}
    round_ended: set = set()
    for ev in events:
        if ev.get("type") == "round_end" and ev.get("round") is not None:
            round_won[ev["round"]] = bool(ev.get("player_won"))
            round_ended.add(ev["round"])

    highlights: list[dict] = []
    for group in group_kills(kills, merge_gap, round_gap_limit):
        n = len(group)
        if n < min_kills:
            continue
        first_off, last_off = group[0]["_off"], group[-1]["_off"]
        start = max(0.0, first_off - pre)
        end = min(rec_duration, last_off + post)
        if max_dur > 0 and (end - start) > max_dur:
            # NEVER drop kills to satisfy max_duration (one clip per round is the rule).
            # First squeeze the pre/post padding around the kills; if the kills themselves span
            # more than max_duration, keep them all anyway (a CS2 round is at most ~2 minutes).
            span = last_off - first_off
            if span + 0.6 > max_dur:
                start = max(0.0, first_off - 0.4)
                end = min(rec_duration, last_off + 1.2)
            else:
                pad_total = max_dur - span
                pre2 = min(pre, max(0.3, pad_total * 0.5))
                post2 = min(post, max(0.3, pad_total - pre2))
                start = max(0.0, first_off - pre2)
                end = min(rec_duration, last_off + post2)
        if end - start < 1.0:
            continue
        # if the kills are the final kills of the round, extend a little for the round end / reaction
        round_no = group[0].get("round")
        kind = kind_for_kills(n)
        headshots = sum(1 for k in group if k.get("headshot"))
        weapon = _most_common_weapon(group)
        p_won = round_won.get(round_no, False) if round_no in round_won else False
        highlights.append({
            "kind": kind,
            "title": TITLES[kind],
            "kills_count": n,
            "headshots": headshots,
            "weapon": weapon,
            "round": round_no,
            "player_won": bool(p_won) if round_no in round_won else None,
            "score": score_for(n, headshots, bool(p_won) if round_no in round_won else None),
            "start_offset": round(start, 3),
            "end_offset": round(end, 3),
            "duration": round(end - start, 3),
            "first_kill_offset": round(first_off, 3),
            "kills": [{
                "offset": round(k["_off"], 3),
                "round": k.get("round"),
                "round_kills": k.get("round_kills"),
                "weapon": k.get("weapon"),
                "headshot": bool(k.get("headshot")),
                "smoked": int(k.get("smoked") or 0),
                "flashed": int(k.get("flashed") or 0),
                "health": k.get("health"),
            } for k in group],
            "map": group[0].get("map"),
            "mode": group[0].get("mode"),
        })

    highlights.sort(key=lambda h: h["first_kill_offset"])
    return highlights


def build_clip_defs(events: list[dict], *, session_id: str, rec_started_at: float,
                    rec_duration: float, clips_cfg: dict, recording: str,
                    map_name: str | None = None, mode: str | None = None) -> list[dict]:
    """Full clip records (without library-managed status fields) ready to be added to the library."""
    groups = build_highlight_groups(events, rec_started_at=rec_started_at,
                                    rec_duration=rec_duration, clips_cfg=clips_cfg)
    clips: list[dict] = []
    for i, h in enumerate(groups):
        clip_id = f"{session_id}-{i + 1:02d}"
        map_name = h.get("map") or map_name
        mode = h.get("mode") or mode
        caption = build_caption(h["kind"], map_name=map_name, kills_count=h["kills_count"],
                                headshots=h["headshots"], weapon=h["weapon"])
        created_at = float(rec_started_at) + float(h["first_kill_offset"])
        clips.append({
            "id": clip_id,
            "session_id": session_id,
            "created_at": created_at,
            "map": map_name,
            "mode": mode,
            "kind": h["kind"],
            "title": h["title"],
            "kills_count": h["kills_count"],
            "headshots": h["headshots"],
            "weapon": h["weapon"],
            "round": h["round"],
            "player_won": h["player_won"],
            "score": h["score"],
            "kills": h["kills"],
            "recording": recording,
            "start_offset": h["start_offset"],
            "end_offset": h["end_offset"],
            "duration": h["duration"],
            "first_kill_offset": h["first_kill_offset"],
            "caption": caption,
            "audio": "mix",
            "format": "vertical",
            "variants": {},
            "thumb": None,
            "platforms": [],
            "post_results": {},
            "approved": False,
            "auto_selected": False,
            "highlight_cut": False,
            "skipped": False,
            "status": "candidate",
            "render_state": None,
            "source_deleted": False,
            "history": [],
        })
    return clips
