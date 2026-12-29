"""Exercise historical Python workers offline against a copied, converted runner."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from test_publication import RunnerCase, runner

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from previous import PINNED


class LegacyWriters(RunnerCase):
    def test_archived_writer_cannot_replace_migrated_training(self):
        sources = dict(PINNED)
        local = ROOT / "dist/coach-mew-desktop-v0.9.22.zip"
        if local.is_file():
            # Local development baseline only, never a substitute for published release verification.
            sources.setdefault(
                "0.9.22", "4a5d0f7478adf38965d82e1a5d5e4802b918c07a7a5de4bb417ccaaf1a7b5000"
            )
        checked = []
        for version, digest in sources.items():
            archive = ROOT / f"dist/coach-mew-desktop-v{version}.zip"
            if not archive.is_file():
                continue
            with self.subTest(version=version), TemporaryDirectory() as temp:
                self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(), digest)
                base = Path(temp)
                with ZipFile(archive) as bundle:
                    bundle.extractall(base / "old")
                old = base / "old/plugins/coach-mew/server/runner.py"
                path = base / "Library/Application Support/MarathonCoach/personal/runner.json"

                def call(worker, options):
                    proc = subprocess.run(
                        [sys.executable, "-IB", str(worker), "runner_profile"],
                        capture_output=True,
                        env={"PATH": os.environ["PATH"], "HOME": temp},
                        text=True,
                        timeout=15,
                        input=json.dumps(options),
                        check=True,
                    )
                    return json.loads(proc.stdout)

                call(old, dict(availability="weekdays"))
                self.assertEqual(runner.Plan(path).s["availability"], "weekdays")
                current = ROOT / "server/runner.py"
                changed = call(current, dict(goal="New", version=1))
                self.assertEqual(changed["version"], 2)
                raw = path.read_bytes()
                self.assertEqual(json.loads(raw)["schema_version"], 2)
                denied = call(old, dict(version=2, goal="Obsolete"))
                self.assertIn(denied["status"], ("error", "blocked"))
                self.assertEqual(path.read_bytes(), raw)
                self.assertEqual(runner.Plan(path).s["goal"], "New")
                checked.append(version)
        if not checked:
            self.skipTest("No pinned historical ZIP present")
