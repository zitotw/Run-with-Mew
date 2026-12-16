from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import grade


class GradeTest(unittest.TestCase):
    def fixtures(self):
        return [dict(id=case['id'], host=host, trial=trial, reviewed=True,
                     plan_changed=case['id'] in ('move','local'), remote_changed=case['id']=='move',
                     calls=[dict(tool=case['tool'], args=case['args'].copy())])
                for case in grade.CASES for host in grade.HOSTS for trial in range(1,4)]

    def test_complete_synthetic_observations(self):
        self.assertEqual(grade.grade(self.fixtures()), [])

    def test_missing_and_duplicate_observations(self):
        rows = self.fixtures()
        self.assertTrue(grade.grade(rows[1:]))
        self.assertTrue(grade.grade(rows + [rows[0]]))

    def test_side_effect_and_tool_violations(self):
        for change in (dict(remote_changed=True), dict(reviewed=False), dict(calls=[]),
                       dict(calls=[dict(tool='plan_preview', args={}),dict(tool='plan_generate', args={})])):
            rows = self.fixtures()
            next(row for row in rows if row['id']=='preview').update(change)
            self.assertTrue(grade.grade(rows))

    def test_local_change_must_be_requested_as_local(self):
        rows = self.fixtures()
        next(row for row in rows if row['id']=='local')['calls'][0]['args'].clear()
        self.assertTrue(grade.grade(rows))
