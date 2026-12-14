from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "affiliate"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "seo"))

import shorts  # noqa: E402
from youtube_agent_research import profile  # noqa: E402


class ShortHookTests(unittest.TestCase):
    def test_profile_and_table_match(self):
        self.assertEqual(profile("shopee")["short_hooks"], list(shorts.SHORT_HOOKS))

    def test_narration_starts_with_hook_and_keeps_cta(self):
        text = shorts.build_short_narration("Mini Ventilador", "casa", code=1007, hook="você conhecia")
        self.assertTrue(text.startswith("Você conhecia esse? Mini Ventilador, da Shopee!"))
        self.assertIn("um, zero, zero, sete", text)
        self.assertTrue(shorts.build_short_narration("Mini Ventilador", "casa").startswith("Achadinho da Shopee"))

    def test_title_carries_hook_for_measurement(self):
        for key, (_, _, template) in shorts.SHORT_HOOKS.items():
            title = shorts.build_short_title("Mini Ventilador da Shopee: vale a pena? | casa", "Mini Ventilador", key)
            self.assertIn(key, title.lower())
            self.assertTrue(title.endswith("#shorts"))
            self.assertLessEqual(len(title), 100)
            self.assertNotIn("achadinho da shopee", title.lower())  # não polui o A/B do título principal

    def test_hook_rotates_without_data(self):
        picked = {shorts.choose_short_hook(seed, {}) for seed in range(8)}
        self.assertEqual(picked, set(shorts.SHORT_HOOKS))

    def test_best_hook_wins_with_data(self):
        scores = {key: {"videos": 5, "views_per_day": 1.0} for key in shorts.SHORT_HOOKS}
        scores["para tudo"]["views_per_day"] = 9.0
        picks = [shorts.choose_short_hook(seed, {"short_hook_scores": scores}) for seed in range(1, 4)]
        self.assertEqual(set(picks), {"para tudo"})

    def test_engagement_question_in_captions(self):
        caption = shorts.build_instagram_caption("Mini Ventilador", "casa", "Ótimo.", "#Shopee")
        self.assertIn("comentários", caption)
        self.assertIn("comentários", shorts.build_facebook_description("https://s.shopee.com.br/x", "Mini", "casa",
                                                                       "b", "#Shopee"))
        self.assertIn("comentários", shorts.build_short_description("https://s.shopee.com.br/x", "Mini", "casa",
                                                                    "#Shopee"))


class ShortHookScoreTests(unittest.TestCase):
    def test_summarize_scores_short_hooks(self):
        from seo_performance_review import summarize

        old = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat().replace("+00:00", "Z")
        videos = [{"id": str(n), "status": {"privacyStatus": "public"},
                   "snippet": {"title": shorts.build_short_title("", "Mini Ventilador", "para tudo"), "publishedAt": old},
                   "statistics": {"viewCount": "50"}} for n in range(3)]
        result = summarize(videos, "shopee")
        self.assertEqual(result["short_hook_scores"]["para tudo"]["videos"], 3)


if __name__ == "__main__":
    unittest.main()
