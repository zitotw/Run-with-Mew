"""Read the original running FIT and return timing, effort and sensor summaries only."""
from bisect import bisect_right
from io import BytesIO
import math
from pathlib import Path
import sys
from zipfile import ZipFile

from point_samples import active_intervals, prepare, pieces

# Pure-Python, MIT-licensed decoder shipped with both desktop and worker installations.
sys.path.insert(0, str(Path(__file__).with_name('fitdecode-0.11.0.zip')))
import fitdecode


def number(value, low=0, high=math.inf):
    return type(value) in (int, float) and math.isfinite(value) and low <= value <= high


def point_summary(rows, events, session):
    if not rows:
        return dict(status='no_samples')
    rows, warnings, _, _ = prepare(rows)
    start = session.get('start_time')
    elapsed = session.get('total_elapsed_time')
    if not start or not number(elapsed) or not events:
        return dict(status='timer_unknown')
    spans, timer_warnings = active_intervals(events, start.timestamp(), start.timestamp() + elapsed)
    if not spans:
        return dict(status='timer_unknown')
    parts = pieces(rows, spans, 15)
    seconds = sum(p['seconds'] for p in parts)
    if not seconds:
        return dict(status='timer_unknown')
    timer = session.get('total_timer_time')
    if number(timer) and abs(timer - seconds) > 2:
        return dict(status='timer_mismatch', event_seconds=seconds, session_seconds=timer)
    # Compare halves on the active clock; split a sample if the midpoint falls inside it.
    metrics = {}
    for field, upper, lower in [('hr', 240, 30), ('speed', 12, 0)]:
        sums, weights = [0., 0.], [0., 0.]
        cursor = 0.
        for piece in parts:
            dt = piece['seconds']
            first = min(dt, max(0., seconds/2 - cursor))
            cursor += dt
            if number(piece[field], lower, upper):
                for half, duration in enumerate((first, dt-first)):
                    sums[half] += duration * piece[field]
                    weights[half] += duration
        metrics[field] = dict(valid_seconds=sum(weights), missing_seconds=seconds-sum(weights),
                              half_coverage=[round(w/(seconds/2), 3) for w in weights],
                              half_means=[round(s/w, 2) if w >= .9*seconds/2 else None
                                          for s,w in zip(sums, weights)])
    # Keep durations by BPM so updated personal thresholds can be applied without downloading the FIT again.
    bpm_seconds = {}
    for piece in parts:
        bpm = piece['hr']
        if number(bpm, 30, 240):
            key = str(bpm)
            bpm_seconds[key] = bpm_seconds.get(key, 0) + piece['seconds']
    metrics['hr']['bpm_seconds'] = bpm_seconds
    # Absolute pace bands keep short fast repetitions visible even when both half means agree.
    pace_seconds = dict(stationary=0.,under_5_min_km=0.,from_5_to_7_min_km=0.,at_least_7_min_km=0.)
    for piece in parts:
        speed = piece['speed']
        if not number(speed,0,12):
            continue
        if speed < .5:
            band = 'stationary'
        elif 1000/speed < 300:
            band = 'under_5_min_km'
        elif 1000/speed < 420:
            band = 'from_5_to_7_min_km'
        else:
            band = 'at_least_7_min_km'
        pace_seconds[band] += piece['seconds']
    metrics['speed']['absolute_pace_band_seconds'] = pace_seconds
    return dict(status='ok', active_seconds=seconds, elapsed_seconds=elapsed,
                metrics=metrics, warnings=warnings+timer_warnings)


