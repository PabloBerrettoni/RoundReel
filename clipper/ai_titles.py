"""Catchy Argentinian Spanish (rioplatense) titles for clips.

The "Generar título con IA" button calls generate_title():
  * if [ai].api_key is configured it asks an OpenAI-compatible chat completions endpoint
    with the clip's real context (kill timings, HS, smoke/flash/low-HP cues + optional note);
  * otherwise (or on any error) it uses the built-in context-aware, clickbaiter generator.
"""
from __future__ import annotations

import json
import os
import random
import re
import sqlite3
import time
from typing import Any

from .captions import DEFAULT_TAGS, map_display
from .i18n import get_language
from .util import log

SLANG_TAGS = "#cs2 #counterstrike #cs2argentina #gaming #parati #fyp #argentina"
SLANG_TAGS_EN = "#cs2 #counterstrike #cs2clips #gaming #fyp #foryou #clips"
SLANG_TAGS_PT = "#cs2 #counterstrike #cs2brasil #gaming #fyp #foryou #brasil"

KIND_WORD = {
    "ace": "ACE",
    "multi4": "4K",
    "multi3": "3K",
    "multi2": "doble kill",
    "kill": "kill",
}
KIND_WORD_EN = {
    "ace": "ACE",
    "multi4": "4K",
    "multi3": "3K",
    "multi2": "double kill",
    "kill": "kill",
}
KIND_WORD_PT = {
    "ace": "ACE",
    "multi4": "4K",
    "multi3": "3K",
    "multi2": "double kill",
    "kill": "kill",
}


def _clip_kills(clip: dict) -> list[dict]:
    kills = [k for k in (clip.get("kills") or []) if isinstance(k, dict)]
    kills.sort(key=lambda k: float(k.get("offset") or 0))
    return kills


def build_clip_context(clip: dict, current: str | None = None,
                       context_note: str | None = None) -> dict[str, Any]:
    """Structured, real facts about the clip used by both the local and LLM title generators."""
    kills = _clip_kills(clip)
    n = int(clip.get("kills_count") or len(kills) or 1)
    headshots = int(clip.get("headshots") or sum(1 for k in kills if k.get("headshot")))
    gaps = []
    for a, b in zip(kills, kills[1:]):
        try:
            gap = round(max(0.0, float(b.get("offset") or 0) - float(a.get("offset") or 0)), 2)
        except (TypeError, ValueError):
            continue
        gaps.append(gap)
    weapons: list[str] = []
    for k in kills:
        w = str(k.get("weapon") or "").strip()
        if w and w not in weapons:
            weapons.append(w)
    if not weapons and clip.get("weapon"):
        weapons = [str(clip.get("weapon"))]

    def _num(v) -> int:
        try:
            return int(v or 0)
        except (TypeError, ValueError):
            return 0

    smoke_kills = sum(1 for k in kills if _num(k.get("smoked")) >= 80)
    flash_kills = sum(1 for k in kills if _num(k.get("flashed")) >= 120)
    healths = []
    for k in kills:
        h = k.get("health")
        if h is not None:
            try:
                hi = int(h)
            except (TypeError, ValueError):
                continue
            if hi > 0:
                healths.append(hi)
    low_hp_kills = sum(1 for h in healths if h <= 25)
    fast_pairs = sum(1 for g in gaps if g <= 2.5)

    return {
        "jugada": KIND_WORD.get(clip.get("kind") or "kill", clip.get("kind") or "kill"),
        "tipo": clip.get("kind") or "kill",
        "mapa": map_display(clip.get("map")),
        "modo": clip.get("mode"),
        "ronda": clip.get("round"),
        "kills": n,
        "headshots": headshots,
        "todas_headshot": bool(n > 0 and headshots >= n),
        "armas": weapons,
        "arma_principal": clip.get("weapon") or (weapons[0] if weapons else "gun"),
        "ganamos_la_ronda": bool(clip.get("player_won")) if clip.get("player_won") is not None else None,
        "kills_desde_humo": smoke_kills,
        "kills_cegado": flash_kills,
        "kills_con_poca_vida": low_hp_kills,
        "vida_minima": min(healths) if healths else None,
        "separacion_entre_kills_seg": gaps,
        "kills_rapidas": fast_pairs,
        "secuencia": [{
            "orden": i + 1,
            "offset_seg": k.get("offset"),
            "arma": k.get("weapon"),
            "headshot": bool(k.get("headshot")),
            "humo": _num(k.get("smoked")),
            "flash": _num(k.get("flashed")),
            "vida": k.get("health"),
        } for i, k in enumerate(kills)],
        "contexto_extra": _clean_note(context_note),
        "titulo_actual": current or clip.get("caption"),
    }


