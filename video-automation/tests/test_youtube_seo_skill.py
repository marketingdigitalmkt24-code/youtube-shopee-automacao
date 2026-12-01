"""Testes do YouTube Agent Skill (SEO) e da revisão semanal de desempenho."""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "affiliate"))
sys.path.insert(0, str(ROOT / "seo"))

import youtube_agent_research as skill  # noqa: E402
import seo_performance_review as review  # noqa: E402


class SeoSkillTests(unittest.TestCase):
    def test_merge_adds_missing_search_words_without_repeating(self):
        self.assertEqual(skill.merge_search_phrase("Como aumentar as visualizações", "visualizações nos Reels"),
                         "Como aumentar as visualizações nos Reels")
        self.assertEqual(skill.merge_search_phrase("Como melhorar sua bio", "bio do Instagram"),
                         "Como melhorar sua bio do Instagram")
        self.assertEqual(skill.merge_search_phrase("Como usar Reels", "Reels"), "Como usar Reels")

    def test_suggestions_drop_old_years_banned_and_unrelated(self):
        research = {"suggestions": [
            "air fryer mondial vale a pena", "air fryer mondial 2019", "air fryer golpe",
            "receita de bolo", "air fryer mondial shopee",
        ]}
        ranked = skill.relevant_suggestions(research, "Air Fryer Mondial", "shopee", learnings={})
        self.assertIn("air fryer mondial vale a pena", ranked)
        self.assertIn("air fryer mondial shopee", ranked)
        self.assertNotIn("air fryer mondial 2019", ranked)
        self.assertNotIn("air fryer golpe", ranked)
        self.assertNotIn("receita de bolo", ranked)

    def test_learned_terms_change_ranking(self):
        research = {"suggestions": ["bio instagram ideias", "bio instagram para loja"]}
        base = skill.relevant_suggestions(research, "bio instagram", "instagram", learnings={})
        boosted = skill.relevant_suggestions(research, "bio instagram", "instagram",
                                             learnings={"boost_terms": {"loja": 1.5}})
        self.assertEqual(boosted[0], "bio instagram para loja")
        self.assertEqual(set(base), set(boosted))

    def test_vivaleve_never_promises_health_results(self):
        self.assertEqual(skill.remove_banned_words("Overnight Oats Emagrecedor", "vivaleve"), "Overnight Oats")
        tags = skill.build_tags(["chá detox", "bolo de cenoura", "receita para emagrecer"], channel="vivaleve")
        self.assertEqual(tags, ["bolo de cenoura"])

    def test_tags_respect_youtube_limit(self):
        tags = skill.build_tags([f"palavra chave numero {i} bem comprida" for i in range(60)])
        self.assertLessEqual(sum(len(t) + (2 if " " in t else 0) + 1 for t in tags), 500)

    def test_audit_flags_link_below_fold_and_missing_keyword(self):
        good = skill.seo_audit(
            "Bio do Instagram: como fazer | Seguidores Instagram",
            "👉 https://x.test/a\nBio do Instagram: veja como fazer.\n" + "texto " * 70,
            ["bio do instagram"], "bio do Instagram", link="https://x.test/a",
            suffix=" | Seguidores Instagram")
        self.assertEqual(good["issues"], [])
        bad = skill.seo_audit("Dica do dia", "texto " * 70 + "\nhttps://x.test/a", ["dica"],
                              "bio do Instagram", link="https://x.test/a")
        self.assertIn("link de conversão fora da área visível da descrição", bad["issues"])
        self.assertIn("palavra-chave principal incompleta no título", bad["issues"])
        self.assertLess(bad["score"], good["score"])

    def test_variant_explores_until_data_then_exploits_best(self):
        options = ["a", "b", "c"]
        self.assertEqual([skill.choose_variant("x", options, s, {}) for s in range(3)], ["a", "b", "c"])
        learned = {"hook_scores": {"a": {"videos": 5, "views_per_day": 1},
                                   "b": {"videos": 5, "views_per_day": 9},
                                   "c": {"videos": 5, "views_per_day": 2}}}
        picks = [skill.choose_variant("x", options, s, learned) for s in range(1, 8)]
        self.assertGreaterEqual(picks.count("b"), 5)

    def test_autocomplete_uses_plain_json_client_and_caches(self):
        class Response:
            content = json.dumps(["bio", ["bio instagram", "bio para instagram"]]).encode()
            def raise_for_status(self):
                pass
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(skill, "CACHE_DIR", Path(directory)), \
                mock.patch.object(skill.requests, "get", return_value=Response()) as get, \
                mock.patch.dict("os.environ", {}, clear=False):
            result = skill.research_keyword("bio instagram", "instagram")
            self.assertEqual(get.call_args.kwargs["params"]["client"], "firefox")
            self.assertIn("bio para instagram", result["suggestions"])
            calls = get.call_count
            skill.research_keyword("bio instagram", "instagram")
            self.assertEqual(get.call_count, calls)


class PerformanceReviewTests(unittest.TestCase):
    def video(self, vid, title, views, days, tags=(), privacy="public"):
        now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        return {"id": vid, "status": {"privacyStatus": privacy},
                "snippet": {"title": title, "tags": list(tags),
                            "publishedAt": (now - timedelta(days=days)).isoformat().replace("+00:00", "Z")},
                "statistics": {"viewCount": str(views), "likeCount": "1", "commentCount": "0"}}

    def test_summary_learns_winning_terms_and_ignores_private(self):
        now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        videos = [
            self.video("1", "Fone Bluetooth da Shopee: vale a pena?", 900, 3),
            self.video("2", "Fone Bluetooth TWS da Shopee: vale a pena?", 600, 3),
            self.video("3", "Caneca Térmica da Shopee: veja antes de comprar", 6, 3),
            self.video("4", "Organizador de Gaveta da Shopee: veja antes de comprar", 3, 3),
            self.video("5", "Lupa de Celular da Shopee: veja antes de comprar", 9, 3),
            self.video("6", "Teste privado", 99999, 3, privacy="private"),
        ]
        data = review.summarize(videos, "shopee", now=now)
        self.assertEqual(data["videos_analyzed"], 5)
        self.assertIn("bluetooth", data["boost_terms"])
        self.assertEqual(data["top_videos"][0]["id"], "1")
        self.assertIn("vale a pena?", data["hook_scores"])
        self.assertGreater(data["hook_scores"]["vale a pena?"]["views_per_day"],
                           data["hook_scores"]["veja antes de comprar"]["views_per_day"])
        self.assertIn("Relatório de SEO", review.report_markdown(data))

    def test_empty_channel_produces_safe_learnings(self):
        data = review.summarize([], "vivaleve")
        self.assertEqual(data["boost_terms"], {})
        self.assertTrue(data["recommendations"])


if __name__ == "__main__":
    unittest.main()