def parse_original(payload):
    limit = 32*1024*1024
    if not isinstance(payload, bytes) or len(payload)>limit:
        raise ValueError('invalid FIT payload')
    if payload.startswith(b'PK'):
        with ZipFile(BytesIO(payload)) as archive:
            files = [f for f in archive.infolist() if f.filename.lower().endswith('.fit')]
            if len(files)!=1 or files[0].file_size>limit:
                raise ValueError('ambiguous original')
            payload = archive.read(files[0])
    sessions, events, rows, laps = [], [], [], []
    with fitdecode.FitReader(BytesIO(payload), check_crc=fitdecode.CrcCheck.RAISE) as reader:
        for msg in reader:
            if not isinstance(msg, fitdecode.FitDataMessage):
                continue
            d = {f.name:f.value for f in msg.fields}
            ts = d.get('timestamp')
            if msg.name=='session':
                sessions.append(d)
            elif msg.name=='event' and ts and d.get('event')=='timer':
                events.append(dict(t=ts.timestamp(), type=d.get('event_type')))
            elif msg.name=='record' and ts:
                speed = d.get('enhanced_speed')
                rows.append(dict(t=ts.timestamp(), hr=d.get('heart_rate'),
                                 speed=speed if number(speed) else d.get('speed')))
            elif msg.name=='lap':
                lap = {k:d[k] for k in ('total_timer_time','total_distance','avg_heart_rate') if number(d.get(k))}
                if isinstance(d.get('intensity'),str):
                    lap['intensity'] = d['intensity']
                laps.append(lap)
    if len(sessions)!=1 or sessions[0].get('sport')!='running':
        raise ValueError('expected one running session')
    session = sessions[0]
    rpe = session.get('workout_rpe')
    return dict(status='available', rpe=rpe/10 if number(rpe,0,100) else None,
                feel=session.get('workout_feel'), laps=laps[:200], points=point_summary(rows, events, session))


def fetch_fit(api, key):
    try:
        from garminconnect import Garmin
        payload = api.download_activity(key, Garmin.ActivityDownloadFormat.ORIGINAL)
        return parse_original(payload)
    except Exception:
        return dict(status='unavailable')


def garmin_profile_zones(api):
    try:
        rows = api.get_heart_rate_zones()
    except Exception:
        return dict(status='unavailable')
    profiles = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        sport = str(row.get('sport')).upper()
        if sport not in ('RUNNING', 'DEFAULT', 'GENERAL'):
            continue
        bounds = [row.get(f'zone{i}Floor') for i in range(1, 6)] + [row.get('maxHeartRateUsed')]
        if all(number(x, 0, 250) for x in bounds) and all(a < b for a,b in zip(bounds, bounds[1:])):
            profiles[sport] = dict(method='garmin', sport=sport, bounds_bpm=bounds)
    for sport in ('RUNNING', 'DEFAULT', 'GENERAL'):
        if sport in profiles:
            return dict(status='available', settings=profiles[sport])
    return dict(status='no_settings')


def read_activity_zones(api, activity):
    try:
        rows = api.get_activity_hr_in_timezones(activity['id'])
    except Exception:
        return
    seconds = {}
    floors = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            return
        zone = row.get('zoneNumber')
        value = row.get('secsInZone')
        if type(zone) is not int or not 0 <= zone <= 5 or not number(value):
            return
        label = f'zone{zone}' if zone else 'below_zone1'
        if label in seconds:
            return
        seconds[label] = value
        if number(row.get('zoneLowBoundary')):
            floors[label] = row['zoneLowBoundary']
    if seconds:
        activity['garmin_activity_zones'] = dict(status='available', source='garmin_activity',
                                                seconds=seconds, lower_bpm=floors)


def zone_times(settings, histogram, hr):
    bounds = settings['bounds_bpm']
    labels = ['below_zone1', 'zone1', 'zone2', 'zone3', 'zone4', 'zone5', 'above_max']
    seconds = dict.fromkeys(labels, 0)
    for key, duration in histogram.items():
        bpm = float(key)
        index = 5 if bpm == bounds[-1] else bisect_right(bounds, bpm)
        seconds[labels[index]] += duration
    return dict(status='available' if histogram else 'no_valid_hr', settings=settings,
                seconds=seconds, valid_seconds=hr['valid_seconds'], missing_seconds=hr['missing_seconds'])


def sensor_flags(state, run):
    quality = {**state.get('sensor_quality', {}), **state.get('activity_sensors', {}).get(run['id'], {})}
    for name, status in state.get('sensor_quality', {}).items():
        if status == 'excluded':
            quality[name] = status
    return quality


