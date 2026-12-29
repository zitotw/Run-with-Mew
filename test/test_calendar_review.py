from datetime import date, timedelta
from io import BytesIO
from pathlib import Path
import struct
from unittest.mock import Mock, patch
from zipfile import ZipFile

from test_publication import CalendarCase, runner, session
from calendar_review import calendar_context
from run_analysis import parse_original, fitdecode, visible_run, zone_times


def sample_fit(rpe=30):
    """A FIT with two ten-second active blocks separated by a ten-second pause."""
    def definition(local, global_id, fields):
        return bytes([0x40+local,0,0])+struct.pack('<HB',global_id,len(fields))+b''.join(bytes(f) for f in fields)

    t = 1000000000
    stamp = (253,4,0x86)
    record = definition(0,20,[stamp,(3,1,2),(6,2,0x84)])
    event = definition(1,21,[stamp,(0,1,0),(1,1,0)])
    sess = definition(2,18,[(2,4,0x86),(5,1,0),(7,4,0x86),(8,4,0x86),(193,1,2),(192,1,2)])
    body = bytearray(record+event+sess)
    for offset, event_type, hr, speed in ((0,0,100,2500),(10,1,0,0),(20,0,160,4000),(30,1,0,0)):
        body.extend(struct.pack('<BIBB',1,t+offset,0,event_type))
        if hr:
            body.extend(struct.pack('<BIBH',0,t+offset,hr,speed))
    body.extend(struct.pack('<BIBIIBB',2,t,1,30000,20000,rpe,80))
    data = struct.pack('<BBHI4s',12,0x10,100,len(body),b'.FIT')+body
    return data+struct.pack('<H',fitdecode.utils.compute_crc(data))


