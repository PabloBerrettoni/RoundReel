"""Recorder engine: GSI -> match gate -> OBS control -> session files -> clip worker.

The engine only runs while the desktop app is open. It does NOT touch CS2 itself:
CS2 pushes GSI payloads to our localhost listener; when an eligible match
(Competitive / Premier / FACEIT / Wingman 2v2, or optional community/extra modes, on real maps)
starts, the engine launches OBS with the
dedicated profile, records the match, and stops when it ends.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import media, obs_config, obs_manager
from .config import media_path
from .events import GsiTracker
from .i18n import t
from .obs_ws import ObsClient, ObsError
from .util import (atomic_write_json, ensure_dir, is_process_running, kill_process, log,
                   read_json)

TRACKED_EVENTS = {
    "kill", "death", "assist", "mvp", "round_start", "round_end", "match_start",
    "match_end", "bomb_planted", "bomb_defused", "bomb_exploded", "disconnected", "map_change",
}
ELIGIBLE_PHASES = ("warmup", "live", "freezetime", "intermission")


def _now() -> float:
    return time.time()


def _rel_media_path(cfg, path: str | Path) -> str:
    try:
        p = Path(path).resolve()
        base = Path(cfg.media_dir).resolve()
        if p.is_relative_to(base):
            return p.relative_to(base).as_posix()
    except Exception:
        pass
    return str(path)


class Engine:
    def __init__(self, cfg, library, worker=None):
        self.cfg = cfg
        self.library = library
        self.worker = worker
        self.lock = threading.RLock()
        self.tracker = GsiTracker(cfg.section("capture"))

        self.cs2_running = False
        self._cs2_was_running = False
        self.live = self.tracker.summary()
        self.last_gsi_at: float | None = None

        self.session: dict | None = None
        self.session_events: list[dict] = []
        self.session_events_path: Path | None = None
        self.gameover_seen: float | None = None

        self.obs: ObsClient | None = None
        self.obs_proc: subprocess.Popen | None = None
        self.obs_started_by_us = False
        self.obs_state = "idle"
        self.obs_error: str | None = None
        self.obs_setup: dict | None = None

        self._dump_gsi = os.environ.get("ROUNDREEL_DUMP_GSI") == "1" or os.environ.get("CS2CLIPPER_DUMP_GSI") == "1"
        self._dump_count = 0

        self._next_start_after = 0.0
        self._last_housekeeping = 0.0
        self._last_gsi_retry = 0.0
        self._last_gsi_cfg_check = 0.0
        self._gsi_csgo_dir: Path | None = None
        self._last_proc_check = 0.0
        self._proc_checked = False
        self._last_live_clips_at = 0.0
        self._gsi_warned = False
        self.gsi_error: str | None = None
        self.gsi_install_pending = False
        self.gsi_watchdog: str | None = None
        self.alert_cb = None
        self._cs2_seen_at: float | None = None
        self._gsi_watchdog_active = False
        self._gsi_cfg_repaired_while_cs2 = False
        self._capture_fallback_pending = False
        self.capture_notice: str | None = None
        self.sessions_dir = ensure_dir(Path(cfg.data_dir) / "sessions")
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None

    # ================================================================== #
    # GSI input (runs on the HTTP server thread)
    # ================================================================== #
    def on_gsi(self, payload: dict, now: float | None = None) -> None:
        now = now or _now()
        if self._dump_gsi and self._dump_count < 40:
            self._dump_count += 1
            try:
                dump_path = Path(self.cfg.data_dir) / "logs" / "gsi_dump.jsonl"
                with open(dump_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(payload, ensure_ascii=False) + "\n")
            except Exception:
                pass
        with self.lock:
            events = self.tracker.feed(payload, now)
            self.last_gsi_at = now
            self.live = self.tracker.summary()
            sess = self.session
            if sess is not None and sess.get("rec_started_at"):
                for ev in events:
                    if ev.get("type") not in TRACKED_EVENTS:
                        continue
                    self.session_events.append(ev)
                    self._append_event_file(ev)

    def _append_event_file(self, ev: dict) -> None:
        path = self.session_events_path
        if path is None:
            return
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        except Exception:
            log.exception("Could not append event")

    # ================================================================== #
    # Status snapshot for the UI
    # ================================================================== #
    def get_status(self) -> dict:
        with self.lock:
            live = dict(self.live or {})
            sess = dict(self.session) if self.session else None
            last = self.last_gsi_at
            cs2 = self.cs2_running
        cap = self.cfg.section("capture")
        eligible = bool(live.get("in_match") and live.get("clippable") and live.get("phase") in ELIGIBLE_PHASES)
        rec = None
        if sess:
            rec = {
                "id": sess.get("id"), "map": sess.get("map"), "mode": sess.get("mode"),
                "started_at": sess.get("started_at"),
                "rec_started_at": sess.get("rec_started_at"),
                "recording": bool(sess.get("recording")),
                "state": self.obs_state,
            }
        return {
            "cs2_running": cs2,
            "live": live,
            "last_gsi_at": last,
            "last_gsi_age": (time.time() - last) if last else None,
            "session": rec,
            "obs_state": self.obs_state,
            "obs_error": self.obs_error,
            "obs_setup": dict(self.obs_setup) if self.obs_setup else None,
            "gsi_error": self.gsi_error,
            "gsi_watchdog": self.gsi_watchdog,
            "capture_notice": self.capture_notice,
            "eligible": eligible,
            "recording_active": bool(rec and rec.get("recording") and rec.get("state") == "recording"),
            "always_record": bool(cap.get("always_record", False)),
        }

    # ================================================================== #
    # Thread loop
    # ================================================================== #
    def start(self) -> None:
        self.recover_stale_sessions()
        self.thread = threading.Thread(target=self._run, name="engine", daemon=True)
        self.thread.start()

    def _run(self) -> None:
        while not self.stop_event.is_set():
            try:
                self.tick(_now())
            except Exception:
                log.exception("engine tick failed")
            self.stop_event.wait(0.25)

    def shutdown(self, timeout: float = 60.0) -> None:
        """Stop the loop; finalize an in-progress recording (so the match isn't lost)."""
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=timeout)
        if self.session is not None:
            try:
                self._end_session("app_closed", _now())
            except Exception:
                log.exception("finalizing session on shutdown")
        if obs_manager.managed_enabled(self.cfg) and self.cfg.get("obs.close_after_session", True):
            try:
                obs_manager.kill_managed_obs(self.cfg)
            except Exception:
                log.debug("Could not close managed OBS on shutdown", exc_info=True)

    def _emit_alert(self, title: str, message: str) -> None:
        cb = self.alert_cb
        if cb is None:
            return
        try:
            cb(title, message)
        except Exception:
            log.exception("Could not show alert")

    def _check_gsi_watchdog(self, now: float) -> None:
        """Loud failsafe: CS2 is running but no GSI payloads arrive -> warn + alert."""
        last = self.last_gsi_at
        if not self.cs2_running:
            self._cs2_seen_at = None
            self._gsi_cfg_repaired_while_cs2 = False
            self._gsi_watchdog_active = False
            self.gsi_watchdog = None
            return
        if self._cs2_seen_at is None:
            self._cs2_seen_at = now
        silent = (last is None) or ((now - last) > 12.0)
        if (now - self._cs2_seen_at) >= 12.0 and silent:
            msg = t("alert.gsi_no_data")
            if self._gsi_cfg_repaired_while_cs2:
                msg = msg + " " + t("alert.gsi_cfg_repaired")
            self.gsi_watchdog = msg
            if not self._gsi_watchdog_active:
                self._gsi_watchdog_active = True
                log.warning("GSI watchdog: CS2 is running but no game data is arriving (last_gsi_age=%s)",
                            "never" if last is None else round(now - last, 1))
                self._emit_alert(t("alert.gsi_no_data_title"), msg)
        else:
            self._gsi_watchdog_active = False
            self.gsi_watchdog = None

    def tick(self, now: float) -> None:
        cap = self.cfg.section("capture")
        always = bool(cap.get("always_record", False))
        with self.lock:
            # Pick up capture toggles changed live from Settings (Wingman/community/extra maps).
            self.tracker.capture_cfg = cap
        # Process snapshot costs a few ms; once per second is plenty for start/stop/gameover
        # logic and keeps the idle recorder overhead near zero during gameplay.
        if (not self._proc_checked) or (now - self._last_proc_check >= 1.0):
            self._proc_checked = True
            self._last_proc_check = now
            self.cs2_running = is_process_running(str(cap.get("game_exe", "cs2.exe")))
        if self.cs2_running and not self._cs2_was_running:
            # CS2 just launched: verify/repair the GSI config immediately.
            self._last_gsi_cfg_check = 0.0
        self._cs2_was_running = self.cs2_running
        if self.gsi_install_pending and self.cs2_running and (now - self._last_gsi_retry) > 30.0:
            self._last_gsi_retry = now
            try:
                from .installer import install_gsi_cfg
                ok, msg = install_gsi_cfg(self.cfg)
                if ok:
                    self.gsi_install_pending = False
                    self.gsi_error = None
                    log.info("GSI config installed/refreshed while CS2 was running: %s", msg)
            except Exception as e:
                log.debug("Runtime GSI install failed: %s", e)
        # Self-heal a missing or stale GSI config (e.g. overwritten by another tool/test) so
        # CS2 always points at this app's listener port/token on its next launch.
        if now - self._last_gsi_cfg_check > 10.0:
            self._last_gsi_cfg_check = now
            try:
                from .installer import gsi_cfg_current, install_gsi_cfg, find_cs2_csgo_dir
                if self._gsi_csgo_dir is None:
                    self._gsi_csgo_dir = find_cs2_csgo_dir(self.cfg)
                csgo = self._gsi_csgo_dir
                if csgo is not None and not gsi_cfg_current(self.cfg, csgo):
                    ok, msg = install_gsi_cfg(self.cfg, csgo=csgo)
                    if ok:
                        self.gsi_error = None
                        self.gsi_install_pending = False
                        log.info("GSI config repaired/installed: %s", msg)
                        if self.cs2_running:
                            # Running CS2 still has the old config in memory; the watchdog will
                            # tell the user to restart CS2 if data stops/is missing.
                            self._gsi_cfg_repaired_while_cs2 = True
                            log.warning("GSI config repaired while CS2 was running; restart CS2 to load it")
                    else:
                        # Cached path may have moved; rediscover on the next check.
                        self._gsi_csgo_dir = None
            except Exception as e:
                self._gsi_csgo_dir = None
                log.debug("GSI config check failed: %s", e)
        self._check_gsi_watchdog(now)
        with self.lock:
            live = dict(self.live or {})
            last = self.last_gsi_at
            sess = dict(self.session) if self.session else None
        setup_busy = bool(self.obs_setup and self.obs_setup.get("active"))

        if sess is None:
            fresh = last is not None and (now - last) <= 3.0
            if not self.cs2_running and last is not None and (now - last) > 4.0:
                # CS2 is closed and GSI stopped: forget the last match so stale GSI state
                # can never start a new recording.
                with self.lock:
                    if self.session is None:
                        self.tracker.clear()
                        self.live = self.tracker.summary()
                        live = dict(self.live)
            if cap.get("enabled", True) and not setup_busy:
                if always:
                    if self.cs2_running and now >= self._next_start_after:
                        self._start_session(now, live)
                else:
                    eligible = bool(live.get("in_match") and live.get("clippable")
                                    and live.get("phase") in ELIGIBLE_PHASES)
                    if fresh and eligible and now >= self._next_start_after:
                        self._start_session(now, live)
        else:
            sid = sess["id"]
            reason = None
            stale_4 = last is None or (now - last) > 4.0
            stale_timeout = last is None or (now - last) > float(cap.get("gsi_silence_timeout", 10.0))
            if not cap.get("enabled", True):
                reason = "capture_disabled"
            elif not always and stale_timeout:
                reason = "gsi_timeout"
            elif not always and not self.cs2_running and stale_4:
                reason = "cs2_exit"
            elif not self.cs2_running and stale_timeout:
                reason = "cs2_exit"
            elif not always:
                if not live.get("in_match"):
                    reason = "left_match"
                elif live.get("map") != sess.get("map") or live.get("mode") != sess.get("mode"):
                    reason = "map_change"
                elif not live.get("clippable"):
                    reason = "not_clippable"
                elif live.get("phase") == "gameover":
                    if self.gameover_seen is None:
                        self.gameover_seen = now
                    elif now - self.gameover_seen >= float(cap.get("gameover_grace", 12.0)):
                        reason = "gameover"
                elif self.obs_state == "recording" and (self.obs is None or not self.obs.connected):
                    reason = "obs_disconnected"
            if reason is None and self.obs_state == "recording" and (self.obs is None or not self.obs.connected):
                reason = "obs_disconnected"
            if reason is not None:
                self._end_session(reason, now)

        # Live clip cards: let the worker create clips for completed rounds while recording
        # continues. Cheap (no encoding) and throttled; thumbnails + state polling show them.
        if self.worker is not None and now - self._last_live_clips_at >= 1.0:
            with self.lock:
                live_sess = dict(self.session) if self.session else None
                live_events = list(self.session_events)
            if (live_sess and live_sess.get("status") == "recording"
                    and live_sess.get("recording") and live_sess.get("rec_started_at")
                    and any(e.get("type") == "kill" for e in live_events)
                    and self.worker.pending() < 3):
                self._last_live_clips_at = now
                rec_started = float(live_sess["rec_started_at"])
                try:
                    self.worker.enqueue({
                        "type": "live_clips", "session_id": live_sess["id"],
                        "recording": live_sess["recording"], "rec_started_at": rec_started,
                        "rec_now": max(0.0, now - rec_started),
                        "map": live_sess.get("map"), "mode": live_sess.get("mode"),
                        "events": live_events,
                    })
                except Exception:
                    log.exception("Could not enqueue live clips job")

        if now - self._last_housekeeping > 120.0:
            self._last_housekeeping = now
            try:
                self._housekeeping(now)
            except Exception:
                log.exception("housekeeping")

    # ================================================================== #
    # Session lifecycle
    # ================================================================== #
    def _start_session(self, now: float, live: dict) -> None:
        cap = self.cfg.section("capture")
        map_name = live.get("map") or "match"
        safe_map = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(map_name))[:32]
        sid = time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + "-" + safe_map
        sess = {
            "id": sid,
            "map": live.get("map"),
            "mode": live.get("mode"),
            "started_at": now,
            "ended_at": None,
            "rec_started_at": None,
            "rec_ended_at": None,
            "rec_duration": None,
            "recording": None,
            "status": "starting",
            "reason": None,
            "obs_error": None,
            "player_name": live.get("player_name"),
            "player_team": live.get("player_team"),
            "score_ct": live.get("score_ct"),
            "score_t": live.get("score_t"),
            "kills_total": live.get("kills"),
            "deaths_total": live.get("deaths"),
            "player_won": None,
            "clip_ids": [],
            "events_count": 0,
        }
        with self.lock:
            self.session = sess
            self.session_events = []
            self.session_events_path = self.sessions_dir / f"{sid}.events.jsonl"
            self.gameover_seen = None
            self.obs_error = None
        try:
            self.session_events_path.write_text("", encoding="utf-8")
        except Exception:
            pass
        self._write_session_meta(sess)
        log.info("Session %s starting (%s / %s)", sid, sess["map"], sess["mode"])

        if not self.cfg.get("obs.enabled", True):
            sess["status"] = "error"
            sess["obs_error"] = t("engine.obs_disabled")
            self._finish_failed_start(sess)
            return

        ok = self._obs_start_recording(sess)
        if not ok:
            sess["status"] = "error"
            sess["obs_error"] = self.obs_error or t("engine.obs_start_failed")
            self._finish_failed_start(sess)
            log.warning("Session %s failed to start recording: %s", sid, sess["obs_error"])
            self._next_start_after = _now() + 25.0

    def _finish_failed_start(self, sess: dict) -> None:
        sess["ended_at"] = _now()
        sess["status"] = "error"
        self._write_session_meta(sess)
        self.library.add_session(self._session_summary(sess))
        with self.lock:
            self.session = None
            self.session_events = []
            self.session_events_path = None
            self.gameover_seen = None
        self._cleanup_obs_after_session()
        self.obs_state = "idle"

    def _end_session(self, reason: str, now: float) -> None:
        with self.lock:
            if self.session is None:
                return
            sess = dict(self.session)
        sess["ended_at"] = now
        sess["reason"] = reason
        with self.lock:
            live = dict(self.live or {})
        sess["score_ct"] = live.get("score_ct", sess.get("score_ct"))
        sess["score_t"] = live.get("score_t", sess.get("score_t"))
        sess["kills_total"] = live.get("kills", sess.get("kills_total"))
        sess["deaths_total"] = live.get("deaths", sess.get("deaths_total"))
        if sess["score_ct"] is not None and sess["score_t"] is not None:
            if sess["score_ct"] > sess["score_t"]:
                winner = "CT"
            elif sess["score_t"] > sess["score_ct"]:
                winner = "T"
            else:
                winner = None
            team = live.get("player_team") or sess.get("player_team")
            sess["winner"] = winner
            sess["player_won"] = (winner == team) if (winner and team) else None

        if sess.get("rec_started_at"):
            self._obs_stop_recording(sess)
        else:
            if sess.get("status") == "starting":
                sess["status"] = "error"
        sess["events_count"] = len(self.session_events)

        # Discard accidental tiny fragments (e.g. a recording that started and stopped immediately):
        # they are noise and must not clutter the library.
        rec_dur = sess.get("rec_duration")
        if sess.get("status") == "recorded" and rec_dur is not None and float(rec_dur) < 1.5:
            sess["status"] = "discarded"
            try:
                if sess.get("recording"):
                    p = media_path(self.cfg, sess["recording"])
                    if p.exists():
                        p.unlink()
            except Exception:
                pass
            sess["recording"] = None
            self._write_session_meta(sess)
            log.info("Session %s discarded (only %.2fs recorded, reason=%s)", sess["id"], float(rec_dur), reason)
        else:
            self._write_session_meta(sess)
            self.library.add_session(self._session_summary(sess))
            log.info("Session %s ended (%s) status=%s recording=%s duration=%s",
                     sess["id"], reason, sess.get("status"), sess.get("recording"), sess.get("rec_duration"))

        with self.lock:
            self.session = None
            self.session_events = []
            self.session_events_path = None
            self.gameover_seen = None

        # Safety cooldown: if a session failed, broke, or produced an almost empty recording,
        # wait before trying again. This makes rapid-fire session loops impossible.
        try:
            dur = float(sess.get("rec_duration") or 0.0)
        except (TypeError, ValueError):
            dur = 0.0
        if sess.get("status") in ("error", "discarded") or reason == "obs_disconnected" or (dur and dur < 3.0):
            self._next_start_after = max(self._next_start_after, now + 15.0)

        if reason == "obs_disconnected":
            mode = obs_config.normalize_capture_mode(self.cfg.get("obs.capture_mode", "game"))
            if mode != "display":
                self.cfg.set_override("obs.capture_mode", "display")
                self._capture_fallback_pending = True
                self.capture_notice = t("status.capture_fallback_crash")
                log.warning("OBS disconnected/crashed during recording: switching capture mode to display")

        self._cleanup_obs_after_session()

        if self._capture_fallback_pending:
            self._capture_fallback_pending = False
            try:
                exists, changed, mode = obs_config.sync_capture_to_scene(self.cfg)
                if not exists:
                    obs_config.install_obs_config(self.cfg)
                log.warning("Capture fallback applied to OBS scene: mode=%s exists=%s changed=%s",
                            mode, exists, changed)
            except Exception:
                log.exception("Could not apply capture fallback to OBS scene")

        if (self.worker is not None and sess.get("status") == "recorded"
                and sess.get("recording")):
            self.worker.enqueue({"type": "process_session", "session_id": sess["id"]})

    def _session_summary(self, sess: dict) -> dict:
        return {
            "id": sess.get("id"), "map": sess.get("map"), "mode": sess.get("mode"),
            "started_at": sess.get("started_at"), "ended_at": sess.get("ended_at"),
            "duration": sess.get("rec_duration"),
            "score_ct": sess.get("score_ct"), "score_t": sess.get("score_t"),
            "winner": sess.get("winner"), "player_won": sess.get("player_won"),
            "status": sess.get("status"), "reason": sess.get("reason"),
            "obs_error": sess.get("obs_error"),
            "video_black": bool(sess.get("video_black")),
            "clip_count": len(sess.get("clip_ids") or []),
            "recording": sess.get("recording"),
        }

    def _write_session_meta(self, sess: dict) -> None:
        try:
            atomic_write_json(self.sessions_dir / f"{sess['id']}.json", sess)
        except Exception:
            log.exception("Could not write session meta")

    # ================================================================== #
    # OBS control
    # ================================================================== #
    def _on_obs_event(self, etype: str, data: dict) -> None:
        if etype == "RecordStateChanged":
            log.debug("OBS RecordStateChanged: %s %s", data.get("outputState"), data.get("outputPath"))

    def _on_obs_disconnect(self) -> None:
        log.warning("OBS WebSocket disconnected")

    def _ensure_obs_connected(self) -> bool:
        if self.obs is not None and self.obs.connected:
            return True
        if self.obs is not None:
            try:
                self.obs.close()
            except Exception:
                pass
            self.obs = None

        exe = Path(str(self.cfg.get("obs.exe", "")))
        if not exe.exists():
            self.obs_error = t("setup.obs_exe_not_found")
            return False
        managed = obs_manager.managed_enabled(self.cfg) and obs_manager.is_managed_obs_exe(self.cfg, exe)
        host = str(self.cfg.get("obs.ws_host", "127.0.0.1"))
        ws = obs_config.read_obs_ws_config()
        if managed:
            obs_config.set_obs_config_dir(obs_manager.managed_obs_config_dir(self.cfg))
            ws = obs_config.read_obs_ws_config()

        already_running = (obs_manager.is_managed_obs_running(self.cfg) if managed
                           else is_process_running("obs64.exe"))
        if not already_running:
            obs_config.clear_stale_sentinel()
            if managed:
                # OBS is not running: ensure a free isolated WebSocket port before launch.
                obs_manager.ensure_managed_ws_config(self.cfg)
                obs_config.set_obs_config_dir(obs_manager.managed_obs_config_dir(self.cfg))
                ws = obs_config.read_obs_ws_config()
            profile = str(self.cfg.get("obs.profile", "RoundReel"))
            collection = str(self.cfg.get("obs.collection", "RoundReel"))
            args = [str(exe), "--profile", profile, "--collection", collection,
                    "--minimize-to-tray", "--disable-shutdown-check"]
            if managed:
                args += ["--portable", "--disable-updater"]
            try:
                self.obs_proc = subprocess.Popen(args, cwd=str(exe.parent))
                self.obs_started_by_us = True
                log.info("Launched %sOBS (pid %s)", "managed portable " if managed else "", self.obs_proc.pid)
            except Exception as e:
                self.obs_error = t("engine.obs_open_failed", error=e)
                return False
        else:
            self.obs_started_by_us = False
        port = int(ws.get("server_port") or self.cfg.get("obs.ws_port", 4455))
        password = str(ws.get("server_password") or "")

        timeout = float(self.cfg.get("obs.launch_timeout", 40.0))
        deadline = time.time() + timeout
        last_err = ""
        client = None
        while time.time() < deadline and not self.stop_event.is_set():
            if self.obs_proc is not None and self.obs_proc.poll() is not None:
                last_err = t("engine.obs_exited", code=self.obs_proc.returncode)
                break
            try:
                client = ObsClient(host, port, password, on_event=self._on_obs_event,
                                   on_disconnect=self._on_obs_disconnect)
                client.connect(timeout=2.0)
                break
            except ObsError as e:
                last_err = str(e)
                client = None
                time.sleep(0.5)

        if client is None:
            if already_running:
                self.obs_error = t("engine.obs_ws_already_open")
            else:
                self.obs_error = t("engine.obs_ws_connect_failed", error=last_err)
            self._kill_our_obs()
            return False

        # Verify we are controlling OUR profile, never the user's streaming setup.
        # Right after OBS starts its WebSocket accepts connections before OBS is ready (code 207),
        # so retry the first requests until OBS finishes initializing.
        want_profile = str(self.cfg.get("obs.profile", "RoundReel"))
        want_coll = str(self.cfg.get("obs.collection", "RoundReel"))
        prof, coll = None, None
        ready_err = ""
        while time.time() < deadline and not self.stop_event.is_set():
            try:
                prof = client.get_profile_name()
                coll = client.request("GetSceneCollectionList").get("currentSceneCollectionName")
                break
            except ObsError as e:
                msg = str(e)
                ready_err = msg
                if "not ready" in msg.lower() or "[207]" in msg or "not ready" in (client.last_error or "").lower():
                    if not client.connected:
                        # connection dropped while starting; try again
                        try:
                            client = ObsClient(host, port, password, on_event=self._on_obs_event,
                                               on_disconnect=self._on_obs_disconnect)
                            client.connect(timeout=2.0)
                        except ObsError as e2:
                            last_err = str(e2)
                            time.sleep(0.5)
                    else:
                        time.sleep(0.4)
                    continue
                break
        if prof is None:
            client.close()
            self._kill_our_obs()
            self.obs_error = t("engine.obs_not_ready", error=ready_err or last_err or "-")
            return False
        if prof != want_profile:
            client.close()
            self._kill_our_obs()
            self.obs_error = t("engine.obs_profile_mismatch", profile=prof, want=want_profile)
            return False
        if coll != want_coll:
            try:
                client.request("SetCurrentSceneCollection", {"sceneCollectionName": want_coll})
            except ObsError as e:
                log.warning("Could not switch OBS scene collection: %s", e)
        self.obs = client
        return True

    def _newest_recording(self, after: float | None = None) -> str:
        try:
            files = [p for p in Path(self.cfg.sessions_dir).glob("*.mkv")]
            if after is not None:
                files = [p for p in files if p.stat().st_mtime >= after - 3.0]
            if not files:
                return ""
            newest = max(files, key=lambda p: p.stat().st_mtime)
            return str(newest)
        except Exception:
            return ""

    def _obs_start_recording(self, sess: dict) -> bool:
        self.obs_state = "connecting"
        if not self._ensure_obs_connected():
            self.obs_state = "error"
            return False
        client = self.obs
        assert client is not None
        try:
            st = client.get_record_status()
            if st.get("outputActive"):
                # leftover recording (e.g. OBS was already recording): stop it before starting ours
                try:
                    client.request("StopRecord", timeout=15)
                    time.sleep(0.6)
                except ObsError:
                    pass
            waiter = client.wait_event_async(
                "RecordStateChanged",
                lambda d: d.get("outputState") == "OBS_WEBSOCKET_OUTPUT_STARTED"
                or d.get("outputState") == "OBS_WEBSOCKET_OUTPUT_STOPPED")
            t0 = time.time()
            try:
                client.start_record()
                res = waiter.wait(25.0)
            finally:
                waiter.cancel()
            if res is None or res[1].get("outputState") != "OBS_WEBSOCKET_OUTPUT_STARTED":
                # double-check: maybe the event raced or OBS is still active
                st = client.get_record_status()
                if not st.get("outputActive"):
                    raise ObsError(t("engine.obs_record_not_started"))
                data = {}
            else:
                data = res[1] or {}
            started_at = time.time()
            path = data.get("outputPath") or ""
            if not path:
                path = self._newest_recording(after=t0)
            rel = _rel_media_path(self.cfg, path) if path else ""
            sess["rec_started_at"] = started_at
            sess["recording"] = rel
            sess["status"] = "recording"
            with self.lock:
                if self.session is not None and self.session.get("id") == sess["id"]:
                    self.session["rec_started_at"] = started_at
                    self.session["recording"] = rel
                    self.session["status"] = "recording"
            self.obs_state = "recording"
            self._write_session_meta(sess)
            log.info("Recording started: %s", rel or "(path unknown yet)")
            return True
        except Exception as e:
            self.obs_error = f"OBS: {e}"
            self.obs_state = "error"
            log.warning("Start recording failed: %s", e)
            try:
                if client.connected and client.get_record_status().get("outputActive"):
                    client.request("StopRecord", timeout=10)
            except Exception:
                pass
            self._cleanup_obs_after_session()
            return False

    def _obs_stop_recording(self, sess: dict) -> None:
        self.obs_state = "stopping"
        path = ""
        error = None
        t_end = time.time()
        client = self.obs
        if client is not None and client.connected:
            try:
                try:
                    st = client.get_record_status()
                except ObsError:
                    st = {"outputActive": False}
                if st.get("outputActive"):
                    waiter = client.wait_event_async(
                        "RecordStateChanged",
                        lambda d: d.get("outputState") == "OBS_WEBSOCKET_OUTPUT_STOPPED")
                    try:
                        try:
                            resp = client.request("StopRecord", timeout=20) or {}
                            path = resp.get("outputPath") or ""
                        except ObsError as e:
                            error = str(e)
                        res = waiter.wait(30.0)
                    finally:
                        waiter.cancel()
                    if res is not None and not path:
                        path = (res[1] or {}).get("outputPath") or ""
                    t_end = time.time()
            except Exception as e:
                error = str(e)
        else:
            error = t("engine.obs_disconnected")
            t_end = time.time()

        if not path:
            path = self._newest_recording(after=sess.get("rec_started_at") or 0.0)
        abs_path: Path | None = None
        if path:
            p = Path(path)
            if not p.is_absolute():
                p = Path(self.cfg.sessions_dir) / p.name
            if not p.exists():
                alt = Path(self.cfg.sessions_dir) / Path(path).name
                if alt.exists():
                    p = alt
            if p.exists():
                abs_path = p
        prob = None
        if abs_path is not None:
            last_exc = None
            for _ in range(8):
                try:
                    prob = media.probe(self.cfg, abs_path)
                    break
                except Exception as e:
                    last_exc = e
                    time.sleep(0.4)
            if prob is None:
                error = error or t("engine.record_read_failed", error=last_exc)
        else:
            error = error or t("engine.record_not_found")

        sess["rec_ended_at"] = t_end
        if abs_path is not None and prob is not None:
            sess["recording"] = _rel_media_path(self.cfg, abs_path)
            sess["rec_duration"] = prob["duration"]
            sess["video_width"] = prob["width"]
            sess["video_height"] = prob["height"]
            sess["audio_streams"] = prob["audio_streams"]
            sess["status"] = "recorded"
            if error:
                sess["obs_warning"] = error
            # Detect a completely black recording (OBS Game Capture failed on this PC) and
            # automatically fall back to Display Capture for the next session.
            try:
                dur = float(prob.get("duration") or 0.0)
                if dur >= 1.5 and media.is_black_video(self.cfg, abs_path, dur):
                    sess["video_black"] = True
                    sess["status"] = "error"
                    sess["obs_error"] = t("engine.black_video")
                    mode = obs_config.normalize_capture_mode(self.cfg.get("obs.capture_mode", "game"))
                    if mode != "display":
                        self.cfg.set_override("obs.capture_mode", "display")
                        self._capture_fallback_pending = True
                        self.capture_notice = t("status.capture_fallback")
                    else:
                        self.capture_notice = t("status.capture_black")
                    log.warning("Black video detected in %s (capture mode=%s, switched=%s)",
                                abs_path.name, mode, self._capture_fallback_pending)
            except Exception as e:
                log.debug("black-video check failed: %s", e)
        else:
            sess["status"] = "error"
            sess["obs_error"] = error or t("engine.recording_failed")
        self.obs_state = "idle"

    def _kill_our_obs(self) -> None:
        proc = self.obs_proc
        if proc is not None and proc.poll() is None:
            try:
                kill_process(proc.pid)
                for _ in range(24):
                    if proc.poll() is not None:
                        break
                    time.sleep(0.25)
                if proc.poll() is None:
                    kill_process(proc.pid, force=True)
                    proc.wait(timeout=3)
            except Exception:
                log.exception("Could not close OBS process")
        self.obs_proc = None
        self.obs_started_by_us = False

    def _cleanup_obs_after_session(self) -> None:
        if self.obs is not None:
            try:
                self.obs.close()
            except Exception:
                pass
            self.obs = None
        managed = (obs_manager.managed_enabled(self.cfg)
                   and obs_manager.is_managed_obs_exe(self.cfg, str(self.cfg.get("obs.exe", ""))))
        close_after = bool(self.cfg.get("obs.close_after_session", True))
        if self.obs_started_by_us and close_after:
            self._kill_our_obs()
        elif managed and close_after:
            try:
                obs_manager.kill_managed_obs(self.cfg)
            except Exception:
                log.exception("Could not close managed OBS")
        elif self.obs_proc is not None and self.obs_proc.poll() is not None:
            self.obs_proc = None
            self.obs_started_by_us = False

    # ================================================================== #
    # Recovery + housekeeping
    # ================================================================== #
    def recover_stale_sessions(self) -> None:
        """Mark sessions that were being recorded when the app last died as interrupted."""
        for f in self.sessions_dir.glob("*.json"):
            try:
                meta = read_json(f, None)
                if isinstance(meta, dict) and meta.get("status") in ("starting", "recording"):
                    meta["status"] = "interrupted"
                    meta["ended_at"] = meta.get("ended_at") or time.time()
                    meta["obs_error"] = meta.get("obs_error") or t("engine.app_closed_recording")
                    atomic_write_json(f, meta)
                    self.library.add_session(self._session_summary(meta))
            except Exception:
                continue

    def _housekeeping(self, now: float) -> None:
        self._cleanup_recordings(now)
        if self.worker is not None:
            self.worker.enqueue({"type": "quota"})

    def _cleanup_recordings(self, now: float) -> None:
        cap = self.cfg.section("capture")
        clips_cfg = self.cfg.section("clips")
        retention_days = float(clips_cfg.get("retention_days", 10) or 0)
        min_free_gb = float(clips_cfg.get("min_free_gb", 12) or 0)
        active_path = None
        if self.session and self.session.get("recording"):
            active_path = media_path(self.cfg, self.session["recording"])

        def delete_recording(meta: dict, meta_path: Path):
            rel = meta.get("recording")
            if not rel:
                return False
            abs_p = media_path(self.cfg, rel)
            if active_path is not None and abs_p == active_path:
                return False
            if abs_p.exists():
                try:
                    abs_p.unlink()
                except OSError as e:
                    log.warning("Could not delete recording %s: %s", abs_p, e)
                    return False
            meta["recording_deleted"] = True
            meta["recording"] = None
            atomic_write_json(meta_path, meta)
            self.library.update_session(meta.get("id", ""), recording=None, recording_deleted=True)
            for c in self.library.clips_for_session(meta.get("id", "")):
                if not c.get("variants"):
                    self.library.update_clip(c["id"], source_deleted=True)
            log.info("Deleted old recording %s", rel)
            return True

        # 1) retention
        if retention_days > 0:
            for f in self.sessions_dir.glob("*.json"):
                meta = read_json(f, None)
                if not isinstance(meta, dict) or not meta.get("recording"):
                    continue
                ended = meta.get("ended_at") or meta.get("started_at") or 0
                if ended and now - float(ended) > retention_days * 86400:
                    delete_recording(meta, f)

        # 2) disk pressure
        if min_free_gb > 0:
            try:
                free_gb = shutil.disk_usage(self.cfg.media_dir).free / (1024 ** 3)
            except Exception:
                free_gb = 999.0
            if free_gb < min_free_gb:
                candidates = []
                for f in self.sessions_dir.glob("*.json"):
                    meta = read_json(f, None)
                    if isinstance(meta, dict) and meta.get("recording"):
                        candidates.append((float(meta.get("ended_at") or meta.get("started_at") or 0), meta, f))
                for _, meta, f in sorted(candidates, key=lambda x: x[0]):
                    if free_gb >= min_free_gb + 2.0:
                        break
                    rel = meta.get("recording")
                    size = 0
                    if rel:
                        p = media_path(self.cfg, rel)
                        if p.exists():
                            size = p.stat().st_size
                    if delete_recording(meta, f):
                        free_gb += size / (1024 ** 3)
