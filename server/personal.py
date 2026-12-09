"""Runner-owned plan and activity summaries. Called under one local operation lock."""
from datetime import date, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import tempfile
from uuid import uuid4
from run_analysis import garmin_profile_zones, number, visible_run
from calendar_review import covers, local_window, calendar_context, data_quality, total_or_unknown
from publish import CoachError, build, check, iso, open_rotation, send

def now():
    return datetime.now().astimezone().isoformat(timespec='seconds')

def primary_race(races):
    return next((race for race in races if race['role'] == 'primary'), None)

def publication_groups(keys, sessions, registry):
    """Move the occupant of a destination first. A cycle must free one slot."""
    occupants = {registry[k]['date']: k for k in keys if registry.get(k, {}).get('date')}
    visited = set()
    for start in keys:
        path = []
        position = {}
        key = start
        while key is not None and key not in visited:
            visited.add(key)
            position[key] = len(path)
            path.append(key)
            item = sessions[key]
            occupant = None if item['removed'] else occupants.get(item['date'])
            key = None if occupant == key else occupant
        if key in position:
            cycle_start = position[key]
            yield path[cycle_start:][::-1]
            path = path[:cycle_start]
        for key in reversed(path):
            yield [key]


class Plan:
    def __init__(self,path):
        path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.path=path
        self.s=json.loads(path.read_text()) if path.exists() else dict(
            version=0,races=[],availability='',limits='',baseline='',goal='',season='',runs={},sessions={},matches={},
            history=[],feedback=[],registry={},queue=[],auto=True,account=None,sync='never',checked=None,method=None)
    def save(self):
        with tempfile.NamedTemporaryFile(mode='w',dir=self.path.parent,delete=False) as f:
            json.dump(self.s,f,ensure_ascii=False,allow_nan=False);f.flush();os.fsync(f.fileno())
        os.replace(f.name,self.path)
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
        check(a.get('version', self.s['version']) == self.s['version'], "設定已更新，請重新讀取")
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
                    week=days,feedback=self.s['feedback'][-8:],history=self.s['history'][-6:],pending=len(self.s['queue']))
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
        return dict(committed=True,version=self.s['version'],pending=len(self.s['queue']),local_only=d['local_only'])
    def import_runs(self,api):
        self.bind(api)
        today=date.today()
        days = 7 if self.s.get('year_history_synced') else 365
        start = today - timedelta(days=days - 1)
        if self.s['checked'] and self.s.get('query_window'):
            start = min(start, iso(self.s['query_window']['end']) - timedelta(days=1))
        if not self.s.get('hr_zones'):
            self.s['garmin_zone_profile'] = garmin_profile_zones(api)
        status = self._import_window(api, start, today, routine=True)
        backlog = sorted((r.get('observed_at', ''), r['start'][:10]) for r in self.s['runs'].values()
                         if r.get('missing_fields') and not r.get('absent_since') and r['start'][:10] < str(start))
        if backlog:
            repair_day = iso(backlog[0][1])
            try:
                self._import_window(api, repair_day, repair_day, routine=False)
            except Exception:
                if self.s.get('range_query', {}).get('status') != 'failed':
                    raise
        return status

    def resync_range(self, api, start, end):
        self.bind(api)
        status = self._import_window(api, start, end, routine=False)
        return dict(status=status, query=self.s['range_query'])

    def _import_window(self, api, start, end, *, routine):
        attempt=dict(start=str(start),end=str(end),at=now(),status='in_progress',skipped_records=0,
                     incomplete_summaries=0)
        if routine:
            self.s.update(sync='in_progress', query_attempt=attempt)
        else:
            self.s['range_query'] = attempt
        self.save()
        try:
            rows=api.get_activities_by_date(str(start),str(end),activitytype='running')
            check(isinstance(rows,list),"活動清單不完整")
            incoming={}
            for r in rows:
                try:
                    key=str(r['activityId'])
                    if not key.isascii() or not key.isdecimal():
                        raise ValueError
                    t=datetime.fromisoformat(r['startTimeLocal'])
                except (ValueError,KeyError,TypeError):
                    attempt['skipped_records']+=1
                    continue
                if not start <= t.date() <= end:
                    continue
                km=round(r['distance']/1000,3) if number(r.get('distance')) else None
                duration=r.get('duration')
                seconds=round(duration) if number(duration) else None
                if km is None or seconds is None:
                    attempt['incomplete_summaries']+=1
                incoming[key]=dict(id=key,start=t.isoformat(),km=km,seconds=seconds,hr=r.get('averageHR'),
                    max_hr=r.get('maxHR'),ascent=r.get('elevationGain'),observed_at=attempt['at'],
                    pace_sec_km=round(seconds/km) if seconds is not None and km else None)
        except Exception:
            attempt['status']='failed'
            if routine:
                self.s['sync'] = 'failed'
            self.save()
            raise
        for key, activity in incoming.items():
            previous = self.s['runs'].get(key, {})
            missing = [k for k in ('seconds', 'km') if activity[k] is None]
            if missing:
                activity['missing_fields'] = missing
                for field in missing:
                    if previous.get(field) is not None:
                        activity[field] = previous[field]
                        activity.setdefault('cached_fields', {})[field] = previous.get('cached_fields', {}).get(
                            field, previous.get('observed_at'))
                if activity['km'] and activity['seconds'] is not None:
                    activity['pace_sec_km'] = round(activity['seconds'] / activity['km'])
            if previous.get('garmin_activity_zones') and all(previous.get(k) == activity[k] for k in ('start','seconds','km')):
                activity['garmin_activity_zones'] = previous['garmin_activity_zones']
            if previous.get('fit', {}).get('status') == 'available' and all(
                    previous.get(k)==activity[k] for k in ('start','seconds','km')):
                activity['fit'] = previous['fit']
        self.s['runs'].update(incoming)
        complete=not (attempt['skipped_records'] or attempt['incomplete_summaries'])
        attempt['status']='ok' if complete else 'partial'
        if routine:
            self.s['sync'] = attempt['status']
        if not attempt['skipped_records']:
            for key, previous in self.s['runs'].items():
                if key not in incoming and attempt['start'] <= previous['start'][:10] <= attempt['end']:
                    previous.setdefault('absent_since', attempt['at'])
        if routine and not attempt['skipped_records']:
            previous_window = local_window(self.s)
            history_start = min(str(start), previous_window.get('start', str(start)))
            self.s['history_window'] = dict(start=history_start, end=str(end))
            self.s.update(year_history_synced=True,checked=now(),query_window=dict(start=str(start),end=str(end)))
        self.save()
        return attempt['status']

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
            self.s['hr_zones'] = settings
            self.s['version'] += 1
            self.save()
        return dict(hr_zones=settings)

    def set_sensor_quality(self, sensor, status):
        check(sensor in ('hr', 'speed', 'altitude') and status in ('excluded', 'unverified', 'runner_confirmed'),
              '請指定感測器和品質狀態')
        self.s.setdefault('sensor_quality', {})[sensor] = status
        self.save()
        return dict(sensor_quality=self.s['sensor_quality'])

    def set_terrain(self, activity_id, terrain):
        check(activity_id in self.s['runs'] and terrain in ('flat', 'unknown'), '請指定已同步活動')
        self.s.setdefault('terrain', {})[activity_id] = terrain
        self.save()
        return visible_run(self.s, self.s['runs'][activity_id])

    def record_feedback(self, day, note):
        iso(day)
        check(note.strip(), '回饋內容不能留白')
        record = dict(date=day, note=note[:3000], at=now())
        self.s['feedback'].append(record)
        self.s['version'] += 1
        self.save()
        return dict(status='saved', feedback=record, version=self.s['version'])

    def review(self, focus=None):
        today=date.today()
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
            weeks.append(dict(start=str(start),end=str(end),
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
                comparable=current and all(w['local_history_covers_period'] and w['km'] is not None and not w['absent_count']
                                           for w in (older,recent))
                return dict(focus=focus, quality=data_quality(self.s,today), weeks=weeks,
                            recorded_km_change=round(recent['km']-older['km'],2) if comparable else None)
            facts=calendar_context(self.s,today,include_week=focus=='last_week')
            if focus=='last_week':
                return dict(focus=focus,quality=facts['quality'],previous_calendar_week=facts['previous_calendar_week'])
            return dict(focus=focus,quality=facts['quality'],yesterday=facts['yesterday'],
                        yesterday_runs=facts['yesterday_runs'],feedback=self.s['feedback'][-8:])
        used={i for ids in self.s['matches'].values() for i in ids}
        candidates=[dict(session_id=k,date=v['date'],name=v['name'],steps=v['steps'],possible_runs=[a['id'] for a in runs if a['start'][:10]==v['date'] and a['id'] not in used])
            for k,v in self.s['sessions'].items() if not v['removed'] and k not in self.s.get('skipped',{}) and not self.s['matches'].get(k) and str(today-timedelta(days=14))<=v['date']<=str(today)]
        return dict(**calendar_context(self.s,today), weeks=weeks,latest=[visible_run(self.s,r) for r in sorted(runs,key=lambda a:a['start'],reverse=True)[:20]],match_candidates=candidates,
                    feedback=self.s['feedback'][-8:],sync=self.s['sync'],checked=self.s['checked'],last_analysis=self.s.get('analysis'),baseline=self.s['baseline'])
    def match(self,k,ids,replace=False):
        sess=self.s['sessions'].get(k)
        check(sess and not sess['removed'] and (ids or replace) and all(
            i in self.s['runs'] and not self.s['runs'][i].get('absent_since') for i in ids), "找不到目前可確認的課程或活動")
        previous = set(self.s['matches'].get(k, []))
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
    def flush(self, api, limit=5, earliest_first=False):
        check(self.s['auto'], "課表自動同步已關閉")
        self.bind(api)
        queue = self.s['queue']
        sessions = self.s['sessions']
        registry = self.s['registry']
        today = date.today()
        eligible = [k for k in queue if iso(sessions[k]['date']) >= today and not self.s['matches'].get(k)
                    and (sessions[k]['removed'] or k not in self.s.get('skipped', {}))]
        if eligible != queue:
            queue[:] = eligible
            self.save()
        if earliest_first:
            eligible.sort(key=lambda k: sessions[k]['date'])

        published = []
        blocked = []
        result = dict(published=published, blocked=blocked, watch_receipt='unknown')
        for group in publication_groups(eligible, sessions, registry):
            remaining = limit - len(published)
            if remaining <= 0:
                break
            if remaining < min(limit, len(group)):
                continue
            try:
                if len(group) > 1:
                    open_rotation(api, registry, sessions, group, self.save)
                for key in group[:remaining]:
                    item = sessions[key]
                    dest = None if item['removed'] else item['date']
                    receipt = send(api, registry, key, item['name'], item['steps'], dest, self.save, item['removed'])
                    queue.remove(key)
                    self.save()
                    published.append(dict(receipt, session_id=key))
            except CoachError as err:
                # A conflict belongs to these sessions. Leave them queued, give
                # other sessions a turn, and keep each partial write journal.
                for key in group:
                    if key in queue:
                        blocked.append(dict(session_id=key, date=sessions[key]['date'], reason=str(err)))
                        queue.remove(key)
                        queue.append(key)
                self.save()
            except Exception:
                uncertain = any(registry.get(key, {}).get('pending') for key in group)
                result.update(status='pending_review', retry='reconcile' if uncertain else 'retry',
                              reason='連線或寫入中斷，待確認 Garmin 結果')
                break
        if blocked:
            result['status'] = 'pending_review'
        result['pending'] = len(queue)
        return result
