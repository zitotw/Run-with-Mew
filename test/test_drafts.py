"""Drafts must be opt-in, bounded, and recoverable through a different client."""
from unittest.mock import patch
from test_publication import RunnerCase, day, runner, session


class DraftTest(RunnerCase):
    def setUp(self):
        super().setUp()
        self.options = dict(version=self.plan.s['version'], reason='Next week',
                            changes=[session('Easy', day(3)), session('Long', day(6))])
        self.method = dict(mode='principles', source='My rules', rules='Keep Mondays open')

    def files(self):
        return {p.name: p.read_bytes() for p in self.path.parent.glob('runner*.json')}

    def test_trials_do_not_write_or_issue_keys(self):
        before = self.files()
        with patch.object(self.plan, 'save', side_effect=AssertionError('unexpected save')):
            trial = self.call('plan_preview', **self.options)
            rules = self.call('method_preview', **self.method)
            self.assertFalse(trial['saved'] or rules['saved'])
            self.assertNotIn('key', trial['preview'])
            self.assertNotIn('key', rules)
            for kind in ('plan', 'method'):
                self.assertEqual(self.call('runner_week', draft=kind), dict(status='no_draft'))
        self.assertEqual(before, self.files())
        self.assertEqual(self.api.writes, [])

    def test_saved_drafts_survive_trials_and_repeated_saves_across_clients(self):
        plan = self.call('plan_preview', **self.options, save_draft=True)
        rules = self.call('method_preview', **self.method, save_draft=True)
        self.assertTrue(plan['saved'] and rules['saved'])
        before = self.files()
        self.plan = runner.Plan(self.path)
        with patch.object(self.plan, 'save', side_effect=AssertionError('redundant write')):
            self.call('plan_preview', **dict(self.options, changes=[session('Easy', day(4))]), save_draft=False)
            self.call('method_preview', **dict(self.method, rules='Alternative'))
            self.assertEqual(plan, self.call('plan_preview', **self.options, save_draft=True))
            self.assertEqual(rules, self.call('method_preview', **self.method, save_draft=True))
            self.assertEqual(self.call('runner_week', draft='plan')['preview'], plan['preview'])
            self.assertEqual(self.call('runner_week', draft='method')['key'], rules['key'])
            self.assertNotIn('draft', self.call('runner_week'))
            self.assertNotIn('method_draft', self.call('runner_week'))
            with self.assertRaises(runner.CoachError):
                self.call('runner_week', draft='plan', history=True)
        self.assertEqual(before, self.files())
        self.assertEqual(self.api.writes, [])
        self.call('method_accept', key=rules['key'])
        self.assertEqual(self.call('runner_week', draft='method')['status'], 'no_draft')
        self.assertEqual(self.call('runner_week', draft='plan'), dict(status='stale'))
        with self.assertRaises(runner.CoachError):
            self.call('plan_accept', draft_key=plan['preview']['key'])
        self.assertEqual(self.plan.s['sessions'], {})
        self.assertEqual(self.api.writes, [])

    def test_replacement_invalidates_old_key_and_keeps_method_separate(self):
        first = self.call('plan_preview', **self.options, save_draft=True)
        method = self.call('method_preview', **self.method, save_draft=True)
        revised = self.call('plan_preview', **self.options, local_only=True, save_draft=True, prior_key=first['preview']['key'])
        with self.assertRaises(runner.CoachError):
            self.call('plan_accept', draft_key=first['preview']['key'])
        self.call('plan_accept', draft_key=revised['preview']['key'])
        self.assertEqual(self.call('runner_week', draft='plan')['status'], 'no_draft')
        self.assertEqual(self.call('runner_week', draft='method')['key'], method['key'])
        self.assertEqual(self.api.writes, [])
        self.assertEqual(len(self.plan.s['sessions']), 2)

    def test_expired_and_unversioned_drafts_cannot_be_applied(self):
        for scenario in ('past', 'unversioned'):
            saved = self.call('plan_preview', **self.options, save_draft=True, prior_key=(self.plan.s.get('draft') or {}).get('key'))
            row = self.plan.s['draft']
            if scenario == 'past':
                next(iter(row['changes'].values()))['date'] = day(-1)
            else:
                row.pop('version')
            self.plan.save()
            self.assertEqual(self.call('runner_week', draft='plan'), dict(status='stale'))
            with self.assertRaises(runner.CoachError):
                self.call('plan_accept', draft_key=saved['preview']['key'])
        self.assertEqual(self.api.writes, [])

    def test_pre_upgrade_saved_keys_still_work(self):
        # An existing runner file has no save flag or draft-specific metadata.
        self.plan.s.update(draft=dict(key='legacy', changes={}, version=self.plan.s['version'],
                                      season='Next season', reason='Legacy plan', local_only=True),
                           method_draft=self.method, method_key='legacy-method')
        self.plan.save()
        self.plan = runner.Plan(self.path)
        self.call('plan_accept', draft_key=self.call('runner_week', draft='plan')['preview']['key'])
        self.call('method_accept', key=self.call('runner_week', draft='method')['key'])
        self.assertEqual(self.plan.s['method'], self.method)
        self.assertEqual(self.plan.s['season'], 'Next season')
        self.assertEqual(self.api.writes, [])
