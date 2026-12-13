"""Agenda variável (quantidade por dia), análise de visualizações e vitrine do GitHub Pages."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date as Date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
for folder in ("affiliate", "seo", "site", "monitor"):
    sys.path.insert(0, str(ROOT / "video-automation" / folder))

import build_site
import daily_plan
import posting_analysis
import shorts


def empty() -> dict:
    return {"plans": {}, "days": {}}


class DailyPlanTests(unittest.TestCase):
    def test_before_start_keeps_full_schedule(self):
        plan = daily_plan.plan_for("2026-12-12", empty())
        self.assertEqual(plan["slots"], list(range(1, 11)))
        self.assertEqual(daily_plan.horizontal_slots("2026-12-12", empty()), [1, 3, 5, 7, 9])
        self.assertTrue(shorts.slot_has_horizontal(1, "2026-12-12"))
        self.assertFalse(shorts.slot_has_horizontal(2, "2026-12-12"))

    def test_counts_change_every_day_and_cover_all_arms(self):
        experiment = empty()
        counts = []
        start = Date.fromisoformat(daily_plan.EXPERIMENT_START)
        for offset in range(24):
            day = (start + timedelta(days=offset)).isoformat()
            plan = daily_plan.plan_for(day, experiment)
            experiment["plans"][day] = plan
            counts.append(plan["count"])
            self.assertEqual(len(plan["slots"]), plan["count"])
            self.assertEqual(len(set(plan["slots"])), plan["count"])
            self.assertTrue(all(1 <= s <= 10 for s in plan["slots"]))
        self.assertTrue(all(a != b for a, b in zip(counts, counts[1:])), counts)
        self.assertEqual(set(counts[:18]), set(daily_plan.ARMS))

    def test_exploits_best_count_but_never_repeats_yesterday(self):
        experiment = empty()
        for i, (count, views) in enumerate([(5, 100), (6, 120), (7, 900), (8, 300), (9, 200), (10, 250)] * 3):
            experiment["days"][f"2026-11-{i + 1:02d}"] = {"shorts": count, "views_d3": views}
        chosen = []
        for offset in range(30):
            day = (Date(2027, 1, 1) + timedelta(days=offset)).isoformat()
            experiment["plans"][day] = daily_plan.plan_for(day, experiment)
            chosen.append(experiment["plans"][day]["count"])
        self.assertGreater(chosen.count(7), 10)  # melhor quantidade domina
        self.assertTrue(all(a != b for a, b in zip(chosen, chosen[1:])))

    def test_stored_plan_never_changes_and_slot_11_always_active(self):
        experiment = {"plans": {"2026-12-20": {"count": 5, "slots": [2, 4, 6, 8, 10]}}, "days": {}}
        self.assertEqual(daily_plan.plan_for("2026-12-20", experiment)["slots"], [2, 4, 6, 8, 10])
        self.assertTrue(daily_plan.slot_active("2026-12-20", 11, experiment))
        self.assertFalse(daily_plan.slot_active("2026-12-20", 1, experiment))
        self.assertEqual(daily_plan.horizontal_slots("2026-12-20", experiment), [2, 6, 10])

    def test_monitor_only_watches_planned_slots(self):
        import publication_monitor as monitor
        config = monitor.ChannelConfig.load(ROOT / "video-automation" / "monitor" / "channel.json")
        now = datetime(2026, 12, 20, 23, 0, tzinfo=timezone.utc)  # 20:00 Brasília
        with patch.object(monitor, "planned_slots", return_value={2, 4, 6, 8, 10}):
            today = [s["slot"] for s in monitor.due_slots(config, now) if s["today"]]
        self.assertEqual(today, [2, 4, 6, 8])


def video(day_utc: str, title: str, views: int, seconds: int = 9) -> dict:
    return {"status": {"privacyStatus": "public"},
            "snippet": {"publishedAt": day_utc, "title": title},
            "statistics": {"viewCount": str(views)}, "contentDetails": {"duration": f"PT{seconds}S"}}


class PostingAnalysisTests(unittest.TestCase):
    def test_freezes_mature_days_and_writes_next_plans(self):
        videos = [video("2026-12-14T12:00:00Z", "A #shorts", 300), video("2026-12-14T15:00:00Z", "B #shorts", 200),
                  video("2026-12-14T12:01:00Z", "A horizontal", 50, seconds=40),
                  video("2026-12-16T12:00:00Z", "C #shorts", 999)]
        experiment = posting_analysis.update_experiment(empty(), videos, "2026-12-17")
        day = experiment["days"]["2026-12-14"]
        self.assertEqual((day["shorts"], day["horizontals"], day["views_d3"]), (2, 1, 550))
        self.assertNotIn("views_d3", experiment["days"]["2026-12-16"])  # ainda não maduro
        self.assertIn("2026-12-19", experiment["plans"])
        # Medição congelada não muda depois.
        videos[0]["statistics"]["viewCount"] = "5000"
        experiment = posting_analysis.update_experiment(experiment, videos, "2026-12-18")
        self.assertEqual(experiment["days"]["2026-12-14"]["views_d3"], 550)
        self.assertIn("Experimento de quantidade", posting_analysis.report_markdown(experiment, "2026-12-18"))


class SiteTests(unittest.TestCase):
    def markers(self):
        site = {"name": "Mop Spray", "category": "limpeza", "affiliate_url": "https://s.shopee.com.br/x",
                "summary": "🛒 COMPRE AQUI: https://s.shopee.com.br/x\nConheça Mop Spray, um achadinho.\n#Shopee",
                "tags": ["mop spray", "mop shopee"]}
        return [
            {"privacy_status": "public", "video_id": "SHORT1", "format": "short", "content_id": "1",
             "title": "Mop Spray da Shopee #shorts", "date": "2026-12-12", "site": site},
            {"privacy_status": "public", "video_id": "MAIN1", "content_id": "1", "title": "Mop Spray da Shopee",
             "date": "2026-12-12", "uploaded_at": "2026-12-12T11:05:00Z", "site": site},
            {"privacy_status": "private", "video_id": "TEST", "content_id": "2", "title": "teste"},
            {"privacy_status": "public", "video_id": "OLD1", "content_id": "3", "title": "Garrafa Térmica da Shopee: veja"},
        ]

    def test_build_pages_with_video_schema_and_sitemap(self):
        entries = build_site.build_entries(self.markers())
        self.assertEqual({e["video_id"] for e in entries}, {"MAIN1", "OLD1"})  # horizontal preferido; privado fora
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            urls = build_site.build(entries, out)
            page = (out / "p" / "mop-spray-1.html").read_text(encoding="utf-8")
            self.assertIn('"@type": "VideoObject"', page)
            self.assertIn("https://www.youtube.com/embed/MAIN1", page)
            self.assertIn('rel="sponsored nofollow noopener"', page)
            self.assertIn("Conheça Mop Spray", page)
            self.assertNotIn("R$", page)
            sitemap = (out / "sitemap.xml").read_text(encoding="utf-8")
            self.assertIn("<video:player_loc>https://www.youtube.com/embed/MAIN1", sitemap)
            self.assertIn("Sitemap:", (out / "robots.txt").read_text())
            self.assertTrue((out / f"{build_site.INDEXNOW_KEY}.txt").is_file())
            self.assertTrue((out / "c" / "limpeza.html").is_file())
            self.assertEqual(len(urls), len(set(urls)))


if __name__ == "__main__":
    unittest.main()


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class SiteAffiliateLinkTests(unittest.TestCase):
    def old_entry(self):
        markers = [{"privacy_status": "public", "video_id": "vid1", "content_id": "123", "date": "2026-12-01",
                    "title": "Mini Ventilador da Shopee: vale a pena? | casa", "uploaded_at": "2026-12-01T11:00:00Z"}]
        return build_site.build_entries(markers)

    def test_old_pages_get_affiliate_link_from_youtube_description(self):
        entries = self.old_entry()
        self.assertEqual(entries[0]["affiliate_url"], "")
        snippet = {"title": "Mini Ventilador da Shopee: vale a pena? | casa", "tags": ["ventilador"],
                   "description": "🛒 Link: https://s.shopee.com.br/AbC123\nMini ventilador portátil."}
        with patch.dict("os.environ", {"YOUTUBE_REFRESH_TOKEN_SHOPEE": "x"}), \
                patch("seo_performance_review.access_token", return_value="tok"), \
                patch.object(build_site.requests, "get",
                             return_value=FakeResponse({"items": [{"id": "vid1", "snippet": snippet}]})):
            self.assertEqual(build_site.enrich_from_youtube(entries), 1)
        self.assertEqual(entries[0]["affiliate_url"], "https://s.shopee.com.br/AbC123")
        self.assertEqual(entries[0]["category"], "casa")
        page = build_site.product_page(entries[0], [])
        self.assertIn("Link para comprar (Shopee)", page)
        self.assertIn('rel="sponsored nofollow noopener"', page)

    def test_enrich_without_token_does_nothing(self):
        with patch.dict("os.environ", {"YOUTUBE_REFRESH_TOKEN_SHOPEE": ""}):
            self.assertEqual(build_site.enrich_from_youtube(self.old_entry()), 0)


class PlaylistTests(unittest.TestCase):
    def test_titles_and_categories(self):
        import playlists

        self.assertEqual(playlists.playlist_title("casa"), "Achadinhos Shopee: Casa")
        self.assertEqual(playlists.playlist_title("achadinhos shopee"), "Achadinhos Shopee: Variedades")
        self.assertEqual(playlists.category_from_title("Produto da Shopee: gancho | cozinha #shorts"), "cozinha")
        self.assertEqual(playlists.category_from_title("Sem categoria"), "")

    def test_add_never_raises(self):
        import playlists

        class Broken:
            def playlists(self):
                raise RuntimeError("insufficientPermissions")

        self.assertEqual(playlists.add_to_category_playlist(Broken(), "vid", "casa"), "")

    def test_add_creates_playlist_once_and_inserts(self):
        import playlists
        from unittest.mock import MagicMock

        youtube = MagicMock()
        youtube.playlists().insert().execute.return_value = {"id": "PL1"}
        cache = {}
        self.assertEqual(playlists.add_to_category_playlist(youtube, "v1", "casa", cache), "PL1")
        self.assertEqual(playlists.add_to_category_playlist(youtube, "v2", "casa", cache), "PL1")
        self.assertEqual(cache, {"Achadinhos Shopee: Casa": "PL1"})

    def test_backfill_picks_public_videos_not_in_playlists(self):
        import playlist_backfill

        videos = [
            {"id": "a", "status": {"privacyStatus": "public"},
             "snippet": {"publishedAt": "2026-12-01", "title": "X da Shopee | casa"}},
            {"id": "b", "status": {"privacyStatus": "public"},
             "snippet": {"publishedAt": "2026-12-03", "title": "Y da Shopee | beleza"}},
            {"id": "c", "status": {"privacyStatus": "private"}, "snippet": {"publishedAt": "2026-12-04"}},
            {"id": "d", "status": {"privacyStatus": "public"}, "snippet": {"publishedAt": "2026-12-05"}},
        ]
        self.assertEqual(playlist_backfill.pending_videos(videos, {"d"}, 5), [("b", "beleza"), ("a", "casa")])


class AnalyticsReportTests(unittest.TestCase):
    def test_report_shows_traffic_sources(self):
        experiment = {"plans": {}, "days": {}, "analytics": {
            "period": "2026-11-14 a 2026-12-11",
            "daily": {"2026-12-11": {"views": 300, "minutes": 40, "subscribers": 2}},
            "traffic": [{"source": "SHORTS", "name": "Feed do Shorts", "views": 250, "share": 83.3}]}}
        text = posting_analysis.report_markdown(experiment, "2026-12-12")
        self.assertIn("Feed do Shorts | 250 | 83.3%", text)
        self.assertIn("| 2026-12-11 | 300 | 40 | 2 |", text)


class CustomDomainTests(unittest.TestCase):
    def head(self, status, location=""):
        class Response:
            status_code = status
            headers = {"Location": location}
        return Response()

    def test_redirect_to_custom_domain_is_used(self):
        with patch.object(build_site.requests, "head",
                          return_value=self.head(301, "https://achadinhosnainternet.online/youtube-shopee-automacao/")):
            self.assertEqual(build_site.resolve_site_url(), "https://achadinhosnainternet.online/")

    def test_without_custom_domain_keeps_github_pages(self):
        with patch.object(build_site.requests, "head", return_value=self.head(200)):
            self.assertEqual(build_site.resolve_site_url(), build_site.PAGES_URL)


class QuotaSafetyTests(unittest.TestCase):
    def test_backfill_only_uses_leftover_quota_window(self):
        import playlist_backfill
        from zoneinfo import ZoneInfo

        sp = ZoneInfo("America/Sao_Paulo")
        self.assertTrue(playlist_backfill.in_leftover_window(datetime(2026, 12, 13, 3, 17, tzinfo=sp)))
        self.assertFalse(playlist_backfill.in_leftover_window(datetime(2026, 12, 13, 18, 30, tzinfo=sp)))

    def test_quota_error_flags_stop(self):
        import playlists

        class NoQuota:
            def playlists(self):
                raise RuntimeError("you have exceeded your quota")

        playlists.QUOTA_HIT = False
        playlists.add_to_category_playlist(NoQuota(), "vid", "casa")
        self.assertTrue(playlists.QUOTA_HIT)
        playlists.QUOTA_HIT = False

    def test_upload_does_not_spend_quota_on_playlists(self):
        source = (ROOT / "video-automation" / "affiliate" / "upload_youtube.py").read_text(encoding="utf-8")
        self.assertNotIn("add_to_category_playlist", source)
