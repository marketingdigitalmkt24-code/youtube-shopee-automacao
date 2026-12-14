from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "affiliate"))

import comment_dm  # noqa: E402
import shorts  # noqa: E402

REEL = ("Mini Ventilador da Shopee: achadinho de casa 🛒\n👉 Para comprar: toque em @x e clique no link.\n"
        "🔎 No site, digite o código 1027 (achadinhosnainternet.online).")
CAROUSEL = "5 achadinhos de beleza da Shopee 🛒\n\n1. Kit Facial — código 1028\n2. Sérum — código 1029"


class CommentParsingTests(unittest.TestCase):
    def test_keywords(self):
        for text in ("QUERO", "eu quero!!", "Quero 😍", "manda o link", "LINK"):
            self.assertTrue(comment_dm.wants_link(text), text)
        for text in ("lindo", "quanto custa?", ""):
            self.assertFalse(comment_dm.wants_link(text), text)

    def test_links_from_caption(self):
        self.assertEqual(comment_dm.instagram_links(REEL),
                         [("Mini Ventilador", "https://achadinhosnainternet.online/codigo/1027")])
        self.assertEqual([link for _, link in comment_dm.instagram_links(CAROUSEL)],
                         ["https://achadinhosnainternet.online/codigo/1028",
                          "https://achadinhosnainternet.online/codigo/1029"])
        self.assertEqual(comment_dm.instagram_links("sem código"), [])

    def test_facebook_link(self):
        name, link = comment_dm.facebook_link("✨ Achadinho da Shopee: Mini Ventilador\n🛒 Clique: https://s.shopee.com.br/AbC1")
        self.assertEqual((name, link), ("Mini Ventilador", "https://s.shopee.com.br/AbC1"))

    def test_dm_text(self):
        text = comment_dm.dm_text(comment_dm.instagram_links(CAROUSEL), "instagram")
        self.assertIn("2. Sérum: https://achadinhosnainternet.online/codigo/1029", text)
        self.assertIn("afiliado", text)
        self.assertNotIn("R$", text)


class InstagramRunTests(unittest.TestCase):
    def test_sends_once_and_skips_answered(self):
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+0000")
        responses = {
            "ig/media": {"data": [{"id": "m1", "caption": REEL, "comments_count": 3, "timestamp": now}]},
            "m1/comments": {"data": [
                {"id": "c1", "text": "Quero!", "username": "ana"},
                {"id": "c2", "text": "quero", "username": "bia", "replies": {"data": [{"username": "loja"}]}},
                {"id": "c3", "text": "que lindo", "username": "caio"},
            ]},
        }
        posts = []
        with patch.object(comment_dm, "_get", side_effect=lambda path, token, **_: responses[path]), \
                patch.object(comment_dm, "_post", side_effect=lambda path, token, payload: posts.append((path, payload)) or {}):
            sent = comment_dm.run_instagram("t", "ig", "loja", {"keyword": "QUERO", "lookback_hours": 48}, 10)
        self.assertEqual(sent, 1)
        self.assertEqual(posts[0][0], "ig/messages")
        self.assertEqual(posts[0][1]["recipient"], {"comment_id": "c1"})
        self.assertEqual(posts[1][0], "c1/replies")


class CallToActionTests(unittest.TestCase):
    def test_off_by_default(self):
        with patch.object(comment_dm, "config", return_value={"enabled": False, "keyword": "QUERO", "lookback_hours": 48}):
            self.assertNotIn("Comenta", shorts.build_short_narration("Mini", "casa", platform="instagram", code=1))

    def test_on_changes_reels_facebook_and_caption(self):
        with patch.object(comment_dm, "config", return_value={"enabled": True, "keyword": "QUERO", "lookback_hours": 48}):
            self.assertIn("Comenta quero que eu te mando o link no direct",
                          shorts.build_short_narration("Mini", "casa", platform="instagram", code=1))
            self.assertIn("no Messenger", shorts.build_short_narration("Mini", "casa", platform="facebook"))
            self.assertNotIn("Comenta", shorts.build_short_narration("Mini", "casa", code=1))  # YouTube igual
            caption = shorts.build_instagram_caption("Mini", "casa", "b", "#Shopee", {"code": 1, "site_label": "x"})
            self.assertEqual(caption.splitlines()[1], "💬 Comenta QUERO que eu te mando o link no direct!")


if __name__ == "__main__":
    unittest.main()
