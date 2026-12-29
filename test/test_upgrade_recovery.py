"""Exercise rollback and interference against synthetic installations only."""

import json
import os
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch, Mock
from test_publication import runner
import maintenance as m
import upgrade
import notices
from datetime import date


class RecoveryTest(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        self.root = home / "personal"
        self.ag = home / "antigravity"
        self.ag.mkdir()
        self.old = dict(version="0.9.21", name="marathon-coach-demo")
        m.write(self.ag / "manifest.json", self.old)
        self.state = self.root / "runner.json"
        self.plan = runner.Plan(self.state)
        self.plan.s.update(
            draft={"key": "draft"}, queue=["a"], registry={"a": dict(pending={"op": "create"})}
        )
        self.plan.save()
        self.raw = self.state.read_bytes()
        patches = [
            patch.dict(os.environ, HOME=temp.name),
            patch.multiple(
                upgrade,
                PERSONAL=self.root,
                RUNNER=self.state,
                ROOT=home,
                BACKUPS=self.root / "backups",
                JOURNAL=self.root / "migration.json",
                JOB=home / "job",
                WORKER=home / "worker",
                HOST_DIRS={"antigravity": self.ag},
            ),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def begin(self):
        info = upgrade.snapshot("antigravity", "0.9.21")
        upgrade.mark(info, "switching")
        m.write(self.ag / "manifest.json", dict(self.old, version=upgrade.VERSION))
        return info

    def test_rollback_preserves_draft_and_uncertain_work(self):
        info = self.begin()
        self.state.unlink()
        verify = Mock()
        upgrade.recover(info, verify)
        verify.assert_called_once_with("0.9.21")
        self.assertEqual(self.state.read_bytes(), self.raw)
        self.assertEqual(m.read(self.ag / "manifest.json"), self.old)
        self.assertEqual(info["status"], "restored")

    def test_concurrent_preferences_survive_program_rollback_without_lockout(self):
        prefs = self.root / "preferences.json"
        m.write(prefs, dict(planner="codex", planner_revision=1))
        info = self.begin()
        current = dict(planner="claude", planner_revision=2, daily=dict(hour=6, minute=15, enabled=False))
        m.write(prefs, current)
        with self.assertRaisesRegex(ValueError, "preferences"):
            upgrade.verify_data(info)
        verify = Mock()
        upgrade.recover(info, verify)
        verify.assert_called_once_with("0.9.21")
        self.assertEqual(m.read(prefs), current)
        self.assertEqual(info["status"], "restored")
        self.assertEqual(info["reason"], "preferences_changed")
        m.require_writable(self.root)
        self.assertEqual(self.state.read_bytes(), self.raw)

    def test_preference_change_when_resuming_stops_before_new_install(self):
        self.begin()
        m.write(self.root / "preferences.json", dict(planner="claude", planner_revision=3))
        result = Mock(returncode=0, stdout=json.dumps(dict(hosts=dict(
            antigravity=dict(registration="verified", installed_version="0.9.21")))))
        with patch.object(upgrade.subprocess, "run", return_value=result) as run:
            with self.assertRaisesRegex(ValueError, "latest preferences"):
                upgrade.command("node", self.ag / "installer", [], "antigravity", False)
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][-2:], ["doctor", "antigravity"])
        self.assertEqual(m.read(self.ag / "manifest.json"), self.old)
        self.assertEqual(m.read(self.root / "preferences.json")["planner_revision"], 3)
        m.require_writable(self.root)

    def test_newer_data_survives_recovery(self):
        info = self.begin()
        self.plan.profile(dict(version=0, goal="New activity"))
        changed = self.state.read_bytes()
        with self.assertRaisesRegex(ValueError, "Repair required"):
            upgrade.recover(info, Mock())
        self.assertEqual(info["status"], "needs_repair")
        self.assertEqual(changed, self.state.read_bytes())
        backup = self.root / "backups" / info["backup"]
        self.assertEqual((backup / "runner.json").read_bytes(), self.raw)
        self.assertEqual(next(backup.glob("conflict*.json")).read_bytes(), changed)

    def test_failed_recovery_does_not_loop(self):
        info = self.begin()
        verify = Mock(side_effect=RuntimeError())
        with self.assertRaisesRegex(ValueError, "Repair required"):
            upgrade.recover(info, verify)
        with self.assertRaisesRegex(ValueError, "earlier installation"):
            upgrade.command("node", self.ag / "installer", [], "antigravity", False)
        verify.assert_called_once()
        self.assertEqual(self.raw, self.state.read_bytes())

    def test_cleanup_keeps_unverified_and_failed_snapshots(self):
        for i in range(6):
            folder = self.root / "backups" / ("%032x" % i)
            m.write(
                folder / "snapshot.json",
                dict(status=["needs_repair", "restart_required"][i] if i < 2 else "verified", updated=str(i)),
            )
        upgrade.prune(self.root)
        self.assertEqual({int(p.name, 16) for p in (self.root / "backups").iterdir()}, {0, 1, 3, 4, 5})

    def test_old_user_format_and_unknown_format(self):
        raw = json.loads(self.raw)
        raw.pop("schema_version")
        self.assertEqual(upgrade.compatible(json.dumps(raw))["schema_version"], 1)
        with self.assertRaises(ValueError):
            upgrade.compatible(json.dumps(dict(raw, schema_version=990)))
        self.assertEqual(upgrade.preflight(self.root)["pending_review"], 1)

    def test_shared_latest_and_per_host_preference(self):
        m.record(self.root, "codex", installed="0.9.22")
        m.record(self.root, "claude", installed="0.9.21")
        release = Mock(return_value=dict(status="up_to_date", latest="0.9.22"))
        today = date(2027, 2, 1)
        with patch.dict(os.environ, MARATHON_COACH_HOST="codex"):
            info = notices.automatic(self.plan, today, release, "0.9.22")
            self.assertEqual(info["hosts"], ["claude"])
            notices.respond(self.plan, dict(version="0.9.22", action="later"), "0.9.22")
            self.assertEqual(notices.automatic(self.plan, today, release, "0.9.22")["hosts"], ["claude"])
            notices.respond(self.plan, dict(version="0.9.22", action="skip"), "0.9.22")
            self.assertIsNone(notices.status(self.plan, "0.9.22"))
            release.assert_called_once()
            notices.manual(self.root, lambda: dict(status="available", latest="0.9.23"), "0.9.22")
            self.assertEqual(notices.status(self.plan, "0.9.22")["hosts"], ["claude", "codex"])
            self.assertEqual(self.raw, self.state.read_bytes())

    def test_installer_probe_does_not_ack_activation(self):
        info = self.begin()
        upgrade.mark(info, "restart_required")
        m.record(self.root, "antigravity", installed=upgrade.VERSION, status="restart_required")
        with patch.dict(os.environ, MEW_PROBE="1"):
            m.launched(self.ag, "antigravity", upgrade.VERSION)
        self.assertEqual(m.report(self.root)["hosts"]["antigravity"]["status"], "restart_required")
        with patch.object(m, "support", return_value=self.root.parent):
            actual = Path.home() / ".gemini/config/plugins/coach-mew"
            (actual / "server").mkdir(parents=True)
            (actual / "server/main.cjs").touch()
            m.write(actual / "manifest.json", dict(self.old, version=upgrade.VERSION))
            m.launched(actual / "server", "antigravity", upgrade.VERSION)
        self.assertEqual(m.report(self.root)["upgrades"]["antigravity"]["status"], "verified")

    def test_interrupted_or_conflicting_migration_pauses_writes(self):
        info = self.begin()
        for state in ("switching", "needs_repair"):
            upgrade.mark(info, state)
            with self.assertRaisesRegex(ValueError, "paused"):
                m.require_writable(self.root)
        upgrade.mark(info, "restored")
        m.require_writable(self.root)

    def test_backup_only_is_not_a_fresh_install(self):
        self.begin()
        self.state.unlink()
        with self.assertRaisesRegex(ValueError, "Missing runner"):
            upgrade.preflight(self.root)
        with self.assertRaisesRegex(ValueError, "Runner file missing"):
            runner.Plan(self.state)

    def test_invalid_update_cache_does_not_break_offline_coaching(self):
        metadata = self.root / "updates.json"
        metadata.write_bytes(b"{")
        self.assertIsNone(runner.updates.pending_notice(self.plan))
        self.assertIsNone(runner.updates.monthly_notice(self.plan, date(2027, 1, 1)))
        self.assertEqual(metadata.read_bytes(), b"{")
        self.assertEqual(self.raw, self.state.read_bytes())

    def test_restore_verified_upgrade_snapshot_only_with_approval(self):
        info = self.begin()
        upgrade.mark(info, "verified")
        self.state.unlink()
        item = runner.storage.status(self.state)["upgrades"][0]
        self.assertEqual(item["upgrade_id"], info["backup"])
        with self.assertRaises(ValueError):
            runner.storage.restore(self.state, item)
        runner.storage.restore(self.state, dict(item, confirmed=True))
        rescued = runner.Plan(self.state)
        self.assertFalse(rescued.s["auto"])
        self.assertEqual(rescued.s["draft"], self.plan.s["draft"])
        self.assertEqual(rescued.s["queue"], self.plan.s["queue"])
        self.assertEqual(rescued.s["registry"], self.plan.s["registry"])

    def test_installed_versions_include_legacy_files_without_activation(self):
        support = m.support()
        root = support / "personal"
        old = support / "marketplace/plugins/coach-mew"
        m.write(old / "manifest.json", self.old)
        (old / "server").mkdir()
        (old / "server/main.cjs").touch()
        row = m.report(root)["hosts"]["codex"]
        self.assertEqual(row["installed"], "0.9.21")
        self.assertNotIn("loaded", row)
        self.assertEqual(row["status"], "unverified")
        self.assertFalse((root / "installations.json").exists())
        m.write(old / "manifest.json", dict(self.old, name="other"))
        self.assertNotIn("codex", m.installed(root))

    def test_timeout_selection(self):
        with patch("updates.build_opener") as client:
            remote = client.return_value.open
            remote.return_value.__enter__.return_value.read.return_value = b"abc"
            for url, seconds in [("https://api.github.com/repos/a/b", 15), ("https://github.com/a/b", 40)]:
                self.assertEqual(runner.updates.download(url, 8), b"abc")
                self.assertEqual(remote.call_args.kwargs["timeout"], seconds)
            remote.side_effect = TimeoutError
            with self.assertRaises(TimeoutError):
                runner.updates.download("https://github.com/a/b", 8)

    def test_download_preflight_environment_and_lock(self):
        import fcntl

        folder = self.root.parent / "garmin"
        folder.mkdir()
        with patch.dict(os.environ, MARATHON_COACH_NODE_MAJOR="16"):
            with self.assertRaisesRegex(ValueError, "Node"):
                upgrade.before_download(self.root, ["antigravity"])
        with (folder / "operation.lock").open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            with self.assertRaisesRegex(ValueError, "busy"):
                upgrade.before_download(self.root, ["antigravity"])
        self.assertEqual(upgrade.before_download(self.root, ["antigravity"])["pending_review"], 1)

    def test_protected_upgrade_original_is_inventoried_and_restores_only_clean_data(self):
        state = json.loads(self.raw)
        state["runs"]["8"] = {"seconds": 500, "fit": {"laps": [{"lat": 11.123456, "bpm": 149}]}}
        raw = json.dumps(state).encode()
        self.state.write_bytes(raw)
        m.write(self.root / "diagnostics.json", {"records": [{"code": "MEW-SYNC-001"}]})
        info = self.begin()
        folder = self.root / "backups" / info["backup"]
        self.assertFalse((folder / "diagnostics.json").exists())
        self.assertFalse(any(b"MEW-SYNC-001" in p.read_bytes() for p in folder.glob("*.json")))
        self.assertEqual((folder / "runner.json").read_bytes(), raw)
        self.assertEqual(runner.workspace.privacy_status(self.root), dict(
            protected_originals=1, quarantined=0, review_required=True))
        self.state.unlink()
        runner.storage.restore(self.state, dict(confirmed=True, upgrade_id=info["backup"]))
        self.assertEqual(runner.Plan(self.state).s["runs"]["8"]["fit"]["laps"], [{"bpm": 149}])
        self.assertTrue(runner.Plan(self.state).s["publication_paused"])
        self.assertEqual((folder / "runner.json").read_bytes(), raw)

    def test_session_presence_is_checked_without_copying_credentials(self):
        token = self.root.parent / "garmin/session/garmin_tokens.json"
        token.parent.mkdir(parents=True)
        token.write_text("SYNTHETIC_TOKEN")
        info = self.begin()
        self.assertFalse(
            any(
                b"SYNTHETIC_TOKEN" in f.read_bytes()
                for f in (self.root / "backups").rglob("*")
                if f.is_file()
            )
        )
        token.unlink()
        with self.assertRaisesRegex(ValueError, "Garmin"):
            upgrade.verify_data(info)

    def test_resume_after_switch_reuses_existing_backup(self):
        import contextlib
        import io

        info = self.begin()
        verified = dict(
            hosts=dict(antigravity=dict(registration="verified", installed_version=upgrade.VERSION))
        )
        finished = Mock(returncode=0, stdout=json.dumps(verified).encode())
        with (
            patch.object(upgrade.subprocess, "run", return_value=finished) as command,
            patch.object(upgrade, "snapshot", side_effect=AssertionError("duplicate backup")),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            upgrade.command("node", self.ag / "install.cjs", ["antigravity"], "antigravity", False)
        self.assertEqual(command.call_count, 2)
        record = m.read(self.root / "migration.json")["hosts"]["antigravity"]
        self.assertEqual(record["status"], "restart_required")
        self.assertEqual(record["backup"], info["backup"])
        self.assertEqual(self.raw, self.state.read_bytes())

    def test_insufficient_space_or_failed_backup_leaves_previous_registration_untouched(self):
        with patch.object(upgrade.shutil, "disk_usage", return_value=Mock(free=100)):
            with self.assertRaisesRegex(ValueError, "Insufficient"):
                upgrade.preflight(self.root)
        with (
            patch.object(upgrade.shutil, "copytree", side_effect=OSError("no space")),
            patch.object(upgrade.subprocess, "run") as command,
        ):
            with self.assertRaises(OSError):
                upgrade.command("node", self.ag / "install.cjs", ["antigravity"], "antigravity", False)
            command.assert_not_called()
        self.assertEqual(m.read(self.ag / "manifest.json"), self.old)
        self.assertEqual(self.raw, self.state.read_bytes())

    def test_downgrade_refusal_before_backup_or_launch(self):
        m.write(self.ag / "manifest.json", dict(self.old, version="9.9.9"))
        with patch.object(upgrade.subprocess, "run") as command:
            with self.assertRaisesRegex(ValueError, "downgrade"):
                upgrade.command("node", self.ag / "install.cjs", ["antigravity"], "antigravity", False)
            command.assert_not_called()
        self.assertEqual(self.raw, self.state.read_bytes())
        self.assertFalse((self.root / "backups").exists())

    def test_parallel_lookups_share_one_response(self):
        from concurrent.futures import ThreadPoolExecutor

        today = date(2027, 3, 6)
        get = Mock(return_value=dict(status="available", latest="9.0.0"))

        def query(_):
            return notices.automatic(self.plan, today, get, "0.9.22")

        with ThreadPoolExecutor(max_workers=3) as pool:
            alerts = list(pool.map(query, range(3)))
        self.assertEqual(sum(bool(alert) for alert in alerts), 1)
        get.assert_called_once()
        self.assertEqual(self.raw, self.state.read_bytes())
