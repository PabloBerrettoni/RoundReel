"""Tests for the context-aware clickbaiter title generator."""
from __future__ import annotations

import random
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from clipper.ai_titles import (_resolve_api_key, build_clip_context, generate_title,
                               local_title)
from clipper.config import Config

CLIP = {
    "kind": "multi2", "kills_count": 2, "headshots": 1, "weapon": "AK-47",
    "map": "de_dust2", "player_won": True, "round": 5,
    "kills": [
        {"offset": 10.0, "weapon": "AK-47", "headshot": True, "smoked": 180, "flashed": 0, "health": 18},
        {"offset": 11.2, "weapon": "AK-47", "headshot": False, "smoked": 120, "flashed": 0, "health": 18},
    ],
}


class TitleTests(unittest.TestCase):
    def test_context_from_clip(self):
        ctx = build_clip_context(CLIP, context_note="Dos kills a través del humo y salí mirando al tercero")
        self.assertEqual(ctx["mapa"], "Dust 2")
        self.assertEqual(ctx["kills"], 2)
        self.assertEqual(ctx["kills_desde_humo"], 2)
        self.assertEqual(ctx["kills_rapidas"], 1)
        self.assertEqual(ctx["vida_minima"], 18)
        self.assertIn("salí mirando al tercero", ctx["contexto_extra"])
        self.assertEqual(len(ctx["secuencia"]), 2)

    def test_note_becomes_main_hook(self):
        title = local_title(CLIP, rng=random.Random(1), lang="es",
                            context="Dos kills a través del humo y salí mirando al tercero")
        first = title.split("\n\n")[0]
        self.assertIn("Dos kills a través del humo y salí mirando al tercero", first)
        self.assertTrue(any(w in first.lower() for w in ("chiteado", "reportan", "jugadón")))
        self.assertLessEqual(len(first), 125)
        self.assertIn("#cs2", title)
        self.assertIn("#counterstrike", title)

    def test_auto_titles_use_context_without_truncation(self):
        for seed in range(10):
            title = local_title(CLIP, rng=random.Random(seed), lang="es")
            first = title.split("\n\n")[0]
            self.assertLessEqual(len(first), 125)
            self.assertFalse(first.endswith("…"))
            self.assertIn("Dust 2", first)
            self.assertTrue(any(w in first.lower() for w in (
                "chiteado", "reportan", "jugadón", "mirá", "pov", "nadie", "banear", "creer")))
        # smoke + low HP cues are available in the context pool
        titles = [local_title(CLIP, rng=random.Random(i), lang="es").split("\n\n")[0] for i in range(30)]
        self.assertTrue(any("humo" in t for t in titles))
        self.assertTrue(any("vida" in t for t in titles))

    def test_english_title_generator(self):
        title = local_title(CLIP, rng=random.Random(1), lang="en",
                            context="two kills through smoke")
        first = title.split("\n\n")[0]
        self.assertIn("two kills through smoke", first)
        self.assertTrue(any(w in first.lower() for w in ("lucky", "cheating", "cheater")))
        self.assertIn("#cs2", title)
        self.assertIn("#fyp", title)
        self.assertNotIn("chiteado", title.lower())

    def test_generate_title_falls_back_to_local_with_context(self):
        cfg = Config()
        with patch("clipper.ai_titles._resolve_api_key", return_value=""):
            res = generate_title(cfg, CLIP, context="Me salió un 2K desde el humo")
        self.assertEqual(res["source"], "local")
        self.assertIn("Me salió un 2K desde el humo", res["caption"])

    def test_opencode_go_base_uses_opencode_credential(self):
        with patch("clipper.ai_titles._opencode_go_key", return_value="st_test") as fn:
            key = _resolve_api_key({"api_base": "https://opencode.ai/inference/go/v1", "api_key": ""})
        self.assertEqual(key, "st_test")
        fn.assert_called_once()
        # explicit key wins over the DB lookup
        with patch("clipper.ai_titles._opencode_go_key") as fn2:
            self.assertEqual(_resolve_api_key({"api_base": "https://opencode.ai/inference/go/v1",
                                               "api_key": "sk-explicit"}), "sk-explicit")
        fn2.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
