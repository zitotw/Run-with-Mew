"""Production failures reproduced with an isolated runner and calendar."""
from datetime import date, datetime, timedelta
from unittest.mock import patch

from test_publication import RunnerCase, day, session, runner

daily, updates = runner.daily, runner.updates


class RegressionTest(RunnerCase):
    def generate(self, changes):
        return self.call('plan_generate', changes=changes, version=self.plan.s['version'], reason='test')

    def test_interrupted_move_resumes_only_after_calendar_reconciliation(self):
        key, = self.generate([session('Easy', day(1))])['changes']
        with patch.object(self.api, 'schedule_workout', side_effect=TimeoutError):
            self.assertEqual(self.generate([dict(id=key, date=day(2))])['pending'], 1)
        self.plan = runner.Plan(self.path)
        self.assertEqual(self.call('publish_pending')['pending'], 0)
        self.assertEqual(self.api.dates(), {101: day(2)})
        self.assertEqual(self.api.writes.count(('create', 101)), 1)

    def test_interrupted_move_preserves_other_workout(self):
        key, = self.generate([session('Easy', day(1))])['changes']
        with patch.object(self.api, 'schedule_workout', side_effect=TimeoutError):
            self.generate([dict(id=key, date=day(2))])
        self.api.schedule_workout(555, day(2))
        self.assertEqual(self.call('publish_pending')['pending'], 1)
        self.assertEqual(self.api.dates(), {555:day(2)})

    def test_late_upload_updates_advice_preserves_history(self):
        self.plan.s['daily'] = dict(enabled=True, hour=4, minute=0)
        clock = datetime.combine(date.today(), datetime.min.time()).replace(hour=4)
        with patch.object(updates, 'latest', return_value={'status':'up_to_date'}):
            first = daily.morning(self.plan, clock, runner.connect)
            self.api.activities = [dict(activityId=1, startTimeLocal=day(-1)+' 07:00:00',
                                        distance=6000, duration=1800)]
            latest = self.call('today_advice')
        self.assertEqual(latest['message']['yesterday']['recorded_km'], 6)
        self.assertEqual(self.call('briefing_history', full=True)['briefings'][-1]['message'], first['message'])
        self.assertEqual(self.call('training_review', focus='yesterday')['yesterday']['recorded_km'], 6)
        self.assertEqual(self.api.writes, [])

    def test_worker_does_not_consume_update_notice(self):
        first = date(2026, 12, 1)
        with patch.object(updates, 'latest', return_value=dict(status='available',latest='2.0.0',summary='test')) as fetch:
            updates.monthly_notice(self.plan, first)
            self.plan = runner.Plan(self.path)
            self.assertEqual(updates.pending_notice(self.plan)['version'], '2.0.0')
            self.call('confirm_update_notice', version='2.0.0', evidence='runner_acknowledged')
            self.assertIsNone(updates.pending_notice(self.plan))
            self.assertIsNone(updates.monthly_notice(self.plan, first + timedelta(days=31)))
            self.assertEqual(fetch.call_count, 2)

    def test_stale_or_omitted_version_cannot_replace_existing_profile(self):
        version = self.plan.s['version']
        self.call('runner_profile', version=version, availability='Sat')
        for args in ({}, {'version':version}):
            with self.assertRaises(runner.CoachError):
                self.call('runner_profile', availability='Fri', **args)
        self.assertEqual(self.plan.s['availability'], 'Sat')

    def test_manual_partial_suppresses_comparison_only_for_missing_metric(self):
        self.api.activities = [dict(activityId=1, startTimeLocal=day(-9)+' 07:00:00',
                                    distance=6000, duration=1800)]
        self.call('sync_runs')
        self.api.activities[0]['distance'] = None
        self.call('sync_runs', start=day(-9), end=day(-9))
        result = self.call('training_review', focus='recent_volume')
        self.assertIsNone(result['recorded_km_change'])
        self.assertEqual(result['weeks'][-2]['minutes'], 30)
        self.assertEqual(result['weeks'][-2]['cached_fields'], ['km'])

    def test_cross_date_requires_explicit_confirmation(self):
        key, = self.generate([session('Easy', day(3))])['changes']
        self.api.activities = [dict(activityId=1, startTimeLocal=day(-1)+' 07:00:00',
                                    distance=6000, duration=1800)]
        self.call('sync_runs')
        with self.assertRaises(runner.CoachError):
            self.call('match_runs', session_id=key, activity_ids=['1'])
        self.call('match_runs', session_id=key, activity_ids=['1'], cross_date_confirmed=True)
        self.assertEqual(self.plan.s['matches'][key], ['1'])

    def test_empty_generation_never_publishes_unrelated_queue(self):
        with patch.object(runner,'connect',side_effect=OSError):
            self.generate([session('Easy', day(3))])
        with self.assertRaises(runner.CoachError):
            self.generate([])
        self.assertEqual(self.api.writes, [])

    def test_delayed_chat_refreshes_and_keeps_original_snapshot(self):
        self.plan.s['daily']=dict(enabled=True,hour=4,minute=0)
        now=datetime.combine(date.today(),datetime.min.time()).replace(hour=4)
        with patch.object(updates,'latest',return_value=dict(status='up_to_date')):
            daily.morning(self.plan,now,runner.connect)
            self.api.activities=[dict(activityId=9,startTimeLocal=day(-1)+' 08:00:00',duration=1600,distance=5000)]
            result=daily.morning(self.plan,now.replace(hour=8),runner.connect,for_chat=True)
        self.assertEqual(result['message']['yesterday']['recorded_km'],5)
        snapshot=self.call('briefing_history', full=True)['briefings'][-1]
        self.assertEqual(snapshot['original']['yesterday']['activity_ids'],[])
        self.assertEqual(snapshot['message']['yesterday']['activity_ids'],['9'])

    def test_failed_recovery_is_bounded(self):
        key,=self.generate([session('Easy',day(1))])['changes']
        with patch.object(self.api,'schedule_workout',side_effect=TimeoutError) as write:
            self.generate([dict(id=key,date=day(2))])
            for _ in range(3):
                self.call('publish_pending')
            self.assertEqual(write.call_count,2)
        self.assertTrue(self.call('publication_status')['items'][0]['needs_review'])
