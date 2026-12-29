"""Interrupted publication, incomplete local copies and corrected Garmin summaries."""
from copy import deepcopy
from datetime import date, timedelta
import json
from pathlib import Path
from unittest.mock import Mock, patch

from test_publication import RunnerCase, runner, session, day
import upgrade


def activity():
    return dict(activityId=1, startTimeLocal=day(0) + " 08:00:00", distance=5000, duration=1800,
                averageHR=143, maxHR=164, activityType=dict(typeKey="running"))


class CalendarAgreement(RunnerCase):
    def move(self, draft):
        monday = date.today() + timedelta(days=7 - date.today().weekday())
        thu, fri = (str(monday + timedelta(days=d)) for d in (3, 4))
        original = dict(start=str(monday), goal="Base", days=[
            dict(date=thu, status="planned", reason="Ready"), dict(date=fri, status="rest", reason="Rest")])
        self.call("plan_generate", version=self.plan.s["version"], changes=[session("Easy", thu)],
                  reason="New week", week_plan=original)
        key, = self.plan.s["sessions"]
        args = dict(version=self.plan.s["version"], changes=[dict(id=key, date=fri)], reason="Unavailable")
        if draft:
            change = self.call("plan_preview", save_draft=True, **args)
            self.assertEqual(self.api.dates(), {101: thu})
            self.call("plan_accept", draft_key=change["preview"]["key"])
        else:
            self.call("plan_generate", **args)
        self.plan = runner.Plan(self.path)
        week = self.call("runner_week", start=str(monday))
        self.assertEqual(self.api.dates(), {101: fri})
        self.assertFalse(week["week"][thu])
        self.assertEqual(week["week"][fri][0]["id"], key)
        facts = runner.daily.briefing_facts(self.plan, monday, dict(activity_sync="ok"))
        data = self.call("runner_data", action="export", scope="training")
        saved = json.loads(Path(data["file"]).read_bytes())["weeks"][str(monday)]
        for view in (week["week_plan"]["current"], facts["week_plan"]["current"], saved):
            days = {row["date"]: row for row in view["days"]}
            self.assertEqual((days[thu]["status"], days[fri]["status"]), ("open", "planned"))
            self.assertEqual((days[thu]["reason"], days[fri]["reason"]), ("Unavailable", "Unavailable"))
        history = self.call("runner_week", start=str(monday), history=True)
        self.assertEqual(history["week_history"][str(monday)][0]["days"][0]["status"], "planned")

    def test_direct_move(self):
        self.move(False)

    def test_accepted_move(self):
        self.move(True)


