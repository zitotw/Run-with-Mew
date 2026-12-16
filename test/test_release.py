"""Exercise the production release script with a local gh double and disposable files."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import subprocess
import sys
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/release.sh'
FAKE_GH = """#!/bin/bash
set -eu
echo "$*" >> calls
case "$1 $2" in
  'api repos/test/mew/commits/main')
    if [[ "$SCENARIO" == moved && -f staged/$FILENAME ]]; then echo changed; else echo "$GITHUB_SHA"; fi ;;
  'api repos/test/mew/git/matching-refs/tags/v0.9.21')
    if [[ "$SCENARIO" == duplicate ]]; then echo "refs/tags/$TAG"; fi ;;
  'api repos/test/mew/commits/v0.9.21') echo "$GITHUB_SHA" ;;
  'release list')
    case "$SCENARIO" in
      downgrade) echo v0.10.0 ;;
      future_short) echo v0.10 ;;
      invalid) echo v0.9.bad ;;
      *) echo v0.9.20; echo v0.9.19; echo v0.9 ;;
    esac ;;
  'release create') [[ "$*" == *"--draft --target $GITHUB_SHA"* ]] ;;
  'release view')
    if [[ "$5" == assets ]]; then echo "$FILENAME"; else echo "$GITHUB_SHA"; fi ;;
  'release download')
    folder="${!#}"
    mkdir "$folder"
    cp "dist/$FILENAME" "$folder/"
    if [[ "$SCENARIO" == "$folder" ]]; then echo changed >> "$folder/$FILENAME"; fi ;;
  'release edit') [[ "$*" == *"--draft=false --latest"* ]] ;;
  *) echo "Unexpected invocation" >&2; exit 90 ;;
esac
"""


class ReleaseTest(unittest.TestCase):
    def simulate(self, scenario):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            if scenario == 'notes':
                notes = folder / 'docs/releases/v0.9.21.md'
                notes.parent.mkdir(parents=True)
                notes.write_text('喵喵教練\nCoach Mew\n')
            cli = folder / 'gh'
            cli.write_text(FAKE_GH)
            cli.chmod(0o700)
            name = 'coach-mew-desktop-v0.9.21.zip'
            (folder / 'dist').mkdir()
            (folder / 'dist' / name).write_bytes(b'changed' if scenario == 'local' else b'candidate')
            env = dict(PATH=os.pathsep.join([tmp, str(Path(sys.executable).parent), '/usr/bin', '/bin']),
                       HOME=tmp, SCENARIO=scenario, GH_REPO='test/mew', TAG='v0.9.21',
                       PUBLISH_APPROVED='false' if scenario == 'dry' else 'true',
                       GITHUB_REF='refs/heads/dev' if scenario == 'branch' else 'refs/heads/main',
                       GITHUB_SHA='1'*40, FILENAME=name,
                       GITHUB_EVENT_NAME='push' if scenario == 'push' else 'workflow_dispatch',
                       DIGEST=sha256(b'candidate').hexdigest())
            result = subprocess.run(['/bin/bash', SCRIPT], cwd=folder, env=env, capture_output=True, text=True)
            calls = folder / 'calls'
            return result, calls.read_text() if calls.exists() else ''

    def test_publish_downloads_and_checks_both_copies(self):
        result, calls = self.simulate('pass')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls.count('release edit'), 1)
        self.assertIn('--generate-notes', calls)
        self.assertLess(calls.index('--dir staged'), calls.index('release edit'))
        self.assertLess(calls.index('release edit'), calls.index('--dir published'))

    def test_release_notes_are_paired_with_the_tested_digest(self):
        result, calls = self.simulate('notes')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--notes 喵喵教練\nCoach Mew', calls)
        digest = sha256(b'candidate').hexdigest()
        self.assertIn(f'SHA-256 · `{digest}`', calls)

    def test_reject_future_short_or_malformed_historical_tags(self):
        for scenario in ('future_short', 'invalid'):
            with self.subTest(scenario=scenario):
                result, calls = self.simulate(scenario)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn('release create', calls)
                self.assertIn('Expected a newer version' if scenario == 'future_short'
                              else 'Cannot compare release tags', result.stderr)

    def test_no_publication_after_failed_preconditions(self):
        for scenario in ('dry', 'branch', 'push', 'local', 'duplicate', 'downgrade', 'staged', 'moved'):
            with self.subTest(scenario=scenario):
                result, calls = self.simulate(scenario)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn('release edit', calls)
                if scenario in ('dry', 'branch', 'push', 'local', 'duplicate', 'downgrade'):
                    self.assertNotIn('release create', calls)

    def test_report_corrupt_public_download(self):
        result, calls = self.simulate('published')
        self.assertIn('release edit', calls)
        self.assertNotEqual(result.returncode, 0)
