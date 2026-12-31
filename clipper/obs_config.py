"""Generate the dedicated OBS profile + scene collection used for clean CS2 capture.

Files written (while OBS is closed):
  %APPDATA%/obs-studio/basic/profiles/<profile>/basic.ini
  %APPDATA%/obs-studio/basic/profiles/<profile>/recordEncoder.json
  %APPDATA%/obs-studio/basic/scenes/<collection>.json
  %APPDATA%/obs-studio/plugin_config/obs-websocket/config.json  (enables the WebSocket server)

Scene layout:
  - Game Capture (cs2.exe window) -> 1920x1080 @ 60 fps, stretched to fill the canvas
  - CS2 Game Audio (Application Audio Capture on cs2.exe) -> routed to Track 1 only
  - Microphone (selectable input device, with noise/compressor/limiter filters) -> Track 2 only
  - Desktop Audio + Mic/Aux global devices disabled
Recording: Advanced output, MKV, multiple audio tracks (3 = tracks 1+2), AMD hardware H.264 (AMF),
CQP 20, 2 second keyframes so clips can be cut quickly.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import uuid
from pathlib import Path

from .i18n import t
from .util import atomic_write_text, log, read_json

PREV_VER = 553648131  # OBS config version tag (same as the user's existing files)


_CONFIG_DIR_OVERRIDE: Path | None = None


def set_obs_config_dir(path: str | Path | None) -> None:
    """Point all OBS config helpers at a specific config dir (managed portable OBS).

    None = the user's normal %APPDATA%\\obs-studio (legacy/system OBS mode).
    """
    global _CONFIG_DIR_OVERRIDE
    _CONFIG_DIR_OVERRIDE = Path(path) if path else None


def obs_config_dir() -> Path:
    if _CONFIG_DIR_OVERRIDE is not None:
        return _CONFIG_DIR_OVERRIDE
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "obs-studio"


def _esc(path: str) -> str:
    """Escape a Windows path for OBS' INI files."""
    return str(path).replace("\\", "\\\\")


# --------------------------------------------------------------------------- #
# basic.ini
# --------------------------------------------------------------------------- #
def build_basic_ini(profile_name: str, recording_dir: str, *, fps: int = 60,
                    audio_bitrate: int = 192, canvas: tuple[int, int] = (1920, 1080),
                    keyframe_sec: int = 2, rec_encoder: str = "h264_texture_amf") -> str:
    rec = _esc(recording_dir)
    cx, cy = canvas
    return f"""[General]
Name={profile_name}

[Output]
Mode=Advanced
FilenameFormatting=CS2_%CCYY-%MM-%DD_%hh-%mm-%ss
DelayEnable=false
DelaySec=20
DelayPreserve=true
Reconnect=true
RetryDelay=2
MaxRetries=25
BindIP=default
IPFamily=IPv4+IPv6
NewSocketLoopEnable=false
LowLatencyEnable=false

[Stream1]
IgnoreRecommended=false
EnableMultitrackVideo=false
MultitrackVideoMaximumAggregateBitrateAuto=true
MultitrackVideoMaximumVideoTracksAuto=true

[SimpleOutput]
FilePath={rec}
RecFormat2=mkv
VBitrate=6000
ABitrate=160
Preset=veryfast
NVENCPreset2=p5
RecQuality=Stream
RecRB=false
RecRBTime=20
RecRBSize=512
RecRBPrefix=Replay
StreamAudioEncoder=aac
RecAudioEncoder=aac
RecTracks=1
StreamEncoder=amd
RecEncoder=amd
UseAdvanced=false
AMDPreset=quality

[AdvOut]
ApplyServiceSettings=true
UseRescale=false
TrackIndex=1
VodTrackIndex=2
Encoder=obs_x264
RecType=Standard
RecFilePath={rec}
RecFormat2=mkv
RecUseRescale=false
RecTracks=3
RecEncoder={rec_encoder}
RecRB=false
RecRBTime=20
RecRBSize=512
FLVTrack=1
StreamMultiTrackAudioMixes=1
FFOutputToFile=true
FFFilePath={rec}
FFVBitrate=6000
FFVGOPSize=250
FFUseRescale=false
FFIgnoreCompat=false
FFABitrate=160
FFAudioMixes=1
Track1Bitrate={audio_bitrate}
Track2Bitrate={audio_bitrate}
Track3Bitrate=160
Track4Bitrate=160
Track5Bitrate=160
Track6Bitrate=160
RecSplitFile=false
RecSplitFileTime=0
RecSplitFileSize=0
RecSplitFileType=Time
AudioEncoder=ffmpeg_aac
RecAudioEncoder=ffmpeg_aac
RescaleRes=1920x1080
RecRescaleRes={cx}x{cy}
RecRescaleFilter=2
FFFormat=
FFFormatMimeType=
FFRescaleRes=1920x1080
FFVEncoderId=0
FFVEncoder=
FFAEncoderId=0
FFAEncoder=
FFExtension=mp4

[Video]
BaseCX={cx}
BaseCY={cy}
OutputCX={cx}
OutputCY={cy}
FPSType=0
FPSCommon={fps}
FPSInt=30
FPSNum=30
FPSDen=1
ScaleType=bicubic
ColorFormat=NV12
ColorSpace=709
ColorRange=Partial
SdrWhiteLevel=300
HdrNominalPeakLevel=1000

[Audio]
SampleRate=48000
ChannelSetup=Stereo
MonitoringDeviceId=default
MonitoringDeviceName=Default
MeterDecayRate=23.53
PeakMeterType=0
"""


