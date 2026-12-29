"""Check a single calendar across planning, history, briefings and local exports."""
from datetime import date, timedelta
import json
from pathlib import Path

from test_publication import RunnerCase, runner, session


def by_date(week):
    return {row["date"]: row for row in week["current"]["days"]}


class PlanDates(RunnerCase):
    def setUp(self):
        super().setUp()
        self.monday = date.today() + timedelta(days=7 - date.today().weekday())
        self.start, self.thu, self.fri, self.next = map(self.when, (0, 3, 4, 7))

    def when(self, offset):
        return str(self.monday + timedelta(days=offset))

    def generate(self, changes, reason="Build", **args):
        return self.call("plan_generate", version=self.plan.s["version"],
                         changes=changes, reason=reason, local_only=True, **args)

    def week(self, start):
        return self.call("runner_week", start=start)["week_plan"]

    def seed(self):
        self.plan.s["method"] = dict(mode="primary", source="Runner notes", rules="Easy days")
        self.plan.s["race_book"][0].update(latitude=22.44, longitude=112.33)
        result = self.generate(
            [session("Easy", self.thu, purpose="Base", placement="Thursday fits")],
            season="First marathon",
            weeks=[
                dict(start=self.start, goal="Endurance", phase="Base", load="Light", number=8,
                     reason="Recover between efforts", days=[
                         dict(date=self.thu, status="planned", reason="After rest"),
                         dict(date=self.fri, status="rest", reason="Friday off"),
                         dict(date=self.when(5), status="unavailable", reason="Travel")]),
                dict(start=self.next, goal="Taper", phase="Late", number=9,
                     days=[dict(date=self.next, status="open", reason="Check later")]),
            ],
        )
        self.plan = runner.Plan(self.path)
        return next(iter(result["changes"]))

    def test_day_inherits_once_including_rest_without_other_days_or_coordinates(self):
        self.seed()
        before = self.path.read_bytes()
        day = self.call("runner_week", day=self.fri)
        self.assertEqual(day["sessions"], [])
        self.assertEqual(day["season"], "First marathon")
        self.assertEqual(day["primary_race"]["name"], "Goal")
        self.assertEqual(day["method"]["rules"], "Easy days")
        current = day["week_plan"]["current"]
        self.assertEqual([current[k] for k in ("number", "phase", "load", "goal", "reason")],
                         [8, "Base", "Light", "Endurance", "Recover between efforts"])
        self.assertEqual(current["days"], [dict(date=self.fri, status="rest", reason="Friday off")])
        for value in ("Travel", "latitude", "longitude", self.thu):
            self.assertNotIn(value, json.dumps(day))
        self.assertEqual(before, self.path.read_bytes())
        self.assertNotIn("planned", json.dumps(self.plan.s["week_plans"]))
        self.assertNotIn("goal", next(iter(self.plan.s["sessions"].values())))

    def test_move_updates_calendar_briefing_review_and_export_but_not_snapshot(self):
        key = self.seed()
        def report():
            return runner.daily.briefing_facts(self.plan, self.monday, dict(activity_sync="ok"))
        earlier = report()
        self.generate([dict(id=key, date=self.fri)], "Schedule conflict")
        self.plan = runner.Plan(self.path)
        view = by_date(self.week(self.start))
        self.assertEqual(view[self.thu]["status"], "open")
        self.assertEqual(view[self.fri]["status"], "planned")
        self.assertEqual(view[self.thu]["reason"], "Schedule conflict")
        self.assertEqual(view[self.fri]["reason"], "Schedule conflict")
        self.assertEqual(view[self.when(5)]["status"], "unavailable")
        self.assertEqual(by_date(earlier["week_plan"])[self.thu]["status"], "planned")
        current = report()
        self.assertEqual(by_date(current["week_plan"]), view)
        self.assertEqual(current["schedule"][4]["session"]["id"], key)
        self.assertEqual(runner.daily.briefing_plan(current, self.thu), {"status": "open"})
        review = runner.daily.calendar_context(self.plan.s, self.monday + timedelta(days=7))
        self.assertEqual(by_date(review["previous_calendar_week"]["objectives"]), view)
        result = self.call("runner_data", action="export", scope="training")
        data = json.loads(Path(result["file"]).read_text())
        self.assertEqual(by_date(dict(current=data["weeks"][self.start])), view)
        history = self.call("runner_week", start=self.start, history=True)
        self.assertEqual(history["week_history"][self.start][0]["days"][0]["status"], "planned")
        self.assertEqual(history["history"][0]["changes"][key]["date"], self.thu)
        self.assertFalse(self.api.writes)

    def test_saved_draft_cross_week_then_cancel_and_restore(self):
        key = self.seed()
        backup = self.call("runner_data", action="backup")["backup"]
        draft = self.call("plan_preview", save_draft=True, local_only=True, version=self.plan.s["version"],
                          changes=[dict(id=key, date=self.next)], reason="Next week")["preview"]
        self.assertEqual(by_date(self.week(self.start))[self.thu]["status"], "planned")
        self.call("plan_accept", draft_key=draft["key"])
        self.assertEqual(by_date(self.week(self.start))[self.thu]["status"], "open")
        new = self.call("runner_week", day=self.next)
        self.assertEqual(new["week_plan"]["current"]["goal"], "Taper")
        self.assertEqual(new["sessions"][0]["id"], key)
        self.assertNotIn("placement", new["sessions"][0]["rationale"]["current"])
        self.assertEqual(by_date(new["week_plan"])[self.next]["status"], "planned")
        rolling = self.call("runner_week", start=self.thu)
        self.assertEqual(rolling["next_week_plan"]["current"]["number"], 9)
        self.generate([dict(id=key, remove=True)], "Cancelled")
        self.assertEqual(by_date(self.week(self.next))[self.next],
                         dict(date=self.next, status="open", reason="Cancelled"))
        args = dict(action="restore", backup=backup)
        revision = self.call("runner_data", **args)["revision"]
        self.call("runner_data", **args, revision=revision, confirmed=True)
        self.plan = runner.Plan(self.path)
        self.assertEqual(by_date(self.week(self.start))[self.thu]["reason"], "After rest")
        self.assertEqual(by_date(self.week(self.next))[self.next]["reason"], "Check later")
        self.assertFalse(self.api.writes)

    def test_metadata_only_update_and_explicit_rest_after_move(self):
        key = self.seed()
        self.generate([], week_plan=dict(start=self.start, goal="Recovery"))
        current = self.week(self.start)
        self.assertEqual(current["current"]["number"], 8)
        self.assertEqual(current["current"]["goal"], "Recovery")
        self.assertEqual(by_date(current)[self.fri]["reason"], "Friday off")
        self.generate([dict(id=key, date=self.fri)], "Move", week_plan=dict(
            start=self.start, goal="Recovery",
            days=[dict(date=self.thu, status="rest", reason="Rest instead")]))
        self.assertEqual(by_date(self.week(self.start))[self.thu]["status"], "rest")
        self.generate([dict(id=key, date=self.next)], "Move again")
        self.assertEqual(by_date(self.week(self.start))[self.fri]["status"], "open")

    def test_legacy_contradictions_are_reconciled_without_rewriting(self):
        self.plan.s["sessions"] = {"s": session("Easy", self.fri, id="s", removed=False)}
        self.plan.s["week_plans"] = {self.start: [dict(start=self.start, goal="Prior", days=[
            dict(date=self.thu, status="planned", reason="Old placement"),
            dict(date=self.fri, status="rest", reason="No training"),
        ])]}
        self.plan.save()
        old = self.path.read_bytes()
        view = by_date(self.week(self.start))
        self.assertEqual(view[self.thu]["status"], "open")
        self.assertEqual(view[self.fri]["status"], "planned")
        self.assertNotIn("reason", view[self.fri])
        self.assertNotIn("reason", view[self.thu])
        self.assertEqual(old, self.path.read_bytes())

    def test_old_draft_cannot_reintroduce_a_phantom_workout(self):
        self.seed()
        draft = self.call("plan_preview", save_draft=True, version=self.plan.s["version"],
                          changes=[], reason="Edit", week_plan=dict(start=self.start, goal="New"))
        saved = self.plan.s["draft"]
        saved["weeks"][self.start]["days"] = [dict(date=self.fri, status="planned")]
        self.plan.save()
        self.plan = runner.Plan(self.path)
        before = self.path.read_bytes()
        with self.assertRaises(runner.CoachError):
            self.call("plan_accept", draft_key=draft["preview"]["key"])
        self.assertEqual(before, self.path.read_bytes())
        self.assertFalse(self.api.writes)

    def test_rest_day_advice_and_late_change_keep_their_own_week(self):
        key = self.seed()
        friday = date.fromisoformat(self.fri)
        prior = runner.daily.decision_facts(self.plan, friday)
        self.assertEqual(prior["adopted_method"]["source"], "Runner notes")
        self.assertEqual(prior["primary_race"]["name"], "Goal")
        self.assertEqual(prior["season"], "First marathon")
        self.assertNotIn("latitude", json.dumps(prior["primary_race"]))
        self.assertEqual(runner.daily.briefing_plan(prior, self.fri), dict(status="rest"))
        self.generate([dict(id=key, date=self.fri)], "Move")
        current = runner.daily.decision_facts(self.plan, friday)
        self.assertEqual(current["schedule"][0]["session"]["id"], key)
        self.assertEqual(list(by_date(current["week_plan"])), [self.fri])
        self.assertEqual(by_date(current["week_plan"])[self.fri]["status"], "planned")
        self.assertEqual(by_date(prior["week_plan"])[self.fri]["status"], "rest")

    def test_new_workout_on_vacated_day_cannot_inherit_cancellation(self):
        key = self.seed()
        self.generate([dict(id=key, remove=True)], "Old cancelled")
        self.generate([session("New", self.thu)], "New placement")
        new = self.call("runner_week", day=self.thu)
        self.assertNotEqual(new["sessions"][0]["id"], key)
        self.assertEqual(by_date(new["week_plan"])[self.thu],
                         dict(date=self.thu, status="planned", reason="New placement"))

    def test_invalid_claims_fail_before_writing(self):
        self.seed()
        before = self.path.read_bytes()
        for attrs in (dict(number=0), dict(days=[dict(date=self.fri, status="planned")]),
                      dict(days=[dict(date=self.thu, status="rest")])):
            with self.subTest(attrs=attrs), self.assertRaises(runner.CoachError):
                self.generate([], week_plan=dict(start=self.start, goal="Wrong", **attrs))
        self.assertEqual(before, self.path.read_bytes())
