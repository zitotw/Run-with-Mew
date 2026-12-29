"""Shared runner, explicit planning authority and independent briefing preferences."""

import os
import plistlib
from pathlib import Path
from datetime import datetime
from unittest.mock import patch
from test_publication import RunnerCase, runner, session, day


class Platforms(RunnerCase):
    def setUp(self):
        super().setUp()
        self.ledger = self.path.parent / "installations.json"
        self.hosts("codex", "claude", "antigravity")
        self.host("codex")
        notice = patch.object(runner.updates, "monthly_notice", return_value=None)
        notice.start()
        self.addCleanup(notice.stop)
        configure = patch.object(
            runner.daily,
            "configure",
            side_effect=lambda root, enabled, h, m, **options: dict(hour=h, minute=m),
        )
        self.configure = runner.daily.configure
        self.launch = configure.start()
        self.addCleanup(configure.stop)

    def hosts(self, *hosts):
        runner.maintenance.write(
            self.ledger, {key: dict(installed="0.9.23", loaded="0.9.23") for key in hosts}
        )

    def host(self, host):
        env = patch.dict(os.environ, MARATHON_COACH_HOST=host)
        env.start()
        self.addCleanup(env.stop)
        self.plan = runner.Plan(self.path)

    def select(self, host, revision):
        return self.call(
            "coach_settings", action="planner", planner=host, revision=revision, confirmed=True
        )

    def options(self):
        return dict(version=self.plan.s["version"], changes=[session("Run", day(2))], reason="New")

    def test_no_auto_handoff_or_stale_switch(self):
        before = self.path.read_bytes()
        self.assertTrue(self.call("coach_settings")["planning"]["choice_required"])
        with self.assertRaises(runner.CoachError):
            self.call("plan_generate", **self.options())
        self.assertEqual(self.path.read_bytes(), before)
        with self.assertRaises(runner.CoachError):
            self.call("coach_settings", action="planner", planner="codex", revision=0)
        self.select("codex", 0)
        self.assertEqual(self.path.read_bytes(), before)
        saved = self.call("plan_preview", **self.options(), save_draft=True)
        self.host("claude")
        self.assertFalse(self.call("coach_settings")["planning"]["can_plan"])
        with self.assertRaisesRegex(runner.CoachError, "codex"):
            self.call("plan_preview", **self.options())
        before = self.path.read_bytes()
        for action, args in [
            ("plan_generate", self.options()),
            ("plan_preview", dict(self.options(), save_draft=True)),
            ("plan_accept", dict(draft_key=saved["preview"]["key"])),
            ("plan_generate", dict(progress=dict(action="begin"))),
            ("method_accept", dict(key="old")),
        ]:
            with self.subTest(action=action), self.assertRaisesRegex(runner.CoachError, "codex"):
                self.call(action, **args)
        self.assertEqual(self.path.read_bytes(), before)
        self.select("claude", 1)
        with self.assertRaises(runner.CoachError):
            self.select("antigravity", 1)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(self.api.writes)
        self.call("plan_accept", draft_key=saved["preview"]["key"], local_only=True)
        self.host("codex")
        with self.assertRaisesRegex(runner.CoachError, "claude"):
            self.call("plan_generate", **self.options())
        with self.assertRaisesRegex(runner.CoachError, "claude"):
            self.call("runner_feedback", date=day(0), note="Work conflict")
        self.host("claude")
        self.call("runner_feedback", date=day(0), note="Work conflict")
        self.assertEqual(len(self.call("runner_week", day=day(2))["sessions"]), 1)
        self.assertFalse(self.api.writes)

    def test_single_then_multiple_and_removal(self):
        self.hosts("codex", "worker")
        self.call("plan_generate", **self.options(), local_only=True)
        self.hosts("codex", "claude")
        self.assertTrue(self.call("coach_settings")["planning"]["choice_required"])
        self.select("claude", 0)
        self.hosts("codex")
        self.assertTrue(self.call("coach_settings")["planning"]["choice_required"])
        with self.assertRaises(runner.CoachError):
            self.call("plan_generate", **self.options())
        self.select("codex", 1)
        self.assertTrue(self.call("coach_settings")["planning"]["can_plan"])

    def test_briefing_toggle_and_shared_worker(self):
        self.select("codex", 0)
        self.call("set_daily_sync", initial_setup=True, language="en", hour=0, minute=0)
        self.call("set_daily_sync", enabled=False)
        self.assertFalse(self.call("setup_status")["briefing_enabled"])
        self.assertEqual(self.call("morning_briefing")["status"], "disabled")
        self.host("claude")
        self.assertTrue(self.call("coach_settings")["briefing"]["enabled"])
        self.assertEqual(self.call("set_daily_sync", enabled=False)["chat_task"]["action"], "pause")
        self.assertEqual(self.call("morning_briefing")["status"], "disabled")
        self.host("antigravity")
        self.assertEqual(
            runner.platform_policy.subscriptions(self.path.parent, self.plan.s["daily"]),
            dict(codex=False, claude=False, antigravity=True),
        )
        self.plan.bind(self.api)
        self.call("set_daily_sync", enabled=False)
        due = datetime.fromisoformat("2026-12-28T04:00:00+08:00")
        early = due.replace(hour=3, minute=59)
        self.assertEqual(runner.daily.morning(self.plan, early, runner.connect)["status"], "not_due")
        self.assertNotIn("morning_run", self.plan.s)
        self.assertEqual(runner.daily.morning(self.plan, due, runner.connect)["status"], "sync_only")
        self.assertNotIn("briefings", self.plan.s)
        self.assertTrue(self.plan.s["daily"]["background_sync"])
        self.host("codex")
        self.call("set_daily_sync", enabled=True)
        self.assertEqual(
            runner.platform_policy.subscriptions(self.path.parent, self.plan.s["daily"]),
            dict(codex=True, claude=False, antigravity=False),
        )

    def test_legacy_pause_and_cross_host_receipts(self):
        self.plan.set_preferences(
            daily=dict(enabled=False, background_sync=True, hour=0, minute=0, language="en")
        )
        self.host("codex")
        self.call("set_daily_sync", enabled=True)
        self.host("antigravity")
        self.assertFalse(self.call("coach_settings")["briefing"]["enabled"])
        self.call("set_daily_sync", enabled=True)
        runner.daily.morning(self.plan, datetime.now().astimezone(), runner.connect, weather_rows=[])
        key = day(0)
        self.plan.s["platform_deliveries"] = {"antigravity": {key: dict(id="prior", confirmed_by="host_receipt")}}
        self.plan.save()
        for host in ("antigravity", "codex"):
            self.host(host)
            for op, args in (("morning_briefing", {}), ("confirm_briefing_delivery",
                             dict(date=key, delivery_id="prior", evidence="host_receipt"))):
                with self.assertRaises(runner.CoachError):
                    self.call(op, **args)
            row = self.call("briefing_history", include_delivery=True)["briefings"][0]
            self.assertEqual(row["delivery"].get("delivery_id"), "prior" if host == "antigravity" else None)
        self.host("claude")
        self.assertEqual(self.call("morning_briefing")["status"], "disabled")

    def test_targeted_switch_preserves_time_and_is_independent_of_planner(self):
        # Exercise a real, isolated plist so the no-op path can verify the actual slots.
        self.launch.side_effect = self.configure
        self.enterContext(patch.object(Path, "home", return_value=self.path.parent))
        process = self.enterContext(patch.object(runner.daily.subprocess, "run"))
        process.return_value.returncode = 0
        self.select("codex", 0)
        self.call("set_daily_sync", initial_setup=True, language="zh-Hant", hour=6, minute=15)
        before = self.path.read_bytes()
        with self.assertRaises(runner.CoachError):
            self.call("set_daily_sync", platform="claude", enabled=False)
        self.host("claude")
        reply = self.call("set_daily_sync", enabled=False)
        self.assertEqual(reply["chat_task"]["action"], "pause")
        self.assertEqual(self.launch.call_count, 1)
        self.select("claude", 1)
        self.host("claude")
        config = self.call("coach_settings")
        self.assertTrue(config["planning"]["can_plan"])
        self.assertEqual(
            config["briefing"],
            dict(
                platform="claude",
                service="job_present",
                chat_delivery="confirm_in_cowork",
                hour=4,
                minute=0,
                enabled=False,
                background_sync=True,
            ),
        )
        self.assertFalse(self.call("set_daily_sync", initial_setup=True, language="en")["enabled"])
        self.assertEqual(self.plan.s["daily"]["language"], "zh-Hant")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(self.api.writes)

    def test_removed_planner_and_worker_cannot_write_or_keep_briefings_on(self):
        self.select("claude", 0)
        self.host("claude")
        self.call("set_daily_sync", initial_setup=True, language="en")
        self.host("antigravity")
        self.call("set_daily_sync", enabled=False)
        self.host("codex")
        self.call("set_daily_sync", enabled=False)
        runner.maintenance.record(self.path.parent, "claude", removed=True)
        view = self.call("coach_settings")
        self.assertTrue(view["planning"]["choice_required"])
        self.assertNotIn(
            "claude", runner.platform_policy.subscriptions(self.path.parent, self.plan.s["daily"])
        )
        with self.assertRaises(runner.CoachError):
            self.call("set_daily_sync", platform="claude", enabled=True)
        self.select("codex", 1)
        with patch.dict(os.environ, MEW_DAILY_WORKER="1"):
            self.assertFalse(runner.platform_policy.enabled(self.plan, for_chat=False))
            with self.assertRaises(runner.CoachError):
                self.call("plan_generate", **self.options())
        self.host("claude")
        with self.assertRaises(runner.CoachError):
            self.select("antigravity", 2)
        with self.assertRaises(runner.CoachError):
            self.call("morning_briefing")

    def test_old_global_opt_out_extends_to_later_installations(self):
        self.hosts("codex")
        self.plan.set_preferences(
            daily=dict(enabled=False, background_sync=True, hour=4, minute=0, language="en")
        )
        self.host("codex")
        self.call("set_daily_sync", enabled=True)
        self.hosts("codex", "antigravity")
        self.host("antigravity")
        self.assertEqual(
            runner.platform_policy.subscriptions(self.path.parent, self.plan.s["daily"]),
            dict(codex=True, antigravity=False),
        )
        with self.assertRaises(runner.CoachError):
            self.call("set_daily_sync", initial_setup=True, language="zh-Hant")
        self.assertFalse(self.call("coach_settings")["briefing"]["enabled"])

    def test_only_current_briefing_visible_and_shared_time_migrates_once(self):
        self.select("codex", 0)
        self.plan.set_preferences(
            daily=dict(enabled=True, background_sync=True, hour=6, minute=27, language="en")
        )
        self.host("codex")
        updated = self.call("set_daily_sync", hour=8)
        self.assertEqual((updated["hour"], updated["minute"]), (8, 27))
        self.host("claude")
        setup = self.call("set_daily_sync", enabled=True)
        self.assertEqual(setup["chat_task"]["time"], "06:27")
        paused = self.call("set_daily_sync", enabled=False, minute=45)
        self.assertEqual(paused["chat_task"]["time"], "06:45")
        self.host("antigravity")
        self.call("set_daily_sync", hour=5, minute=3)
        for host, enabled, hour, minute in (
            ("codex", True, 8, 27),
            ("claude", False, 6, 45),
            ("antigravity", True, 5, 3),
        ):
            self.host(host)
            expected = dict(
                platform=host, enabled=enabled, hour=hour, minute=minute, background_sync=True
            )
            menu = self.call("coach_settings")["briefing"]
            self.assertEqual(menu.pop("chat_delivery"), "confirm_in_cowork" if host == "claude" else "local_history_only")
            self.assertIn(menu.pop("service"), ("job_missing", "job_present"))
            self.assertEqual(menu, expected)
            if host == "codex":
                rows = [self.call("runner_week")["daily"], self.call("set_daily_sync", initial_setup=True)]
            else:
                with self.assertRaises(runner.CoachError):
                    self.call("runner_week")
                rows = [self.call("coach_settings")["briefing"]]
            for row in rows:
                for key, value in expected.items():
                    self.assertEqual(row[key], value)
                self.assertFalse(
                    {"platform_times", "default_time", "by_platform", "default_enabled"} & row.keys()
                )
        self.host("claude")
        self.assertEqual(self.call("set_daily_sync", enabled=True)["chat_task"]["time"], "06:45")
        for row in (updated, setup, paused):
            self.assertFalse(
                {"platform_times", "default_time", "by_platform", "default_enabled"} & row.keys()
            )

    def test_different_delivery_times_reuse_one_successful_import(self):
        self.select("codex", 0)
        self.call("set_daily_sync", language="en", hour=5, minute=10)
        self.host("antigravity")
        self.call("set_daily_sync", enabled=False)
        self.host("claude")
        self.assertEqual(self.call("set_daily_sync", hour=7, minute=20)["chat_task"]["time"], "07:20")
        start = datetime.now().astimezone().replace(hour=5, minute=10, second=0, microsecond=0)
        later = start.replace(hour=7, minute=20)
        self.plan.bind(self.api)
        with patch.object(
            runner.daily, "import_morning_activities", wraps=runner.daily.import_morning_activities
        ) as sync:

            def read(at, chat=False):
                return runner.daily.morning(self.plan, at, runner.connect, for_chat=chat, weather_rows=[])

            self.assertEqual(read(start)["status"], "ready")
            self.assertEqual(read(later.replace(minute=19), True)["status"], "not_due")
            self.assertEqual(read(later)["status"], "ready")
            self.assertEqual(read(later, True)["status"], "ready")
            self.host("codex")
            self.assertEqual(read(start, True)["status"], "ready")
            self.assertEqual(sync.call_count, 1)
        self.assertFalse(self.api.writes)

    def test_launch_agent_deduplicates_times_and_keeps_sync_when_paused(self):
        self.select("codex", 0)
        self.launch.side_effect = self.configure
        with (
            patch.object(Path, "home", return_value=self.path.parent),
            patch.object(runner.daily.subprocess, "run") as launch,
        ):
            launch.return_value.returncode = 0
            job = self.path.parent / "Library/LaunchAgents" / (runner.daily.LABEL + ".plist")

            def intervals():
                return plistlib.loads(job.read_bytes())["StartCalendarInterval"]

            self.call("set_daily_sync", language="en", hour=6, minute=5)
            self.assertEqual(intervals(), [dict(Hour=4, Minute=0), dict(Hour=6, Minute=5)])
            self.host("claude")
            self.call("set_daily_sync", hour=7, minute=30)
            self.host("antigravity")
            self.call("set_daily_sync", hour=7, minute=30)
            self.assertEqual(intervals(), [dict(Hour=6, Minute=5), dict(Hour=7, Minute=30)])
            self.call("set_daily_sync", enabled=False)
            self.host("codex")
            self.call("set_daily_sync", enabled=False)
            self.assertEqual(intervals(), dict(Hour=7, Minute=30))
            self.host("claude")
            self.call("set_daily_sync", enabled=False)
            self.assertEqual(intervals(), dict(Hour=7, Minute=30))
            self.assertTrue(self.call("coach_settings")["briefing"]["background_sync"])
            self.host("codex")
            self.call("set_daily_sync", enabled=True)
            self.assertEqual(intervals(), dict(Hour=6, Minute=5))

    def test_added_platform_inherits_default_and_does_not_move_previous_platform(self):
        self.hosts("codex")
        self.launch.side_effect = self.configure
        with (
            patch.object(Path, "home", return_value=self.path.parent),
            patch.object(runner.daily.subprocess, "run") as launch,
        ):
            launch.return_value.returncode = 0
            job = self.path.parent / "Library/LaunchAgents" / (runner.daily.LABEL + ".plist")
            self.call("set_daily_sync", language="en", hour=7, minute=35)
            self.hosts("codex", "claude")
            self.host("claude")
            runner.daily.refresh_calendar(self.path, job)
            self.assertEqual(
                plistlib.loads(job.read_bytes())["StartCalendarInterval"],
                [dict(Hour=4, Minute=0), dict(Hour=7, Minute=35)],
            )
            self.assertEqual(self.call("coach_settings")["briefing"]["hour"], 4)
            runner.daily.refresh_calendar(self.path, job)
            self.assertEqual(self.launch.call_count, 2)
            self.host("codex")
            runner.maintenance.record(self.path.parent, "claude", removed=True)
            runner.daily.refresh_calendar(self.path, job)
            self.assertEqual(
                plistlib.loads(job.read_bytes())["StartCalendarInterval"], dict(Hour=7, Minute=35)
            )
            self.assertEqual(self.call("coach_settings")["briefing"]["hour"], 7)

    def test_early_local_summary_and_invalid_paused_time(self):
        self.select("codex", 0)
        self.call("set_daily_sync", language="en", hour=8, minute=5)
        now = datetime.now().astimezone()
        self.plan.s["briefings"] = {str(now.date()): dict(sync="ok")}
        with patch.object(runner.daily, "datetime") as clock:
            clock.now.return_value.astimezone.return_value = now.replace(hour=8, minute=4)
            result = self.call("briefing_history")
            self.assertEqual(result["today_status"], "not_due")
            self.assertFalse(result["briefings"])
            clock.now.return_value.astimezone.return_value = now.replace(hour=8, minute=5)
            self.assertEqual(len(self.call("briefing_history")["briefings"]), 1)
            self.call("set_daily_sync", enabled=False)
            self.assertEqual(self.call("briefing_history")["today_status"], "disabled")
        before = self.plan.preferences.copy()
        with self.assertRaises(runner.CoachError):
            self.call("set_daily_sync", hour=24)
        self.assertEqual(runner.Plan(self.path).preferences, before)
