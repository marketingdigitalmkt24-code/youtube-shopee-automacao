"""Aprendizado de crescimento: vídeos fora da curva, categorias, público novo e escolha do produto."""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "affiliate"))
sys.path.insert(0, str(ROOT / "seo"))

import fetch_shopee_products as feed  # noqa: E402
import posting_analysis  # noqa: E402
import seo_performance_review as review  # noqa: E402

NOW = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)


def video(vid, title, views, age_days=10):
    published = (NOW - timedelta(days=age_days)).isoformat().replace("+00:00", "Z")
    return {"id": vid, "status": {"privacyStatus": "public"},
            "snippet": {"title": title, "publishedAt": published, "tags": []},
            "statistics": {"viewCount": str(views)}}


class BreakoutTests(unittest.TestCase):
    def setUp(self):
        videos = [video(f"c{i}", f"Pote Hermético {i} da Shopee | cozinha #shorts", 5) for i in range(6)]
        videos += [video(f"m{i}", f"Sandália {i} da Shopee: vale a pena? | moda #shorts", 300) for i in range(2)]
        videos += [video("h1", "Mesa Dobrável da Shopee | casa", 0)]
        self.data = review.summarize(videos, "shopee", now=NOW)

    def test_breakouts_are_twice_the_median_with_category_and_format(self):
        ids = [v["id"] for v in self.data["breakout_videos"]]
        self.assertEqual(sorted(ids), ["m0", "m1"])
        first = self.data["breakout_videos"][0]
        self.assertEqual((first["category"], first["format"]), ("moda", "short"))
        self.assertGreaterEqual(first["x_median"], 2)
        self.assertEqual(self.data["breakout_categories"], {"moda": 2})
        self.assertEqual(self.data["breakout_short_share"], 100)

    def test_floor_avoids_flagging_one_view_videos(self):
        data = review.summarize([video(f"x{i}", f"Item {i} | casa", i % 2) for i in range(10)], "shopee", now=NOW)
        self.assertEqual(data["breakout_videos"], [])

    def test_category_scores_and_report(self):
        cats = self.data["category_scores"]
        self.assertGreater(cats["moda"]["views_per_day"], cats["cozinha"]["views_per_day"])
        self.assertLess(cats["cozinha"]["lift"], 0)
        report = review.report_markdown({**self.data, "viral_references": []})
        self.assertIn("Vídeos fora da curva", report)
        self.assertIn("Desempenho por categoria", report)

    def test_title_category(self):
        self.assertEqual(review.title_category("X da Shopee | Casa e Decoração #shorts"), "casa e decoração")
        self.assertEqual(review.title_category("sem categoria"), "")


class AudienceTests(unittest.TestCase):
    def test_split_and_next_goal(self):
        split = posting_analysis.audience_split([["UNSUBSCRIBED", 900, 50], ["SUBSCRIBED", 100, 10]])
        self.assertEqual(split["non_subscriber_share"], 90.0)
        self.assertIsNone(split["next_goal"])
        split = posting_analysis.audience_split([["UNSUBSCRIBED", 60, 5], ["SUBSCRIBED", 40, 4]])
        self.assertEqual(split["next_goal"], 70)
        self.assertEqual(posting_analysis.audience_split([]), {})

    def test_report_shows_non_subscribers(self):
        experiment = {"summary": {}, "days": {}, "analytics": {"period": "a", "audience":
                      posting_analysis.audience_split([["UNSUBSCRIBED", 80, 5], ["SUBSCRIBED", 20, 1]])}}
        report = posting_analysis.report_markdown(experiment, "2026-12-14")
        self.assertIn("80.0% das views vêm de quem não é inscrito", report)


class LearningBoostTests(unittest.TestCase):
    LEARNINGS = {"boost_terms": {"sandalia": 1.2, "feminina": 0.8}, "weak_terms": {"serum": -0.9}}

    def product(self, item_id, name):
        return {"item_id": item_id, "name": name, "sales": 500, "rating": 4.8, "commission_rate": 0.1}

    def test_boost_is_bounded_and_signed(self):
        self.assertEqual(feed.learning_boost(self.product("1", "Sandália Feminina Plataforma"), self.LEARNINGS),
                         feed.LEARNING_BOOST_MAX)
        self.assertLess(feed.learning_boost(self.product("2", "Serum Facial Vitamina"), self.LEARNINGS), 0)
        self.assertEqual(feed.learning_boost(self.product("3", "Serum"), None), 0.0)

    def test_learnings_break_ties_but_default_ranking_is_unchanged(self):
        items = [self.product("1", "Serum Facial Vitamina C"), self.product("2", "Sandália Feminina Plataforma")]
        self.assertEqual(feed.rank_products([dict(p) for p in items])[0]["learning_boost"], 0.0)
        ranked = feed.rank_products([dict(p) for p in items], learnings=self.LEARNINGS)
        self.assertEqual(ranked[0]["item_id"], "2")


if __name__ == "__main__":
    unittest.main()
