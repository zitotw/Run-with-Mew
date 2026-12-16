"""Regression cases for release policy and artifact identity."""
import os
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
