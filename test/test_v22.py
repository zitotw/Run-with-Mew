"""Behaviour shared by the three local hosts. No network or desktop settings."""

from datetime import date, timedelta
from unittest.mock import patch

from test_publication import CalendarCase, runner, session, day

updates = runner.updates


class UpgradeBaseline(CalendarCase):
    def test_update_metadata_does_not_rotate_training_history(self):
        for i in range(4):
            self.call("runner_profile", version=self.plan.s["version"], goal=str(i))
        before = {p.name: p.read_bytes() for p in self.plan.path.parent.glob("runner*.json")}
        with patch.object(
            updates, "latest", return_value=dict(status="available", latest="9.0.0", summary="ok")
        ):
            notice = updates.monthly_notice(self.plan, date(2027, 1, 1))
            self.assertEqual(notice["version"], "9.0.0")
            updates.confirm_notice(self.plan, dict(version="9.0.0", evidence="host_receipt"))
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.plan.path.parent.glob("runner*.json")})

    def test_late_first_use_retries_are_bounded(self):
        with patch.object(updates, "latest", return_value=dict(status="unavailable")) as get:
            for i in range(10):
                for _ in range(2):
                    updates.monthly_notice(self.plan, date(2027, 2, 4) + timedelta(days=i))
            self.assertEqual(get.call_count, 4)

    def test_rename_keeps_season_and_identifier(self):
        target = dict(name="Autumn", km=10, role="primary", date=day(90))
        self.plan.profile(dict(version=self.plan.s["version"], races=[target]))
        self.plan.s["season"] = "Base"
        self.plan.save()
        before = self.plan.context(day(0))["race_catalog"][0]
        self.plan.profile(dict(version=self.plan.s["version"], races=[dict(target, name="Autumn 10K")]))
        self.assertEqual(self.plan.s["season"], "Base")
        self.assertEqual(before["race_id"], self.plan.context(day(0))["race_catalog"][0]["race_id"])

    def test_activity_context(self):
        self.api.activities = [
            dict(
                activityId=12,
                startTimeLocal=day(0) + " 09:00:00",
                startTimeGMT=day(0) + " 01:00:00",
                duration=1800,
                distance=5500,
                activityType={"typeKey": "treadmill_running"},
                startLatitude=24.999123,
                startLongitude=121.56231,
            )
        ]
        self.plan.import_runs(self.api)
        r = self.plan.s["runs"]["12"]
        self.assertEqual(r["setting"], "treadmill")
        self.assertNotIn("24.999123", str(r))
        self.assertEqual(r["utc_offset_min"], 480)

    def test_original_purpose_survives_legacy_move(self):
        self.plan.profile(dict(version=0, availability="Sat"))
        change = session("Easy", day(2), 30, purpose="Endurance", placement="Recovery", priority="key")
        result = runner.generate_plan(
            self.plan,
            dict(
                version=self.plan.s["version"],
                changes=[change],
                reason="Build",
                local_only=True,
                week_plan=dict(
                    start=str(date.today() - timedelta(days=date.today().weekday())),
                    goal="Base",
                    phase="Early",
                    load="Low",
                ),
            ),
        )
        key = next(iter(result["changes"]))
        self.plan.s["sessions"][key]["date"] = day(3)
        self.plan.save()
        row = self.plan.context(day(1))["week"][day(3)][0]["rationale"]
        self.assertEqual(row["original"]["purpose"], "Endurance")
        self.assertTrue(row["needs_review"])
