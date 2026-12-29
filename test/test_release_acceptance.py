"""End-to-end state transitions using synthetic runners and no live schedules."""

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch, Mock

from test_publication import CalendarCase, runner, session, day
import daily
import maintenance as m
import planning
import weather
import worker
from calendar_review import calendar_context

RACE = dict(
    name="City race",
    role="primary",
    date="2028-03-12",
    km=10,
    latitude=40.71,
    longitude=-74.0,
    timezone="America/New_York",
    start_time="07:00",
    expected_minutes=90,
    weather_region="US",
)


class CalendarAcceptance(CalendarCase):
    def test_same_name_same_day_races_keep_individual_ids_and_locations(self):
        peer = dict(RACE, role="secondary", latitude=41.3)
        first = self.plan.profile(dict(version=0, races=[RACE, peer]))["race_catalog"]
        self.assertEqual(first, self.plan.s["race_book"])
        self.assertNotEqual(first[0]["race_id"], first[1]["race_id"])
        self.plan.profile(dict(version=self.plan.s["version"], races=first[::-1]))
        reread = runner.Plan(self.path)
        self.assertEqual(planning.races(reread.s), first[::-1])
        self.assertFalse(self.api.writes)

    def test_dst_gap_and_ambiguous_start_require_clarification(self):
        for when, at in [("2028-03-12", "02:30"), ("2028-11-05", "01:30")]:
            with self.subTest(when=when), self.assertRaises(ValueError):
                planning.validate_race(dict(RACE, date=when, start_time=at))

    def test_both_valid_fall_starts_are_distinct(self):
        race = dict(RACE, date="2028-11-05", start_time="01:30", race_id="fall")
        first = dict(race, start_fold=0)
        second = dict(race, start_fold=1)
        self.assertNotEqual(weather.event_identity(first), weather.event_identity(second))
        start1, _ = weather.event(first)
        start2, _ = weather.event(second)
        self.assertEqual(start2.timestamp() - start1.timestamp(), 3600)
        self.plan.profile(dict(version=0, races=[{k: v for k, v in second.items() if k != "race_id"}]))
        self.assertEqual(planning.races(self.plan.s)[0]["start_fold"], 1)
        with patch("weather.forecasts", return_value=[]):
            during = datetime.fromtimestamp(start1.timestamp() + 1200, timezone.utc)
            self.assertEqual(weather.report(self.plan, first, during)["status"], "started_or_finished")
            self.assertTrue(weather.report(self.plan, second, during)["race_morning"])

    def test_dst_transition_and_no_reminder_after_the_gun(self):
        race = dict(RACE, race_id="a", start_time="01:30")
        start, end = weather.event(race)
        self.assertEqual((start.hour, end.hour), (1, 4))
        self.assertEqual(end.timestamp() - start.timestamp(), 5400)
        with patch("weather.forecasts", return_value=[]):
            row = weather.report(self.plan, race, start.astimezone(timezone.utc) - timedelta(minutes=30))
            self.assertTrue(row["race_morning"])
            self.assertEqual(weather.report(self.plan, race, end)["status"], "started_or_finished")

    def test_morning_no_duplicate_after_recovery_and_triple_outage(self):
        self.plan.profile(dict(version=0, availability="Friday", races=[RACE]))
        self.plan.s["daily"] = dict(enabled=True, hour=4, minute=0, language="en")
        self.adopt([session("Easy", day(3), purpose="Base")], local_only=True)
        now = datetime.now().astimezone().replace(hour=9)
        offline = Mock(side_effect=TimeoutError("synthetic offline"))
        with (
            patch("weather.briefing", side_effect=TimeoutError),
            patch("updates.latest", return_value=dict(status="unavailable")),
        ):
            report = daily.morning(self.plan, now, offline, for_chat=True)
        self.assertEqual(report["message"]["reply_language"], "en")
        self.assertEqual(report["message"]["weather_status"], "unavailable")
        self.assertEqual(report["sync"], "failed")
        self.assertEqual(report["status"], "ready")
        self.assertNotIn("release", report["message"])
        key = next(iter(self.plan.s["sessions"]))
        self.adopt([dict(id=key, date=day(4))], local_only=True)
        self.assertEqual(self.plan.context(day(4))["week"][day(4)][0]["id"], key)
        reopened = runner.Plan(self.path)
        connected = Mock(return_value=self.api)
        self.assertEqual(daily.morning(reopened, now, connected, for_chat=True)["status"], "delivery_pending")
        daily.confirm_delivery(reopened, str(now.date()), report["delivery_id"], "host_receipt")
        self.assertEqual(daily.morning(reopened, now, connected, for_chat=True)["status"], "already_reported")
        connected.assert_not_called()
        self.assertFalse(self.api.writes)

    def test_week_review_keeps_rationale_and_unknown_coverage(self):
        monday = date.today() + timedelta(days=7 - date.today().weekday())
        self.plan.profile(dict(version=0, availability="Monday"))
        self.adopt(
            [
                session(
                    "Steady",
                    str(monday),
                    purpose="Endurance",
                    priority="key",
                    placement="After rest",
                    flexibility="Shorten if fatigued",
                )
            ],
            local_only=True,
            week_plan=dict(
                start=str(monday),
                goal="Build",
                phase="Base",
                links="Prepare next week",
                load="Moderate",
                days=[dict(date=str(monday + timedelta(days=1)), status="rest", reason="Recovery")],
            ),
        )
        key = next(iter(self.plan.s["sessions"]))
        self.adopt(
            [
                dict(
                    id=key,
                    date=str(monday + timedelta(days=7)),
                    adjustment="Travel",
                    preserved=True,
                    placement="After travel",
                )
            ],
            local_only=True,
        )
        week = calendar_context(self.plan.s, monday + timedelta(days=7))["previous_calendar_week"]
        self.assertEqual(week["objectives"]["current"]["phase"], "Base")
        self.assertEqual(week["key_sessions"][0]["id"], key)
        basis = week["plan_history"][0]["rationale"]
        self.assertEqual(basis["original"]["flexibility"], "Shorten if fatigued")
        self.assertEqual(basis["current"]["placement"], "After travel")
        self.assertIsNone(week["recorded_km"])
        self.assertFalse(self.api.writes)

    def test_schema_report_uses_current_runner_and_not_installer_intent(self):
        self.plan.save()
        self.assertEqual(m.report(self.path.parent)["data_format"], 1)
        state = m.read(self.path)
        state.pop("schema_version")
        m.write(self.path, state)
        m.write(self.path.parent / "migration.json", dict(schema=1))
        self.assertEqual(m.report(self.path.parent)["data_format"], "legacy")
        self.assertNotIn("schema_version", m.read(self.path))

    def test_missing_install_does_not_confirm_from_stale_process(self):
        with patch.object(m, "support", return_value=self.path.parent):
            root = self.path.parent / "personal"
            m.record(root, "claude", installed="0.9.22", method="zip", status="restart_required")
            m.write(
                root / "migration.json",
                dict(hosts=dict(claude=dict(target="0.9.22", status="restart_required"))),
            )
            m.launched(self.path.parent / "stale", "claude", "0.9.22")
            self.assertNotEqual(m.report(root)["hosts"]["claude"]["status"], "active")
            self.assertEqual(m.report(root)["upgrades"]["claude"]["status"], "restart_required")

    def test_shared_worker_survives_removing_one_host_and_upgrade(self):
        import os
        from zipfile import ZipFile

        base = Path(__file__).resolve().parents[1]
        folder = self.path.parent / "daily-worker"
        version = m.read(base / "manifest.json")["version"]
        with ZipFile(base / "dist" / f"coach-mew-desktop-v{version}.zip") as z:
            z.extractall(self.path.parent / "copy")
            z.extractall(self.path.parent / "other")
        claude = self.path.parent / "other/plugins/coach-mew/server"
        other = self.path.parent / "copy/plugins/coach-mew/server"
        with patch.dict(os.environ, MARATHON_COACH_HOST="antigravity"):
            worker.install_worker(folder, other)
        with patch.dict(os.environ, MARATHON_COACH_HOST="claude"):
            worker.install_worker(folder, claude)
        self.assertEqual(set(worker.active_owners(folder)), {"antigravity", "claude"})
        self.assertTrue(worker.remove_script_owner(folder, str(claude)))
        self.assertEqual(set(worker.active_owners(folder)), {"antigravity"})
        self.assertTrue((folder / "runner.py").resolve().is_file())
        self.assertEqual(len(list(folder.glob("*/runner.py"))), 1)

    def test_public_entry_claims_notice_once_and_respects_later(self):
        import os
        from concurrent.futures import ThreadPoolExecutor

        root = self.path.parent
        with (
            patch.object(runner.g, "ROOT", root / "garmin"),
            patch.object(runner.g, "LOCK", root / "garmin/operation.lock"),
            patch.dict(os.environ, MARATHON_COACH_HOST="codex"),
            patch.object(
                runner.updates,
                "latest",
                return_value=dict(status="available", latest="9.0.0", summary="test"),
            ) as download,
        ):

            def check(_):
                return runner.main("check_coach_update", {"automatic": True})["status"]

            with ThreadPoolExecutor(3) as pool:
                replies = list(pool.map(check, range(3)))
            self.assertEqual(replies.count("notice"), 1)
            self.assertFalse(runner.main("setup_status", {})["update_due"])
            runner.main("update_preference", dict(version="9.0.0", action="later"))
            self.assertTrue(runner.main("setup_status", {})["update_due"])
            self.assertEqual([check(0), check(0)], ["notice", "quiet"])
            self.assertEqual(download.call_count, 1)
            self.assertFalse((root / "personal/runner.json").exists())

    def test_independent_delayed_platform_choices(self):
        import notices
        import os
        from unittest.mock import patch

        root = self.path.parent
        m.record(root, "codex", installed="0.9.21")
        m.record(root, "antigravity", installed="0.9.21")
        get = Mock(return_value=dict(status="available", latest="0.9.22"))
        with patch.dict(os.environ, MARATHON_COACH_HOST="codex"):
            today = date(2027, 2, 3)
            self.assertEqual(len(notices.automatic(self.plan, today, get, "0.9.21")["hosts"]), 2)
            for platform, action in [("codex", "later"), ("antigravity", "skip")]:
                notices.respond(self.plan, dict(version="0.9.22", hosts=[platform], action=action), "0.9.21")
            self.assertEqual(notices.automatic(self.plan, today, get, "0.9.21")["hosts"], ["codex"])
            self.assertIsNone(notices.automatic(self.plan, today, get, "0.9.21"))
            self.assertIsNone(notices.automatic(self.plan, date(2027, 3, 1), get, "0.9.21"))
            self.assertEqual(get.call_count, 2)

    def test_legacy_run_locations_do_not_feed_race_strategy_even_after_corrections(self):
        run = dict(id="a", weather_cell=[35,130], utc_offset_min=480, seconds=1800)
        self.plan.s["runs"]["a"] = run
        m.write(weather.cache(self.plan), dict(runs={"a": dict(cell=[35,130], temperature_c=28)}))
        race = dict(RACE, race_id="main")
        self.plan.s["races"] = [race]
        now = datetime(2028, 3, 10, tzinfo=timezone.utc)
        with patch("weather.forecasts", return_value=[]), patch("weather.archive") as archive:
            for offset, seconds in [(480,1800),(420,5400)]:
                run.update(utc_offset_min=offset, seconds=seconds)
                report=weather.report(self.plan, race, now)
                self.assertNotIn("personal_comparison", report)
                self.assertNotIn("weather_cell", str(report))
                self.assertIn("strategy_history",report)
            archive.assert_not_called()

    def test_detached_worker_does_not_invent_claude(self):
        import notices, os

        root = self.path.parent
        m.record(root, "antigravity", installed="0.9.22")
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MARATHON_COACH_HOST", None)
            self.assertEqual(notices.older(root, "0.9.23", "0.9.22"), ["antigravity"])

    def test_approved_update_skips_unselected_host_and_pauses_on_first_failure(self):
        import os, hashlib
        from unittest.mock import Mock
        import upgrade

        base = Path(__file__).resolve().parents[1]
        version = m.read(base / "manifest.json")["version"]
        archive = base / f"dist/coach-mew-desktop-v{version}.zip"
        data = archive.read_bytes()
        release = dict(
            status="available",
            latest=version,
            asset=archive.name,
            url="https://example.org/fixture",
            size=len(data),
            digest="sha256:" + hashlib.sha256(data).hexdigest(),
            repository="zitotw/Run-with-Mew",
        )
        with (
            patch.dict(os.environ, HOME=str(self.path.parent), MARATHON_COACH_NODE="/fixture/node"),
            patch.object(upgrade, "previous", return_value=self.path.parent),
            patch.object(upgrade, "identify", return_value="0.9.21"),
            patch.object(runner.updates, "latest", return_value=release),
            patch.object(runner.updates, "download", return_value=data),
            patch.object(
                runner.updates.subprocess,
                "run",
                side_effect=[Mock(returncode=0), Mock(returncode=1, stderr=b"synthetic failure")],
            ) as calls,
        ):
            result = runner.updates.apply(version, hosts=["antigravity", "claude", "codex"])
            self.assertEqual(result["status"], "partial")
            self.assertEqual(result["restart_required"], ["antigravity"])
            self.assertEqual(result["failed"], "claude")
            self.assertEqual([call.args[0][-1] for call in calls.call_args_list], ["antigravity", "claude"])
            self.assertFalse(self.api.writes)

            folder = self.path.parent / "Library/Application Support/MarathonCoach/updates"
            saved = list(folder.glob("verified-*.zip"))
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0].read_bytes(), data)
            with (
                patch.object(
                    runner.updates, "download", side_effect=AssertionError("unexpected second download")
                ),
                patch.object(runner.updates.subprocess, "run", return_value=Mock(returncode=0)),
            ):
                retry = runner.updates.apply(version, hosts=["claude", "codex"])
                self.assertEqual(retry["status"], "restart_required")
            self.assertTrue(saved[0].exists())
            saved[0].write_bytes(b"X" + data[1:])
            with (
                patch.object(runner.updates, "download", return_value=data) as reload_zip,
                patch.object(runner.updates.subprocess, "run", return_value=Mock(returncode=0)),
            ):
                runner.updates.apply(version, hosts=["claude"])
                reload_zip.assert_called_once()
                self.assertEqual(saved[0].read_bytes(), data)
            for host in ("claude", "codex"):
                m.confirm_download(folder.parent / "personal", host, version, release["digest"])
                self.assertTrue(saved[0].exists())
            m.confirm_download(folder.parent / "personal", "antigravity", version, release["digest"])
            self.assertFalse(saved[0].exists())

    def test_missing_or_changed_pairs_after_switch_keeps_two_states(self):
        # A different process could have changed a match, so an automatic overwrite is unsafe.
        import upgrade, os

        with (
            patch.dict(os.environ, HOME=str(self.path.parent)),
            patch.multiple(
                upgrade,
                PERSONAL=self.path.parent,
                RUNNER=self.path,
                BACKUPS=self.path.parent / "backups",
                WORKER=self.path.parent / "daily-worker",
                ROOT=self.path.parent,
                JOB=self.path.parent / "no.plist",
                JOURNAL=self.path.parent / "migration.json",
                HOST_DIRS={"antigravity": self.path.parent / "missing"},
            ),
        ):
            self.plan.s["matches"] = {"workout": ["a"]}
            self.plan.save()
            baseline = self.path.read_bytes()
            info = upgrade.snapshot("antigravity", None)
            upgrade.mark(info, "switching")
            self.plan.s["matches"] = {}
            self.plan.save()
            after = self.path.read_bytes()
            with self.assertRaisesRegex(ValueError, "Repair required"):
                upgrade.recover(info, Mock())
            original = self.path.parent / "backups" / info["backup"]
            self.assertEqual((original / "runner.json").read_bytes(), baseline)
            self.assertEqual(self.path.read_bytes(), after)
            self.assertEqual(next(original.glob("conflict-*.json")).read_bytes(), after)
            with self.assertRaisesRegex(ValueError, "paused"):
                m.require_writable(self.path.parent)
