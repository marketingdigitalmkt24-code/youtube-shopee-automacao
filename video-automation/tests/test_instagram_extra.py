from __future__ import annotations

import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "affiliate"))

import instagram_extra as extra  # noqa: E402

TZ = ZoneInfo("America/Sao_Paulo")


class InstagramExtraScheduleTests(unittest.TestCase):
    def test_default_mix_reaches_about_30_with_main_posts(self):
        plan = extra.schedule(22)
        kinds = [kind for _, kind, _ in plan]
        self.assertEqual(len(plan), 22)
        self.assertEqual(plan[0][2], 7 * 60 + 15)
        self.assertEqual(plan[-1][2], 23 * 60 + 15)
        self.assertEqual({kinds.count(k) for k in ("carousel", "image", "reels")} <= {3, 4}, True)
        self.assertGreaterEqual(kinds.count("story"), 10)
        for a, b in zip(kinds, kinds[1:]):  # sempre intercalado
            self.assertNotEqual((a, b), ("carousel", "carousel"))

    def test_disabled_with_zero(self):
        with patch.dict("os.environ", {"INSTAGRAM_EXTRA_PER_DAY": "0"}):
            self.assertEqual(extra.schedule(), [])

    def test_due_picks_latest_pending_and_skips_old(self):
        plan = extra.schedule(22)
        first, second = plan[0], plan[1]
        at = lambda minute: datetime(2026, 12, 14, minute // 60, minute % 60, tzinfo=TZ)
        self.assertEqual(extra.due_item(at(first[2] + 5), set(), 22), (1, first[1]))
        self.assertIsNone(extra.due_item(at(first[2] + 5), {1}, 22))
        self.assertEqual(extra.due_item(at(second[2] + 1), set(), 22), (2, second[1]))
        self.assertIsNone(extra.due_item(at(first[2] - 1), set(), 22))

    def test_markers(self):
        name = extra.marker_name("2026-12-14", 3, "story", "123")
        self.assertEqual(name, "instagram-extra-2026-12-14-03-story-item-123.json")
        self.assertNotIn("-product-", name)  # não tira produtos do rodízio do YouTube
        self.assertEqual(extra.done_indexes({name, "test-instagram-extra-2026-12-14-05-image-item-9.json"},
                                            "2026-12-14"), {3})


class InstagramCarouselCaptionTests(unittest.TestCase):
    def test_lists_each_product_with_code_and_bio(self):
        items = [{"keyword": "cozinha", "display_name": f"Produto {n}", "code_info": {"code": 1000 + n},
                  "hashtags": "#AchadinhosShopee #Cozinha #Shopee"} for n in range(1, 6)]
        caption = extra.carousel_caption(items)
        self.assertTrue(caption.startswith("5 achadinhos de cozinha da Shopee"))
        self.assertIn("link da biografia", caption)
        self.assertIn("3. Produto 3 — código 1003", caption)
        self.assertNotIn("R$", caption)
        self.assertLessEqual(len(caption.splitlines()[-1].split()), 5)


class InstagramCardTests(unittest.TestCase):
    def test_cards_render_in_instagram_sizes(self):
        import tempfile

        from PIL import Image

        from instagram_cards import FEED, SQUARE, STORY, make_carousel_photo, make_instagram_card

        with tempfile.TemporaryDirectory() as folder:
            photo = Path(folder) / "p.jpg"
            Image.new("RGB", (640, 480), (30, 90, 200)).save(photo)
            for size in (FEED, SQUARE, STORY):
                out = make_instagram_card(photo, "Mini Ventilador Portátil USB", Path(folder) / f"{size[1]}.jpg",
                                          "casa", 1014, size)
                with Image.open(out) as image:
                    self.assertEqual(image.size, size)
            with Image.open(make_carousel_photo(photo, Path(folder) / "c.jpg")) as image:
                self.assertEqual(image.size, SQUARE)


if __name__ == "__main__":
    unittest.main()
