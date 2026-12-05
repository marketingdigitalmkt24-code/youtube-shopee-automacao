"""Radar viral (YouTube Agent Skill): Shorts em alta no nicho -> produto real da Shopee."""
from __future__ import annotations

import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "video-automation" / "affiliate"))
sys.path.insert(0, str(ROOT / "video-automation" / "seo"))

import fetch_shopee_products as feed
import youtube_agent_research as skill

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)


def fake_get(calls):
    def get(resource, params):
        calls.append((resource, params))
        if resource == "search":
            return {"items": [
                {"id": {"videoId": "AAA"}, "snippet": {"title": "MINI PROCESSADOR elétrico #shopee",
                 "channelId": "other", "channelTitle": "Canal X", "publishedAt": "2026-12-04T12:00:00Z"}},
                {"id": {"videoId": "BBB"}, "snippet": {"title": "organizador de geladeira acrílico",
                 "channelId": "other", "channelTitle": "Canal Y", "publishedAt": "2026-12-01T12:00:00Z"}},
                {"id": {"videoId": "OWN"}, "snippet": {"title": "nosso vídeo", "channelId": "MINE",
                 "publishedAt": "2026-12-04T12:00:00Z"}},
                {"id": {"videoId": "LONG"}, "snippet": {"title": "vídeo longo de mop giratório",
                 "channelId": "other", "publishedAt": "2026-12-04T12:00:00Z"}},
                {"id": {"videoId": "LOW"}, "snippet": {"title": "lixeira automática sensor",
                 "channelId": "other", "publishedAt": "2026-12-04T12:00:00Z"}},
            ]}
        return {"items": [
            {"id": "AAA", "statistics": {"viewCount": "48000"}, "contentDetails": {"duration": "PT32S"}},
            {"id": "BBB", "statistics": {"viewCount": "96000"}, "contentDetails": {"duration": "PT55S"}},
            {"id": "LONG", "statistics": {"viewCount": "900000"}, "contentDetails": {"duration": "PT12M"}},
            {"id": "LOW", "statistics": {"viewCount": "200"}, "contentDetails": {"duration": "PT20S"}},
        ]}
    return get


