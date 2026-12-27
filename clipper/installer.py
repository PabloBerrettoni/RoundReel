"""One-time setup: OBS profile + WebSocket, CS2 GSI config, icon + desktop shortcut.

Deliberately does NOT create anything that auto-starts with Windows or with CS2.
The user opens the app from the desktop shortcut.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from . import obs_config
from .config import PROJECT_DIR, Config
from .util import atomic_write_text, ensure_dir, is_process_running, log, read_json

GSI_FILENAME = "gamestate_integration_roundreel.cfg"
LEGACY_GSI_FILENAMES = ("gamestate_integration_cs2clipper.cfg",)


# --------------------------------------------------------------------------- #
# CS2 location
# --------------------------------------------------------------------------- #
def _steam_libraries() -> list[Path]:
    libs: list[Path] = []
    steam_paths = []
    try:
        import winreg
        for hive, key in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
                          (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam")):
            try:
                with winreg.OpenKey(hive, key) as k:
                    val = winreg.QueryValueEx(k, "SteamPath")[0]
                    if val:
                        steam_paths.append(Path(val))
            except OSError:
                pass
    except Exception:
        pass
    for sp in steam_paths:
        libs.append(sp)
        vdf = sp / "steamapps" / "libraryfolders.vdf"
        try:
            text = vdf.read_text(encoding="utf-8", errors="ignore")
            for m in re.finditer(r'"path"\s+"([^"]+)"', text):
                libs.append(Path(m.group(1).replace("\\\\", "\\")))
        except OSError:
            pass
    for extra in (Path(r"C:\Program Files (x86)\Steam"), Path(r"C:\Program Files\Steam")):
        if extra not in libs:
            libs.append(extra)
    return libs


def find_cs2_csgo_dir(cfg: Config) -> Path | None:
    cands: list[Path] = []
    custom = str(cfg.get("capture.cs2_dir", "") or "").strip()
    if custom:
        c = Path(custom)
        cands += [c, c / "game" / "csgo"]
    for lib in _steam_libraries():
        base = lib / "steamapps" / "common" / "Counter-Strike Global Offensive"
        cands += [base / "game" / "csgo", base]
    for c in cands:
        try:
            if (c / "cfg").is_dir():
                return c
        except OSError:
            continue
    return None


def gsi_cfg_text(host: str = "127.0.0.1", port: int = 32123, token: str = "") -> str:
    return f'''"RoundReel GSI v1"
{{
    "uri" "http://{host}:{port}"
    "timeout" "5.0"
    "buffer"  "0.1"
    "throttle" "0.1"
    "heartbeat" "2.0"
    "auth"
    {{
        "token" "{token}"
    }}
    "data"
    {{
        "provider"             "1"
        "map"                  "1"
        "round"                "1"
        "player_id"            "1"
        "player_state"         "1"
        "player_weapons"       "1"
        "player_match_stats"   "1"
        "allplayers_id"        "1"
        "allplayers_state"     "1"
        "allplayers_match_stats" "1"
        "allplayers_weapons"   "1"
        "bomb"                 "1"
    }}
}}
'''


def install_gsi_cfg(cfg: Config) -> tuple[bool, str]:
    csgo = find_cs2_csgo_dir(cfg)
    if csgo is None:
        return False, ("No encontré la carpeta de CS2 (…\\Counter-Strike Global Offensive\\game\\csgo). "
                       "Poné la ruta en config.toml → [capture] cs2_dir.")
    gsi = cfg.section("gsi")
    target = csgo / "cfg" / GSI_FILENAME
    try:
        text = gsi_cfg_text(str(gsi.get("host", "127.0.0.1")), int(gsi.get("port", 32123)),
                            str(gsi.get("token", "") or ""))
        try:
            unchanged = target.exists() and target.read_text(encoding="utf-8", errors="ignore") == text
        except OSError:
            unchanged = False
        if not unchanged:
            atomic_write_text(target, text)
        # Remove old-brand config so CS2 doesn't send duplicate GSI payloads.
        for legacy in LEGACY_GSI_FILENAMES:
            old = csgo / "cfg" / legacy
            if old != target and old.exists():
                try:
                    old.unlink()
                except OSError:
                    pass
        return True, str(target)
    except Exception as e:
        return False, f"No se pudo escribir {target}: {e}"


def _obs_exe_candidates(cfg: Config | None = None) -> list[Path]:
    cands: list[Path] = []
    if cfg is not None:
        configured = str(cfg.get("obs.exe", "") or "").strip()
        if configured:
            cands.append(Path(configured))
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if base:
            cands.append(Path(base) / "obs-studio" / "bin" / "64bit" / "obs64.exe")
    local = os.environ.get("LOCALAPPDATA")
    if local:
        cands.append(Path(local) / "Programs" / "obs-studio" / "bin" / "64bit" / "obs64.exe")
        cands.append(Path(local) / "obs-studio" / "bin" / "64bit" / "obs64.exe")
    # Installed via the OBS installer: uninstall registry entry has InstallLocation / DisplayIcon.
    try:
        import winreg
        roots = [
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        ]
        found_locs: list[str] = []
        for hive, path in roots:
            try:
                with winreg.OpenKey(hive, path) as root:
                    i = 0
                    while True:
                        try:
                            sub = winreg.EnumKey(root, i)
                        except OSError:
                            break
                        i += 1
                        try:
                            with winreg.OpenKey(root, sub) as k:
                                name = str(winreg.QueryValueEx(k, "DisplayName")[0] or "")
                                if "obs studio" not in name.lower():
                                    continue
                                for val in ("InstallLocation", "DisplayIcon"):
                                    try:
                                        v = str(winreg.QueryValueEx(k, val)[0] or "")
                                        if v:
                                            found_locs.append(v)
                                    except OSError:
                                        pass
                        except OSError:
                            continue
            except OSError:
                continue
        for loc in found_locs:
            p = Path(loc.split(",")[0].strip().strip('"'))
            if p.suffix.lower() == ".exe":
                cands.append(p)
            else:
                cands.append(p / "bin" / "64bit" / "obs64.exe")
                cands.append(p / "obs64.exe")
    except Exception:
        pass
    seen: set[str] = set()
    out: list[Path] = []
    for c in cands:
        try:
            key = str(c).lower()
            if key in seen:
                continue
            seen.add(key)
            if c.is_file():
                out.append(c)
        except OSError:
            continue
    return out


def detect_obs_exe(cfg: Config | None = None) -> Path | None:
    found = _obs_exe_candidates(cfg)
    return found[0] if found else None


def auto_prepare(cfg: Config) -> dict:
    """First-run setup done automatically by the app (no installer needed).

    * Finds OBS Studio and saves its path.
    * Writes CS2's GSI config (removes the legacy filename).
    * Creates the RoundReel OBS profile/scene and enables OBS WebSocket while OBS is closed.
    Never raises: returns messages + warnings so the UI/log can explain what is missing.
    """
    result: dict = {"messages": [], "warnings": [], "obs_exe": None, "gsi_ok": False, "obs_ok": False}
    # 1) OBS executable
    exe = detect_obs_exe(cfg)
    if exe:
        result["obs_exe"] = str(exe)
        try:
            if str(cfg.get("obs.exe", "")) != str(exe):
                cfg.set_override("obs.exe", str(exe))
        except Exception:
            pass
    else:
        result["warnings"].append(
            "No encontré OBS Studio. Instalalo desde https://obsproject.com y reabrí RoundReel.")
        result["obs_warning"] = result["warnings"][-1]

    # 2) CS2 GSI config
    ok, msg = install_gsi_cfg(cfg)
    result["gsi_ok"] = ok
    if ok:
        result["messages"].append(f"GSI: {msg}")
    else:
        result["gsi_warning"] = msg
        log.warning("auto-setup GSI: %s", msg)

    # 3) OBS profile/scene/WebSocket (only while OBS is closed)
    if exe:
        profile = str(cfg.get("obs.profile", "RoundReel"))
        collection = str(cfg.get("obs.collection", "RoundReel"))
        base = obs_config.obs_config_dir() / "basic"
        prof_ini = base / "profiles" / profile / "basic.ini"
        scene_json = base / "scenes" / f"{collection}.json"
        ws = obs_config.read_obs_ws_config()
        ws_ok = bool(ws.get("server_enabled"))
        want_mic = obs_config.resolve_mic_device_id(cfg)

        def _scene_mic_id() -> str | None:
            try:
                data = json.loads(scene_json.read_text(encoding="utf-8"))
                for src in data.get("sources") or []:
                    if src.get("id") == "wasapi_input_capture" or src.get("name") == "Microphone":
                        return str((src.get("settings") or {}).get("device_id") or "")
            except Exception:
                pass
            return None

        if is_process_running("obs64.exe"):
            mic_stale = scene_json.exists() and _scene_mic_id() != want_mic
            if prof_ini.exists() and scene_json.exists() and ws_ok and not mic_stale:
                result["obs_ok"] = True
                result["messages"].append(f"OBS listo (perfil {profile})")
            elif mic_stale and prof_ini.exists() and scene_json.exists() and ws_ok:
                result["obs_warning"] = (
                    "Cambiaste el micrófono: cerrá OBS y reabrí RoundReel para aplicarlo en la próxima grabación.")
                result["warnings"].append(result["obs_warning"])
            else:
                result["obs_warning"] = (
                    "OBS está abierto y falta configurar el perfil RoundReel. "
                    "Cerrá OBS y reabrí RoundReel: se configura solo.")
                result["warnings"].append(result["obs_warning"])
        else:
            try:
                ws_path = obs_config.obs_ws_config_path()
                bak = ws_path.with_suffix(".json.bak")
                if ws_path.exists() and not bak.exists():
                    try:
                        shutil.copyfile(ws_path, bak)
                    except OSError:
                        pass
                obs_config.ensure_obs_ws_enabled()
                # Also refresh the profile if media_dir changed (OBS records into cfg.sessions_dir).
                need_force = False
                if prof_ini.exists():
                    try:
                        rec_esc = obs_config._esc(str(cfg.sessions_dir))
                        txt = prof_ini.read_text(encoding="utf-8", errors="ignore")
                        if f"RecFilePath={rec_esc}" not in txt or f"FilePath={rec_esc}" not in txt:
                            need_force = True
                    except OSError:
                        pass
                msgs = obs_config.install_obs_config(cfg, force=need_force)
                result["messages"].extend(msgs)
                # Apply the chosen microphone to the existing scene too.
                scene_exists, mic_changed, mic_id = obs_config.sync_mic_to_scene(cfg)
                if scene_exists and mic_changed:
                    msg = f"Micrófono OBS: {obs_config.mic_device_name(mic_id)}"
                    result["messages"].append(msg)
                    log.info("auto-setup mic: %s (%s)", mic_id, msg)
                result["obs_ok"] = True
                log.info("auto-setup OBS: %s", "; ".join(msgs))
            except Exception as e:
                result["obs_warning"] = f"No se pudo configurar OBS automáticamente: {e}"
                result["warnings"].append(result["obs_warning"])
                log.exception("auto-setup OBS failed")
    for k in ("obs_warning", "gsi_warning"):
        if result.get(k):
            log.warning("auto-setup: %s", result[k])
    return result


# --------------------------------------------------------------------------- #
# Icon + shortcut
# --------------------------------------------------------------------------- #
def make_icon(path: Path) -> bool:
    try:
        from PIL import Image, ImageDraw
    except Exception as e:
        log.warning("Pillow not available for icon generation: %s", e)
        return False
    try:
        size = 256
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        # dark rounded square
        d.rounded_rectangle([6, 6, size - 6, size - 6], radius=58, fill=(15, 18, 23, 255),
                            outline=(255, 122, 26, 255), width=10)
        # orange inner square
        d.rounded_rectangle([62, 62, size - 62, size - 62], radius=38, fill=(255, 122, 26, 255))
        # play triangle
        d.polygon([(106, 86), (106, 170), (178, 128)], fill=(20, 10, 0, 255))
        path.parent.mkdir(parents=True, exist_ok=True)
        img.save(path, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
        web_ico = PROJECT_DIR / "clipper" / "web" / "favicon.ico"
        try:
            shutil.copyfile(path, web_ico)
        except Exception:
            pass
        return True
    except Exception as e:
        log.warning("Icon generation failed: %s", e)
        return False


def desktop_dir() -> Path:
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                           capture_output=True, text=True, timeout=15)
        d = p.stdout.strip()
        if d and Path(d).is_dir():
            return Path(d)
    except Exception:
        pass
    return Path.home() / "Desktop"


def set_shortcut_app_id(link: Path, app_id: str, display_name: str,
                        icon_path: Path | None = None) -> tuple[bool, str]:
    """Stamp the shortcut with an explicit AppUserModelID (+ relaunch name/icon).

    Without this Windows groups the pythonw.exe window under "python"; with it the
    taskbar/shortcut identity is the app's own name and icon.
    """
    icon_res = f"{icon_path},0" if icon_path else ""
    ps = r'''
$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class ShortcutIdentity {
    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    public struct PROPERTYKEY { public Guid fmtid; public uint pid; }
    [StructLayout(LayoutKind.Sequential)]
    public struct PROPVARIANT { public ushort vt; public ushort r1; public ushort r2; public ushort r3; public IntPtr p; public IntPtr p2; }
    [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IPropertyStore {
        [PreserveSig] int GetCount(out uint cProps);
        [PreserveSig] int GetAt(uint iProp, out PROPERTYKEY pkey);
        [PreserveSig] int GetValue(ref PROPERTYKEY key, out PROPVARIANT pv);
        [PreserveSig] int SetValue(ref PROPERTYKEY key, ref PROPVARIANT pv);
        [PreserveSig] int Commit();
    }
    [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
    static extern void SHGetPropertyStoreFromParsingName(string pszPath, IntPtr pbc, uint flags, ref Guid riid, out IPropertyStore ppv);
    static void SetStr(IPropertyStore store, Guid fmtid, uint pid, string val) {
        var key = new PROPERTYKEY { fmtid = fmtid, pid = pid };
        var pv = new PROPVARIANT { vt = 31, p = Marshal.StringToCoTaskMemUni(val) };
        try { Marshal.ThrowExceptionForHR(store.SetValue(ref key, ref pv)); }
        finally { Marshal.FreeCoTaskMem(pv.p); }
    }
    public static void Set(string link, string appId, string displayName, string iconRes) {
        Guid iid = new Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99");
        IPropertyStore store;
        SHGetPropertyStoreFromParsingName(link, IntPtr.Zero, 2, ref iid, out store);
        try {
            Guid fmtid = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3");
            SetStr(store, fmtid, 5, appId);
            SetStr(store, fmtid, 4, displayName);
            if (!string.IsNullOrEmpty(iconRes)) SetStr(store, fmtid, 3, iconRes);
            Marshal.ThrowExceptionForHR(store.Commit());
        } finally { Marshal.ReleaseComObject(store); }
    }
}
"@
$link = $env:CLIPPER_LINK
$appId = $env:CLIPPER_APPID
$name = $env:CLIPPER_DISPLAY
$icon = $env:CLIPPER_ICONRES
[ShortcutIdentity]::Set($link, $appId, $name, $icon)
'''
    env = dict(os.environ, CLIPPER_LINK=str(link), CLIPPER_APPID=app_id,
               CLIPPER_DISPLAY=display_name, CLIPPER_ICONRES=icon_res)
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                           capture_output=True, text=True, env=env, timeout=30)
        if p.returncode == 0:
            return True, "ok"
        return False, (p.stderr or p.stdout or "error desconocido").strip()[:400]
    except Exception as e:
        return False, str(e)


def create_desktop_shortcut(cfg: Config) -> tuple[bool, str]:
    from . import APP_NAME, APP_USER_MODEL_ID
    icon = PROJECT_DIR / "assets" / "icon.ico"
    make_icon(icon)
    py = Path(sys.executable)
    pythonw = py.with_name("pythonw.exe")
    if getattr(sys, "frozen", False):
        target = py
    else:
        target = pythonw if pythonw.exists() else py
    desktop = desktop_dir()
    link = desktop / "RoundReel.lnk"
    args = "" if getattr(sys, "frozen", False) else "-m clipper app"
    ps = r'''
$ErrorActionPreference = 'Stop'
$desktop = [Environment]::GetFolderPath('Desktop')
$path = Join-Path $desktop 'RoundReel.lnk'
$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut($path)
$sc.TargetPath = $env:CLIPPER_TARGET
$sc.Arguments = $env:CLIPPER_ARGS
$sc.WorkingDirectory = $env:CLIPPER_PROJECT
if (Test-Path $env:CLIPPER_ICON) { $sc.IconLocation = $env:CLIPPER_ICON + ',0' }
$sc.Description = 'RoundReel - graba y sube tus mejores jugadas'
$sc.WindowStyle = 1
$sc.Save()
Write-Output $path
'''
    env = dict(os.environ, CLIPPER_TARGET=str(target), CLIPPER_PROJECT=str(PROJECT_DIR),
               CLIPPER_ICON=str(icon), CLIPPER_ARGS=args)
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                           capture_output=True, text=True, env=env, timeout=30)
        if p.returncode == 0 and link.exists():
            set_shortcut_app_id(link, APP_USER_MODEL_ID, APP_NAME, icon)
            old = desktop / "CS2 Clips.lnk"
            if old.exists():
                try:
                    old.unlink()
                except OSError:
                    pass
            return True, str(link)
        return False, (p.stderr or p.stdout or "error desconocido").strip()[:400]
    except Exception as e:
        return False, str(e)


# --------------------------------------------------------------------------- #
# Main install
# --------------------------------------------------------------------------- #
def _pip_install(packages: list[str]) -> bool:
    try:
        p = subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", *packages],
                           capture_output=True, text=True, timeout=240)
        return p.returncode == 0
    except Exception:
        return False


def run_install(cfg: Config | None = None, force: bool = False) -> int:
    cfg = cfg or Config()
    ok_all = True
    print("== RoundReel — instalación ==")

    # 1) Python dependencies
    try:
        import websocket  # noqa: F401
        import requests  # noqa: F401
    except Exception:
        print("• Instalando dependencias de Python (websocket-client, requests)…")
        if not _pip_install(["websocket-client", "requests"]):
            print("  ✗ No se pudieron instalar. Ejecutá: python -m pip install websocket-client requests")
            ok_all = False

    # 2) ffmpeg
    from . import media
    try:
        ff = media.ffmpeg_path(cfg)
        media.ffprobe_path(cfg)
        print(f"• ffmpeg: OK ({ff})")
    except Exception as e:
        print(f"  ✗ {e}")
        ok_all = False

    # 3) Directories
    for d in (Path(cfg.data_dir), Path(cfg.secrets_dir), Path(cfg.sessions_dir), Path(cfg.clips_dir)):
        ensure_dir(d)
    print(f"• Grabaciones y clips: {cfg.media_dir}")

    # 4) OBS profile / scene / WebSocket
    detected = detect_obs_exe(cfg)
    exe = detected or Path(str(cfg.get("obs.exe", "")))
    if detected and str(detected) != str(cfg.get("obs.exe", "")):
        try:
            cfg.set_override("obs.exe", str(detected))
        except Exception:
            pass
    if not exe.exists():
        print(f"  ✗ No encontré OBS Studio. Instalalo desde https://obsproject.com (busqué en {exe}).")
        ok_all = False
    elif is_process_running("obs64.exe"):
        print("  ! OBS está abierto: cerralo y volvé a ejecutar la instalación para configurar el perfil y el WebSocket.")
        ok_all = False
    else:
        ws_path = obs_config.obs_ws_config_path()
        if ws_path.exists() and not (obs_config.obs_config_dir() / "plugin_config" / "obs-websocket" / "config.json.bak").exists():
            try:
                shutil.copyfile(ws_path, ws_path.with_suffix(".json.bak"))
            except Exception:
                pass
        ws = obs_config.ensure_obs_ws_enabled()
        profile_dir = obs_config.obs_config_dir() / "basic" / "profiles" / str(cfg.get("obs.profile", "RoundReel"))
        fresh = force or not (profile_dir / "basic.ini").exists()
        msgs = obs_config.install_obs_config(cfg, force=force)
        for m in msgs:
            print("• " + m)
        print(f"• OBS WebSocket habilitado en el puerto {ws.get('server_port', 4455)} (con contraseña)")

    # 5) CS2 GSI config
    ok, msg = install_gsi_cfg(cfg)
    if ok:
        print(f"• Config GSI de CS2 instalada: {msg}")
    else:
        print(f"  ✗ {msg}")
        ok_all = False

    # 6) Icon + desktop shortcut (no autostart anywhere)
    ok, msg = create_desktop_shortcut(cfg)
    if ok:
        print(f"• Acceso directo en el Escritorio: {msg}")
    else:
        print(f"  ✗ No se pudo crear el acceso directo: {msg}")
        ok_all = False

    print()
    if ok_all:
        print("Listo ✅  Abrí «RoundReel» desde el Escritorio.")
        print("  • La app NO se ejecuta sola: se abre cuando hacés doble clic en el acceso directo.")
        print("  • Mientras esté abierta, graba tus partidas de Competitive / Premier / FACEIT.")
        print("  • Para conectar TikTok / Instagram mirá SETUP-PLATAFORMAS.md")
    else:
        print("Terminó con algunos problemas ⚠ — revisá los mensajes de arriba.")
    return 0 if ok_all else 1
