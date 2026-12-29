"""Exercise report validation with disposable fixtures, never with runner logs."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import acceptance as a

DIGEST = 'a' * 64


def example(tag='v0.9.24', suite='core'):
    first = tag == a.FIRST
    rows = []
    for line in a.template(tag).splitlines():
        if line.startswith('- ZIP SHA-256 '):
            line = f'- ZIP SHA-256 {DIGEST}'
        elif line.startswith('- 已知阻斷問題 '):
            line = '- 已知阻斷問題 無'
        elif line.startswith('- 對照版本 ') and not first:
            line = '- 對照版本 v0.9.23'
        elif line.startswith('- 固定主要平台七天 '):
            line = '- 固定主要平台七天 通過'
        elif line.startswith('- 對話範圍 '):
            line = '- 對話範圍 ' + suite
        elif any(line.startswith('- ' + key + ' ') for key in a.CLEANUP):
            line = line.replace(' —', ' fixture')
        elif line.startswith('| R'):
            line = line.replace('待驗證 | —', '通過 | fixture')
        elif line.startswith('| B'):
            sync = line.startswith('| B03-')
            data = '0 | 0 | 0 | 0 | 0' if sync else '90 | 10 | 2 | 90 | 1'
            previous = '無基準 | 無基準' if first else '0 | 0' if sync else '100 | 90'
            note = '純本機' if sync else '—'
            line = f"|{line.split('|')[1]}| {data} | {previous} | {note} |"
        elif any(line.startswith('| ' + name + ' |') for name in a.RESOURCES):
            baseline = '無基準' if first else 'previous'
            line = line.replace('— | — | —', f'{baseline} | measured | —')
        elif any(line.startswith('| ' + host + ' |') for host in a.HOSTS):
            outcome = '不適用' if suite == 'core' else '通過'
            line = line.replace('— | — | —', f'model-fixture | {a.trials_per_host(suite)} | {outcome}')
        rows.append(line)
    return '\n'.join(rows)


def isolated(report):
    rows = []
    for line in report.splitlines():
        if line.startswith(('| R04 ', '| R07 ', '| R08 ', '| R09 ', '| R10 ', '| R11 ', '| R12 ', '| R13 ')):
            line = line.replace('通過 | fixture', '隔離通過 | fixture。待實測 桌面驗證')
        elif line.startswith('- 固定主要平台七天 '):
            line = '- 固定主要平台七天 待實測'
        elif any(line.startswith('| ' + host + ' |') for host in a.HOSTS):
            line = f"|{line.split('|')[1]}| 待實測 | — | 待實測 |"
        elif line.startswith('| B') and not line.startswith('| B03-'):
            line = f"|{line.split('|')[1]}| — | — | — | — | — | — | — | 待實測 |"
        rows.append(line)
    return '\n'.join(rows)


class AcceptanceTest(unittest.TestCase):
    def test_beta_allows_explicit_deferral_but_no_missing_or_failed_evidence(self):
        report = isolated(example(a.FIRST, 'full'))
        a.validate(report, a.FIRST, DIGEST)
        for old, new in [
            ('公開測試版', '穩定版'), ('已知阻斷問題 無', '已知阻斷問題 資料遺失'),
            ('R04 | 隔離通過', 'R04 | 待驗證'), ('R08 | 隔離通過', 'R08 | 失敗'),
            ('fixture。待實測 桌面驗證', 'fixture'), ('fixture。待實測', '—。待實測'),
            ('待實測 | — | 待實測', '待實測 | 0 | 待實測'),
            ('待實測 | — | 待實測', '— | — | —'),
            ('— | — | 待實測 |', '— | — | — |'),
            ('B01-codex | —', 'B01-codex | 0'), ('B03-shared | 0', 'B03-shared | 1'),
            ('R07 | 隔離通過', 'R07 | 通過'), ('R11 | 隔離通過', 'R11 | 通過'),
            ('R15 | 通過', 'R15 | 失敗'), (DIGEST, 'b' * 64),
            *((key+' | 通過 | fixture', key+' | 隔離通過 | fixture。待實測 桌面驗證')
              for key in ('R01', 'R02', 'R03', 'R05', 'R06', 'R14', 'R15')),
        ]:
            with self.subTest(old=old, new=new):
                self.assertIn(old, report)
                with self.assertRaises(ValueError):
                    a.validate(report.replace(old, new, 1), a.FIRST, DIGEST)

    def test_archive_cannot_supply_or_override_current_evidence(self):
        heading = '## 發布前'
        history = '## 先前候選包\n\n| B05 一般晨報 | 123 | 456 | 789 |\n| R05 | 通過 | old |\n'
        report = example().replace(heading, history + heading)
        a.validate(report, 'v0.9.24', DIGEST)
        for bad in (report.replace('| R05 | 通過 | fixture |', ''),
                    report.replace(heading, heading + '\n' + history),
                    report.replace(heading, '## 歷史'),
                    report.replace(heading, heading + '\n' + heading)):
            with self.assertRaises(ValueError):
                a.validate(bad, 'v0.9.24', DIGEST)

    def test_stable_cannot_opt_into_beta_or_omit_measurements(self):
        for tag in ('v1.0.0', 'v2.1.3'):
            good = example(tag, 'deep')
            a.validate(good, tag, DIGEST)
            for bad in (isolated(good), good.replace('穩定版', '公開測試版'),
                        good.replace('90 | 10 | 2 | 90 | 1 | 100 | 90 | —',
                                     '未知 | 未知 | 2 | 90 | 1 | 100 | 90 | 平台未提供', 1),
                        good.replace('已知阻斷問題 無', '已知阻斷問題 未授權操作')):
                with self.subTest(tag=tag), self.assertRaises(ValueError):
                    a.validate(bad, tag, DIGEST)

    def test_beta_still_checks_recorded_regressions(self):
        report = isolated(example())
        key = '| B01-codex |'
        line = next(row for row in report.splitlines() if row.startswith(key))
        changed = report.replace(line, key + ' 200 | 10 | 2 | 90 | 1 | 100 | 90 | — |')
        with self.assertRaisesRegex(ValueError, 'regression'):
            a.validate(changed, 'v0.9.24', DIGEST)
        a.validate(changed.replace('100 | 90 | —', '100 | 90 | 複核通過。必要欄位'), 'v0.9.24', DIGEST)

    def test_first_version_and_later_suites(self):
        for tag, suite in [(a.FIRST, 'full'), ('v0.9.24', 'full'), ('v0.9.24', 'core')]:
            a.validate(example(tag, suite), tag, DIGEST)
        with self.assertRaises(ValueError):
            a.validate(example(a.FIRST, 'core'), a.FIRST, DIGEST)

    def test_baseline_rejects_inflated_counts_and_missing_continuity(self):
        for suite in ('full', 'deep'):
            count = a.trials_per_host(suite)
            report = example(a.FIRST, suite)
            a.validate(report, a.FIRST, DIGEST)
            row = f'model-fixture | {count} | 通過'
            self.assertEqual(report.count(row), len(a.HOSTS))
            for new in [f'model-fixture | {count+1} | 通過', f'model-fixture | {count} | 不適用']:
                with self.assertRaises(ValueError):
                    a.validate(report.replace(row, new, 1), a.FIRST, DIGEST)

    def test_incomplete_and_mismatched_reports(self):
        good = example()
        for old, new in [(DIGEST, 'f' * 64), ('v0.9.24', 'v0.9.25'), ('v0.9.23', 'v0.9.24'),
                         ('R01', 'R02'), ('R05', 'X05'), ('R14 | 通過', 'R14 | 待驗證'),
                         ('R15 | 通過', 'R15 | 待驗證'), ('R15 | 通過 | fixture', 'R15 | 通過 | —'),
                         *((key+' fixture', key+' —') for key in a.CLEANUP),
                         ('R07 | 通過 | fixture', 'R07 | 通過 | —'), ('B09-claude', 'B09-codex'),
                         ('previous | measured', 'previous | —'),
                         ('B03-shared', 'B03-claude'), ('B05-codex-primary', 'missing'),
                         ('B06-claude-notification', 'missing'), ('B12-mixed', 'missing'),
                         ('固定主要平台七天 通過', '固定主要平台七天 待驗證'), (a.BANK, 'old-bank'),
                         ('B12-codex', 'missing'), (f"model-fixture | {a.trials_per_host('core')}", 'model-fixture | 0'),
                         ('0 | 0 | 0 | 0 | 0', '0 | 0 | 1 | 0 | 0')]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                self.assertIn(old, good)
                a.validate(good.replace(old, new, 1), 'v0.9.24', DIGEST)
        with self.assertRaises(ValueError):
            a.validate(a.template('v0.9.24'), 'v0.9.24', DIGEST)

    def test_thresholds_and_unknown_tokens(self):
        def metric(total, note='—', previous='100', size='90'):
            incoming = str(total) if total is not None else '未知'
            outgoing = '0' if total is not None else '未知'
            a.check_metric([incoming, outgoing, '1', size, '1', previous, '90', note], False, 'B01')
        metric(105)
        metric(110, '新增必要欄位')
        metric(120, '必要性。保留限制')
        metric(121, '複核通過。已重新驗證')
        metric(None, '平台未提供')
        for total, reason, prior, size in [(106,'—','100','90'), (111,'一般','100','90'),
                                            (121,'必要性。核對','100','90'), (1,'—','0','90'),
                                            (None,'—','100','90'), (None,'平台未提供','100','110'),
                                            (0,'純本機','100','90')]:
            with self.subTest(total=total), self.assertRaises(ValueError):
                metric(total, reason, prior, size)

    def test_initialisation_preserves_history(self):
        with TemporaryDirectory() as tmp, patch.object(a, 'ROOT', Path(tmp)), \
                patch.object(sys, 'argv', ['acceptance.py', 'v0.9.24', '--init']):
            (Path(tmp) / 'docs').mkdir()
            a.main()
            path = Path(tmp) / 'docs/validation-v0.9.24.md'
            path.write_text('stay')
            with self.assertRaises(FileExistsError):
                a.main()
            self.assertEqual(path.read_text(), 'stay')
