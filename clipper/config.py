"""Configuration loading: config.toml + runtime overrides stored in data/overrides.json."""
from __future__ import annotations

import copy
import os
import sys
import tomllib
from pathlib import Path
from typing import Any

from . import APP_NAME
from .util import atomic_write_json, read_json


def is_frozen() -> bool:
    """True when running from the packaged RoundReel.exe (PyInstaller)."""
    return bool(getattr(sys, "frozen", False))


# Where bundled resources live: source tree, or the PyInstaller extraction dir.
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
PROJECT_DIR = Path(__file__).resolve().parent.parent


def _exe_dir() -> Path:
    try:
        return Path(sys.executable).resolve().parent
    except Exception:
        return Path.cwd()


def _runtime_root() -> Path:
    """Folder that holds config.toml + data/ (portable exe, AppData or source tree).

    * Source checkout: the project folder (keeps the developer's existing data).
    * Packaged exe: portable mode when config.toml / data / portable.flag sit next to
      the exe (e.g. a folder on a USB stick), otherwise %LOCALAPPDATA%\\RoundReel.
    * ROUNDREEL_HOME overrides everything (tests, custom portable setups).
    """
    env = os.environ.get("ROUNDREEL_HOME")
    if env:
        return Path(os.path.expandvars(os.path.expanduser(env)))
    if not is_frozen():
        return PROJECT_DIR
    exe_dir = _exe_dir()
    if (exe_dir / "config.toml").exists() or (exe_dir / "data").is_dir() or (exe_dir / "portable.flag").exists():
        return exe_dir
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "RoundReel"


USER_DIR = _runtime_root()
DATA_DIR_OVERRIDE = os.environ.get("ROUNDREEL_DATA_DIR") or ""
DEFAULT_CONFIG_PATH = USER_DIR / "config.toml" if is_frozen() or os.environ.get("ROUNDREEL_HOME") else PROJECT_DIR / "config.toml"
DEFAULT_MEDIA_DIR = Path.home() / "Videos" / APP_NAME

