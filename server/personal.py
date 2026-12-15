"""Runner-owned plan and activity summaries. Called under one local operation lock."""
from datetime import date, datetime, timedelta
import hashlib
import storage
from activity_sync import ActivitySync
from publication_queue import PublicationQueue
from insights import feedback_context, trends
from uuid import uuid4
from run_analysis import number, visible_run
from calendar_review import covers, local_window, calendar_context, data_quality, total_or_unknown
from publish import CoachError, build, check, iso

def now():
    return datetime.now().astimezone().isoformat(timespec='seconds')

def primary_race(races):
    return next((race for race in races if race['role'] == 'primary'), None)

class Plan(ActivitySync, PublicationQueue):
    def __init__(self,path):
        path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.path=path
        check(path.exists() or not any(storage.backup(path,i).exists() for i in (1,2,3)),
              'Runner file missing. Review backup_status and restore_backup before making changes.')
        self.s=storage.load(path) if path.exists() else dict(
            version=0,races=[],availability='',limits='',baseline='',goal='',season='',runs={},sessions={},matches={},
            history=[],feedback=[],registry={},queue=[],auto=True,account=None,sync='never',checked=None,method=None)
    def save(self):
        storage.save(self.path, self.s)

    def bind(self,api):
        uid=getattr(api,'profile_id',None)
        check(type(uid) is int and uid>0,"無法辨認 Garmin 帳戶")
        account=hashlib.sha256(str(uid).encode()).hexdigest()
        check(self.s['account'] in (None,account),"目前 Garmin 帳號與此個人計畫不符，請連回原帳號")
        if self.s['account'] is None:
            self.s['account']=account
            self.save()
    def profile(self, a):
        fields = ('races', 'availability', 'limits', 'baseline', 'goal')
        updates = {field: a[field] for field in fields if field in a}
        check(updates, "請提供要設定的項目")
        check(a.get('version', 0) == self.s['version'] or
              ('version' not in a and all(self.s[k] == v for k,v in updates.items())), "設定已更新，請重新讀取")
        races = updates.get('races', self.s['races'])
        check(isinstance(races, list) and len(races) <= 100, "最多可記錄 100 場賽事")
        check(sum(r.get('role') == 'primary' for r in races) <= 1, "同一時間只能有一場主要目標賽事")
        for r in races:
            iso(r['date'])
            check(r['name'].strip() and 0<float(r['km'])<=1000 and r['role'] in ('primary','secondary','practice'),"賽事需名稱、距離、角色")
        target = primary_race(races)
        if any(self.s[field] != value for field, value in updates.items()):
            if target != primary_race(self.s['races']) and self.s['season']:
                self.s['history'].append(dict(at=now(), reason='主要目標變更', previous_season=self.s['season'],
                                              version=self.s['version']))
                self.s['season'] = ''
            self.s.update(updates)
            self.s['version'] += 1
            self.save()
        return {'version': self.s['version'], 'races': races, 'planning_mode': 'race' if target else 'weekly'}
    def context(self,start):
        start=iso(start)
        days={str(start+timedelta(days=i)):[] for i in range(7)}
        for k,v in self.s['sessions'].items():
            if v['date'] in days and not v['removed']:
                ids = self.s['matches'].get(k, [])
                present = [i for i in ids if i in self.s['runs'] and not self.s['runs'][i].get('absent_since')]
                days[v['date']].append(dict(v, skipped=k in self.s.get('skipped', {}), activities=present, missing_matched_ids=[i for i in ids if i not in present]))
        return dict({k:self.s[k] for k in ('version','races','limits','availability','baseline','goal','season','method','sync','checked','auto')},
                    planning_mode='race' if primary_race(self.s['races']) else 'weekly',
                    week=days,feedback=feedback_context(self.s,date.today())['recent'],history=self.s['history'][-6:],pending=len(self.s['queue']))
    def prepare_draft(self,a,sources=None):
        check(self.s['availability'].strip(), "請先提供這週或平常可以跑步的時段")
        check(a['version'] == self.s['version'], "課表已更新，請先讀取最新版本")
        check(a['reason'].strip() and len(a['changes'])<=100,"請說明調整原因，每次最多 100 堂")
        current=self.s['sessions'].copy();edited={}
        for r in a['changes']:
            key=r.get('id')
            if key:
                old=current.get(key)
                check(old and not old['removed'] and not self.s['matches'].get(key) and iso(old['date'])>=date.today(),"找不到可修改的未完成課程")
            else:key=uuid4().hex
            check(key not in edited,"同一課程重複修改")
            if r.get('remove') is True:
                check(key in current,"取消需要原課程 ID")
                v=dict(current[key],removed=True)
            else:
                check('date' in r, 'Supply a date for a new or revised workout.')
                check(iso(r['date'])>=date.today(),"過去課表受保護")
                previous = current.get(key, {})
                name = r.get('name', previous.get('name'))
                steps = r.get('steps', previous.get('steps'))
                build(name, 'preview', steps)
                v=dict(id=key,date=r['date'],name=name,steps=steps,removed=False)
            current[key]=edited[key]=v
        dates=[v['date'] for v in current.values() if not v['removed']]
        check(len(dates)==len(set(dates)),"同一天有重複課表")
        d=dict(key=uuid4().hex,version=a['version'],changes=edited,reason=a['reason'],season=a.get('season',self.s['season']),
               local_only=a.get('local_only',False),sources=sources or [])
        return dict(preview=d, publication_destination='garmin_connect' if self.s['auto'] and not d['local_only'] else 'local_only',
                    before={k:self.s['sessions'].get(k) for k in edited})
    def draft(self,a,sources=None):
        preview = self.prepare_draft(a, sources)
        self.s['draft'] = preview['preview']
        self.save()
        return preview
    def _set_pending_publication(self, key, pending):
        """A skipped workout holds its publication until the runner restores it."""
        queue = self.s['queue']
        if key in queue:
            queue.remove(key)
        self.s.get('skipped_pending', {}).pop(key, None)
        if pending and self.s['auto']:
            if key in self.s.get('skipped', {}):
                self.s.setdefault('skipped_pending', {})[key] = True
            else:
                queue.append(key)

    def set_skipped(self, key, skipped):
        session = self.s['sessions'].get(key)
        check(session and not session['removed'] and iso(session['date']) <= date.today()
              and not self.s['matches'].get(key), '只能更正已到日期且尚未配對的課程')
        records = self.s.get('skipped', {})
        if skipped != (key in records):
            pending = key in self.s['queue'] or self.s.get('skipped_pending', {}).get(key, False)
            if skipped:
                self.s.setdefault('skipped', {})[key] = now()
            else:
                del records[key]
            self._set_pending_publication(key, pending and iso(session['date']) == date.today())
            self.s['version'] += 1
            self.save()
        remote = self.s['registry'].get(key, {})
        return dict(session_id=key, skipped=skipped, remote_scheduled_date=remote.get('date'),
                    remote_pending_review=bool(remote.get('pending')))

    def set_publishing(self, enabled):
        if enabled != self.s['auto']:
            if not enabled:
                self.s['queue'].clear()
                self.s.pop('skipped_pending', None)
            self.s['auto'] = enabled
            self.s['version'] += 1
            self.save()
        return dict(enabled=enabled, pending=len(self.s['queue']))

    def adopt(self,key):
        d=self.s.get('draft')
        check(d and d['key']==key and d['version']==self.s['version'],"草稿已過期，請重新預覽")
        return self.commit(d)
    def commit(self,d):
        for k,v in d['changes'].items():
            old=self.s['sessions'].get(k)
            check(iso(v['date'])>=date.today() and (not old or iso(old['date'])>=date.today()),"草稿日期已過")
        for k, item in d['changes'].items():
            if item['removed'] or self.s['sessions'].get(k, {}).get('date') != item['date']:
                self.s.get('skipped', {}).pop(k, None)
            self._set_pending_publication(k, not d['local_only'])
        self.s['sessions'].update(d['changes'])
        self.s.update(season=d['season'],version=self.s['version']+1,draft=None)
        self.s['history'].append(dict(at=now(),reason=d['reason'],version=self.s['version'],changes=d['changes'],local_only=d['local_only'],sources=d.get('sources',[])))
        self.save()
        return dict(committed=True,changed_sessions=len(d['changes']),version=self.s['version'],pending=len(self.s['queue']),local_only=d['local_only'])
    def set_hr_zones(self, args):
        method = args['method']
        if method == 'custom_bpm':
            bounds = args.get('bounds_bpm')
            check(set(args) == {'method', 'bounds_bpm'} and isinstance(bounds, list) and len(bounds) == 6
                  and all(number(v, 30, 240) for v in bounds) and all(a < b for a, b in zip(bounds, bounds[1:])),
                  'Provide the five increasing lower bounds and the upper limit of zone 5 in BPM.')
            settings = dict(method=method, bounds_bpm=bounds)
        elif method == 'kfcs_hrr':
            rest, maximum = args.get('standing_rest_hr'), args.get('max_hr')
            check(set(args) == {'method', 'standing_rest_hr', 'max_hr'} and number(rest, 30, 240)
                  and number(maximum, 30, 240) and rest < maximum, 'Provide standing resting HR and maximum HR.')
            bounds = [round(rest + (maximum - rest) * pct / 100, 6) for pct in (59, 74, 84, 88, 95, 100)]
            settings = dict(method=method, standing_rest_hr=rest, max_hr=maximum, bounds_bpm=bounds)
        else:
            check(args == {'method': 'clear'}, 'Unknown heart rate zone settings.')
            settings = None
        if settings != self.s.get('hr_zones'):
            self.s.setdefault('zone_history', []).append(dict(at=now(), previous=self.s.get('hr_zones'), settings=settings))
            self.s['hr_zones'] = settings
            self.s['version'] += 1
            self.save()
        return dict(hr_zones=settings)

    def set_sensor_quality(self, sensor, status, activity_id=None):
        check(sensor in ('hr', 'speed', 'altitude') and status in ('excluded', 'unverified', 'runner_confirmed'),
              '請指定感測器和品質狀態')
        if activity_id is not None:
            check(activity_id in self.s['runs'], 'Unknown run')
            overrides = self.s.setdefault('activity_sensors', {}).setdefault(activity_id,{})
            overrides[sensor] = status
            self.save()
            return dict(sensor_quality=overrides, activity_id=activity_id)
        self.s.setdefault('sensor_quality', {})[sensor] = status
        self.save()
        return dict(sensor_quality=self.s['sensor_quality'])

    def set_terrain(self, activity_id, terrain):
        check(activity_id in self.s['runs'] and terrain in ('flat', 'unknown'), '請指定已同步活動')
        self.s.setdefault('terrain', {})[activity_id] = terrain
        self.save()
        return visible_run(self.s, self.s['runs'][activity_id])

    def record_feedback(self, day, note, scope=None, until=None):
        iso(day)
        check(note.strip(), '回饋內容不能留白')
        record = dict(date=day, note=note[:3000], at=now())
        if scope:
            check(scope in ('temporary','ongoing','constraint'), 'Unknown feedback scope')
            record['scope'] = scope
        if until:
            check(iso(until) >= iso(day), 'Feedback expiry must follow the report.')
            record['until'] = until
        self.s['feedback'].append(record)
        self.s['version'] += 1
        self.save()
        return dict(status='saved', feedback=record, version=self.s['version'])

    def review(self, focus=None):
        today=date.today()
        if focus in ('eight_weeks','twelve_weeks','year'):
            return trends(self.s,today,{'eight_weeks':56,'twelve_weeks':84,'year':365}[focus])
        runs=[r for r in self.s['runs'].values() if not r.get('absent_since')]
        absent=[r['start'][:10] for r in self.s['runs'].values() if r.get('absent_since')]
        weeks=[]
        for n in reversed(range(4)):
            end=today-timedelta(days=7*n);start=end-timedelta(days=6)
            batch=[a for a in runs if str(start)<=a['start'][:10]<=str(end)]
            query=self.s.get('query_window') or {}
            covered = covers(local_window(self.s), start, end)
            km=total_or_unknown(batch,'km') if covered else None
            seconds=total_or_unknown(batch,'seconds') if covered else None
            cached = sorted({f for r in batch for f in r.get('cached_fields', {})})
            weeks.append(dict(start=str(start),end=str(end), cached_fields=cached,
                latest_query_covers_period=covers(query, start, end), local_history_covers_period=covered,
                absent_count=sum(str(start)<=d<=str(end) for d in absent),
                runs=len(batch),km=round(km,2) if km is not None else None,
                minutes=round(seconds/60) if seconds is not None else None,
                longest_km=max((a['km'] for a in batch),default=0) if km is not None else None))
        if focus is not None:
            check(focus in ('last_week','recent_volume','yesterday'),'Unknown review period')
            if focus=='recent_volume':
                older, recent=weeks[-2:]
                current=self.s['sync']=='ok' and (self.s['checked'] or '')[:10]==str(today)
                comparable=current and all(w['local_history_covers_period'] and w['km'] is not None and 'km' not in w['cached_fields'] and not w['absent_count']
                                           for w in (older,recent))
                return dict(focus=focus, quality=data_quality(self.s,today), weeks=weeks,
                            recorded_km_change=round(recent['km']-older['km'],2) if comparable else None)
            facts=calendar_context(self.s,today,include_week=focus=='last_week')
            if focus=='last_week':
                return dict(focus=focus,quality=facts['quality'],previous_calendar_week=facts['previous_calendar_week'])
            return dict(focus=focus,quality=facts['quality'],yesterday=facts['yesterday'],
                        yesterday_runs=facts['yesterday_runs'],feedback=feedback_context(self.s,today)['recent'])
        used={i for ids in self.s['matches'].values() for i in ids}
        candidates=[dict(session_id=k,date=v['date'],name=v['name'],steps=v['steps'],possible_runs=[a['id'] for a in runs if a['start'][:10]==v['date'] and a['id'] not in used])
            for k,v in self.s['sessions'].items() if not v['removed'] and k not in self.s.get('skipped',{}) and not self.s['matches'].get(k) and str(today-timedelta(days=14))<=v['date']<=str(today)]
        return dict(**calendar_context(self.s,today), weeks=weeks,latest=[visible_run(self.s,r) for r in sorted(runs,key=lambda a:a['start'],reverse=True)[:20]],match_candidates=candidates,
                    feedback=feedback_context(self.s,today)['recent'],sync=self.s['sync'],checked=self.s['checked'],last_analysis=self.s.get('analysis'),baseline=self.s['baseline'])
    def match(self,k,ids,replace=False,cross_date_confirmed=False):
        sess=self.s['sessions'].get(k)
        check(sess and not sess['removed'] and (ids or replace) and all(
            i in self.s['runs'] and not self.s['runs'][i].get('absent_since') for i in ids), "找不到目前可確認的課程或活動")
        previous = set(self.s['matches'].get(k, []))
        different = [i for i in set(ids) - previous if self.s['runs'][i]['start'][:10] != sess['date']]
        check(not different or cross_date_confirmed is True,
              'Activity and plan dates differ. Ask the runner before matching across dates.')
        if different:
            self.s['history'].append(dict(at=now(), reason='runner_confirmed_cross_date',
                                          session_id=k, activity_ids=sorted(different)))
        check(replace or all(i in self.s['runs'] and not self.s['runs'][i].get('absent_since') for i in previous),
              "既有配對在同步中缺少，請先與跑者核對")
        used={i for other,v in self.s['matches'].items() if other!=k for i in v}
        check(not used.intersection(ids),"活動已配對其他課程")
        matched = sorted(set(ids) if replace else previous.union(ids))
        if matched != self.s['matches'].get(k, []) or k in self.s.get('skipped', {}):
            self.s.get('skipped', {}).pop(k, None)
            if matched:
                self._set_pending_publication(k, False)
            else:
                self.s.get('skipped_pending', {}).pop(k, None)
            self.s['matches'][k] = matched
            self.s['version'] += 1
            self.save()
        return dict(planned=sess,actual=[visible_run(self.s,self.s['runs'][i]) for i in matched])