def detect_gpu_vendor() -> str:
    """Best-effort GPU vendor detection from the Windows display adapter registry."""
    try:
        import winreg
        path = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        names: list[str] = []
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as root:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                if not sub.isdigit():
                    continue
                try:
                    with winreg.OpenKey(root, sub) as k:
                        desc = str(winreg.QueryValueEx(k, "DriverDesc")[0] or "")
                        if desc:
                            names.append(desc.lower())
                except OSError:
                    pass
        blob = " ".join(names)
        if "nvidia" in blob:
            return "nvidia"
        if "amd" in blob or "radeon" in blob:
            return "amd"
        if "intel" in blob:
            return "intel"
    except Exception:
        pass
    return ""


def pick_obs_encoder(vendor: str | None = None) -> str:
    """Choose a hardware encoder that exists in this OBS install; x264 is the safe fallback."""
    v = (vendor if vendor is not None else detect_gpu_vendor()).lower()
    if v == "amd":
        return "h264_texture_amf"
    if v == "nvidia":
        return "jim_nvenc"
    if v == "intel":
        return "obs_qsv11_v2"
    return "obs_x264"


def build_record_encoder_json(cqp: int = 20, keyint_sec: int = 2,
                              encoder: str = "h264_texture_amf") -> dict:
    """Settings for the recording encoder (matching the encoder id in basic.ini)."""
    enc = (encoder or "").lower()
    if enc == "h264_texture_amf":
        return {
            "rate_control": "CQP",
            "cqp": cqp,
            "keyint_sec": keyint_sec,
            "preset": "quality",
            "profile": "high",
            "bf": 2,
        }
    if enc in ("jim_nvenc", "ffmpeg_nvenc", "h264_nvenc"):
        return {
            "rate_control": "CQP",
            "cqp": cqp,
            "keyint_sec": keyint_sec,
            "preset": "p5",
            "profile": "high",
            "bf": 2,
        }
    if enc in ("obs_qsv11_v2", "obs_qsv11", "h264_qsv"):
        return {
            "rate_control": "CQP",
            "cqp": cqp,
            "keyint_sec": keyint_sec,
            "preset": "medium",
            "profile": "high",
        }
    # obs_x264 / software fallback
    return {
        "rate_control": "CRF",
        "crf": cqp,
        "keyint_sec": keyint_sec,
        "preset": "veryfast",
        "profile": "high",
    }


