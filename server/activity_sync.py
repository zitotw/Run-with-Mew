"""Daily and targeted activity imports share one cursor policy."""
from datetime import date, datetime, timedelta
from calendar_review import covers, local_window
from run_analysis import garmin_profile_zones, number
from publish import check, iso


def activity_setting(raw):
    kind = raw.get("activityType") or {}
    key = kind.get("typeKey") if isinstance(kind, dict) else None
    return {
        "running": "road",
        "street_running": "road",
        "track_running": "track",
        "trail_running": "trail",
        "treadmill_running": "treadmill",
        "indoor_running": "indoor",
        "indoor_track": "indoor",
        "indoor_track_running": "indoor",
        "ultra_run": "outdoor",
    }.get(key, "unknown")


def local_offset(raw, start):
    """Preserve the recorded local time offset without using or storing coordinates."""
    try:
        utc = datetime.fromisoformat(raw['startTimeGMT'])
        minutes = (start.replace(tzinfo=None) - utc.replace(tzinfo=None)).total_seconds() / 60
        if -720 <= minutes <= 840 and minutes % 15 == 0:
            return int(minutes)
    except (KeyError, TypeError, ValueError):
        return None


def window_counts(state, incoming, start, end):
    """Compare imported facts only. Retrieval times and local FIT caches are not changes."""
    previous = state['runs']
    added = updated = 0
    fields = ('start', 'setting', 'utc_offset_min', 'km', 'seconds', 'hr', 'max_hr', 'ascent', 'missing_fields')
    for key, activity in incoming.items():
        old = previous.get(key)
        if old is None:
            added += 1
        elif old.get('absent_since') or any(old.get(k) != activity.get(k) for k in fields):
            updated += 1
    used = {key for ids in state['matches'].values() for key in ids}
    available_days = {row['start'][:10] for key, row in incoming.items() if key not in used}
    waiting = sum(1 for key, session in state['sessions'].items()
                  if session['date'] in available_days and not session['removed']
                  and not state['matches'].get(key) and key not in state.get('skipped', {}))
    absent = sum(1 for key, row in previous.items()
                 if key not in incoming and not row.get('absent_since') and start <= row['start'][:10] <= end)
    return dict(received=len(incoming), added=added, updated=updated, absent=absent, awaiting_match=waiting)


def unchanged(query):
    """Report a new absence once. Keep unresolved matches visible."""
    return query['status'] == 'ok' and all(query[k] == 0 for k in (
        'added', 'updated', 'absent', 'awaiting_match', 'skipped_records', 'incomplete_summaries'))


class ActivitySync:
    def import_runs(self, api):
        return self.sync_activities(api)['sync']

    def sync_activities(self, api):
        self.bind(api)
        previous_ok = self.s.get('year_history_synced') and self.s['sync'] == 'ok'
        previous_profile = self.s.get('garmin_zone_profile')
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
        query = self._import_window(api, start, today, routine=True)
        result = dict(sync=query['status'], checked=self.s['checked'], query=query)
        if previous_profile != self.s.get('garmin_zone_profile'):
            result['zone_profile_status'] = self.s['garmin_zone_profile']['status']
            if previous_profile is not None:
                result['zone_profile_changed'] = True
        backlog = sorted((r.get('observed_at', ''), r['start'][:10]) for r in self.s['runs'].values()
                         if r.get('missing_fields') and not r.get('absent_since') and r['start'][:10] < str(start))
        if backlog:
            repair_day = iso(backlog[0][1])
            try:
                result['repair'] = self._import_window(api, repair_day, repair_day, routine=False)
            except Exception:
                if self.s.get('range_query', {}).get('status') != 'failed':
                    raise
                result['repair'] = dict(start=str(repair_day), end=str(repair_day), status='failed')
        elif previous_ok and 'zone_profile_status' not in result and unchanged(query):
            return dict(sync='ok', unchanged=True)
        return result

    def resync_range(self, api, start, end):
        self.bind(api)
        previous_ok = (self.s['sync'] == 'ok' and covers(local_window(self.s), start, end)
                       and self.s.get('range_query', {}).get('status', 'ok') == 'ok')
        query = self._import_window(api, start, end, routine=False)
        if previous_ok and unchanged(query):
            return dict(status='ok', unchanged=True)
        return dict(status=query['status'], query=query)

    def _import_window(self, api, start, end, *, routine):
        attempt=dict(start=str(start),end=str(end),at=datetime.now().astimezone().isoformat(timespec="seconds"),status='in_progress',skipped_records=0,
                     incomplete_summaries=0)
        if routine:
            self.s.update(sync='in_progress', query_attempt=attempt)
        else:
            self.s['range_query'] = attempt
        # The range query is read-only. Commit once on success or failure so
        # interruption leaves the last committed cursor and activities together.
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
                incoming[key]=dict(setting=activity_setting(r),id=key,start=t.isoformat(),km=km,seconds=seconds,hr=r.get('averageHR'),
                    max_hr=r.get('maxHR'),ascent=r.get('elevationGain'),observed_at=attempt['at'],
                    pace_sec_km=round(seconds/km) if seconds is not None and km else None)
                offset=local_offset(r,t)
                if offset is not None:
                    incoming[key]['utc_offset_min']=offset
        except Exception:
            attempt['status']='failed'
            if routine:
                self.s['sync'] = 'failed'
            self.save()
            raise
        for key, activity in incoming.items():
            previous = self.s['runs'].get(key, {})
            if previous.get('start')==activity['start']:
                if activity['setting']=='unknown':
                    activity['setting']=previous.get('setting','unknown')
                if 'utc_offset_min' in previous:
                    activity.setdefault('utc_offset_min',previous['utc_offset_min'])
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
            # A corrected summary invalidates derived sensor data, not just duration and distance.
            same_effort = all(previous.get(k) == activity[k] for k in ('start', 'seconds', 'km', 'hr', 'max_hr'))
            if same_effort and previous.get('garmin_activity_zones'):
                activity['garmin_activity_zones'] = previous['garmin_activity_zones']
            if (same_effort and previous.get('ascent') == activity['ascent']
                    and previous.get('fit', {}).get('status') == 'available'):
                activity['fit'] = previous['fit']
        counts = window_counts(self.s, incoming, attempt['start'], attempt['end'])
        if attempt['skipped_records']:
            counts['absent'] = None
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
        return {**attempt, **counts}

