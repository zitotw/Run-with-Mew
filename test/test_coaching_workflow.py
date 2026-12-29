"""Scripted host choices exercise both routes, with only the remote services stubbed."""
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from test_publication import RunnerCase, day, runner, session


class CoachingWorkflowTest(RunnerCase):
    def select_material(self):
        source = self.path.parent / '偏好.epub'
        with ZipFile(source, 'w') as archive:
            archive.writestr('META-INF/container.xml', '<container><rootfiles><rootfile full-path="book.opf"/></rootfiles></container>')
            archive.writestr('book.opf', '<package><manifest><item id="one" href="one.xhtml"/></manifest><spine><itemref idref="one"/></spine></package>')
            archive.writestr('one.xhtml', '<html><body>因工作提早結束時，下次平日跑以 20 分鐘為上限。週末照原安排。</body></html>')
        with patch('references.choose', return_value=source):
            self.call('choose_training_file')
        section = self.call('read_training_section', location=1)
        draft = self.call('method_preview', save_draft=True, mode='primary', source=section['source'],
                          locations='第 1 章', cited_locations=[1], rules=section['text'])
        self.assertEqual(draft['draft']['provenance'],dict(reading_status='source_excerpt',unit='chapter',locations=[1],character_ranges={'1':[[0,section['end'],section['length']]]}))
        self.assertIsNone(self.call('runner_week')['method'])
        self.call('method_accept', key=draft['key'])
        return section

    def test_long_epub_continuation_and_saved_ranges(self):
        source=self.path.parent/'long.epub'
        content='跑' * 5999 + '🐱' + 'finish'
        with ZipFile(source,'w') as book:
            book.writestr('META-INF/container.xml','<container><rootfile full-path="book.opf"/></container>')
            book.writestr('book.opf','<package><manifest><item id="s" href="s.xhtml"/></manifest><spine><itemref idref="s"/></spine></package>')
            book.writestr('s.xhtml','<html><body>'+content+'</body></html>')
        with patch('references.choose',return_value=source):
            self.call('choose_training_file')
        first=self.call('read_training_section',location=1)
        end=self.call('read_training_section',location=1,offset=first['next_offset'])
        self.assertTrue(first['truncated'])
        self.assertIsNone(end['next_offset'])
        self.assertEqual(first['text']+end['text'],content)
        method=self.call('method_preview',mode='reference',source=source.name,rules='fixture',cited_locations=[1])
        self.assertEqual(method['draft']['provenance']['character_ranges']['1'],
                         [[0,6000,len(content)],[6000,len(content),len(content)]])

    def research(self):
        # These records exercise the HTTP/parser boundary, not an assessment of efficacy.
        search = BytesIO(b'{"esearchresult":{"idlist":["23752040"]}}')
        metadata = BytesIO(b'<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>23752040</PMID><Article><ArticleTitle>Does polarized training improve performance in recreational runners?</ArticleTitle></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>')
        with patch('references.urllib.request.urlopen', side_effect=[search, metadata]) as fetch, patch('references.time.sleep'):
            result = self.call('search_research', population=['recreational runners'], training=['training intensity distribution'])
        self.assertEqual(fetch.call_count, 2)
        self.assertIn('english', fetch.call_args_list[0].args[0])
        self.assertEqual(result['articles'][0]['pmid'], '23752040')
        self.assertEqual(result['articles'][0]['reading_status'], 'metadata_only')
        return result

    def first_week_and_short_run(self):
        season = '主賽 Goal。Practice 作為中途練習賽。'
        self.adopt([session('輕鬆跑', day(0)), session('平日跑', day(2)),
                    session('長跑', day(5), minutes=50)], season=season)
        week = self.call('runner_week', start=day(0))
        self.assertEqual(len(week['week']), 7)
        self.assertEqual([r['name'] for r in week['race_catalog'] if r['role']=='primary'], ['Goal'])
        self.assertEqual(sum(not items for items in week['week'].values()), 4)
        self.api.activities = [dict(activityId=9, startTimeLocal=day(0)+' 07:00:00', distance=3000, duration=18*60)]
        self.assertEqual(self.call('sync_runs')['query']['awaiting_match'], 1)
        review = self.call('training_review')
        key = week['week'][day(0)][0]['id']
        self.assertEqual(review['match_candidates'][0]['possible_runs'], ['9'])
        matched = self.call('match_runs', session_id=key, activity_ids=['9'])
        self.assertEqual(matched['planned']['steps'][0]['value'], 30*60)
        self.assertEqual(matched['actual'][0]['seconds'], 18*60)
        self.call('runner_feedback', date=day(0), note='臨時有工作來電而提早結束。下次仍有 30 分鐘。')
        self.api.writes.clear()
        return week

    def test_method_scope_citation_and_personal_adjustment_survive_adoption(self):
        section=self.select_material()
        options=dict(mode='principles',source=section['source'],rules='Use the selected weekday rule',
                     applies_when='Weekday sessions cut short by work',coaching_adjustment='Keep the weekend open')
        with self.assertRaises(runner.CoachError):
            self.call('method_preview',**options,cited_locations=[2])
        method=self.call('method_preview',**options,cited_locations=[1],save_draft=True)
        self.call('method_accept',key=method['key'])
        self.adopt([session('Easy',day(1),20)],local_only=True,use_adopted_method=True)
        source=self.plan.s['history'][-1]['sources'][0]
        self.assertEqual(source['provenance']['locations'],[1])
        self.assertEqual(source['applies_when'],options['applies_when'])
        self.assertEqual(source['coaching_adjustment'],options['coaching_adjustment'])

    def test_default_maintain(self):
        self.research()
        self.first_week_and_short_run()
        ctx = self.call('runner_week', start=day(0))
        self.assertIsNone(ctx['method'])
        self.assertTrue(ctx['guide'] and ctx['evidence'])
        reason = '原訂 30 分鐘，跑了 18 分鐘。因工作來電中斷，下次仍有原訂時段，保留本週課表。'
        self.call('save_review', decision='maintain', reason=reason, version=ctx['version'])
        self.assertEqual(self.call('training_review')['last_analysis']['reason'], reason)
        self.assertEqual(self.api.writes, [])

    def test_custom_adjust_next_weekday_only(self):
        section = self.select_material()
        before = self.first_week_and_short_run()
        ctx = self.call('runner_week', start=day(0))
        self.assertEqual(ctx['method']['source'], section['source'])
        self.assertIn('20 分鐘', ctx['method']['rules'])
        reason = '因工作中斷而少跑 12 分鐘；依跑者採用的「偏好」第 1 章，下次平日跑縮為 20 分鐘。'
        self.call('save_review', decision='short_term', reason=reason, version=ctx['version'])
        key = before['week'][day(2)][0]['id']
        self.adopt([session('平日跑', day(2), minutes=20, id=key)], reason=reason)
        after = self.call('runner_week', start=day(0))
        self.assertEqual(after['season'], before['season'])
        self.assertEqual(after['week'][day(5)], before['week'][day(5)])
        self.assertEqual(after['week'][day(0)][0]['activities'], ['9'])
        self.assertEqual(after['week'][day(2)][0]['steps'][0]['value'], 20*60)
        self.assertEqual(self.call('training_review')['last_analysis']['decision'], 'short_term')
        self.assertEqual(self.api.writes, [('update', 102)])