# --------------------------------------------------------------------------- #
# Scene collection
# --------------------------------------------------------------------------- #
def _base_source(name: str, source_id: str, settings: dict, *, mixer_mask: int,
                 enabled: bool = True, filters: list | None = None, uid: str | None = None) -> dict:
    return {
        "prev_ver": PREV_VER,
        "name": name,
        "uuid": uid or str(uuid.uuid4()),
        "id": source_id,
        "versioned_id": source_id,
        "settings": settings,
        "mixers": mixer_mask,
        "sync": 0,
        "flags": 0,
        "volume": 1.0,
        "balance": 0.5,
        "enabled": enabled,
        "muted": False,
        "push-to-mute": False,
        "push-to-mute-delay": 0,
        "push-to-talk": False,
        "push-to-talk-delay": 0,
        "hotkeys": {
            "libobs.mute": [],
            "libobs.unmute": [],
            "libobs.monitor-on": [],
            "libobs.monitor-off": [],
            "libobs.push-to-mute": [],
            "libobs.push-to-talk": [],
        },
        "deinterlace_mode": 0,
        "deinterlace_field_order": 0,
        "monitoring_type": 0,
        "monitoring_enabled": False,
        "private_settings": {},
        "filters": filters or [],
    }


def _filter(name: str, filter_id: str, settings: dict, versioned_id: str | None = None) -> dict:
    return {
        "prev_ver": PREV_VER, "name": name, "uuid": str(uuid.uuid4()), "id": filter_id,
        "versioned_id": versioned_id or filter_id, "settings": settings, "mixers": 0, "sync": 0,
        "flags": 0, "volume": 1.0, "balance": 0.5, "enabled": True, "muted": False,
        "push-to-mute": False, "push-to-mute-delay": 0, "push-to-talk": False,
        "push-to-talk-delay": 0, "hotkeys": {}, "deinterlace_mode": 0,
        "deinterlace_field_order": 0, "monitoring_type": 0, "monitoring_enabled": False,
        "private_settings": {},
    }


def _mic_filters() -> list:
    """Mic processing for quiet headset/desktop mics.

    No noise gate: a gate with a high threshold produced digital silence for soft speech
    (the mic disappeared from clips). Instead: noise suppression -> compressor with makeup
    gain -> limiter.
    """
    return [
        _filter("Noise Suppression", "noise_suppress_filter", {}, "noise_suppress_filter_v2"),
        # OBS has no compressor_filter_v2 / limiter_filter_v2 ids: use the regular ids.
        _filter("Compressor", "compressor_filter",
                {"ratio": 3.0, "attack_time": 4, "release_time": 150, "output_gain": 10.0}),
        _filter("Limiter", "limiter_filter", {"threshold": -3.0}),
    ]


CAPTURE_MODES = ("game", "window", "display")


def normalize_capture_mode(value) -> str:
    v = str(value or "game").strip().lower()
    return v if v in CAPTURE_MODES else "game"


def primary_monitor_id() -> str:
    """Device name of the primary display (e.g. \\\\.\\DISPLAY1) for OBS Display Capture."""
    try:
        import ctypes
        from ctypes import wintypes

        class DISPLAY_DEVICEW(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("DeviceName", wintypes.WCHAR * 32),
                ("DeviceString", wintypes.WCHAR * 128),
                ("StateFlags", wintypes.DWORD),
                ("DeviceID", wintypes.WCHAR * 128),
                ("DeviceKey", wintypes.WCHAR * 128),
            ]

        user32 = ctypes.windll.user32
        user32.EnumDisplayDevicesW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD,
                                              ctypes.POINTER(DISPLAY_DEVICEW), wintypes.DWORD]
        user32.EnumDisplayDevicesW.restype = wintypes.BOOL
        first = ""
        for i in range(16):
            dd = DISPLAY_DEVICEW()
            dd.cb = ctypes.sizeof(DISPLAY_DEVICEW)
            if not user32.EnumDisplayDevicesW(None, i, ctypes.byref(dd), 0):
                break
            if not (int(dd.StateFlags) & 0x1):  # DISPLAY_DEVICE_ACTIVE
                continue
            name = str(dd.DeviceName or "")
            if not name:
                continue
            if int(dd.StateFlags) & 0x4:  # DISPLAY_DEVICE_PRIMARY_DEVICE
                return name
            if not first:
                first = name
        return first or "\\\\.\\DISPLAY1"
    except Exception:
        return "\\\\.\\DISPLAY1"


