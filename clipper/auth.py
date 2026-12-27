"""`python -m clipper auth instagram|tiktok` — one-time account connection helpers."""
from __future__ import annotations

import sys
import time
import webbrowser
from urllib.parse import parse_qs, urlparse

from .uploads.base import UploadError
from .uploads.instagram import InstagramPlatform
from .uploads.tiktok import DEFAULT_SCOPES, TikTokPlatform


def _ask(label: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        val = input(f"{label}{suffix}: ").strip()
    except EOFError:
        val = ""
    return val or default


# --------------------------------------------------------------------------- #
# Instagram (Meta Graph API, Facebook Login for Business, resumable upload)
# --------------------------------------------------------------------------- #
def authorize_instagram(cfg, args) -> int:
    plat = InstagramPlatform(cfg)
    sec = plat.load_secrets()
    print("== Conectar Instagram ==")
    print("Necesitás: cuenta de Instagram Creador/Negocio vinculada a una Página de Facebook,")
    print("y una app de Meta con el producto Instagram (Facebook Login for Business).")
    print("Guía paso a paso: SETUP-PLATAFORMAS.md\n")
    app_id = getattr(args, "app_id", None) or sec.get("app_id") or _ask("App ID de Meta")
    app_secret = getattr(args, "app_secret", None) or sec.get("app_secret") or _ask("App Secret de Meta")
    token = getattr(args, "token", None) or _ask("Token de usuario (Graph API Explorer, con permisos instagram_basic, instagram_content_publish, pages_show_list, pages_read_engagement, business_management)")
    version = getattr(args, "api_version", None) or cfg.get("instagram.api_version", "v23.0")
    page_id = getattr(args, "page_id", None) or sec.get("page_id")
    if not (app_id and app_secret and token):
        print("✗ Faltan datos (app id, app secret y token son obligatorios).")
        return 1
    print("Intercambiando el token por uno de larga duración y buscando tu Página + cuenta de Instagram…")
    try:
        data = InstagramPlatform.build_secrets_from_short_token(token, app_id, app_secret, version, page_id=page_id)
    except UploadError as e:
        print("✗ " + e.user_message())
        return 1
    sec.update(data)
    sec["api_version"] = version
    plat.save_secrets(sec)
    exp = sec.get("user_token_expires_at")
    exp_txt = time.strftime("%Y-%m-%d", time.localtime(exp)) if exp else "desconocida"
    print(f"✓ Instagram conectado: @{data.get('username') or '?'}  (IG user id {data['ig_user_id']})")
    print(f"  Página de Facebook: {data.get('page_name')} ({data['page_id']})")
    print(f"  Token guardado en: {plat.secrets_path}  (vence ~{exp_txt}; la app lo renueva solo)")
    return 0


# --------------------------------------------------------------------------- #
# TikTok (Login Kit OAuth + Content Posting API)
# --------------------------------------------------------------------------- #
def authorize_tiktok(cfg, args) -> int:
    plat = TikTokPlatform(cfg)
    sec = plat.load_secrets()
    print("== Conectar TikTok ==")
    print("Necesitás una app en developers.tiktok.com con Login Kit y Content Posting API.")
    print("Guía paso a paso: SETUP-PLATAFORMAS.md\n")
    client_key = getattr(args, "client_key", None) or sec.get("client_key") or _ask("Client key de TikTok")
    client_secret = getattr(args, "client_secret", None) or sec.get("client_secret") or _ask("Client secret de TikTok")
    redirect_uri = getattr(args, "redirect_uri", None) or sec.get("redirect_uri") or _ask(
        "Redirect URI (registrado en la app)", "https://localhost/callback")
    scopes = getattr(args, "scope", None) or sec.get("scopes") or DEFAULT_SCOPES
    if not (client_key and client_secret):
        print("✗ Faltan client key / client secret.")
        return 1
    url, state, verifier = TikTokPlatform.build_authorize_url(client_key, redirect_uri, scopes)
    print("1) Abrí esta URL en el navegador e iniciá sesión con la cuenta de TikTok a conectar:\n")
    print(url + "\n")
    print("2) Después de autorizar, el navegador te va a mandar a tu Redirect URI (puede dar error de carga: es normal).")
    print("   Copiá la URL completa de la barra de direcciones y pegala acá abajo.\n")
    if not getattr(args, "no_browser", False):
        try:
            webbrowser.open(url)
        except Exception:
            pass
    pasted = _ask("URL de redirección (o solo el code)")
    if not pasted:
        print("✗ No pegaste nada.")
        return 1
    code = pasted.strip()
    if "code=" in pasted or "error=" in pasted:
        qs = parse_qs(urlparse(pasted).query)
        if qs.get("error"):
            print("✗ TikTok devolvió un error:", qs.get("error_description") or qs.get("error"))
            return 1
        if qs.get("state") and qs["state"][0] != state:
            print("⚠ El parámetro state no coincide (¿usaste un link viejo?). Pruebo igual…")
        code = (qs.get("code") or [""])[0]
    if not code:
        print("✗ No encontré el código de autorización en lo que pegaste.")
        return 1
    print("Intercambiando código por tokens…")
    try:
        data = TikTokPlatform.exchange_code(client_key, client_secret, code, redirect_uri, verifier)
    except UploadError as e:
        print("✗ " + e.user_message())
        return 1
    now = time.time()
    save = {
        "client_key": client_key, "client_secret": client_secret,
        "redirect_uri": redirect_uri, "scopes": scopes,
        "access_token": data["access_token"],
        "access_token_expires_at": now + float(data.get("expires_in") or 86400),
        "refresh_token": data.get("refresh_token"),
        "refresh_token_expires_at": now + float(data.get("refresh_expires_in") or 31536000),
        "open_id": data.get("open_id"),
        "scope": data.get("scope") or scopes,
        "token_type": data.get("token_type"),
    }
    plat.save_secrets(save)
    print(f"✓ TikTok conectado. Permisos: {save['scope']}")
    print(f"  Tokens guardados en: {plat.secrets_path}")
    print(f"  Modo configurado en config.toml: tiktok.mode = \"{cfg.get('tiktok.mode', 'direct')}\"")
    try:
        info = plat._api("POST", "/v2/post/publish/creator_info/query/", save["access_token"], json_body={}, timeout=20)
        d = info.get("data") or {}
        print(f"  Cuenta: @{d.get('creator_username') or '?'} ({d.get('creator_nickname') or ''})")
        print(f"  Privacidad disponible: {', '.join(d.get('privacy_level_options') or [])}")
    except UploadError as e:
        print("  (No se pudo consultar creator_info ahora:", e.code, "-", e.message, ")")
    if "video.upload" in set(save["scope"].split()):
        print("  Tip: para mandar borradores a tu bandeja de TikTok sin auditoría, poné tiktok.mode = \"inbox\" en config.toml.")
    return 0


def platforms_report(cfg) -> dict:
    from .uploads.manager import UploadManager
    return UploadManager(cfg).status()
