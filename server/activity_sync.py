"""Daily and targeted activity imports share one cursor policy."""
from datetime import date, datetime, timedelta
from calendar_review import local_window
from run_analysis import garmin_profile_zones, number
from publish import check, iso


class ActivitySync:
    def import_runs(self,api):
        self.bind(api)
        today=date.today()
        days = 7 if self.s.get('year_history_synced') else 365
        start = today - timedelta(days=days - 1)
        if self.s['checked'] and self.s.get('query_window'):
            start = min(start, iso(self.s['query_window']['end']) - timedelta(days=1))
        if not self.s.get('hr_zones'):
            profile = garmin_profile_zones(api)
            if profile.get('settings') and profile['settings'] != self.s.get('last_garmin_zones'):
                self.s.setdefault('zone_history', []).append(dict(at=datetime.now().astimezone().isoformat(timespec='seconds'),
                    previous=self.s.get('last_garmin_zones'), settings=profile['settings']))
                self.s['last_garmin_zones'] = profile['settings']
            self.s['garmin_zone_profile'] = profile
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
        attempt=dict(start=str(start),end=str(end),at=datetime.now().astimezone().isoformat(timespec="seconds"),status='in_progress',skipped_records=0,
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
            self.s.update(year_history_synced=True,checked=datetime.now().astimezone().isoformat(timespec="seconds"),query_window=dict(start=str(start),end=str(end)))
        self.save()
        return attempt['status']