def _clean_note(note: str | None, max_len: int = 110) -> str:
    s = re.sub(r"\s+", " ", str(note or "")).strip().strip("\"'«»")
    s = re.sub(r"[.\s]+$", "", s)
    if len(s) > max_len:
        s = s[:max_len].rsplit(" ", 1)[0].rstrip(",;:")
    return s


def _fit_line(text: str, max_len: int = 125) -> str:
    text = re.sub(r"\s{2,}", " ", text).strip()
    if len(text) <= max_len:
        return text
    cut = text[:max_len].rsplit(" ", 1)[0].rstrip(" ,;:—–-")
    return (cut or text[:max_len]) + "…"


def local_title(clip: dict, *, rng: random.Random | None = None, with_tags: bool = True,
                context: str | None = None, lang: str | None = None) -> str:
    """Built-in context-aware clickbaiter title generator (English or Argentinian Spanish)."""
    rng = rng or random.Random()
    raw_lang = str(lang or get_language() or "en").lower()
    lang = "es" if raw_lang.startswith("es") else ("pt" if raw_lang.startswith("pt") else "en")
    ctx = build_clip_context(clip)
    kind = clip.get("kind") or "kill"
    n = int(clip.get("kills_count") or 1)
    weapon = clip.get("weapon") or "gun"
    map_name = map_display(clip.get("map"))
    hs = int(clip.get("headshots") or 0)
    words = KIND_WORD_PT if lang == "pt" else (KIND_WORD_EN if lang == "en" else KIND_WORD)
    word = words.get(kind, f"{n}K")
    note = _clean_note(context)

    if lang == "pt":
        play = f"{word} em {map_name} com {weapon}"
        short = f"{word} em {map_name}"
        if note:
            templates = [
                "{note} 😱 Sorte ou cheat?",
                "Me reportam por cheat? {note} 😳",
                "POV: {note} e começam a me chamar de cheater 😭",
                "{note} e ainda {short} 😳",
                "Sorte ou cheat? {note} 😳",
                "{note} e me reportam por cheat 😭",
            ]
            tpl = rng.choice(templates)
            body = _fit_first_line(tpl, note, short, play, [], 125)
        else:
            mods: list[str] = []
            if ctx.get("kills_desde_humo", 0) > 0:
                mods.append("através do smoke")
            if hs > 0:
                if n > 1 and hs >= n:
                    mods.append("todos de one tap")
                elif n > 1:
                    mods.append(f"{hs} de one tap")
                else:
                    mods.append("de one tap")
            if ctx.get("kills_cegado", 0) > 0:
                mods.append("cegado")
            if ctx.get("kills_con_poca_vida", 0) > 0 and ctx.get("vida_minima") is not None:
                mods.append(f"com {ctx['vida_minima']} de vida")
            if ctx.get("kills_rapidas", 0) > 0 and n > 1:
                mods.append("em sequência")
            if clip.get("player_won"):
                mods.append("e ganhamos o round")
            rng.shuffle(mods)
            templates = [
                "Me reportam por cheat? 😳 {play}{mods}",
                "Sorte ou cheat? 😳 {play}{mods}",
                "POV: {play}{mods} e me chamam de cheater 😭",
                "Olha o que foi isso 😱 {play}{mods}",
                "Não acredito nisso 😭 {play}{mods}",
                "{Play}{mods} e me reportam por cheat 😭",
                "Ninguém: … eu: {play}{mods} 😭",
                "Vou ser banido por isso 😭 {play}{mods}",
            ]
            tpl = rng.choice(templates)
            chosen: list[str] = []
            for m in mods:
                if len(chosen) >= 2:
                    break
                cand = chosen + [m]
                if len(_fit_first_line(tpl, "", short, play, cand, 125)) <= 125:
                    raw = tpl.format(note="", short=short, play=play,
                                     Play=play[:1].upper() + play[1:],
                                     mods=" " + " ".join(cand))
                    if len(raw) <= 125:
                        chosen = cand
            body = _fit_first_line(tpl, "", short, play, chosen, 125)
        if with_tags:
            body += "\n\n" + SLANG_TAGS_PT
        return body[:2200]

    if lang == "en":
        play = f"{word} on {map_name} with the {weapon}"
        short = f"{word} on {map_name}"
        if note:
            templates = [
                "{note} 😱 Lucky or cheating?",
                "Report me for cheating? {note} 😳",
                "POV: {note} and they start calling me a cheater 😭",
                "{note} — and {short} too 😳",
                "Lucky or cheating? {note} 😳",
                "{note} and they report me for cheating 😭",
            ]
            tpl = rng.choice(templates)
            body = _fit_first_line(tpl, note, short, play, [], 125)
        else:
            mods: list[str] = []
            if ctx.get("kills_desde_humo", 0) > 0:
                mods.append("through the smoke")
            if hs > 0:
                if n > 1 and hs >= n:
                    mods.append("all one-taps")
                elif n > 1:
                    mods.append(f"{hs} one-taps")
                else:
                    mods.append("one-tap")
            if ctx.get("kills_cegado", 0) > 0:
                mods.append("while blind")
            if ctx.get("kills_con_poca_vida", 0) > 0 and ctx.get("vida_minima") is not None:
                mods.append(f"at {ctx['vida_minima']} HP")
            if ctx.get("kills_rapidas", 0) > 0 and n > 1:
                mods.append("back-to-back")
            if clip.get("player_won"):
                mods.append("and we won the round")
            rng.shuffle(mods)
            templates = [
                "Report me for cheating? 😳 {play}{mods}",
                "Lucky or cheating? 😳 {play}{mods}",
                "POV: {play}{mods} and they call me a cheater 😭",
                "Look at this play 😱 {play}{mods}",
                "I can't believe this 😭 {play}{mods}",
                "{Play}{mods} and they report me for cheating 😭",
                "Nobody: … me: {play}{mods} 😭",
                "I'm getting banned for this 😭 {play}{mods}",
            ]
            tpl = rng.choice(templates)
            chosen: list[str] = []
            for m in mods:
                if len(chosen) >= 2:
                    break
                cand = chosen + [m]
                if len(_fit_first_line(tpl, "", short, play, cand, 125)) <= 125:
                    raw = tpl.format(note="", short=short, play=play,
                                     Play=play[:1].upper() + play[1:],
                                     mods=" " + " ".join(cand))
                    if len(raw) <= 125:
                        chosen = cand
            body = _fit_first_line(tpl, "", short, play, chosen, 125)
        if with_tags:
            body += "\n\n" + SLANG_TAGS_EN
        return body[:2200]

    play = f"{word} en {map_name} con la {weapon}"
    short = f"{word} en {map_name}"
    if note:
        # The user's note becomes the main hook; clickbait tail adds the "chiteado" vibe.
        templates = [
            "{note} 😱 ¿chiteado o jugadón?",
            "¿Me reportan por chiteado? {note} 😳",
            "POV: {note} y me empiezan a llamar chiteado 😭",
            "{note} y encima {short} 😳",
            "¿Chiteado o jugadón? {note} 😳",
            "{note} y me reportan por chiteado 😭",
        ]
        tpl = rng.choice(templates)
        origin_line = _fit_first_line(tpl, note, short, play, [], 125)
        body = origin_line
    else:
        mods = []
        if ctx.get("kills_desde_humo", 0) > 0:
            mods.append("entre humo" if ctx["kills_desde_humo"] == 1 else "a través del humo")
        if hs > 0:
            if n > 1 and hs >= n:
                mods.append("todos de one tap")
            elif n > 1:
                mods.append(f"{hs} de one tap")
            else:
                mods.append("de one tap")
        if ctx.get("kills_cegado", 0) > 0:
            mods.append("a ciegas")
        if ctx.get("kills_con_poca_vida", 0) > 0 and ctx.get("vida_minima") is not None:
            mods.append(f"a {ctx['vida_minima']} de vida")
        if ctx.get("kills_rapidas", 0) > 0 and n > 1:
            mods.append("al hilo")
        if clip.get("player_won"):
            mods.append("y ganamos la ronda")
        rng.shuffle(mods)  # vary which real context cues show up on every click
        templates = [
            "¿Me reportan por chiteado? 😳 {play}{mods}",
            "¿Chiteado o jugadón? 😳 {play}{mods}",
            "POV: {play}{mods} y me llaman chiteado 😭",
            "Mirá lo que fue esto 😱 {play}{mods}",
            "No me lo puedo creer 😭 {play}{mods}",
            "{Play}{mods} y me reportan por chiteado 😭",
            "Nadie: … yo: {play}{mods} 😭",
            "Me van a banear por esto 😭 {play}{mods}",
        ]
        tpl = rng.choice(templates)
        # Add modifiers in priority order while keeping the first line short and punchy.
        chosen = []
        for m in mods:
            if len(chosen) >= 2:
                break
            cand = chosen + [m]
            if len(_fit_first_line(tpl, "", short, play, cand, 125)) <= 125:
                # only accept if it didn't get truncated by _fit_line
                raw = tpl.format(note="", short=short, play=play,
                                 Play=play[:1].upper() + play[1:],
                                 mods=" " + " ".join(cand))
                if len(raw) <= 125:
                    chosen = cand
        line = _fit_first_line(tpl, "", short, play, chosen, 125)
        body = line
    if with_tags:
        body += "\n\n" + SLANG_TAGS
    return body[:2200]