class ReadBack(RunnerCase):
    def setUp(self):
        super().setUp()
        self.api.lose_reply = "schedule"
        self.call("plan_generate", version=self.plan.s["version"], reason="Fixture",
                  changes=[session("Easy", day(0))])
        self.key, = self.plan.s["sessions"]
        self.assertTrue(self.plan.s["registry"][self.key]["pending"])

    def verify_once(self, **args):
        self.plan = runner.Plan(self.path)
        result = self.call("publish_pending", **args)
        self.assertEqual(result["published"], [])
        self.assertFalse(self.call("runner_data", action="view")["publication_pending"])
        self.assertEqual(result["pending"], 0)
        self.assertEqual(result["verified"], 1)
        self.assertEqual(self.api.writes, [("create", 101), ("schedule", 101)])
        self.assertEqual(runner.Plan(self.path).s["registry"][self.key]["date"], day(0))

    def test_match_does_not_permanently_block_data_operations(self):
        self.api.activities = [activity()]
        self.call("sync_runs")
        self.call("match_runs", session_id=self.key, activity_ids=["1"])
        self.assertEqual(self.call("runner_week")["pending"], 1)
        self.assertTrue(self.call("publication_status")["review_required"])
        self.verify_once()
        self.assertEqual(self.call("runner_data", action="delete", scope="active_training")["status"],
                         "confirmation_required")

    def test_skip_and_unskip_do_not_requeue_confirmed_item(self):
        self.call("record_skipped_session", session_id=self.key, skipped=True)
        self.verify_once()
        self.call("record_skipped_session", session_id=self.key, skipped=False)
        self.assertEqual(self.plan.s["queue"], [])

    def test_past_item_not_found_or_timed_out_must_stay_pending(self):
        with patch("publication_queue.date") as clock:
            clock.today.return_value = date.fromisoformat(day(1))
            for reply in ({"calendarItems": []}, TimeoutError()):
                with patch.object(self.api, "get_scheduled_workouts", side_effect=[reply]):
                    result = self.call("publish_pending")
                    self.assertEqual(result["pending"], 1)
                    self.assertEqual(result["status"], "pending_review")
                    self.assertTrue(runner.Plan(self.path).s["registry"][self.key]["pending"])
            self.verify_once()

    def test_expired_incomplete_creation_does_not_leave_a_paused_queue(self):
        self.api.lose_reply = "create"
        self.call("plan_generate", version=self.plan.s["version"], reason="New session",
                  changes=[session("Another", day(1))])
        self.plan.set_publishing(False)
        with patch("publication_queue.date") as clock:
            clock.today.return_value = date.fromisoformat(day(2))
            result = self.call("publish_pending", review_only=True)
            self.assertEqual(result["pending"], 0)
        self.assertEqual(self.api.writes, [("create", 101), ("schedule", 101), ("create", 102)])
        self.assertFalse(self.plan.s["queue"])
        self.assertFalse(self.plan.s["auto"])

    def test_foreign_workout_cannot_clear_a_receipt(self):
        self.api.workouts[101]["description"] = "other"
        result = self.call("publish_pending", review_only=True)
        self.assertEqual(result["verified"], 0)
        self.assertEqual(result["pending"], 1)
        self.assertTrue(self.plan.s["registry"][self.key]["pending"])
        self.assertEqual(len(self.api.writes), 2)

    def test_failed_first_five_do_not_mask_later_receipts(self):
        for i in range(5):
            entry = deepcopy(self.plan.s["registry"][self.key])
            entry["marker"] = "other"
            self.plan.s["registry"]["!" + str(i)] = entry
        first = self.call("publish_pending", review_only=True)
        self.assertEqual(first["verified"], 0)
        self.plan = runner.Plan(self.path)
        second = self.call("publish_pending", review_only=True)
        self.assertEqual(second["verified"], 1)
        self.assertEqual(second["pending"], 5)
        self.assertEqual(len(self.api.writes), 2)

    def test_paused_review_never_recovers_by_writing(self):
        self.plan.set_publishing(False)
        with patch.object(self.api, "get_scheduled_workouts", return_value={"calendarItems": []}):
            self.assertEqual(self.call("publish_pending", review_only=True)["pending"], 1)
        self.verify_once(review_only=True)
        self.assertFalse(self.plan.s["auto"])
        self.plan.set_publishing(True)
        self.assertFalse(self.plan.s["queue"])

    def test_review_only_leaves_other_jobs_untouched(self):
        self.plan.s["queue"].append("later")
        self.plan.s["sessions"]["later"] = dict(session("Other", day(1)), id="later", removed=False)
        self.plan.save()
        result = self.call("publish_pending", review_only=True)
        self.assertEqual(result["pending"], 1)
        self.assertEqual(self.plan.s["queue"], ["later"])
        self.assertEqual(len(self.api.writes), 2)


