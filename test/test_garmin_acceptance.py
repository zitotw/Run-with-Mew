"""The developer command never runs against a real account or macOS confirmation UI here."""
from pathlib import Path
import sys
from unittest.mock import patch

from test_publication import RunnerCase, day, runner, session

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import garmin_acceptance as dev


class GarminAcceptanceTest(RunnerCase):
    def setUp(self):
        super().setUp()
        self.root = self.path.parent
        self.garmin = self.root / 'garmin'
        self.personal = self.root / 'personal/runner.json'
        self.personal.parent.mkdir()
        self.plan.path = self.path = self.personal
        self.adopt([session('Own plan', day(1))], local_only=True)
        self.original = self.personal.read_bytes()
        self.ledger = self.root / 'developer/runner.json'
        self.enterContext(patch.object(runner.g, 'ROOT', self.garmin))
        self.enterContext(patch.object(runner.g, 'LOCK', self.garmin / 'operation.lock'))
        self.confirm = self.enterContext(patch.object(dev, 'confirm'))

    def test_retired_commands_cannot_reach_the_installed_backend(self):
        for name in ('watch_trial', 'test_workout'):
            self.assertNotIn(name, runner.TOOLS)
            with self.assertRaisesRegex(runner.CoachError, '未知操作'):
                runner.main(name, {})
        runner.connect.assert_not_called()
        self.assertFalse(self.garmin.exists())

    def test_watch_trial_is_separate_and_idempotent(self):
        self.api.schedule_workout(321, day(2))
        result = dev.execute('watch')
        self.assertEqual(result['scheduled_date'], day(3))
        self.assertEqual(result['watch_receipt'], 'unknown')
        self.assertEqual(dev.execute('watch')['status'], 'already_scheduled')
        self.confirm.assert_called_once()
        self.assertEqual(dev.execute('cancel', target='watch')['scheduled_date'], None)
        self.assertEqual(dev.execute('cancel', target='watch')['status'], 'no_schedule')
        self.assertEqual(self.confirm.call_count, 2)
        self.assertEqual(self.api.dates(), {321: day(2)})
        self.assertEqual(len(self.plan.s['sessions']), 1)
        self.assertEqual(self.personal.read_bytes(), self.original)

    def test_cancelled_watch_trial_rechecks_free_days(self):
        wid = dev.execute('watch')['workout_id']
        dev.execute('cancel', target='watch')
        self.api.schedule_workout(808, day(2))
        next_try = dev.execute('watch')
        self.assertEqual(next_try['workout_id'], wid)
        self.assertEqual(self.api.dates(), {808:day(2), wid:day(3)})
        self.assertEqual(self.personal.read_bytes(), self.original)

    def test_templates_and_two_schedules_do_not_interfere(self):
        wid = dev.execute('library', minutes=12)['workout_id']
        self.assertFalse(self.api.dates())
        self.assertEqual(dev.execute('library', minutes=14)['workout_id'], wid)
        self.assertEqual(dev.execute('schedule', when=day(2))['workout_id'], wid)
        steps = self.api.workouts[wid]['workoutSegments'][0]['workoutSteps']
        self.assertEqual([s['endConditionValue'] for s in steps], [300, 840, 300])
        other = dev.execute('watch')
        self.assertNotEqual(wid, other['workout_id'])
        dev.execute('cancel', target='library')
        self.assertEqual(self.api.dates(), {other['workout_id']: day(3)})
        self.assertEqual(self.personal.read_bytes(), self.original)

    def test_legacy_ledger_allows_owned_cancellation_and_protects_manual_changes(self):
        # Represent an old release with both dedicated IDs in its personal registry.
        for target in ('watch', 'library'):
            dev.trial(self.plan, self.api, {day(1)}, target)
        dev.trial(self.plan, self.api, {day(1)}, 'schedule', when=day(4))
        self.assertIsNone(dev.execute('cancel', target='library')['scheduled_date'])
        (wid,) = self.api.dates()
        self.api.workouts[wid]['description'] = 'another owner'
        with self.assertRaises(runner.CoachError):
            dev.execute('cancel', target='watch')
        self.assertEqual(self.api.dates(), {wid:day(2)})
        self.assertFalse(self.ledger.exists())
        restored = runner.Plan(self.personal).s
        for field in ('sessions','history','queue','matches','version'):
            self.assertEqual(restored[field], self.plan.s[field])

    def test_no_writes_on_refusal_busy_lock_or_conflicts(self):
        self.confirm.side_effect = runner.CoachError('declined')
        with self.assertRaisesRegex(runner.CoachError,'declined'):
            dev.execute('watch')
        self.confirm.side_effect = None
        with self.assertRaises(runner.CoachError):
            dev.execute('library', minutes=61)
        with runner.g.acquire(), self.assertRaisesRegex(runner.CoachError,'busy'):
            dev.execute('watch')
        self.assertFalse(self.api.writes)
        dev.execute('library')
        with self.assertRaisesRegex(runner.CoachError,'Unavailable'):
            dev.execute('schedule', when=day(1))
        self.assertFalse(self.api.dates())
        self.assertEqual(self.personal.read_bytes(), self.original)

    def test_lost_reply_is_reconciled_before_new_test(self):
        for operation in ('create', 'schedule'):
            with self.subTest(operation=operation):
                self.api.lose_reply = operation
                with self.assertRaises(TimeoutError):
                    dev.execute('watch')
                self.assertEqual(dev.execute('watch')['scheduled_date'], day(2))
                self.assertEqual(len(self.api.workouts),1)
                self.assertEqual(len(self.api.slots),1)
                dev.execute('cancel',target='watch')
        self.assertEqual(self.personal.read_bytes(), self.original)