DEFAULTS: dict[str, Any] = {
    "app": {
        "dashboard_host": "127.0.0.1",
        "dashboard_port": 8765,
        "data_dir": "",
        "media_dir": str(DEFAULT_MEDIA_DIR),
        # UI and app messages: "en" (default), "es" (Spanish) or "pt" (Portuguese/Brazil).
        "language": "en",
        "log_level": "INFO",
    },
    "capture": {
        "enabled": True,
        "always_record": False,
        "game_exe": "cs2.exe",
        # Optional override for ...\Counter-Strike Global Offensive\game\csgo (auto-detected if empty)
        "cs2_dir": "",
        # Modes that always get recorded/clipped: Competitive, Premier, FACEIT and Wingman (2v2).
        # (Wingman's GSI mode is "scrimcomp2v2"; "wingman" is accepted as an alias.)
        "clip_modes": ["competitive", "premier", "faceit", "scrimcomp2v2"],
        # Optional recording categories (Settings toggles). Default off to keep clips focused.
        # record_community: custom/community server modes (mode not in the official list).
        "record_community": False,
        # record_extra: workshop/custom maps and arcade modes (Deathmatch, Casual, Arms Race, etc.).
        "record_extra": False,
        # Only real defuse/hostage maps. Workshop maps usually show up as "workshop/..." and are blocked below.
        "clip_map_prefixes": ["de_", "cs_"],
        "exclude_map_patterns": [
            "workshop", "^am_", "^aim_", "^awp_", "^1v1", "^duel", "^training", "^recoil", "^practice", "_practice",
            "^surf", "^bhop", "^kz_", "^mg_", "^jb_", "^ze_", "^zm_", "^deathrun", "^course",
            "^fun", "^mini", "^gg_", "^fy_", "^$",
        ],
        "gameover_grace": 12.0,
        "gsi_silence_timeout": 10.0,
    },
    "gsi": {
        "host": "127.0.0.1",
        "port": 32123,
        "token": "roundreel-local-token",
    },
    "obs": {
        "enabled": True,
        # true = RoundReel downloads and runs its own portable OBS with isolated config
        # (no user OBS installation/settings required). false = use installed OBS (legacy).
        "managed": True,
        # Managed mode ignores this and points it to the portable OBS; legacy fallback uses it.
        "exe": r"C:\Program Files\obs-studio\bin\64bit\obs64.exe",
        "profile": "RoundReel",
        "collection": "RoundReel",
        # "default" = Windows default microphone; or a WASAPI endpoint id from Settings.
        "mic_device_id": "default",
        # Video source: "game" = OBS Game Capture (default), "window" = Window Capture (no hook),
        # "display" = Display Capture of primary monitor (most compatible if clips are black).
        "capture_mode": "game",
        "ws_host": "127.0.0.1",
        "ws_port": 4455,
        "close_after_session": True,
        "launch_timeout": 40.0,
    },
    "clips": {
        "pre_roll": 4.0,
        "post_roll": 4.0,
        "merge_gap": 10.0,
        "max_duration": 45.0,
        "min_kills": 1,
        "auto_render_min_kills": 2,
        "video_mode": "vertical",
        "fps": 60,
        # Output resolution preset for rendered clips: "1080p", "720p" or "480p".
        "resolution": "1080p",
        # Allow rendering clips with ffmpeg while CS2 is running (can lower in-game FPS).
        "render_in_game": False,
        # Legacy explicit sizes (used only if a config dict has no "resolution" key).
        "vertical_width": 1080,
        "vertical_height": 1920,
        "horizontal_width": 1920,
        "horizontal_height": 1080,
        "x264_preset": "veryfast",
        "x264_crf": 20,
        # Preferred ffmpeg video encoder ("h264_amf" = AMD GPU, "h264_nvenc", "h264_qsv", "libx264").
        # If the GPU encoder fails, render_variant automatically retries with encoder_fallback.
        # "Recortar a highlights": tight segments around each kill (seconds, seconds, merge gap).
        "highlight_pre": 2.5,
        "highlight_post": 2.0,
        "highlight_merge_gap": 0.6,
        "encoder": "h264_amf",
        "encoder_fallback": "libx264",
        "encoder_qp": 18,
        "audio_bitrate": "192k",
        "retention_days": 10,
        "min_free_gb": 12,
        # Total size limit for the clips folder (Videos\RoundReel\clips by default), in GB.
        # When exceeded, the OLDEST clips are deleted automatically. 0 = no limit.
        "max_total_gb": 50.0,
    },
    "audio": {
        "game_stream": 0,
        "mic_stream": 1,
        "game_gain_db": 0.0,
        "mic_gain_db": 0.0,
        "mix_game_db": -3.0,
        "mix_mic_db": 4.0,
        "duck_game": True,
        "duck_threshold": 0.02,
        "duck_ratio": 4.0,
        "music_file": "",
        "music_gain_db": -14.0,
    },
    "ai": {
        # Optional OpenAI-compatible endpoint used by the "Generar título con IA" button.
        # Leave api_key/api_base empty to use the built-in Argentinian Spanish title generator
        # (or set ROUNDREEL_AI_KEY and configure api_base/model in config.toml).
        "api_key": "",
        "api_base": "",
        "model": "",
        "timeout": 25,
    },
    "instagram": {
        "enabled": True,
        "api_version": "v23.0",
        "privacy": "public",  # informational only; IG Reels have no per-post privacy toggle via API
    },
    "youtube": {
        "enabled": True,
        # public / unlisted / private. New unaudited Google Cloud projects may have uploads limited to private.
        "privacy_status": "public",
        "category_id": "20",  # 20 = Gaming
        "made_for_kids": False,
    },
    "tiktok": {
        "enabled": True,
        "mode": "direct",           # "direct" = publish publicly (needs audited app), "inbox" = send draft to TikTok inbox
        "privacy_level": "PUBLIC_TO_EVERYONE",
        "fallback_to_inbox": True,  # if direct post is rejected because the app is unaudited
        "disable_comment": False,
        "disable_duet": False,
        "disable_stitch": False,
    },
}


