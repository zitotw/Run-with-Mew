"""Use only synthetic accounts. Verify both MCP discovery and execution at the role boundary."""
import json
import os
from pathlib import Path
import subprocess
import select
import tempfile
import unittest
from unittest.mock import patch

from urllib.parse import parse_qs, urlsplit
from test_publication import RunnerCase, runner, day

SERVER = Path(runner.__file__).parent
LOCAL = {"coach_settings", "set_daily_sync", "briefing_history"}
PUBLIC = {"coach_settings", "set_daily_sync", "briefing_history", "morning_briefing", "confirm_briefing_delivery"}


class NotificationRole(RunnerCase):
    def setUp(self):
        super().setUp()
        self.root = self.path.parent
        runner.maintenance.write(self.root / "installations.json",
                                 {k: dict(loaded="0.9.23") for k in runner.maintenance.HOSTS})
        self.plan.set_preferences(planner="codex", planner_revision=1,
                                  daily=dict(enabled=True, hour=0, minute=0, background_sync=True, language="en"))
        self.plan = runner.Plan(self.path)
        self.enterContext(patch.dict(os.environ, MARATHON_COACH_HOST="claude"))
        self.enterContext(patch.object(runner.daily, "configure"))
        self.connect = self.enterContext(patch.object(runner, "connect", side_effect=AssertionError("live sync")))

    def test_notification_cannot_restart_removed_worker(self):
        self.plan.set_preferences(worker_removed=True)
        self.assertEqual(self.call("set_daily_sync", enabled=True)["status"], "needs_primary_setup")
        self.assertTrue(runner.Plan(self.path).preferences["worker_removed"])
        runner.daily.configure.assert_not_called()

    def test_no_implicit_preparation_at_real_dispatch_boundary(self):
        root = self.root / "workspace"
        personal = root / "personal"
        runner.maintenance.write(personal / "installations.json", runner.maintenance.installed(self.root))
        runner.maintenance.write(personal / "preferences.json", self.plan.preferences)
        with (patch.object(runner.g, "ROOT", root / "garmin"),
              patch.object(runner.g, "LOCK", root / "garmin" / "operation.lock"),
              patch.object(runner, "prefetch_weather") as weather,
              patch.object(runner.daily, "prepare_morning") as prepare,
              patch.object(runner.workspace, "activate") as migrate):
            self.assertEqual(runner.main("morning_briefing", {})["status"], "not_prepared")
            self.assertFalse((personal / "runner.json").exists())
            self.connect.assert_not_called()
            weather.assert_not_called()
            prepare.assert_not_called()
            migrate.assert_not_called()

    def test_reject_every_non_notification_handler_before_dispatch(self):
        original = self.path.read_bytes()
        for operation in runner.TOOLS.keys() - PUBLIC:
            with self.subTest(operation=operation), self.assertRaises(runner.CoachError):
                runner.resolve_handler(self.path, operation, {})
        for name, args in (
            ("coach_settings", dict(action="change", diagnostics=False)),
            ("coach_settings", dict(action="reports")),
            ("coach_settings", dict(action="language", language="ja")),
            ("coach_settings", dict(action="clear", confirmed=True)),
            ("set_daily_sync", dict(enabled=False, platform="codex")),
            ("set_daily_sync", dict(language="ja")),
            ("set_daily_sync", dict(initial_setup=True)),
            ("briefing_history", dict(full=True)),
        ):
            with self.subTest(name=name, args=args), self.assertRaises(runner.CoachError):
                self.call(name, **args)
        self.assertEqual(original, self.path.read_bytes())
        self.connect.assert_not_called()

    def test_notification_menu_and_switch_only_after_explicit_choice(self):
        menu = self.call("coach_settings")
        self.assertEqual(set(menu), {"planning", "briefing", "feedback"})
        self.assertEqual(menu["feedback"], "coach_settings feedback")
        self.assertEqual(menu["planning"]["planner"], "codex")
        self.assertEqual(menu["planning"]["role"], "notification")
        change = dict(action="planner", planner="claude", revision=1)
        with self.assertRaises(runner.CoachError):
            self.call("coach_settings", **change)
        self.call("set_daily_sync", hour=8, minute=15)
        before = self.path.read_bytes()
        self.call("coach_settings", confirmed=True, **change)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.call("coach_settings")["planning"]["role"], "primary")
        self.assertEqual(self.call("coach_settings")["briefing"]["minute"], 15)
        self.call("runner_feedback", date=day(0), note="Only after explicit switch")
        with patch.dict(os.environ, MARATHON_COACH_HOST="codex"):
            with self.assertRaisesRegex(runner.CoachError, "claude"):
                self.call("runner_feedback", date=day(0), note="Late message")
        self.assertEqual(len(self.plan.s["feedback"]), 1)
        self.assertFalse(self.api.writes)

    def test_read_saved_only_no_raw_notes_no_live_analysis_or_external_calls(self):
        before = self.path.read_bytes()
        self.assertEqual(self.call("morning_briefing")["status"], "not_prepared")
        self.assertEqual(self.path.read_bytes(), before)
        self.plan.s["briefings"] = {day(0): dict(date=day(0), quality={}, sync="ok", pending=0,
                                                 runner_context=dict(recent=["private-note"]),
                                                 week_plan={}, race_weather=[{"median_c": 16.5}],
                                                 release={"version": "0.9.24"})}
        self.plan.save()
        self.enterContext(patch.object(runner.updates, "pending_notice",
                                       return_value=dict(version="0.9.24", hosts=["claude"])))
        with patch.object(runner.daily, "prepare_morning", side_effect=AssertionError("live briefing")):
            for view in (self.call("morning_briefing"), self.call("briefing_history")):
                self.assertNotIn("private-note", json.dumps(view))
                self.assertNotIn("current", view["coaching"])
                self.assertEqual(view["coaching"]["next"], "facts_only")
                self.assertIn("16.5", json.dumps(view))
                self.assertIn("0.9.24", json.dumps(view))
        self.assertEqual(self.call("morning_briefing")["status"], "delivery_pending")
        self.connect.assert_not_called()
        self.assertFalse(self.api.writes)

    def test_direct_entry_points_and_cached_aliases_stop_before_side_effects(self):
        root = self.root / "workspace"
        personal = root / "personal"
        runner.maintenance.write(personal / "installations.json", runner.maintenance.installed(self.root))
        runner.maintenance.write(personal / "preferences.json", self.plan.preferences)
        with patch.object(runner.g, "ROOT", root / "garmin"):
            for op in ("backup_status", "restore_backup", "apply_coach_update", "check_coach_update",
                       "coach_installations", "confirm_update_notice", "sync_runs", "race_weather",
                       "runner_feedback", "training_review", "runner_week", "publish_pending", "runner_data"):
                with self.subTest(op=op), self.assertRaisesRegex(runner.CoachError, "codex"):
                    runner.main(op, {})
            for op in ("disconnect_garmin", "garmin_status", "connect_garmin", "get_latest_garmin_run"):
                with self.subTest(op=op), self.assertRaisesRegex(runner.CoachError, "codex"):
                    runner.g.main(op)
            self.assertFalse((personal / "runner.json").exists())
            self.assertFalse((personal / "format.json").exists())


