"""Regression cases for training evidence, durable history and independent platform clocks."""

from copy import deepcopy
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import plistlib
from unittest.mock import patch

from test_calendar_review import parse_original, sample_fit
from test_publication import RunnerCase, day, runner, session


class SharedRecords(RunnerCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, MARATHON_COACH_HOST="codex"))
        self.enterContext(
            patch.object(runner.updates, "monthly_notice", return_value=None)
        )
        runner.workspace.activate(self.path)
        self.reload()

    def reload(self):
        self.plan = runner.Plan(self.path)

    def share(self):
        runner.maintenance.write(
            self.path.parent / "installations.json",
            {h: dict(loaded="0.9.23") for h in ("codex", "antigravity")},
        )
        self.call(
            "coach_settings",
            action="planner",
            planner="codex",
            revision=0,
            confirmed=True,
        )

    def sync(self):
        self.api.activities = [
            dict(
                activityId=42,
                startTimeLocal=day(0) + " 06:10:00",
                distance=5000,
                duration=1500,
                averageHR=155,
                maxHR=173,
                elevationGain=120,
            )
        ]
        self.call("sync_runs")

    def test_excluding_one_sensor_invalidates_shared_decision_and_stale_submit(self):
        self.share()
        self.plan.set_preferences(daily=dict(enabled=True, hour=0, minute=0, language="en", background_sync=True))
        self.reload()
        self.sync()
        before = self.call("today_advice")["coaching"]
        decision = dict(
            basis=before["basis"],
            action="adjust",
            recommendation="Shorten",
            reason="HR 155",
        )
        self.call("save_review", today=decision)
        self.plan.s["briefings"] = {day(0): dict(sync="ok")}
        self.plan.save()
        self.call("sensor_quality", sensor="hr", status="excluded", activity_id="42")
        with patch.dict(os.environ, MARATHON_COACH_HOST="antigravity"):
            self.reload()
            view = self.call("briefing_history")["coaching"]
            self.assertEqual((view["status"], view["next"]), ("stale", "facts_only"))
            self.assertNotIn("reason", view)
        with self.assertRaises(runner.CoachError):
            self.call("save_review", today=decision)
        fresh = self.call("today_advice")["coaching"]
        self.assertEqual(fresh["next"], "decide")
        self.call("activity_terrain", activity_id="42", terrain="flat")
        self.assertNotEqual(
            self.call("today_advice")["coaching"]["basis"], fresh["basis"]
        )
        self.assertFalse(self.api.writes)

    def test_later_worker_cannot_rewrite_local_history_or_claim_delivery(self):
        self.share()
        self.plan.set_preferences(
            daily=dict(
                enabled=True,
                background_sync=True,
                hour=5,
                minute=0,
                language="en",
                platform_times={"codex": [5, 0], "antigravity": [7, 0]},
            )
        )
        self.reload()
        clock = (
            datetime.now()
            .astimezone()
            .replace(hour=5, minute=0, second=0, microsecond=0)
        )

        def worker(at):
            with patch.dict(os.environ, MEW_DAILY_WORKER="1"):
                runner.daily.morning(self.plan, at, runner.connect, weather_rows=[])
            self.reload()

        def read():
            with patch.object(runner.daily, "datetime", wraps=datetime) as mock:
                mock.now.return_value = clock.replace(hour=8)
                return self.call("briefing_history", full=True, include_delivery=True)

        worker(clock)
        first = deepcopy(read()["briefings"][0])
        self.sync()
        worker(clock.replace(hour=7))
        current = read()
        self.assertEqual(current["briefings"][0], first)
        self.assertEqual(first["delivery"]["status"], "generated")
        self.assertEqual(
            current["coaching"]["current"]["today_activity"]["recorded_km"], 5
        )
        self.assertFalse(self.api.writes)

    def test_no_op_or_failed_import_does_not_evict_real_restore_points(self):
        self.sync()
        for i in range(3):
            self.call("runner_feedback", date=day(0), note=f"Feedback {i}")
        copies = [runner.storage.backup(self.path, i) for i in (1, 2, 3)]
        before = [p.read_bytes() for p in copies]
        for _ in range(2):
            self.assertTrue(self.call("sync_runs")["unchanged"])
        self.assertEqual(before, [p.read_bytes() for p in copies])
        with patch.object(self.api, "get_activities_by_date", side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                self.plan.import_runs(self.api)
        self.reload()
        self.assertEqual(self.plan.s["sync"], "failed")
        self.assertEqual(before, [p.read_bytes() for p in copies])
        self.api.activities[0]["distance"] = 6000
        self.call("sync_runs")
        previous = runner.storage.load(copies[0])
        self.assertEqual(previous["runs"]["42"]["km"], 5)
        self.assertNotEqual(previous["sync"], "in_progress")
        self.assertEqual(copies[1].read_bytes(), before[0])
        self.assertEqual(self.plan.s["runs"]["42"]["km"], 6)

    def schedule(self):
        self.enterContext(patch.object(Path, "home", return_value=self.path.parent))
        self.launch = self.enterContext(patch.object(runner.daily.subprocess, "run"))
        self.launch.return_value.returncode = 0
        self.call("set_daily_sync", language="en", hour=7, minute=0)
        return (
            self.path.parent / "Library/LaunchAgents" / (runner.daily.LABEL + ".plist")
        )

    def test_prefs_failure_restores_job_and_other_platform(self):
        self.share()
        job = self.schedule()
        old = job.read_bytes()
        with patch.object(
            self.plan, "set_preferences", side_effect=OSError("disk full")
        ):
            with self.assertRaises(OSError):
                self.call("set_daily_sync", hour=5)
        self.reload()
        self.assertEqual(self.call("coach_settings")["briefing"]["hour"], 7)
        self.assertEqual(job.read_bytes(), old)
        self.assertEqual(self.launch.call_args.args[0][1], "bootstrap")

    def test_same_time_retry_repairs_drift(self):
        job = self.schedule()
        data = plistlib.loads(job.read_bytes())
        data["StartCalendarInterval"]["Hour"] = 5
        job.write_bytes(plistlib.dumps(data))
        self.call("set_daily_sync", hour=7)
        self.assertEqual(
            plistlib.loads(job.read_bytes())["StartCalendarInterval"]["Hour"], 7
        )

    def test_failed_first_setup_removes_uncommitted_job(self):
        self.enterContext(patch.object(Path, "home", return_value=self.path.parent))
        launch = self.enterContext(patch.object(runner.daily.subprocess, "run"))
        launch.return_value.returncode = 0
        with patch.object(
            self.plan, "set_preferences", side_effect=OSError("disk full")
        ):
            with self.assertRaises(OSError):
                self.call("set_daily_sync", hour=5, language="en")
        self.assertFalse(
            (
                self.path.parent
                / "Library/LaunchAgents"
                / (runner.daily.LABEL + ".plist")
            ).exists()
        )
        self.assertEqual(
            [call.args[0][1] for call in launch.call_args_list],
            ["bootstrap", "bootout"],
        )
        self.reload()
        self.assertNotIn("daily", self.plan.s)

    def test_failed_registration_restores_old_job(self):
        from subprocess import CompletedProcess

        job = self.schedule()
        old = job.read_bytes()
        self.launch.side_effect = [CompletedProcess([], code) for code in (0, 1, 0)]
        with self.assertRaises(runner.CoachError):
            self.call("set_daily_sync", hour=5)
        self.assertEqual(job.read_bytes(), old)
        self.reload()
        self.assertEqual(self.call("coach_settings")["briefing"]["hour"], 7)

    def test_observation_timestamps_do_not_rotate_but_absence_and_recovery_do(self):
        self.sync()
        self.call("runner_feedback", date=day(0), note="Keep this restore point")
        last = runner.storage.backup(self.path, 1)
        previous = last.read_bytes()
        self.plan.s["runs"]["42"]["observed_at"] = "2025-01-01T01:02:03+00:00"
        self.plan.save()
        self.call("sync_runs")
        self.call("today_advice")
        self.assertEqual(last.read_bytes(), previous)
        self.api.activities.clear()
        self.call("sync_runs")
        self.assertNotIn("absent_since", runner.storage.load(last)["runs"]["42"])
        self.sync()
        self.assertIn("absent_since", runner.storage.load(last)["runs"]["42"])

    def test_interrupted_read_leaves_last_committed_cursor_and_activity(self):
        self.sync()
        before = self.path.read_bytes()
        with patch.object(
            self.api, "get_activities_by_date", side_effect=KeyboardInterrupt
        ):
            with self.assertRaises(KeyboardInterrupt):
                self.call("sync_runs")
        self.assertEqual(self.path.read_bytes(), before)
        self.reload()
        self.assertTrue(self.call("sync_runs")["unchanged"])
        self.assertEqual(self.plan.s["query_window"]["start"], day(-6))

    def test_activity_export_maps_fit_and_legacy_without_raw_data(self):
        self.sync()
        runs = self.plan.s["runs"]
        runs["42"]["fit"] = parse_original(sample_fit(60))
        runs["43"] = dict(id="43", avg_hr=135, rpe=0, feel=0, latitude=12.345)
        self.plan.save()
        self.reload()

        def export():
            result = self.call("runner_data", action="export", scope="activities")
            return json.loads(Path(result["file"]).read_bytes())["runs"]

        actual, legacy = export()
        self.assertEqual(
            [actual.get(k) for k in ("avg_hr", "max_hr", "rpe", "feel")],
            [155, 173, 6, 80],
        )
        self.assertNotIn("fit", actual)
        self.assertEqual(legacy, dict(id="43", avg_hr=135, rpe=0, feel=0))
        self.call("sensor_quality", sensor="hr", status="excluded", activity_id="42")
        self.assertFalse({"avg_hr", "max_hr"} & export()[0].keys())
        self.assertEqual(export()[1]["avg_hr"], 135)

    def test_week_changes_preserve_original_and_makeup_without_steps(self):
        original = dict(date="2026-12-22", name="Tempo", same_steps_as_current=True)
        history = [
            dict(
                id="a",
                current=session("Tempo", "2026-12-24", 40),
                original=original,
                status="runner_confirmed_skip",
            ),
            dict(
                id="b",
                current=dict(date="2026-12-27", reference="yesterday.session"),
                status="matched",
            ),
        ]
        yesterday = dict(session=session("Tempo", "2026-12-27", 40, makeup_for="a"))
        changes = list(runner.daily.week_changes(history, yesterday))
        self.assertEqual(
            changes[0]["original"], dict(date="2026-12-22", name="Tempo", seconds=2400)
        )
        self.assertEqual(changes[1]["makeup_for"], "2026-12-24")
        self.assertNotIn("steps", json.dumps(changes))

    def test_single_monday_offers_week_without_bulk_history_or_duplicate_sunday(self):
        monday = date(2026, 12, 28)
        self.plan.s["daily"] = dict(enabled=True, hour=0, minute=0)
        self.plan.s["sessions"]["s"] = session(
            "Long", str(monday - timedelta(days=1)), id="s", removed=False
        )
        self.plan.s["sessions"]["n"] = session(
            "Easy", str(monday + timedelta(days=2)), id="n", removed=False
        )
        clock = (
            datetime.combine(monday, datetime.min.time()).astimezone().replace(hour=8)
        )
        runner.daily.morning(self.plan, clock, runner.connect, weather_rows=[])
        for host in ("codex", "antigravity", "claude"):
            with patch.dict(os.environ, MARATHON_COACH_HOST=host):
                summary = self.call("briefing_history", start=str(monday))["briefings"][
                    0
                ]["summary"]
                week = summary["previous_calendar_week"]
                self.assertEqual(week["start"], "2026-12-21")
                self.assertEqual(len(week["days"]), 7)
                self.assertEqual(week["days"][-1]["reference"], "yesterday")
                self.assertEqual(summary["yesterday"]["planned"], {"seconds": 1800})
                self.assertEqual(summary["schedule"][2]["name"], "Easy")
                self.assertNotIn("steps", json.dumps(summary))
                rows = self.call("briefing_history", start=str(monday), days=7)[
                    "briefings"
                ]
                self.assertNotIn("previous_calendar_week", rows[0]["summary"])