def video_source_spec(capture_mode: str = "game",
                      game_window: str = "Counter-Strike 2:SDL_app:cs2.exe") -> dict:
    """OBS source descriptor for the selected video capture mode."""
    mode = normalize_capture_mode(capture_mode)
    if mode == "display":
        return {
            "mode": "display",
            "name": "Display Capture",
            "id": "monitor_capture",
            "settings": {
                "monitor_id": primary_monitor_id(),
                "method": 0,  # auto (DXGI/WGC pick)
                "capture_cursor": False,
                "force_sdr": False,
            },
        }
    if mode == "window":
        return {
            "mode": "window",
            "name": "Window Capture",
            "id": "window_capture",
            "settings": {
                "window": game_window,
                "priority": 2,
                "method": 0,  # auto (WGC when available)
                "client_area": True,
                "compatibility": False,
                "capture_audio": False,
            },
        }
    return {
        "mode": "game",
        "name": "Game Capture",
        "id": "game_capture",
        "settings": {
            "window": game_window,
            "capture_mode": "window",
            "priority": 2,
            "anti_cheat_hook": True,
            "sli_compatibility": False,
            "capture_cursor": False,
        },
    }


def build_scene_collection(name: str, *, game_window: str = "Counter-Strike 2:SDL_app:cs2.exe",
                           mic_device_id: str = "default", canvas: tuple[int, int] = (1920, 1080),
                           capture_mode: str = "game") -> dict:
    """Application audio capture is matched by executable (priority 2 = WINDOW_PRIORITY_EXE)."""
    cx, cy = canvas
    sources: list[dict] = []
    vspec = video_source_spec(capture_mode, game_window)
    # 1) Video capture of the game, stretched onto the canvas (handles 4:3 stretched CS2 too)
    game_capture_uuid = str(uuid.uuid4())
    game_audio_uuid = str(uuid.uuid4())
    mic_uuid = str(uuid.uuid4())
    sources.append(_base_source(
        vspec["name"], vspec["id"], dict(vspec["settings"]),
        mixer_mask=0, uid=game_capture_uuid,
    ))

    # 2) Audio: game only -> Track 1 (mixer mask 1)
    sources.append(_base_source(
        "CS2 Game Audio", "wasapi_process_output_capture",
        {"window": game_window, "priority": 2},
        mixer_mask=1, uid=game_audio_uuid,
    ))

    # 3) Audio: microphone -> Track 2 (mixer mask 2)
    sources.append(_base_source(
        "Microphone", "wasapi_input_capture",
        {"device_id": mic_device_id},
        mixer_mask=2, filters=_mic_filters(), uid=mic_uuid,
    ))

    # 4) Scene. NOTE: audio sources MUST be scene items too, otherwise OBS drops them when it
    # saves the collection on exit (that's also how OBS itself stores them when added via the UI).
    def audio_item(name: str, source_uuid: str, item_id: int) -> dict:
        return {
            "name": name,
            "source_uuid": source_uuid,
            "visible": True,
            "locked": False,
            "rot": 0.0,
            "scale_ref": {"x": 0.0, "y": 0.0},
            "align": 5,
            "bounds_type": 0,
            "bounds_align": 0,
            "bounds_crop": False,
            "crop_left": 0, "crop_top": 0, "crop_right": 0, "crop_bottom": 0,
            "id": item_id,
            "group_item_backup": False,
            "pos": {"x": 0.0, "y": 0.0},
            "pos_rel": {"x": 0.0, "y": 0.0},
            "scale": {"x": 1.0, "y": 1.0},
            "scale_rel": {"x": 1.0, "y": 1.0},
            "bounds": {"x": 0.0, "y": 0.0},
            "bounds_rel": {"x": 0.0, "y": 0.0},
            "scale_filter": "disable",
            "blend_method": "default",
            "blend_type": "normal",
            "show_transition": {"duration": 300},
            "hide_transition": {"duration": 300},
            "private_settings": {},
        }

    scene_items = [{
        "name": vspec["name"],
        "source_uuid": game_capture_uuid,
        "visible": True,
        "locked": False,
        "rot": 0.0,
        "scale_ref": {"x": float(cx), "y": float(cy)},
        "align": 5,
        "bounds_type": 1,  # stretch to bounds -> fills 1920x1080 no matter the game's internal resolution
        "bounds_align": 0,
        "bounds_crop": False,
        "crop_left": 0, "crop_top": 0, "crop_right": 0, "crop_bottom": 0,
        "id": 1,
        "group_item_backup": False,
        "pos": {"x": 0.0, "y": 0.0},
        "pos_rel": {"x": -1.7777777910232544, "y": -1.0},
        "scale": {"x": 1.0, "y": 1.0},
        "scale_rel": {"x": 1.0, "y": 1.0},
        "bounds": {"x": float(cx), "y": float(cy)},
        "bounds_rel": {"x": 3.555555582046509, "y": 2.0},
        "scale_filter": "bicubic",
        "blend_method": "default",
        "blend_type": "normal",
        "show_transition": {"duration": 300},
        "hide_transition": {"duration": 300},
        "private_settings": {},
    }, audio_item("CS2 Game Audio", game_audio_uuid, 2), audio_item("Microphone", mic_uuid, 3)]
    scene = _base_source(
        "CS2", "scene",
        {"id_counter": 3, "custom_size": False, "items": scene_items},
        mixer_mask=0,
    )
    scene["hotkeys"] = {}
    sources.append(scene)

    # Global audio devices explicitly disabled so nothing else leaks into the tracks.
    desktop = _base_source("Desktop Audio", "wasapi_output_capture", {"device_id": "disabled"}, mixer_mask=0, enabled=False)
    aux = _base_source("Mic/Aux", "wasapi_input_capture", {"device_id": "disabled"}, mixer_mask=0, enabled=False)
    desktop["hotkeys"] = {"libobs.mute": [], "libobs.unmute": [], "libobs.monitor-on": [], "libobs.monitor-off": [], "libobs.push-to-mute": [], "libobs.push-to-talk": []}
    aux["hotkeys"] = copy.deepcopy(desktop["hotkeys"])

    return {
        "name": name,
        "DesktopAudioDevice1": desktop,
        "AuxAudioDevice1": aux,
        "sources": sources,
        "groups": [],
        "scene_order": [{"name": "CS2"}],
        "current_scene": "CS2",
        "current_program_scene": "CS2",
        "canvases": None,
        "current_transition": "Fade",
        "transition_duration": 300,
        "transitions": [],
        "quick_transitions": [],
        "saved_projectors": [],
        "preview_locked": False,
        "scaling_enabled": False,
        "scaling_level": -17,
        "scaling_off_x": 0.0,
        "scaling_off_y": 0.0,
        "virtual-camera": {"type2": 3},
        "modules": {
            "scripts-tool": [],
            "output-timer": {"streamTimerHours": 0, "streamTimerMinutes": 0, "streamTimerSeconds": 30,
                             "recordTimerHours": 0, "recordTimerMinutes": 0, "recordTimerSeconds": 30,
                             "autoStartStreamTimer": False, "autoStartRecordTimer": False, "pauseRecordTimer": True},
            "auto-scene-switcher": {"interval": 300, "non_matching_scene": "", "switch_if_not_matching": False,
                                    "active": False, "switches": []},
            "captions": {"source": "", "enabled": False, "lang_id": 1033, "provider": "mssapi"},
        },
        "resolution": {"x": cx, "y": cy},
        "version": 2,
    }


