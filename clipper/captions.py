"""Auto-generated captions (Argentinian Spanish / rioplatense) for clips."""
from __future__ import annotations

MAP_NAMES = {
    "de_mirage": "Mirage",
    "de_inferno": "Inferno",
    "de_dust2": "Dust 2",
    "de_nuke": "Nuke",
    "de_overpass": "Overpass",
    "de_ancient": "Ancient",
    "de_anubis": "Anubis",
    "de_vertigo": "Vertigo",
    "de_train": "Train",
    "de_cache": "Cache",
    "de_cbble": "Cobblestone",
    "de_tuscan": "Tuscan",
    "cs_office": "Office",
    "cs_italy": "Italy",
    "cs_agency": "Agency",
    "cs_havana": "Havana",
    "de_lake": "Lake",
    "de_shorttrain": "Shorttrain",
    "de_shortdust": "Shortdust",
}

DEFAULT_TAGS = "#cs2 #counterstrike #cs2argentina #gaming #parati #fyp"

# {map} {n} {weapon} {hs}
CAPTION_TEMPLATES = {
    "kill": "{weapon} al pecho en {map} 🎯{hs}",
    "multi2": "Doble kill en {map} 🔥 {n} kills con la {weapon}{hs}",
    "multi3": "3K en {map} 🔥 {n} kills y se picó todo — {weapon}{hs}",
    "multi4": "4K en {map} 😤 mamita, {n} kills — {weapon}{hs}",
    "ace": "¡ACE en {map}! 💥 {n} kills con la {weapon}{hs} — andá a dormir",
}


def map_display(map_name: str | None) -> str:
    if not map_name:
        return "CS2"
    key = str(map_name).lower()
    if key in MAP_NAMES:
        return MAP_NAMES[key]
    # workshop/123/de_mirage -> Mirage ; strip common prefixes
    tail = key.split("/")[-1]
    for prefix in ("de_", "cs_", "ar_"):
        if tail.startswith(prefix):
            tail = tail[len(prefix):]
    return tail.replace("_", " ").title() or "CS2"


def build_caption(kind: str, *, map_name: str | None, kills_count: int, headshots: int = 0,
                  weapon: str | None = None, tags: str = DEFAULT_TAGS) -> str:
    template = CAPTION_TEMPLATES.get(kind) or CAPTION_TEMPLATES["multi2"]
    hs = ""
    if headshots > 0 and kills_count > 1:
        hs = f" ({headshots} de una)"
    elif headshots > 0 and kills_count == 1:
        hs = " de one tap"
    body = template.format(
        map=map_display(map_name), n=kills_count, weapon=weapon or "gun", hs=hs,
    )
    caption = body.strip()
    if tags:
        caption += "\n\n" + tags.strip()
    return caption[:2200]
