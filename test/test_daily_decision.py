"""Use the actual dispatcher with a shared synthetic runner and an isolated calendar."""

from copy import deepcopy
from datetime import datetime, timedelta
import os
from unittest.mock import patch

from test_publication import RunnerCase, runner, day, session


class DailyDecision(RunnerCase):
    def setUp(self):
        super().setUp()
        self.plan.set_preferences(
            daily=dict(enabled=True, background_sync=True, hour=0, minute=0, language="en")
        )
        self.plan.bind(self.api)
        self.adopt([session("Planned workout", day(0))])
        self.api.writes.clear()
        self.hosts("codex", "claude", "antigravity")
        self.host("codex")
        notice = patch.object(runner.updates, "monthly_notice", return_value=None)
        notice.start()
        self.addCleanup(notice.stop)

    def hosts(self, *names):
        runner.maintenance.write(
            self.path.parent / "installations.json", {name: dict(loaded="0.9.23") for name in names}
        )

    def host(self, name):
        env = patch.dict(os.environ, MARATHON_COACH_HOST=name)
        env.start()
        self.addCleanup(env.stop)
        self.plan = runner.Plan(self.path)

    def select(self, name, revision=0):
        self.call("coach_settings", action="planner", confirmed=True, planner=name, revision=revision)

    def review(self, basis, **changes):
        decision = dict(
            basis=basis, action="adjust", recommendation="Shorten to 20 minutes", reason="Recent effort"
        )
        return self.call("save_review", today={**decision, **changes})

    def test_offline_planner_facts_only_then_shared_decision_without_replanning(self):
        self.select("codex")
        self.host("claude")
        self.assertEqual(self.call("morning_briefing")["status"], "not_prepared")
        runner.daily.morning(self.plan, datetime.now().astimezone(), runner.connect, weather_rows=[])
        snapshot = deepcopy(self.plan.s["briefings"][day(0)])
        report = self.call("morning_briefing")
        self.assertEqual(report["coaching"]["next"], "facts_only")
        self.assertEqual(report["coaching"]["status"], "pending")
        self.assertNotIn("basis", report["coaching"])
        self.assertEqual(report["coaching"]["planner"], "codex")
        self.assertEqual(report["message"]["plan"]["name"], "Planned workout")
        with self.assertRaises(runner.CoachError):
            self.review("made_up")
        with self.assertRaises(runner.CoachError):
            self.call(
                "save_review", decision="maintain", reason="old client", version=self.plan.s["version"]
            )
        self.host("codex")
        context = self.call("briefing_history")["coaching"]
        self.assertEqual(context["next"], "decide")
        self.assertIn("today_recovery", context["current"])
        original = deepcopy(self.plan.s)
        result = self.review(context["basis"])
        self.assertEqual(result["status"], "ready")
        self.assertEqual({k: v for k, v in self.plan.s.items() if k != "daily_decision"}, original)
        raw = self.path.read_bytes()
        self.assertEqual(self.review(context["basis"]), result)
        with self.assertRaises(runner.CoachError):
            self.review(context["basis"], action="rest")
        self.assertEqual(self.path.read_bytes(), raw)
        self.host("antigravity")
        with self.assertRaises(runner.CoachError):
            self.call("morning_briefing")
        with self.assertRaisesRegex(runner.CoachError, "codex"):
            self.call("today_advice")
        self.assertEqual(self.call("briefing_history")["coaching"], result)
        self.assertEqual(result["next"], "present")
        self.assertEqual(result["recommendation"], "Shorten to 20 minutes")
        self.assertNotIn("basis", result)
        self.host("claude")
        self.assertEqual(self.call("briefing_history")["coaching"], result)
        self.assertNotIn("coaching", self.call("briefing_history", days=7))
        self.assertEqual(self.plan.s["briefings"][day(0)], snapshot)
        self.assertFalse(self.api.writes)

    def test_stale_feedback_and_handoff_reject_old_or_late_writers(self):
        self.select("codex")
        basis = self.call("morning_briefing")["coaching"]["basis"]
        self.review(basis)
        self.host("claude")
        with self.assertRaisesRegex(runner.CoachError, "codex"):
            self.call("runner_feedback", date=day(0), note="New restriction", scope="constraint")
        self.host("codex")
        self.call("runner_feedback", date=day(0), note="New restriction", scope="constraint")
        self.host("claude")
        view = self.call("briefing_history")["coaching"]
        self.assertEqual((view["status"], view["next"]), ("stale", "facts_only"))
        self.assertNotIn("recommendation", view)
        self.host("codex")
        with self.assertRaises(runner.CoachError):
            self.review(basis)
        fresh = self.call("today_advice")["coaching"]["basis"]
        self.review(fresh)
        self.select("claude", 1)
        with self.assertRaises(runner.CoachError):
            self.review(fresh)
        self.host("claude")
        self.assertEqual(self.call("today_advice")["coaching"]["next"], "decide")
        self.select("codex", 2)
        self.host("codex")
        with self.assertRaises(runner.CoachError):
            self.review(fresh)
        self.assertFalse(self.api.writes)

    def test_new_recovery_activity_and_date_invalidate_without_plan_change(self):
        self.hosts("codex")
        self.api.get_stats = lambda when: dict(restingHeartRate=55)
        basis = self.call("morning_briefing")["coaching"]["basis"]
        self.review(basis)
        version = self.plan.s["version"]
        self.api.get_stats = lambda when: dict(restingHeartRate=64)
        self.assertEqual(self.call("today_advice")["coaching"]["status"], "stale")
        fresh = self.call("briefing_history")["coaching"]
        self.assertEqual(fresh["current"]["today_recovery"]["values"]["resting_hr"], 64)
        self.review(fresh["basis"])
        self.api.activities = [
            dict(activityId=495, startTimeLocal=day(0) + " 01:00:00", duration=1500, distance=4000)
        ]
        self.call("sync_runs")
        view = self.call("briefing_history")["coaching"]
        self.assertEqual(view["status"], "stale")
        self.review(view["basis"])
        self.assertEqual(self.plan.s["version"], version)
        tomorrow = datetime.now().astimezone() + timedelta(days=1)
        future = runner.daily.today_advice(self.plan, tomorrow, runner.connect)["coaching"]
        self.assertEqual(future["status"], "pending")
        self.assertNotIn("recommendation", future)
        self.assertFalse(self.api.writes)

    def test_unselected_worker_and_malformed_decisions(self):
        with self.assertRaisesRegex(runner.CoachError, "Choose one primary"):
            self.call("today_advice")
        runner.daily.morning(self.plan, datetime.now().astimezone(), runner.connect, weather_rows=[])
        view = self.call("briefing_history")["coaching"]
        self.assertEqual(view["status"], "choose_planner")
        self.assertNotIn("basis", view)
        self.select("codex")
        basis = self.call("today_advice")["coaching"]["basis"]
        for bad in (
            dict(action="publish"),
            dict(reason="  "),
            dict(recommendation="a" * 1000),
            dict(platform="claude"),
        ):
            with self.subTest(bad=bad), self.assertRaises(runner.CoachError):
                self.review(basis, **bad)
        with patch.dict(os.environ, MEW_DAILY_WORKER="1"):
            with self.assertRaises(runner.CoachError):
                self.review(basis)
        self.assertNotIn("daily_decision", self.plan.s)
        self.assertFalse(self.api.writes)
