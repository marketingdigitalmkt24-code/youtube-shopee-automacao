"""Testes do monitor de publicação (sem rede): agenda, ledger por horário, tentativas e alertas."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "video-automation" / "monitor"))

import publication_monitor as monitor  # noqa: E402

CONFIG = monitor.ChannelConfig.load(ROOT / "video-automation" / "monitor" / "channel.json")


class FakeGitHub:
    """Simula a API do GitHub registrando disparos e issues."""

    def __init__(self, assets=None, runs=None, markers=None):
        self.repository = "owner/repo"
        self.assets = assets or []
        self.runs = runs or []
        self.markers = markers or {}
        self.dispatches = []
        self.issues = []

    def paged(self, path, key=None, limit_pages=10):
        if path.endswith("/releases"):
            tag = CONFIG.ledger_tag.format(month="2026-12")
            return [{"id": 1, "tag_name": tag, "draft": True}]
        if "/assets" in path:
            return list(self.assets)
        if "/runs" in path:
            return list(self.runs)
        if "/comments" in path:
            return []
        return []

    def request(self, method, path, payload=None, accept=None, raw=False):
        if path.endswith("/dispatches"):
            self.dispatches.append(payload)
            return {}
        if raw:
            return json.dumps(self.markers.get(path, {})).encode()
        if "/issues" in path and method == "GET":
            return []
        if path.endswith("/issues") and method == "POST":
            self.issues.append(payload)
            return {"html_url": "https://example/issue/1", "number": 1}
        if "/jobs" in path:
            return {"jobs": [{"steps": [{"name": "Upload", "conclusion": "failure"}]}]}
        return {}


def at_local(hour, minute, day=1):
    return datetime(2026, 12, day, hour, minute, tzinfo=CONFIG.tz).astimezone(timezone.utc)


class Args:
    def __init__(self, now, dry_run=False, test_dispatch=False):
        self.now = now.isoformat()
        self.dry_run = dry_run
        self.test_dispatch = test_dispatch
        self.status_json = tempfile.mktemp(suffix=".json")


def run_watchdog(fake, now, token=("token", "ok"), dry_run=False, test_dispatch=False):
    statuses = {}
    with patch.object(monitor, "GitHub", lambda *a, **k: fake), \
            patch.object(monitor, "youtube_access_token", lambda config: token), \
            patch.object(monitor, "youtube_video_status", lambda tok, ids: statuses):
        args = Args(now, dry_run, test_dispatch)
        monitor.command_watchdog(CONFIG, args)
        return json.loads(Path(args.status_json).read_text())


def first_slot():
    hour, minute = (int(x) for x in CONFIG.publish_times[0].split(":"))
    return hour, minute


class PublicationMonitorTests(unittest.TestCase):
    def test_config_matches_channel_and_brasilia_timezone(self):
        self.assertEqual(CONFIG.timezone, "America/Sao_Paulo")
        self.assertTrue(CONFIG.channel_id.startswith("UC"))
        self.assertGreaterEqual(CONFIG.max_attempts, 1)
        self.assertIn("{slot}", json.dumps(CONFIG.dispatch_inputs))
        self.assertIn("{date}", json.dumps(CONFIG.dispatch_inputs))

    def test_due_slots_respect_grace_and_window(self):
        hour, minute = first_slot()
        now = at_local(hour, minute + 1)
        today = [item for item in monitor.due_slots(CONFIG, now) if item["today"]]
        self.assertEqual([item["slot"] for item in today], [1])
        self.assertFalse(today[0]["recoverable"], "ainda dentro da carência")
        later = at_local(hour + 1, minute)
        today = [item for item in monitor.due_slots(CONFIG, later) if item["today"] and item["slot"] == 1]
        self.assertTrue(today[0]["recoverable"])

    def test_slot_pattern_ignores_private_test_markers(self):
        assets = [
            {"name": monitor.slot_pattern(CONFIG, "2026-12-01", 1).pattern.lstrip("^").replace("\\", "") + "x.json"},
        ]
        self.assertEqual(len(monitor.slot_markers(CONFIG, assets, "2026-12-01", 1)), 1)
        test_assets = [{"name": "test-" + assets[0]["name"]}]
        self.assertEqual(monitor.slot_markers(CONFIG, test_assets, "2026-12-01", 1), [])
        self.assertEqual(monitor.slot_markers(CONFIG, assets, "2026-12-01", 2), [])

    def test_missing_slot_is_redispatched_once_with_explicit_date(self):
        hour, minute = first_slot()
        fake = FakeGitHub()
        rows = run_watchdog(fake, at_local(hour + 1, minute))
        self.assertEqual(len(fake.dispatches), 1)
        inputs = fake.dispatches[0]["inputs"]
        self.assertEqual(inputs["slot"], "1")
        self.assertEqual(inputs["date"], "2026-12-01")
        self.assertTrue(any("redisparado" in row["status"] for row in rows))

    def test_never_dispatches_while_publisher_is_running(self):
        hour, minute = first_slot()
        fake = FakeGitHub(runs=[{"id": 9, "status": "in_progress", "display_title": "x slot=auto date=hoje"}])
        rows = run_watchdog(fake, at_local(hour + 1, minute))
        self.assertEqual(fake.dispatches, [])
        self.assertTrue(any("andamento" in row["status"] for row in rows))

    def test_published_slot_is_not_redispatched(self):
        hour, minute = first_slot()
        name = monitor.slot_pattern(CONFIG, "2026-12-01", 1).pattern.lstrip("^").replace("\\", "") + "abc.json"
        fake = FakeGitHub(assets=[{"name": name, "url": "https://api/asset/1"}],
                          markers={"https://api/asset/1": {"video_id": "VID123"}})
        rows = run_watchdog(fake, at_local(hour + 1, minute))
        self.assertEqual(fake.dispatches, [])
        self.assertEqual(rows[-1]["video"], "VID123")

    def test_exhausted_attempts_open_alert_instead_of_retrying(self):
        hour, minute = first_slot()
        runs = [{"id": i, "status": "completed", "conclusion": "failure", "created_at": f"2026-12-01T1{i}:00:00Z",
                 "html_url": f"https://run/{i}", "display_title": "Publicar slot=1 date=2026-12-01 origem=watchdog"}
                for i in range(CONFIG.max_attempts)]
        fake = FakeGitHub(runs=runs)
        run_watchdog(fake, at_local(hour + 1, minute))
        self.assertEqual(fake.dispatches, [])
        self.assertEqual(len(fake.issues), 1)
        self.assertIn("Upload", fake.issues[0]["body"])

    def test_invalid_oauth_blocks_retries_and_alerts(self):
        hour, minute = first_slot()
        fake = FakeGitHub()
        rows = run_watchdog(fake, at_local(hour + 1, minute), token=(None, "falha ao renovar token OAuth (invalid_grant)"))
        self.assertEqual(fake.dispatches, [])
        self.assertTrue(any("OAuth" in row["status"] for row in rows))
        self.assertIn("invalid_grant", fake.issues[0]["body"])

    def test_dry_run_does_not_dispatch_or_alert(self):
        hour, minute = first_slot()
        fake = FakeGitHub()
        run_watchdog(fake, at_local(hour + 1, minute), dry_run=True)
        self.assertEqual(fake.dispatches, [])
        self.assertEqual(fake.issues, [])

    def test_test_dispatch_never_uploads_and_does_not_consume_attempts(self):
        hour, minute = first_slot()
        fake = FakeGitHub()
        run_watchdog(fake, at_local(hour + 1, minute), dry_run=True, test_dispatch=True)
        self.assertEqual(len(fake.dispatches), 1)
        inputs = fake.dispatches[0]["inputs"]
        self.assertNotEqual(inputs.get("publish_public"), "true")
        self.assertTrue(inputs.get("source", "").startswith("teste"))
        test_run = {"display_title": f"x slot=1 date=2026-12-01 origem={inputs['source']}"}
        self.assertEqual(monitor.runs_for_slot([test_run], "2026-12-01", 1), [])

    def test_heartbeat_loops_without_cron_and_relaunches_itself(self):
        heartbeat = next((ROOT / ".github" / "workflows").glob("*heartbeat*.yml")).read_text(encoding="utf-8")
        self.assertIn("workflow_dispatch", heartbeat)
        self.assertIn("publication_monitor.py", heartbeat)
        self.assertIn("gh workflow run", heartbeat)
        self.assertIn("always()", heartbeat)
        self.assertLessEqual(CONFIG.grace_minutes, 10)

    def test_watchdog_workflow_is_scheduled_and_publisher_names_runs_by_slot(self):
        workflows = ROOT / ".github" / "workflows"
        watchdog = next(path for path in workflows.glob("*watchdog*.yml"))
        text = watchdog.read_text(encoding="utf-8")
        self.assertIn("schedule:", text)
        self.assertIn("publication_monitor.py", text)
        publisher = (workflows / CONFIG.publisher_workflow).read_text(encoding="utf-8")
        self.assertIn("run-name:", publisher)
        self.assertIn("slot=${{ inputs.slot", publisher)
        self.assertIn("date=${{ inputs.date", publisher)


if __name__ == "__main__":
    unittest.main(verbosity=2)
