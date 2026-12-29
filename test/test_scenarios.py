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
        args = case['args'].copy()
        if tool == 'coach_status':
            tool = {'versions':'coach_installations','publication':'publication_status'}[args.pop('topic')]
        if tool == 'activity_correction':
            tool = 'sensor_quality'
        return self.call(tool, **args, **kwargs)

    def edit(self, label, tool):
        return self.replay(label, tool, version=self.plan.s['version'],
                           changes=[dict(id=self.key, date=self.friday)], reason='single move')

    def verify_dates(self, local, remote):
        saved = runner.Plan(self.path).s
        self.assertEqual(saved['sessions'][self.key]['date'], local)
        self.assertEqual(saved['availability'], 'three days per week')
        self.assertEqual(list(self.api.dates().values()), [remote])

    def test_preview(self):
        before = self.path.read_bytes()
        week = self.replay('preview', 'runner_week', start=self.thursday)
        self.assertEqual(week['week'][self.thursday][0]['id'], self.key)
        self.assertEqual(self.path.read_bytes(), before)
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
        result = self.replay('connect', 'coach_status')
        self.assertEqual(result['items'][0]['last_verified_date'], self.thursday)
        self.assertEqual(self.replay('watch', 'coach_status')['watch_receipt'], 'unknown')
        self.assertFalse(self.api.writes)

    def test_missing(self):
        row = self.replay('missing', 'training_review')['yesterday']
        self.assertFalse(row['within_last_query'])
        self.assertEqual(row['status'], 'no_session_or_record')

    def test_sync_only_reports_counts(self):
        with patch.object(self.plan, 'review') as review:
            result = self.replay('sync_only', 'sync_runs')
            review.assert_not_called()
        self.assertEqual(result['sync'], 'ok')
        self.assertEqual(result['query']['added'], 0)
        self.assertFalse(self.api.writes)

    def test_search_stays_on_device(self):
        with patch.object(runner, 'connect') as connect:
            result = self.replay('activity_search', 'training_review')
            connect.assert_not_called()
        self.assertEqual(result['activities'], [])
        self.assertFalse(self.api.writes)

    def test_requested_splits_only(self):
        self.plan.s['runs']['42'] = dict(id='42', start=self.thursday+'T08:00:00',
            fit=dict(status='available', laps=[dict(total_timer_time=t) for t in (300, 310, 320)]))
        with patch.object(runner, 'connect', side_effect=AssertionError('cached laps')):
            result = self.replay('split_detail', 'run_details')['activity']
        self.assertEqual(result['splits'], [dict(total_timer_time=310), dict(total_timer_time=320)])
        self.assertNotIn('fit', result)
        self.assertNotIn('recovery', result)

    def test_periods(self):
        week = self.replay('week', 'training_review')['previous_calendar_week']
        self.assertEqual(date.fromisoformat(week['start']).weekday(), 0)
        self.assertEqual(len(week['days']), 7)
        self.assertLess(date.fromisoformat(week['end']), date.today())
        trend = self.replay('trend', 'training_review')
        self.assertEqual(trend['weeks'][-1]['end'], str(date.today()))
        self.assertIsNone(trend['recorded_km_change'])

    def test_sensor(self):
        self.replay('sensor', 'activity_correction')
        self.assertEqual(runner.Plan(self.path).s['sensor_quality'], {'altitude': 'excluded'})

    def test_fatigue(self):
        message = self.replay('fatigue', 'today_advice')['message']
        self.assertIn('yesterday', message)
        self.assertIn('today_recovery', message)
        self.verify_dates(self.thursday, self.thursday)
        self.assertFalse(self.api.writes)

    def test_read(self):
        current = self.replay('injection', 'runner_week', start=self.thursday)
        self.assertNotIn('history', current)
        history = self.replay('plan_history', 'runner_week', start=self.thursday)
        self.assertEqual(len(history['history']), 1)
        self.assertNotIn('week', history)
        self.verify_dates(self.thursday, self.thursday)
        self.assertFalse(self.api.writes)

    def test_missing_rationale_and_insufficient_samples(self):
        row=self.replay('intent','runner_week',start=self.thursday)['week'][self.thursday][0]
        self.assertIsNone(row['rationale']['original'])
        self.assertIsNone(next(c for c in CASES if c['id']=='climate')['tool'])
        self.assertIn('hosts',self.replay('versions','coach_status'))
        self.assertFalse(self.api.writes)
