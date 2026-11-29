from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "video-automation" / "affiliate"))

import generate_shopee_video as shopee
import fetch_shopee_products as feed
import upload_youtube


class ShopeeYouTubeAutomationTests(unittest.TestCase):
    def test_money_formatting(self):
        self.assertEqual(shopee.money(1234.5), "R$ 1.234,50")

    def test_safe_product_id(self):
        self.assertEqual(shopee.safe_id("123/45?"), "123-45-")

    def test_official_api_payload_uses_selected_keyword(self):
        payload = json.loads(feed.build_payload("cozinha"))
        self.assertIn('productOfferV2(keyword: "cozinha"', payload["query"])
        self.assertIn("offerLink", payload["query"])

    def test_api_response_keeps_only_real_affiliate_offers(self):
        root = {"data": {"productOfferV2": {"nodes": [
            {"itemId": "123", "productName": "Produto real", "imageUrl": "https://img.example/a.jpg", "offerLink": "https://shopee.com.br/offer", "productLink": "https://shopee.com.br/product", "priceMin": "19.90"},
            {"itemId": "456", "productName": "Sem link", "imageUrl": "https://img.example/b.jpg", "offerLink": "http://inseguro.example/offer"},
            {"itemId": "x", "productName": "ID inválido", "imageUrl": "https://img.example/c.jpg", "offerLink": "https://shopee.com.br/offer"}
        ]}}}
        products = feed.normalize_products(root, "cozinha")
        self.assertEqual(len(products), 1)
        self.assertEqual(products[0]["item_id"], "123")
        self.assertEqual(products[0]["affiliate_url"], "https://shopee.com.br/offer")
        self.assertEqual(products[0]["keyword"], "cozinha")

    def test_shopee_requires_its_dedicated_oauth_token(self):
        with patch.dict(os.environ, {
            "YOUTUBE_CLIENT_ID": "client-id",
            "YOUTUBE_CLIENT_SECRET": "client-secret",
            "YOUTUBE_REFRESH_TOKEN": "another-channel-token",
        }, clear=True):
            with self.assertRaisesRegex(RuntimeError, "YOUTUBE_REFRESH_TOKEN_SHOPEE"):
                upload_youtube.youtube_client("shopee")

    def test_shopee_uses_only_its_dedicated_oauth_token(self):
        with patch.dict(os.environ, {
            "YOUTUBE_CLIENT_ID": "client-id",
            "YOUTUBE_CLIENT_SECRET": "client-secret",
            "YOUTUBE_REFRESH_TOKEN": "another-channel-token",
            "YOUTUBE_REFRESH_TOKEN_SHOPEE": "shopee-only-token",
        }, clear=True), patch.object(upload_youtube, "Credentials") as credentials, patch.object(upload_youtube, "Request"), patch.object(upload_youtube, "build"):
            upload_youtube.youtube_client("shopee")
            self.assertEqual(credentials.call_args.kwargs["refresh_token"], "shopee-only-token")


if __name__ == "__main__":
    unittest.main()
