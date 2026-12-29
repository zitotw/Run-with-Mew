"""Keep real packaged MCP processes alive across a migration in disposable homes."""

from contextlib import ExitStack, contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from previous import PINNED

CURRENT = json.loads((ROOT / "manifest.json").read_bytes())["version"]
OLD = "0.9.21"  # Predates the installation ledger.
HOSTS = ("codex", "claude", "antigravity")


@contextmanager
def client(plugin, host, home):
    entry = plugin / "server/main.cjs"
    command = ["node", str(entry if entry.exists() else plugin / "main.cjs")]
    if host != "claude":
        command.append("--host=" + host)
    env = dict(PATH=os.environ["PATH"], HOME=str(home), PYTHONDONTWRITEBYTECODE="1")
    with subprocess.Popen(command, env=env, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        def rpc(method, **params):
            request = dict(jsonrpc="2.0", method=method, params=params, id=1)
            proc.stdin.write(json.dumps(request) + "\n")
            proc.stdin.flush()
            if not select.select([proc.stdout], [], [], 15)[0]:
                raise TimeoutError("MCP response missing")
            return json.loads(proc.stdout.readline())["result"]

        def call(name, **args):
            response = rpc("tools/call", name=name, arguments=args)
            if response.get("isError"):
                return dict(status="error")
            return json.loads(response["content"][0]["text"])

        try:
            version = json.loads((plugin / "manifest.json").read_bytes())["version"]
            call.startup = rpc("initialize")
            call.tools = lambda: [t["name"] for t in rpc("tools/list")["tools"]]
            if call.startup["serverInfo"]["version"] != version:
                raise AssertionError("Unexpected loaded server version")
            yield call
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


def register(plugin, host, home, root):
    support = root.parent
    if host == "claude":
        folder = support / "runtime" / sha256((plugin / "manifest.json").read_bytes()).hexdigest()
        shutil.copytree(plugin / "server", folder)
        shutil.copyfile(plugin / "manifest.json", folder / "manifest.json")
        config = support.parent / "Claude/claude_desktop_config.json"
        config.parent.mkdir(parents=True, exist_ok=True)
        entry = {"args": [str(folder / "main.cjs")]}
        config.write_text(json.dumps({"mcpServers": {"marathon-coach-demo": entry}}))
        return folder
    else:
        base = support / "marketplace" if host == "codex" else home / ".gemini/config"
        dest = base / "plugins/coach-mew"
        if dest.exists():
            dest.rename(dest.with_name("retired"))
        shutil.copytree(plugin, dest)
        return dest


class MixedClients(TestCase):
    def setUp(self):
        self.plugins = {}
        for version in (OLD, CURRENT):
            archive = ROOT / f"dist/coach-mew-desktop-v{version}.zip"
            if version == OLD:
                if not archive.is_file() and os.environ.get("MEW_MATRIX_FAST") == "1":
                    self.skipTest("Pinned release tested in the full matrix job")
                self.assertEqual(sha256(archive.read_bytes()).hexdigest(), PINNED[OLD])
            directory = Path(self.enterContext(TemporaryDirectory()))
            with ZipFile(archive) as source:
                source.extractall(directory)
            self.plugins[version] = directory / "plugins/coach-mew"

    def test_busy_first_start_retries_the_guard_before_role_selection(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        root = home / "Library/Application Support/MarathonCoach/personal"
        path = root / "runner.json"
        legacy = self.enterContext(client(self.plugins[OLD], "claude", home))
        self.assertEqual(legacy("runner_profile", availability="Thursday")["version"], 1)
        raw = path.read_bytes()
        installed = register(self.plugins[CURRENT], "codex", home, root)
        with (root.parent / "garmin/operation.lock").open("a") as lease:
            fcntl.flock(lease, fcntl.LOCK_EX)
            coach = self.enterContext(client(installed, "codex", home))
            self.assertIn("Protection pending", coach.startup["instructions"])
            self.assertDenied(coach("runner_week"))
            self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(coach("runner_week")["version"], 1)
        self.assertDenied(legacy("runner_profile", version=1, goal="Obsolete"))
        self.assertEqual(json.loads(path.read_bytes())["schema_version"], 2)

    def test_registered_clients_and_background_worker(self):
        self.rotate(registered=True)

    def test_pre_role_release_cannot_move_thursday_or_restore_over_the_fence(self):
        archive = ROOT / "dist/coach-mew-desktop-v0.9.22.zip"
        if not archive.exists():
            self.skipTest("Optional local reference build v0.9.22")
        self.assertEqual(sha256(archive.read_bytes()).hexdigest(),
                         PINNED.get("0.9.22", "4a5d0f7478adf38965d82e1a5d5e4802b918c07a7a5de4bb417ccaaf1a7b5000"))
        home = Path(self.enterContext(TemporaryDirectory()))
        with ZipFile(archive) as source:
            source.extractall(home)
        old = home / "plugins/coach-mew"
        root = home / "Library/Application Support/MarathonCoach/personal"
        path = root / "runner.json"
        register(old, "claude", home, root)
        legacy = self.enterContext(client(old, "claude", home))
        legacy("runner_profile", availability="Thursday")
        legacy("plan_generate", version=1, local_only=True, reason="Run", changes=[
            dict(date="2030-01-03", name="Easy", steps=[dict(kind="run", unit="seconds", value=1800)])])
        raw = path.read_bytes()
        sid, = json.loads(raw)["sessions"]
        key = "a" * 32
        folder = root / "backups" / key
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "runner.json").write_bytes(raw)
        (folder / "snapshot.json").write_text(json.dumps(dict(backup=key, runner=sha256(raw).hexdigest())))
        plugin = self.plugins[CURRENT]
        register(plugin, "codex", home, root)
        coach = self.enterContext(client(plugin, "codex", home))
        self.assertEqual(coach("coach_status", topic="versions")["required_updates"], {"claude":"update"})
        protected = path.read_bytes()
        self.assertEqual(json.loads(protected)["sessions"][sid]["date"], "2030-01-03")
        self.assertDenied(legacy("runner_week", start="2030-01-03"))
        self.assertDenied(legacy("plan_generate", version=2, local_only=True, reason="Move",
                                 changes=[dict(id=sid, date="2030-01-04")]))
        self.assertDenied(legacy("restore_backup", confirmed=True, index=1))
        self.assertDenied(legacy("restore_backup", confirmed=True, upgrade_id=key))
        self.assertEqual(path.read_bytes(), protected)
        installed = register(plugin, "claude", home, root)
        self.assertEqual(coach("coach_settings")["planning"]["required_updates"], {"claude":"restart"})
        self.enterContext(client(installed, "claude", home))
        self.assertTrue(coach("coach_settings", action="planner", planner="codex", revision=0,
                              confirmed=True)["planning"]["can_plan"])
        self.assertEqual(coach("coach_status", topic="backups")["upgrades"][0]["upgrade_id"], key)
        self.assertEqual(coach("runner_week", start="2030-01-03")["version"], 2)

    def test_unregistered_legacy_process_is_denied_after_migration(self):
        self.rotate(registered=False)

    def rotate(self, registered):
        for i, legacy_host in enumerate(HOSTS):
            with self.subTest(legacy_host=legacy_host), TemporaryDirectory() as tmp, ExitStack() as stack:
                self.exercise(hosts=HOSTS[i+1:] + HOSTS[:i], legacy_host=legacy_host,
                              registered=registered, home=Path(tmp), stack=stack)

    def exercise(self, hosts, legacy_host, registered, home, stack):
        root = home / "Library/Application Support/MarathonCoach/personal"
        path = root / "runner.json"
        old, current = self.plugins[OLD], self.plugins[CURRENT]
        if registered:
            register(old, legacy_host, home, root)
        legacy = stack.enter_context(client(old, legacy_host, home))
        self.assertEqual(legacy("runner_profile", availability="Friday")["version"], 1)
        raw = path.read_bytes()

        def launch(host):
            installed = register(current, host, home, root)
            return stack.enter_context(client(installed, host, home))

        read, write = [launch(h) for h in hosts]
        if registered:
            self.assertIn(legacy_host, read.startup["instructions"])
            self.assertIn("coach_status", read.tools())
            self.assertNotIn("plan_generate", read.tools())
            view = read("coach_settings")["planning"]
            self.assertEqual(view["required_updates"][legacy_host], "update")
            self.assertFalse(view["can_plan"])
            self.assertDenied(read("coach_settings", action="planner", planner=hosts[1], revision=0, confirmed=True))
            self.assertDenied(write("runner_profile", goal="Premature", version=1))
            self.assertFalse((root / "format.json").exists())
            self.assertTrue((root / "quarantine" / (sha256(raw).hexdigest() + ".snapshot")).is_file())
            raw = path.read_bytes()
            self.assertEqual(json.loads(raw)["schema_version"], 2)
            self.assertDenied(legacy("runner_week"))
            self.assertDenied(legacy("runner_profile", version=1, goal="Old"))
            self.assertEqual(path.read_bytes(), raw)
            installed = register(current, legacy_host, home, root)
            self.assertEqual(read("coach_settings")["planning"]["required_updates"], {legacy_host: "restart"})
            updated = stack.enter_context(client(installed, legacy_host, home))
            for version, plugin in self.plugins.items():
                service = root / "daily-worker"
                worker = service / version
                shutil.copytree(plugin / "server", worker)
                shutil.copyfile(plugin / "manifest.json", worker / "manifest.json")
                link = service / "runner.py"
                link.unlink(missing_ok=True)
                link.symlink_to(worker / "runner.py")
                if plugin == old:
                    self.assertDenied(write("runner_profile", version=1, goal="Premature"))
                    self.assertEqual(path.read_bytes(), raw)

        selected = read("coach_settings", action="planner", planner=hosts[1], revision=0, confirmed=True)
        self.assertEqual(selected["planning"]["planner"], hosts[1])
        self.assertDenied(read("runner_week"))
        self.assertDenied(legacy("runner_profile", version=1, goal="Old"))
        self.assertEqual(write("runner_profile", version=1, goal="New")["version"], 2)
        raw = path.read_bytes()
        self.assertEqual(json.loads(raw)["schema_version"], 2)
        self.assertDenied(legacy("runner_profile", version=2, goal="Old"))
        self.assertEqual(path.read_bytes(), raw)
        self.assertNotIn("close_manual_legacy_copies", write("runner_week")["setup"]["pending"])
        if not registered:
            updated = launch(legacy_host)
        self.verify_access(root, raw, (read, write, updated), [*hosts, legacy_host])

    def assertDenied(self, result):
        self.assertIn(result.get("status"), ("error", "blocked"))

    def verify_access(self, root, raw, clients, names):
        policy = root / "format.json"
        original = policy.read_bytes()
        def select(call, host):
            view = call("coach_settings")["planning"]
            result = call("coach_settings", action="planner", confirmed=True, revision=view["revision"], planner=host)
            self.assertTrue(result["planning"]["can_plan"])
        for call, host in zip(clients, names):
            select(call, host)
            for mode in ("min_write", "min_read"):
                policy.write_text(json.dumps({**json.loads(original), mode: "99.0.0"}))
                result = call("runner_week")
                self.assertDenied(result)
                self.assertIn("required_updates", call("coach_settings")["planning"])
                self.assertDenied(call("runner_profile", version=2, goal="Denied"))
                self.assertEqual((root / "runner.json").read_bytes(), raw)
                policy.write_bytes(original)
        select(clients[0], names[0])
        self.assertEqual(clients[0]("runner_profile", version=2, goal="Valid")["version"], 3)
        for call, host in zip(clients, names):
            select(call, host)
            self.assertEqual(call("runner_week")["version"], 3)