def _fit_first_line(tpl: str, note: str, short: str, play: str, mods: list[str],
                    max_len: int) -> str:
    def render(note_text: str, mods_list: list[str]) -> str:
        mods_s = (" " + " ".join(mods_list)) if mods_list else ""
        line = tpl.format(note=note_text, short=short, play=play,
                          Play=play[:1].upper() + play[1:], mods=mods_s)
        return _fit_line(line, max_len)

    line = render(note, mods)
    if note and len(line) > max_len:
        short_note = _clean_note(note, 70)
        line = render(short_note, mods)
    return line


def _clean_ai_text(text: str) -> str:
    text = (text or "").strip()
    text = re.sub(r"^```[a-z]*\s*|\s*```$", "", text, flags=re.I | re.S).strip()
    # drop wrapping quotes if the model added them
    if len(text) >= 2 and text[0] in "\"'«" and text[-1] in "\"'»":
        text = text[1:-1].strip()
    # collapse excessive blank lines
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text[:2200]


def _call_llm(api_key: str, api_base: str, model: str, timeout: float, clip: dict,
              current: str | None, context: str | None = None, lang: str = "en") -> str:
    import requests

    ctx = build_clip_context(clip, current=current, context_note=context)
    if lang == "es":
        system = (
            "Sos el editor de clips de un creador argentino de Counter-Strike 2 (Buenos Aires). "
            "Escribí UN título/caption viral para TikTok o Instagram Reels, en español rioplatense "
            "con voseo y slang (jugadón, la rompí, se picó, andá a dormir, mamita, qué bestia, una locura). "
            "Estilo CLICKBAITERO con gancho fuerte: preguntas tipo '¿Chiteado o jugadón?', "
            "'¿Me reportan por chiteado?', 'POV:', 'Nadie:', 'Mirá lo que fue esto', 'No me lo puedo creer', "
            "exageración sana y 1-3 emojis. "
            "Usá SOLO el contexto real del clip; si viene contexto_extra, convertilo en el gancho principal "
            "sin inventar detalles que no estén ahí. Si hay kills_desde_humo, kills_cegado, poca vida, "
            "todos headshot o kills rápidas, aprovechalos. "
            "Primera línea de hasta 120 caracteres, después una línea en blanco y 5 a 8 hashtags relevantes "
            "(incluí #cs2 #counterstrike #cs2argentina #parati #fyp). "
            "Sin comillas, sin explicaciones, sin markdown."
        )
        user_msg = ("Contexto real del clip (JSON):\n" + json.dumps(ctx, ensure_ascii=False, indent=2)
                    + "\n\nGenerá el título clickbaitero.")
    elif lang == "pt":
        system = (
            "Você é o editor de clipes de um criador brasileiro de Counter-Strike 2. "
            "Escreva UM título/caption viral para TikTok ou Instagram Reels em português do Brasil, "
            "com gíria e estilo CLICKBAITERO: perguntas tipo 'Sorte ou cheat?', 'Me reportam por cheat?', "
            "'POV:', 'Ninguém:… eu:', 'Olha o que foi isso', 'Não acredito nisso', exagero leve e 1-3 emojis. "
            "Use SÓ o contexto real do clipe; se vier contexto_extra, transforme no gancho principal sem inventar "
            "detalhes. Se houver kills_desde_humo, kills_cegado, pouca vida, todos headshot ou kills rápidas, "
            "aproveite. Primeira linha de até 120 caracteres, depois uma linha em branco e 5 a 8 hashtags "
            "relevantes (inclua #cs2 #counterstrike #cs2brasil #fyp). Sem aspas, sem explicações, sem markdown."
        )
        user_msg = ("Contexto real do clipe (JSON):\n" + json.dumps(ctx, ensure_ascii=False, indent=2)
                    + "\n\nGere o título clickbaitero.")
    else:
        system = (
            "You are the clip editor for a Counter-Strike 2 creator. "
            "Write ONE viral title/caption for TikTok or Instagram Reels in punchy English "
            "with clickbait energy: questions like 'Lucky or cheating?', 'Report me for cheating?', "
            "'POV:', 'Nobody:', 'Look at this play', 'I can't believe this', light exaggeration and 1-3 emojis. "
            "Use ONLY the real clip context; if contexto_extra is present, make it the main hook without "
            "inventing details. If kills_desde_humo, kills_cegado, low health, all headshots or fast kills "
            "appear, use them. First line max 120 characters, then a blank line and 5 to 8 relevant hashtags "
            "(include #cs2 #counterstrike #fyp). No quotes, no explanations, no markdown."
        )
        user_msg = ("Real clip context (JSON):\n" + json.dumps(ctx, ensure_ascii=False, indent=2)
                    + "\n\nWrite the clickbait title.")
    url = api_base.rstrip("/") + "/chat/completions"
    r = requests.post(
        url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "RoundReel/0.2",
            "x-opencode-session": "roundreel-titles",
        },
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user_msg},
            ],
            "temperature": 0.9,
            "max_tokens": 250,
        },
        timeout=timeout,
    )
    r.raise_for_status()
    data = r.json()
    return _clean_ai_text(data["choices"][0]["message"]["content"])