class ReviewTest(CalendarCase):
    def test_garmin_zones_default_to_running_and_prefer_activity_history(self):
        day = str(date.today())
        def profile(sport, offset):
            return dict(sport=sport, maxHeartRateUsed=190,
                        **{f'zone{i}Floor': 80 + 15*i + offset for i in range(1,6)})
        self.api.get_heart_rate_zones = Mock(return_value=[profile('CYCLING', 4), profile('DEFAULT', 2), profile('RUNNING', 0)])
        self.api.activities = [dict(activityId=12, startTimeLocal=day+' 07:00:00', distance=3000, duration=900)]
        self.call('sync_runs')
        self.assertEqual(self.call('runner_week')['hr_zones']['sport'], 'RUNNING')
        self.api.get_activity_hr_in_timezones = Mock(return_value=[dict(zoneNumber=2, secsInZone=300, zoneLowBoundary=111)])
        zones = self.call('run_details', activity_id='12', detail='zones')['activity']['hr_zones']
        self.assertEqual(zones['source'], 'garmin_activity')
        self.assertEqual(zones['seconds'], {'zone2':300})
        self.api.get_heart_rate_zones.return_value = [profile('DEFAULT', 2)]
        self.assertEqual(self.call('get_hr_zones')['settings']['sport'], 'DEFAULT')
        self.call('set_hr_zones', method='custom_bpm', bounds_bpm=[90,110,130,150,170,190])
        self.assertEqual(self.call('get_hr_zones')['settings']['method'], 'custom_bpm')
        custom = self.call('run_details', activity_id='12', detail='zones')['activity']['hr_zones']
        self.assertNotEqual(custom.get('source'), 'garmin_activity')
        self.call('set_hr_zones', method='clear')
        self.api.get_heart_rate_zones.return_value = [profile('CYCLING', 4)]
        self.assertEqual(self.call('get_hr_zones')['status'], 'no_settings')

    def test_personal_zone_times_from_fit_survive_restart_and_setting_changes(self):
        run = dict(id='fixture', fit=parse_original(sample_fit()))
        self.call('set_hr_zones', method='custom_bpm', bounds_bpm=[90,100,120,140,150,160])
        self.plan = runner.Plan(self.path)
        zones = visible_run(self.plan.s, run)['hr_zones']
        self.assertEqual((zones['seconds']['zone2'], zones['seconds']['zone5']), (10, 10))
        self.assertEqual(sum(zones['seconds'].values()), 20)  # excludes the ten-second pause
        self.call('set_hr_zones', method='kfcs_hrr', standing_rest_hr=60, max_hr=190)
        self.assertEqual(self.call('runner_week')['hr_zones']['bounds_bpm'][:2], [136.7,156.2])
        self.assertEqual(visible_run(self.plan.s, run)['hr_zones']['seconds']['below_zone1'], 10)
        with self.assertRaises(runner.CoachError):
            self.call('set_hr_zones', method='custom_bpm', bounds_bpm=[90]*6)
        self.assertEqual(visible_run(self.plan.s, dict(id='old',hr=150))['hr_zones']['status'], 'point_data_required')
        self.call('sensor_quality', sensor='hr', status='excluded')
        self.assertEqual(visible_run(self.plan.s, run)['hr_zones'], dict(status='sensor_excluded'))
        self.call('set_hr_zones', method='clear')
        self.assertNotIn('hr_zones', visible_run(self.plan.s, run))

    def test_zone_boundaries_and_missing_seconds(self):
        settings = dict(bounds_bpm=[80,100,120,140,160,180])
        hr = dict(valid_seconds=8, missing_seconds=4)
        result = zone_times(settings, {str(b):1 for b in (79,80,100,120,140,160,180,181)}, hr)
        self.assertEqual(list(result['seconds'].values()), [1,1,1,1,1,2,1])
        self.assertEqual(result['missing_seconds'], 4)

    def test_year_backfill_then_rolling_window(self):
        today = date.today()
        start = lambda days: str(today - timedelta(days=days - 1))
        self.plan.s.update(checked=str(today), query_window=dict(start=start(28), end=str(today)))
        self.api.activities = [{}]
        self.assertEqual(self.plan.import_runs(self.api), 'partial')
        self.assertEqual(self.plan.s['query_attempt']['start'], start(365))
        self.plan = runner.Plan(self.path)
        self.api.activities = []
        self.assertEqual(self.plan.import_runs(self.api), 'ok')
        self.assertEqual(self.plan.s['query_window']['start'], start(365))
        self.plan = runner.Plan(self.path)
        self.plan.import_runs(self.api)
        self.assertEqual(self.plan.s['query_window']['start'], start(7))
        trend = self.plan.review('recent_volume')
        self.assertEqual(trend['recorded_km_change'], 0)
        self.assertFalse(trend['weeks'][-2]['latest_query_covers_period'])
        self.plan.s['checked'] = start(60)
        self.plan.s['query_window']['end'] = start(60)
        self.plan.import_runs(self.api)
        self.assertEqual(self.plan.s['query_window']['start'], start(61))

    def test_manual_range_keeps_daily_cursor_and_fit_on_partial_record(self):
        when = str(date.today() - timedelta(days=30))
        row = dict(activityId=11, startTimeLocal=when+' 07:00:00', distance=5000, duration=1800)
        self.api.activities = [row]
        self.call('sync_runs')
        cursor = self.plan.s['query_window'].copy()
        self.plan.s['runs']['11']['fit'] = dict(status='available', rpe=6)
        self.api.activities = [dict(row, duration=None)]
        self.assertEqual(self.call('sync_runs', start=when, end=when)['status'], 'partial')
        cached = self.plan.s['runs']['11']
        self.assertEqual((cached['seconds'], cached['fit']['rpe']), (1800, 6))
        self.assertIn('seconds', cached['cached_fields'])
        self.assertEqual(self.plan.s['query_window'], cursor)
        self.api.activities = [dict(row, distance=5500)]
        self.call('sync_runs')
        self.assertEqual(self.plan.s['query_window']['start'], str(date.today()-timedelta(days=6)))
        self.assertEqual(self.plan.s['runs']['11']['km'], 5.5)
        self.assertNotIn('fit', self.plan.s['runs']['11'])

    def test_incomplete_first_year_does_not_force_full_redownload(self):
        when = str(date.today() - timedelta(days=50))
        self.api.activities = [dict(activityId=9, startTimeLocal=when+' 07:00:00', duration=3000)]
        self.assertEqual(self.plan.import_runs(self.api), 'partial')
        self.api.activities[0]['distance'] = 8000
        self.plan.import_runs(self.api)
        self.assertEqual(self.plan.s['query_window']['start'], str(date.today()-timedelta(days=6)))
        self.assertEqual(self.plan.s['range_query']['start'], when)
        self.assertEqual(self.plan.s['runs']['9']['km'], 8)

    def test_feedback_receipt_is_independent_of_review(self):
        with patch.object(self.plan, 'review', side_effect=ValueError):
            result = self.call('runner_feedback', date=str(date.today()), note='fixture')
        self.assertEqual(result['status'], 'saved')
        self.assertEqual(runner.Plan(self.path).s['feedback'], [result['feedback']])

    def test_fit_decoding_pauses_rpe_and_missing_values(self):
        archive = BytesIO()
        with ZipFile(archive,'w') as out:
            out.writestr('example.fit',sample_fit())
        fit = parse_original(archive.getvalue())
        self.assertEqual((fit['rpe'],fit['feel']),(3,80))
        self.assertIsNone(parse_original(sample_fit(255))['rpe'])
        self.assertEqual(parse_original(sample_fit(0))['rpe'],0)
        points = fit['points']
        self.assertEqual((points['elapsed_seconds'],points['active_seconds']),(30,20))
        self.assertEqual(points['metrics']['hr']['half_means'],[100,160])
        self.assertEqual(points['metrics']['speed']['absolute_pace_band_seconds']['under_5_min_km'],10)

    def test_plan_then_candidate_then_confirmed_delta_and_quality(self):
        today = date.today()
        yesterday = str(today-timedelta(days=1))
        self.plan.s['sessions']['s'] = session('Easy',yesterday,45,id='s',removed=False)
        def view(): return calendar_context(self.plan.s,today)
        self.assertEqual(view()['yesterday']['status'],'no_matching_record')
        self.assertIsNone(view()['quality']['last_successful_query'])
        self.call('record_skipped_session',session_id='s',skipped=True)
        self.assertEqual(view()['yesterday']['status'],'runner_confirmed_skip')
        self.call('record_skipped_session',session_id='s',skipped=False)
        for key,seconds in [('1',3000),('2',900)]:
            self.api.activities.append(dict(activityId=int(key),startTimeLocal=yesterday+' 07:00:00',
                                            duration=seconds,distance=4000,averageHR=140,elevationGain=99))
        self.assertEqual(self.call('sync_runs')['query']['awaiting_match'], 1)
        review = self.call('training_review')
        self.assertEqual(review['yesterday']['status'],'awaiting_match')
        self.assertNotIn('delta_seconds',review['yesterday'])
        self.assertTrue(review['yesterday']['within_last_query'])
        self.assertTrue(review['previous_calendar_week']['latest_query_covers_week'])
        self.call('match_runs',session_id='s',activity_ids=['1','2'])
        self.assertEqual(view()['yesterday']['delta_seconds'],1200)
        self.call('activity_terrain',activity_id='1',terrain='flat')
        self.call('sensor_quality',sensor='hr',status='excluded')
        activities=self.call('training_review')['yesterday_runs']
        self.assertNotIn('ascent',activities[0])
        self.assertNotIn('hr',activities[1])
        self.plan.s['sync']='failed'
        self.assertFalse(view()['quality']['checked_today'])
        self.assertTrue(view()['quality']['last_successful_query'])

    def test_language_selection_and_legacy_history(self):
        with patch.object(Path,'home',return_value=self.path.parent), patch.object(runner.daily.subprocess,'run') as launch:
            launch.return_value.returncode=0
            self.assertEqual(self.call('set_daily_sync',enabled=True)['status'],'needs_language')
            launch.assert_not_called()
            task=self.call('set_daily_sync',enabled=True,hour=6,minute=15,language='ja',task_name='朝のランニング')['chat_task']
            calls=launch.call_count
            self.assertEqual(task['reply_language'],'ja')
            new=self.call('set_daily_sync',language='zh-Hant')['chat_task']
            self.assertEqual((new['name'],new['time'],new['reply_language']),('朝のランニング','06:15','zh-Hant'))
            self.assertEqual(calls,launch.call_count)
            self.assertIn('zh-Hant',new['instructions'])
            persisted=runner.Plan(self.path)
            self.assertEqual(persisted.s['daily']['language'],'zh-Hant')
            self.plan.s['briefings']={'2026-01-02':'舊文字'}
            self.assertEqual(self.call('briefing_history',start='2026-01-02',days=1,full=True)['briefings'][0]['message'],'舊文字')