class ViralRadarTests(unittest.TestCase):
    def test_viral_shorts_ranks_by_views_per_hour_and_filters(self):
        calls = []
        rows = skill.viral_shorts("shopee", fake_get(calls), max_queries=1,
                                  exclude_channel_id="MINE", now=NOW)
        # AAA: 48000/24h = 2000/h ; BBB: 96000/96h = 1000/h. Próprio canal, vídeo longo e
        # poucas views ficam de fora.
        self.assertEqual([row["video_id"] for row in rows], ["AAA", "BBB"])
        self.assertEqual(rows[0]["views_per_hour"], 2000.0)
        search = calls[0][1]
        self.assertEqual(search["order"], "viewCount")
        self.assertEqual(search["videoDuration"], "short")
        self.assertEqual(search["regionCode"], "BR")
        self.assertEqual(search["publishedAfter"], "2026-11-28T12:00:00Z")
        # Só metadados: nenhuma chamada além de search/videos.
        self.assertEqual({resource for resource, _ in calls}, {"search", "videos"})

    def test_quota_error_does_not_break_radar(self):
        def broken(resource, params):
            raise RuntimeError("quotaExceeded")
        self.assertEqual(skill.viral_shorts("shopee", broken, now=NOW), [])

    def test_product_phrase_extraction(self):
        cases = {
            "MINI PROCESSADOR ELÉTRICO que salvou minha cozinha #shopee #achadinhos": "mini processador elétrico",
            "Achadinhos da Shopee 🔥 organizador de geladeira acrílico | parte 3": "organizador de geladeira acrílico",
            "Testei o mop giratório da Shopee!!": "mop giratório",
            "5 achadinhos da shopee pra sua casa": "",
            "ACHADINHOS SHOPEE #shorts": "",
        }
        for title, expected in cases.items():
            self.assertEqual(skill.viral_product_phrase(title, "shopee"), expected, title)

    def test_viral_topics_dedupe(self):
        rows = [{"title": "Mop giratório da Shopee"}, {"title": "MOP GIRATÓRIO top"},
                {"title": "achadinhos shopee"}, {"title": "garrafa térmica inox"}]
        self.assertEqual([t for t, _ in feed.viral_topics(rows)], ["mop giratório", "garrafa térmica inox"])

    def test_match_requires_product_words_in_listing_title(self):
        offers = [
            {"item_id": "1", "name": "Mini Processador Elétrico de Alimentos USB 250ml", "sales": 800, "rating": 4.8},
            {"item_id": "2", "name": "Processador de Alimentos Manual", "sales": 800},  # só 1 palavra em comum
            {"item_id": "3", "name": "Camiseta Básica Algodão", "sales": 800},
            {"item_id": "4", "name": "Mini Processador Elétrico Inox", "sales": 3},  # quase sem vendas
            {"item_id": "5", "name": "Mini Processador Elétrico Vidro", "sales": 900, "rating": 3.6},
        ]
        found = feed.match_viral_products("mini processador elétrico", {"video_id": "AAA", "views_per_hour": 2000}, offers)
        self.assertEqual([p["item_id"] for p in found], ["1"])
        self.assertEqual(found[0]["viral_reference"]["video_id"], "AAA")
        self.assertIn("Radar viral", found[0]["discovery_source"])

    def test_viral_bonus_in_score(self):
        base = {"item_id": "1", "name": "Mop Giratório Balde", "sales": 100, "rating": 4.8}
        viral = {**base, "viral_reference": {"views_per_hour": 5000}}
        self.assertGreater(feed.product_score(viral), feed.product_score(base) + 5)

    def test_daily_cache_is_reused(self):
        cached = {"shorts": [{"video_id": "AAA", "title": "mop giratório"}]}
        with patch("video_common.read_release_json", return_value=cached), \
                patch("youtube_agent_research.viral_shorts") as search:
            self.assertEqual(feed.load_viral_references("2026-12-05"), cached["shorts"])
            search.assert_not_called()

    def test_trends_slot_uses_radar_then_backup_then_google_trends(self):
        viral = [{"item_id": "10", "name": "Mop Giratório Balde", "sales": 5,
                  "viral_reference": {"views_per_hour": 900}, "trending_topic": "mop giratório"},
                 {"item_id": "30", "name": "Repetidor Wifi Sem Fio", "sales": 12, "viral_match": "link",
                  "viral_reference": {"views_per_hour": 50}}]
        backup = [{"item_id": "20", "name": "Garrafa Térmica Inox", "sales": 90000, "rating": 4.9}]
        env = {"SHOPEE_APP_ID": "x", "SHOPEE_APP_SECRET": "y", "SHOPEE_DISCOVERY_MODE": "", "SHOPEE_VIRAL_RADAR": "1"}
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, env), \
                patch.object(feed, "fetch_viral_products", return_value=(viral, ["mop giratório"])), \
                patch.object(feed, "fetch_products", return_value=backup), \
                patch.object(feed, "fetch_trending_products") as trends, \
                patch.object(sys, "argv", ["x", "--slot", "1", "--date", "2026-12-05", "--output", f"{tmp}/o.json"]):
            feed.main()
            data = json.loads(Path(f"{tmp}/o.json").read_text())
            trends.assert_not_called()
        self.assertEqual(data["discovery_mode"], "viral_radar_crosschecked")
        # O viral vem primeiro mesmo com menos vendas; o mais vendido fica de reserva.
        self.assertEqual([p["item_id"] for p in data["products"]], ["30", "10", "20"])

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, env), \
                patch.object(feed, "fetch_viral_products", return_value=([], [])), \
                patch.object(feed, "fetch_trending_products", return_value=(backup, ["x"])), \
                patch.object(sys, "argv", ["x", "--slot", "4", "--date", "2026-12-05", "--output", f"{tmp}/o.json"]):
            feed.main()
            data = json.loads(Path(f"{tmp}/o.json").read_text())
        self.assertEqual(data["discovery_mode"], "google_trends_crosschecked")

    def test_shop_link_in_description_gives_exact_product(self):
        row = {"video_id": "AAA", "title": "APROVEITA A INTERNET PELA CASA TODA #achadinhos",
               "description": "Compre aqui 👉 https://s.shopee.com.br/2BGuG0Vbtm\n#achadinhos",
               "views_per_hour": 7532.0}
        self.assertEqual(skill.viral_shop_links(row), ["https://s.shopee.com.br/2BGuG0Vbtm"])
        offer = {"item_id": "22334455", "name": "Repetidor de Sinal Wifi 300Mbps", "sales": 5000, "rating": 4.8}
        with patch.object(feed, "resolve_shopee_item_id", return_value="22334455") as resolve, \
                patch.object(feed, "fetch_product_by_item_id", return_value=[offer]):
            found = feed.fetch_linked_viral_products([row], "x", "y")
        resolve.assert_called_once_with("https://s.shopee.com.br/2BGuG0Vbtm")
        self.assertEqual(found[0]["item_id"], "22334455")
        self.assertEqual(found[0]["viral_match"], "link")
        self.assertEqual(found[0]["viral_reference"]["video_id"], "AAA")

    def test_resolve_item_id_from_redirect(self):
        class Hop:
            headers = {"Location": "https://shopee.com.br/universal-link/product/111/22334455?smtt=0"}

        class Final:
            history = [Hop()]
            url = "https://shopee.com.br/Repetidor-Wifi-i.111.22334455"
            headers = {"Content-Type": "text/html"}
            text = ""
        with patch.object(feed.requests, "get", return_value=Final()):
            self.assertEqual(feed.resolve_shopee_item_id("https://s.shopee.com.br/x"), "22334455")

    def test_resolve_item_id_from_opaanlp_path(self):
        class Final:
            history = []
            url = "https://shopee.com.br/opaanlp/526273502/29341631673?__mobile__=1&exp_group=rollout"
            headers = {"Content-Type": "text/html"}
            text = ""
        with patch.object(feed.requests, "get", return_value=Final()):
            self.assertEqual(feed.resolve_shopee_item_id("https://s.shopee.com.br/x"), "29341631673")

    def test_exact_linked_product_outranks_title_match(self):
        base = {"name": "Mop Giratório Balde", "sales": 1000, "rating": 4.8,
                "viral_reference": {"views_per_hour": 500}}
        linked = {**base, "item_id": "1", "viral_match": "link"}
        title = {**base, "item_id": "2", "viral_match": "title"}
        self.assertEqual([p["item_id"] for p in feed.rank_products([title, linked])], ["1", "2"])
        self.assertEqual(skill.viral_product_phrase("ENTRE NO GRUPO VIP DE PROMOÇÕES", "shopee"), "")

    def test_description_phrase_when_title_is_only_hook(self):
        row = {"title": "SUA CASA VAI PARECER OUTRA COM ISSO! #shopee",
               "description": "Luminária de LED com sensor de presença 👇\nhttps://s.shopee.com.br/abc"}
        self.assertEqual(skill.viral_description_phrase(row, "shopee"), "luminária de led com sensor")

    def test_report_lists_viral_references(self):
        import seo_performance_review as review
        data = review.summarize([], "shopee", now=NOW)
        data["viral_references"] = [{"video_id": "AAA", "title": "Mop", "channel_title": "X",
                                     "views_per_hour": 10.0, "product": "mop giratório"}]
        self.assertIn("Shorts virais do nicho", review.report_markdown(data))


if __name__ == "__main__":
    unittest.main()