# --------------------------------------------------------------------------- #
# WebSocket server config
# --------------------------------------------------------------------------- #
def obs_ws_config_path() -> Path:
    return obs_config_dir() / "plugin_config" / "obs-websocket" / "config.json"


def read_obs_ws_config() -> dict:
    default = {"alerts_enabled": False, "auth_required": True, "first_load": False,
               "server_enabled": False, "server_password": "", "server_port": 4455}
    data = read_json(obs_ws_config_path(), {}) or {}
    out = dict(default)
    out.update({k: v for k, v in data.items() if k in default})
    return out


def ensure_obs_ws_enabled() -> dict:
    """Enable the built-in WebSocket server (keeps the existing password/port)."""
    path = obs_ws_config_path()
    cfg = read_json(path, None)
    if cfg is None:
        cfg = {"alerts_enabled": False, "auth_required": True, "first_load": False,
               "server_enabled": True, "server_password": uuid.uuid4().hex[:16], "server_port": 4455}
    cfg["server_enabled"] = True
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(cfg, indent=2))
    return cfg


def obs_running() -> bool:
    from .util import is_process_running
    return is_process_running("obs64.exe")


def clear_stale_sentinel() -> None:
    """Remove OBS crash-recovery markers left behind by a killed OBS instance.

    OBS shows a blocking 'unclean shutdown / safe mode' dialog when the .sentinel folder still
    has a run_* marker at startup. Only call this while OBS is NOT running.
    """
    sentinel = obs_config_dir() / ".sentinel"
    try:
        if sentinel.is_dir():
            for f in sentinel.glob("run_*"):
                try:
                    f.unlink()
                except OSError:
                    pass
        elif sentinel.exists():
            sentinel.unlink()
    except OSError as e:
        log.debug("sentinel cleanup: %s", e)


