from unittest.mock import patch
from test_publication import RunnerCase, day, runner, session
from run_analysis import visible_run
from insights import intervals
from storage import restore,status


class InsightsTest(RunnerCase):
    def test_six_repetitions_recovery_and_sensor_correction(self):
        laps=[]
        for i in range(6):
            laps.append(dict(total_distance=800, total_timer_time=240+2*i, avg_heart_rate=155+i, intensity='active'))
            if i < 5:
                laps.append(dict(total_distance=120,total_timer_time=90,avg_heart_rate=130,intensity='recovery'))
        run=dict(id='7',fit=dict(status='available',laps=laps),hr=145)
        self.plan.s['runs']['7']=run
        report=visible_run(self.plan.s,run)['intervals']
        self.assertEqual(report['repetitions'],6)
        self.assertEqual(report['last_minus_first_sec_km'],12.5)
        self.assertEqual(report['segments'][1]['avg_hr'],130)
        self.call('sensor_quality',sensor='hr',status='excluded',activity_id='7')
        self.assertNotIn('avg_hr',visible_run(self.plan.s,run)['intervals']['segments'][0])
        self.assertEqual(visible_run(self.plan.s,dict(run,id='8'))['hr'],145)

    def test_plan_matching_requires_consistent_laps(self):
        steps = [dict(kind=k, unit='meters',value=m) for k,m in [('run',800),('recover',200),('run',800)]]
        laps = [dict(total_distance=m,total_timer_time=m/4) for m in (800,200,800)]
        self.assertIsNone(intervals(laps))
        self.assertEqual(intervals(laps,steps)['source'],'matched_steps')
        laps[-1]['total_distance']=300
        self.assertIsNone(intervals(laps,steps))

    def test_long_trends_follow_coverage(self):
        self.assertIsNone(self.call('training_review',focus='year')['summary']['km'])
        self.api.activities=[dict(activityId=i+1,startTimeLocal=day(-i)+' 09:00:00',duration=1800,distance=5000)
                             for i in (2,60,140,364,365)]
        self.call('sync_runs')
        for focus,km in [('eight_weeks',5),('twelve_weeks',10),('year',20)]:
            report=self.call('training_review',focus=focus)
            self.assertEqual(report['summary']['km'],km)
            self.assertEqual(sum(p['km'] for p in report['periods']),km)

    def test_onboarding_and_expiring_constraints(self):
        self.call('runner_feedback',date=day(-2),note='temporary',scope='temporary',until=day(-1))
        self.call('runner_feedback',date=day(-2),note='no hills',scope='constraint')
        self.plan = runner.Plan(self.path)
        ctx = self.call('runner_week')
        self.assertEqual([f['note'] for f in ctx['runner_context']['recent']],['no hills'])
        self.assertEqual(ctx['runner_context']['ongoing'][0]['note'],'no hills')
        self.assertIn('set_daily_sync',self.call('setup_status')['pending'])
        self.call('set_hr_zones',method='custom_bpm',bounds_bpm=[90,110,130,150,170,190])
        self.call('set_hr_zones',method='clear')
        self.assertEqual(len(self.call('zone_history')['history']),2)

    def test_damage_and_explicit_recovery_never_replay_writes(self):
        with patch.object(runner,'connect',side_effect=OSError):
            self.adopt([session('Easy',day(1))])
        self.call('runner_feedback',date=day(0),note='fixture')
        self.assertTrue(status(self.path)['backups'])
        with self.assertRaises(runner.CoachError):
            restore(self.path,dict(index=1,confirmed=True))
        self.path.write_text('{')
        with self.assertRaises(runner.CoachError):
            runner.Plan(self.path)
        with self.assertRaises(runner.CoachError):
            restore(self.path,dict(index=1,confirmed=False))
        restore(self.path,dict(index=1,confirmed=True))
        state=runner.Plan(self.path).s
        self.assertTrue(state['sessions'])
        self.assertFalse(state['auto'])
        self.assertEqual(state['queue'],[])
        self.assertEqual(self.api.writes,[])

    def test_watch_trial_is_separate_and_idempotent(self):
        self.adopt([session('Own plan',day(1))],local_only=True)
        self.api.schedule_workout(321,day(2))
        with patch.object(runner,'confirm') as confirm:
            self.assertEqual(self.call('watch_trial')['scheduled_date'],day(3))
            self.assertEqual(self.call('watch_trial')['status'],'already_scheduled')
            confirm.assert_called_once()
        self.assertEqual(self.call('watch_trial',cancel=True)['scheduled_date'],None)
        self.assertEqual(self.api.dates(),{321:day(2)})
        self.assertEqual(len(self.plan.s['sessions']),1)
