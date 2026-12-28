"""Tiny JSON-based localization. English is the default; Spanish is available.

Locale files live in clipper/locales/{en,es}.json. Keys are shared by the web UI
(served through /api/i18n) and backend user-facing messages (t(...)).
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

DEFAULT_LANG = "en"
SUPPORTED_LANGS = ("en", "es", "pt")
LOCALES_DIR = Path(__file__).resolve().parent / "locales"

_LOCK = threading.RLock()
_CACHE: dict[str, dict[str, str]] = {}
_LANG = DEFAULT_LANG


def normalize_lang(value) -> str:
    s = str(value or "").strip().lower()
    if s.startswith("es"):
        return "es"
    if s.startswith("pt"):
        return "pt"
    return "en"


def set_language(lang) -> str:
    global _LANG
    _LANG = normalize_lang(lang)
    return _LANG


def get_language() -> str:
    return _LANG


def _load_raw(lang: str) -> dict[str, str]:
    with _LOCK:
        if lang not in _CACHE:
            path = LOCALES_DIR / f"{lang}.json"
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                _CACHE[lang] = {str(k): str(v) for k, v in data.items()}
            except Exception:
                _CACHE[lang] = {}
        return _CACHE[lang]


def messages(lang: str | None = None) -> dict[str, str]:
    """Return the merged messages for lang (English fallback for missing keys)."""
    l = normalize_lang(lang or _LANG)
    out = dict(_load_raw(DEFAULT_LANG))
    if l != DEFAULT_LANG:
        out.update(_load_raw(l))
    return out


def t(key: str, **kwargs) -> str:
    msg = messages().get(key, key)
    if kwargs:
        try:
            return msg.format(**kwargs)
        except Exception:
            return msg
    return msg