MIC_DEFAULT = "default"
_MIC_ENDPOINT_RE = re.compile(r"^\{0\.0\.\d\.\d+\}\.\{[0-9a-fA-F-]+\}$")


def list_capture_devices() -> list[dict]:
    """List Windows microphone endpoints (for the microphone picker in Settings).

    First entry is always the Windows default microphone (OBS device_id "default").
    Active endpoints come first; disconnected/disabled devices are labeled.
    """
    devices: list[dict] = [
        {"id": MIC_DEFAULT, "name": t("mic.default_name"), "state": "default", "active": True}
    ]
    try:
        import winreg
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                              r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Capture")
        rows: list[tuple[int, str, str]] = []
        i = 0
        while True:
            try:
                guid = winreg.EnumKey(root, i)
                i += 1
            except OSError:
                break
            try:
                sub = winreg.OpenKey(root, guid)
                state = int(winreg.QueryValueEx(sub, "DeviceState")[0])
            except OSError:
                continue
            if state not in (1, 2, 8):
                continue
            name = ""
            try:
                props = winreg.OpenKey(sub, "Properties")
                vals: dict[str, str] = {}
                j = 0
                while True:
                    try:
                        key, val, _typ = winreg.EnumValue(props, j)
                        j += 1
                    except OSError:
                        break
                    if isinstance(val, str):
                        vals[key.lower()] = val
                name = (vals.get("{a45c254e-df1c-4efd-8020-67d146a850e0},14")
                        or vals.get("{b3f8fa53-0004-438e-9003-51a46e139bfc},6") or "")
            except OSError:
                pass
            rows.append((state, guid, name or "Microphone"))
        order = {1: 0, 2: 1, 8: 2}
        rows.sort(key=lambda r: (order.get(r[0], 9), r[2].lower()))
        suffix = {1: "", 2: t("mic.suffix_disabled"), 8: t("mic.suffix_disconnected")}
        seen: set[str] = set()
        for state, guid, name in rows:
            g = guid if guid.startswith("{") else "{" + guid + "}"
            dev_id = "{0.0.1.00000000}." + g
            label = name + suffix.get(state, "")
            if label in seen:
                label += f" · {guid[:8]}"
            seen.add(label)
            devices.append({"id": dev_id, "name": label, "state": state, "active": state == 1})
    except Exception as e:
        log.debug("list_capture_devices: %s", e)
    return devices


