from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from test_publication import CalendarCase, runner, day, session
import weather
import planning
import forecast
import maintenance

NOW = datetime(2027, 2, 20, 21, tzinfo=timezone.utc)


class WeatherTest(CalendarCase):
    def setUp(self):
        super().setUp()
        self.race = dict(
            race_id="test",
            date="2027-02-24",
            timezone="Asia/Tokyo",
            name="Fixture",
            km=21.0975,
            role="primary",
            latitude=35.4,
            longitude=139.6,
            expected_minutes=120,
            start_time="07:00",
            weather_region="JP:130000:130010",
        )
        seasons = patch("weather.season", return_value=[(14, 0)] * 15)
        self.addCleanup(seasons.stop)
        self.fetch = seasons.start()

    def test_weather_requests_only_send_rounded_public_race_fields(self):
        from urllib.parse import parse_qs, urlsplit

        race = dict(self.race, latitude=35.421234, longitude=139.65789,
                    name="PRIVATE_FIXTURE", note="PRIVATE_FIXTURE")
        start, end = weather.event(race)
        # Inspect built requests before any network call, including the local US path.
        with patch("forecast.build_opener") as opener:
            send = opener.return_value.open
            send.side_effect = OSError("offline")
            with self.assertRaises(OSError):
                forecast.ensemble(race, start, end, "gfs_seamless")
            with self.assertRaises(OSError):
                forecast.weekly(race, start)
            with self.assertRaises(OSError):
                forecast.local(dict(race, weather_region="US"), start, end, NOW)
            self.assertEqual(send.call_count, 3)
            for attempt in send.call_args_list:
                req = attempt.args[0]
                self.assertIsNone(req.data)
                self.assertNotIn("PRIVATE_FIXTURE", req.full_url + str(req.headers))
            for attempt in send.call_args_list[:2]:
                query = parse_qs(urlsplit(attempt.args[0].full_url).query)
                self.assertEqual(query["latitude"], ["35.42"])
                self.assertEqual(query["longitude"], ["139.66"])
            self.assertEqual(send.call_args.args[0].full_url, forecast.PROVIDERS["US"] + "35.42,139.66")
        weather.climate({}, race, start, NOW.date(), batch=1)
        self.assertEqual(self.fetch.call_args.args[0], [35.42, 139.66])

    def test_days_and_cache(self):
        rows = [
            dict(source="gfs_seamless", kind="ensemble", status="complete", summary={"median": 17}),
            dict(source="ecmwf_ifs025", kind="ensemble", status="complete", summary={"median": 13}),
        ]
        with patch("weather.forecasts", return_value=rows) as provider:
            info = weather.report(self.plan, self.race, NOW, manual=True, include_history=True)
            self.assertEqual(info["days"], 3)
            self.assertEqual(info["between_model_c"], 4)
            self.assertTrue(info["notify"])
            self.assertEqual(info["climate"]["30"]["samples"], 450)
            self.assertEqual(info["climate"]["10"]["samples"], 150)
            self.assertEqual(info["climate"]["5"]["samples"], 75)
            second = weather.report(runner.Plan(self.path), self.race, NOW + timedelta(minutes=4))
            self.assertTrue(second["cached"])
            self.assertEqual(self.fetch.call_count, 30)
            provider.assert_called_once()
            other = dict(self.race, race_id="other", start_time="11:00", role="secondary")
            weather.report(self.plan, other, NOW)
            self.assertEqual(provider.call_count, 2)
            again = weather.report(self.plan, self.race, NOW + timedelta(days=2))
            self.assertEqual(again["days"], 1)
            self.assertEqual(provider.call_count, 3)
            self.assertEqual(
                weather.report(self.plan, self.race, NOW + timedelta(days=4))["status"], "started_or_finished"
            )
            self.assertEqual(provider.call_count, 3)

    def test_disconnected_is_not_a_new_forecast(self):
        with patch("forecast.request", side_effect=TimeoutError):
            info = weather.report(self.plan, self.race, NOW)
            self.assertEqual(info["status"], "forecast_incomplete")
            self.assertIsNone(info["median_c"])
            self.assertEqual(info["local_sources"], 0)
            self.assertFalse(self.api.writes)
            self.assertEqual(info["sources"][0]["status"], "unavailable")
        incomplete = {k: v for k, v in self.race.items() if k != "timezone"}
        self.assertEqual(weather.report(self.plan, incomplete, NOW)["missing"], ["timezone"])

    def test_historical_samples_use_event_hours_only(self):
        start, end = weather.event(self.race)
        before = start - timedelta(hours=1)
        row = dict(
            time=[before.timestamp() + 3600 * i for i in range(4)],
            temperature_2m=[40, 12, 14, 41],
            precipitation=[20, 0, 1, 12],
        )
        self.assertEqual(weather.window(row, start, end), (13, 1))
        row["temperature_2m"][1] = None
        self.assertIsNone(weather.window(row, start, end))

    def test_seasonal_week_and_partial_ensemble(self):
        start, end = weather.event(self.race)
        data = dict(
            time=[start.timestamp()],
            temperature_2m=[12],
            temperature_2m_member01=[14],
            precipitation=[0],
            precipitation_member01=[1],
            wind_direction_10m=[359],
            wind_direction_10m_member01=[2],
        )
        with patch("forecast.request", return_value=dict(hourly=data)):
            result = forecast.ensemble(self.race, start, end, "gfs_seamless")
            self.assertEqual(result["status"], "partial")
            self.assertEqual(result["hours"][0]["wind_sector_deg"], 0)
            self.assertEqual(result["hours"][0]["rain_member_fraction"], 0.5)
        with patch("forecast.weekly", return_value=dict(kind="week_only")) as weekly:
            self.assertEqual(weather.forecasts(self.race, start, end, NOW, 42, 2), [dict(kind="week_only")])
            weekly.assert_called_once()

    def test_host_supplied_sources_deduplicate_models(self):
        bulletin = dict(
            url="https://example.org/weather",
            issued="2026-01-01T00:00:00Z",
            valid_from="2027-02-23T00:00:00Z",
            valid_until="2027-02-25T00:00:00Z",
            family="NOAA GFS",
            summary="Synthetic repost",
        )
        weather.local_evidence(self.plan, self.race, bulletin)
        rows = [dict(source="gfs_seamless", kind="ensemble", status="complete", summary=dict(median=13))]
        with patch("weather.forecasts", return_value=rows):
            info = weather.report(self.plan, self.race, NOW)
            self.assertEqual(info["local_sources"], 0)
        with self.assertRaises(ValueError):
            weather.local_evidence(self.plan, self.race, dict(bulletin, url="file:///not-allowed"))

    def test_event_identity_and_reassessment(self):
        a = {k: v for k, v in self.race.items() if k != "race_id"}
        b = dict(a, role="secondary", date="2027-04-12")
        self.plan.profile(dict(version=0, races=[a, b]))
        first, second = planning.races(self.plan.s)
        self.plan.s["season"] = "Base"
        result = self.plan.profile(dict(version=1, races=[second, dict(first, date="2027-03-03", km=42)]))
        self.assertEqual(result["review"], ["cycle", "workouts"])
        self.assertEqual(result["race_catalog"][1]["race_id"], first["race_id"])
        self.assertEqual(self.plan.s["season"], "Base")
        self.assertFalse(self.api.writes)

    def test_week_and_revision_history(self):
        self.plan.profile(dict(version=0, availability="Weekend"))
        monday = day(7 - datetime.now().weekday())
        self.adopt(
            [session("Long", monday, purpose="Time on feet", placement="Before travel", priority="key")],
            local_only=True,
            week_plan=dict(start=monday, goal="Endurance"),
        )
        (key,) = self.plan.s["sessions"]
        self.adopt(
            [dict(id=key, date=day(15), adjustment="travel", preserved=True, placement="Next week")],
            local_only=True,
        )
        restored = runner.Plan(self.path)
        basis = planning.rationale(restored.s, key)
        self.assertEqual(basis["original"]["placement"], "Before travel")
        self.assertEqual(basis["current"]["placement"], "Next week")
        self.assertEqual(restored.context(monday)["week_plan"]["current"]["goal"], "Endurance")
        self.assertNotIn("revisions", basis)
        self.assertNotIn("revisions", restored.context(monday)["week_plan"])
        history = self.call("runner_week", history=True, start=monday)
        self.assertEqual(len(history["history"]), 2)
        self.assertEqual(history["intent_history"][key][-1]["intent"]["placement"], "Next week")
        self.assertEqual(history["week_history"][monday][0]["goal"], "Endurance")
        self.assertNotIn("week", history)
        self.assertFalse(self.api.writes)

    def test_year_import_and_refresh_never_store_activity_locations_or_weather(self):
        self.api.activities = [
            dict(activityId=i, activityType=dict(typeKey=kind), distance=5000, duration=1800,
                 startLatitude=35.123456, startLongitude=139.123456, temperature=17,
                 startTimeLocal=day(-i)+"T08:00:00", startTimeGMT=day(-i)+"T00:00:00")
            for i, kind in enumerate(["running", "indoor_track_running", "track_running", "trail_running"]*50)
        ]
        with patch("forecast.request") as external, patch.object(self.api, "get_activity", create=True) as detail:
            self.call("sync_runs")
            self.assertEqual(len(self.plan.s["runs"]), 200)
            self.call("sync_runs")
            self.call("sync_runs", start=day(-60), end=day(-30))
            external.assert_not_called()
            detail.assert_not_called()
        for k, expected in enumerate(("road", "indoor", "track", "trail")):
            self.assertEqual(self.plan.s["runs"][str(k)]["setting"], expected)
            self.assertEqual(self.plan.s["runs"][str(k)]["utc_offset_min"], 480)
        for file in self.path.parent.glob("runner*.json"):
            for key in ("weather_cell", "35.123456", "139.123456", "temperature", "startLongitude"):
                self.assertNotIn(key, file.read_text())
        self.assertFalse(weather.cache(self.plan).exists())

    def test_disabled_activity_weather_cannot_read_runs_or_call_providers(self):
        with patch.object(runner, "connect") as garmin, patch("forecast.request") as external:
            for name in ("activity_conditions", "weather_adaptation"):
                with self.assertRaisesRegex(ValueError, "未知操作"):
                    self.call(name, activity_ids=["9"])
            garmin.assert_not_called()
            external.assert_not_called()
        self.assertFalse(weather.cache(self.plan).exists())

    def test_morning_outage_leaves_base_briefing(self):
        self.plan.s["races"] = [self.race]
        self.plan.s["daily"] = dict(enabled=True, hour=0, minute=0)
        with (
            patch("weather.briefing", side_effect=TimeoutError),
            patch("updates.latest", return_value=dict(status="unavailable")),
        ):
            result = runner.daily.morning(self.plan, NOW, runner.connect)
        self.assertIn("schedule", result["message"])
        self.assertEqual(result["message"]["weather_status"], "unavailable")
        self.assertFalse(self.api.writes)
        self.assertEqual(maintenance.read(self.path.parent / "updates.json")["attempts"], 1)

    def test_bulletin_is_bound_to_race_location(self):
        notice = dict(
            url="https://example.org/weather",
            issued="2026-01-01T00:00:00Z",
            valid_from="2027-02-23T00:00:00Z",
            valid_until="2027-02-25T00:00:00Z",
            family="town",
            summary="Synthetic alert",
            official_warning=True,
        )
        weather.local_evidence(self.plan, self.race, notice)
        with patch("weather.forecasts", side_effect=lambda *args: []):
            self.assertTrue(weather.report(self.plan, self.race, NOW)["official_warning"])
            self.assertFalse(weather.report(self.plan, dict(self.race, latitude=40), NOW)["official_warning"])
        with self.assertRaises(ValueError):
            weather.local_evidence(self.plan, self.race, dict(notice, valid_from=notice["valid_until"]))

    def test_offline_result_does_not_poison_entire_slot(self):
        with patch("weather.forecasts", side_effect=lambda *args: [dict(status="unavailable")]) as get:
            weather.report(self.plan, self.race, NOW)
            weather.report(self.plan, self.race, NOW + timedelta(minutes=5))
            self.assertEqual(get.call_count, 1)
            weather.report(self.plan, self.race, NOW + timedelta(hours=2))
            self.assertEqual(get.call_count, 2)

    def test_timeout_keeps_the_training_lock_free(self):
        self.plan.s.update(races=[self.race], daily=dict(enabled=True, hour=0, minute=0))
        self.plan.save()
        from subprocess import TimeoutExpired

        with patch("runner.subprocess.run", side_effect=TimeoutExpired("weather", 10)) as task:
            result = runner.prefetch_weather(self.plan, NOW)
            self.assertIsNone(result)
            self.assertLessEqual(task.call_args.kwargs["timeout"], 10)
        with (
            patch("updates.latest", return_value=dict(status="unavailable")),
            patch("weather.briefing") as fallback,
        ):
            result = runner.daily.morning(self.plan, NOW, lambda _: self.api, weather_rows=result)
            fallback.assert_not_called()
            self.assertEqual(result["message"]["weather_status"], "unavailable")
            self.assertIn("schedule", result["message"])

    def test_invalid_model_count_does_not_fetch(self):
        with self.assertRaises(ValueError):
            weather.report(self.plan, self.race, NOW, models=0)
        self.fetch.assert_not_called()

    def test_background_weather_uses_saved_race_details(self):
        from unittest.mock import Mock

        self.plan.profile(dict(version=0, races=[{k: v for k, v in self.race.items() if k != "race_id"}]))
        self.plan.s["daily"] = dict(enabled=True, hour=0, minute=0)
        with patch("runner.subprocess.run", return_value=Mock(stdout="[]")) as task:
            runner.prefetch_weather(self.plan, NOW)
            task.assert_called_once()

    def test_strategy_is_versioned_and_does_not_edit_goal_or_calendar(self):
        self.plan.s["races"] = [dict(self.race, goal="Complete")]
        self.plan.save()
        before = self.path.read_bytes()
        with patch("weather.forecasts", return_value=[]):
            result = weather.report(self.plan, self.plan.s["races"][0], NOW)
            choice = dict(checked=result["checked"], advice="Review clothing", reason="Uncertain rain")
            for _ in range(2):
                weather.race_weather(self.plan, dict(race_id="test", strategy=choice))
            cached = weather.report(self.plan, self.plan.s["races"][0], NOW)
            self.assertEqual(len(cached["strategy_history"]), 1)
            self.assertEqual(cached["strategy_history"][0]["goal"], "Complete")
            self.assertNotIn("personal_comparison", cached)
            with self.assertRaises(ValueError):
                weather.race_weather(self.plan, dict(strategy=dict(choice, checked="stale")))
        self.assertEqual(before, self.path.read_bytes())
        self.assertFalse(self.api.writes)

    def test_multi_race_cache_follows_each_event(self):
        other = dict(
            self.race,
            race_id="second",
            role="secondary",
            latitude=40.7,
            longitude=-74,
            timezone="America/New_York",
            weather_region="US",
            date="2027-02-23",
        )
        self.plan.s["races"] = [other, self.race]
        with patch("weather.forecasts", return_value=[]) as network:
            first = weather.briefing(self.plan, NOW)
            self.assertEqual([r["race_id"] for r in first], ["test", "second"])
            self.plan.s["races"][0] = dict(other, start_time="10:00")
            second = weather.briefing(self.plan, NOW)
            self.assertTrue(second[0]["cached"])
            self.assertEqual(network.call_count, 3)
            self.plan.s["races"] = [self.race]
            self.assertEqual(len(weather.briefing(self.plan, NOW)), 1)
            self.assertEqual(weather.briefing(self.plan, NOW + timedelta(days=4)), [])

    def test_local_provider_stale_timestamp_is_not_current(self):
        race = dict(self.race, weather_region="HK", timezone="Asia/Hong_Kong")
        start, end = weather.event(race)
        old = dict(
            updateTime="2027-02-12T09:00:00+08:00",
            weatherForecast=[
                dict(forecastDate="20270224", forecastMintemp=dict(value=18), forecastMaxtemp=dict(value=24))
            ],
        )
        with patch("forecast.request", return_value=old):
            with self.assertRaises(ValueError):
                forecast.local(race, start, end, NOW)
            old["updateTime"] = NOW.isoformat()
            self.assertEqual(forecast.local(race, start, end, NOW)["status"], "available")

    def test_missed_slot_skips_obsolete_milestones(self):
        with patch("weather.forecasts", return_value=[]) as network:
            for days in (48, 41, 27, 19, 13, 8, 6, 4, 3, 2, 1, 0):
                start, _ = weather.event(self.race)
                current = start - timedelta(days=days, hours=1)
                row = weather.report(self.plan, self.race, current)
                self.assertEqual(
                    row["slot"],
                    {
                        48: "climate",
                        41: "42",
                        27: "28",
                        19: "21",
                        13: "14",
                        8: "10",
                        6: "7",
                        4: "5",
                        0: "0-final",
                    }.get(days, str(days)),
                )
            self.assertEqual(network.call_count, 12)

    def test_urgent_forecast_does_not_wait_for_archive(self):
        self.plan.s["races"] = [self.race]
        with patch("weather.forecasts", return_value=[dict(source="test", status="complete")]):
            immediate = weather.briefing(self.plan, NOW)
            self.fetch.assert_not_called()
            self.assertEqual(immediate[0]["status"], "available")
            history = weather.report(self.plan, self.race, NOW, manual=True, include_history=True)
            self.assertEqual(history["climate"]["30"]["samples"], 450)

    def test_one_late_provider_cannot_hide_a_completed_race(self):
        self.plan.s["races"] = [self.race]
        with patch("weather.forecasts", return_value=[dict(source="test", status="complete")]):
            weather.report(self.plan, self.race, NOW)
        self.assertEqual(weather.recent_briefing(self.plan, NOW)[0]["race_id"], "test")
        self.assertIsNone(weather.recent_briefing(self.plan, NOW + timedelta(days=4)))
        self.plan.s["races"][0]["latitude"] = 20
        self.assertIsNone(weather.recent_briefing(self.plan, NOW))
