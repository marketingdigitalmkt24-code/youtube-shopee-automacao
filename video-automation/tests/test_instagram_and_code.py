"""Instagram (Reels) e código do produto no site principal."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "video-automation" / "affiliate"))

import product_code
import shorts

CODE = {"code": 4821, "url": "https://achadinhosnainternet.online/codigo/4821",
        "site": "https://achadinhosnainternet.online", "site_label": "achadinhosnainternet.online"}


class Resp:
    def __init__(self, status, payload, headers=None):
        self.status_code, self.payload, self.headers = status, payload, headers or {}
        self.content = b"x"

    def json(self):
        return self.payload


PRODUCT = {"item_id": "123", "shop_id": "9", "name": "Mini Ventilador", "affiliate_url": "https://s.shopee.com.br/x",
           "image_url": "https://cf.shopee.com.br/a.jpg", "product_url": "https://shopee.com.br/p"}


class ProductCodeTests(unittest.TestCase):
    def test_code_from_slot_list(self):
        payload = {"ok": True, "products": [{"item_id": "999", "code": 1111}, {"item_id": "123", "code": 4821}]}
        self.assertEqual(product_code.code_from_payload(payload, "123"),
                         (4821, "https://achadinhosnainternet.online/codigo/4821"))

    def test_code_from_direct_registration(self):
        payload = {"ok": True, "code": 5555, "code_url": "https://achadinhosnainternet.online/codigo/5555"}
        self.assertEqual(product_code.code_from_payload(payload, "123")[0], 5555)

    def test_no_code_for_other_products(self):
        self.assertIsNone(product_code.code_from_payload({"products": [{"item_id": "9", "code": 1234}]}, "123"))

    def test_body_has_token_slot_and_product_under_limit(self):
        body = product_code.request_body("t" * 40, 11, PRODUCT)
        self.assertEqual(body["slot"], 1)
        self.assertEqual(body["product"]["item_id"], "123")
        self.assertEqual(body["automation_token"], "t" * 40)

    def test_without_token_never_calls_site(self):
        with patch.dict("os.environ", {"SEO_AGENT_TOKEN": "", "SHOPEE_FEED_CRON_SECRET": ""}), \
                patch.object(product_code.requests, "post") as post:
            self.assertIsNone(product_code.fetch_product_code(PRODUCT, 1))
            post.assert_not_called()

    def test_auth_error_is_skipped(self):
        with patch.dict("os.environ", {"SEO_AGENT_TOKEN": "x" * 40}), \
                patch.object(product_code.requests, "post", return_value=Resp(401, {}, {"X-Automation-Auth": "mismatch"})):
            self.assertIsNone(product_code.fetch_product_code(PRODUCT, 1))

    def test_spoken_code(self):
        self.assertEqual(product_code.spoken_code(1001), "um, zero, zero, um")
        self.assertEqual(product_code.spoken_code(4821), "quatro, oito, dois, um")


class InstagramTextTests(unittest.TestCase):
    def test_youtube_short_says_channel_and_code(self):
        text = shorts.build_short_narration("Mini Ventilador", "casa", code=1007)
        self.assertIn("Visita o canal e procura o produto pelo código: um, zero, zero, sete", text)
        self.assertIn("achadinhos na internet ponto online", text)
        self.assertIn("vídeo completo", shorts.build_short_narration("Mini Ventilador", "casa"))

    def test_narration_says_code_and_site(self):
        text = shorts.build_short_narration("Mini Ventilador", "casa", platform="instagram", code=4821)
        self.assertIn("quatro, oito, dois, um", text)
        self.assertIn("Visita o site pelo link na bio e digita o código", text)
        self.assertIn("bio", shorts.build_short_narration("Mini Ventilador", "casa", platform="instagram"))

    def test_caption_has_code_and_no_clickable_promise(self):
        caption = shorts.build_instagram_caption("Mini Ventilador", "casa", "Ótimo.", "#AchadinhosShopee #Shopee", CODE,
                                                 ["mini ventilador portatil", "ventilador de mesa"])
        lines = caption.splitlines()
        self.assertEqual(lines[0], "Mini Ventilador da Shopee: achadinho de casa 🛒")
        self.assertIn(shorts.PROFILE_PLACEHOLDER, lines[1])
        self.assertIn("biografia", lines[1])
        self.assertIn("código 4821", lines[2])
        self.assertIn("Buscas: Mini Ventilador shopee · casa shopee · mini ventilador portatil", caption)
        self.assertLessEqual(caption.count("#"), 5)

    def test_profile_is_filled_at_publish_time(self):
        import upload_instagram

        caption = shorts.build_instagram_caption("Mini", "casa", "b", "#a", None)
        self.assertIn("toque em @achadinhos.na.internet_", upload_instagram.fill_profile(caption, "achadinhos.na.internet_"))

    def test_short_and_facebook_descriptions_keep_link_first(self):
        line = product_code.code_line(CODE)
        short = shorts.build_short_description("https://s.shopee.com.br/x", "Mini", "casa", "#a", code_line=line)
        self.assertTrue(short.splitlines()[0].endswith("https://s.shopee.com.br/x"))
        self.assertIn("4821", short.splitlines()[2])
        facebook = shorts.build_facebook_description("https://s.shopee.com.br/t", "Mini", "casa", "b", "#a",
                                                     code_line=line)
        self.assertIn("https://s.shopee.com.br/t", facebook.splitlines()[1])
        self.assertIn("4821", facebook.splitlines()[2])

    def test_instagram_follows_facebook_slots(self):
        with patch.dict("os.environ", {"INSTAGRAM_SLOTS": "", "FACEBOOK_SLOTS": "2,4"}):
            self.assertTrue(shorts.slot_posts_instagram(2))
            self.assertFalse(shorts.slot_posts_instagram(3))
        with patch.dict("os.environ", {"INSTAGRAM_SLOTS": "5"}):
            self.assertTrue(shorts.slot_posts_instagram(5))
            self.assertTrue(shorts.slot_posts_instagram(11))


class InstagramUploaderTests(unittest.TestCase):
    def test_host_by_token_type(self):
        import upload_instagram

        self.assertEqual(upload_instagram.graph_host("IGAAabc"), "https://graph.instagram.com")
        self.assertEqual(upload_instagram.graph_host("EAAabc"), "https://graph.facebook.com")

    def test_account_from_page(self):
        import upload_instagram

        page = Resp(200, {"instagram_business_account": {"id": "1784", "username": "achadinhos"}})
        with patch.dict("os.environ", {"FACEBOOK_PAGE_ID": "55"}), \
                patch.object(upload_instagram.requests, "get", return_value=page):
            self.assertEqual(upload_instagram.resolve_account("EAAtoken", ""), ("1784", "achadinhos"))

    def test_page_without_instagram_explains(self):
        import upload_instagram

        with patch.dict("os.environ", {"FACEBOOK_PAGE_ID": "55"}), \
                patch.object(upload_instagram.requests, "get", return_value=Resp(200, {"id": "55"})):
            with self.assertRaises(RuntimeError):
                upload_instagram.resolve_account("EAAtoken", "")



class ProductPayloadTypesTests(unittest.TestCase):
    def test_shopee_strings_become_numbers_and_empty_urls_null(self):
        raw = {**PRODUCT, "price_min": "39.9", "price_max": "49.90", "rating": "4.8", "sales": 1200,
               "product_url": "", "shop_name": ""}
        item = product_code.request_body("t" * 40, 3, raw)["product"]
        self.assertEqual((item["price_min"], item["price_max"], item["rating"], item["sales"]), (39.9, 49.9, 4.8, 1200))
        self.assertIsNone(item["product_url"])
        self.assertIsNone(item["shop_name"])

    def test_without_numeric_shop_id_no_product_is_sent(self):
        self.assertNotIn("product", product_code.request_body("t" * 40, 3, {**PRODUCT, "shop_id": ""}))


if __name__ == "__main__":
    unittest.main()
