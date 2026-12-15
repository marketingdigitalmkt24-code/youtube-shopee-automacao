from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "affiliate"))

import upload_instagram  # noqa: E402


def response(status: int, payload: dict) -> MagicMock:
    item = MagicMock(status_code=status, content=b"x")
    item.json.return_value = payload
    return item


class TrialReelTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.video = Path(self.folder.name) / "v.mp4"
        self.video.write_bytes(b"0" * 10)

    def tearDown(self):
        self.folder.cleanup()

    def _run(self, first_create):
        calls = []

        def post(url, data=None, timeout=None, headers=None):
            calls.append((url, data))
            if url.endswith("/media") and len([c for c in calls if c[0].endswith("/media")]) == 1:
                return first_create
            if url.endswith("/media"):
                return response(200, {"id": "c2", "uri": "https://up/c2"})
            if url.endswith("/media_publish"):
                return response(200, {"id": "m1"})
            return response(200, {})

        with patch.object(upload_instagram.requests, "post", side_effect=post), \
                patch.object(upload_instagram.requests, "get", return_value=response(200, {"status_code": "FINISHED"})), \
                patch.object(upload_instagram.time, "sleep"):
            media = upload_instagram.publish_media("EAA", "ig", self.video, "legenda", "REELS", trial=True)
        return media, calls

    def test_trial_reel_sends_trial_params_on_newer_api(self):
        media, calls = self._run(response(200, {"id": "c1", "uri": "https://up/c1"}))
        url, data = calls[0]
        self.assertEqual(media, "m1")
        self.assertIn(f"/{upload_instagram.TRIAL_VERSION}/ig/media", url)
        self.assertEqual(json.loads(data["trial_params"]), {"graduation_strategy": "SS_PERFORMANCE"})
        self.assertNotIn("share_to_feed", data)

    def test_refused_trial_falls_back_to_normal_reel(self):
        media, calls = self._run(response(400, {"error": {"message": "not eligible"}}))
        creates = [data for url, data in calls if url.endswith("/media")]
        self.assertEqual(media, "m1")
        self.assertEqual(len(creates), 2)
        self.assertNotIn("trial_params", creates[1])
        self.assertEqual(creates[1]["share_to_feed"], "true")

    def test_can_be_disabled(self):
        with patch.dict("os.environ", {"INSTAGRAM_TRIAL_REELS": "0"}):
            self.assertFalse(upload_instagram.trial_reels_enabled())
        self.assertTrue(upload_instagram.trial_reels_enabled())


if __name__ == "__main__":
    unittest.main()
