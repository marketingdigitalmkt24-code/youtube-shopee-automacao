"""Shorts verticais: mesmo produto do horário, link na descrição e apontando para o vídeo completo."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "video-automation" / "affiliate"))

import generate_shopee_video as shopee  # noqa: E402
import shorts  # noqa: E402
import upload_youtube  # noqa: E402

AFFILIATE = "https://s.shopee.com.br/abc123"


def short_metadata(out: Path) -> dict:
    return {
        "channel": "shopee", "date": "2026-12-01", "slot": 3, "content_id": "999",
        "video": str(out / "v.mp4"), "thumbnail": str(out / "v.jpg"), "subtitles": str(out / "v.srt"),
        "title": "Produto teste", "description": "d", "tags": ["a"], "primary_keyword": "cozinha",
        "affiliate_url": AFFILIATE,
        "short": {
            "video": str(out / "v-short.mp4"), "subtitles": str(out / "s.srt"),
            "title": "Garrafa Térmica da Shopee #shorts",
            "description_template": shorts.build_short_description(AFFILIATE, "Garrafa Térmica", "cozinha", "#Shopee"),
            "spoken_keyword": "cozinha",
        },
    }


class ShortBuildersTests(unittest.TestCase):
    def test_description_has_affiliate_link_first_and_main_video_second(self):
        description = shorts.build_short_description(AFFILIATE, "Garrafa Térmica", "cozinha", "#AchadinhosShopee #Shopee")
        filled = shorts.fill_main_video_url(description, "abcDEF12345")
        lines = filled.splitlines()
        self.assertIn(AFFILIATE, lines[0])
        self.assertIn("https://youtu.be/abcDEF12345", lines[1])
        self.assertIn("#shorts", lines[-1])
        self.assertNotIn("R$", filled)
        with self.assertRaises(RuntimeError):
            shorts.fill_main_video_url(description, "")

    def test_daily_schedule_is_five_horizontal_and_ten_shorts(self):
        with patch.dict(os.environ, {"SHOPEE_HORIZONTAL_SLOTS": ""}):
            horizontal = [slot for slot in range(1, 11) if shorts.slot_has_horizontal(slot)]
        self.assertEqual(horizontal, [1, 3, 5, 7, 9])
        self.assertTrue(shorts.slot_has_horizontal(11))  # slot de testes cobre os dois formatos

    def test_short_only_slot_points_to_channel_not_to_missing_full_video(self):
        description = shorts.build_short_description(AFFILIATE, "Garrafa", "cozinha", "#Shopee", has_full_video=False)
        lines = description.splitlines()
        self.assertIn(AFFILIATE, lines[0])
        self.assertIn(shorts.CHANNEL_VIDEOS_URL, lines[1])
        self.assertNotIn(shorts.MAIN_VIDEO_PLACEHOLDER, description)
        narration = shorts.build_short_narration("Garrafa", "cozinha", "Praticidade.", has_full_video=False)
        self.assertNotIn("vídeo completo", narration)
        self.assertIn("link pra comprar está na descrição", narration)
        self.assertIn("canal", narration)
        # Palavra-chave falada (validada no upload) e gancho logo na 1ª frase.
        self.assertTrue(narration.startswith("Achadinho da Shopee em cozinha: Garrafa!"))

    def test_ten_second_narration_keeps_product_category_and_cta(self):
        full = shorts.build_short_narration("Mop Spray Com Reservatório Esfregão", "limpeza", "x")
        self.assertTrue(full.startswith("Achadinho da Shopee em limpeza: Mop Spray Com Reservatório Esfregão!"))
        self.assertIn("entra no canal e clica no link do vídeo completo", full)
        self.assertLessEqual(len(full.split()), 22)  # ~10 s de fala a +15%
        short = shorts.build_short_narration("Mop Spray Com Reservatório Esfregão", "limpeza", "x", max_words=2)
        self.assertIn(": Mop Spray!", short)
        fallback = shorts.build_short_narration("Garrafa Térmica", "achadinhos shopee", "x")
        self.assertTrue(fallback.startswith("Achadinhos shopee: Garrafa Térmica!"))
        self.assertEqual(shorts.SHORT_MAX_SECONDS, 10.0)

    def test_shorts_cut_every_couple_of_seconds(self):
        self.assertEqual(shorts.shot_count(10.0), 8)
        self.assertEqual(shorts.shot_count(15.0), 12)
        self.assertEqual(shorts.shot_count(5.0), 6)
        self.assertEqual(shorts.shot_count(60.0), 16)

    def test_title_keeps_product_and_adds_shorts_tag(self):
        title = shorts.build_short_title("Achadinho da Shopee: Garrafa Térmica Inox | cozinha", "Garrafa Térmica Inox")
        self.assertTrue(title.endswith(" #shorts"))
        self.assertLessEqual(len(title), 100)
        long_title = shorts.build_short_title("Produto " * 11 + "| categoria muito longa", "Produto")
        self.assertLessEqual(len(long_title), 100)
        self.assertTrue(long_title.endswith("#shorts"))

    def test_vertical_short_renders_1080x1920_with_full_length_picture(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            photo = out / "p.jpg"
            Image.new("RGB", (800, 800), (40, 120, 200)).save(photo)
            Image.new("RGB", (800, 800), (200, 90, 40)).save(out / "p2.jpg")
            slides = shorts.make_short_slides("Garrafa Térmica Inox", "cozinha", [photo, out / "p2.jpg"], out,
                                              "Praticidade na cozinha.", shots=7)
            self.assertEqual(len(slides), 7)
            with Image.open(slides[0]) as image:
                self.assertEqual(image.size, (1080, 1920))
                # Tela cheia: a foto do produto ocupa o centro do quadro (sem fundo laranja liso).
                pixel = image.getpixel((540, 960))[:3]
                self.assertTrue(all(abs(a - b) <= 6 for a, b in zip(pixel, (40, 120, 200))), pixel)
            audio = out / "a.wav"
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                            "sine=frequency=300:sample_rate=44100:duration=10", str(audio)], check=True)
            srt = out / "s.srt"
            shopee.build_srt("Achadinho da Shopee! Na categoria cozinha, conheça. Link na descrição.", 10.0, srt)
            video = out / "short.mp4"
            shopee.render_story_video(slides, audio, srt, video, 10.0, size=(1080, 1920),
                                      subtitle_style=shopee.SHORT_SUBTITLE_STYLE, fade=0.0, zoom_amount=0.10)
            probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
                                    "-show_entries", "stream=width,height,nb_read_frames", "-of", "json", str(video)],
                                   capture_output=True, text=True, check=True)
            stream = json.loads(probe.stdout)["streams"][0]
            self.assertEqual((stream["width"], stream["height"]), (1080, 1920))
            self.assertGreaterEqual(int(stream["nb_read_frames"]), 280)

    def test_short_validation_requires_affiliate_link_on_first_line(self):
        with tempfile.TemporaryDirectory() as folder:
            metadata = short_metadata(Path(folder))
            metadata["short"]["description_template"] = "sem link\n{MAIN_VIDEO_URL}"
            Path(metadata["short"]["video"]).write_bytes(b"0" * 200_000)
            Path(metadata["short"]["subtitles"]).write_text("1\n00:00:00,000 --> 00:00:05,000\ncozinha\n", encoding="utf-8")
            with patch.object(upload_youtube, "probe_media", return_value=(
                    {"codec_name": "h264", "width": 1080, "height": 1920, "duration": "20"},
                    {"codec_name": "aac"}, 9.0)), \
                    patch.object(upload_youtube, "assert_media_quality"):
                with self.assertRaisesRegex(RuntimeError, "1ª linha"):
                    upload_youtube.validate_short(metadata)


class ShortUploadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cwd = os.getcwd()
        os.chdir(self.tmp.name)
        self.out = Path("video-automation/output/affiliate/shopee/2026-12-01")
        self.out.mkdir(parents=True)
        self.metadata = short_metadata(self.out)

    def tearDown(self):
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def run_short(self, privacy, occupied=(), main_id_in_sidecar="MAINVID1234", ledger_main_id="", slot="3"):
        if main_id_in_sidecar:
            self.metadata["youtube_video_id"] = main_id_in_sidecar
        (self.out / "v.json").write_text(json.dumps(self.metadata), encoding="utf-8")
        youtube = MagicMock()
        youtube.videos.return_value.insert.return_value.execute.return_value = {"id": "SHORTID1"}
        recorded, lookups = [], []
        self.metadata["slot"] = int(slot)
        (self.out / "v.json").write_text(json.dumps(self.metadata), encoding="utf-8")
        argv = ["upload_youtube.py", "--channel", "shopee", "--date", "2026-12-01", "--slot", slot,
                "--short", "--privacy-status", privacy]
        with patch.object(sys, "argv", argv), \
                patch.dict(os.environ, {"YOUTUBE_UPLOAD_PRIVACY_STATUS": privacy}), \
                patch.object(upload_youtube, "validate_short", return_value=(self.metadata["short"], 25.0)), \
                patch.object(upload_youtube, "release_marker_exists", return_value=False), \
                patch.object(upload_youtube, "slot_production_markers", return_value=list(occupied)) as markers, \
                patch.object(upload_youtube, "slot_marker_video_id",
                             side_effect=lambda *a, **k: lookups.append((a, k)) or ledger_main_id), \
                patch.object(upload_youtube, "youtube_client", return_value=youtube), \
                patch.object(upload_youtube, "expected_channel_id", return_value="UC3LvNIrhBVC-BLrbQFjNjfA"), \
                patch.object(upload_youtube, "verify_uploaded_video"), \
                patch.object(upload_youtube, "MediaFileUpload"), \
                patch.object(upload_youtube, "upload_release_marker", side_effect=lambda *a: recorded.append(a)):
            code = upload_youtube.main()
        return code, recorded, youtube, markers, lookups

    def test_public_short_links_main_video_and_records_own_marker(self):
        code, recorded, youtube, markers, _ = self.run_short("public")
        self.assertEqual(code, 0)
        body = youtube.videos.return_value.insert.call_args.kwargs["body"]
        description = body["snippet"]["description"]
        self.assertIn(AFFILIATE, description.splitlines()[0])
        self.assertIn("https://youtu.be/MAINVID1234", description.splitlines()[1])
        self.assertFalse(youtube.videos.return_value.insert.call_args.kwargs["notifySubscribers"])
        name, payload = recorded[0][2], recorded[0][3]
        # Marcador próprio do Short: nunca ocupa o horário do vídeo principal.
        self.assertEqual(name, "short-2026-12-01-slot-03-product-999.json")
        self.assertEqual(payload["main_video_id"], "MAINVID1234")
        self.assertEqual(markers.call_args.kwargs.get("kind"), "short")

    def test_short_only_slot_occupies_the_slot_marker(self):
        self.metadata["short"]["description_template"] = shorts.build_short_description(
            AFFILIATE, "Garrafa", "cozinha", "#Shopee", has_full_video=False)
        self.metadata["short"]["has_full_video"] = False
        code, recorded, youtube, markers, lookups = self.run_short("public", main_id_in_sidecar="", slot="2")
        self.assertEqual(code, 0)
        name, payload = recorded[0][2], recorded[0][3]
        # Regra 1: no horário só de Short, o Short é o vídeo do horário.
        self.assertEqual(name, "2026-12-01-slot-02-product-999.json")
        self.assertTrue(payload["standalone"])
        self.assertEqual(markers.call_args.kwargs.get("kind"), "")
        self.assertEqual(lookups, [])
        description = youtube.videos.return_value.insert.call_args.kwargs["body"]["snippet"]["description"]
        self.assertIn(shorts.CHANNEL_VIDEOS_URL, description.splitlines()[1])

    def test_short_only_slot_respects_existing_video_in_slot(self):
        code, recorded, youtube, _, _ = self.run_short(
            "public", occupied=["2026-12-01-slot-02-product-111.json"], main_id_in_sidecar="", slot="2")
        self.assertEqual(code, 0)
        self.assertEqual(recorded, [])
        youtube.videos.return_value.insert.assert_not_called()

    def test_one_short_per_slot(self):
        code, recorded, youtube, _, _ = self.run_short("public", occupied=["short-2026-12-01-slot-03-product-111.json"])
        self.assertEqual(code, 0)
        self.assertEqual(recorded, [])
        youtube.videos.return_value.insert.assert_not_called()

    def test_main_video_id_falls_back_to_ledger_and_private_test_is_isolated(self):
        code, recorded, _, _, lookups = self.run_short("private", main_id_in_sidecar="", ledger_main_id="LEDGERVID12")
        self.assertEqual(code, 0)
        self.assertTrue(lookups[0][1]["test"])
        self.assertTrue(recorded[0][2].startswith("test-short-"))
        self.assertEqual(recorded[0][3]["main_video_id"], "LEDGERVID12")

    def test_short_is_not_uploaded_without_main_video(self):
        with self.assertRaisesRegex(RuntimeError, "Vídeo principal"):
            self.run_short("public", main_id_in_sidecar="", ledger_main_id="")


class HorizontalScheduleTests(unittest.TestCase):
    def test_horizontal_upload_is_skipped_in_short_only_slots(self):
        with tempfile.TemporaryDirectory() as folder:
            cwd = os.getcwd()
            os.chdir(folder)
            try:
                out = Path("video-automation/output/affiliate/shopee/2026-12-01")
                out.mkdir(parents=True)
                metadata = short_metadata(out)
                metadata["slot"] = 4
                (out / "v.json").write_text(json.dumps(metadata), encoding="utf-8")
                argv = ["upload_youtube.py", "--channel", "shopee", "--date", "2026-12-01", "--slot", "4",
                        "--privacy-status", "public"]
                with patch.object(sys, "argv", argv), \
                        patch.dict(os.environ, {"YOUTUBE_UPLOAD_PRIVACY_STATUS": "public"}), \
                        patch.object(upload_youtube, "validate_video", return_value=30.0), \
                        patch.object(upload_youtube, "youtube_client") as client, \
                        patch.object(upload_youtube, "upload_release_marker") as marker:
                    self.assertEqual(upload_youtube.main(), 0)
                client.assert_not_called()
                marker.assert_not_called()
            finally:
                os.chdir(cwd)


if __name__ == "__main__":
    unittest.main(verbosity=2)
