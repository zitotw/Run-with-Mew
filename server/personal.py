"""Runner-owned plan and activity summaries. Called under one local operation lock."""
from datetime import date, datetime, timedelta
import hashlib
import storage
import workspace_state as workspace
import planning
from activity_sync import ActivitySync
from publication_queue import PublicationQueue, outstanding
from insights import assessment, review_feedback, trends
from uuid import uuid4
from run_analysis import brief_run, number
from calendar_review import covers, local_window, calendar_context, data_quality, total_or_unknown
from publish import build, check, iso

def now():
    return datetime.now().astimezone().isoformat(timespec='seconds')

def primary_race(races):
    return next((race for race in races if race['role'] == 'primary'), None)

class Plan(ActivitySync, PublicationQueue):
    def __init__(self,path):
        path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.path=path
        check(path.exists() or not storage.backups_exist(path),
              'Runner file missing. Review coach_status (backups) and restore_backup before making changes.')
        self.s=storage.load(path) if path.exists() else dict(
            version=0,races=[],availability='',limits='',baseline='',goal='',season='',runs={},sessions={},matches={},
            history=[],feedback=[],registry={},queue=[],auto=True,account=None,sync='never',checked=None,method=None)
        self.preferences = workspace.prefs(path)
        if 'daily' in self.preferences:
            self.s['daily'] = self.preferences['daily'].copy()
        if self.s.get('publication_paused'):
            self.s['auto'] = False
        else:
            self.s['auto'] = self.preferences.get('publishing', self.s['auto'])

    def set_preferences(self, **values):
        self.preferences = workspace.update_prefs(self.path, **values)

    def save(self):
        if getattr(self,'activate_on_save',False):
            workspace.activate(self.path)
            self.preferences = workspace.prefs(self.path)
            self.activate_on_save = False
        if (self.path.parent / 'format.json').exists():
            workspace.access(self.path.parent, write=True)
            self.s['schema_version'] = 2
        self.s.setdefault('schema_version',1)
        data = self.s.copy()
        if 'daily' in self.preferences:
            data.pop('daily', None)
        storage.save(self.path, data)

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
        scopes=[]
        if 'races' in updates:
            plain,book,scopes=planning.race_updates(self.s,races)
            updates.update(races=plain,race_book=book)
        if any(self.s.get(field) != value for field, value in updates.items()):
            if 'race_book' in updates:
                self.s.setdefault('race_history',[]).append(dict(at=now(),prior=planning.races(self.s),review=scopes))
            if 'season' in scopes and self.s['season']:
                self.s['history'].append(dict(at=now(), reason='主要目標變更', previous_season=self.s['season'],
                                              version=self.s['version']))
                self.s['season'] = ''
            self.s.update(updates)
            self.s['version'] += 1
            self.save()
        return {'version': self.s['version'], 'races': self.s['races'], 'race_catalog':planning.races(self.s), 'review':scopes, 'planning_mode': 'race' if target else 'weekly'}
    def schedule(self, start, count):
        days={str(start+timedelta(days=i)):[] for i in range(count)}
        for k,v in self.s['sessions'].items():
            if v['date'] in days and not v['removed']:
                ids = self.s['matches'].get(k, [])
                present = [i for i in ids if i in self.s['runs'] and not self.s['runs'][i].get('absent_since')]
                days[v['date']].append(dict(v, rationale=planning.rationale(self.s,k), skipped=k in self.s.get('skipped', {}), activities=present, missing_matched_ids=[i for i in ids if i not in present]))
        return days
    def context(self,start):
        start=iso(start)
        schedule = self.schedule(start, 7)
        index = planning.day_index(self.s, schedule.keys())
        result = dict({k:self.s[k] for k in ('version','limits','availability','baseline','goal','season','method','sync','checked','auto')},
                    planning_mode='race' if primary_race(self.s['races']) else 'weekly',
                    race_catalog=planning.races(self.s), week_plan=planning.weekly(self.s,start,index=index),
                    week=schedule,pending=len(outstanding(self.s)))
        if start.weekday():
            following = start + timedelta(days=7-start.weekday())
            other = planning.weekly(self.s, following, index=index)
            if other:
                result['next_week_plan'] = other
        return result
    def prepare_draft(self,a,sources=None):
        check(self.s['availability'].strip(), "請先提供這週或平常可以跑步的時段")
        check(a['version'] == self.s['version'], "課表已更新，請先讀取最新版本")
        check(a['reason'].strip() and len(a['changes'])<=512,"請說明調整原因，每次最多 512 堂")
        current=self.s['sessions'].copy();edited={}
        for r in a['changes']:
            source = r.get('makeup_for')
            if source:
                original = current.get(source)
                check(not r.get('id') and not r.get('remove') and original and not original['removed']
                      and iso(original['date']) < date.today() and source in self.s.get('skipped', {})
                      and not self.s['matches'].get(source), 'Confirm the missed workout before replacing it.')
                check(not any(not row['removed'] and row.get('makeup_for') == source for row in current.values()),
                      'This missed workout already has a replacement.')
                r = dict({'name': original['name'], 'steps': original['steps']}, **r)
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
                if source or previous.get('makeup_for'):
                    v['makeup_for'] = source or previous['makeup_for']
            current[key]=edited[key]=v
        basis={key:{k:r[k] for k in planning.INTENT if k in r} for key,r in zip(edited,a['changes'])}
        weeks=planning.weeks_in(a)
        for key,reason in basis.items():
            check('training_type' not in reason or reason['training_type'] in planning.TRAINING_TYPES,
                  'Unknown planned training type')
            check(all(s in current and s!=key for s in reason.get('related',[])),'Unknown related session')
        planning.validate_calendar(current, weeks)
        d=dict(basis=basis,weeks=weeks,version=a['version'],changes=edited,reason=a['reason'],season=a.get('season',self.s['season']),
               local_only=a.get('local_only',False),sources=sources or [])
        return dict(preview=d, publication_destination='garmin_connect' if self.s['auto'] and not d['local_only'] else 'local_only',
                    before={k:self.s['sessions'].get(k) for k in edited})
    def _draft_content(self, draft):
        # Ignore generated IDs for new workouts only. Keep the reason tied to each workout.
        rows = [(dict(row, id=key if key in self.s['sessions'] else None), draft.get('basis', {}).get(key, {}))
                for key, row in draft['changes'].items()]
        return dict(draft, key=None, changes=rows, basis=None)

    def draft(self, a, sources=None):
        result = self.prepare_draft(a, sources)
        result['saved'] = a.get('save_draft') is True
        if not result['saved']:
            return result
        candidate = result['preview']
        prior = self.s.get('draft')
        if prior and prior.get('key') and self._draft_content(prior) == self._draft_content(candidate):
            result.update(preview=prior, before={k:self.s['sessions'].get(k) for k in prior['changes']})
        else:
            check(a.get('prior_key') == (prior or {}).get('key'),
                  'Saved plan changed. Read runner_week draft plan and compare before replacing.')
            candidate['key'] = uuid4().hex
            self.s['draft'] = candidate
            self.save()
        return result

    def saved_draft(self, kind):
        if kind == 'method':
            if self.s.get('method_key') and self.s.get('method_draft'):
                return dict(status='saved', draft=self.s['method_draft'], key=self.s['method_key'])
        elif kind == 'plan':
            draft = self.s.get('draft')
            if draft:
                if not draft.get('key') or draft.get('version') != self.s['version'] or not self._current_dates(draft):
                    return dict(status='stale')
                return dict(status='saved', preview=draft)
        return dict(status='no_draft')

    def _current_dates(self, draft):
        today = date.today()
        return all(iso(row['date']) >= today and iso(self.s['sessions'].get(key, row)['date']) >= today
                   for key, row in draft['changes'].items())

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

    def set_publishing(self, enabled, reviewed=False):
        paused = self.s.get('publication_paused',False)
        if enabled and paused:
            check(reviewed, 'Review the Garmin calendar before resuming publication.')
            self.s.pop('publication_paused')
            self.s['queue'][:] = [k for k in self.s['queue'] if self.s['registry'].get(k,{}).get('pending')]
        if not enabled:
            # Keep the journal and pause an authorized unfinished batch. Never start an old local plan.
            suspended = self.s.setdefault('suspended_publications',[])
            suspended[:] = list(dict.fromkeys(suspended+[k for k in self.s['queue']
                if k in self.s.get('continuations',[]) and not self.s['registry'].get(k,{}).get('pending')]))
            self.s['queue'][:] = [key for key in self.s['queue'] if self.s['registry'].get(key,{}).get('pending')]
            self.s.pop('skipped_pending', None)
        elif not paused:
            for key in self.s.pop('suspended_publications',[]):
                if (key in self.s['sessions'] and key not in self.s['queue']
                        and key not in self.s.get('local_sessions',{})):
                    self.s['queue'].append(key)
        if paused:
            self.s.pop('suspended_publications',None)
        changed = enabled != self.s['auto']
        self.s['auto'] = enabled
        if self.preferences.get('publishing')!=enabled:
            self.set_preferences(publishing=enabled)
        if changed:
            self.save()
        return dict(enabled=enabled, pending=len(outstanding(self.s)))

    def adopt(self,key,local_only=False):
        d=self.s.get('draft')
        check(d and key and d.get('key')==key and d.get('version')==self.s['version'],"草稿已過期，請重新預覽")
        # A saved proposal may have been prepared by an older client.
        planning.validate_calendar(self.s['sessions'] | d['changes'], d.get('weeks', {}))
        return self.commit(dict(d,local_only=local_only or d['local_only']), adopted=True)

    def commit(self,d, *, adopted=False, detached=False, request=None):
        check(self._current_dates(d), "草稿日期已過")
        for key,item in d['changes'].items():
            check(not self.s['registry'].get(key,{}).get('pending'),
                  'Review the outstanding Garmin operation before editing this session.')
            check(not self.s['matches'].get(key),'A workout has been matched. Review the plan before applying.')
            source=item.get('makeup_for')
            if source and not item['removed']:
                check(source in self.s.get('skipped',{}) and not self.s['matches'].get(source),
                      'The missed session changed. Recheck the proposed replacement.')
        detached = detached or getattr(self, 'detached', False)
        for k, item in d['changes'].items():
            if item['removed'] or self.s['sessions'].get(k, {}).get('date') != item['date']:
                self.s.get('skipped', {}).pop(k, None)
            self._set_pending_publication(k, not detached and not d['local_only'])
            if d['local_only'] or detached or not self.s['auto']:
                self.s.setdefault('local_sessions',{})[k] = 'not_connected' if detached and not d['local_only'] else 'explicit'
            else:
                self.s.get('local_sessions',{}).pop(k,None)
        if 'suspended_publications' in self.s:
            self.s['suspended_publications'] = [k for k in self.s['suspended_publications'] if k not in d['changes']]
        continuation = set(self.s.get('continuations',[])) - d['changes'].keys()
        if adopted or len(d['changes'])>5:
            continuation.update(d['changes'])
        self.s['continuations'] = [k for k in self.s['queue'] if k in continuation]
        planning.remember(self.s,d,now())
        self.s['sessions'].update(d['changes'])
        self.s.update(season=d['season'],version=self.s['version']+1)
        if request:
            self.s.setdefault('completed_seasons',{})[request] = dict(version=self.s['version'],count=len(d['changes']))
        if adopted:
            self.s['draft'] = None
        else:
            self.s.setdefault('draft',None)
        self.s['history'].append(dict(at=now(),reason=d['reason'],version=self.s['version'],changes=d['changes'],local_only=d['local_only'],sources=d.get('sources',[])))
        self.save()
        return dict(committed=True,changed_sessions=len(d['changes']),version=self.s['version'],pending=len(outstanding(self.s)),local_only=d['local_only'])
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
        return dict(brief_run(self.s, self.s['runs'][activity_id]), terrain=terrain)

    def record_feedback(self, day, note, scope=None, until=None, resolves=None):
        iso(day)
        check(note.strip(), '回饋內容不能留白')
        check(len(note)<=3000,'Split long feedback into separate entries to preserve the full text.')
        record = dict(id=uuid4().hex,date=day, note=note, at=now())
        if resolves:
            prior = next((row for row in self.s['feedback'] if row.get('id') == resolves), None)
            check(prior and prior.get('scope') in ('constraint','ongoing') and prior['date'] <= day
                  and not any(row.get('resolves') == resolves for row in self.s['feedback']),
                  'Choose an active constraint or ongoing note to resolve.')
            record['resolves'] = resolves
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

    def local_stats(self, today):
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
        used={i for ids in self.s['matches'].values() for i in ids}
        candidates=[dict(session_id=k,date=v['date'],name=v['name'],possible_runs=[a['id'] for a in runs if a['start'][:10]==v['date'] and a['id'] not in used])
            for k,v in self.s['sessions'].items() if not v['removed'] and k not in self.s.get('skipped',{}) and not self.s['matches'].get(k) and str(today-timedelta(days=14))<=v['date']<=str(today)]
        return dict(weeks=weeks, match_candidates=candidates)

    def review(self, focus=None, filters=None):
        today=date.today()
        if focus == 'activities':
            from activity_search import search
            return search(self.s, filters if filters is not None else {})
        check(filters is None, "Filters require focus=activities")
        if focus == 'runner_state':
            return assessment(self.s,today)
        if focus in ('eight_weeks','twelve_weeks','year'):
            return trends(self.s,today,{'eight_weeks':56,'twelve_weeks':84,'year':365}[focus])
        if focus in ('last_week', 'yesterday'):
            facts=calendar_context(self.s,today,include_week=focus=='last_week',include_yesterday=focus=='yesterday')
            if focus=='last_week':
                return dict(focus=focus,quality=facts['quality'],previous_calendar_week=facts['previous_calendar_week'])
            return dict(focus=focus,quality=facts['quality'],yesterday=facts['yesterday'],
                        yesterday_runs=facts['yesterday_runs'],feedback=review_feedback(self.s,today))
        check(focus in (None, 'recent_volume'), 'Unknown review period')
        stats = self.local_stats(today)
        if focus == 'recent_volume':
            weeks = stats['weeks']
            older, recent = weeks[-2:]
            current = self.s['sync']=='ok' and (self.s['checked'] or '')[:10]==str(today)
            comparable = current and all(w['local_history_covers_period'] and w['km'] is not None
                                         and 'km' not in w['cached_fields'] and not w['absent_count']
                                         for w in (older,recent))
            return dict(focus=focus, quality=data_quality(self.s,today), weeks=weeks,
                        recorded_km_change=round(recent['km']-older['km'],2) if comparable else None)
        return dict(**calendar_context(self.s,today), **stats,
                    feedback=review_feedback(self.s,today),sync=self.s['sync'],checked=self.s['checked'],last_analysis=self.s.get('analysis'),baseline=self.s['baseline'])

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
        return dict(planned=sess,actual=[brief_run(self.s,self.s['runs'][i]) for i in matched])