class BackupRecovery(RunnerCase):
    damaged = b'{"runs":{"old":{"startLatitude":42.84213579}}'

    def test_only_manual_backup_guards_both_launch_and_install(self):
        self.plan.bind(self.api)
        saved = self.call("runner_data", action="backup")["backup"]
        self.path.unlink()
        for file in self.path.parent.glob("runner.backup-*.json"):
            file.unlink()
        for function, arg in ((runner.Plan, self.path), (upgrade.preflight, self.path.parent)):
            with self.assertRaises(runner.CoachError):
                function(arg)
        self.assertFalse(self.path.exists())
        self.assertEqual(runner.storage.status(self.path)["manual"][0]["backup"], saved)
        result = runner.storage.restore(self.path, dict(confirmed=True, backup=saved))
        self.assertEqual(result["status"], "restored")
        self.assertFalse(runner.Plan(self.path).s["auto"])

    def test_invalid_manual_copy_also_requires_review(self):
        folder = self.path.parent / "manual"
        folder.mkdir(exist_ok=True)
        (folder / "damaged.json").write_bytes(self.damaged)
        self.path.unlink()
        for file in self.path.parent.glob("runner.backup-*.json"):
            file.unlink()
        with self.assertRaises(runner.CoachError):
            runner.Plan(self.path)
        self.assertEqual(runner.storage.status(self.path)["invalid_backups"], 1)

    def copies(self):
        return [runner.storage.backup(self.path, i) for i in (1, 2, 3)]

    def seed_gap(self, position):
        for i, file in enumerate(self.copies(), 1):
            file.write_bytes(self.damaged if i == position else runner.storage.encode(dict(self.plan.s, version=10+i)))

    def check_isolation(self):
        snapshots = list((self.path.parent / "quarantine").glob("*.snapshot"))
        self.assertIn(self.damaged, [s.read_bytes() for s in snapshots])
        for file in self.copies():
            if file.exists():
                runner.storage.load(file)

    def test_corrupt_legacy_copy_leaves_rotation_after_verified_quarantine(self):
        self.seed_gap(1)
        runner.workspace.activate(self.path)
        self.check_isolation()
        self.plan = runner.Plan(self.path)
        self.plan.s["goal"] = "New goal"
        self.plan.save()
        self.assertEqual([runner.storage.load(f)["version"] for f in self.copies()[1:]], [12, 13])

    def test_active_rotation_preserves_good_copies_on_both_sides_of_gap(self):
        runner.workspace.activate(self.path)
        self.plan = runner.Plan(self.path)
        self.seed_gap(2)
        self.plan.s["goal"] = "New goal"
        self.plan.save()
        self.check_isolation()
        self.assertEqual([runner.storage.load(f)["version"] for f in self.copies()[1:]], [11, 13])

    def test_quarantine_failure_does_not_discard_original(self):
        runner.workspace.activate(self.path)
        self.plan = runner.Plan(self.path)
        self.seed_gap(3)
        before = [f.read_bytes() for f in [self.path, *self.copies()]]
        self.plan.s["goal"] = "New goal"
        with patch.object(runner.workspace, "quarantine", side_effect=OSError()), self.assertRaises(OSError):
            self.plan.save()
        self.assertEqual(before, [f.read_bytes() for f in [self.path, *self.copies()]])


class ImportChanges(RunnerCase):
    def setUp(self):
        super().setUp()
        self.api.activities = [activity()]
        self.call("sync_runs")

    def test_zone_and_fit_cache_follow_heart_rate_corrections(self):
        fetch = self.api.get_activity_hr_in_timezones = Mock()
        def read():
            return self.call("run_details", activity_id="1", detail="zones")["activity"]["hr_zones"]["seconds"]
        for i, field in enumerate(("averageHR", "maxHR"), 1):
            fetch.return_value = [dict(zoneNumber=i, secsInZone=1800, zoneLowBoundary=90+i)]
            self.assertEqual(read(), {f"zone{i}": 1800})
            self.plan.s["runs"]["1"]["fit"] = dict(status="available")
            self.call("sync_runs")
            self.assertIn("fit", self.plan.s["runs"]["1"])
            read()
            self.api.activities[0][field] -= 10
            self.call("sync_runs")
            saved = runner.Plan(self.path).s["runs"]["1"]
            self.assertNotIn("fit", saved)
            self.assertNotIn("garmin_activity_zones", saved)
            self.assertEqual(fetch.call_count, i)

    def test_report_absence_once_and_reappearance_once(self):
        for args in ({}, dict(start=day(0), end=day(0))):
            self.api.activities = []
            self.assertEqual(self.call("sync_runs", **args)["query"]["absent"], 1)
            first = self.plan.s["runs"]["1"]["absent_since"]
            self.assertTrue(self.call("sync_runs", **args).get("unchanged"))
            self.assertEqual(self.plan.s["runs"]["1"]["absent_since"], first)
            self.api.activities = [activity()]
            self.assertEqual(self.call("sync_runs", **args)["query"]["updated"], 1)
            self.assertNotIn("absent_since", self.plan.s["runs"]["1"])
            self.assertTrue(self.call("sync_runs", **args)["unchanged"])
