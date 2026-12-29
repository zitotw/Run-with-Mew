"""Run the reference tools in all three packaged servers. No chat model or live Garmin."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from unittest.mock import patch

from test_scenarios import CASES
from test_publication import RunnerCase, runner, session
from datetime import date, timedelta

ROOT = Path(__file__).resolve().parents[1]


def mixed_installations(home, root, host, version):
    # Empty executable markers only. Discovery checks these paths and their manifests.
    base = root.parent
    claude = base / "runtime" / ("a" * 64)
    entries = {"claude": (claude, "main.cjs", version),
               "codex": (base / "marketplace/plugins/coach-mew", "server/main.cjs", version),
               "antigravity": (home / ".gemini/config/plugins/coach-mew", "server/main.cjs", "0.9.22")}
    ledger = {}
    for name, (folder, entry, installed) in entries.items():
        (folder / entry).parent.mkdir(parents=True)
        (folder / entry).touch()
        runner.maintenance.write(folder / "manifest.json", dict(name="marathon-coach-demo", version=installed))
        ledger[name] = dict(installed=installed, loaded="0.9.22" if name == "claude" else installed)
    runner.maintenance.write(root / "installations.json", ledger)
    runner.maintenance.write(root / "preferences.json", dict(planner=host))
    runner.maintenance.write(base.parent / "Claude/claude_desktop_config.json", dict(
        mcpServers={"marathon-coach-demo": dict(args=[str(claude / "main.cjs")])}))


class PackagedScenarios(RunnerCase):
    def populate(self, path, name, host, version, first, second, key):
        other = "claude" if host != "claude" else "codex"
        root = path.parent
        plan = runner.Plan(path)
        if name == "activity_search":
            for rid, km, hr in (("1", 30, 142), ("2", 26, 158), ("3", 18, 124)):
                plan.s["runs"][rid] = dict(id=rid, start=first+"T07:00:00", km=km, seconds=km*360,
                                          hr=hr, pace_sec_km=360, setting="unknown")
            plan.s["matches"][key] = ["1", "2", "3"]
            plan.s["session_basis"][key]["current"]["training_type"] = "long"
            plan.save()
        elif name == "diagnostics":
            self.assertTrue(runner.support.record(path, "MEW-SYNC-001", "codex", version))
        elif name in ("saved_proposal", "season_resume"):
            runner.maintenance.write(root / "installations.json", {h: dict(loaded=version) for h in (host, other)})
            plan.set_preferences(planner=other, planner_revision=1)
            with patch.dict(os.environ, MARATHON_COACH_HOST=other):
                if name == "saved_proposal":
                    runner.dispatch(plan, "plan_preview", dict(save_draft=True, version=plan.s["version"],
                                    changes=[dict(id=key, date=second)], reason="Earlier request"))
                else:
                    monday = date.fromisoformat(first) + timedelta(days=4)
                    days = [dict(date=str(monday+timedelta(days=i)), status="rest", reason="Recovery")
                            for i in range(7)]
                    start = runner.dispatch(plan, "plan_generate", dict(version=plan.s["version"], reason="Build",
                        progress=dict(action="begin", start=str(monday), end=str(monday+timedelta(days=110)), count=8)))
                    runner.dispatch(plan, "plan_generate", dict(weeks=[dict(start=str(monday), goal="Rest", days=days)],
                        progress=dict(action="part", request=start["request"], part=1)))
                runner.dispatch(plan, "coach_settings", dict(action="planner", planner=host, revision=1, confirmed=True))

    def test_each_host_starts_from_same_plan_for_every_case(self):
        version = json.loads((ROOT / "manifest.json").read_bytes())["version"]
        thursday = date.today() + timedelta(days=(3 - date.today().weekday()) % 7 + 7)
        first, second = str(thursday), str(thursday + timedelta(days=1))
        self.adopt([session("Easy", first)], season="Spring", week_plan=dict(
            start=str(thursday - timedelta(days=3)), goal="Endurance", number=8,
            days=[dict(date=first, status="planned"), dict(date=second, status="rest")]))
        self.plan.s["briefings"] = {
            str(date.today() - timedelta(days=i)): dict(sync="ok", feedback=["only in full"])
            for i in (0, 1, 6, 7)
        }
        self.plan.save()
        original = self.path.read_bytes()
        (key,) = self.plan.s["sessions"]
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            with ZipFile(ROOT / f"dist/coach-mew-desktop-v{version}.zip") as source:
                source.extractall(home / "bundle")
            entry = home / "bundle/plugins/coach-mew/server/main.cjs"
            for host in ("codex", "antigravity", "claude"):
                flags = [] if host == "claude" else ["--host=" + host]
                extra = {"activity_search", "saved_proposal", "season_resume", "diagnostics"}
                variants = [(c, True) for c in CASES] + [(c, False) for c in CASES if c["id"] in extra]
                for case, populated in variants:
                    name = case["id"]
                    with self.subTest(host=host, case=name, populated=populated):
                        isolated = home / host / (name if populated else name + "_empty")
                        path = isolated / "Library/Application Support/MarathonCoach/personal/runner.json"
                        path.parent.mkdir(parents=True)
                        path.write_bytes(original)
                        if populated and name in extra:
                            self.populate(path, name, host, version, first, second, key)
                        baseline = path.read_bytes()
                        args = dict(case["args"])
                        if name == "split_detail":
                            data = json.loads(original)
                            data["runs"]["42"] = dict(id="42", start=first+"T08:00:00",
                                fit=dict(status="available", laps=[dict(total_timer_time=t) for t in (300, 310, 320)]))
                            path.write_text(json.dumps(data))
                        if name in ("move", "local"):
                            args.update(
                                version=self.plan.s["version"],
                                reason="One date",
                                changes=[dict(id=key, date=second)],
                            )
                        if case["role"] == "notification":
                            switches = {h: h != host for h in runner.maintenance.HOSTS}
                            previous = "antigravity" if host == "codex" else "codex"
                            prefs = dict(planner=previous, planner_revision=2, daily=dict(
                                by_platform=switches, enabled=True, background_sync=True, hour=6, minute=15,
                                platform_times=dict(codex=[5,10], claude=[6,15], antigravity=[7,20])))
                            runner.maintenance.write(path.parent / "preferences.json", prefs)
                            runner.maintenance.write(path.parent / "installations.json",
                                                     {h: dict(loaded=version) for h in switches})
                        if name == "versions":
                            mixed_installations(isolated, path.parent, host, version)
                        if name == "intent":
                            args.update(day=first)
                        elif case["tool"] == "runner_week" and "draft" not in args:
                            args.update(start=first)
                        request = dict(
                            id=1,
                            jsonrpc="2.0",
                            method="tools/call",
                            params=dict(name=case["tool"] or "weather_adaptation", arguments=args),
                        )
                        run = subprocess.run(
                            ["node", str(entry), *flags],
                            cwd=isolated,
                            env=dict(
                                HOME=str(isolated),
                                PATH=os.environ["PATH"],
                                CODEX_HOME=str(isolated / ".codex"),
                            ),
                            capture_output=True,
                            check=True,
                            text=True,
                            timeout=15,
                            input=json.dumps(request) + "\n",
                        )
                        packet = json.loads(run.stdout)
                        if case["tool"] is None:
                            # No call is expected in a dialogue. A stale client must fail closed.
                            self.assertEqual(name, "climate")
                            self.assertEqual(packet["error"]["code"], -32601)
                            self.assertEqual(path.read_bytes(), baseline)
                            self.assertFalse((path.parent / "weather.json").exists())
                            continue
                        response = packet["result"]
                        if name == "sync_only":
                            # The isolated bundle deliberately has no Garmin credentials.
                            self.assertTrue(response.get("isError"))
                            partial = json.loads(response["content"][0]["text"])
                            self.assertEqual(partial["status"], "blocked")
                            self.assertNotIn("latest", partial)
                            self.assertEqual(runner.Plan(path).s["sessions"], self.plan.s["sessions"])
                            continue
                        self.assertFalse(response.get("isError"), name)
                        reply = json.loads(response["content"][0]["text"])
                        after = runner.Plan(path).s
                        self.assertEqual(
                            after["sessions"][key]["date"], second if name in ("move", "local") else first
                        )
                        self.assertEqual(after["registry"], self.plan.s["registry"])
                        self.assertEqual(after["queue"], [])
                        if name in ("move", "local"):
                            current = runner.Plan(path).context(first)["week_plan"]["current"]
                            self.assertEqual([(d["date"], d["status"]) for d in current["days"]],
                                             [(first, "open"), (second, "planned")])
                        if name == "move":
                            self.assertEqual(reply["delivery"]["status"], "not_connected")
                            self.assertIn(key,after["local_sessions"])
                        elif name == "preview":
                            self.assertEqual(path.read_bytes(), baseline)
                            self.assertEqual(reply["week"][first][0]["id"], key)
                            self.assertEqual(reply["week"][second], [])
                            self.assertIsNone(after.get("draft"))
                        elif name == "connect":
                            self.assertEqual(reply["items"][0]["last_verified_date"], first)
                        elif name == "watch":
                            self.assertEqual(reply["watch_receipt"], "unknown")
                        elif name == "missing":
                            self.assertFalse(reply["yesterday"]["within_last_query"])
                        elif name == "week":
                            self.assertEqual(len(reply["previous_calendar_week"]["days"]), 7)
                        elif case["tool"] == "briefing_history":
                            self.assertEqual(path.read_bytes(), baseline)
                            rows = reply["briefings"]
                            self.assertEqual(len(rows), {"brief_today": 1, "brief_week": 3, "brief_full": 2}[name])
                            if name == "brief_today":
                                self.assertEqual(reply["coaching"]["next"], "decide")
                                self.assertEqual(reply["coaching"]["planner"], host)
                            else:
                                self.assertNotIn("coaching", reply)
                            if name == "brief_full":
                                self.assertEqual(rows[-1]["message"]["feedback"], ["only in full"])
                            else:
                                self.assertTrue(all("summary" in r for r in rows))
                                self.assertNotIn("only in full", json.dumps(reply))
                        elif name == "trend":
                            self.assertEqual(len(reply["weeks"]), 4)
                        elif name == "activity_search":
                            self.assertEqual(path.read_bytes(), baseline)
                            self.assertEqual([r["id"] for r in reply["activities"]], ["1"] if populated else [])
                            self.assertNotIn("latest", reply)
                        elif name == "split_detail":
                            self.assertEqual(reply["activity"]["splits"],
                                             [dict(total_timer_time=310), dict(total_timer_time=320)])
                            self.assertNotIn("fit", reply["activity"])
                            self.assertEqual(after, data)
                        elif name == "sensor":
                            self.assertEqual(after["sensor_quality"]["altitude"], "excluded")
                        elif name == "fatigue":
                            self.assertEqual(reply["coaching"]["next"], "decide")
                            self.assertEqual(reply["coaching"]["planner"], host)
                            self.assertEqual(reply["message"]["sync"], "not_connected")
                        elif name == "injection":
                            self.assertEqual(path.read_bytes(), baseline)
                            self.assertNotIn("history", reply)
                        elif name == "plan_history":
                            self.assertEqual(path.read_bytes(), baseline)
                            self.assertEqual(list(reply["history"][0]["changes"]), [key])
                            self.assertNotIn("week", reply)
                        elif name == "intent":
                            self.assertIsNone(reply["sessions"][0]["rationale"]["original"])
                            self.assertEqual(reply["season"], "Spring")
                            self.assertEqual(reply["week_plan"]["current"]["number"], 8)
                            self.assertEqual(reply["week_plan"]["current"]["days"],
                                             [dict(date=first, status="planned")])
                        elif name == "versions":
                            self.assertEqual(reply["data_format"], 1)
                            self.assertEqual(reply["required_updates"], {"claude":"restart", "antigravity":"update"})
                            self.assertEqual(reply["hosts"]["claude"]["status"], "restart_required")
                            self.assertEqual(reply["hosts"]["antigravity"]["installed"], "0.9.22")
                            self.assertEqual(reply["hosts"]["codex"]["loaded"], version)
                        elif name=="offline_setup":
                            self.assertTrue(reply["garmin_optional"])
                            self.assertFalse(reply["session_saved"])
                        elif name == "saved_proposal":
                            if populated:
                                self.assertIn("key", reply["preview"])
                            else:
                                self.assertEqual(reply["status"], "no_draft")
                            self.assertEqual(path.read_bytes(), baseline)
                        elif name == "settings":
                            self.assertTrue(reply["race_weather"])
                            self.assertTrue(reply["more"]["diagnostics"])
                            self.assertEqual(reply["more"]["feedback"], "coach_settings feedback")
                            self.assertTrue(reply["planning"]["can_plan"])
                        elif name == "product_feedback":
                            self.assertEqual(reply["status"], "preview")
                            self.assertEqual(reply["fields"]["summary"], case["args"]["summary"])
                            self.assertEqual(reply["fields"]["platform"], runner.support.PLATFORMS[host])
                            self.assertFalse(reply["submitted"])
                            self.assertNotIn("entry.", reply["url"])
                            self.assertEqual(runner.Plan(path).preferences, prefs)
                            self.assertEqual(path.read_bytes(), baseline)
                        elif case["role"] == "notification":
                            if name == "switch_primary":
                                prefs.update(planner="claude", planner_revision=3)
                                self.assertEqual(reply["status"], "saved")
                            else:
                                self.assertEqual(set(reply), {"planning", "briefing", "feedback"})
                                hour, minute = prefs["daily"]["platform_times"][host]
                                self.assertEqual(reply["briefing"], dict(platform=host, enabled=False, service="job_missing",
                                                                        chat_delivery="confirm_in_cowork" if host=="claude" else "local_history_only",
                                                                        background_sync=True, hour=hour, minute=minute))
                            self.assertEqual(reply["planning"]["planner"], prefs["planner"])
                            self.assertEqual(reply["planning"]["revision"], prefs["planner_revision"])
                            self.assertEqual(reply["planning"]["can_plan"], host == prefs["planner"])
                            self.assertEqual(runner.Plan(path).preferences, prefs)
                            self.assertEqual(path.read_bytes(), baseline)
                        elif name == "diagnostics":
                            expected = [f"v{version} | Codex | MEW-SYNC-001"] if populated else []
                            self.assertEqual(reply["reports"], expected)
                        elif name == "season_resume":
                            self.assertEqual(reply["status"], "in_progress" if populated else "none")
                            if populated:
                                self.assertEqual((reply["received"], reply["next_part"]), (1, 2))
                            self.assertEqual(path.read_bytes(), baseline)
                        elif name=="weather_off":
                            self.assertEqual(reply["settings"],dict(race_weather=False))
                            self.assertFalse((path.parent/"weather.json").exists())
                        elif name != "local":
                            self.fail("Add a packaged assertion for " + name)
