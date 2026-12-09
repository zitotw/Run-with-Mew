"""Boundary cases for the calendar, partial Garmin summaries and retrieved references."""
from datetime import date, timedelta
from io import BytesIO
from unittest.mock import patch

from test_publication import RunnerCase, day, runner, session
from calendar_review import comparison


class ReviewBasisTest(RunnerCase):
    def test_week_retains_original_moves_and_cancellations(self):
        from calendar_review import calendar_context
        monday=date.today()+timedelta(days=7-date.today().weekday())
        self.adopt([session('Easy',str(monday),45)],local_only=True)
        key = next(iter(self.plan.s['sessions']))
        self.adopt([session('Shorter',str(monday+timedelta(days=2)),30,id=key)],local_only=True)
        self.adopt([dict(id=key,remove=True)],local_only=True)
        week=calendar_context(self.plan.s,monday+timedelta(days=7))['previous_calendar_week']
        record,=week['plan_history']
        self.assertEqual((record['original']['date'],record['original']['steps'][0]['value']), (str(monday),2700))
        self.assertEqual(record['revisions'][0]['session']['steps'][0]['value'],1800)
        self.assertEqual(record['status'],'cancelled')
        self.assertIsNone(week['recorded_km'])
        self.assertTrue(all(v['km'] is None for v in self.call('training_review',focus='recent_volume')['weeks']))
        self.call('sync_runs')
        self.assertEqual(self.call('training_review',focus='recent_volume')['weeks'][-1]['km'],0)

    def test_resume_long_abstract_and_cite_the_read_range(self):
        abstract = 'A' * 4500 + 'conclusion'
        xml = ('<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>111</PMID><Article>'
               '<Abstract><AbstractText>'+abstract+'</AbstractText></Abstract></Article></MedlineCitation>'
               '</PubmedArticle></PubmedArticleSet>').encode()
        with patch('references.urllib.request.urlopen',side_effect=[
                BytesIO(b'{"esearchresult":{"idlist":["111"]}}'),BytesIO(xml),BytesIO(xml)]), patch('references.time.sleep'):
            first,=self.call('search_research',training=['running'])['articles']
            self.assertTrue(first['truncated'])
            part=self.call('read_research_section',pmid='111',source='abstract',offset=first['next_offset'])
        self.assertEqual(part['text'],'conclusion')
        self.assertIsNone(part['next_offset'])
        cite=dict(pmid='111',passage_id=part['passage_id'],population='adults',limitation='fixture')
        review=self.call('save_review',decision='maintain',version=self.plan.s['version'],reason='fixture',research_citations=[cite])
        self.assertEqual((review['sources'][0]['offset'],review['sources'][0]['end']), (4500,len(abstract)))

    def test_incomplete_distance_keeps_confirmed_duration_without_hr(self):
        self.call('sync_runs')
        before=self.plan.s['checked']
        self.adopt([session('Easy',day(0),45)],local_only=True)
        key=next(iter(self.plan.s['sessions']))
        self.api.activities=[dict(activityId=1,startTimeLocal=day(0)+' 09:00:00',duration=3900),
                             {'activityId':2}]
        review=self.call('sync_runs')
        self.assertEqual(review['sync'],'partial')
        self.assertEqual(review['quality']['last_success'],before)
        self.assertEqual(review['quality']['last_query_attempt']['skipped_records'],1)
        self.assertFalse(review['quality']['checked_today'])
        self.call('match_runs',session_id=key,activity_ids=['1'])
        self.assertEqual(comparison(self.plan.s,date.today())['delta_seconds'],1200)
        actual=review['latest'][0]
        self.assertEqual(actual['measurement_basis'],dict(duration_seconds=True,distance_km=False,
                         fit_status='not_checked',heart_rate='missing'))
        self.assertIsNone(self.call('training_review',focus='recent_volume')['recorded_km_change'])
        self.api.activities=[dict(activityId=1,startTimeLocal=day(0)+' 09:00:00',duration=3900,distance=8000)]
        self.assertEqual(self.call('sync_runs')['sync'],'ok')
        self.assertEqual(comparison(self.plan.s,date.today())['matched_km'],8)

    def test_disappearing_run_remains_auditable_and_reappearance_restores_match(self):
        self.adopt([session('Easy',day(0),30)],local_only=True)
        key=next(iter(self.plan.s['sessions']))
        row=dict(activityId=7,startTimeLocal=day(0)+' 08:00:00',distance=5000,duration=1800)
        self.api.activities=[row]
        self.call('sync_runs')
        self.call('match_runs',session_id=key,activity_ids=['7'])
        self.api.activities=[{}]
        self.call('sync_runs')
        self.assertNotIn('absent_since',self.plan.s['runs']['7'])
        self.api.activities=[]
        self.call('sync_runs')
        self.assertIn('absent_since',self.plan.s['runs']['7'])
        recent=self.call('training_review',focus='recent_volume')
        self.assertEqual(recent['weeks'][-1]['km'],0)
        self.assertIsNone(recent['recorded_km_change'])
        today=comparison(self.plan.s,date.today())
        self.assertEqual((today['status'],today['missing_matched_ids']),('match_needs_review',['7']))
        self.assertNotIn('delta_seconds',today)
        self.api.activities=[row]
        self.call('sync_runs')
        self.assertEqual(comparison(self.plan.s,date.today())['matched_km'],5)
        self.api.activities=[]
        self.call('sync_runs')
        self.call('match_runs',session_id=key,activity_ids=[],replace=True)
        self.assertEqual(comparison(self.plan.s,date.today())['matched_ids'],[])

    def test_unlisted_research_input_stays_local(self):
        with patch('references.urllib.request.urlopen') as fetch:
            for args in ({'query':'free text'}, {'population':['person@example.invalid']},
                         {'training':['Activity 000001']}, {'training':['running'], 'note':'contact details'}):
                with self.assertRaises(runner.CoachError):
                    self.call('search_research',**args)
            fetch.assert_not_called()

    def test_monday_questions_use_different_date_windows(self):
        class Monday(date):
            @classmethod
            def today(cls):return cls(2027,1,4)
        self.plan.s.update(sync='ok',checked='2027-01-04T09:00:00',
                           query_window=dict(start='2026-12-08',end='2027-01-04'))
        for key,when,km in [('1','2026-12-28',10),('2','2027-01-04',4)]:
            self.plan.s['runs'][key]=dict(id=key,start=when+'T08:00:00',km=km,seconds=3600)
        with patch('personal.date',Monday):
            week=self.call('training_review',focus='last_week')['previous_calendar_week']
            trend=self.call('training_review',focus='recent_volume')
        self.assertEqual((week['start'],week['end'],week['recorded_km']),('2026-12-28','2027-01-03',10))
        self.assertEqual((trend['weeks'][-1]['start'],trend['weeks'][-1]['km']),('2026-12-29',4))
        self.assertEqual(trend['recorded_km_change'],-6)

    def test_research_reading_level_and_plan_history(self):
        search=b'{"esearchresult":{"idlist":["111","222"]}}'
        articles=b"""<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>111</PMID><Article>
          <ArticleTitle>Example</ArticleTitle><Abstract><AbstractText>Fixture abstract.</AbstractText></Abstract>
          </Article></MedlineCitation><PubmedData><ArticleIdList><ArticleId IdType="pmc">PMC333</ArticleId>
          </ArticleIdList></PubmedData></PubmedArticle><PubmedArticle><MedlineCitation><PMID>222</PMID>
          </MedlineCitation></PubmedArticle></PubmedArticleSet>"""
        full=b"""<article><front><article-meta><article-id pub-id-type="pmid">111</article-id></article-meta></front>
          <body><sec><title>Methods</title><p>Sample of recreational runners.</p></sec>
          <sec><title>Discussion</title><p>Fixture limitation.</p></sec></body></article>"""
        with patch('references.urllib.request.urlopen',side_effect=[BytesIO(s) for s in (search,articles,full,full)]), patch('references.time.sleep'):
            results=self.call('search_research',training=['running'])['articles']
            self.assertEqual([r['reading_status'] for r in results],['abstract_only','metadata_only'])
            args=dict(decision='maintain',version=self.plan.s['version'],reason='Individual recovery')
            cite=dict(pmid='111',population='recreational adults',limitation='small sample')
            self.assertEqual(self.call('save_review',**args,research_citations=[cite])['sources'][0]['reading_status'],'abstract_only')
            with self.assertRaises(runner.CoachError):
                self.call('save_review',**args,research_citations=[dict(cite,pmid='222')])
            toc=self.call('read_research_section',pmid='111')
            self.assertEqual(toc['status'],'contents')
            with self.assertRaises(runner.CoachError):
                self.call('save_review',**args,research_citations=[dict(cite,passage_id='unread')])
            part=self.call('read_research_section',pmid='111',section=1,paragraph=1)
        self.assertEqual(part['title'],'Methods')
        with patch('references.urllib.request.urlopen',side_effect=TimeoutError):
            self.assertEqual(self.call('read_research_section',pmid='111',section=2)['status'],'full_text_unavailable')
        draft=self.call('plan_preview',changes=[session('Easy',day(1),20)],version=self.plan.s['version'],
                        local_only=True,reason='Personal recovery',research_citations=[dict(cite,passage_id=part['passage_id'])])
        self.call('plan_accept',draft_key=draft['preview']['key'])
        stored=runner.Plan(self.path).s['history'][-1]
        self.assertEqual(stored['reason'],'Personal recovery')
        self.assertEqual(stored['sources'][0]['reading_status'],'full_text_excerpt')
        self.assertEqual(stored['sources'][0]['paragraph'],1)
        self.assertNotIn('text',stored['sources'][0])
