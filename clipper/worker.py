"""Background worker: processes finished sessions into clips, renders variants, publishes."""
from __future__ import annotations

import json
import queue
import shutil
import threading
import time
from pathlib import Path

from . import media
from .captions import build_caption
from .config import media_path
from .highlights import build_clip_defs, is_round_mode
from .instagram_pc import open_instagram_pc
from .i18n import t
from .media import MediaError, RenderCancelled
from .quota import enforce_clip_quota
from .tiktok_pc import open_tiktok_studio
from .uploads.base import UploadError
from .util import ensure_dir, is_process_running, log, read_json, atomic_write_json

DEFAULT_AUDIO = "mix"
DEFAULT_FORMAT = "vertical"


class Worker(threading.Thread):
    def __init__(self, cfg, library, uploads):
        super().__init__(name="clip-worker", daemon=True)
        self.cfg = cfg
        self.library = library
        self.uploads = uploads
        self.q: "queue.Queue[dict]" = queue.Queue()
        self.stop_event = threading.Event()
        self._lock = threading.Lock()
        self._pending = 0
        self._queued_renders: set[tuple[str, str, str]] = set()
        self._current: str | None = None
        # Clip ids already created live (or finalized); keeps deleted clips from coming back.
        self._live_known_ids: set[str] = set()

    # ------------------------------------------------------------------ #
    # Queue management
    # ------------------------------------------------------------------ #
    def enqueue(self, job: dict) -> None:
        with self._lock:
            self._pending += 1
            self.q.put(job)

    def pending(self) -> int:
        with self._lock:
            return self._pending

    def current(self) -> str | None:
        return self._current

    def request_render(self, clip_id: str, fmt: str, audio: str) -> bool:
        """Enqueue a render job unless the same variant is already queued/rendering."""
        key = (clip_id, fmt, audio)
        with self._lock:
            if key in self._queued_renders:
                return False
            self._queued_renders.add(key)
        self.library.mutate_clip(clip_id, lambda c: c.update({"render_state": "rendering", "render_error": None}))
        self.enqueue({"type": "render", "clip_id": clip_id, "format": fmt, "audio": audio})
        return True

    def run(self) -> None:
        while not self.stop_event.is_set():
            try:
                job = self.q.get(timeout=0.3)
            except queue.Empty:
                continue
            kind = job.get("type")
            try:
                if kind == "process_session":
                    self._current = f"Procesando {job.get('session_id')}"
                    self._process_session(job["session_id"])
                elif kind == "live_clips":
                    self._current = None
                    self._live_clips(job)
                elif kind == "render":
                    self._current = f"Renderizando {job.get('clip_id')}"
                    self._render_job(job)
                elif kind == "publish":
                    self._current = f"Subiendo {job.get('clip_id')} a {job.get('platform')}"
                    self._publish_job(job)
                elif kind == "studio":
                    self._current = f"Abriendo TikTok Studio ({job.get('clip_id')})"
                    self._studio_job(job)
                elif kind == "backfill":
                    self._current = t("worker.task_generate_missing")
                    self._backfill_variants()
                elif kind == "quota":
                    self._current = t("worker.task_quota")
                    enforce_clip_quota(self.cfg, self.library)
            except Exception as e:
                log.exception("Worker job %s failed", kind)
                if kind == "publish":
                    cid, plat = job.get("clip_id"), job.get("platform")
                    if cid and plat:
                        self.library.set_post_result(cid, plat, {
                            "status": "failed", "at": time.time(),
                            "error": t("worker.unexpected_error", error=e), "code": "worker_error"})
                elif kind == "render":
                    self.library.mutate_clip(job["clip_id"], lambda c: c.update(
                        {"render_state": "error", "render_error": str(e)[:400]}))
            finally:
                with self._lock:
                    self._pending = max(0, self._pending - 1)
                    if kind == "render":
                        self._queued_renders.discard((job.get("clip_id"), job.get("format"), job.get("audio")))
                    self.q.task_done()
        self._current = None

    def wait_idle(self, timeout: float = 90.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.pending() == 0:
                return True
            time.sleep(0.2)
        return self.pending() == 0

    def stop(self, timeout: float = 60.0) -> None:
        self.stop_event.set()
        # Never drain queued renders/backfills while closing the app: drop pending jobs at once
        # and only wait briefly for the job already running.
        while True:
            try:
                job = self.q.get_nowait()
            except queue.Empty:
                break
            else:
                with self._lock:
                    self._pending = max(0, self._pending - 1)
                    if job.get("type") == "render":
                        self._queued_renders.discard((job.get("clip_id"), job.get("format"), job.get("audio")))
                self.q.task_done()
        self.join(timeout=min(max(1.0, timeout), 10.0))

    def _game_running(self) -> bool:
        try:
            return is_process_running(str(self.cfg.get("capture.game_exe", "cs2.exe")))
        except Exception:
            return False

    def _render_in_game(self) -> bool:
        try:
            return bool(self.cfg.get("clips.render_in_game", False))
        except Exception:
            return False

    def _render_blocked_by_game(self) -> bool:
        """True when a render must wait because CS2 is running and in-game rendering is off."""
        return (not self._render_in_game()) and self._game_running()

    def _cancel_auto_render(self) -> bool:
        """Abort automatic renders as soon as CS2 (re)starts (unless allowed) or the app is closing."""
        return self.stop_event.is_set() or self._render_blocked_by_game()

    def _cancel_on_stop(self) -> bool:
        return self.stop_event.is_set()

    # ------------------------------------------------------------------ #
    # Jobs
    # ------------------------------------------------------------------ #
    def _process_session(self, session_id: str) -> None:
        cfg = self.cfg
        sessions_dir = Path(cfg.data_dir) / "sessions"
        meta_path = sessions_dir / f"{session_id}.json"
        sess = read_json(meta_path, None)
        if not isinstance(sess, dict):
            log.warning("process_session: missing session %s", session_id)
            return
        if sess.get("status") not in ("recorded", "interrupted") or not sess.get("recording"):
            return
        rec_abs = media_path(cfg, sess["recording"])
        if not rec_abs.exists():
            log.warning("process_session: recording missing for %s", session_id)
            return
        events = []
        events_path = sessions_dir / f"{session_id}.events.jsonl"
        if events_path.exists():
            with open(events_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        events.append(json.loads(line))
                    except Exception:
                        continue
        try:
            prob = media.probe(cfg, rec_abs)
        except Exception as e:
            log.warning("process_session: probe failed: %s", e)
            return
        clips_cfg = cfg.section("clips")
        rec_started_at = sess.get("rec_started_at")
        if rec_started_at is None:
            return
        clips = build_clip_defs(
            events, session_id=session_id, rec_started_at=float(rec_started_at),
            rec_duration=float(prob["duration"]), clips_cfg=clips_cfg,
            recording=sess["recording"], map_name=sess.get("map"), mode=sess.get("mode"),
        )
        # Defaults for the bottom action bar
        for c in clips:
            c["audio"] = DEFAULT_AUDIO
            c["format"] = str(clips_cfg.get("video_mode", DEFAULT_FORMAT) or DEFAULT_FORMAT)
        # Clips completed during the match may already exist (live creation). Add only the
        # missing ones, and don't resurrect clips the user deleted during the match.
        existing = {c.get("id") for c in self.library.all_clips()}
        new_clips = [c for c in clips
                     if c["id"] not in existing and c["id"] not in self._live_known_ids]
        if new_clips:
            self.library.add_clips(new_clips)
        self._live_known_ids.update(c["id"] for c in clips)

        # Thumbnails (cheap) so the grid is immediately populated; only for clips without one.
        for c in clips:
            cid = c["id"]
            cur = self.library.get_clip(cid)
            if cur is None or cur.get("thumb"):
                continue
            clip_dir = ensure_dir(Path(cfg.clips_dir) / cid)
            thumb_abs = clip_dir / "thumb.jpg"
            when = max(float(c["start_offset"]) + 0.05, float(c["first_kill_offset"]) - 0.25)
            if media.make_thumbnail(cfg, rec_abs, when, thumb_abs):
                self.library.update_clip(cid, thumb=f"clips/{cid}/thumb.jpg")

        # Variants are rendered ON DEMAND (when a clip is clicked/played or uploaded) so no heavy
        # ffmpeg work runs in the background. Thumbnails above are cheap single frames.

        # Finalize session
        clip_ids = [c["id"] for c in clips]
        sess["clip_ids"] = clip_ids
        sess["status"] = "processed"
        try:
            atomic_write_json(meta_path, sess)
        except Exception:
            pass
        self.library.update_session(session_id, clip_count=len(clip_ids), status="processed")
        log.info("Session %s processed: %d clip(s)", session_id, len(clip_ids))
        # enforce the clips folder size limit (deletes oldest clips if needed)
        try:
            enforce_clip_quota(self.cfg, self.library)
        except Exception:
            log.exception("clip quota check failed")

    def _live_clips(self, job: dict) -> None:
        """Create clip cards for rounds that finished while the match is still being recorded.

        Rendering stays on demand (play/upload); the bytes of each completed clip are already
        written to the growing MKV, so in-game rendering works too when clips.render_in_game is on.
        """
        cfg = self.cfg
        events = job.get("events") or []
        if not events:
            return
        rec_started = float(job.get("rec_started_at") or 0.0)
        rec_now = float(job.get("rec_now") or 0.0)
        if rec_started <= 0 or rec_now <= 0:
            return
        rec_abs = media_path(cfg, str(job.get("recording") or ""))
        if not rec_abs.exists():
            return
        clips_cfg = cfg.section("clips")
        # Huge rec_duration: don't clamp windows to the current file end here; readiness checks
        # below guarantee the clip's post-roll bytes are already written.
        try:
            defs = build_clip_defs(
                events, session_id=job["session_id"], rec_started_at=rec_started,
                rec_duration=10 ** 9, clips_cfg=clips_cfg,
                recording=str(job.get("recording") or ""),
                map_name=job.get("map"), mode=job.get("mode"),
            )
        except Exception:
            log.exception("live clips: build failed for session %s", job.get("session_id"))
            return
        ended_rounds = {e.get("round") for e in events if e.get("type") == "round_end"}
        existing = {c.get("id") for c in self.library.all_clips()}
        post_roll = max(0.0, float(clips_cfg.get("post_roll", 4.0) or 0.0))
        merge_gap = max(0.0, float(clips_cfg.get("merge_gap", 10.0) or 0.0))
        fmt_default = str(clips_cfg.get("video_mode", DEFAULT_FORMAT) or DEFAULT_FORMAT)
        added = 0
        for c in defs:
            cid = c["id"]
            if cid in existing or cid in self._live_known_ids:
                continue
            end_off = float(c.get("end_offset") or 0.0)
            if end_off > rec_now - 0.75:
                continue  # post-roll isn't fully written yet
            mode = str(c.get("mode") or job.get("mode") or "").lower()
            if is_round_mode(mode):
                rnd = c.get("round")
                if rnd is not None and rnd not in ended_rounds:
                    continue  # wait for the round to finish (one clip per round)
            else:
                last_kill = max((float(k.get("offset") or 0.0) for k in (c.get("kills") or [])),
                                default=end_off)
                if rec_now - last_kill < max(post_roll, merge_gap) + 0.5:
                    continue  # keep time-gap grouping stable for DM/community modes
            c["audio"] = DEFAULT_AUDIO
            c["format"] = fmt_default
            self.library.add_clips([c])
            self._live_known_ids.add(cid)
            existing.add(cid)
            # Thumbnail from the still-growing recording (single frame, cheap).
            clip_dir = ensure_dir(Path(cfg.clips_dir) / cid)
            thumb_abs = clip_dir / "thumb.jpg"
            when = max(float(c["start_offset"]) + 0.05, float(c["first_kill_offset"]) - 0.25)
            try:
                if media.make_thumbnail(cfg, rec_abs, when, thumb_abs):
                    self.library.update_clip(cid, thumb=f"clips/{cid}/thumb.jpg")
            except Exception as e:
                log.debug("live thumbnail %s failed: %s", cid, e)
            added += 1
        if added:
            log.info("Live clips: added %d clip(s) for session %s", added, job.get("session_id"))

    def _backfill_variants(self) -> None:
        """Make sure older clips also have the auto-generated vertical + PC 16:9 versions."""
        if self._render_blocked_by_game():
            log.info("CS2 running: deferring backfill renders until it closes")
            return
        auto_min = int(self.cfg.get("clips.auto_render_min_kills", 2) or 2)
        for c in self.library.all_clips():
            if self._render_blocked_by_game():
                log.info("CS2 started: stopping backfill renders")
                return
            if c.get("skipped") or int(c.get("kills_count") or 1) < auto_min:
                continue
            if not c.get("recording"):
                continue
            for fmt in ("vertical", "horizontal"):
                if self._render_blocked_by_game():
                    log.info("CS2 started: stopping backfill renders")
                    return
                key = f"{fmt}:{DEFAULT_AUDIO}"
                var = (c.get("variants") or {}).get(key)
                if var and media_path(self.cfg, var.get("file", "")).exists():
                    continue
                try:
                    self._render_variant(c["id"], fmt, DEFAULT_AUDIO,
                                         cancel_check=self._cancel_auto_render)
                except RenderCancelled:
                    log.info("Backfill render %s %s deferred (CS2 started or app closing)", c["id"], fmt)
                    return
                except Exception as e:
                    log.debug("backfill %s %s: %s", c["id"], fmt, e)
                    break

    def _render_job(self, job: dict) -> None:
        clip_id, fmt, audio = job["clip_id"], job["format"], job["audio"]
        try:
            self._render_variant(clip_id, fmt, audio, cancel_check=self._cancel_auto_render)
        except RenderCancelled:
            self.library.mutate_clip(clip_id, lambda c: c.update(
                {"render_state": "error", "render_error": t("worker.render_cancelled_cs2")}))
            log.info("Render %s (%s) deferred (CS2 started or app closing)", clip_id, fmt)
        except MediaError as e:
            self.library.mutate_clip(clip_id, lambda c: c.update(
                {"render_state": "error", "render_error": str(e)[:400]}))
            log.warning("render failed for %s: %s", clip_id, e)
        except Exception as e:
            self.library.mutate_clip(clip_id, lambda c: c.update(
                {"render_state": "error", "render_error": str(e)[:400]}))
            log.exception("render crashed for %s", clip_id)

    def _render_variant(self, clip_id: str, fmt: str, audio: str, cancel_check=None) -> Path | None:
        cfg = self.cfg
        clip = self.library.get_clip(clip_id)
        if clip is None:
            return None
        key = f"{fmt}:{audio}"
        existing = (clip.get("variants") or {}).get(key)
        if existing:
            p = media_path(cfg, existing.get("file", ""))
            if p.exists():
                try:
                    ew, eh, _ = media.output_dims(cfg.section("clips"), fmt)
                except Exception:
                    ew = eh = None
                same_res = (existing.get("width") == ew and existing.get("height") == eh)
                same_cut = (bool(existing.get("highlight_cut")) == bool(clip.get("highlight_cut")))
                if same_res and same_cut:
                    return p
        if not clip.get("recording"):
            raise MediaError(t("worker.source_unavailable"))
        rec_abs = media_path(cfg, clip["recording"])
        if not rec_abs.exists():
            self.library.update_clip(clip_id, source_deleted=True)
            raise MediaError(t("worker.source_deleted"))
        prob = media.probe(cfg, rec_abs)
        fname = media.variant_filename(fmt, audio)
        out_rel = f"clips/{clip_id}/{fname}"
        out_abs = Path(cfg.media_dir) / out_rel
        self.library.update_clip(clip_id, render_state="rendering", render_error=None)
        segments = None
        if clip.get("highlight_cut"):
            segments = media.highlight_segments(clip, cfg.section("clips"))
        try:
            media.render_variant(cfg, recording=rec_abs, prob=prob, start=float(clip["start_offset"]),
                                 duration=float(clip["duration"]), fmt=fmt, audio_mode=audio,
                                 out_path=out_abs, cancel_check=cancel_check or self._cancel_on_stop,
                                 segments=segments)
            out_prob = media.probe(cfg, out_abs)
        except RenderCancelled:
            self.library.mutate_clip(clip_id, lambda c: c.update(
                {"render_state": None, "render_error": None}))
            raise
        except Exception as e:
            self.library.mutate_clip(clip_id, lambda c: c.update(
                {"render_state": "error", "render_error": str(e)[:400]}))
            raise
        size = out_abs.stat().st_size

        def _mut(c: dict):
            c.setdefault("variants", {})[key] = {
                "file": out_rel, "rendered_at": time.time(), "size": size,
                "duration": out_prob.get("duration"), "format": fmt, "audio": audio,
                "width": out_prob.get("width"), "height": out_prob.get("height"),
                "highlight_cut": bool(clip.get("highlight_cut")),
            }
            c["render_state"] = None
            c["render_error"] = None

        res = self.library.mutate_clip(clip_id, _mut)
        if res is None:  # clip deleted while rendering
            try:
                out_abs.unlink()
            except OSError:
                pass
            return None
        log.info("Rendered %s (%s, %s) %.1f KB", clip_id, fmt, audio, size / 1024.0)
        # a new rendered file may push the clips folder over its size limit
        try:
            enforce_clip_quota(self.cfg, self.library, protect={clip_id})
        except Exception:
            log.exception("clip quota check failed")
        return out_abs

    def _studio_job(self, job: dict) -> None:
        """Render the chosen variant if needed, then open the platform's PC upload page."""
        clip_id = job["clip_id"]
        platform = str(job.get("platform") or "tiktok").strip().lower()
        if platform not in ("tiktok", "instagram"):
            return
        fmt = job.get("format") or DEFAULT_FORMAT
        audio = job.get("audio") or DEFAULT_AUDIO
        try:
            video = self._render_variant(clip_id, fmt, audio)
        except RenderCancelled:
            log.info("Studio render %s cancelled (app closing)", clip_id)
            return
        except MediaError as e:
            self.library.mutate_clip(clip_id, lambda c: c.update(
                {"render_state": "error", "render_error": str(e)[:400]}))
            log.warning("studio render failed for %s: %s", clip_id, e)
            return
        except Exception as e:
            self.library.mutate_clip(clip_id, lambda c: c.update(
                {"render_state": "error", "render_error": str(e)[:400]}))
            log.exception("studio render crashed for %s", clip_id)
            return
        if video is None:
            return
        clip = self.library.get_clip(clip_id) or {}
        caption = job.get("caption") or clip.get("caption") or ""
        if platform == "instagram":
            res = open_instagram_pc(video, caption)
            event, label = "instagram_manual", "Instagram (PC)"
        else:
            res = open_tiktok_studio(video, caption)
            event, label = "tiktok_studio", "TikTok Studio"
        self.library.add_history(clip_id, event, platform=platform, file=str(video),
                                 clipboard=bool(res.get("clipboard")))
        log.info("Opened %s for %s (%s, clipboard=%s, browser=%s, explorer=%s)",
                 label, clip_id, video.name, res.get("clipboard"), res.get("browser"), res.get("explorer"))

    def _publish_job(self, job: dict) -> None:
        clip_id, platform = job["clip_id"], job["platform"]
        fmt = job.get("format") or DEFAULT_FORMAT
        audio = job.get("audio") or DEFAULT_AUDIO
        clip = self.library.get_clip(clip_id)
        if clip is None:
            return
        self.library.set_post_result(clip_id, platform, {"status": "uploading", "at": time.time()})
        try:
            video = self._render_variant(clip_id, fmt, audio)
            if video is None:
                raise MediaError(t("worker.clip_removed"))
            clip = self.library.get_clip(clip_id)
            if clip is None:
                return
            # caption may have been edited while rendering
            caption = job.get("caption") or clip.get("caption") or ""
            result = self.uploads.upload(platform, video, caption)
            payload = {"status": "posted", "at": time.time(), **result}
            self.library.set_post_result(clip_id, platform, payload)
            self.library.add_history(clip_id, "posted", platform=platform,
                                     post_id=result.get("post_id"), mode=result.get("mode"))
            log.info("Published %s to %s: %s", clip_id, platform, result.get("post_id"))
            try:
                enforce_clip_quota(self.cfg, self.library)
            except Exception:
                log.exception("clip quota check failed")
        except RenderCancelled:
            # App is closing while preparing the upload: don't mark it as failed.
            log.info("Publish %s to %s cancelled (app closing)", clip_id, platform)
            return
        except UploadError as e:
            status = "not_configured" if e.code == "not_configured" else "failed"
            self.library.set_post_result(clip_id, platform, {
                "status": status, "at": time.time(), "error": e.user_message(), "code": e.code})
            log.warning("Publish %s to %s failed: %s (%s)", clip_id, platform, e.user_message(), e.code)
        except MediaError as e:
            self.library.set_post_result(clip_id, platform, {
                "status": "failed", "at": time.time(), "error": t("worker.render_failed_prepare", error=e), "code": "render_failed"})
            log.warning("Publish %s: render failed: %s", clip_id, e)
        except Exception as e:
            self.library.set_post_result(clip_id, platform, {
                "status": "failed", "at": time.time(), "error": t("worker.unexpected_error", error=e), "code": "publish_error"})
            log.exception("Publish %s crashed", clip_id)

    # ------------------------------------------------------------------ #
    # Deletion (called from the API thread)
    # ------------------------------------------------------------------ #
    def delete_clip(self, clip_id: str) -> bool:
        removed = self.library.delete_clip(clip_id)
        if removed is None:
            return False
        clip_dir = Path(self.cfg.clips_dir) / clip_id
        try:
            if clip_dir.exists():
                shutil.rmtree(clip_dir, ignore_errors=True)
        except Exception:
            pass
        return True