def measurement_basis(out, quality):
    fit = out.get('fit', {})
    hr = fit.get('points', {}).get('metrics', {}).get('hr', {})
    if quality.get('hr')=='excluded':
        hr_input='excluded'
    elif hr.get('valid_seconds',0)>0:
        hr_input='partial_points' if hr.get('missing_seconds',0)>0 else 'point_series'
    elif number(out.get('hr'),30,240):
        hr_input='average_only'
    elif any(number(lap.get('avg_heart_rate'),30,240) for lap in fit.get('laps', [])):
        hr_input='lap_averages_only'
    else:
        hr_input='missing'
    return dict(duration_seconds=number(out.get('seconds')),
                distance_km=number(out.get('km')),
                fit_status=fit.get('status','not_checked'), heart_rate=hr_input)


def filtered_run(state, run):
    """Apply runner corrections without touching the stored measurements."""
    out = run.copy()
    out.pop('weather_cell', None)
    quality = sensor_flags(state, run)
    if quality.get('speed') == 'excluded':
        out.pop('pace_sec_km', None)
    flat = state.get('terrain', {}).get(run['id']) == 'flat'
    out['terrain'] = 'reported_flat' if flat else 'unknown'
    out['sensor_quality'] = {k:quality.get(k, 'unverified') for k in ('altitude','hr','speed')}
    if flat or quality.get('altitude')=='excluded':
        out.pop('ascent', None)
    if quality.get('hr')=='excluded':
        out.pop('hr',None)
        out.pop('max_hr',None)
    out['measurement_basis'] = measurement_basis(out, quality)
    return out


def visible_run(state, run, *, analyse_intervals=True):
    """Filter and analyse the selected activity, keeping the HR histogram local."""
    from copy import deepcopy
    out = deepcopy(filtered_run(state, run))
    quality = out['sensor_quality']
    fit = out.setdefault('fit', {'status':'not_checked'})
    metrics = fit.get('points', {}).get('metrics', {})
    for sensor in ('hr','speed'):
        if quality.get(sensor)=='excluded':
            metrics.pop(sensor,None)
    if quality.get('hr')=='excluded':
        for lap in fit.get('laps',[]):
            lap.pop('avg_heart_rate',None)
            lap.pop('max_heart_rate',None)
    hr = metrics.get('hr', {})
    histogram = hr.pop('bpm_seconds', None)
    settings = state.get('hr_zones')
    recorded = out.pop('garmin_activity_zones', None)
    if not settings and recorded and quality.get('hr') != 'excluded':
        out['hr_zones'] = recorded
    else:
        settings = settings or (state.get('garmin_zone_profile') or {}).get('settings')
    if settings:
        if quality.get('hr') == 'excluded':
            out['hr_zones'] = dict(status='sensor_excluded')
        elif histogram is not None:
            out['hr_zones'] = zone_times(settings, histogram, hr)
            out['hr_zones']['source'] = 'fit_current_settings'
        else:
            out['hr_zones'] = dict(status='point_data_required')
    if not analyse_intervals:
        return out
    from insights import intervals
    linked = next((key for key, ids in state.get('matches',{}).items() if ids == [run['id']]), None)
    steps = state.get('sessions',{}).get(linked,{}).get('steps')
    if len(fit.get('laps',[])) < 200:
        analysis = intervals(fit.get('laps',[]), steps, speed=quality.get('speed')!='excluded',
                             hr=quality.get('hr')!='excluded')
        if analysis:
            out['intervals'] = analysis
    return out


def brief_run(state, run):
    """An allowlist for review and local search. Keep laps and point metrics in run_details."""
    row = filtered_run(state, run)
    fields = ('id', 'start', 'km', 'seconds', 'pace_sec_km', 'hr', 'ascent', 'setting',
              'missing_fields', 'measurement_basis')
    summary = {k: row[k] for k in fields if row.get(k) is not None}
    for field in row.get('cached_fields', {}):
        summary.pop(field, None)
        if field in ('seconds', 'km'):
            summary.pop('pace_sec_km', None)
            summary['measurement_basis']['duration_seconds' if field == 'seconds' else 'distance_km'] = False
    if number(row.get('fit', {}).get('rpe'), 0, 10):
        summary['rpe'] = row['fit']['rpe']
    return summary