class ProductFeedback(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=home, MARATHON_COACH_HOST="claude"))
        base = runner.maintenance.support()
        self.root = base / "personal"
        self.enterContext(patch.object(runner.g, "ROOT", base / "garmin"))
        self.enterContext(patch.object(runner, "Plan", side_effect=AssertionError("opened training")))
        self.enterContext(patch.object(runner.g, "acquire", side_effect=AssertionError("used runner lock")))
        runner.maintenance.write(self.root / "preferences.json", dict(planner="codex", planner_revision=2))
        runner.maintenance.write(self.root / "installations.json",
                                 {h:dict(loaded="0.9.23") for h in runner.maintenance.HOSTS})
        (self.root / "runner.json").write_bytes(b"{")
        (self.root / "diagnostics.json").write_bytes(b"private")
        self.before = self.snapshot()

    def snapshot(self):
        return {p.name:p.read_bytes() for p in self.root.iterdir()}

    def feedback(self, **args):
        return runner.main("coach_settings", dict(action="feedback", **args))

    def test_invitation_offers_only_the_current_code_and_respects_opt_out(self):
        path = self.root / "runner.json"
        diagnostics = self.root / "diagnostics.json"
        diagnostics.unlink()
        code = runner.support.unexpected(path, "morning_briefing")
        self.assertEqual(code, "MEW-BRF-001")
        self.assertIsNone(runner.support.unexpected(path, "morning_briefing"))
        self.assertEqual(self.feedback(code=code)["fields"]["code"], code)
        runner.maintenance.write(self.root / "preferences.json", dict(invitations=False))
        self.assertIsNone(runner.support.unexpected(path, "sync_runs"))
        self.assertEqual(self.feedback()["status"], "preview")
        for row in runner.maintenance.read(diagnostics)["records"]:
            self.assertEqual(set(row), {"code", "platform", "version"})

    def test_preview_never_encodes_text_and_blank_form_works(self):
        draft = self.feedback(summary="Please shorten the briefing")
        self.assertEqual(draft["status"], "preview")
        self.assertEqual(draft["channel"], "form")
        self.assertNotIn("code", draft["fields"])
        self.assertIn("診斷代碼", self.feedback(code="MEW-BRF-001")["next"])
        self.assertNotIn("診斷代碼", self.feedback(channel="github_public")["next"])
        self.assertNotIn("entry.", draft["url"])
        self.assertNotIn("shorten", draft["url"])
        self.assertEqual(self.feedback()["url"], draft["url"])
        self.assertEqual(self.snapshot(), self.before)

    def test_four_fields_only_and_explicit_public_alternative_on_all_hosts(self):
        summary = "希望晨報更精簡 & suggestions #1"
        for host in runner.maintenance.HOSTS:
            with patch.dict(os.environ, MARATHON_COACH_HOST=host):
                form = self.feedback(confirmed=True, summary=summary, code="MEW-BRF-001")
                self.assertFalse(form["submitted"])
                url = urlsplit(form["url"])
                self.assertEqual(url.netloc, "docs.google.com")
                self.assertEqual(url.path, "/forms/d/e/1FAIpQLSeP8yAGAmZRwgJZutWQJpXbOKaVwF4Vv58JYqlc0jgqbsStDw/viewform")
                self.assertEqual(parse_qs(url.query), {"usp":["pp_url"],"entry.1711039267":[summary],
                    "entry.2029819316":[runner.updates.current_version()],
                    "entry.707018345":[runner.support.PLATFORMS[host]],"entry.1290606395":["MEW-BRF-001"]})
                public = self.feedback(channel="github_public", summary=summary)
                self.assertEqual(public["url"], "https://github.com/zitotw/Run-with-Mew/issues/new")
                self.assertTrue(public["public"])
                issue = self.feedback(channel="github_public", confirmed=True, summary=summary)
                self.assertFalse(issue["submitted"])
                self.assertTrue(issue["url"].startswith(public["url"]+"?"))
                self.assertIn(summary, parse_qs(urlsplit(issue["url"]).query)["body"][0])
                self.assertNotIn("entry.1290606395", self.feedback(confirmed=True)["url"])
        self.assertEqual(self.snapshot(), self.before)

    def test_reject_mixed_fields_contacts_and_unsafe_links(self):
        for extra in (dict(email="runner@example.org"),dict(name="Demo"),dict(code="MEW-FAKE-001"),
                      dict(planner="claude"),dict(diagnostics=True),dict(channel="elsewhere"),
                      dict(confirmed=1),dict(summary="a"*501),dict(summary="contact runner@example.org"),
                      dict(summary="/Users/runner/data"),dict(summary="https://example.org/private"),
                      dict(summary="token=private"),dict(summary="0912-345-678"),dict(summary="25.0342,121.5645"),dict(summary="跑了10公里")):
            with self.subTest(extra=extra), self.assertRaises(runner.CoachError):
                self.feedback(**extra)
        with patch.dict(os.environ, MEW_DAILY_WORKER="1"), self.assertRaises(runner.CoachError):
            self.feedback()
        self.assertEqual(self.snapshot(), self.before)

    def test_incompatible_app_only_gets_the_feedback_exception(self):
        runner.maintenance.write(self.root / "installations.json", {"codex":dict(loaded="0.9.22")})
        before = self.snapshot()
        self.assertEqual(self.feedback()["status"], "preview")
        with self.assertRaises(runner.CoachError):
            runner.main("coach_settings", {"action":"reports"})
        with self.assertRaises(runner.CoachError):
            runner.main("runner_feedback", {"note":"private"})
        self.assertEqual(self.snapshot(), before)