def _deep_merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _walk(data: dict, dotted: str, default=None):
    cur: Any = data
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


class Config:
    """Merged view: DEFAULTS <- config.toml <- data/overrides.json."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else DEFAULT_CONFIG_PATH
        self._base = copy.deepcopy(DEFAULTS)
        if self.path.exists():
            try:
                with open(self.path, "rb") as f:
                    loaded = tomllib.load(f)
                self._base = _deep_merge(self._base, loaded)
            except Exception as e:  # no config errors shouldn't brick the daemon
                import logging
                logging.getLogger("clipper").error("Bad config.toml (%s); using defaults", e)
        self.project_dir = PROJECT_DIR
        data_dir = self._base.get("app", {}).get("data_dir") or ""
        if data_dir:
            self.data_dir = Path(os.path.expandvars(os.path.expanduser(data_dir)))
        elif DATA_DIR_OVERRIDE:
            self.data_dir = Path(DATA_DIR_OVERRIDE)
        else:
            self.data_dir = USER_DIR / "data"
        self.overrides_path = self.data_dir / "overrides.json"
        self._overrides = read_json(self.overrides_path, {}) or {}
        try:
            from .i18n import set_language
            set_language(self.get("app.language", "en"))
        except Exception:
            pass

    @property
    def media_dir(self) -> Path:
        p = self._base.get("app", {}).get("media_dir") or str(DEFAULT_MEDIA_DIR)
        return Path(os.path.expandvars(os.path.expanduser(str(p))))

    @property
    def sessions_dir(self) -> Path:
        return self.media_dir / "sessions"

    @property
    def clips_dir(self) -> Path:
        return self.media_dir / "clips"

    @property
    def secrets_dir(self) -> Path:
        return self.data_dir / "secrets"

    @property
    def bin_dir(self) -> Path:
        if is_frozen():
            # Allow a custom bin/ next to the exe (e.g. newer ffmpeg), else the bundled copy.
            exe_bin = _exe_dir() / "bin"
            if (exe_bin / "ffmpeg.exe").exists():
                return exe_bin
            return RESOURCE_DIR / "bin"
        return PROJECT_DIR / "bin"

    def reload_overrides(self) -> bool:
        ov = read_json(self.overrides_path, {}) or {}
        changed = ov != self._overrides
        self._overrides = ov
        return changed

    def data(self) -> dict:
        return _deep_merge(self._base, self._overrides)

    def section(self, name: str) -> dict:
        return self.data().get(name, {})

    def get(self, dotted: str, default=None):
        return _walk(self.data(), dotted, default)

    def set_override(self, dotted: str, value) -> None:
        parts = dotted.split(".")
        cur = self._overrides
        for p in parts[:-1]:
            if not isinstance(cur.get(p), dict):
                cur[p] = {}
            cur = cur[p]
        cur[parts[-1]] = value
        atomic_write_json(self.overrides_path, self._overrides)

    def clear_override(self, dotted: str) -> None:
        parts = dotted.split(".")
        chain = []
        cur = self._overrides
        for p in parts[:-1]:
            if not isinstance(cur, dict) or p not in cur:
                return
            chain.append((cur, p))
            cur = cur[p]
        if isinstance(cur, dict):
            cur.pop(parts[-1], None)
        # prune empty dicts
        for parent, key in reversed(chain):
            if isinstance(parent.get(key), dict) and not parent[key]:
                parent.pop(key, None)
        atomic_write_json(self.overrides_path, self._overrides)


def media_path(cfg: Config, rel: str) -> Path:
    """Resolve a path stored in library.json (relative to media_dir unless absolute)."""
    p = Path(rel)
    if p.is_absolute():
        return p
    return cfg.media_dir / p
