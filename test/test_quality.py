"""Regression cases for release policy and artifact identity."""
import json
import os
from shutil import copytree
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile
import sys
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import check


class QualityTest(TestCase):
    def test_yaml_pip_option_and_release_gates(self):
        text = (check.ROOT / '.github/workflows/test.yml').read_text()
        check.check_workflow(text)
        with self.assertRaises(yaml.YAMLError):
            check.check_workflow(text + '\nbad: pip --only-binary=:all: --require-hashes\n')
        for old, new in [('needs: [build, test]', 'needs: [build]'),
                         ('default: false', 'default: true'),
                         ("python: '3.12', node: '18'", "python: '3.14', node: '24'"),
                         ('run: python scripts/check.py --test-candidate', 'run: echo ignored'),
                         ('python3 scripts/acceptance.py', 'echo ignored'),
                         ('python scripts/acceptance.py', 'echo ignored'),
                         ("'refs/heads/test/v'", "'refs/heads/other/v'"),
                         ("refs/heads/main", "refs/heads/other"),
                         ('contents: read', 'contents: write')]:
            with self.subTest(change=old), self.assertRaises(ValueError):
                check.check_workflow(text.replace(old, new))

    def test_wrong_tag(self):
        with patch.dict(os.environ, REQUESTED_TAG='v0.0.0'), patch.object(sys, 'argv', ['check.py']):
            with self.assertRaisesRegex(ValueError, 'tag'):
                check.main()

    def test_changed_bytes_or_extra_entry_block_release(self):
        with self.assertRaisesRegex(ValueError, 'digest'):
            check.verify_zip(check.ZIP, expected='0' * 64)
        with TemporaryDirectory() as tmp:
            bad = Path(tmp) / 'changed.zip'
            bad.write_bytes(check.ZIP.read_bytes())
            with ZipFile(bad, 'a') as z:
                z.writestr('personal/runner.json', '{}')
            with self.assertRaisesRegex(ValueError, 'Unexpected ZIP'):
                check.verify_zip(bad)

    def test_private_path_and_key_detection(self):
        for marker in (b'/Users/example/garmin', b'-----BEGIN PRIVATE KEY-----', b'ghp_' + b'a'*40):
            self.assertTrue(check.PRIVATE.search(marker))

    def test_unlisted_or_unreachable_modules_require_review(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'server'
            copytree(check.ROOT / 'server', folder)
            check.check_runtime_files(folder)
            orphan = folder / 'old_helper.py'
            orphan.write_text('pass')
            with self.assertRaisesRegex(ValueError, 'unlisted'):
                check.check_runtime_files(folder)
            manifest = folder / 'runtime-files.json'
            catalog = json.loads(manifest.read_bytes())
            catalog['worker'].append(orphan.name)
            manifest.write_text(json.dumps(catalog))
            with self.assertRaisesRegex(ValueError, 'unreachable'):
                check.check_runtime_files(folder)
            self.assertTrue(orphan.exists())

    def test_developer_paths_and_hooks_are_never_shipped(self):
        cases = [
            ('server/garmin_acceptance.py', ''), ('test/demo-fixture.cjs', ''),
            ('server/test_tools.py', ''), ('server/coach.test.cjs', ''),
            ('server/runner.py', 'def watch_trial(plan, args):'),
            ('server/runner.py', "'dev_upload': begin"),
            ('server/prompts.json', '{"tip":"call demo_today"}'),
            ('server/training.cjs', "add('test_workout',"),
            ('server/main.cjs', 'preview_move'), ('AGENTS.md', 'node install.cjs watch-test'),
            ('scripts/desktop.cjs', 'cancel-watch-test'), ('server/prompts.json', r'{"tip":"test\u005fworkout"}')]
        for name, data in cases:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'Development'):
                check.check_distribution_boundary(check.PLUGIN + name, data.encode())
        check.check_distribution_boundary('server/probe.cjs', b'marathon-coach-demo')
        check.check_distribution_boundary('server/training.cjs', b'plan_preview method_preview')
