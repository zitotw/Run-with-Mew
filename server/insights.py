"""Runner-relative trends, explicit interval labels and data quality."""
from datetime import timedelta
from calendar_review import covers, local_window, total_or_unknown
from publish import check
from run_analysis import number


def trends(state, today, days):
    check(days in (56, 84, 365), 'Use 56, 84 or 365 days.')
    start = today - timedelta(days=days-1)
    rows = list(state['runs'].values())

    def period(first, last):
        selected = [r for r in rows if str(first) <= r['start'][:10] <= str(last)]
        active = [r for r in selected if not r.get('absent_since')]
        complete = covers(local_window(state), first, last) and len(active) == len(selected)
        km = total_or_unknown(active, 'km') if complete else None
        seconds = total_or_unknown(active, 'seconds') if complete else None
        return dict(start=str(first), end=str(last), recorded_runs=len(active), km=km,
                    minutes=round(seconds/60,1) if seconds is not None else None,
                    longest_km=max((r['km'] for r in active),default=0) if km is not None else None,
                    covered=complete, absent=len(selected)-len(active),
                    cached_fields=sorted({k for r in active for k in r.get('cached_fields',{})}))

    buckets = []
    end = today
    while end >= start:
        first = max(start, end - timedelta(days=6)) if days != 365 else max(start, end.replace(day=1))
        buckets.append(period(first, end))
        end = first - timedelta(days=1)
    return dict(days=days, summary=period(start,today), periods=buckets[::-1],
                grouping='calendar_month' if days == 365 else 'rolling_week',
                sync=state['sync'], checked=state['checked'])


def feedback_context(state, today):
    active = [r for r in state['feedback'] if r['date'] <= str(today)
              and (not r.get('until') or r['until'] >= str(today))]
    active = [r for r in active if r.get('scope')!='temporary' or r.get('until') or r['date']==str(today)]
    recurring = [r for r in active if r.get('scope') in ('ongoing','constraint')]
    return dict(recent=sorted(active,key=lambda r:(r['date'],r.get('at','')))[-8:],
                ongoing=recurring[-12:], limits=state['limits'], goal=state['goal'],
                baseline=state['baseline'], availability=state['availability'])


def intervals(laps, steps=None, *, speed=True, hr=True):
    """Accept explicit FIT labels or a complete, unit-checked training step match."""
    if len(laps) < 2:
        return None
    roles = {'active':'run','interval':'run','recovery':'recover','rest':'recover',
             'warmup':'warmup','cooldown':'cooldown'}
    labels = [roles.get(str(lap.get('intensity','')).lower()) for lap in laps]
    source = 'fit_intensity'
    if steps and len(steps) == len(laps):
        def aligned(step, lap, label):
            field = 'total_distance' if step['unit']=='meters' else 'total_timer_time'
            value = lap.get(field)
            return (number(value) and abs(value-step['value']) <= max(2, step['value']*.05)
                    and (not label or label == step['kind']))
        if all(aligned(s,l,k) for s,l,k in zip(steps,laps,labels)):
            labels = [s['kind'] for s in steps]
            source = 'matched_steps'
    if labels.count('run') < 2 or 'recover' not in labels or None in labels:
        return None
    segments = []
    for n,(role,lap) in enumerate(zip(labels,laps),1):
        seconds, meters = lap.get('total_timer_time'), lap.get('total_distance')
        item = dict(lap=n, kind=role, seconds=seconds, meters=meters)
        if hr and number(lap.get('avg_heart_rate'),30,240):
            item['avg_hr'] = lap['avg_heart_rate']
        if speed and number(seconds) and number(meters) and seconds and meters:
            item['pace_sec_km'] = round(seconds*1000/meters, 1)
        if source == 'matched_steps':
            step = steps[n-1]
            item['target'] = step
            if step.get('pace') and 'pace_sec_km' in item:
                item['within_target'] = step['pace'][0] <= item['pace_sec_km'] <= step['pace'][1]
        segments.append(item)
    work = [s for s in segments if s['kind']=='run']
    result = dict(source=source, repetitions=len(work), segments=segments)
    if all(s.get('pace_sec_km') and abs(s['meters'] - work[0]['meters']) <= work[0]['meters']*.05 for s in work):
        result['last_minus_first_sec_km'] = round(work[-1]['pace_sec_km'] - work[0]['pace_sec_km'],1)
    return result