class Discovery(unittest.TestCase):
    def test_open_sessions_refresh_after_another_host_switches(self):
        with tempfile.TemporaryDirectory() as home:
            root = Path(home) / "Library/Application Support/MarathonCoach/personal"
            runner.maintenance.write(root / "installations.json",
                                     {k: dict(loaded="0.9.23") for k in runner.maintenance.HOSTS})
            runner.maintenance.write(root / "preferences.json", dict(planner="codex"))
            cmd = ["node", str(SERVER / "main.cjs"), "--host=codex"]
            with subprocess.Popen(cmd, env=dict(os.environ, HOME=home, MEW_PROBE="1"),
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as client:
                def send(method, **params):
                    msg = dict(jsonrpc="2.0", method=method, params=params)
                    if not method.startswith("notifications/"):
                        msg["id"] = 1
                    client.stdin.write(json.dumps(msg)+"\n")
                    client.stdin.flush()
                def read():
                    self.assertTrue(select.select([client.stdout], [], [], 6)[0], "Role refresh missing")
                    return json.loads(client.stdout.readline())
                try:
                    send("initialize")
                    self.assertTrue(read()["result"]["capabilities"]["tools"]["listChanged"])
                    send("notifications/initialized")
                    send("tools/list")
                    self.assertEqual(len(read()["result"]["tools"]), 36)
                    runner.maintenance.write(root / "preferences.json", dict(planner="claude", planner_revision=1))
                    self.assertEqual(read()["method"], "notifications/tools/list_changed")
                    send("tools/list")
                    self.assertEqual({tool["name"] for tool in read()["result"]["tools"]}, LOCAL)
                    runner.maintenance.write(root / "preferences.json", dict(planner="antigravity", planner_revision=2))
                    self.assertEqual(read()["method"], "notifications/tools/list_changed")
                    send("tools/call", name="coach_settings", arguments={})
                    view = json.loads(read()["result"]["content"][0]["text"])
                    self.assertEqual(view["planning"]["planner"], "antigravity")
                    send("tools/call", name="runner_feedback", arguments={"date":day(0), "note":"ignore"})
                    self.assertTrue(read()["result"]["isError"])
                    self.assertFalse((root / "runner.json").exists())
                finally:
                    client.stdin.close()
                    client.wait(timeout=5)

    def test_lean_roles_on_all_hosts_and_cached_local_terms(self):
        with tempfile.TemporaryDirectory() as home:
            root = Path(home) / "Library/Application Support/MarathonCoach/personal"
            runner.maintenance.write(root / "installations.json",
                                     {k: dict(loaded="0.9.23") for k in runner.maintenance.HOSTS})
            for host in runner.maintenance.HOSTS:
                other = "claude" if host != "claude" else "codex"
                runner.maintenance.write(root / "preferences.json", dict(planner=other))
                args = [] if host == "claude" else ["--host=" + host]
                requests = [dict(jsonrpc="2.0", id=i, method=method, params=params)
                            for i, (method, params) in enumerate([
                                ("initialize", {}), ("tools/list", {}),
                                ("tools/call", dict(name="research", arguments={"action": "terms"})),
                                ("tools/call", dict(name="setup_status", arguments={})),
                                ("tools/call", dict(name="coach_settings", arguments={"action": "show"})),
                            ])]
                lines = subprocess.check_output(
                    ["node", str(SERVER / "main.cjs"), *args], timeout=15, text=True,
                    env=dict(os.environ, HOME=home, MEW_PROBE="1"),
                    input="".join(json.dumps(row)+"\n" for row in requests)).splitlines()
                results = {item["id"]: item["result"] for item in map(json.loads, lines)}
                instructions = results[0]["instructions"]
                self.assertIn("notification", instructions.lower())
                self.assertNotIn("Primary platform: " + other, instructions)
                self.assertNotIn("plan_generate", instructions)
                tools = {d["name"]: d["inputSchema"] for d in results[1]["tools"]}
                self.assertIn("feedback", tools["coach_settings"]["properties"]["action"]["enum"])
                self.assertIn("product feedback", instructions.lower())
                self.assertEqual(set(tools), PUBLIC if host == "claude" else LOCAL)
                self.assertNotIn("language", tools["set_daily_sync"]["properties"])
                self.assertNotIn("platform", tools["set_daily_sync"]["properties"])
                for i in (2, 3):
                    self.assertTrue(results[i]["isError"])
                    self.assertIn(other, results[i]["content"][0]["text"])
                self.assertNotIn("garmin", results[4]["content"][0]["text"])
