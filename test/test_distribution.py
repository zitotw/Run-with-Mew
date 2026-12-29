"""Exercise the same ZIP that would be published, including negative controls."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
VERSION = json.loads((ROOT / 'manifest.json').read_bytes())['version']
ZIP = ROOT / 'dist' / f'coach-mew-desktop-v{VERSION}.zip'
PLUGIN = 'plugins/coach-mew/'


class DistributionTest(unittest.TestCase):
    def test_installer_and_developer_instructions_are_separate(self):
        with ZipFile(ZIP) as archive:
            instructions = archive.read('AGENTS.md')
            self.assertNotEqual(instructions, (ROOT / 'AGENTS.md').read_bytes())
            self.assertEqual(instructions, (ROOT / 'scripts/INSTALL.md').read_bytes())
            self.assertEqual([n for n in archive.namelist() if n.endswith('AGENTS.md')], ['AGENTS.md'])
            self.assertFalse(any(n.endswith('/garmin_acceptance.py') for n in archive.namelist()))
            for name in ('AGENTS.md','install.cjs', PLUGIN+'server/prompts.json', PLUGIN+'server/runner.py',
                         PLUGIN+'server/training.cjs', PLUGIN+'scripts/desktop.cjs'):
                for operation in (b'test_workout',b'watch_trial',b'watch-test',b'device-acceptance'):
                    self.assertNotIn(operation,archive.read(name),name)
            self.assertFalse(any(n.startswith('docs/') or '/docs/' in n for n in archive.namelist()))
            self.assertEqual(archive.read(PLUGIN + 'server/prompts.json'), (ROOT / 'server/prompts.json').read_bytes())

    def test_desktop_source_rebuilds_identical_zip(self):
        with TemporaryDirectory() as tmp, ZipFile(ZIP) as archive:
            archive.extractall(tmp)
            source = Path(tmp) / PLUGIN
            subprocess.run([sys.executable, 'scripts/package.py'], cwd=source, capture_output=True, check=True)
            self.assertEqual(ZIP.read_bytes(), (source / 'dist' / ZIP.name).read_bytes())

    def test_packaging_rejects_symlinks_and_unsafe_catalog_entries_before_writing(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'source'
            shutil.copytree(ROOT, folder, ignore=shutil.ignore_patterns('dist', '.git', '__pycache__', '.venv', '.ruff_cache'))
            catalog = folder / 'server/runtime-files.json'
            original = json.loads(catalog.read_bytes())
            (folder / 'server/linked.py').symlink_to('runner.py')
            for extra in ('linked.py', 'Runner.py', '../LICENSE', '.env', 'runner.py', 'a/b.py'):
                with self.subTest(extra=extra):
                    catalog.write_text(json.dumps(dict(original, worker=original['worker'] + [extra])))
                    result = subprocess.run([sys.executable, 'scripts/package.py'], cwd=folder, capture_output=True)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(b'Invalid package', result.stderr)
                    self.assertFalse((folder / 'dist').exists())