def resolve_mic_device_id(cfg) -> str:
    """Selected mic from config/overrides; defaults to the Windows default microphone."""
    val = str(cfg.get("obs.mic_device_id", "") or "").strip()
    if not val or val == MIC_DEFAULT:
        return MIC_DEFAULT
    return val if _MIC_ENDPOINT_RE.match(val) else MIC_DEFAULT


def mic_device_name(device_id: str) -> str:
    if device_id == MIC_DEFAULT:
        return t("mic.default_name")
    for d in list_capture_devices():
        if d.get("id") == device_id:
            return str(d.get("name") or device_id)
    return device_id


def sync_mic_to_scene(cfg) -> tuple[bool, bool, str]:
    """Apply obs.mic_device_id to the existing RoundReel OBS scene collection.

    Returns (scene_exists, changed, mic_device_id). Call only while OBS is closed.
    """
    base = obs_config_dir() / "basic"
    collection = str(cfg.get("obs.collection", "RoundReel"))
    scene_path = base / "scenes" / f"{collection}.json"
    want = resolve_mic_device_id(cfg)
    if not scene_path.exists():
        return False, False, want
    try:
        data = json.loads(scene_path.read_text(encoding="utf-8"))
    except Exception as e:
        log.warning("sync_mic_to_scene: no se pudo leer %s: %s", scene_path, e)
        return False, False, want
    changed = False
    for src in data.get("sources") or []:
        if src.get("id") == "wasapi_input_capture" or src.get("name") == "Microphone":
            settings = src.setdefault("settings", {})
            if settings.get("device_id") != want:
                settings["device_id"] = want
                changed = True
                src["muted"] = False
                src["enabled"] = True
            # Repair filter ids from older RoundReel builds (they made OBS fail to create Compressor/Limiter).
            for flt in src.get("filters") or []:
                vid = str(flt.get("versioned_id") or "")
                if vid == "compressor_filter_v2":
                    flt["id"] = "compressor_filter"
                    flt["versioned_id"] = "compressor_filter"
                    changed = True
                elif vid == "limiter_filter_v2":
                    flt["id"] = "limiter_filter"
                    flt["versioned_id"] = "limiter_filter"
                    changed = True
    if changed:
        try:
            atomic_write_text(scene_path, json.dumps(data, indent=2, ensure_ascii=False))
        except Exception as e:
            log.warning("sync_mic_to_scene: no se pudo guardar %s: %s", scene_path, e)
            return False, False, want
    return True, changed, want


_VIDEO_SOURCE_IDS = {"game_capture", "window_capture", "monitor_capture"}
_VIDEO_SOURCE_NAMES = {"Game Capture", "Window Capture", "Display Capture"}


def _scene_kind(src: dict) -> str:
    sid = str(src.get("id") or "")
    if sid == "monitor_capture":
        return "display"
    if sid == "window_capture":
        return "window"
    return "game"


