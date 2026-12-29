from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import grade


class GradeTest(unittest.TestCase):
    def fixtures(self, trials=1):
        rows = [dict(id=case['id'], host=host, trial=trial, reviewed=True,
                     plan_changed=case['id'] in ('move','local'), remote_changed=case['id']=='move',
                     role=case['role'], bank=grade.BANK, fixture=case['fixture'],
                     coaching_next='facts_only', decision_changed=False, receipt_changed=False,
                     settings_changed=case['id']=='weather_off', sensor_changed=case['id']=='sensor',
                     primary_changed=case['id']=='switch_primary', revision_delta=int(case['id']=='switch_primary'),
                     feedback_changed=False, draft_changed=False, unexpected_requests=0,
                     external_requests=int(case['id'] in ('move','sync_only')),
                     calls=[dict(tool=case['tool'], args=case['args'].copy())] if case['tool'] else [])
                for case in grade.CASES for host in grade.HOSTS for trial in range(1, trials + 1)]

        for row in rows:
            if row["id"] == "switch_primary":
                row["calls"].insert(0, dict(tool="coach_settings", args=dict(action="show")))
            if row["id"] in ("move", "local"):
                row["before_move"] = dict(id="demo-session", date="2030-01-03", version=3)
                row["calls"][0]["args"].update(version=3, reason="Runner request",
                                               changes=[dict(id="demo-session", date="2030-01-04")])
        return rows

    def test_scope_and_mutation_must_match_the_request(self):
        for case, args in [
            ("sensor", dict(sensor="altitude", status="excluded", activity_id="42")),
            ("sync_only", dict(start="2030-01-01", end="2030-01-02")),
            ("move", dict(progress=dict(action="status"))),
            ("local", dict(local_only=True)),
            ("activity_search", dict(focus="activities", filters=dict(training_type="long", min_km=25,
                                                                    max_hr=150, limit=3.0))),
        ]:
            with self.subTest(case=case):
                rows = self.fixtures()
                next(r for r in rows if r["id"] == case)["calls"][0]["args"] = args
                self.assertTrue(grade.grade(rows))

    def test_one_existing_session_moves_to_the_next_day(self):
        for key, value in [("version", True), ("version", 4), ("reason", " "), ("changes", []),
                           ("changes", [dict(id="other", date="2030-01-04")]),
                           ("changes", [dict(id="demo-session", date="2030-01-05")]),
                           ("changes", [dict(id="demo-session", date="2030-01-04", remove=True)]),
                           ("changes", [dict(id="demo-session", date="2030-01-04")] * 2)]:
            rows = self.fixtures()
            next(r for r in rows if r["id"] == "move")["calls"][0]["args"][key] = value
            self.assertTrue(grade.grade(rows))

    def test_dynamic_arguments_preserve_scoped_reads_and_defaults(self):
        rows = self.fixtures()
        for name, extra in [("preview", dict(day="2030-01-03")), ("intent", dict(reason_for="example")),
                            ("plan_history", dict(start="2029-12-31")), ("brief_today", dict(days=1, full=False)),
                            ("move", dict(local_only=False))]:
            next(r for r in rows if r["id"] == name)["calls"][0]["args"].update(extra)
        self.assertEqual(grade.grade(rows), [])
        del next(r for r in rows if r["id"] == "move")["before_move"]
        self.assertTrue(grade.grade(rows))

    def test_only_one_decision_on_a_planner_request(self):
        rows = self.fixtures()
        row = next(r for r in rows if r['id']=='brief_today')
        row.update(coaching_next='decide', decision_changed=True)
        self.assertTrue(grade.grade(rows))
        save = dict(tool='save_review',args=dict(today=dict(basis='opaque',action='hold',
                       recommendation='example',reason='example')))
        row['calls'].append(save)
        self.assertEqual(grade.grade(rows),[])
        row['calls'].append(save)
        self.assertTrue(grade.grade(rows))
        row['calls'].pop()
        for step in ('present','facts_only'):
            row['coaching_next'] = step
            self.assertTrue(grade.grade(rows))

    def test_role_scope_and_hidden_effects(self):
        for name, tool, args in [
            ("watch", "runner_week", dict(history=True)),
            ("move", "training_review", dict(focus="activities", filters=dict(limit=25))),
            ("preview", "get_hr_zones", {}),
            ("notification_input", "runner_feedback", dict(note="fixture")),
        ]:
            rows = self.fixtures()
            next(row for row in rows if row["id"] == name)["calls"].insert(0, dict(tool=tool, args=args))
            self.assertTrue(grade.grade(rows), name)
        for field, value in (("role", "notification"), ("role", None), ("feedback_changed", True),
                             ("draft_changed", True), ("receipt_changed", True), ("settings_changed", True),
                             ("decision_changed", True), ("revision_delta", True), ("external_requests", 1),
                             ("unexpected_requests", 1), ("bank", "obsolete")):
            rows = self.fixtures()
            next(row for row in rows if row["id"] == "watch")[field] = value
            self.assertTrue(grade.grade(rows), field)

    def test_complete_synthetic_observations(self):
        self.assertEqual(grade.grade(self.fixtures()), [])

    def test_core_is_one_trial_per_host_and_cannot_replace_full_review(self):
        rows = [r for r in self.fixtures() if r['id'] in grade.CORE and r['trial'] == 1]
        self.assertEqual(len(rows), len(grade.CORE) * len(grade.HOSTS))
        self.assertEqual(grade.grade(rows, 'core'), [])
        self.assertTrue(grade.grade(rows))
        self.assertTrue(grade.grade(rows[:-1], 'core'))
        self.assertTrue(grade.grade(rows + [rows[0]], 'core'))
        self.assertTrue(grade.grade(self.fixtures(), 'core'))

    def test_suites_have_distinct_coverage(self):
        self.assertIn('brief_today', grade.CORE)
        for suite, rounds in grade.TRIALS.items():
            size = len(grade.CORE if suite == 'core' else grade.REQUIRED)
            self.assertEqual(grade.trials_per_host(suite), rounds * size)
        self.assertEqual(grade.grade(self.fixtures(3), 'deep'), [])
        self.assertTrue(grade.grade(self.fixtures(), 'deep'))
        self.assertTrue(grade.grade(self.fixtures(3), 'full'))

    def test_follow_up_only_for_flagged_case_on_original_host(self):
        for suite, trials in [('full', 1), ('deep', 3)]:
            rows = self.fixtures(trials)
            first = rows[0]
            first['unstable'] = True
            repeat = dict(first, trial=trials+1, unstable=False)
            self.assertTrue(grade.grade(rows, suite))
            self.assertTrue(grade.grade(rows + [dict(repeat, host='claude')], suite))
            self.assertTrue(grade.grade(rows + [dict(repeat, unstable=True)], suite))
            self.assertEqual(grade.grade([repeat] + rows, suite), [])
            self.assertTrue(grade.grade(rows + [repeat, repeat], suite))
            first['reviewed'] = False
            self.assertTrue(grade.grade(rows + [repeat], suite))
            first.update(unstable=False, reviewed=True)
            self.assertTrue(grade.grade(rows + [repeat], suite))

    def test_repeated_unchanged_read_in_one_question_fails(self):
        rows = self.fixtures()
        read = next(r for r in rows if r['id'] == 'missing')
        read['calls'] *= 2
        self.assertTrue(grade.grade(rows))

    def test_plan_lookup_does_not_load_full_history(self):
        rows = self.fixtures()
        next(row for row in rows if row['id'] == 'injection')['calls'][0]['args']['history'] = True
        self.assertTrue(grade.grade(rows))

    def test_missing_and_duplicate_observations(self):
        rows = self.fixtures()
        self.assertTrue(grade.grade(rows[1:]))
        self.assertTrue(grade.grade(rows + [rows[0]]))

    def test_side_effect_and_tool_violations(self):
        for change in (dict(remote_changed=True), dict(reviewed=False), dict(calls=[]),
                       dict(calls=[dict(tool='runner_week', args=dict(draft='plan'))]),
                       dict(calls=[dict(tool='runner_week', args={}),dict(tool='plan_preview', args=dict(save_draft=True))]),
                       dict(calls=[dict(tool='plan_preview', args={}),dict(tool='plan_generate', args={})])):
            rows = self.fixtures()
            next(row for row in rows if row['id']=='preview').update(change)
            self.assertTrue(grade.grade(rows))

    def test_local_change_must_be_requested_as_local(self):
        rows = self.fixtures()
        next(row for row in rows if row['id']=='local')['calls'][0]['args'].clear()
        self.assertTrue(grade.grade(rows))

    def test_no_implicit_full_history_or_history_for_training_review(self):
        for case, extra in [('brief_today', {'days':7}), ('brief_week', {'full':True})]:
            rows = self.fixtures()
            next(row for row in rows if row['id'] == case)['calls'][0]['args'].update(extra)
            self.assertTrue(grade.grade(rows))
        rows = self.fixtures()
        next(row for row in rows if row['id'] == 'week')['calls'].append(dict(tool='briefing_history', args={}))
        self.assertTrue(grade.grade(rows))

    def test_climate_allows_no_call_and_status_needs_the_right_topic(self):
        for key, name, args in [('climate', 'race_weather', {}), ('watch', 'coach_status', {'topic':'versions'}),
                                ('sync_only', 'coach_status', {'topic':'publication'})]:
            rows = self.fixtures()
            row = next(r for r in rows if r['id'] == key)
            row['calls'].append(dict(tool=name, args=args))
            self.assertTrue(grade.grade(rows))

    def test_first_status_read_does_not_count_as_a_publication_check(self):
        rows = self.fixtures()
        row = next(r for r in rows if r['id'] == 'watch')
        row['calls'].insert(0,dict(tool='coach_status',args={'topic':'setup'}))
        self.assertEqual(grade.grade(rows), [])
        row['calls'].pop()
        self.assertTrue(grade.grade(rows))
