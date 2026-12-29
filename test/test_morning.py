from datetime import date, datetime, timedelta
import json
from pathlib import Path
import plistlib
from unittest.mock import Mock, patch

from test_publication import CalendarCase, day, runner, session

daily = runner.daily
MONDAY = datetime.fromisoformat('2026-12-28T04:00:00+08:00')


class MorningTest(CalendarCase):
    def setUp(self):
        super().setUp()
        self.plan.s['daily'] = dict(enabled=True, hour=4, minute=0)
        self.connect = Mock(return_value=self.api)
        release = patch.object(daily.updates, 'latest', return_value={'status':'up_to_date'})
        release.start()
        self.addCleanup(release.stop)

    def morning(self, at=MONDAY):
        return daily.morning(self.plan, at, self.connect)

    def test_monthly_hint_is_local_and_stops_after_success_or_retry_limit(self):
        root = self.path.parent
        today = date(2027, 1, 1)
        def due(day):
            return runner.notices.due(root, day, runner.updates.current_version())
        self.assertTrue(self.call('setup_status')['update_due'])
        self.assertFalse((root/'updates.json').exists())
        self.assertTrue(due(today))
        with patch.object(runner.updates, 'latest', return_value={'status':'unavailable'}) as lookup:
            for offset in range(4):
                when = today + timedelta(days=offset)
                self.assertTrue(due(when))
                runner.updates.monthly_notice(self.plan, when)
                self.assertFalse(due(when))
            self.assertFalse(due(today + timedelta(days=10)))
            self.assertEqual(lookup.call_count, 4)
        february = date(2027, 2, 1)
        self.assertTrue(due(february))
        runner.updates.monthly_notice(self.plan, february)
        self.assertFalse(due(february))

    def test_monthly_check_is_shared_across_hosts_restarts_and_new_year(self):
        first = datetime.fromisoformat('2026-12-01T04:00:00+08:00')
        self.plan.s['next_release_check'] = first.timestamp() + 86400  # previous daily cadence
        release = dict(status='available', latest='2.0.0', summary='New feature')
        with patch.object(daily.updates, 'latest', return_value=release) as lookup:
            self.plan.path.with_name('updates.json').write_text('{"month":"2026-11","done":true}')
            self.assertNotIn('release', self.morning(first - timedelta(days=1))['message'])
            lookup.assert_not_called()
            prepared = self.morning(first)['message']
            self.assertEqual(prepared['release']['version'], '2.0.0')
            self.plan = runner.Plan(self.path)
            self.assertIsNone(daily.updates.monthly_notice(self.plan, first.date()))
            self.assertEqual(self.morning(first)['message']['release'], prepared['release'])
            self.assertEqual(daily.morning(self.plan, first, self.connect, for_chat=True)['message']['release'],
                             prepared['release'])
            self.assertNotIn('release', self.morning(first + timedelta(days=1))['message'])
            lookup.assert_called_once()
            record = self.plan.s['briefing_delivery'][str(first.date())]
            daily.confirm_delivery(self.plan, str(first.date()), record['id'], 'host_receipt')
            self.assertNotIn('release', self.morning(first.replace(year=2027, month=1))['message'])
            self.assertEqual(lookup.call_count, 2)

    def test_failed_lookup_retries_next_day_and_resets_monthly(self):
        with patch.object(daily.updates, 'latest', return_value={'status':'unavailable'}) as lookup:
            for check_date in (date(2027, 1, 31), date(2027, 2, 1), date(2027, 2, 1), date(2027, 2, 2)):
                self.assertIsNone(daily.updates.monthly_notice(runner.Plan(self.path), check_date))
            self.assertEqual(lookup.call_count, 3)
            daily.updates.monthly_notice(runner.Plan(self.path), date(2027, 3, 1))
            self.assertEqual(lookup.call_count, 4)

    def test_monday_presentation_is_not_a_change_but_new_feedback_is(self):
        self.plan.s['sessions'] = {'a': session('Easy', '2026-12-28', 25, id='a', removed=False)}
        self.plan.s['history'] = [dict(changes={'a': self.plan.s['sessions']['a']}, reason='Base',
                                       sources=['example'])]
        self.plan.s['week_plans'] = {'2026-12-28': [dict(goal='Easy', days=[
            dict(date='2026-12-28'), dict(date='2026-12-29')])]}
        self.plan.s['feedback'] = [dict(date='2026-12-23', note='old')]
        self.plan.s['method'] = dict(name='Training')
        day = MONDAY.date()
        run = dict(date=str(day), activity_sync='ok', review_status='ready')
        self.plan.s.update(morning_run=run, sync='ok')
        saved = daily.briefing_facts(self.plan, day, run)
        original = json.dumps(saved, sort_keys=True)
        self.plan.s['briefings'] = {str(day): saved}
        daily.platform_policy.delivery_table(self.plan.s, create=True)[str(day)] = dict(id='read')

        def compare():
            facts = daily.decision_facts(self.plan, day)
            shared = daily.daily_decision.for_briefing(self.plan, facts, saved)
            with patch.object(daily, 'import_morning_activities', return_value=(run.copy(), None)):
                result = daily.today_advice(self.plan, MONDAY, self.connect, seen='read')
            return shared, result

        shared, result = compare()
        self.assertNotIn('current', shared)
        self.assertEqual(result['status'], 'unchanged')
        self.plan.s['feedback'].append(dict(date=str(day), note='new'))
        shared, result = compare()
        self.assertEqual(set(shared['current']), {'runner_context'})
        self.assertEqual(result['changed_since_briefing'], ['runner_context'])
        self.assertEqual(result['changes']['runner_context']['recent'][0]['note'], 'new')
        self.assertEqual(json.dumps(saved, sort_keys=True), original)
        self.assertEqual(len(saved['schedule']), 7)

    def test_monday_is_one_message_with_seven_dates_across_year_boundary(self):
        scheduled = session('輕鬆跑', '2026-12-28', 25, id='a', removed=False)
        scheduled['steps'].append(dict(kind='run', unit='meters', value=1000, pace=[360, 390]))
        self.plan.s['sessions'] = {'a': scheduled,
                                   'b': session('長跑', '2027-01-03', 65, id='b', removed=False),
                                   'c': session('已取消的跑步', '2026-12-31', 30, id='c', removed=True)}
        result = self.morning()
        message = result['message']
        self.assertTrue(result['includes_week'])
        week = message['schedule']
        self.assertEqual(len(week),7)
        self.assertEqual(week[0]['session']['name'],'輕鬆跑')
        self.assertEqual(week[0]['session']['steps'],scheduled['steps'])
        self.assertEqual(week[-1]['date'],'2027-01-03')
        self.assertEqual(week[-1]['session']['name'],'長跑')
        self.assertIsNone(week[3]['session'])
        self.assertEqual(message['previous_calendar_week']['start'],'2026-12-21')
        self.assertFalse(self.plan.s['races'])

    def test_daily_repeat_after_worker_restart_reuses_success_then_next_day_refreshes(self):
        self.call('sync_runs')  # An earlier manual sync must not suppress the morning run.
        first = self.morning()
        self.plan = runner.Plan(self.path)
        second = self.morning(MONDAY.replace(hour=7))
        self.assertEqual(first, second)
        self.connect.assert_called_once()
        tuesday = self.morning(MONDAY + timedelta(days=1))
        self.assertFalse(tuesday['includes_week'])
        self.assertNotIn('previous_calendar_week', tuesday['message'])
        self.assertEqual(len(tuesday['message']['schedule']),1)
        self.assertEqual(self.connect.call_count, 2)
        entries = self.call('briefing_history', start='2026-12-28', days=2, full=True)['briefings']
        self.assertEqual([row['message'] for row in entries], [first['message'], tuesday['message']])
        self.assertEqual(self.call('briefing_history', start='2026-12-27', days=1)['briefings'], [])

    def test_history_defaults_to_today_without_falling_back_or_exposing_old_text(self):
        self.plan.s['briefings'] = {day(-1): 'earlier text'}
        self.assertEqual(self.call('briefing_history'), dict(start=day(0), end=day(0), briefings=[]))
        self.plan.s['briefings'][day(0)] = 'legacy text'
        result = self.call('briefing_history')
        self.assertEqual(result['briefings'], [dict(date=day(0), summary={'format':'legacy_text'})])
        self.assertEqual(self.call('briefing_history', full=True)['briefings'],
                         [dict(date=day(0), message='legacy text')])
        for args in (dict(full='false'), dict(full=1), dict(days=0), dict(days=32)):
            with self.assertRaises(runner.CoachError):
                self.call('briefing_history', **args)

    def test_history_summarizes_only_the_requested_days_without_altering_snapshots(self):
        key = '2026-12-28'
        self.plan.s['sessions']['a'] = session('Easy', key, 25, id='a', removed=False)
        self.plan.s['sessions']['b'] = session('Later', '2027-01-03', id='b', removed=False)
        snapshot = self.morning()['message']
        self.plan.s['original_briefings'] = {key: {'feedback':'private original'}}
        self.plan.save()
        before = self.path.read_bytes()
        row, = self.call('briefing_history', start=key, days=7, include_delivery=True)['briefings']
        self.assertEqual(row['date'], key)
        self.assertEqual(row['summary']['plan'], dict(name='Easy', seconds=1500))
        self.assertEqual(row['summary']['sync'], 'ok')
        self.assertEqual(row['delivery'], {'status':'generated'})
        self.assertNotIn('message', row)
        self.assertNotIn('original', row)
        self.assertNotIn('Later', json.dumps(row))
        self.assertNotIn('private original', json.dumps(row))
        complete, = self.call('briefing_history', start=key, full=True)['briefings']
        self.assertEqual(complete['message'], snapshot)
        self.assertEqual(complete['original'], {'feedback':'private original'})
        self.assertEqual(self.path.read_bytes(), before)

    def test_history_keeps_skips_and_unknowns_separate_and_limits_payload(self):
        self.plan.s['briefings'] = {
            day(i): dict(sync='failed', review_status='sync_unavailable',
                         schedule=[dict(date=day(i), skipped=i == 0, session=None)],
                         yesterday=dict(status='no_matching_record', activity_ids=[], recorded_km=0),
                         feedback=['sensitive note' * 200], yesterday_runs=[{'id':'sensitive id'}])
            for i in range(-31, 1)
        }
        for days in (7, 31):
            result = self.call('briefing_history', days=days)
            rows = result['briefings']
            self.assertEqual([r['date'] for r in rows], [day(i) for i in range(1-days, 1)])
            self.assertEqual(rows[-1]['summary']['plan'], {'status':'runner_confirmed_skip'})
            self.assertEqual(rows[0]['summary']['plan'], {'status':'unknown'})
            self.assertEqual(rows[0]['summary']['yesterday'], {'status':'no_matching_record'})
            self.assertEqual(rows[0]['summary']['sync'], 'failed')
            self.assertNotIn('sensitive', json.dumps(result))
            self.assertLess(len(json.dumps(result)), len(json.dumps(self.call('briefing_history', days=days, full=True))) / 5)

    def test_failed_sync_reports_local_plan_and_a_retry_updates_the_same_day(self):
        self.plan.s['sessions']['a'] = session('輕鬆跑', '2026-12-28', id='a', removed=False)
        self.connect.side_effect = [TimeoutError(), self.api]
        result = self.morning()
        self.assertEqual(result['sync'], 'failed')
        self.assertEqual(result['message']['schedule'][0]['session']['name'], '輕鬆跑')
        self.assertEqual(result['message']['quality']['sync'],'failed')
        self.assertEqual(self.plan.s['sync'], 'failed')
        self.assertEqual(self.morning()['sync'], 'ok')
        self.assertEqual(len(self.plan.s['briefings']), 1)
        self.assertEqual(self.plan.s['briefings']['2026-12-28']['sync'],'ok')

    def test_disabled_and_early_have_no_side_effects(self):
        self.assertEqual(self.morning(MONDAY.replace(hour=3, minute=59)), {'status':'not_due'})
        self.plan.s['daily']['enabled'] = False
        self.assertEqual(self.morning(), {'status':'disabled'})
        self.connect.assert_not_called()
        self.assertNotIn('briefings', self.plan.s)

    def test_sync_only_keeps_recovery_and_never_starts_a_briefing(self):
        self.plan.bind(self.api)
        self.plan.s['daily'].update(enabled=False, background_sync=True)
        self.assertEqual(daily.morning(self.plan, MONDAY, self.connect, for_chat=True)['status'], 'disabled')
        self.connect.assert_not_called()
        with patch.object(self.plan, 'review') as review:
            for _ in range(2):
                self.assertEqual(self.morning(), {'status':'sync_only', 'sync':'ok'})
            review.assert_not_called()
        self.connect.assert_called_once()
        saved = runner.Plan(self.path).s
        self.assertEqual(saved['morning_run']['recovery']['date'], str(MONDAY.date()))
        self.assertEqual(len(saved['daily_review']['weeks']), 4)
        self.assertNotIn('briefings', saved)
        self.assertNotIn('briefing_delivery', saved)
        self.assertFalse(self.api.writes)

    def test_today_only_omits_week_and_detects_changes_without_new_runs(self):
        self.morning()
        self.api.get_stats = Mock(return_value={'restingHeartRate':61})
        self.call('runner_feedback', date=str(MONDAY.date()), scope='constraint', note='avoid hills')
        result = daily.today_advice(self.plan, MONDAY, self.connect)
        self.assertNotIn('previous_calendar_week', result['message'])
        self.assertEqual(len(result['message']['schedule']), 1)
        self.assertNotIn('schedule', result['changed_since_briefing'])
        self.assertIn('today_recovery', result['changed_since_briefing'])
        self.assertIn('runner_context', result['changed_since_briefing'])
        self.assertEqual(json.dumps(result).count('avoid hills'), 1)

    def test_review_failure_preserves_import_and_retries_locally_after_restart(self):
        self.api.activities = [dict(activityId=11, startTimeLocal=day(0)+' 07:00:00',
                                    distance=4000, duration=1800)]
        with patch.object(self.plan, 'local_stats', side_effect=KeyError('local fixture')):
            first = self.morning()
        self.assertEqual(first['sync'], 'ok')
        self.assertEqual(first['message']['review_status'], 'failed')
        self.assertIn('本機', first['message']['review_reason'])
        self.assertIsNone(first['message']['reason'])
        self.plan = runner.Plan(self.path)
        self.assertIn('11', self.plan.s['runs'])
        self.assertEqual(self.plan.s['query_attempt']['status'], 'ok')
        retry = self.morning()
        self.assertEqual(retry['message']['review_status'], 'ready')
        self.connect.assert_called_once()

    def test_manual_sync_is_independent_of_local_review(self):
        with patch.object(self.plan, 'review', side_effect=ValueError('local fixture')) as review:
            response = self.call('sync_runs')
        self.assertEqual(response['sync'], 'ok')
        review.assert_not_called()
        self.assertNotIn('retry_with', response)
        self.assertEqual(runner.Plan(self.path).s['sync'], 'ok')

    def test_calendar_calculation_failure_still_reports_schedule_and_sync(self):
        self.plan.s['sessions']['a'] = session('Easy', '2026-12-28', id='a', removed=False)
        with patch.object(daily, 'calendar_context', side_effect=ValueError('local fixture')):
            message = self.morning()['message']
        self.assertEqual(message['review_status'], 'failed')
        self.assertEqual(message['quality']['sync'], 'ok')
        self.assertEqual(message['schedule'][0]['session']['name'], 'Easy')
        self.assertNotIn('previous_calendar_week', message)
        self.assertIn('previous_calendar_week', self.morning()['message'])
        self.connect.assert_called_once()

    def test_morning_processes_today_first_without_repeating_calendar_writes(self):
        self.call('runner_profile', availability='any')
        changes = [session('Easy', day(n)) for n in range(7, -1, -1)]
        draft = self.call('plan_preview', save_draft=True, version=self.plan.s['version'], reason='test', changes=changes)
        self.plan.adopt(draft['preview']['key'])
        at = datetime.combine(date.today(), MONDAY.timetz())
        first = self.morning(at)
        self.assertIn(day(0), self.api.dates().values())
        self.assertEqual(first['pending'], 3)
        writes = self.api.writes.copy()
        self.morning(at)
        self.assertEqual(self.api.writes, writes)

    def test_transient_failure_and_lost_ack_retry_without_duplicate(self):
        self.call('runner_profile', availability='any')
        draft = self.call('plan_preview', save_draft=True, version=self.plan.s['version'], reason='fixture',
                          changes=[session('Easy', day(0))])
        self.plan.adopt(draft['preview']['key'])
        at = datetime.combine(date.today(), MONDAY.timetz())
        with patch.object(self.api, 'get_scheduled_workouts', side_effect=TimeoutError):
            self.assertEqual(self.morning(at)['pending'], 1)
        self.assertEqual(self.plan.s['daily_review']['delivery']['retry'], 'retry')
        self.api.lose_reply = 'create'
        self.assertEqual(self.morning(at)['pending'], 1)
        self.assertEqual(self.plan.s['daily_review']['delivery']['retry'], 'reconcile')
        self.plan = runner.Plan(self.path)
        self.assertEqual(self.morning(at)['pending'], 0)
        self.assertEqual(self.api.writes, [('create', 101), ('schedule', 101)])

    def test_chat_filters_cached_recovery_after_sensor_exclusion(self):
        self.api.get_stats = Mock(return_value={'restingHeartRate': 51})
        self.api.get_hrv_data = Mock(return_value={'hrvSummary': {'lastNightAvg': 46}})
        self.assertIn('resting_hr', self.morning()['message']['today_recovery']['values'])
        self.call('sensor_quality', sensor='hr', status='excluded')
        fresh = daily.morning(self.plan, MONDAY, self.connect, for_chat=True)
        recovery = fresh['message']['today_recovery']
        self.assertFalse({'resting_hr', 'hrv'} & recovery['values'].keys())
        self.assertTrue({'resting_hr', 'hrv'} <= set(recovery['missing']))

    def test_publication_opt_out_still_imports_runs(self):
        self.plan.s['auto'] = False
        with patch.object(self.plan, 'flush') as flush:
            self.assertEqual(self.morning()['sync'], 'ok')
            flush.assert_not_called()

    def test_two_entry_points_share_one_morning_in_either_order(self):
        with patch.object(runner, 'datetime') as clock, patch.object(runner, 'connect', self.connect):
            clock.now.return_value.astimezone.return_value = MONDAY
            self.assertEqual(self.call('daily_tick')['message'], self.call('morning_briefing')['message'])
            clock.now.return_value.astimezone.return_value = MONDAY + timedelta(days=1)
            self.assertEqual(self.call('morning_briefing')['message'], self.call('daily_tick')['message'])
            self.assertEqual(self.connect.call_count, 2)

    def test_interrupted_chat_recovers_snapshot_without_republishing(self):
        first=daily.morning(self.plan,MONDAY,self.connect,for_chat=True)
        self.plan=runner.Plan(self.path)
        late=MONDAY+timedelta(minutes=6)
        pending=daily.morning(self.plan,late,self.connect,for_chat=True)
        self.assertEqual(pending['status'],'delivery_unconfirmed')
        again=daily.morning(self.plan,late,self.connect,for_chat=True,resume_after=pending['attempt_id'])
        self.assertEqual((again['status'],again['delivery_id'],again['message']),
                         ('ready',first['delivery_id'],first['message']))
        duplicate=daily.morning(self.plan,late,self.connect,for_chat=True,resume_after=pending['attempt_id'])
        self.assertEqual(duplicate['status'],'delivery_pending')
        self.assertEqual(first['message'],duplicate['message'])
        with self.assertRaises(runner.CoachError):
            daily.confirm_delivery(self.plan,first['date'],'incorrect','host_receipt')
        daily.confirm_delivery(self.plan,first['date'],first['delivery_id'],'runner_acknowledged')
        self.assertEqual(daily.morning(self.plan,late,self.connect,for_chat=True)['status'],'already_reported')
        self.connect.assert_called_once()

    def test_dated_recovery_and_distinct_delivery_reports(self):
        d = str(MONDAY.date())
        self.api.get_sleep_data = Mock(return_value={'dailySleepDTO':{'calendarDate':d,'sleepTimeSeconds':24000}})
        self.api.get_stats = Mock(return_value={'calendarDate':'2000-01-01','restingHeartRate':60})
        self.api.get_hrv_data = Mock(return_value=None)
        result=daily.morning(self.plan,MONDAY,self.connect,for_chat=True)
        recovery=result['message']['today_recovery']
        self.assertEqual(recovery,dict(date=d,values={'sleep_seconds':24000},missing=['resting_hr','hrv']))
        for fetch in (self.api.get_sleep_data,self.api.get_stats,self.api.get_hrv_data):
            fetch.assert_called_once_with(d)
        for evidence, status in [('host_receipt','host_reported_posted'),('runner_acknowledged','runner_acknowledged')]:
            daily.confirm_delivery(self.plan,d,result['delivery_id'],evidence)
            row=daily.history(self.plan,d,1,True)['briefings'][0]
            self.assertEqual(row['delivery']['status'],status)

    def test_worker_can_retry_sync_without_changing_prepared_chat(self):
        self.connect.side_effect=[TimeoutError(),self.api]
        chat=daily.morning(self.plan,MONDAY,self.connect,for_chat=True)
        self.assertEqual(chat['sync'],'failed')
        self.assertEqual(self.morning()['sync'],'ok')
        row=daily.history(self.plan,chat['date'],1,include_delivery=True,full=True)['briefings'][0]
        self.assertEqual(row['message'],chat['message'])
        self.assertEqual(row['delivery'],dict(status='generated',delivery_id=chat['delivery_id']))

    def test_legacy_retrieval_is_not_a_receipt(self):
        snapshot=self.morning()['message']
        self.plan.s['chat_briefing_dates']=[str(MONDAY.date())]
        self.plan.save()
        result=daily.morning(self.plan,MONDAY,self.connect,for_chat=True)
        self.assertEqual((result['status'],result['message']),('delivery_unconfirmed',snapshot))
        self.connect.assert_called_once()

    def test_launch_agent_and_chat_task_use_one_daily_schedule(self):
        home = self.path.parent
        with patch.object(Path, 'home', return_value=home), patch.object(daily.subprocess, 'run') as launch:
            launch.return_value.returncode = 0
            self.plan.s.pop('daily')
            self.assertEqual(self.call('set_daily_sync', initial_setup=True)['status'], 'needs_language')
            config = self.call('set_daily_sync', initial_setup=True, language='zh-Hant')
            plist = home / 'Library/LaunchAgents' / f'{daily.LABEL}.plist'
            job = plistlib.loads(plist.read_bytes())
            self.assertEqual(job['StartCalendarInterval'], {'Hour':4, 'Minute':0})
            self.assertNotIn('RunAtLoad', job)
            self.assertEqual(job['ProgramArguments'][-1], 'daily_tick')
            self.assertTrue(Path(job['ProgramArguments'][-2]).is_file())
            task = config['chat_task']
            self.assertEqual((task['action'], task['frequency'], task['time']),
                             ('create_or_update', 'daily', '04:00'))
            changed = self.call('set_daily_sync', hour=6, minute=15)['chat_task']
            self.assertEqual(changed['name'], task['name'])
            self.assertEqual(changed['time'], '06:15')
            resumed_setup = self.call('set_daily_sync', initial_setup=True, language='en')
            self.assertEqual(resumed_setup['chat_task'], changed)
            paused = self.call('set_daily_sync', enabled=False)['chat_task']
            self.assertEqual((paused['name'], paused['action']), (task['name'], 'pause'))
            again = self.call('set_daily_sync', initial_setup=True, language='en')
            self.assertFalse(again['enabled'])
            self.assertNotIn('chat_task', again)
            self.assertTrue(plist.exists())
            self.assertTrue(again['background_sync'])