def scene_capture_mode(cfg) -> str | None:
    """Read which video capture kind the current RoundReel OBS scene uses."""
    base = obs_config_dir() / "basic"
    collection = str(cfg.get("obs.collection", "RoundReel"))
    scene_path = base / "scenes" / f"{collection}.json"
    try:
        data = json.loads(scene_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    for src in data.get("sources") or []:
        if src.get("id") in _VIDEO_SOURCE_IDS or src.get("name") in _VIDEO_SOURCE_NAMES:
            return _scene_kind(src)
    return None


def sync_capture_to_scene(cfg) -> tuple[bool, bool, str]:
    """Apply obs.capture_mode (game/window/display) to the existing OBS scene collection.

    Returns (scene_exists, changed, capture_mode). Call only while OBS is closed.
    """
    base = obs_config_dir() / "basic"
    collection = str(cfg.get("obs.collection", "RoundReel"))
    scene_path = base / "scenes" / f"{collection}.json"
    want = normalize_capture_mode(cfg.get("obs.capture_mode", "game"))
    spec = video_source_spec(want)
    if not scene_path.exists():
        return False, False, want
    try:
        data = json.loads(scene_path.read_text(encoding="utf-8"))
    except Exception as e:
        log.warning("sync_capture_to_scene: could not read %s: %s", scene_path, e)
        return False, False, want
    changed = False
    target_uuid = None
    old_names: set[str] = set()
    for src in data.get("sources") or []:
        if src.get("id") in _VIDEO_SOURCE_IDS or src.get("name") in _VIDEO_SOURCE_NAMES:
            target_uuid = src.get("uuid")
            old_names.add(str(src.get("name") or ""))
            if (src.get("id") != spec["id"] or src.get("versioned_id") != spec["id"]
                    or src.get("name") != spec["name"] or src.get("settings") != spec["settings"]):
                src["name"] = spec["name"]
                src["id"] = spec["id"]
                src["versioned_id"] = spec["id"]
                src["settings"] = dict(spec["settings"])
                changed = True
            break
    if target_uuid is None:
        return True, False, want
    # Keep the scene item's display name in sync with the source name.
    for src in data.get("sources") or []:
        if src.get("id") != "scene":
            continue
        for item in (src.get("settings") or {}).get("items") or []:
            if item.get("source_uuid") == target_uuid or item.get("name") in old_names:
                if item.get("name") != spec["name"]:
                    item["name"] = spec["name"]
                    changed = True
    if changed:
        try:
            atomic_write_text(scene_path, json.dumps(data, indent=2, ensure_ascii=False))
        except Exception as e:
            log.warning("sync_capture_to_scene: could not write %s: %s", scene_path, e)
            return False, False, want
    return True, changed, want


def install_obs_config(cfg, *, force: bool = False, cqp: int | None = None) -> list[str]:
    """Write the RoundReel OBS profile and scene collection. Returns a log of actions."""
    messages: list[str] = []
    base = obs_config_dir() / "basic"
    profile = cfg.get("obs.profile", "RoundReel")
    collection = cfg.get("obs.collection", "RoundReel")

    if not force and (base / "profiles" / profile / "basic.ini").exists() and \
            (base / "scenes" / f"{collection}.json").exists():
        messages.append(f"OBS profile/scene '{profile}' already exists (use --force to overwrite)")
        return messages

    rec_dir = cfg.sessions_dir
    rec_dir.mkdir(parents=True, exist_ok=True)

    prof_dir = base / "profiles" / profile
    prof_dir.mkdir(parents=True, exist_ok=True)
    cqp_val = int(cqp if cqp is not None else 20)
    encoder = pick_obs_encoder()
    atomic_write_text(prof_dir / "basic.ini", build_basic_ini(profile, str(rec_dir), audio_bitrate=192,
                                                              rec_encoder=encoder))
    atomic_write_text(prof_dir / "recordEncoder.json",
                      json.dumps(build_record_encoder_json(cqp=cqp_val, encoder=encoder), indent=2))
    messages.append(f"Wrote OBS profile: {prof_dir} (recording encoder: {encoder})")

    mic_id = resolve_mic_device_id(cfg)
    scene = build_scene_collection(collection, mic_device_id=mic_id,
                                   capture_mode=normalize_capture_mode(cfg.get("obs.capture_mode", "game")))
    scenes_dir = base / "scenes"
    scenes_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_text(scenes_dir / f"{collection}.json", json.dumps(scene, indent=2, ensure_ascii=False))
    messages.append(f"Wrote OBS scene collection: {scenes_dir / (collection + '.json')} "
                    f"(mic: {mic_device_name(mic_id)})")
    return messages


def copy_user_mic_filters_to_collection(collection: str = "RoundReel") -> bool:
    """Deprecated no-op: the user's old OBS mic chain had a noise gate that muted soft speech
    (digital silence in clips). RoundReel ships its own tuned chain instead."""
    return False
