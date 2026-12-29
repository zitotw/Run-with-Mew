from test_publication import CalendarCase, day, session
import runner


class WeeklyPlanningTest(CalendarCase):
    def test_race_before_availability_and_preview_destination(self):
        race=dict(name='Fixture 10K', km=10, date=day(60), role='secondary')
        result=self.call('runner_profile',races=[race])
        self.assertEqual(result['races'],[race])
        with self.assertRaisesRegex(runner.CoachError,'時段'):
            self.call('plan_preview',version=result['version'],reason='training',changes=[])
        updated=self.call('runner_profile',version=result['version'],availability='Saturday')
        args=dict(version=updated['version'],reason='ready',changes=[session('Easy',day(1))])
        self.assertEqual(self.call('plan_preview',**args)['publication_destination'],'garmin_connect')
        self.assertEqual(self.call('plan_preview',**args,local_only=True)['publication_destination'],'local_only')

    def test_first_week_without_goal_or_races_can_sync_move_and_review(self):
        with self.assertRaisesRegex(runner.CoachError, '時段'):
            self.call('plan_preview', version=0, reason='本週課表', changes=[])
        profile = self.call('runner_profile', availability='本週只有一天方便，週末再決定')
        self.assertEqual(profile['planning_mode'], 'weekly')
        self.assertEqual(profile['races'], [])
        self.assertEqual(self.plan.s['goal'], '')
        result = self.adopt([session('輕鬆跑', day(1), 20)])
        self.assertEqual(result['delivery']['pending'], 0)
        self.assertEqual(self.api.dates(), {101: day(1)})
        self.plan = runner.Plan(self.path)
        week = self.call('runner_week', start=day(0))
        self.assertEqual(week['season'], '')
        self.assertEqual(sum(bool(items) for items in week['week'].values()), 1)
        self.assertIn('這週的時段', week['guide'])
        key = week['week'][day(1)][0]['id']
        self.adopt([dict(id=key, date=day(0))], reason='改到今天')
        self.assertEqual(self.api.dates(), {101: day(0)})
        self.api.activities = [dict(activityId=15, startTimeLocal=day(0)+' 07:00:00', distance=2500, duration=1080)]
        self.assertEqual(self.call('sync_runs')['query']['awaiting_match'], 1)
        review = self.call('training_review')
        self.assertEqual(review['match_candidates'][0]['possible_runs'], ['15'])
        self.call('match_runs', session_id=key, activity_ids=['15'])
        self.call('runner_feedback', date=day(0), note='這次時間剛好')
        after = self.call('runner_week', start=day(0))
        self.assertEqual(after['planning_mode'], 'weekly')
        self.assertEqual(after['week'][day(0)][0]['activities'], ['15'])
        self.assertEqual(after['race_catalog'], [])
        self.assertNotIn('races', after)

    def test_event_stays_optional_until_designated_as_target(self):
        self.call('runner_profile', version=self.plan.s['version'], races=[], availability='週三', goal='維持規律', limits='平日最多半小時')
        self.adopt([session('平日跑', day(4), 20)])
        steady = self.call('runner_week', start=day(0))
        self.api.writes.clear()
        half = dict(name='半馬', km=21.0975, date=day(100), role='secondary')
        casual = self.call('runner_profile', version=self.plan.s['version'], races=[half])
        self.assertEqual(casual['planning_mode'], 'weekly')
        target = dict(half, role='primary')
        self.call('runner_profile', version=self.plan.s['version'], races=[target])
        prep = self.call('runner_week', start=day(0))
        self.assertEqual(prep['planning_mode'], 'race')
        self.assertIn('以主要賽事倒推', prep['guide'])
        for field in ('week','availability','goal','limits','auto'):
            self.assertEqual(prep[field], steady[field])
        self.assertEqual(self.api.writes, [])
        self.adopt([], season='以半馬倒推', reason='採用賽季方向')
        stale = self.call('plan_preview', save_draft=True, version=self.plan.s['version'], changes=[], reason='賽季草案')
        self.call('runner_profile', version=self.plan.s['version'], races=[])
        self.plan = runner.Plan(self.path)
        with self.assertRaisesRegex(runner.CoachError, '過期'):
            self.call('plan_accept', draft_key=stale['preview']['key'])
        weekly = self.call('runner_week', start=day(0))
        self.assertEqual(weekly['planning_mode'], 'weekly')
        self.assertEqual(weekly['season'], '')
        self.assertNotIn('history', weekly)
        previous = self.call('runner_week', start=day(0), history=True)
        self.assertEqual(previous['history'][-1]['previous_season'], '以半馬倒推')
        self.assertEqual(weekly['week'], steady['week'])
        self.assertEqual(weekly['goal'], '維持規律')
        self.assertEqual(self.api.writes, [])
