"""Publish through the regular runner operations against an in-memory calendar."""
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
import runner


class CalendarFixture:
    profile_id = 1

    def __init__(self):
        self.workouts = {}
        self.slots = {}
        self.writes = []
        self.lose_reply = None
        self.next_schedule_id = 700
        self.activities = []

    def wrote(self, operation, identifier):
        self.writes.append((operation, identifier))
        if self.lose_reply == operation:
            self.lose_reply = None
            raise TimeoutError("simulated lost response")

    def get_workouts(self, start, limit):
        return list(self.workouts.values())[start:start + limit]

    def get_workout_by_id(self, wid):
        return deepcopy(self.workouts[wid])

    def get_scheduled_workouts(self, year, month):
        return {'calendarItems': deepcopy(list(self.slots.values()))}

    def upload_workout(self, body):
        wid = len(self.workouts) + 101
        self.workouts[wid] = dict(deepcopy(body), workoutId=wid)
        self.wrote('create', wid)
        return {'workoutId': wid}

    def update_workout(self, wid, body):
        self.workouts[wid] = dict(deepcopy(body), workoutId=wid)
        self.wrote('update', wid)

    def schedule_workout(self, wid, when):
        if any(row['date'] == when for row in self.slots.values()):
            raise AssertionError('tried to schedule an occupied date')
        self.next_schedule_id += 1
        sid = self.next_schedule_id
        self.slots[sid] = dict(date=when, workoutId=wid, id=sid, itemType='workout')
        self.wrote('schedule', wid)

    def unschedule_workout(self, sid):
        row = self.slots.pop(sid)
        self.wrote('unschedule', row['workoutId'])

    def get_activities_by_date(self, start, end, activitytype):
        return deepcopy(self.activities)

    def dates(self):
        return {entry['workoutId']: entry['date'] for entry in self.slots.values()}


def day(offset):
    return str(date.today() + timedelta(days=offset))


def session(name, when, minutes=30, **kwargs):
    return dict(name=name, date=when, steps=[dict(kind='run', unit='seconds', value=minutes * 60)], **kwargs)


class CalendarCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'runner.json'
        self.plan = runner.Plan(self.path)
        self.api = CalendarFixture()
        connection = patch.object(runner, 'connect', return_value=self.api)
        connection.start()
        self.addCleanup(connection.stop)


    def call(self, op, **args):
        return runner.dispatch(self.plan, op, args)

    def adopt(self, changes, reason='Fixture week', **kwargs):
        draft = self.call('plan_preview', save_draft=True, version=self.plan.s['version'], changes=changes, reason=reason, **kwargs)
        result = self.call('plan_accept', draft_key=draft['preview']['key'])
        self.assertEqual(result['pending'], len(runner.Plan(self.path).s['queue']))
        if 'delivery' in result and 'pending' in result['delivery']:
            self.assertEqual(result['pending'], result['delivery']['pending'])
        return result


class RunnerCase(CalendarCase):
    def setUp(self):
        super().setUp()
        self.call('runner_profile', availability='three days per week', baseline='three easy runs per week',
                  races=[dict(name='Goal', km=42.195, date=day(90), role='primary'),
                         dict(name='Practice', km=10, date=day(30), role='practice')])


