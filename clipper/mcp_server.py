"""Minimal stateless MCP (Model Context Protocol) endpoint over Streamable HTTP.

Served by the existing dashboard HTTP server at POST /mcp. There is no extra
background process, thread or polling loop: the module is imported lazily on the
first MCP request and every request is handled on demand by the existing server.
Heavy tools (render / publish / TikTok Studio) refuse to run while cs2.exe is
running unless clips.render_in_game is enabled, so gameplay/performance is never
affected by default.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from . import APP_NAME, __version__, obs_config, obs_manager
from .ai_titles import generate_title
from .config import media_path
from .i18n import get_language, normalize_lang, set_language, t
from .media import RESOLUTIONS, highlight_segments, normalize_resolution as media_norm_resolution, output_dims
from .tiktok_pc import open_tiktok_studio
from .util import is_process_running, log

PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_PROTOCOLS = ("2024-11-05", "2025-03-26", "2025-06-18")
SERVER_NAME = "roundreel"

TOOL_DEFS: list[dict[str, Any]] = [
    {
        "name": "get_status",
        "description": "Get RoundReel status: CS2/OBS recording state, language, storage/quota and configured platforms.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "list_clips",
        "description": "List recent clips (newest first) with captions, renders, highlights and publish results.",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20}},
            "additionalProperties": False,
        },
    },
    {
        "name": "render_clip",
        "description": "Queue rendering a clip variant (or return the existing rendered URL). Blocked while CS2 is running unless render_in_game is enabled.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "format": {"type": "string", "enum": ["vertical", "horizontal"]},
                "audio": {"type": "string", "enum": ["game", "mic", "mix", "mix_music"]},
                "retry": {"type": "boolean", "default": False},
            },
            "required": ["id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "toggle_highlight",
        "description": "Enable/disable the tight per-kill highlight cut for a clip (clears cached renders so it re-renders).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "enabled": {"type": "boolean", "description": "Omit to toggle the current value."},
            },
            "required": ["id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "set_caption",
        "description": "Set the title/description of a clip (1-2200 characters).",
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "string"}, "caption": {"type": "string"}},
            "required": ["id", "caption"],
            "additionalProperties": False,
        },
    },
    {
        "name": "generate_title",
        "description": "Generate a clickbaiter title for a clip with the configured AI endpoint or the built-in generator (current app language).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "current": {"type": "string"},
                "context": {"type": "string"},
            },
            "required": ["id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "publish_clip",
        "description": "Queue publishing a clip to TikTok, Instagram or YouTube Shorts using configured API credentials. Ask the user before calling. Blocked while CS2 is running unless render_in_game is enabled.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "platform": {"type": "string", "enum": ["tiktok", "instagram", "youtube"]},
                "caption": {"type": "string"},
                "format": {"type": "string", "enum": ["vertical", "horizontal"]},
                "audio": {"type": "string", "enum": ["game", "mic", "mix", "mix_music"]},
            },
            "required": ["id", "platform"],
            "additionalProperties": False,
        },
    },
    {
        "name": "open_tiktok_studio",
        "description": "Render if needed, copy the caption, open TikTok Studio in the browser and reveal the clip in Explorer (no TikTok API needed). Ask the user before calling. Blocked while CS2 is running unless render_in_game is enabled.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "caption": {"type": "string"},
                "format": {"type": "string", "enum": ["vertical", "horizontal"]},
                "audio": {"type": "string", "enum": ["game", "mic", "mix", "mix_music"]},
            },
            "required": ["id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_settings",
        "description": "Get non-secret settings: language, microphone, capture mode, clip resolution, in-game rendering, recording toggles, storage limit, AI configuration flags, paths and platforms.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "update_settings",
        "description": "Update language (en/es/pt), microphone device id, capture mode, clip resolution, render_in_game, recording toggles (record_community/record_extra) and/or clip storage limit (GB). Mic/capture changes need OBS closed.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "language": {"type": "string", "enum": ["en", "es", "pt"]},
                "mic_device_id": {"type": "string"},
                "max_total_gb": {"type": "number", "minimum": 0, "maximum": 100000},
                "capture_mode": {"type": "string", "enum": ["game", "window", "display"]},
                "resolution": {"type": "string", "enum": ["1080p", "720p", "480p"]},
                "render_in_game": {"type": "boolean"},
                "record_community": {"type": "boolean"},
                "record_extra": {"type": "boolean"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "configure_ai",
        "description": "Configure optional AI title generation (OpenAI-compatible base URL, model and API key). API keys are never returned.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "api_base": {"type": "string"},
                "model": {"type": "string"},
                "api_key": {"type": "string"},
                "clear_key": {"type": "boolean"},
            },
            "additionalProperties": False,
        },
    },
]

TOOL_NAMES = {d["name"] for d in TOOL_DEFS}
VALID_FORMATS = ("vertical", "horizontal")
VALID_AUDIO = ("game", "mic", "mix", "mix_music")


class ToolError(Exception):
    pass


def _cs2_running(ctx) -> bool:
    return is_process_running(str(ctx.cfg.get("capture.game_exe", "cs2.exe") or "cs2.exe"))


def _render_in_game(ctx) -> bool:
    val = ctx.cfg.get("clips.render_in_game", False)
    if isinstance(val, str):
        return val.strip().lower() in ("1", "true", "yes", "on")
    return bool(val)


def _render_blocked(ctx) -> bool:
    """Rendering is blocked while CS2 runs unless clips.render_in_game is enabled."""
    return _cs2_running(ctx) and not _render_in_game(ctx)


def _clip_summary(c: dict, cfg) -> dict:
    variants = c.get("variants") or {}
    segs = highlight_segments(c, cfg.section("clips")) if c.get("highlight_cut") else None
    return {
        "id": c.get("id"),
        "title": c.get("title"),
        "kind": c.get("kind"),
        "kills_count": c.get("kills_count"),
        "headshots": c.get("headshots"),
        "weapon": c.get("weapon"),
        "map": c.get("map"),
        "mode": c.get("mode"),
        "score": c.get("score"),
        "round": c.get("round"),
        "duration": c.get("duration"),
        "created_at": c.get("created_at"),
        "highlight_cut": bool(c.get("highlight_cut")),
        "highlight_duration": round(sum(d for _, d in segs), 3) if segs else None,
        "caption": c.get("caption"),
        "audio": c.get("audio") or "mix",
        "format": c.get("format") or "vertical",
        "status": c.get("status"),
        "render_state": c.get("render_state"),
        "render_error": c.get("render_error"),
        "variants": {k: {"file": v.get("file"), "rendered_at": v.get("rendered_at"),
                         "width": v.get("width"), "height": v.get("height"),
                         "duration": v.get("duration"), "highlight_cut": bool(v.get("highlight_cut"))}
                     for k, v in variants.items()},
        "post_results": c.get("post_results") or {},
        "platforms": c.get("platforms") or [],
        "approved": bool(c.get("approved")),
        "source_deleted": bool(c.get("source_deleted")),
        "skipped": bool(c.get("skipped")),
    }


def _get_clip(ctx, clip_id) -> dict:
    cid = str(clip_id or "").strip()
    if not cid:
        raise ToolError("Missing clip id")
    clip = ctx.library.get_clip(cid)
    if clip is None:
        raise ToolError(t("api.clip_not_found"))
    return clip


def _fmt_audio(args: dict, clip: dict) -> tuple[str, str]:
    fmt = str(args.get("format") or clip.get("format") or "vertical")
    audio = str(args.get("audio") or clip.get("audio") or "mix")
    if fmt not in VALID_FORMATS:
        raise ToolError(f"Invalid format '{fmt}'. Use vertical or horizontal.")
    if audio not in VALID_AUDIO:
        raise ToolError(f"Invalid audio '{audio}'. Use game, mic, mix or mix_music.")
    return fmt, audio


def _tool_get_status(ctx, args: dict) -> Any:
    cfg = ctx.cfg
    engine = ctx.engine.get_status() if getattr(ctx, "engine", None) is not None else {}
    worker = {
        "pending": ctx.worker.pending() if getattr(ctx, "worker", None) is not None else 0,
        "current": ctx.worker.current() if getattr(ctx, "worker", None) is not None else None,
    }
    plats = ctx.platform_cache.get(force=False) if getattr(ctx, "platform_cache", None) is not None else {}
    platforms = {
        name: {"configured": bool(info.get("configured")),
               "mode": info.get("mode", ""),
               "detail": info.get("detail", "")}
        for name, info in (plats or {}).items()
    }
    return {
        "app": APP_NAME,
        "version": __version__,
        "language": get_language(),
        "engine": engine,
        "worker": worker,
        "quota": ctx.quota_info() if hasattr(ctx, "quota_info") else {},
        "storage": {
            "media_dir": str(cfg.media_dir),
            "clips_dir": str(cfg.clips_dir),
            "sessions_dir": str(cfg.sessions_dir),
            "data_dir": str(cfg.data_dir),
        },
        "platforms": platforms,
        "render_in_game": _render_in_game(ctx),
        "rendering_blocked_while_cs2_running": _render_blocked(ctx),
    }


def _tool_list_clips(ctx, args: dict) -> Any:
    try:
        limit = int(args.get("limit", 20))
    except (TypeError, ValueError):
        limit = 20
    limit = max(1, min(100, limit))
    clips = sorted(ctx.library.all_clips(), key=lambda c: float(c.get("created_at") or 0),
                   reverse=True)[:limit]
    return {"count": len(clips), "clips": [_clip_summary(c, ctx.cfg) for c in clips]}


def _tool_render_clip(ctx, args: dict) -> Any:
    if _render_blocked(ctx):
        raise ToolError(t("api.cs2_running_render_blocked"))
    clip = _get_clip(ctx, args.get("id"))
    clip_id = clip["id"]
    fmt, audio = _fmt_audio(args, clip)
    cfg = ctx.cfg
    key = f"{fmt}:{audio}"
    var = (clip.get("variants") or {}).get(key)
    if var:
        p = media_path(cfg, var.get("file", ""))
        ew, eh, _ = output_dims(cfg.section("clips"), fmt)
        fresh = (var.get("width") == ew and var.get("height") == eh
                 and bool(var.get("highlight_cut")) == bool(clip.get("highlight_cut")))
        if p.exists() and fresh:
            return {"ready": True, "id": clip_id, "key": key, "url": "/media/" + var["file"],
                    "rendered_at": var.get("rendered_at")}
    if clip.get("render_state") == "error" and args.get("retry") is not True:
        return {"ready": False, "id": clip_id, "key": key,
                "error": clip.get("render_error") or t("api.render_failed_default")}
    rec = clip.get("recording")
    if not rec or not media_path(cfg, rec).exists():
        raise ToolError(t("api.recording_unavailable"))
    ctx.worker.request_render(clip_id, fmt, audio)
    return {"ready": False, "queued": True, "id": clip_id, "key": key,
            "note": "Rendering queued. Poll list_clips/get_status until variants[key] exists."}


def _tool_toggle_highlight(ctx, args: dict) -> Any:
    clip = _get_clip(ctx, args.get("id"))
    clip_id = clip["id"]
    enabled = args.get("enabled")
    enabled = (not bool(clip.get("highlight_cut"))) if enabled is None else bool(enabled)

    def _mut(c: dict):
        c["highlight_cut"] = enabled
        c["variants"] = {}
        c["render_state"] = None
        c["render_error"] = None

    clip = ctx.library.mutate_clip(clip_id, _mut) or clip
    clip_dir = Path(ctx.cfg.clips_dir) / clip_id
    try:
        if clip_dir.is_dir():
            for pattern in ("*.mp4", "*.part.mp4"):
                for f in clip_dir.glob(pattern):
                    try:
                        f.unlink()
                    except OSError:
                        pass
    except OSError:
        pass
    ctx.library.add_history(clip_id, "highlight_cut", enabled=enabled)
    segs = highlight_segments(clip, ctx.cfg.section("clips")) if enabled else None
    return {"id": clip_id, "highlight_cut": enabled,
            "highlight_duration": round(sum(d for _, d in segs), 3) if segs else None}


def _tool_set_caption(ctx, args: dict) -> Any:
    clip = _get_clip(ctx, args.get("id"))
    caption = str(args.get("caption") or "").strip()[:2200]
    if not caption:
        raise ToolError(t("api.caption_required"))
    updated = ctx.library.update_clip(clip["id"], caption=caption)
    return {"id": clip["id"], "caption": updated.get("caption") if updated else caption,
            "status": updated.get("status") if updated else None}


def _tool_generate_title(ctx, args: dict) -> Any:
    clip = _get_clip(ctx, args.get("id"))
    current = str(args.get("current") or clip.get("caption") or "")
    extra = str(args.get("context") or "").strip()[:300]
    res = generate_title(ctx.cfg, clip, current=current, context=extra or None)
    return {"id": clip["id"], "caption": res.get("caption"), "source": res.get("source")}


def _tool_publish_clip(ctx, args: dict) -> Any:
    if _render_blocked(ctx):
        raise ToolError(t("api.cs2_running_render_blocked"))
    clip = _get_clip(ctx, args.get("id"))
    clip_id = clip["id"]
    platform = str(args.get("platform") or "").strip().lower()
    if platform not in ("tiktok", "instagram", "youtube"):
        raise ToolError(t("api.platform_invalid"))
    fmt, audio = _fmt_audio(args, clip)
    caption = str(args.get("caption") or "").strip()[:2200] or str(clip.get("caption") or "")
    if not caption:
        raise ToolError(t("api.title_required_publish"))

    def _mut(c: dict):
        c["caption"] = caption
        c["audio"] = audio
        c["format"] = fmt
        plats = list(c.get("platforms") or [])
        if platform not in plats:
            plats.append(platform)
        c["platforms"] = plats
        c["approved"] = True
        c.setdefault("post_results", {})[platform] = {"status": "pending", "at": time.time()}

    ctx.library.mutate_clip(clip_id, _mut)
    ctx.worker.enqueue({"type": "publish", "clip_id": clip_id, "platform": platform,
                        "format": fmt, "audio": audio, "caption": caption})
    return {"queued": True, "id": clip_id, "platform": platform,
            "note": "Upload queued. Poll list_clips post_results[platform].status until posted/failed/not_configured."}


def _tool_open_tiktok_studio(ctx, args: dict) -> Any:
    if _render_blocked(ctx):
        raise ToolError(t("api.cs2_running_render_blocked"))
    clip = _get_clip(ctx, args.get("id"))
    clip_id = clip["id"]
    fmt, audio = _fmt_audio(args, clip)
    caption = str(args.get("caption") or "").strip()[:2200] or str(clip.get("caption") or "")
    if not caption:
        raise ToolError(t("api.title_required_studio"))

    def _mut(c: dict):
        c["caption"] = caption
        c["audio"] = audio
        c["format"] = fmt

    ctx.library.mutate_clip(clip_id, _mut)
    clip = ctx.library.get_clip(clip_id) or clip
    var = (clip.get("variants") or {}).get(f"{fmt}:{audio}")
    if var:
        video = media_path(ctx.cfg, var.get("file", ""))
        if video.exists():
            res = open_tiktok_studio(video, caption)
            ctx.library.add_history(clip_id, "tiktok_studio", platform="tiktok",
                                    file=str(video), clipboard=bool(res.get("clipboard")))
            return {"opened": True, "id": clip_id, "caption": caption, **res}
    ctx.worker.enqueue({"type": "studio", "clip_id": clip_id, "format": fmt,
                        "audio": audio, "caption": caption})
    return {"opened": False, "queued": True, "id": clip_id,
            "note": "Rendering queued; TikTok Studio will open when ready."}


def _settings_payload(ctx) -> dict:
    cfg = ctx.cfg
    sel = obs_config.resolve_mic_device_id(cfg)
    try:
        plats = ctx.integrations_payload() if hasattr(ctx, "integrations_payload") else {}
    except Exception:
        plats = {}
    return {
        "language": get_language(),
        "languages": ["en", "es", "pt"],
        "mic_device_id": sel,
        "mic_name": obs_config.mic_device_name(sel),
        "mics": obs_config.list_capture_devices(),
        "capture_mode": obs_config.normalize_capture_mode(cfg.get("obs.capture_mode", "game")),
        "resolution": media_norm_resolution(cfg.get("clips.resolution", "1080p")),
        "resolutions": ["1080p", "720p", "480p"],
        "render_in_game": _render_in_game(ctx),
        "record_community": bool(cfg.get("capture.record_community", False)),
        "record_extra": bool(cfg.get("capture.record_extra", False)),
        "clip_modes": list(cfg.get("capture.clip_modes", []) or []),
        "max_total_gb": float(cfg.get("clips.max_total_gb", 0) or 0),
        "media_dir": str(cfg.media_dir),
        "clips_dir": str(cfg.clips_dir),
        "sessions_dir": str(cfg.sessions_dir),
        "data_dir": str(cfg.data_dir),
        "obs": {"profile": str(cfg.get("obs.profile", "RoundReel")),
                "collection": str(cfg.get("obs.collection", "RoundReel"))},
        "ai": plats.get("ai", {}),
        "platforms": plats.get("platforms", {}),
    }


def _tool_get_settings(ctx, args: dict) -> Any:
    return _settings_payload(ctx)


def _tool_update_settings(ctx, args: dict) -> Any:
    cfg = ctx.cfg
    changed: dict[str, Any] = {}
    if "language" in args:
        old = get_language()
        lang = normalize_lang(args.get("language"))
        cfg.set_override("app.language", lang)
        set_language(lang)
        if lang != old and hasattr(ctx, "refresh_platform_status"):
            try:
                ctx.refresh_platform_status()
            except Exception:
                pass
        changed["language"] = lang
    if "max_total_gb" in args:
        try:
            v = float(args.get("max_total_gb"))
        except (TypeError, ValueError):
            raise ToolError(t("api.invalid_number"))
        if v != v or v < 0 or v == float("inf"):
            raise ToolError(t("api.limit_nonneg"))
        v = min(v, 100000.0)
        cfg.set_override("clips.max_total_gb", round(v, 2))
        if getattr(ctx, "worker", None) is not None:
            ctx.worker.enqueue({"type": "quota"})
        changed["max_total_gb"] = v
    mic_flags: dict[str, Any] = {}
    if "capture_mode" in args:
        cap = obs_config.normalize_capture_mode(args.get("capture_mode"))
        if str(args.get("capture_mode") or "").strip().lower() not in obs_config.CAPTURE_MODES:
            raise ToolError(t("api.invalid_capture"))
        old_cap = obs_config.normalize_capture_mode(cfg.get("obs.capture_mode", "game"))
        cfg.set_override("obs.capture_mode", cap)
        changed["capture_mode"] = cap
        if cap == old_cap:
            mic_flags["capture_applied"] = False
            mic_flags["capture_changed"] = False
        elif obs_manager.obs_is_running(cfg):
            mic_flags["capture_needs_obs_restart"] = True
        else:
            try:
                exists, cap_changed, _m = obs_config.sync_capture_to_scene(cfg)
                if not exists:
                    obs_config.install_obs_config(cfg)
                    exists = True
                mic_flags["capture_applied"] = bool(exists)
                mic_flags["capture_changed"] = bool(cap_changed)
            except Exception as e:
                mic_flags["capture_applied"] = False
                mic_flags["capture_error"] = str(e)
    if "mic_device_id" in args:
        mic = str(args.get("mic_device_id") or "").strip()
        if mic != obs_config.MIC_DEFAULT and not obs_config._MIC_ENDPOINT_RE.match(mic):
            raise ToolError(t("api.invalid_mic"))
        old_mic = obs_config.resolve_mic_device_id(cfg)
        new_mic = mic or obs_config.MIC_DEFAULT
        cfg.set_override("obs.mic_device_id", new_mic)
        changed["mic_device_id"] = obs_config.resolve_mic_device_id(cfg)
        if new_mic == old_mic:
            mic_flags["mic_applied"] = False
            mic_flags["mic_changed"] = False
        elif obs_manager.obs_is_running(cfg):
            mic_flags["mic_needs_obs_restart"] = True
            mic_flags["mic_applied"] = False
        else:
            try:
                exists, changed_mic, _want = obs_config.sync_mic_to_scene(cfg)
                if not exists:
                    obs_config.install_obs_config(cfg)
                    exists = True
                mic_flags["mic_applied"] = bool(exists)
                mic_flags["mic_changed"] = bool(changed_mic)
            except Exception as e:
                mic_flags["mic_applied"] = False
                mic_flags["mic_error"] = str(e)
    if "resolution" in args:
        res = str(args.get("resolution") or "").strip().lower()
        if res not in RESOLUTIONS:
            raise ToolError(t("api.invalid_resolution"))
        cfg.set_override("clips.resolution", res)
        changed["resolution"] = res
    for key, cfg_key in (("render_in_game", "clips.render_in_game"),
                         ("record_community", "capture.record_community"),
                         ("record_extra", "capture.record_extra")):
        if key in args:
            raw = args.get(key)
            if isinstance(raw, bool):
                val = raw
            elif isinstance(raw, (int, float)):
                val = bool(raw)
            elif isinstance(raw, str) and raw.strip().lower() in ("1", "true", "yes", "on", "0", "false", "no", "off"):
                val = raw.strip().lower() in ("1", "true", "yes", "on")
            else:
                raise ToolError(f"{key} must be a boolean")
            cfg.set_override(cfg_key, val)
            changed[key] = val
    out = {"ok": True, "changed": changed, **mic_flags}
    out["settings"] = _settings_payload(ctx)
    return out


def _tool_configure_ai(ctx, args: dict) -> Any:
    cfg = ctx.cfg
    if "api_base" in args:
        base = str(args.get("api_base") or "").strip()
        if base and not (base.startswith("http://") or base.startswith("https://")):
            raise ToolError(t("api.invalid_ai_base"))
        if len(base) > 500:
            raise ToolError("api_base is too long")
        cfg.set_override("ai.api_base", base)
    if "model" in args:
        model = str(args.get("model") or "").strip()
        if len(model) > 200:
            raise ToolError("model is too long")
        cfg.set_override("ai.model", model)
    key = str(args.get("api_key") or "").strip()
    if key:
        if len(key) > 500:
            raise ToolError("api_key is too long")
        cfg.set_override("ai.api_key", key)
    elif args.get("clear_key"):
        cfg.set_override("ai.api_key", "")
    try:
        ai = ctx.integrations_payload().get("ai", {})
    except Exception:
        ai = {}
    return {"ok": True, "ai": ai, "note": "API keys are write-only and never returned."}


HANDLERS = {
    "get_status": _tool_get_status,
    "list_clips": _tool_list_clips,
    "render_clip": _tool_render_clip,
    "toggle_highlight": _tool_toggle_highlight,
    "set_caption": _tool_set_caption,
    "generate_title": _tool_generate_title,
    "publish_clip": _tool_publish_clip,
    "open_tiktok_studio": _tool_open_tiktok_studio,
    "get_settings": _tool_get_settings,
    "update_settings": _tool_update_settings,
    "configure_ai": _tool_configure_ai,
}


def _rpc_error(mid, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def _tool_result(value: Any) -> dict:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)
    return {"content": [{"type": "text", "text": text}], "isError": False}


def _tool_error(message: str) -> dict:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def handle_rpc(ctx, message: Any) -> dict | None:
    """Handle one JSON-RPC MCP message. Returns None for notifications (HTTP 202)."""
    if not isinstance(message, dict):
        return _rpc_error(None, -32600, "Invalid Request")
    method = message.get("method")
    has_id = "id" in message
    mid = message.get("id")
    if not method:
        if not has_id:
            return None
        return _rpc_error(mid, -32600, "Invalid Request")

    if method == "initialize":
        params = message.get("params") or {}
        req_version = str(params.get("protocolVersion") or PROTOCOL_VERSION)
        version = req_version if req_version in SUPPORTED_PROTOCOLS else PROTOCOL_VERSION
        result: Any = {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": __version__},
        }
    elif method.startswith("notifications/"):
        return None
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOL_DEFS}
    elif method == "resources/list":
        result = {"resources": []}
    elif method == "prompts/list":
        result = {"prompts": []}
    elif method == "tools/call":
        params = message.get("params") or {}
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            args = {}
        if name not in HANDLERS:
            if not has_id:
                return None
            return _rpc_error(mid, -32602, f"Unknown tool: {name}")
        try:
            value = HANDLERS[name](ctx, args)
            result = _tool_result(value)
        except ToolError as e:
            result = _tool_error(str(e))
        except Exception as e:
            log.exception("MCP tool %s failed", name)
            result = _tool_error(f"Tool error: {e}")
    else:
        if not has_id:
            return None
        return _rpc_error(mid, -32601, f"Method not found: {method}")

    if not has_id:
        return None
    return {"jsonrpc": "2.0", "id": mid, "result": result}