def _opencode_go_key() -> str:
    """Reuse the OpenCode Go login already configured on this PC (no static key to expire)."""
    env_key = str(os.environ.get("OPENCODE_API_KEY") or "").strip()
    if env_key:
        return env_key
    db = os.path.join(os.path.expanduser("~"), ".local", "share", "opencode", "opencode.db")
    if not os.path.exists(db):
        return ""
    try:
        con = sqlite3.connect("file:" + db.replace("\\", "/") + "?mode=ro", uri=True, timeout=2)
        try:
            row = con.execute(
                "SELECT value FROM credential WHERE integration_id='opencode' AND active='1' "
                "ORDER BY time_updated DESC LIMIT 1"
            ).fetchone()
        finally:
            con.close()
        if not row:
            return ""
        val = json.loads(row[0])
        access = str(val.get("access") or "").strip()
        expires = val.get("expires")
        if not access:
            return ""
        try:
            if expires and float(expires) < time.time() * 1000:
                # Expired in OpenCode's DB too; prompt OpenCode once to refresh it.
                return ""
        except (TypeError, ValueError):
            pass
        return access
    except Exception as e:
        log.debug("Could not read OpenCode Go credential: %s", e)
        return ""


def _resolve_api_key(ai: dict) -> str:
    explicit = str(ai.get("api_key") or os.environ.get("ROUNDREEL_AI_KEY") or os.environ.get("CS2CLIPPER_AI_KEY") or "").strip()
    if explicit:
        return explicit
    base = str(ai.get("api_base") or "")
    if "opencode.ai" in base:
        return _opencode_go_key()
    return ""


def generate_title(cfg, clip: dict, current: str | None = None,
                   context: str | None = None) -> dict[str, Any]:
    """Return {"caption": str, "source": "api"|"local"}."""
    ai = cfg.section("ai") if cfg is not None else {}
    lang = get_language()
    api_key = _resolve_api_key(ai)
    api_base = str(ai.get("api_base") or "").strip()
    model = str(ai.get("model") or "").strip()
    if api_key and api_base and model:
        try:
            text = _call_llm(api_key, api_base, model, float(ai.get("timeout") or 25),
                             clip, current, context=context, lang=lang)
            if text:
                return {"caption": text, "source": "api"}
        except Exception as e:
            log.warning("AI title request failed (%s); using local generator", e)
    rng = random.Random()  # fresh randomness on every click
    return {"caption": local_title(clip, rng=rng, context=context, lang=lang), "source": "local"}
