"""Command line entry point: python -m clipper <command>"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from . import __version__
from .config import Config, PROJECT_DIR, media_path
from .util import is_process_running, read_json


def _http_json(url: str, timeout: float = 2.0):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def _pythonw() -> str:
    py = Path(sys.executable)
    w = py.with_name("pythonw.exe")
    return str(w if w.exists() else py)


def cmd_open(cfg: Config) -> int:
    from .app import _http_json as app_json, app_url, open_app_window
    base = app_url(cfg)
    if isinstance(app_json(base + "api/ping", timeout=1.0), dict):
        open_app_window(base)
        return 0
    # launch the app hidden (same as double-clicking the desktop shortcut)
    flags = 0
    if sys.platform == "win32":
        flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([_pythonw(), "-m", "clipper", "app"], cwd=str(PROJECT_DIR),
                     creationflags=flags, close_fds=True)
    print("Iniciando RoundReel…")
    return 0


def cmd_status(cfg: Config) -> int:
    from .app import app_url
    base = app_url(cfg)
    st = _http_json(base + "api/state", timeout=3.0)
    if not isinstance(st, dict):
        print("RoundReel no está abierto.")
        return 1
    e = st.get("engine") or {}
    live = e.get("live") or {}
    print(f"RoundReel {st.get('version', '')} — abierto en {base}")
    if e.get("obs_error"):
        print("OBS:", e["obs_error"])
    if e.get("gsi_error"):
        print("GSI:", e["gsi_error"])
    if e.get("recording_active"):
        print(f"GRABANDO: {live.get('map')} ({live.get('mode')})  {live.get('score_ct')}-{live.get('score_t')}  ronda {live.get('round')}")
    elif e.get("cs2_running"):
        print(f"CS2 abierto — modo {live.get('mode')} · mapa {live.get('map')} · fase {live.get('phase')} · grabable={live.get('clippable')}")
    else:
        print("CS2 cerrado — esperando partida")
    worker = st.get("worker") or {}
    if worker.get("pending"):
        print(f"Tareas en cola: {worker.get('pending')} ({worker.get('current') or ''})")
    clips = st.get("clips") or []
    counts: dict[str, int] = {}
    for c in clips:
        counts[c.get("status", "?")] = counts.get(c.get("status", "?"), 0) + 1
    print(f"Clips: {len(clips)} " + ("(" + ", ".join(f"{k}: {v}" for k, v in sorted(counts.items())) + ")" if counts else ""))
    for name, info in (st.get("platforms") or {}).items():
        print(f"  {info.get('label', name)}: {'conectado' if info.get('configured') else 'sin conectar'} — {info.get('detail', '')}")
    return 0


def cmd_doctor(cfg: Config) -> int:
    from . import media, obs_config, obs_manager
    from .installer import GSI_FILENAME, find_cs2_csgo_dir
    ok = True
    if obs_manager.managed_enabled(cfg):
        obs_config.set_obs_config_dir(obs_manager.managed_obs_config_dir(cfg))
    else:
        obs_config.set_obs_config_dir(None)
    print(f"RoundReel {__version__} — diagnóstico\n")
    print(f"Python: {sys.version.split()[0]} ({sys.executable})")
    for mod in ("websocket", "requests", "PIL", "webview", "pystray"):
        try:
            __import__(mod)
            print(f"  módulo {mod}: OK")
        except Exception as e:
            print(f"  módulo {mod}: FALTA ({e})")
            ok = False
    try:
        print("ffmpeg:", media.ffmpeg_path(cfg))
        print("ffprobe:", media.ffprobe_path(cfg))
    except Exception as e:
        print("ffmpeg/ffprobe:", e)
        ok = False
    if obs_manager.managed_enabled(cfg):
        exe = obs_manager.managed_obs_exe(cfg)
        print("OBS portable administrado:", exe, "OK" if exe.exists() else "FALTA (se descarga al abrir la app)")
        if not exe.exists():
            ok = False
    else:
        exe = Path(str(cfg.get("obs.exe", "")))
        print("OBS exe:", exe, "OK" if exe.exists() else "NO ENCONTRADO")
        ok = ok and exe.exists()
    ws = obs_config.read_obs_ws_config()
    print(f"OBS WebSocket: habilitado={ws.get('server_enabled')} puerto={ws.get('server_port')} auth={ws.get('auth_required')}")
    prof = obs_config.obs_config_dir() / "basic" / "profiles" / str(cfg.get("obs.profile", "RoundReel")) / "basic.ini"
    scene = obs_config.obs_config_dir() / "basic" / "scenes" / f"{cfg.get('obs.collection', 'RoundReel')}.json"
    print("Perfil OBS RoundReel:", "OK" if prof.exists() else "FALTA (se crea solo al abrir la app)")
    print("Escena OBS RoundReel:", "OK" if scene.exists() else "FALTA (se crea solo al abrir la app)")
    ok = ok and prof.exists() and scene.exists()
    csgo = find_cs2_csgo_dir(cfg)
    if csgo:
        gsi = csgo / "cfg" / GSI_FILENAME
        print("Carpeta CS2:", csgo)
        print("Config GSI instalada:", "OK" if gsi.exists() else f"FALTA ({gsi})")
        if gsi.exists():
            txt = gsi.read_text(encoding="utf-8", errors="ignore")
            token = str(cfg.get("gsi.token", "") or "")
            if token and f'"{token}"' not in txt:
                print("  ⚠ El token de la config GSI no coincide con config.toml (reinstalá con: python -m clipper install)")
            if f':{int(cfg.get("gsi.port", 32123))}' not in txt:
                print("  ⚠ El puerto de la config GSI no coincide con config.toml")
        else:
            ok = False
    else:
        print("Carpeta CS2: NO ENCONTRADA (config.toml → [capture] cs2_dir)")
        ok = False
    import shutil
    try:
        du = shutil.disk_usage(cfg.media_dir)
        print(f"Media: {cfg.media_dir}  libre={du.free / (1024 ** 3):.1f} GB")
    except Exception as e:
        print("Media:", e)
        ok = False
    from .app import app_url, _http_json as app_json
    running = isinstance(app_json(app_url(cfg) + "api/ping", timeout=1.0), dict)
    print("App abierta ahora:", "SÍ" if running else "no")
    print(f"OBS corriendo: {'SÍ' if is_process_running('obs64.exe') else 'no'} · CS2 corriendo: {'SÍ' if is_process_running('cs2.exe') else 'no'}")
    from .auth import platforms_report
    for name, info in platforms_report(cfg).items():
        print(f"{info.get('label', name)}: {'conectado' if info.get('configured') else 'sin conectar'} — {info.get('detail', '')}")
    from .installer import desktop_dir
    desktop_lnk = desktop_dir() / "RoundReel.lnk"
    print("Acceso directo en el Escritorio:", "OK" if desktop_lnk.exists() else "no")
    print("\nResultado:", "TODO OK ✅" if ok else "hay cosas para revisar ⚠")
    return 0 if ok else 1


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass

    parser = argparse.ArgumentParser(prog="roundreel", description="RoundReel — graba y convierte tus partidas de CS2 en clips listos para TikTok/Instagram")
    parser.add_argument("--version", action="version", version=f"RoundReel {__version__}")
    sub = parser.add_subparsers(dest="cmd")

    p_app = sub.add_parser("app", help="abrir la app (ventana de escritorio + grabador)")
    p_app.add_argument("--no-window", action="store_true", help="correr sin abrir ventana (para depurar)")
    p_inst = sub.add_parser("install", help="configurar OBS, la config GSI de CS2 y el acceso directo del Escritorio")
    p_inst.add_argument("--force", action="store_true", help="reescribir el perfil/escena de OBS RoundReel")
    sub.add_parser("open", help="abrir la ventana de la app (la inicia si no está abierta)")
    sub.add_parser("status", help="ver el estado de la app si está abierta")
    sub.add_parser("doctor", help="revisar que todo esté bien instalado")

    p_auth = sub.add_parser("auth", help="conectar tu cuenta de TikTok o Instagram")
    auth_sub = p_auth.add_subparsers(dest="platform")
    ig = auth_sub.add_parser("instagram", help="conectar Instagram (Graph API)")
    ig.add_argument("--app-id")
    ig.add_argument("--app-secret")
    ig.add_argument("--token", help="token de usuario de Graph API Explorer")
    ig.add_argument("--page-id")
    ig.add_argument("--api-version")
    tt = auth_sub.add_parser("tiktok", help="conectar TikTok (Login Kit OAuth)")
    tt.add_argument("--client-key")
    tt.add_argument("--client-secret")
    tt.add_argument("--redirect-uri")
    tt.add_argument("--scope")
    tt.add_argument("--no-browser", action="store_true")

    args = parser.parse_args(argv)
    cfg = Config()

    if args.cmd in (None, "app"):
        from .app import run_app
        return run_app(open_window=not getattr(args, "no_window", False))
    if args.cmd == "install":
        from .installer import run_install
        return run_install(cfg, force=bool(args.force))
    if args.cmd == "open":
        return cmd_open(cfg)
    if args.cmd == "status":
        return cmd_status(cfg)
    if args.cmd == "doctor":
        return cmd_doctor(cfg)
    if args.cmd == "auth":
        if args.platform == "instagram":
            from .auth import authorize_instagram
            return authorize_instagram(cfg, args)
        if args.platform == "tiktok":
            from .auth import authorize_tiktok
            return authorize_tiktok(cfg, args)
        print("Uso: python -m clipper auth instagram | tiktok")
        return 1
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
