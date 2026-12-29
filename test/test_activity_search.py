"""Regression contracts for local selection and the data returned to a chat."""
import json
from unittest.mock import patch

from test_publication import CalendarCase, day, runner, session


def activity(key, offset, km=5, hr=140):
    return dict(activityId=key, startTimeLocal=day(offset)+' 07:00:00',
                distance=km * 1000, duration=km * 360, averageHR=hr,
                activityType={'typeKey': 'running'}, startLatitude=25.12, startLongitude=121.2)


class ActivityLookup(CalendarCase):
    def search(self, **filters):
        return self.call('training_review', focus='activities', filters=filters)

    def test_optional_distance_bounds_must_be_finite_when_provided(self):
        self.api.activities = [activity(1, 0, 5), activity(2, -1, 10)]
        self.call('sync_runs')
        for params, count in [({}, 2), (dict(min_km=5), 2), (dict(max_km=5), 1),
                              (dict(min_km=5, max_km=5), 1), (dict(min_km=11), 0)]:
            with self.subTest(params=params):
                self.assertEqual(self.search(**params)['total'], count)
        for bound in ('min_km', 'max_km'):
            for value in (float('inf'), float('-inf'), float('nan'), True, None, -1, '10'):
                with self.subTest(bound=bound, value=value), self.assertRaises(runner.CoachError):
                    self.search(**{bound: value})

    def test_sync_counts_without_review_or_detail(self):
        self.api.activities = [activity(i+1, -i) for i in range(208)]
        self.plan.s['baseline'] = 'private note'
        with patch.object(self.plan, 'review', side_effect=AssertionError('no review on sync')):
            first = self.call('sync_runs')
            repeat = self.call('sync_runs')
        self.assertEqual(len(runner.Plan(self.path).s['runs']), 208)
        self.assertEqual(first['query']['added'], 208)
        self.assertEqual(repeat, dict(sync='ok', unchanged=True))
        self.assertEqual(self.call('sync_runs', start=day(-1), end=day(0)), dict(status='ok', unchanged=True))
        self.assertEqual(self.plan.s['query_window']['start'], day(-6))
        for result in (first, repeat):
            for field in ('latest','yesterday','weeks','match_candidates','feedback','previous_calendar_week'):
                self.assertNotIn(field, result)
            self.assertNotIn('private note', json.dumps(result))
            self.assertNotIn('weather_cell', json.dumps(result))
        self.assertNotIn('latest', self.call('training_review'))
        self.assertEqual(self.call('training_review', focus='year')['summary']['recorded_runs'], 208)

    def test_corrections_absence_and_duplicates(self):
        self.api.activities = [activity(1,-1), activity(2,-2)]
        self.call('sync_runs')
        self.api.activities = [activity(1,-1,7), activity(3,0), activity(3,0)]
        result = self.call('sync_runs')['query']
        self.assertEqual((result['added'], result['updated'], result['absent']), (1,1,1))
        self.assertEqual(self.search()['total'], 2)
        self.api.activities.append(activity(2,-2))
        self.assertEqual(self.call('sync_runs')['query']['updated'], 1)
        self.assertEqual(self.call('sync_runs'), dict(sync='ok', unchanged=True))

    def test_pending_partial_and_resumed_imports_keep_context(self):
        self.api.activities = [activity(1, 0)]
        self.call('sync_runs')
        self.plan.s['sessions']['s'] = session('Easy', day(0), id='s', removed=False)
        self.assertEqual(self.call('sync_runs')['query']['awaiting_match'], 1)
        self.plan.s['matches']['s'] = ['1']
        self.api.activities.append({})
        self.assertEqual(self.call('sync_runs')['query']['status'], 'partial')
        self.api.activities.pop()
        self.assertIn('query', self.call('sync_runs'))
        self.assertEqual(self.call('sync_runs'), dict(sync='ok', unchanged=True))
        self.api.activities.clear()
        self.assertEqual(self.call('sync_runs')['query']['absent'], 1)

    def test_detail_returns_only_one_view_and_respects_sensor_exclusions(self):
        self.api.activities = [activity(1, 0)]
        self.call('sync_runs')
        self.plan.s['runs']['1']['fit'] = dict(status='available', rpe=4,
            laps=[dict(intensity=k, total_timer_time=60, total_distance=200, avg_heart_rate=166)
                  for k in ('active','recovery','active')])
        self.call('sensor_quality', sensor='hr', status='excluded', activity_id='1')
        def view(detail):
            return self.call('run_details', activity_id='1', detail=detail)['activity']
        with patch.object(runner, 'connect', side_effect=AssertionError('local data available')):
            with patch('insights.intervals', side_effect=AssertionError('skip full analysis')):
                summary = self.call('run_details', activity_id='1')['activity']
            self.assertEqual(summary['rpe'], 4)
            self.assertNotIn('fit', summary)
            self.assertNotIn('laps', view('fit')['fit'])
            self.assertEqual(view('zones')['hr_zones']['status'], 'sensor_excluded')
            splits = view('splits')
            self.assertEqual(len(splits['splits']), 3)
            self.assertNotIn('avg_heart_rate', json.dumps(splits))
            self.assertNotIn('intervals', splits)
            breakdown = view('intervals')
            self.assertEqual(breakdown['intervals']['repetitions'], 2)
            self.assertNotIn('avg_hr', json.dumps(breakdown))
            self.assertNotIn('splits', breakdown)
            with self.assertRaises(runner.CoachError):
                view('everything')

    def test_local_split_ranges_and_full_marathon(self):
        self.api.activities = [activity(1, 0)]
        self.call('sync_runs')
        laps = [dict(total_timer_time=i) for i in range(1, 44)]
        self.plan.s['runs']['1']['fit'] = dict(status='available', laps=laps)
        def splits(**args):
            return self.call('run_details', activity_id='1', detail='splits', **args)['activity']
        with patch.object(runner, 'connect', side_effect=AssertionError('cached laps')):
            self.assertEqual(splits()['splits'], laps)
            self.assertIsNone(splits()['next_offset'])
            self.assertEqual(splits(limit=5)['splits'], laps[:5])
            middle = splits(offset=5, limit=5)
            self.assertEqual((middle['splits'], middle['next_offset']), (laps[5:10], 10))
            tail = splits(last=5)
            self.assertEqual((tail['offset'], tail['splits'], tail['next_offset']), (38, laps[-5:], None))
            self.assertEqual(splits(last=100)['splits'], laps)
            self.assertEqual(splits(offset=43, limit=1)['splits'], [])
            self.assertEqual(splits(offset=42, limit=100)['splits'], laps[-1:])

    def test_last_laps_do_not_end_at_fit_cache_boundary(self):
        self.api.activities = [activity(1, 0)]
        self.call('sync_runs')
        laps = [dict(total_timer_time=i) for i in range(1, 201)]
        self.plan.s['runs']['1']['fit'] = dict(status='available', laps=laps)
        with patch.object(runner, 'connect', side_effect=AssertionError('cached range')):
            page = self.call('run_details', activity_id='1', detail='splits', offset=100)['activity']
            self.assertTrue(page['possibly_truncated'])
            self.assertEqual(page['next_offset'], 200)
        self.api.get_activity_splits = lambda key: dict(lapDTOs=[dict(duration=i) for i in range(1, 204)])
        tail = self.call('run_details', activity_id='1', detail='splits', last=3)['activity']
        self.assertEqual(tail['splits'], [dict(total_timer_time=i) for i in (201, 202, 203)])
        self.assertEqual(tail['offset'], 200)
        self.assertIsNone(tail['next_offset'])
        rest = self.call('run_details', activity_id='1', detail='splits', offset=page['next_offset'])
        self.assertEqual(rest['activity'], tail)
        self.api.get_activity_splits = lambda key: dict(lapDTOs=[])
        missing = self.call('run_details', activity_id='1', detail='splits', last=3)['activity']
        self.assertEqual((missing['source'], missing['splits']), ('unavailable', []))

    def test_split_ranges_validated_before_connection(self):
        self.api.activities = [activity(1, 0)]
        self.call('sync_runs')
        with patch.object(runner, 'connect', side_effect=AssertionError('invalid query')):
            for args in (dict(offset=-1), dict(offset=True), dict(limit=0), dict(limit=101),
                         dict(limit=False), dict(limit=1.5), dict(last=0), dict(last=101),
                         dict(last=None), dict(last=5, limit=3), dict(last=2, offset=0)):
                with self.subTest(args=args), self.assertRaises(runner.CoachError):
                    self.call('run_details', activity_id='1', detail='splits', **args)
            for args in (dict(offset=0), dict(limit=5), dict(last=1)):
                with self.assertRaises(runner.CoachError):
                    self.call('run_details', activity_id='1', detail='fit', **args)

    def test_split_pagination_and_garmin_fallback(self):
        self.api.activities = [activity(1, 0)]
        self.call('sync_runs')
        self.call('activity_terrain', activity_id='1', terrain='flat')
        self.api.get_activity_splits = lambda key: dict(lapDTOs=[
            dict(duration=i+1, distance=200, averageHR=132, elevationGain=88, startLatitude=1)
            for i in range(101)])
        with patch.object(runner, 'fetch_fit', side_effect=AssertionError('splits only')):
            first = self.call('run_details', activity_id='1', detail='splits')['activity']
            self.assertEqual((first['source'], len(first['splits'])), ('garmin_splits', 100))
            self.assertEqual(first['next_offset'], 100)
            second = self.call('run_details', activity_id='1', detail='splits',
                               offset=first['next_offset'])['activity']
            self.assertIsNone(second['next_offset'])
            self.assertEqual(second['splits'], [dict(total_timer_time=101, total_distance=200, avg_heart_rate=132)])

    def test_missing_fit_fetched_once_and_recovery_separate(self):
        self.api.activities = [activity(1, 0)]
        self.call('sync_runs')
        with patch.object(runner, 'fetch_fit', return_value=dict(status='available', rpe=7)) as fetch, \
                patch.object(runner.daily, 'recovery_for', return_value={'date': day(0)}) as recovery:
            for _ in range(2):
                result = self.call('run_details', activity_id='1', detail='fit')
                self.assertEqual(result['activity']['fit']['rpe'], 7)
            fetch.assert_called_once_with(self.api, '1')
            recovery.assert_not_called()
            self.call('run_details', activity_id='1', detail='recovery')
            recovery.assert_called_once()
            self.assertEqual(fetch.call_count, 1)

    def test_filter_local_records_before_paging(self):
        self.api.activities = [activity(i+1,-i) for i in range(25)] + [activity(26,-42,32,151)]
        self.call('sync_runs')
        self.plan.s['sessions']['s'] = session('Long run', day(-42), id='s', removed=False)
        self.plan.s['matches']['s'] = ['26']
        self.plan.s['runs']['26']['fit'] = dict(status='available', rpe=6, laps=[{'total_distance':32000}])
        self.plan.s['session_basis'] = {'s':dict(current=dict(training_type='long'),
                                                  snapshot=self.plan.s['sessions']['s'])}
        self.plan.save()
        before = self.path.read_bytes()
        with patch.object(runner, 'connect', side_effect=AssertionError('offline')):
            result = self.search(start=day(-42), end=day(-42), min_km=32, max_km=32,
                                 training_type='long', min_rpe=6, max_rpe=6, min_hr=151, max_hr=151)
            self.assertEqual([r['id'] for r in result['activities']], ['26'])
            self.assertEqual(self.search(session_name='long')['total'], 1)
            self.assertEqual(self.search(min_km=30)['total'], 1)
            first = self.search(limit=2)
            second = self.search(limit=2, offset=first['next_offset'])
            self.assertEqual([r['id'] for r in second['activities']], ['3','4'])
        self.assertEqual(before, self.path.read_bytes())
        for field in ('weather_cell','laps','observed_at','sensor_quality','baseline'):
            self.assertNotIn(field, json.dumps(result))

    def test_unknown_excluded_and_invalid_filters(self):
        self.api.activities = [activity(1,0), activity(2,-1)]
        self.call('sync_runs')
        self.call('sensor_quality', sensor='hr', status='excluded', activity_id='1')
        found = self.search(min_hr=100)
        self.assertEqual([r['id'] for r in found['activities']], ['2'])
        self.assertEqual(found['unknown'], 1)
        self.assertEqual(self.search(min_rpe=0)['unknown'], 2)
        self.assertEqual(self.search(training_type='long')['unknown'], 2)
        self.api.activities[0]['distance'] = None
        self.call('sync_runs')
        self.assertEqual(self.search(min_km=4)['unknown'], 1)
        for filters in (dict(limit=0), dict(offset=-1), dict(min_km=10,max_km=2),
                        dict(min_rpe=11), dict(start=day(0),end=day(-2)),dict(min_hr=True)):
            with self.assertRaises(runner.CoachError):
                self.search(**filters)
        with self.assertRaises(runner.CoachError):
            self.call('training_review',focus='year',filters={'min_km':5})
