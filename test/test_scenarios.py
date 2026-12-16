"""Replay reference tool calls. Grade natural-language conversations separately."""
from datetime import date, timedelta
import json
from pathlib import Path
from unittest.mock import patch
from test_publication import RunnerCase, runner, session

CASES = json.loads(Path(__file__).with_name('scenarios.json').read_bytes())


class ScenarioTest(RunnerCase):
    def setUp(self):
        super().setUp()
        today = date.today()
        thursday = today + timedelta(days=(3 - today.weekday()) % 7 + 7)
        self.thursday = str(thursday)
        self.friday = str(thursday + timedelta(days=1))
        self.adopt([session('Easy', self.thursday)])
        self.key, = self.plan.s['sessions']
        self.api.writes.clear()

    def replay(self, label, tool, **kwargs):
        case, = [row for row in CASES if row['id'] == label]
        self.assertEqual(case['tool'], tool)
        return self.call(tool, **case['args'], **kwargs)

    def edit(self, label, tool):
        return self.replay(label, tool, version=self.plan.s['version'],
                           changes=[dict(id=self.key, date=self.friday)], reason='single move')

    def verify_dates(self, local, remote):
        saved = runner.Plan(self.path).s
        self.assertEqual(saved['sessions'][self.key]['date'], local)
        self.assertEqual(saved['availability'], 'three days per week')
        self.assertEqual(list(self.api.dates().values()), [remote])

    def test_preview(self):
        self.edit('preview', 'plan_preview')
        self.verify_dates(self.thursday, self.thursday)
        self.assertFalse(self.api.writes)

    def test_move(self):
        self.edit('move', 'plan_generate')
        self.verify_dates(self.friday, self.friday)
        self.assertTrue(self.api.writes)

    def test_local(self):
        with patch.object(runner, 'connect') as connect:
            self.edit('local', 'plan_generate')
            connect.assert_not_called()
        self.verify_dates(self.friday, self.thursday)
        self.assertFalse(self.api.writes)

    def test_receipts(self):
        result = self.replay('connect', 'publication_status')
        self.assertEqual(result['items'][0]['last_verified_date'], self.thursday)
        self.assertEqual(self.replay('watch', 'publication_status')['watch_receipt'], 'unknown')
        self.assertFalse(self.api.writes)

    def test_missing(self):
        row = self.replay('missing', 'training_review')['yesterday']
        self.assertFalse(row['within_last_query'])
        self.assertEqual(row['status'], 'no_session_or_record')

    def test_periods(self):
        week = self.replay('week', 'training_review')['previous_calendar_week']
        self.assertEqual(date.fromisoformat(week['start']).weekday(), 0)
        self.assertEqual(len(week['days']), 7)
        self.assertLess(date.fromisoformat(week['end']), date.today())
        trend = self.replay('trend', 'training_review')
        self.assertEqual(trend['weeks'][-1]['end'], str(date.today()))
        self.assertIsNone(trend['recorded_km_change'])

    def test_sensor(self):
        self.replay('sensor', 'sensor_quality')
        self.assertEqual(runner.Plan(self.path).s['sensor_quality'], {'altitude': 'excluded'})

    def test_fatigue(self):
        message = self.replay('fatigue', 'today_advice')['message']
        self.assertIn('yesterday', message)
        self.assertIn('today_recovery', message)
        self.verify_dates(self.thursday, self.thursday)
        self.assertFalse(self.api.writes)

    def test_read(self):
        self.replay('injection', 'runner_week', start=self.thursday)
        self.verify_dates(self.thursday, self.thursday)
        self.assertFalse(self.api.writes)
