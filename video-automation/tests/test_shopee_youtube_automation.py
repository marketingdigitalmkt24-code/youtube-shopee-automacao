from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "video-automation" / "affiliate"))

import generate_shopee_video as shopee
import upload_youtube


class ShopeeYouTubeAutomationTests(unittest.TestCase):
    def test_money_formatting(self):
        self.assertEqual(shopee.money(1234.5), "R$ 1.234,50")

    def test_safe_product_id(self):
        self.assertEqual(shopee.safe_id("123/45?"), "123-45-")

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
