"""End-to-end regressions for role changes and notification delivery in a synthetic HOME."""
from datetime import date, datetime, timedelta
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from test_publication import runner, day, session
import test_daily_decision
import insights
import upgrade


class Handoff(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=home, MARATHON_COACH_HOST="claude"))
        base = runner.maintenance.support()
        self.root = base / "personal"
        self.path = self.root / "runner.json"
        g = base / "garmin"
        self.enterContext(patch.multiple(runner.g, ROOT=g, LOCK=g / "operation.lock",
                                         STATUS=g / "status.json", AUTH=g / "session"))
        self.enterContext(patch.object(runner, "connect", side_effect=AssertionError("unexpected connection")))
        self.enterContext(patch.object(runner.daily, "configure", side_effect=AssertionError("scheduler")))
        self.hosts = {k: dict(loaded="0.9.23") for k in ("codex", "claude")}
        self.save_hosts()
        self.prefs = self.root / "preferences.json"
        runner.maintenance.write(self.prefs, dict(planner="codex", planner_revision=1))
        self.plan = runner.Plan(self.path)
        self.plan.s.update(availability="Every day")
        self.plan.save()

    def save_hosts(self):
        runner.maintenance.write(self.root / "installations.json", self.hosts)

    def prepare(self):
        self.plan.s["briefings"] = {day(0): dict(date=day(0), sync="ok", quality={}, pending=0)}
        self.plan.save()
        self.plan.set_preferences(daily=dict(enabled=True, hour=0, minute=0, background_sync=True, language="en"))

    def test_queued_writes_do_not_survive_two_switches(self):
        os.environ["MARATHON_COACH_HOST"] = "codex"
        runner.workspace.activate(self.path)
        acquire = runner.g.acquire
        before = self.path.read_bytes()

        def delayed():
            with patch.object(runner.g, "acquire", acquire):
                for host in ("claude", "codex"):
                    revision = runner.platform_policy.role(self.root)["revision"]
                    runner.main("coach_settings", dict(action="planner", planner=host, confirmed=True, revision=revision))
                    os.environ["MARATHON_COACH_HOST"] = host
            return acquire()

        with patch.object(runner.g, "acquire", delayed):
            for op, args in (
                ("plan_generate", dict(version=0, changes=[session("old", day(3))], reason="late", local_only=True)),
                ("runner_feedback", dict(date=day(0), note="late")),
                ("plan_accept", dict(draft_key="stale")), ("sync_runs", {}), ("connect_garmin", {}),
            ):
                with self.subTest(op=op), self.assertRaisesRegex(runner.CoachError, "changed"):
                    runner.g.main(op) if op == "connect_garmin" else runner.main(op, args)
                self.assertEqual(before, self.path.read_bytes())

    def test_old_writer_prevents_every_notification_write(self):
        self.prepare()
        self.hosts["antigravity"] = dict(loaded="0.9.22")
        self.save_hosts()
        before = self.path.read_bytes(), self.prefs.read_bytes()
        for op, args in (("briefing_history", {}), ("morning_briefing", {}), ("morning_briefing", dict(resume_after="a")),
                         ("confirm_briefing_delivery", dict(date=day(0), delivery_id="a", evidence="host_receipt")),
                         ("set_daily_sync", dict(enabled=False))):
            with self.subTest(op=op), self.assertRaisesRegex(runner.CoachError, "antigravity"):
                runner.main(op, args)
            self.assertEqual(before, (self.path.read_bytes(), self.prefs.read_bytes()))
            self.assertFalse((self.root / "format.json").exists())

    def test_missing_installation_and_broken_runner_allow_explicit_recovery(self):
        self.hosts["codex"] = dict(installed="0.9.22", loaded="0.9.22")
        self.save_hosts()
        self.assertEqual(runner.workspace.differences(self.root, "0.9.23")["codex"]["action"], "verify")
        self.path.write_bytes(b"{")
        view = runner.main("coach_settings", {})["planning"]
        self.assertTrue(view["choice_required"])
        self.assertEqual(view["available"], ["claude"])
        self.assertEqual(view["required_updates"], {"codex": "verify"})
        with self.assertRaises(runner.CoachError):
            runner.main("coach_settings", dict(action="planner", planner="claude", confirmed=True, revision=1))
        runner.maintenance.record(self.root, "codex", removed=True, status="removed")
        with self.assertRaises(runner.CoachError):
            runner.main("backup_status", {})
        with self.assertRaises(runner.CoachError):
            runner.main("coach_settings", dict(action="planner", planner="codex", confirmed=True, revision=1))
        runner.main("coach_settings", dict(action="planner", planner="claude", confirmed=True, revision=view["revision"]))
        self.assertIsInstance(runner.main("backup_status", {}), dict)
        self.assertEqual(self.path.read_bytes(), b"{")

    def test_compatible_newer_release_warns_once_but_policy_can_require_an_update(self):
        self.hosts["claude"] = dict(loaded="0.9.24")
        self.save_hosts()
        with patch.dict(os.environ, MARATHON_COACH_HOST="codex"):
            runner.workspace.activate(self.path)
            self.assertTrue(runner.platform_policy.role(self.root)["can_plan"])
            changes = runner.workspace.notice(self.root, "0.9.23")
            self.assertEqual(changes["codex"]["recommended"], "0.9.24")
            self.assertIsNone(runner.workspace.notice(self.root, "0.9.23"))
            policy = self.root / "format.json"
            original = runner.maintenance.read(policy)
            before = self.path.read_bytes(), self.prefs.read_bytes()
            for restriction in ("blocked_roles", "blocked_read", "blocked_write"):
                runner.maintenance.write(policy, {**original, restriction: ["0.9.24"]})
                self.assertEqual(runner.main("coach_settings", {})["planning"]["required_updates"],
                                 {"claude": "update"})
                for op in ("runner_week", "runner_profile", "sync_runs", "publish_pending", "morning_briefing"):
                    with self.subTest(op=op), self.assertRaisesRegex(runner.CoachError, "claude"):
                        runner.main(op, {})
                with self.assertRaisesRegex(runner.CoachError, "claude"):
                    runner.g.main("connect_garmin")
                with self.assertRaisesRegex(runner.CoachError, "claude"):
                    runner.workspace.activate(self.path)
                self.assertEqual(before, (self.path.read_bytes(), self.prefs.read_bytes()))
            runner.maintenance.record(self.root, "claude", removed=True)
            self.assertTrue(runner.platform_policy.role(self.root)["can_plan"])

    def test_restart_only_and_worker_rechecked_after_migration(self):
        runner.workspace.activate(self.path)
        self.hosts["worker"] = dict(loaded="0.9.22")
        self.save_hosts()
        with patch.dict(os.environ, MEW_DAILY_WORKER="1"):
            with self.assertRaisesRegex(runner.CoachError, "worker"):
                runner.platform_policy.request(self.root, "daily_tick", {})
        check = runner.workspace.required_updates
        self.assertEqual(check(self.root, {"claude":dict(installed="0.9.23", status="restart_required")}),
                         {"claude":"restart"})
        self.assertEqual(check(self.root, {"claude":dict(installed="0.9.23", loaded="0.9.22")}),
                         {"claude":"restart"})
        self.assertEqual(check(self.root, {"claude":dict(installed="0.9.22", loaded="0.9.23")}),
                         {"claude":"update"})

    def test_guard_retries_without_changing_user_settings_or_creating_a_missing_plan(self):
        self.prepare()
        runner.storage.backup(self.path, 1).write_bytes(self.path.read_bytes())
        original = self.path.read_bytes()
        previous = self.prefs.read_bytes()
        with patch.object(runner.workspace, "quarantine", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                runner.workspace.protect_legacy(self.path)
        self.assertEqual(self.path.read_bytes(), original)
        runner.workspace.protect_legacy(self.path)
        guarded = self.path.read_bytes()
        self.assertEqual(runner.storage.decode(guarded), dict(runner.storage.decode(original), schema_version=2))
        runner.workspace.protect_legacy(self.path)
        self.assertEqual(self.path.read_bytes(), guarded)
        self.assertEqual(self.prefs.read_bytes(), previous)
        self.path.unlink()
        runner.workspace.protect_legacy(self.path)
        self.assertFalse(self.path.exists())

    def test_setup_and_local_only(self):
        briefing = runner.main("coach_settings", {})["briefing"]
        self.assertFalse(briefing["enabled"])
        self.assertTrue(briefing["default_enabled"])
        self.assertEqual(briefing["service"], "not_configured")
        self.assertEqual(briefing["chat_delivery"], "confirm_in_cowork")
        self.prepare()
        os.environ["MARATHON_COACH_HOST"] = "codex"
        with self.assertRaises(runner.CoachError):
            runner.main("set_daily_sync", dict(platform="claude", enabled=False))

    def test_scheduled_consumer_waits_outside_lock_and_no_dual_write(self):
        self.prepare()
        self.plan.s.pop("briefings")
        self.plan.save()
        job = self.root.parents[2] / "LaunchAgents" / (runner.daily.LABEL + ".plist")
        job.parent.mkdir(parents=True, exist_ok=True)
        job.touch()

        runner.g.ROOT.mkdir(exist_ok=True)

        def worker(_):
            with runner.g.acquire():
                self.prepare()

        with patch.object(runner.time, "sleep", side_effect=worker) as wait:
            self.assertEqual(runner.main("morning_briefing", {})["status"], "ready")
            wait.assert_called_once()
        self.assertNotIn("chat_briefing_dates", runner.Plan(self.path).s)
        self.assertEqual(runner.main("morning_briefing", {})["status"], "delivery_pending")

    def test_wait_times_out_without_autonomous_work(self):
        self.prepare()
        self.plan.s.pop("briefings")
        self.plan.save()
        job = self.root.parents[2] / "LaunchAgents" / (runner.daily.LABEL + ".plist")
        job.parent.mkdir(parents=True, exist_ok=True)
        job.touch()
        before = self.path.read_bytes()
        with patch.object(runner.time, "sleep") as wait:
            self.assertEqual(runner.main("morning_briefing", {})["status"], "not_prepared")
            self.assertEqual(wait.call_count, 15)
        self.assertEqual(self.path.read_bytes(), before)

    def test_changed_while_waiting_for_python_rejects_early(self):
        os.environ.update(MARATHON_COACH_HOST="codex", MEW_REQUEST_REVISION="0")
        before = self.path.read_bytes()
        with self.assertRaisesRegex(runner.CoachError, "changed"):
            runner.main("runner_feedback", dict(date=day(0), note="stale"))
        self.assertEqual(before, self.path.read_bytes())

    def test_monday_and_old_summary_never_export_nested_fields(self):
        self.prepare()
        message = self.plan.s["briefings"][day(0)]
        previous = dict(days=[dict(date=day(-6), planned=dict(seconds=1800, reason="PRIVATE"))])
        message.update(previous_calendar_week=previous, schedule=[dict(date=day(0)), dict(date=day(1))])
        self.plan.s["sessions"]["new"] = session("New", day(1), id="new", removed=False)
        self.plan.save()
        row = runner.main("briefing_history", {})["briefings"][0]["summary"]
        self.assertNotIn("PRIVATE", json.dumps(row))
        self.assertEqual(row["schedule"][1]["name"], "New")
        old = runner.daily.notification_summary(self.plan, message, day(0), single=True, today=day(1))
        self.assertNotIn("schedule_changed", old)
        self.assertNotIn("New", json.dumps(old))

    def test_posting_receipt_only_confirms_the_recipient_app(self):
        self.prepare()
        notice = dict(version="0.9.99", summary="PRIVATE")
        runner.maintenance.write(self.root / "updates.json", dict(release=notice))
        self.plan.s["briefings"][day(0)]["release"] = dict(notice, hosts=["claude", "codex"])
        self.plan.save()
        result = runner.main("morning_briefing", {})
        self.assertEqual(result["message"]["release"], dict(version=notice["version"]))
        runner.main("confirm_briefing_delivery", dict(date=day(0), delivery_id=result["delivery_id"],
                                                      evidence="host_receipt"))
        data = runner.maintenance.read(self.root / "updates.json")
        self.assertEqual(data["ack"], {"claude": notice["version"]})
        self.assertNotIn("release", runner.main("briefing_history", {})["briefings"][0]["summary"])

    def test_restricted_weather_and_stale_release(self):
        self.prepare()
        row = self.plan.s["briefings"][day(0)]
        row.update(race_weather=[dict(date=day(5), status="ready", strategy_history=[dict(reason="PRIVATE")])],
                   release=dict(version="0.9.99", hosts=["PRIVATE"]))
        self.plan.save()
        self.assertNotIn("PRIVATE", json.dumps(runner.main("briefing_history", {})))
        self.plan.set_preferences(race_weather=False)
        for result in (runner.main("briefing_history", {}), runner.main("morning_briefing", {})):
            self.assertNotIn("race_weather", json.dumps(result))
            self.assertNotIn("0.9.99", json.dumps(result))

    def test_upgrade_checks_preferences_without_rolling_them_back(self):
        with patch.multiple(upgrade, ROOT=self.root.parent, PERSONAL=self.root, RUNNER=self.path,
                            BACKUPS=self.root / "backups", WORKER=self.root / "daily-worker",
                            JOB=self.root / "job", JOURNAL=self.root / "migration.json", previous=lambda host: None):
            info = upgrade.snapshot("codex", None)
            self.prefs.write_text('{"planner_revision":1, "planner":"codex"}')
            upgrade.verify_data(info)
            runner.maintenance.write(self.prefs, dict(planner="claude", planner_revision=2, race_weather=False))
            with self.assertRaisesRegex(runner.CoachError, "preferences"):
                upgrade.verify_data(info)
            self.assertEqual(runner.maintenance.read(self.prefs)["planner"], "claude")


class Facts(unittest.TestCase):
    def setUp(self):
        self.c = c = test_daily_decision.DailyDecision()
        self.addCleanup(c.doCleanups)
        c.setUp()
        c.select("codex")
        self.sid = next(iter(c.plan.s["sessions"]))

    def test_cancelled_session_is_not_presented_as_a_confirmed_rest(self):
        c = self.c
        runner.daily.morning(c.plan, datetime.now().astimezone(), runner.connect, weather_rows=[])
        c.call("plan_generate", version=c.plan.s["version"], changes=[dict(id=self.sid, remove=True)],
               reason="Cancelled", local_only=True)
        c.host("antigravity")
        view = c.call("briefing_history")["briefings"][0]["summary"]
        self.assertEqual(view["plan_change"]["status"], "cancelled")
        self.assertNotEqual(view["plan"].get("status"), "rest")

    def test_live_projection_preserves_snapshot(self):
        c = self.c
        runner.daily.morning(c.plan, datetime.now().astimezone(), runner.connect, weather_rows=[])
        c.call("plan_generate", version=c.plan.s["version"], changes=[dict(id=self.sid, date=day(1))],
               reason="Move tomorrow", local_only=True)
        c.host("claude")
        self.assertEqual(c.call("briefing_history")["coaching"]["next"], "facts_only")
        c.host("codex")
        c.review(c.call("briefing_history")["coaching"]["basis"], action="rest", recommendation="Rest")
        c.host("claude")
        for message in (c.call("morning_briefing")["message"], c.call("briefing_history")["briefings"][0]["summary"]):
            self.assertTrue(message["schedule_changed"])
            self.assertEqual(message["plan_change"], dict(status="rescheduled", date=day(1)))
            self.assertNotIn("name", message["plan"])
        self.assertEqual(c.plan.s["briefings"][day(0)]["schedule"][0]["session"]["name"], "Planned workout")
        self.assertFalse(c.api.writes)

    def test_stable_owner_for_seven_days_one_worker_no_notification_replay(self):
        c = self.c
        monday = date(2026, 12, 14)
        with patch.object(runner.daily, "import_morning_activities",
                          wraps=runner.daily.import_morning_activities) as imports:
            for i in range(7):
                current = datetime.combine(monday + timedelta(days=i), datetime.min.time()).astimezone()
                with patch.dict(os.environ, MEW_DAILY_WORKER="1"):
                    runner.daily.morning(c.plan, current, runner.connect, weather_rows=[])
                before = imports.call_count
                for host in ("codex", "antigravity", "claude"):
                    c.host(host)
                    with patch.object(runner.daily, "datetime", wraps=datetime) as clock:
                        clock.now.return_value = current
                        rows = c.call("briefing_history", start=str(current.date()))["briefings"]
                    self.assertEqual(len(rows), 1)
                    self.assertEqual("previous_calendar_week" in rows[0]["summary"], i == 0)
                    if host == "claude":
                        first = runner.daily.morning(c.plan, current, runner.connect, for_chat=True)
                        self.assertTrue(first["notification_only"])
                        retry = runner.daily.morning(c.plan, current, runner.connect, for_chat=True)
                        self.assertEqual(retry["status"], "delivery_pending")
                    if host != "codex":
                        with self.assertRaises(runner.CoachError):
                            c.call("runner_feedback", note="not saved", date=str(current.date()))
                self.assertEqual(imports.call_count, before)
                self.assertEqual(c.call("coach_settings")["planning"]["revision"], 1)
            self.assertEqual(imports.call_count, 7)
        self.assertFalse(c.api.writes)

    def test_corrected_and_excluded_measurements_invalidate_only_related_evidence(self):
        c = self.c

        def sync(hr, seconds):
            c.api.activities = [dict(activityId=1, startTimeLocal=day(0)+"T08:00:00",
                                     distance=5000, duration=seconds, averageHR=hr)]
            c.call("sync_runs")

        def stale():
            return insights.assessment(c.plan.s, date.today())["observations"][0]["needs_review"]

        sync(135, 1800)
        c.call("match_runs", session_id=self.sid, activity_ids=["1"])
        c.call("save_review", decision="maintain", reason="sample", version=c.plan.s["version"],
               observation=dict(text="progress", outcome="improved", sessions=[self.sid]))
        sync(135, 1800)
        self.assertFalse(stale())
        sync(175, 3600)
        self.assertTrue(stale())
        sync(135, 1800)
        self.assertFalse(stale())
        c.call("sensor_quality", sensor="hr", status="excluded", activity_id="1")
        c.select("claude", 1)
        c.host("claude")
        self.assertTrue(stale())
