"""Proteção contra publicação duplicada por horário e isolamento de testes privados."""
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

import upload_youtube  # noqa: E402


class UploadIdempotencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cwd = os.getcwd()
        os.chdir(self.tmp.name)
        out = Path("video-automation/output/affiliate/shopee/2026-12-01")
        out.mkdir(parents=True)
        (out / "v.json").write_text(json.dumps({
            "channel": "shopee", "date": "2026-12-01", "slot": 3, "content_id": "999",
            "video": str(out / "v.mp4"), "thumbnail": str(out / "v.jpg"), "subtitles": str(out / "v.srt"),
            "title": "Produto teste", "description": "d", "tags": ["a"],
        }), encoding="utf-8")

    def tearDown(self):
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def run_main(self, privacy, occupied):
        youtube = MagicMock()
        youtube.videos.return_value.insert.return_value.execute.return_value = {"id": "NEWVID"}
        recorded = []
        argv = ["upload_youtube.py", "--channel", "shopee", "--date", "2026-12-01", "--slot", "3", "--privacy-status", privacy]
        with patch.object(sys, "argv", argv), \
                patch.dict(os.environ, {"YOUTUBE_UPLOAD_PRIVACY_STATUS": privacy}), \
                patch.object(upload_youtube, "validate_video", return_value=30.0), \
                patch.object(upload_youtube, "release_marker_exists", return_value=False), \
                patch.object(upload_youtube, "slot_production_markers", return_value=occupied), \
                patch.object(upload_youtube, "youtube_client", return_value=youtube), \
                patch.object(upload_youtube, "expected_channel_id", return_value="UC3LvNIrhBVC-BLrbQFjNjfA"), \
                patch.object(upload_youtube, "verify_uploaded_video"), \
                patch.object(upload_youtube, "MediaFileUpload"), \
                patch.object(upload_youtube, "upload_release_marker", side_effect=lambda *a: recorded.append(a)):
            code = upload_youtube.main()
        return code, recorded, youtube

    def test_public_upload_skips_when_slot_already_has_other_product(self):
        code, recorded, youtube = self.run_main("public", ["2026-12-01-slot-03-product-111.json"])
        self.assertEqual(code, 0)
        self.assertEqual(recorded, [])
        youtube.videos().insert.assert_not_called()

    def test_public_upload_records_production_marker_with_url(self):
        code, recorded, _ = self.run_main("public", [])
        self.assertEqual(code, 0)
        channel, date, name, payload = recorded[0]
        self.assertEqual(name, "2026-12-01-slot-03-product-999.json")
        self.assertEqual(payload["privacy_status"], "public")
        self.assertEqual(payload["url"], "https://www.youtube.com/watch?v=NEWVID")

    def test_private_test_never_occupies_production_slot(self):
        code, recorded, _ = self.run_main("private", ["2026-12-01-slot-03-product-111.json"])
        self.assertEqual(code, 0)
        name, payload = recorded[0][2], recorded[0][3]
        self.assertTrue(name.startswith("test-"))
        self.assertEqual(payload["privacy_status"], "private")


if __name__ == "__main__":
    unittest.main(verbosity=2)


class MediaQualityTests(unittest.TestCase):
    """Testes de renderização/áudio: o arquivo precisa ter imagem visível e narração audível."""

    def make(self, video_src, audio_src):
        import subprocess
        out = Path(tempfile.mkdtemp()) / "t.mp4"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", video_src, "-f", "lavfi", "-i", audio_src,
                        "-t", "4", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(out)], check=True)
        return out

    def test_valid_picture_and_voice_pass(self):
        import video_common
        video = self.make("testsrc2=s=320x180:r=15", "sine=frequency=300:sample_rate=44100")
        report = video_common.assert_media_quality(video, 4.0)
        self.assertLess(report["black_ratio"], 0.25)

    def test_black_screen_is_rejected(self):
        import video_common
        video = self.make("color=c=black:s=320x180:r=15", "sine=frequency=300:sample_rate=44100")
        with self.assertRaisesRegex(RuntimeError, "tela preta"):
            video_common.assert_media_quality(video, 4.0)

    def test_silent_audio_is_rejected(self):
        import video_common
        video = self.make("testsrc2=s=320x180:r=15", "anullsrc=r=44100:cl=mono")
        with self.assertRaisesRegex(RuntimeError, "inaudível"):
            video_common.assert_media_quality(video, 4.0)
