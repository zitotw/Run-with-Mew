"""Synthetic v0.9.23 upgrade, publication and privacy regressions. No live accounts."""

from datetime import datetime
import json
from unittest.mock import patch

from test_publication import RunnerCase, runner, day, session


class Changes(RunnerCase):
    def generate(self, days, *, draft=False, **args):
        return self.call(
            "plan_preview" if draft else "plan_generate",
            version=self.plan.s["version"],
            reason="Series",
            changes=[session("Easy", day(i)) for i in days],
            **args,
        )

    def test_preferences_do_not_rotate_backups_and_recovery_remains_paused(self):
        with patch.object(
            runner.daily, "configure", side_effect=lambda root, enabled, h, m: dict(hour=h, minute=m)
        ):
            self.call("set_daily_sync", enabled=True, language="en")
            for v in range(3):
                self.generate([v + 1], local_only=True)
            before = [runner.storage.backup(self.path, i).read_bytes() for i in (1, 2, 3)]
            self.call("set_daily_sync", enabled=False)
            self.assertEqual(
                before, [runner.storage.backup(self.path, i).read_bytes() for i in (1, 2, 3)]
            )
        self.path.write_bytes(b"fixture-corrupt")
        runner.storage.restore(self.path, dict(confirmed=True, index=1))
        state = runner.Plan(self.path).s
        self.assertFalse(state["daily"]["enabled"])
        self.assertTrue(state["daily"]["background_sync"])
        self.assertTrue(state["publication_paused"])
        self.assertFalse(state["auto"])

    def test_never_connected_does_not_queue_or_report_failure(self):
        with patch.object(runner, "connect", side_effect=runner.NotConnected("not_connected")):
            result = self.generate([1])
            self.assertEqual(result["pending"], 0)
            self.assertEqual(self.call("today_advice")["message"]["sync"], "not_connected")
        self.generate([2])
        self.assertEqual(list(self.api.dates().values()), [day(2)])

    def test_lost_schedule_survives_disable(self):
        self.api.lose_reply = "schedule"
        self.generate([2])
        self.plan.set_publishing(False)
        writes = list(self.api.writes)
        self.plan = runner.Plan(self.path)
        self.plan.set_publishing(True)
        self.call("publish_pending")
        self.assertEqual(writes, self.api.writes)
        self.assertFalse(any(row.get("pending") for row in self.plan.s["registry"].values()))

    def test_only_requested_publications_and_worker_continues_without_briefing(self):
        self.plan.bind(self.api)
        with patch.object(runner, "connect", side_effect=OSError("offline")):
            self.generate([15])
        draft = self.generate(range(1, 8), draft=True, save_draft=True)
        self.call("plan_accept", draft_key=draft["preview"]["key"])
        self.assertNotIn(day(15), self.api.dates().values())
        self.plan.s["daily"] = dict(enabled=False, background_sync=True, hour=0, minute=0)
        with patch.object(runner.updates, "monthly_notice", return_value=None):
            runner.daily.morning(self.plan, datetime.now().astimezone(), runner.connect)
        self.assertEqual(sorted(self.api.dates().values()), [day(i) for i in range(1, 8)])
        self.assertNotIn("briefings", self.plan.s)

    def test_nested_activity_location_removed_without_losing_public_race_or_recovery(self):
        from hashlib import sha256

        root = self.path.parent
        self.plan.s["runs"]["21"] = dict(
            start=day(-1) + "T03:00:00", seconds=123, endLatitude=47.5317,
            fit=dict(laps=[dict(lat=47.5317, longitude=1.2345, temperature=32,
                                samples=[dict(position_lat=144, position_long=211, heart_rate=153)])]),
        )
        self.plan.s["races"][0].update(latitude=11.22234, longitude=38.12345)
        raw = json.dumps(self.plan.s).encode()
        self.path.write_bytes(raw)
        runner.storage.backup(self.path, 1).write_bytes(raw)
        runner.workspace.activate(self.path)
        plan = runner.Plan(self.path)
        backup = runner.runner_data.backup(plan)["backup"]
        original = root / "quarantine" / (sha256(raw).hexdigest() + ".snapshot")
        self.assertEqual(original.read_bytes(), raw)
        for item in (self.path, runner.storage.backup(self.path, 1), root / "manual" / (backup + ".json")):
            state = json.loads(item.read_bytes())
            run = state["runs"]["21"]
            self.assertEqual(run["fit"]["laps"], [{"samples": [{"heart_rate": 153}]}])
            self.assertNotIn("endLatitude", run)
            self.assertEqual(state["races"][0]["latitude"], 11.22)
            self.assertEqual(state["races"][0]["longitude"], 38.12)
        self.path.write_bytes(b"broken")
        runner.storage.restore(self.path, dict(index=1, confirmed=True))
        self.assertEqual(runner.Plan(self.path).s["runs"], plan.s["runs"])
        self.assertEqual(original.read_bytes(), raw)
        self.assertFalse(self.api.writes)

    def test_first_migration_warns_about_manual_clients_without_claiming_detection(self):
        empty = runner.Plan(self.path.with_name("fresh.json"))
        hint = "close_manual_legacy_copies"
        self.assertNotIn(hint, runner.setup_status(empty)["pending"])
        self.assertIn(hint, self.call("setup_status")["pending"])
        runner.workspace.activate(self.path)
        self.plan = runner.Plan(self.path)
        self.assertNotIn(hint, self.call("setup_status")["pending"])

    def test_old_locations_do_not_follow_training(self):
        self.plan.s["runs"]["21"] = dict(
            start=day(-1) + "T03:00:00", weather_cell=[1.22, 3.45], seconds=123
        )
        self.path.write_text(json.dumps(self.plan.s))
        self.plan = runner.Plan(self.path)
        self.plan.profile(
            dict(
                version=self.plan.s["version"],
                races=[
                    dict(
                        name="Public",
                        km=10,
                        date=day(45),
                        role="primary",
                        latitude=12.123456,
                        longitude=-19.678912,
                    )
                ],
            )
        )
        self.assertNotIn("weather_cell", self.path.read_text())
        self.assertNotIn("weather_cell", runner.storage.backup(self.path, 1).read_text())
        self.assertNotIn("12.123456", self.path.read_text())
        self.assertNotIn("latitude", json.dumps(self.call("runner_week")))

    def test_draft_replay_local_adoption_and_unrelated_edit(self):
        first = self.generate([1], draft=True, save_draft=True)["preview"]
        second = self.generate([2], draft=True, save_draft=True, prior_key=first["key"])["preview"]
        with self.assertRaises(runner.CoachError):
            self.generate([1], draft=True, save_draft=True, prior_key=first["key"])
        self.generate([5], local_only=True)
        self.assertEqual(self.plan.saved_draft("plan")["status"], "stale")
        self.assertEqual(self.plan.s["draft"]["key"], second["key"])
        self.assertEqual(self.plan.s["draft"]["reason"], "Series")
        current = self.generate([2], draft=True, save_draft=True, prior_key=second["key"])["preview"]
        self.call("plan_accept", draft_key=current["key"], local_only=True)
        self.assertFalse(self.api.writes)
        self.assertFalse(self.plan.s["queue"])

    def test_makeup_preserves_prior_session(self):
        self.plan.s["sessions"]["y"] = session("Earlier", day(-1), id="y", removed=False)
        args = dict(
            version=self.plan.s["version"],
            reason="No time",
            local_only=True,
            changes=[dict(makeup_for="y", date=day(0))],
        )
        with self.assertRaises(runner.CoachError):
            self.call("plan_generate", **args)
        self.plan.set_skipped("y", True)
        args["version"] = self.plan.s["version"]
        self.call("plan_generate", **args)
        self.assertEqual(self.plan.s["sessions"]["y"]["date"], day(-1))
        self.assertEqual(len(self.plan.s["sessions"]), 2)
        args["version"] = self.plan.s["version"]
        args["changes"][0]["date"] = day(1)
        with self.assertRaises(runner.CoachError):
            self.call("plan_generate", **args)

    def test_single_day_and_feedback_clear(self):
        self.generate([2, 3], local_only=True)
        first = self.call("runner_feedback", date=day(0), scope="constraint", note="first")
        self.call("runner_feedback", date=day(0), scope="constraint", note="other")
        self.call("runner_feedback", date=day(0), note="cleared", resolves=first["feedback"]["id"])
        row = self.call("runner_week", day=day(2))
        self.assertEqual(row["date"], day(2))
        self.assertNotIn("week", row)
        self.assertNotIn("first", json.dumps(row))
        self.assertIn("other", json.dumps(row))
        self.assertEqual(len(self.plan.s["feedback"]), 3)

    def test_full_schedule_and_small_response(self):
        result = self.generate(range(1, 121), local_only=True)
        self.assertEqual(result["changed_sessions"], 120)
        self.assertNotIn("changes", result)
        self.assertEqual(result["end"], day(120))

    def test_long_season_lost_receipt_recovery(self):
        self.plan.s["daily"] = dict(enabled=False, background_sync=True, hour=0, minute=0)
        self.plan.save()
        scheduled = self.api.schedule_workout

        def interrupt(wid, when):
            if when == day(37):
                self.api.lose_reply = "schedule"
            scheduled(wid, when)

        self.api.schedule_workout = interrupt
        proposal = self.generate(range(1, 121), draft=True, save_draft=True)
        first = self.call("plan_accept", draft_key=proposal["preview"]["key"])
        self.assertEqual(first["pending_current"], 115)
        for _ in range(30):
            if not self.plan.s["queue"]:
                break
            runner.daily.morning(self.plan, datetime.now().astimezone(), runner.connect)
            if len(self.api.slots) == 37:
                self.assertTrue(any(row.get("pending") for row in self.plan.s["registry"].values()))
                self.plan = runner.Plan(self.path)
                self.assertEqual(len(self.plan.s["queue"]), 84)
        self.assertEqual(len(self.api.slots), 120)
        self.assertEqual(len(self.api.workouts), 120)
        self.assertEqual(len([w for w in self.api.writes if w[0] == "schedule"]), 120)
        self.assertFalse(self.plan.s["queue"])
        self.assertNotIn("briefings", self.plan.s)

    def test_resume_complete_weeks_once(self):
        from datetime import date, timedelta

        self.plan.s.update(races=[], race_book=[])
        self.plan.save()
        start = date.today() + timedelta(days=7 - date.today().weekday())
        finish = start + timedelta(days=13)

        def step(action, **fields):
            return self.call("plan_generate", progress=dict(action=action, **fields))

        initial = self.call(
            "plan_generate",
            progress=dict(action="begin", start=str(start), end=str(finish), count=2),
            version=self.plan.s["version"],
            reason="Season",
            season="Base",
        )
        key = initial["request"]
        self.assertEqual(step("status")["count"], 0)
        for i in (1, 2):
            week = start + timedelta(weeks=i - 1)
            days = [
                dict(
                    date=str(week + timedelta(days=d)),
                    reason="Base or recovery",
                    status="planned" if d == 0 else "rest",
                )
                for d in range(7)
            ]
            part = dict(
                progress=dict(action="part", request=key, part=i),
                changes=[session("Base", str(week))],
                weeks=[dict(start=str(week), goal="Base", days=days)],
            )
            result = self.call("plan_generate", **part)
            self.plan = runner.Plan(self.path)
            self.assertEqual(self.call("plan_generate", **part), result)
            self.assertFalse(self.api.writes)
            if i == 1:
                with self.assertRaises(runner.CoachError):
                    step("finish", request=key)
        self.assertEqual(step("finish", request=key)["changed_sessions"], 2)
        self.assertEqual(step("finish", request=key)["status"], "already_committed")
        self.assertEqual(self.call("runner_week", day=str(finish))["week_plan"]["current"]["number"], 2)
        self.assertEqual(len(self.api.slots), 2)

    def test_policy_denies_before_read_and_interrupted_migration(self):
        root = self.path.parent
        runner.maintenance.write(
            root / "installations.json", dict(claude=dict(loaded="0.9.21", installed="0.9.23"))
        )
        prior = self.path.read_bytes()
        with self.assertRaises(runner.CoachError):
            runner.workspace.activate(self.path)
        self.assertEqual(self.path.read_bytes(), prior)
        self.assertEqual(runner.workspace.differences(root, "0.9.23")["claude"]["action"], "restart")
        runner.maintenance.write(root / "installations.json", {})
        runner.maintenance.write(
            root / "weather.json", {"runs": {"8": {"cell": [1.23, 3.45]}}, "climate": {"example": 1}}
        )
        runner.workspace.activate(self.path)
        self.assertEqual(runner.maintenance.read(root / "weather.json"), {"climate": {"example": 1}})
        self.assertTrue(runner.workspace.privacy_status(root)["review_required"])
        prior = self.path.read_bytes()
        runner.workspace.activate(self.path)
        self.assertEqual(self.path.read_bytes(), prior)
        self.assertEqual(json.loads(prior)["schema_version"], 2)
        with self.assertRaises(runner.CoachError):
            runner.workspace.access(root, write=False, version="0.9.21")
        runner.maintenance.write(
            root / "format.json", dict(format=2, min_read="0.9.23", min_write="0.9.24")
        )
        runner.maintenance.write(
            root / "personal" / "format.json", runner.maintenance.read(root / "format.json")
        )
        with (
            patch.object(runner.g, "ROOT", root / "garmin"),
            patch.object(runner.g, "acquire") as acquire,
            patch.object(runner, "Plan") as read,
        ):
            with self.assertRaises(runner.CoachError):
                runner.main("plan_generate", {})
            read.assert_not_called()
            acquire.assert_not_called()

    def test_diagnostics_validate_deduplicate_and_limit_across_clients(self):
        from concurrent.futures import ThreadPoolExecutor

        record = runner.support.record
        with ThreadPoolExecutor(max_workers=4) as pool:
            called = list(
                pool.map(lambda _: record(self.path, "MEW-PUB-001", "codex", "0.9.23"), range(8))
            )
        self.assertEqual(sum(called), 1)
        self.assertFalse(record(self.path, "MEW-PUB-001", "unknown", "0.9.23"))
        self.assertFalse(record(self.path, "arbitrary text", "codex", "0.9.23"))
        self.assertFalse(record(self.path, "MEW-PUB-001", "codex", "0.9.23\nlocation"))
        self.assertEqual(
            self.call("coach_settings", action="reports")["reports"], ["v0.9.23 | Codex | MEW-PUB-001"]
        )
        self.call("coach_settings", action="change", invitations=False)
        self.assertFalse(record(self.path, "MEW-SYS-001", "worker", "0.9.23"))
        self.call("coach_settings", action="change", diagnostics=False)
        self.assertFalse(record(self.path, "MEW-INS-001", "codex", "0.9.23"))
        self.assertEqual(len(self.call("coach_settings", action="reports")["reports"]), 2)
        self.call("coach_settings", action="change", diagnostics=True)
        for i in range(51):
            self.assertFalse(record(self.path, "MEW-SYS-001", "codex", f"1.0.{i}"))
        file = self.path.parent / "diagnostics.json"
        data = json.loads(file.read_bytes())
        self.assertEqual(len(data["records"]), 50)
        self.assertEqual(data["records"][0]["version"], "1.0.1")
        self.assertTrue(all(set(r) == {"version", "platform", "code"} for r in data["records"]))
        data["records"].append(dict(data["records"][0], location="should not be included"))
        runner.maintenance.write(file, data)
        self.assertNotIn("location", str(self.call("coach_settings", action="reports")))
        self.call("coach_settings", action="clear", confirmed=True)
        self.assertEqual(self.call("coach_settings", action="reports")["reports"], [])
        self.assertNotIn("MEW-", self.path.read_text())

    def test_manual_operations_revalidate_and_keep_preferences(self):
        from pathlib import Path

        self.generate([1], local_only=True)
        before = runner.storage.backup(self.path, 1).read_bytes()
        saved = self.call("runner_data", action="backup")["backup"]
        self.call("coach_settings", action="change", race_weather=False, diagnostics=False)
        self.assertEqual(before, runner.storage.backup(self.path, 1).read_bytes())
        old = self.call("runner_data", action="restore", backup=saved)
        self.generate([2], local_only=True)
        with self.assertRaises(runner.CoachError):
            self.call(
                "runner_data", action="restore", backup=saved, revision=old["revision"], confirmed=True
            )
        current = self.call("runner_data", action="restore", backup=saved)
        self.call(
            "runner_data", action="restore", backup=saved, revision=current["revision"], confirmed=True
        )
        self.plan = runner.Plan(self.path)
        self.assertFalse(self.call("coach_settings")["race_weather"])
        self.assertFalse(self.plan.s["auto"])
        self.assertEqual(len(self.plan.s["sessions"]), 1)
        with self.assertRaises(runner.CoachError):
            self.plan.set_publishing(True)
        self.plan.set_publishing(True, reviewed=True)
        self.plan.s["runs"]["1"] = dict(
            id="1", km=10, latitude=22.123, weather_cell=[2, 3], fit={"private": 42}
        )
        result = self.call("runner_data", action="export", scope="activities")
        self.assertEqual(json.loads(Path(result["file"]).read_bytes()), dict(runs=[dict(id="1", km=10)]))
        info = self.call("runner_data", action="delete", scope="active_training")
        self.assertFalse(self.api.writes)
        self.assertTrue(info["sync_can_reimport"])
        self.call(
            "runner_data",
            action="delete",
            scope="active_training",
            revision=info["revision"],
            confirmed=True,
        )
        cleared = runner.Plan(self.path)
        self.assertEqual(len(cleared.s["sessions"]), 0)
        self.assertFalse(cleared.s["auto"])
        self.assertTrue(runner.runner_data.inspect(cleared)["backups"]["manual"])

    def test_monthly_background_does_not_consume_reminder(self):
        root = self.path.parent
        current = runner.updates.current_version()
        fetch_result = dict(status="available", latest="1.1.0", summary="release")
        with (
            patch.dict(runner.os.environ, MARATHON_COACH_HOST="codex"),
            patch.object(runner.updates, "latest", return_value=fetch_result) as fetch,
        ):
            today = datetime.now().date()
            self.assertIsNone(runner.updates.monthly_notice(self.plan, today, silent=True))
            self.assertTrue(runner.notices.due(root, today, current))
            self.assertEqual(runner.updates.monthly_notice(self.plan, today)["hosts"], ["codex"])
            self.assertIsNone(runner.updates.monthly_notice(self.plan, today))
            fetch.assert_called_once()

    def test_language_and_daily_weather_are_independent(self):
        with patch.object(
            runner.daily, "configure", side_effect=lambda root, enabled, h, m: dict(hour=h, minute=m)
        ):
            initial = self.call("set_daily_sync", initial_setup=True, language="en")
            self.assertTrue(initial["introduce_settings"])
            self.call("coach_settings", action="language", language="zh-Hant")
            self.call("set_daily_sync", enabled=False, hour=0, minute=0)
            self.plan = runner.Plan(self.path)
            self.assertEqual(self.plan.s["daily"]["language"], "zh-Hant")
            self.assertNotIn(
                "introduce_settings", self.call("set_daily_sync", initial_setup=True, language="en")
            )
            self.assertFalse(self.plan.s["daily"]["enabled"])
        for enabled in (True, False):
            for weather in (True, False):
                self.plan.s["daily"]["enabled"] = enabled
                self.call("coach_settings", action="change", race_weather=weather)
                with (
                    patch.object(
                        runner.planning, "races", return_value=[dict(timezone="UTC", start_time="08:00")]
                    ),
                    patch.object(runner.subprocess, "run") as network,
                ):
                    network.return_value.stdout = "[]"
                    due = datetime.fromisoformat("2026-12-28T04:00:00+08:00")
                    runner.prefetch_weather(self.plan, due.replace(hour=3, minute=59))
                    network.assert_not_called()
                    runner.prefetch_weather(self.plan, due)
                    self.assertEqual(network.call_count, int(weather))

    def test_followup_requires_same_briefing(self):
        self.plan.s["daily"] = dict(enabled=True, background_sync=True, hour=0, minute=0, language="en")
        with patch.object(runner.updates, "monthly_notice", return_value=None):
            ready = self.call("morning_briefing")
        self.assertIn("message", self.call("today_advice", seen_delivery="old"))
        self.assertIn("message", self.call("today_advice"))
        self.call("runner_feedback", date=day(0), note="new", scope="constraint")
        change = self.call("today_advice", seen_delivery=ready["delivery_id"])
        self.assertIn("runner_context", change["changes"])
        self.assertNotIn("message", change)

    def test_complete_24_weeks_and_100_101_workouts(self):
        from datetime import date, timedelta

        start = date.today() + timedelta(days=7 - date.today().weekday())
        target = start + timedelta(days=167)
        self.plan.profile(
            dict(
                version=self.plan.s["version"],
                races=[dict(name="Goal race", date=str(target), role="primary", km=42.195)],
            )
        )
        changes = []
        weeks = []
        for i in range(24):
            monday = start + timedelta(weeks=i)
            days = []
            for d in range(7):
                current = monday + timedelta(days=d)
                planned = d not in (1, 4)
                days.append(
                    dict(
                        date=str(current),
                        status="planned" if planned else "rest",
                        reason="Recovery" if not planned else "Build",
                    )
                )
                if planned:
                    changes.append(
                        session("Race" if current == target else "Run", str(current), purpose="Build")
                    )
            weeks.append(dict(start=str(monday), goal="Endurance", days=days))
        for n in (100, 101):
            result = self.call(
                "plan_preview", version=self.plan.s["version"], changes=changes[:n], reason="Block"
            )
            self.assertEqual(len(result["preview"]["changes"]), n)
        result = self.call(
            "plan_generate",
            version=self.plan.s["version"],
            changes=changes,
            weeks=weeks,
            local_only=True,
            reason="Season",
        )
        self.assertEqual((result["weeks"], result["changed_sessions"]), (24, 120))
        self.plan = runner.Plan(self.path)
        self.assertEqual(self.call("runner_week", day=str(target))["sessions"][0]["name"], "Race")
        self.assertEqual(len(self.plan.s["week_plans"]), 24)
        self.assertFalse(self.api.writes)

    def test_known_legacy_pause_requires_ownership(self):
        self.plan.s["daily"] = dict(enabled=False, hour=6, minute=15, language="en")
        self.plan.save()
        with (
            patch("worker.active_owners", return_value={}),
            patch.object(runner.daily, "configure") as launch,
        ):
            runner.daily.resume_legacy(self.path)
            launch.assert_not_called()
        self.assertIn("confirm_background_sync", self.call("setup_status")["pending"])
        with (
            patch("worker.active_owners", return_value={"codex": "owner"}),
            patch.object(runner.daily, "configure") as launch,
        ):
            runner.daily.resume_legacy(self.path)
            runner.daily.resume_legacy(self.path)
            launch.assert_called_once_with(self.path.parent, True, 6, 15)
            self.plan = runner.Plan(self.path)
            self.assertTrue(self.plan.s["daily"]["background_sync"])
            self.assertFalse(self.plan.s["daily"]["enabled"])

    def test_pause_batch_and_reconcile_after_reopening(self):
        result = self.adopt([session("Run", day(i)) for i in range(1, 8)])
        self.assertEqual(result["pending_current"], 2)
        self.plan.set_publishing(False)
        with self.assertRaises(runner.CoachError):
            self.call("publish_pending")
        self.assertEqual(len(self.api.slots), 5)
        self.plan = runner.Plan(self.path)
        self.plan.set_publishing(True)
        self.api.profile_id = 2
        with self.assertRaises(runner.CoachError):
            self.call("publish_pending")
        self.assertEqual(len(self.api.slots), 5)
        self.api.profile_id = 1
        self.call("publish_pending")
        self.assertEqual(len(self.api.slots), 7)

    def test_assessment_preserves_counterexample_without_creating_permanent_limits(self):
        note = self.call("runner_feedback", date=day(0), scope="constraint", note="Work conflict")[
            "feedback"
        ]
        args = dict(version=self.plan.s["version"], decision="maintain", reason="Verify next week")
        with self.assertRaises(runner.CoachError):
            self.call(
                "save_review",
                **args,
                observation=dict(text="Improved", feedback_ids=[note["id"]], outcome="improved"),
            )
        item = self.call(
            "save_review", **args, observation=dict(text="Possible pattern", feedback_ids=[note["id"]])
        )
        current = self.call("training_review", focus="runner_state")
        self.assertFalse(current["observations"][0]["needs_review"])
        self.assertEqual(len(current["ongoing"]), 1)
        self.call("runner_feedback", date=day(0), note="Resolved", resolves=note["id"])
        current = self.call("training_review", focus="runner_state")
        self.assertTrue(current["observations"][0]["needs_review"])
        self.assertEqual(current["ongoing"], [])
        args["version"] = self.plan.s["version"]
        self.call(
            "save_review",
            **args,
            observation=dict(
                text="Work interruption", withdrawn=True, supersedes=item["observation"]["id"]
            ),
        )
        self.assertFalse(self.call("training_review", focus="runner_state")["observations"])
        self.assertEqual(len(self.plan.s["feedback"]), 2)

    def test_report_clear_can_reset_corrupt_file_without_writing_training(self):
        file = self.path.parent / "diagnostics.json"
        file.write_bytes(b"bad")
        before = self.path.read_bytes()
        with self.assertRaises(runner.CoachError):
            self.call("coach_settings", action="clear", confirmed=False)
        self.call("coach_settings", action="change", diagnostics=False)
        self.call("coach_settings", action="clear", confirmed=True)
        self.assertEqual(self.call("coach_settings", action="reports"), {"reports": []})
        self.assertEqual(self.path.read_bytes(), before)

    def test_migration_interruption_and_legacy_restore_clean_location(self):
        self.plan.s["daily"] = dict(enabled=False, hour=5, minute=30)
        self.plan.s["runs"]["6"] = dict(
            id="6", start=day(-3) + "T08:00:00", km=5, weather_cell=[9, 8], latitude=9.123456
        )
        old = json.dumps(self.plan.s).encode()
        self.path.write_bytes(old)
        runner.storage.backup(self.path, 1).write_bytes(old)
        write = runner.maintenance.write

        def fail_once(path, data):
            if path.name == "format.json":
                raise OSError("disk full")
            return write(path, data)

        with patch.object(runner.maintenance, "write", side_effect=fail_once), self.assertRaises(OSError):
            runner.workspace.activate(self.path)
        runner.workspace.activate(self.path)
        self.assertEqual(runner.Plan(self.path).s["runs"]["6"]["km"], 5)
        for path in (self.path, runner.storage.backup(self.path, 1)):
            self.assertNotIn(b"weather_cell", path.read_bytes())
            self.assertNotIn(b"latitude", path.read_bytes())
        self.assertTrue(runner.workspace.prefs(self.path)["confirm_background"])
        self.path.write_bytes(b"damaged")
        runner.storage.restore(self.path, dict(index=1, confirmed=True))
        self.assertFalse(runner.Plan(self.path).s["daily"]["enabled"])
        self.assertNotIn(b"weather_cell", self.path.read_bytes())
        self.assertFalse(self.api.writes)

    def test_empty_history_with_missing_sensors_never_triggers_location_queries(self):
        from test_activity_search import activity

        self.api.activities = [dict(activity(i + 1, -i), temperature=30.0) for i in range(200)]
        with (
            patch.object(runner.weather, "archive", side_effect=AssertionError),
            patch.object(runner.weather, "forecasts", side_effect=AssertionError),
        ):
            self.call("sync_runs")
            self.assertEqual(self.plan.s["query_window"]["start"], day(-364))
            self.assertEqual(len(self.plan.s["runs"]), 200)
            self.call("sync_runs")
            self.call("sync_runs", start=day(-2), end=day(-1))
            self.call("training_review", focus="year")
            for key in ("startLatitude", "startLongitude", "temperature", "weather_cell"):
                self.assertNotIn(key, self.path.read_text())