class PublicationTest(RunnerCase):
    def test_generation_schedules_the_entire_plan_and_stale_replay_writes_nothing(self):
        changes = [session('Easy', day(i)) for i in range(1, 9)]
        args = dict(version=self.plan.s['version'], changes=changes, reason='Next training block')
        generated = self.call('plan_generate', **args)
        self.assertEqual(generated['publication_destination'], 'garmin_connect')
        self.assertEqual(generated['pending'], 3)
        self.assertEqual(generated['confirmed_count'],5)
        self.assertNotIn('changes',generated)
        self.assertEqual(self.call('publish_pending')['pending'],0)
        self.assertEqual(generated['delivery']['watch_receipt'], 'unknown')
        self.assertCountEqual(self.api.dates().values(), [s['date'] for s in changes])
        self.plan = runner.Plan(self.path)
        with self.assertRaises(runner.CoachError):
            self.call('plan_generate', **args)
        self.assertEqual(len(self.api.writes), 16)
        self.assertIsNone(self.plan.s['draft'])

    def test_failed_generation_upload_resumes_without_creating_a_second_workout(self):
        self.api.lose_reply = 'schedule'
        result = self.call('plan_generate', version=self.plan.s['version'], changes=[session('Easy', day(2))],
                           reason='This week')
        self.assertTrue(result['committed'])
        self.assertEqual(result['delivery']['status'], 'pending_review')
        self.assertEqual(result['pending'], 1)
        self.plan = runner.Plan(self.path)
        self.assertEqual(self.call('publish_pending')['pending'], 0)
        self.assertEqual(self.api.writes, [('create', 101), ('schedule', 101)])

    def test_edit_during_skip_publishes_latest_adopted_workout_once(self):
        with patch.object(runner, 'connect', side_effect=OSError):
            self.adopt([session('Easy', day(0))])
        key, = self.plan.s['sessions']
        self.call('record_skipped_session', session_id=key, skipped=True)
        self.adopt([session('Easy', day(0), 20, id=key)])
        self.call('publish_pending')
        self.assertEqual(self.api.writes, [])
        self.plan = runner.Plan(self.path)
        self.call('record_skipped_session', session_id=key, skipped=False)
        self.call('publish_pending')
        self.call('publish_pending')
        self.assertEqual(self.api.writes, [('create', 101), ('schedule', 101)])
        step = self.api.workouts[101]['workoutSegments'][0]['workoutSteps'][0]
        self.assertEqual(step['endConditionValue'], 1200)

    def test_local_only_edit_clears_held_publication(self):
        with patch.object(runner, 'connect', side_effect=OSError):
            self.adopt([session('Easy', day(0))])
        key, = self.plan.s['sessions']
        self.call('record_skipped_session', session_id=key, skipped=True)
        self.adopt([session('Easy', day(0), 20, id=key)], local_only=True)
        self.call('record_skipped_session', session_id=key, skipped=False)
        self.call('publish_pending')
        self.assertEqual(self.api.writes, [])

    def test_repeating_skip_or_restore_preserves_current_draft(self):
        self.adopt([session('Easy', day(0))], local_only=True)
        key, = self.plan.s['sessions']
        for skipped in (True, False):
            self.call('record_skipped_session', session_id=key, skipped=skipped)
            draft = self.call('plan_preview', save_draft=True, version=self.plan.s['version'],
                              changes=[], reason='Season review', local_only=True)
            self.call('record_skipped_session', session_id=key, skipped=skipped)
            self.call('plan_accept', draft_key=draft['preview']['key'])

    def test_skip_holds_pending_until_explicitly_corrected(self):
        with patch.object(runner, 'connect', side_effect=OSError):
            self.adopt([session('Easy', day(0))])
        key = next(iter(self.plan.s['sessions']))
        self.call('record_skipped_session',session_id=key,skipped=True)
        self.call('publish_pending')
        self.assertEqual(self.api.writes,[])
        self.assertTrue(self.call('runner_week',start=day(0))['week'][day(0)][0]['skipped'])
        self.plan.s['daily'] = {'language':'en'}
        today=runner.daily.briefing_facts(self.plan,date.today(),{'activity_sync':'ok'})['schedule'][0]
        self.assertIsNone(today['session'])
        self.assertEqual(today['skipped_session']['id'],key)
        self.plan = runner.Plan(self.path)
        self.call('record_skipped_session',session_id=key,skipped=False)
        self.call('publish_pending')
        writes=self.api.writes.copy()
        remote=self.call('record_skipped_session',session_id=key,skipped=True)
        self.assertEqual(remote['remote_scheduled_date'],day(0))
        self.assertEqual(self.api.writes,writes)
        self.adopt([dict(id=key,remove=True)])
        self.assertFalse(self.api.slots)

    def prepare_swap(self):
        self.adopt([session('A', day(2)), session('B', day(3))])
        a, b = self.plan.s['sessions']
        self.api.writes.clear()
        return [session('A', day(3), id=a), session('B', day(2), id=b)]

    def test_swap_preserves_workout_ids_and_updates_content(self):
        changes = self.prepare_swap()
        changes[0]['steps'][0]['value'] = 1000
        result = self.adopt(changes)
        self.assertEqual(result['pending'], 0)
        self.assertEqual(self.api.dates(), {101: day(3), 102: day(2)})
        self.assertEqual(self.api.workouts[101]['workoutSegments'][0]['workoutSteps'][0]['endConditionValue'], 1000)
        self.assertEqual(self.api.writes.count(('update', 101)), 1)
        before = list(self.api.writes)
        self.assertEqual(self.call('publish_pending')['pending'], 0)
        self.assertEqual(self.api.writes, before)

    def test_foreign_event_blocks_pair_but_third_workout_is_published(self):
        changes = self.prepare_swap()
        event = dict(itemType='event', id=10, date=day(2))
        self.api.slots[10] = event
        result = self.adopt(changes + [session('C', day(5))])
        self.assertEqual(result['pending'], 2)
        self.assertEqual(len(result['delivery']['blocked']), 2)
        self.assertEqual(self.api.writes, [('create', 103), ('schedule', 103)])
        self.assertEqual(self.api.slots[10], event)

    def test_external_edit_to_either_workout_preserves_both_schedules(self):
        changes = self.prepare_swap()
        self.api.workouts[101]['workoutName'] = 'Edited outside coach'
        result = self.adopt(changes)
        self.assertEqual(result['pending'], 2)
        self.assertEqual(self.api.writes, [])

    def resume_after_lost_reply(self, operation):
        changes = self.prepare_swap()
        self.api.lose_reply = operation
        result = self.adopt(changes)
        self.assertEqual(result['delivery']['status'], 'pending_review')
        self.plan = runner.Plan(self.path)
        self.assertEqual(self.call('publish_pending')['pending'], 0)
        self.assertEqual(self.api.dates(), {101: day(3), 102: day(2)})
        self.assertEqual(len(self.api.writes), 4)

    def test_resume_after_lost_unschedule_reply(self):
        self.resume_after_lost_reply('unschedule')

    def test_resume_after_lost_schedule_reply(self):
        self.resume_after_lost_reply('schedule')

    def test_partial_success_and_lost_ack_reports_real_pending(self):
        self.adopt([session('A', day(1))])
        key = next(iter(self.plan.s['sessions']))
        self.api.lose_reply = 'create'
        result = self.adopt([session('A', day(1), minutes=25, id=key), session('B', day(3))])
        self.assertEqual(result['pending'], 1)
        self.assertEqual(len(result['delivery']['published']), 1)
        self.plan = runner.Plan(self.path)
        self.assertEqual(self.call('publish_pending')['pending'], 0)
        self.assertEqual(self.api.dates(), {101: day(1), 102: day(3)})

    def test_batches_and_long_rotation(self):
        count = 6
        first = self.adopt([session(str(i), day(10+i)) for i in range(count)])
        self.assertEqual(first['pending'], 1)
        self.call('publish_pending')
        keys = list(self.plan.s['sessions'])
        result = self.adopt([session(str(i), day(10+(i+1)%count), id=k) for i,k in enumerate(keys)])
        self.assertEqual(result['pending'], 1)
        self.assertEqual(self.call('publish_pending')['pending'], 0)
        self.assertEqual(self.api.dates(), {101+i: day(10+(i+1)%count) for i in range(count)})
