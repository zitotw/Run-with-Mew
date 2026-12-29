"""Compare adopted sessions with recorded runs on local calendar dates."""
from datetime import date, timedelta
import planning
from run_analysis import brief_run


def local_window(state):
    return state.get('history_window') or state.get('query_window') or {}


def covers(window, start, end):
    return window.get('start', '~') <= str(start) and window.get('end', '') >= str(end)


def total_or_unknown(records, field):
    values=[r.get(field) for r in records]
    if any(v is None for v in values) or any(field in r.get('cached_fields', {}) for r in records):
        return None
    return round(sum(values),3)


def comparison(state, day):
    key = day.isoformat()
    session = next((v for v in state['sessions'].values() if v['date']==key and not v['removed']), None)
    matched = state['matches'].get(session['id'], []) if session else []
    used = {i for ids in state['matches'].values() for i in ids}
    day_runs = [r for r in state['runs'].values() if r['start'][:10]==key]
    runs = sorted((r for r in day_runs if not r.get('absent_since')), key=lambda r:r['start'])
    candidates = [r['id'] for r in runs if r['id'] not in used]
    row = dict(date=key, session=session, cached_fields=sorted({k for r in runs for k in r.get('cached_fields', {})}), activity_ids=[r['id'] for r in runs], matched_ids=matched,
               absent_ids=[r['id'] for r in day_runs if r.get('absent_since')],
               unmatched_ids=candidates, recorded_seconds=total_or_unknown(runs,'seconds'),
               recorded_km=total_or_unknown(runs,'km'))
    query = local_window(state)
    if not runs and not (query.get('start', '~') <= key <= query.get('end', '')):
        row.update(recorded_seconds=None, recorded_km=None)
    if not session:
        row['status'] = 'no_session_or_record'
        if runs:
            row['status'] = 'run_without_scheduled_session' if candidates else 'run_matched_to_other_date'
        return row
    steps = session['steps']
    planned = {unit:sum(p['value'] for p in steps if p['unit']==unit) for unit in {p['unit'] for p in steps}}
    row['planned'] = planned
    if matched:
        row['status'] = 'matched'
        missing = [i for i in matched if i not in state['runs'] or state['runs'][i].get('absent_since')]
        if missing:
            row.update(status='match_needs_review', missing_matched_ids=missing)
            return row
        actual = [state['runs'][i] for i in matched]
        row['matched_cached_fields'] = sorted({k for r in actual for k in r.get('cached_fields', {})})
        row['matched_seconds'] = total_or_unknown(actual,'seconds')
        row['matched_km'] = total_or_unknown(actual,'km')
        if set(planned)=={'seconds'} and row['matched_seconds'] is not None:
            row['delta_seconds'] = row['matched_seconds']-planned['seconds']
        elif set(planned)=={'meters'} and row['matched_km'] is not None:
            row['delta_meters'] = round(row['matched_km']*1000)-planned['meters']
    elif session['id'] in state.get('skipped', {}):
        row['status'] = 'runner_confirmed_skip'
    elif candidates:
        row['status'] = 'awaiting_match'
    else:
        row['status'] = 'no_matching_record'
    return row


def plan_history(state, first, last, *, yesterday=None):
    """Include cancellations and cross-week moves without transmitting every revision."""
    rows = []
    for key, versions in planning.session_versions(state, first, last).items():
        current = versions[-1]
        original = versions[0] if versions[0] != current else None
        if original and original['steps'] == current['steps']:
            original = dict(original, same_steps_as_current=True)
            original.pop('steps')
        status = 'cancelled' if current['removed'] else comparison(state, date.fromisoformat(current['date']))['status']
        row = dict(id=key, original=original, current=current, status=status, change_count=len(versions)-1)
        if yesterday and key == (yesterday.get('session') or {}).get('id'):
            row['current'] = dict(date=current['date'], reference='yesterday.session')
        if not first <= current['date'] <= last:
            ids = state['matches'].get(key, [])
            if ids:
                row['matched_ids'] = ids
                row['actual'] = [{k:r.get(k) for k in ('id','start','seconds','km','cached_fields') if k in r}
                                 for i in ids if (r := state['runs'].get(i)) and not r.get('absent_since')]
        rows.append(row)
    return sorted(rows, key=lambda row:(row['original'] or row['current'])['date'])


def week_day(row, yesterday):
    if yesterday and row['date'] == yesterday['date']:
        return dict(date=row['date'], status=row['status'], reference='yesterday')
    result = {k:v for k,v in row.items() if k != 'session' and v != []}
    if row['session']:
        result['session_id'] = row['session']['id']
    return result


def data_quality(state, day):
    window = state.get('query_window')
    return dict(last_success=state['checked'], last_successful_query=window, sync=state['sync'],
                checked_today=(state['sync']=='ok' and (state['checked'] or '')[:10]==day.isoformat()),
                last_query_attempt=state.get('query_attempt'), watch_upload_confirmed=False)


def calendar_context(state, day, *, include_week=True, include_yesterday=True):
    window = state.get('query_window') or {}
    facts = dict(quality=data_quality(state, day))
    yesterday = None
    if include_yesterday:
        yesterday = comparison(state, day-timedelta(days=1))
        yesterday['within_last_query'] = covers(window, yesterday['date'], yesterday['date'])
        facts.update(yesterday=yesterday, yesterday_runs=[
            brief_run(state, state['runs'][key]) for key in yesterday['activity_ids']])
    if include_week:
        monday = day-timedelta(days=day.weekday()+7)
        days = [comparison(state,monday+timedelta(days=i)) for i in range(7)]
        start, end = days[0]['date'], days[-1]['date']
        covered = covers(local_window(state), start, end)
        facts['previous_calendar_week'] = dict(start=start, end=end,
            days=[week_day(row, yesterday) for row in days],
            plan_history=plan_history(state,start,end,yesterday=yesterday),
            latest_query_covers_week=covers(window, start, end), local_history_covers_week=covered,
            recorded_km=total_or_unknown(days,'recorded_km') if covered else None,
            recorded_seconds=total_or_unknown(days,'recorded_seconds') if covered else None)
        planning.enrich_week(state,facts['previous_calendar_week'],monday)
    return facts
