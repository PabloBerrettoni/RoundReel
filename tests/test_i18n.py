"""Localization tests: English is the default, Spanish is available."""
from __future__ import annotations

import json
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from clipper import ai_titles, i18n
from clipper.config import DEFAULTS


class I18nTests(unittest.TestCase):
    def tearDown(self):
        i18n.set_language("en")

    def test_locale_files_have_matching_keys(self):
        base = Path(i18n.LOCALES_DIR)
        en = json.loads((base / "en.json").read_text(encoding="utf-8"))
        es = json.loads((base / "es.json").read_text(encoding="utf-8"))
        pt = json.loads((base / "pt.json").read_text(encoding="utf-8"))
        self.assertEqual(set(en), set(es))
        self.assertEqual(set(en), set(pt))
        self.assertGreater(len(en), 100)
        self.assertIn("settings.title", en)
        self.assertEqual(en["settings.title"], "Settings")
        self.assertEqual(es["settings.title"], "Configuración")
        self.assertEqual(pt["settings.title"], "Configurações")

    def test_english_is_default(self):
        self.assertEqual(DEFAULTS["app"]["language"], "en")
        i18n.set_language(None)
        self.assertEqual(i18n.get_language(), "en")
        self.assertIn("Open CS2", i18n.t("status.idle"))
        self.assertEqual(i18n.t("mic.default_name"), "Windows default microphone")

    def test_spanish_switch(self):
        i18n.set_language("es")
        self.assertEqual(i18n.get_language(), "es")
        self.assertIn("Abrí CS2", i18n.t("status.idle"))
        self.assertEqual(i18n.t("mic.default_name"), "Micrófono predeterminado de Windows")
        i18n.set_language("en")
        self.assertEqual(i18n.t("mic.default_name"), "Windows default microphone")

    def test_portuguese_switch(self):
        self.assertEqual(i18n.normalize_lang("pt-BR"), "pt")
        self.assertEqual(i18n.normalize_lang("pt"), "pt")
        i18n.set_language("pt-BR")
        self.assertEqual(i18n.get_language(), "pt")
        self.assertIn("Abra o CS2", i18n.t("status.idle"))
        self.assertEqual(i18n.t("mic.default_name"), "Microfone padrão do Windows")
        self.assertEqual(i18n.t("settings.open_folder"), "Abrir pasta de clipes")
        i18n.set_language("en")

    def test_local_title_follows_language(self):
        clip = {"kind": "multi2", "kills_count": 2, "weapon": "AK-47", "map": "de_dust2"}
        i18n.set_language("en")
        en_title = ai_titles.local_title(clip, rng=random.Random(1)).lower()
        self.assertIn("dust 2", en_title)
        self.assertNotIn("chiteado", en_title)
        i18n.set_language("es")
        es_title = ai_titles.local_title(clip, rng=random.Random(1)).lower()
        self.assertIn("dust 2", es_title)
        self.assertIn("#cs2argentina", es_title)
        self.assertTrue(any(w in es_title for w in (
            "chiteado", "reportan", "jugadón", "banear", "mirá", "pov", "nadie", "creer")))
        i18n.set_language("pt")
        pt_title = ai_titles.local_title(clip, rng=random.Random(1)).lower()
        self.assertIn("dust 2", pt_title)
        self.assertTrue("cheat" in pt_title or "pov" in pt_title or "ninguém" in pt_title or "olha" in pt_title)
        self.assertNotIn("chiteado", pt_title)
        self.assertIn("#cs2brasil", pt_title)


if __name__ == "__main__":
    unittest.main(verbosity=2)
