"""Postagem no Facebook: vídeo próprio ("clique no link da descrição") + link de rastreio."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "video-automation" / "affiliate"))

import fetch_shopee_products as feed
import shorts
import upload_facebook

TRACK = "https://s.shopee.com.br/FBtrack1"


class FacebookPageTokenTests(unittest.TestCase):
    @staticmethod
    def _get(responses):
        def fake(url, params=None, timeout=None):
            response = MagicMock()
            response.json.return_value = responses[url.rsplit("/", 1)[-1]]
            return response
        return fake

    def test_user_token_is_exchanged_for_page_token(self):
        fake = self._get({"me": {"id": "999"}, "123": {"access_token": "PAGE"}})
        with patch.object(upload_facebook.requests, "get", side_effect=fake):
            self.assertEqual(upload_facebook.page_token("123", "USER"), "PAGE")

    def test_page_token_is_kept(self):
        fake = self._get({"me": {"id": "123"}})
        with patch.object(upload_facebook.requests, "get", side_effect=fake):
            self.assertEqual(upload_facebook.page_token("123", "PAGE"), "PAGE")


class FacebookBuildersTests(unittest.TestCase):
    def test_facebook_narration_asks_to_click_description_link(self):
        text = shorts.build_short_narration("Mop Spray", "limpeza", platform="facebook")
        self.assertEqual(text, "Achadinho da Shopee em limpeza: Mop Spray! Clica no link da descrição pra comprar!")
        # YouTube continua igual.
        self.assertIn("entra no canal", shorts.build_short_narration("Mop Spray", "limpeza"))

    def test_facebook_description_has_tracking_link_and_no_price(self):
        text = shorts.build_facebook_description(TRACK, "Mop Spray", "limpeza", "Ajuda na limpeza.", "#Shopee #Mop")
        lines = text.splitlines()
        self.assertIn(TRACK, lines[1])
        self.assertEqual(text.count(TRACK), 2)
        self.assertIn("link de afiliado", text)
        self.assertNotIn("R$", text)

    def test_five_facebook_posts_per_day(self):
        with patch.dict(os.environ, {"FACEBOOK_SLOTS": ""}):
            self.assertEqual([s for s in range(1, 11) if shorts.slot_posts_facebook(s)], [1, 3, 5, 7, 9])
            self.assertTrue(shorts.slot_posts_facebook(11))
        with patch.dict(os.environ, {"FACEBOOK_SLOTS": "2,4"}):
            self.assertEqual([s for s in range(1, 11) if shorts.slot_posts_facebook(s)], [2, 4])

    def test_facebook_slides_render_with_description_cta(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as folder:
            photo = Path(folder) / "p.jpg"
            Image.new("RGB", (800, 800), (200, 120, 40)).save(photo)
            slides = shorts.make_short_slides("Mop Spray", "limpeza", [photo], Path(folder), "x",
                                              shots=6, platform="facebook")
            self.assertEqual(len(slides), 6)
            self.assertTrue(all(p.name.startswith("facebook-slide-") for p in slides))

    def test_tracking_link_uses_sub_ids(self):
        self.assertEqual(feed.tracking_sub_ids("facebook", "2026-12-07", 3), ["facebook", "d20261207", "s03"])
        response = MagicMock(status_code=200, content=b"{}")
        response.json.return_value = {"data": {"generateShortLink": {"shortLink": TRACK}}}
        with patch.object(feed.requests, "post", return_value=response) as post:
            link = feed.generate_tracking_link("https://shopee.com.br/product/1/2", ["facebook", "d20261207"], "id", "sec")
        self.assertEqual(link, TRACK)
        body = post.call_args.kwargs["data"].decode()
        self.assertIn("generateShortLink", body)
        self.assertIn("subIds", body)
        response.json.return_value = {"errors": [{"message": "invalid"}]}
        with patch.object(feed.requests, "post", return_value=response):
            self.assertEqual(feed.generate_tracking_link("https://shopee.com.br/x", ["facebook"], "id", "s"), "")


class FacebookUploadTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.cwd = os.getcwd()
        os.chdir(self.folder.name)
        day = Path("video-automation/output/affiliate/shopee/2026-12-07")
        day.mkdir(parents=True)
        video = day / "11-product-99-facebook.mp4"
        video.write_bytes(b"0" * 200_000)
        description = shorts.build_facebook_description(TRACK, "Mop Spray", "limpeza", "x", "#Shopee")
        (day / "11-product-99.json").write_text(json.dumps({
            "channel": "shopee", "date": "2026-12-07", "slot": 11, "content_id": "99",
            "facebook": {"video": str(video), "title": "Mop Spray da Shopee",
                         "description": description, "tracking_url": TRACK,
                         "tracking_sub_ids": ["facebook", "d20261207", "s11"]},
        }), encoding="utf-8")
        self.env = patch.dict(os.environ, {"FACEBOOK_PAGE_ID": "123", "FACEBOOK_PAGE_TOKEN": "tok"})
        self.env.start()
        self.probe = patch.object(upload_facebook, "probe_media", return_value=(
            {"width": 1080, "height": 1920}, {"codec_name": "aac"}, 8.0))
        self.probe.start()

    def tearDown(self):
        self.probe.stop()
        self.env.stop()
        os.chdir(self.cwd)
        self.folder.cleanup()

    def test_without_secrets_does_nothing(self):
        with patch.dict(os.environ, {"FACEBOOK_PAGE_ID": ""}), \
                patch.object(upload_facebook, "publish_video") as publish:
            self.assertEqual(upload_facebook.main(["--date", "2026-12-07", "--slot", "11"]), 0)
            publish.assert_not_called()

    def test_test_post_publishes_once_with_test_marker(self):
        with patch.object(upload_facebook, "release_marker_exists", return_value=False), \
                patch.object(upload_facebook, "publish_video", return_value="777") as publish, \
                patch.object(upload_facebook, "video_permalink", return_value="https://www.facebook.com/reel/777"), \
                patch.object(upload_facebook, "upload_release_marker") as marker:
            self.assertEqual(upload_facebook.main(["--date", "2026-12-07", "--slot", "11", "--test"]), 0)
        args = publish.call_args.args
        self.assertEqual(args[0], "123")
        self.assertIn(TRACK, args[4])
        name, payload = marker.call_args.args[2], marker.call_args.args[3]
        self.assertEqual(name, "test-facebook-2026-12-07-slot-11-product-99.json")
        self.assertEqual(payload["facebook_video_id"], "777")
        self.assertEqual(payload["tracking_sub_ids"], ["facebook", "d20261207", "s11"])

    def test_expired_token_explains_fix(self):
        import io
        from contextlib import redirect_stdout
        error = RuntimeError("Facebook recusou o vídeo: Any of the pages_read_engagement permission(s) must be granted")
        out = io.StringIO()
        with patch.object(upload_facebook, "release_marker_exists", return_value=False), \
                patch.object(upload_facebook, "publish_video", side_effect=error), redirect_stdout(out):
            with self.assertRaises(RuntimeError):
                upload_facebook.main(["--date", "2026-12-07", "--slot", "11"])
        self.assertIn("::error::", out.getvalue())
        self.assertIn("FACEBOOK_PAGE_TOKEN", out.getvalue())

    def test_duplicate_is_skipped(self):
        with patch.object(upload_facebook, "release_marker_exists", return_value=True), \
                patch.object(upload_facebook, "publish_video") as publish:
            self.assertEqual(upload_facebook.main(["--date", "2026-12-07", "--slot", "11"]), 0)
            publish.assert_not_called()

    def test_dry_run_validates_without_posting(self):
        with patch.object(upload_facebook, "publish_video") as publish:
            self.assertEqual(upload_facebook.main(["--date", "2026-12-07", "--slot", "11", "--dry-run"]), 0)
            publish.assert_not_called()

    def test_graph_error_is_reported(self):
        response = MagicMock(status_code=400, content=b"x")
        response.json.return_value = {"error": {"message": "(#200) permissão pages_manage_posts ausente"}}
        with patch.object(upload_facebook.requests, "post", return_value=response):
            video = Path("video-automation/output/affiliate/shopee/2026-12-07/11-product-99-facebook.mp4")
            with self.assertRaisesRegex(RuntimeError, "pages_manage_posts"):
                upload_facebook.publish_video("123", "tok", video, "t", "d")


if __name__ == "__main__":
    unittest.main()
