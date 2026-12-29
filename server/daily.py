"""Install an optional macOS user LaunchAgent with a stable local worker copy."""
from contextlib import contextmanager, nullcontext
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import plistlib
import subprocess
from storage import replace as replace_file
import sys
from publish import CoachError, AuthenticationRequired, NotConnected, check, iso

from uuid import uuid4

import updates
import planning
from publication_queue import outstanding
import platform_policy
import daily_decision
import weather
import re
from calendar_review import calendar_context, comparison, data_quality
from insights import feedback_context
from run_analysis import fetch_fit, number, read_activity_zones, sensor_flags
from worker import LABEL, install_worker, remove_script_owner


def stop_job(plist, domain):
    stopped = subprocess.run(['/bin/launchctl', 'bootout', domain, str(plist)], capture_output=True)
    if stopped.returncode:
        loaded = subprocess.run(['/bin/launchctl', 'print', f'{domain}/{LABEL}'], capture_output=True)
        check(loaded.returncode != 0, 'macOS 無法停止原有排程，請重試')


def restore_job(plist, domain, previous):
    if previous is None:
        plist.unlink(missing_ok=True)
        return
    if not plist.is_file() or plist.read_bytes() != previous:
        replace_file(plist, previous)
    result = subprocess.run(['/bin/launchctl', 'bootstrap', domain, str(plist)], capture_output=True)
    check(result.returncode == 0, 'macOS 未能恢復原排程，請重新設定晨報')


def calendar_intervals(slots):
    entries = [dict(Hour=hour, Minute=minute) for hour, minute in slots]
    return entries[0] if len(entries) == 1 else entries


def owned_job(root, raw):
    job = plistlib.loads(raw)
    args = job.get('ProgramArguments', [])
    check(job.get('Label') == LABEL and args[1:] == ['-I', str(root / 'daily-worker/runner.py'), 'daily_tick'],
          'An existing macOS job has a different owner. Its schedule was preserved.')
    return job


def configure(root, enabled, hour, minute, *, retiring_worker=False, additional=()):
    check(type(hour) is int and 0 <= hour < 24 and type(minute) is int and 0 <= minute < 60,
          '請指定有效的本地時間')
    plist = Path.home() / 'Library/LaunchAgents' / f'{LABEL}.plist'
    domain = f'gui/{os.getuid()}'
    previous = plist.read_bytes() if plist.exists() else None
    if previous is not None:
        owned_job(root, previous)
    if enabled:
        folder = root / 'daily-worker'
        install_worker(folder, Path(__file__).resolve().parent)
        plist.parent.mkdir(parents=True, exist_ok=True)
        job = dict(Label=LABEL, ProgramArguments=[sys._base_executable, '-I', str(folder / 'runner.py'), 'daily_tick'],
                   StartCalendarInterval=calendar_intervals([(hour, minute), *additional]), ProcessType='Background')
    if previous is not None:
        # When the current process is the job, bootout can terminate it immediately.
        if retiring_worker:
            plist.unlink()
            subprocess.run(['/bin/launchctl', 'bootout', f'{domain}/{LABEL}'], capture_output=True)
            return
        stop_job(plist, domain)
    try:
        if enabled:
            replace_file(plist, plistlib.dumps(job))
            command = ['/bin/launchctl', 'bootstrap', domain, str(plist)]
            check(subprocess.run(command, capture_output=True).returncode == 0,
                  'macOS 無法啟用本機晨報排程，請重新設定晨報')
        else:
            plist.unlink(missing_ok=True)
    except (OSError, CoachError):
        restore_job(plist, domain, previous)
        raise
    return dict(enabled=enabled, hour=hour, minute=minute, timezone='Mac local')

TASK_NAME = '馬拉松教練晨報'
_PROMPTS = json.loads(Path(__file__).with_name('prompts.json').read_bytes())
TASK_PROMPT = _PROMPTS['scheduled']


def uninstall_script_schedule(plan, args):
    if remove_script_owner(plan.path.parent / 'daily-worker', args.get('source')):
        return dict(status='shared_schedule_retained')
    return disable_schedule(plan)


def disable_schedule(plan, *, retiring_worker=False):
    config = plan.s.get('daily') or {}
    # Preserve data and make any already-started worker inert first.
    if config:
        config['enabled'] = False
        config['background_sync'] = False
        plan.set_preferences(daily=config, worker_removed=True,confirm_background=False)
    configure(plan.path.parent, False, config.get('hour', 4), config.get('minute', 0), retiring_worker=retiring_worker)
    return dict(status='disabled', cowork_task=config.get('task_name', TASK_NAME) if config else None)


def resume_legacy(path):
    # An attached, registered worker and an old paused briefing together establish
    # that the user did not uninstall the service. Missing ownership is ambiguous.
    from worker import active_owners
    import workspace_state as workspace
    import storage
    prefs = workspace.prefs(path)
    if not path.is_file() or prefs.get('worker_removed') or 'daily' in prefs:
        return
    config = storage.load(path).get('daily') or {}
    if not config or config.get('enabled') or 'background_sync' in config or config.get('worker_removed'):
        return
    if not active_owners(path.parent/'daily-worker'):
        return
    workspace.require_transition(path.parent)
    hour,minute=config.get('hour',4),config.get('minute',0)
    daily = dict(config, enabled=False, background_sync=True)
    plist = Path.home() / 'Library/LaunchAgents' / (LABEL + '.plist')
    with scheduled_change(path.parent, plist, daily, [(hour, minute)]):
        workspace.update_prefs(path, daily=daily, confirm_background=False)


def language_tag(value):
    check(isinstance(value,str) and len(value)<=64 and re.fullmatch(r'[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*',value),
          'Expected a language tag such as en, ja or zh-Hant.')
    return value


def apply_slots(root, config, slots):
    first, *additional = slots
    options = {'additional': additional} if additional else {}
    configure(root, True, *first, **options)
    config.update(hour=first[0], minute=first[1], timezone='Mac local')


@contextmanager
def scheduled_change(root, plist, config, slots):
    """Rollback only the job we just installed if the atomic preferences write fails."""
    previous = plist.read_bytes() if plist.is_file() else None
    apply_slots(root, config, slots)
    try:
        yield
    except Exception:
        if plist.is_file():
            owned_job(root, plist.read_bytes())
            domain = f'gui/{os.getuid()}'
            stop_job(plist, domain)
            restore_job(plist, domain, previous)
        raise


def refresh_calendar(path, plist):
    """Reconcile a running, owned schedule after installations change. Never recreate a removed job."""
    import workspace_state as workspace

    prefs = workspace.prefs(path)
    config = prefs.get('daily') or {}
    if prefs.get('worker_removed') or not config.get('platform_times') or not config.get('background_sync'):
        return
    switches = platform_policy.subscriptions(path.parent, config)
    slots = platform_policy.worker_slots(config, switches)
    changed = plistlib.loads(plist.read_bytes()).get('StartCalendarInterval') != calendar_intervals(slots)
    if changed or config.get('enabled') != any(switches.values()):
        with scheduled_change(path.parent, plist, config, slots) if changed else nullcontext():
            config['enabled'] = any(switches.values())
            workspace.update_prefs(path, daily=config)


def set_schedule(plan, args):
    old = plan.s.get('daily') or {}
    caller = platform_policy.current() or 'claude'
    if (not old or plan.preferences.get('worker_removed') or plan.preferences.get('confirm_background')
            or old.get('background_sync') is False) and not platform_policy.role(plan.path.parent)['can_plan']:
        return dict(status='needs_primary_setup')
    switches = platform_policy.subscriptions(plan.path.parent, old)
    check(caller in switches, 'This platform has been removed')
    plist = Path.home() / 'Library/LaunchAgents' / (LABEL + '.plist')
    if args.get('initial_setup') and old:
        view = platform_policy.briefing_settings(plan)
        if not view['enabled']:
            return view
        result = schedule_result(plan)
        if not plist.is_file():
            result.update(status='job_missing', repair='set_daily_sync')
        return result
    previous_slots = platform_policy.worker_slots(old, switches)
    enabled = args.get('enabled', switches[caller])
    switches[caller] = enabled
    language = language_tag(args['language']) if 'language' in args else old.get('language')
    if enabled and not language:
        return dict(status='needs_language', field='language', source='runner_conversation',
                    existing_settings=platform_policy.briefing_settings(plan) if old else {})
    task_name = old.get('task_name', TASK_NAME) if old else args.get('task_name', 'Coach Mew')
    check(isinstance(task_name, str) and 0 < len(task_name.strip()) <= 96 and task_name.isprintable(),
          'Invalid task name')
    # Preserve the old clock as a fallback before changing the worker's first wake-up.
    config = dict(old, enabled=any(switches.values()), background_sync=True, task_name=task_name,
                  by_platform={**old.get('by_platform', {}), **switches})
    config.setdefault('default_enabled', old.get('enabled', True))
    config.setdefault('default_time', [old.get('hour', 4), old.get('minute', 0)])
    hour, minute = platform_policy.clock(old, caller)
    times = dict(old.get('platform_times', {}))
    times[caller] = [args.get('hour', hour), args.get('minute', minute)]
    config['platform_times'] = times
    platform_policy.clock(config, caller)  # Validate even when paused.
    if language:
        config['language'] = language
    slots = platform_policy.worker_slots(config, switches)
    changed = (not old.get('background_sync') or slots != previous_slots or not plist.is_file()
               or owned_job(plan.path.parent, plist.read_bytes()).get('StartCalendarInterval') != calendar_intervals(slots)
               or (not {'hour', 'minute', 'enabled'}.isdisjoint(args) and
                   subprocess.run(['/bin/launchctl', 'print', f'gui/{os.getuid()}/{LABEL}'],
                                  capture_output=True).returncode != 0))
    hint = args.get('initial_setup') and not plan.preferences.get('settings_introduced')
    with scheduled_change(plan.path.parent, plist, config, slots) if changed else nullcontext():
        plan.set_preferences(daily=config, worker_removed=False, confirm_background=False,
                             **({'settings_introduced':True} if hint else {}))
    plan.s['daily'] = config
    result = schedule_result(plan)
    if hint:
        result['introduce_settings'] = True
    return result


def settings_view(plan):
    """A stored preference, a local job and an acknowledged chat post are separate facts."""
    view = platform_policy.briefing_settings(plan)
    job = Path.home() / 'Library/LaunchAgents' / (LABEL + '.plist')
    if plan.preferences.get('worker_removed'):
        service = 'removed'
    elif not plan.s.get('daily'):
        service = 'not_configured'
    else:
        service = 'job_present' if job.is_file() else 'job_missing'
    return dict(view, service=service, chat_delivery=(
        'confirm_in_cowork' if view['platform'] == 'claude' else 'local_history_only'))


def schedule_result(plan):
    view = platform_policy.briefing_settings(plan)
    if view['platform'] != 'claude':
        return dict(view, chat_delivery='local_history_only')
    return dict(view, chat_task=chat_schedule({**plan.s['daily'], **view}))


def chat_schedule(config):
    prompt = TASK_PROMPT
    zone = str(Path('/etc/localtime').resolve()).partition('/zoneinfo/')[2] or 'Mac local'
    return dict(name=config.get('task_name',TASK_NAME), action='create_or_update' if config['enabled'] else 'pause',
                frequency='daily', time=f"{config['hour']:02d}:{config['minute']:02d}",
                timezone=zone, reply_language=config.get('language'),
                instructions=prompt + (' Setup language: ' + config['language'] + '.' if config.get('language') else ''), confirmation='required_in_claude')


def delivery_state(record):
    evidence = (record or {}).get('confirmed_by')
    return {'host_receipt':'host_reported_posted','runner_acknowledged':'runner_acknowledged'}.get(evidence,'generated')


def session_summary(session):
    result = {'name': session.get('name')}
    for step in session.get('steps') or []:
        unit = step.get('unit')
        if unit in ('seconds', 'meters') and number(step.get('value')):
            result[unit] = result.get(unit, 0) + step['value']
    return result


def briefing_plan(message, day):
    """Project only the dated plan, even when Monday's snapshot contains a full week."""
    slot = next((s for s in message.get('schedule') or [] if s.get('date') == day), {})
    if slot.get('skipped'):
        return {'status': 'runner_confirmed_skip'}
    if slot.get('session'):
        return session_summary(slot['session'])
    week = (message.get('week_plan') or {}).get('current') or {}
    status = next((d.get('status') for d in week.get('days') or [] if d.get('date') == day), None)
    return {'status': status or 'unknown'}


def week_changes(history, yesterday):
    dates = {item['id']: item['current']['date'] for item in history}
    for item in history:
        current = item['current']
        if current.get('reference') == 'yesterday.session':
            current = yesterday.get('session') or current
        original = item.get('original')
        makeup = dates.get(current.get('makeup_for'))
        if original or makeup or item.get('status') == 'cancelled':
            change = dict(date=current['date'], status=item.get('status'))
            if original:
                if original.get('same_steps_as_current'):
                    original = dict(original, steps=current.get('steps', []))
                change['original'] = dict(date=original['date'], **session_summary(original))
            if makeup:
                change['makeup_for'] = makeup
            yield change


def monday_summary(message, result):
    """Summarize the saved week once, without loading live data or raw laps."""
    previous = message['previous_calendar_week']
    fields = ('start', 'end', 'recorded_km', 'recorded_seconds', 'local_history_covers_week',
              'latest_query_covers_week')
    week = {k: previous[k] for k in fields if k in previous}
    week['goal'] = ((previous.get('objectives') or {}).get('current') or {}).get('goal')
    keys = {row['id'] for row in previous.get('key_sessions', [])}
    yesterday = message.get('yesterday') or {}
    week['days'] = []
    for row in previous.get('days', []):
        if row.get('reference') == 'yesterday':
            week['days'].append(dict(date=row['date'], reference='yesterday'))
            row = yesterday
            summary = result.setdefault('yesterday', {})
            key = (row.get('session') or {}).get('id')
        else:
            summary = dict(date=row.get('date'), status=row.get('status'))
            key = row.get('session_id')
            week['days'].append(summary)
        if key in keys:
            summary['key_session'] = True
        if isinstance(row.get('planned'), dict):
            summary['planned'] = {k: row['planned'][k] for k in ('seconds', 'meters')
                                  if number(row['planned'].get(k))}
        if result['sync'] == 'ok':
            for field in ('recorded_km', 'recorded_seconds', 'delta_seconds', 'delta_meters'):
                if field.startswith('recorded_') and not row.get('activity_ids'):
                    continue
                if number(row.get(field), float('-inf')):
                    summary[field] = row[field]
    changes = list(week_changes(previous.get('plan_history', []), yesterday))
    if changes:
        week['changes'] = changes
    result['previous_calendar_week'] = week
    result['schedule'] = [dict(date=slot['date'], **briefing_plan(message, slot['date']))
                          for slot in message.get('schedule', [])]
    goal = ((message.get('week_plan') or {}).get('current') or {}).get('goal')
    if goal:
        result['week_goal'] = goal


def briefing_summary(message, day, *, single=False):
    """Use the saved snapshot only. Never substitute newer activities or raw text."""
    if not isinstance(message, dict):
        return {'format': 'legacy_text' if isinstance(message, str) else 'unknown'}
    result = dict(plan=briefing_plan(message, day), sync=message.get('sync', 'unknown'))
    if message.get('review_status') == 'failed':
        result['review_status'] = 'failed'
    yesterday = message.get('yesterday') or {}
    if yesterday.get('status'):
        summary = {'status': yesterday['status']}
        if yesterday.get('activity_ids') and result['sync'] == 'ok':
            for field in ('recorded_km', 'recorded_seconds'):
                if number(yesterday.get(field)) and field.removeprefix('recorded_') not in yesterday.get('cached_fields', []):
                    summary[field] = yesterday[field]
        result['yesterday'] = summary
    recovery = message.get('today_recovery') or {}
    if recovery.get('date') == day:
        values = recovery.get('values') or {}
        if number(values.get('sleep_seconds')):
            result['sleep_seconds'] = values['sleep_seconds']
        if (values.get('hrv') or {}).get('status'):
            result['hrv_status'] = values['hrv']['status']
    if single and isinstance(message.get('previous_calendar_week'), dict):
        monday_summary(message, result)
    return result


def current_schedule(state, dates):
    sessions = {v['date']: v for v in state['sessions'].values() if not v['removed']}
    rows = []
    for when in dates:
        session = sessions.get(when)
        skipped = bool(session and session['id'] in state.get('skipped', {}))
        rows.append(dict(date=when, session=None if skipped else session,
                         skipped=skipped, skipped_session=session if skipped else None))
    return rows


def live_projection(plan, message, summary, day):
    # Always keep the original, dated message intact. No activities are re-imported.
    dates = [slot['date'] for slot in summary.get('schedule', [])] or [day]
    week = planning.weekly(plan.s, iso(day), single=len(dates) == 1)
    live = dict(schedule=current_schedule(plan.s, dates), week_plan=week)
    current = briefing_plan(live, day)
    original = next((s.get('session') for s in message.get('schedule') or [] if s.get('date') == day), None)
    if original and original.get('id'):
        latest = plan.s['sessions'].get(original['id'])
        if not latest or latest.get('removed'):
            summary['plan_change'] = dict(status='cancelled')
        elif latest['date'] != day:
            summary['plan_change'] = dict(status='rescheduled', date=latest['date'])
        elif original['id'] in plan.s.get('skipped', {}):
            summary['plan_change'] = dict(status='runner_confirmed_skip')
        elif latest.get('steps') != original.get('steps'):
            summary['plan_change'] = dict(status='updated')
    if current != summary['plan'] or 'plan_change' in summary:
        summary.update(schedule_changed=True, plan=current)
    if 'schedule' in summary:
        rows = [dict(date=d, **briefing_plan(live, d)) for d in dates]
        goal = ((week or {}).get('current') or {}).get('goal')
        if rows != summary['schedule'] or goal != summary.get('week_goal'):
            summary.update(schedule_changed=True, schedule=rows)
            summary.pop('week_goal', None)
            if goal:
                summary['week_goal'] = goal


def notification_summary(plan, message, day, *, single, today):
    summary = briefing_summary(message, day, single=single)
    if not isinstance(message, dict):
        return summary
    if day == today:
        live_projection(plan, message, summary, day)
    if not single:
        return summary
    if isinstance(message.get('reply_language'), str):
        summary['reply_language'] = message['reply_language']
    if plan.preferences.get('race_weather', True):
        fields = ('name', 'date', 'start', 'end', 'status', 'checked', 'days', 'median_c',
                  'between_model_c', 'change_c', 'official_warning', 'race_morning', 'notify')
        reports = [{k: row[k] for k in fields if isinstance(row.get(k), (str, float, int, bool))}
                   for row in message.get('race_weather') or [] if isinstance(row, dict)]
        if reports:
            summary['race_weather'] = reports
        if isinstance(message.get('weather_status'), str):
            summary['weather_status'] = message['weather_status']
    if day == today and isinstance(message.get('release'), dict):
        notice = updates.pending_notice(plan)
        if (notice and notice['version'] == message['release'].get('version')
                and platform_policy.current() in notice['hosts']):
            summary['release'] = dict(version=notice['version'])
    return summary


def notification_coaching(plan, day):
    # Check freshness locally. Never export the inputs or generate a new decision here.
    view = platform_policy.role(plan.path.parent)
    if view['choice_required']:
        return dict(status='choose_planner', next='facts_only')
    if (plan.s.get('daily_decision') or {}).get('date') == str(day):
        saved = daily_decision.assessment(plan, decision_facts(plan, day))
        if saved.get('next') == 'present':
            return saved
        status = 'stale'
    else:
        status = 'pending'
    return dict(status=status, next='facts_only', date=str(day), planner=view['planner'])


def history(plan, start=None, days=1, include_delivery=False, *, full=False):
    notification = platform_policy.current() and not platform_policy.role(plan.path.parent)['can_plan']
    check(not (notification and full), 'Request full training context on the primary platform.')
    check(type(days) is int and 1 <= days <= 31, '請指定 1 到 31 天')
    check(type(full) is bool, 'full 必須是布林值')
    first = iso(start) if start is not None else date.today() - timedelta(days=days - 1)
    last = first + timedelta(days=days - 1)
    entries = plan.s.get('briefings', {})
    # Another app may already have prepared today's shared summary at an earlier time.
    pending = None
    now = datetime.now().astimezone()
    today = str(now.date())
    if (first <= now.date() <= last and (notification or (plan.s.get('daily') or {}).get('platform_times'))
            and today not in platform_policy.delivery_table(plan.s)):
        view = platform_policy.briefing_settings(plan)
        if not view['enabled']:
            pending = 'disabled'
        elif (now.hour, now.minute) < (view['hour'], view['minute']):
            pending = 'not_due'
    rows = []
    for offset in range(days):
        key = str(first + timedelta(days=offset))
        if key not in entries or (key == today and pending):
            continue
        row = {'date': key}
        if full:
            row['message'] = entries[key]
            original = plan.s.get('original_briefings', {}).get(key)
            if original:
                row['original'] = original
        else:
            row['summary'] = (notification_summary(plan, entries[key], key, single=days == 1, today=today)
                              if notification else briefing_summary(entries[key], key, single=days == 1))
        if include_delivery:
            record = platform_policy.delivery_table(plan.s).get(key)
            row['delivery'] = {'status':delivery_state(record)}
            if record:
                row['delivery'].update(delivery_id=record['id'])
                if record.get('confirmed_by'):
                    row['delivery']['evidence'] = record['confirmed_by']
        rows.append(row)
    result = dict(start=str(first), end=str(last), briefings=rows)
    if pending:
        result['today_status'] = pending
    elif notification and first <= now.date() <= last and today not in entries:
        result['today_status'] = 'not_prepared'
    elif days == 1 and str(first) == today and isinstance(entries.get(today), dict) and platform_policy.current():
        if notification:
            result['coaching'] = notification_coaching(plan, now.date())
        else:
            result['coaching'] = daily_decision.for_briefing(
                plan, decision_facts(plan, now.date()), entries[today], summary=not full)
    return result


def recovery_for(api, day, state):
    values, missing = {}, []
    for key in ('sleep_seconds', 'resting_hr', 'hrv'):
        try:
            if key != 'sleep_seconds' and state.get('sensor_quality', {}).get('hr') == 'excluded':
                missing.append(key)
                continue
            if key == 'sleep_seconds':
                source = api.get_sleep_data(day)['dailySleepDTO']
                value = source.get('sleepTimeSeconds')
            elif key == 'resting_hr':
                source = api.get_stats(day)
                value = source.get('restingHeartRate')
            else:
                source = api.get_hrv_data(day)['hrvSummary']
                value = {k:source[k] for k in ('lastNightAvg','weeklyAvg') if number(source.get(k)) and source[k] > 0}
                if value and isinstance(source.get('status'),str):
                    value['status'] = source['status']
            available = bool(value) if key == 'hrv' else number(value) and value > 0
            if source.get('calendarDate', day) != day or not available:
                missing.append(key)
            else:
                values[key] = value
        except Exception:
            missing.append(key)
    return dict(date=day, values=values, missing=missing)


def briefing_facts(plan, day, run, facts=None, *, today_only=False):
    state = plan.s
    include_week = day.weekday() == 0 and not today_only
    if facts is None:
        facts = calendar_context(state, day, include_week=include_week)
    days = [str(day + timedelta(days=i)) for i in range(7 if include_week else 1)]
    schedule = current_schedule(state, days)
    today_id=schedule[0]['session']['id'] if schedule[0]['session'] else None
    decision=next((h for h in reversed(state['history']) if today_id in h.get('changes',{})),None)
    rationale=dict(reason=decision['reason'],sources=decision.get('sources',[])) if decision else None
    recovery = run.get('recovery', dict(date=str(day), values={}, missing=['sleep_seconds','resting_hr','hrv']))
    if state.get('sensor_quality', {}).get('hr') == 'excluded':
        recovery = dict(recovery, values={k:v for k,v in recovery['values'].items() if k not in ('resting_hr','hrv')},
                        missing=list(dict.fromkeys([*recovery['missing'], 'resting_hr', 'hrv'])))
    context = feedback_context(state, day)
    season = planning.season_context(state)
    method = season.pop('method')
    week = planning.weekly(state, day)
    basis = planning.rationale(state, today_id) if today_id else None
    if basis and rationale and basis.get('reason') == rationale['reason']:
        basis.pop('reason', None)
    today = comparison(state, day)
    recorded = {k: today[k] for k in ('status', 'recorded_km', 'recorded_seconds', 'cached_fields')}
    message = dict(**facts, date=str(day), reply_language=state.get('daily',{}).get('language'),
                week_plan=week, session_basis=basis, today_activity=recorded,
                **season, adopted_method=method, today_plan_rationale=rationale,
                today_recovery=recovery,
                schedule=schedule,
                runner_context=context,
                sync=run['activity_sync'], pending=len(outstanding(state)), reason=run.get('reason'),
                review_status=run.get('review_status'), review_reason=run.get('review_reason'))
    return message if include_week else daily_decision.day_view(message, day)


def confirm_delivery(plan, day, delivery_id, evidence):
    iso(day)
    record = platform_policy.delivery_table(plan.s).get(day)
    check(record and record['id'] == delivery_id and evidence in ('host_receipt', 'runner_acknowledged'),
          'The confirmation must match the stored briefing and its delivery evidence')
    if 'confirmed_by' not in record or evidence == 'runner_acknowledged':
        record['confirmed_by'] = evidence
        plan.save()
    release = plan.s.get('briefings', {}).get(day, {}).get('release')
    if release and release == updates.pending_notice(plan):
        host = platform_policy.current()
        if not host or host in release.get('hosts', []):
            scope = dict(hosts=[host]) if host else {}
            updates.confirm_notice(plan, dict(version=release['version'], evidence=evidence, **scope))
    return dict(status='already_reported', date=day, delivery_status=delivery_state(record))


def delivery_result(day, message):
    return dict(status='ready', date=day.isoformat(), includes_week=day.weekday()==0,
                sync=message.get('sync', 'unknown'), last_success=message.get('quality', {}).get('last_success'),
                pending=message.get('pending', 0), message=message)


def import_morning_activities(plan, current, connect, *, live=False):
    state = plan.s
    day = current.date()
    key = day.isoformat()
    api = None
    run = dict(date=key, at=current.isoformat(timespec='seconds'))
    try:
        api = connect(plan)
        run['activity_sync'] = plan.import_runs(api)
    except (AuthenticationRequired, NotConnected) as err:
        state['sync'] = run['activity_sync'] = str(err)
    except Exception as err:
        state['sync'] = 'failed'
        run.update(activity_sync='failed', reason=str(err) if isinstance(err, CoachError)
                   else '無法讀取 Garmin Connect，請確認網路或登入狀態。')
    else:
        run['recovery'] = recovery_for(api, key, state)
        yesterday = str(day - timedelta(days=1))
        for activity in state['runs'].values():
            if activity.get('absent_since') or activity['start'][:10] != yesterday:
                continue
            if (not state.get('hr_zones') and not activity.get('garmin_activity_zones')
                    and sensor_flags(state, activity).get('hr') != 'excluded'):
                read_activity_zones(api, activity)
            if activity.get('fit', {}).get('status') != 'available':
                activity['fit'] = fetch_fit(api, activity['id'])
    if live:
        # Keep only the latest live evidence, separate from the saved briefing and worker receipt.
        state['advice_run'] = {k:run[k] for k in ('date','activity_sync','recovery') if k in run}
        plan.save()
        return run, api
    state.pop('advice_run', None)
    state['morning_run'] = run
    state['daily_review'] = dict(at=run['at'], status='pending')
    plan.save()
    return run, api


def decision_facts(plan, day):
    state = plan.s
    run = next((r for r in (state.get('advice_run'), state.get('morning_run'))
                if r and r.get('date') == str(day)), {})
    run = dict(run, activity_sync=state.get('sync') or run.get('activity_sync', 'unknown'))
    return briefing_facts(plan, day, run, today_only=True)


def save_decision(plan, request):
    return daily_decision.save(plan, decision_facts(plan, date.today()), request)


def today_advice(plan, current, connect, *, seen=None):
    """Refresh today's evidence without scheduling, sending or changing past messages."""
    day = current.date()
    run, _ = import_morning_activities(plan, current, connect, live=True)
    run['review_status'] = 'sync_unavailable' if run['activity_sync']=='failed' else 'ready'
    message = briefing_facts(plan, day, run, today_only=True)
    coaching = daily_decision.assessment(plan, message)
    prior = plan.s.get('briefings', {}).get(str(day))
    prior = daily_decision.day_view(prior, day) if isinstance(prior, dict) and prior else {}
    fields = ('sync','yesterday','yesterday_runs','today_activity','today_recovery','runner_context',
              'today_plan_rationale','adopted_method','season','goal','primary_race','session_basis','week_plan',
              'review_status','reason')
    changed = [k for k in fields if prior and prior.get(k) != message.get(k)]
    if prior and prior.get('schedule') != message['schedule']:
        changed.append('schedule')
    record = platform_policy.delivery_table(plan.s).get(str(day),{})
    if prior and seen and seen==record.get('id'):
        if not changed:
            return dict(status='unchanged',date=str(day),sync=run['activity_sync'],schedule=message['schedule'],coaching=coaching)
        return dict(status='changes_only',date=str(day),sync=run['activity_sync'],coaching=coaching,
                    changed_since_briefing=changed,changes={k:message.get(k) for k in changed})
    return dict(status='refreshed', message=message, coaching=coaching, changed_since_briefing=changed,
                original_available=bool(prior), release=updates.pending_notice(plan))


def review_morning(plan, day, run, *, stats_only=False):
    state = plan.s
    review = state['daily_review']
    previous_status = run.get('review_status')
    facts = None
    try:
        if not stats_only:
            facts = calendar_context(state, day, include_week=day.weekday() == 0)
        if run['activity_sync'] == 'failed':
            run['review_status'] = 'sync_unavailable'
        elif previous_status != 'ready':
            summary = plan.local_stats(day)
            review.update(weeks=summary['weeks'], candidates=summary['match_candidates'], status='ready_for_coach')
            run['review_status'] = 'ready'
    except Exception:
        if facts is None:
            facts = dict(quality=data_quality(state, day))
        run.update(review_status='failed', review_reason='本機訓練回顧暫時無法產生。')
        review['status'] = 'failed'
    else:
        run.pop('review_reason', None)
    if run['review_status'] != previous_status:
        plan.save()
    return facts


def prepare_morning(plan, current, connect, *, refresh=False):
    state = plan.s
    day = current.date()
    run = state.get('morning_run') or {}
    api = None
    if refresh or run.get('date') != day.isoformat() or run.get('activity_sync') != 'ok':
        run, api = import_morning_activities(plan, current, connect)
    # Older workers may have saved the successful import before recording a review.
    review = state.setdefault('daily_review', dict(at=run['at'], status='pending'))
    facts = review_morning(plan, day, run)
    delivery = review.get('delivery', {})
    retry = delivery.get('retry') or (delivery.get('status') == 'pending_review' and not delivery.get('blocked'))
    if run['activity_sync'] == 'ok' and (not run.get('publication_checked') or retry):
        if state['auto'] and state['queue']:
            try:
                client = api if api is not None else connect(plan)
                review['delivery'] = plan.flush(client, earliest_first=True, only=state.get('continuations',[]))
            except Exception:
                review['delivery'] = dict(status='pending_review', retry='reconcile', pending=len(outstanding(state)))
        delivery = review.get('delivery', {})
        run['publication_checked'] = not delivery.get('retry')
        plan.save()
    return briefing_facts(plan, day, run, facts)


def await_preparation(path, load, sleep):
    # Let a simultaneous local worker acquire the lock. No model, network or receipt here.
    job = Path.home() / 'Library/LaunchAgents' / (LABEL + '.plist')
    if not job.is_file() or not path.is_file():
        return
    now = datetime.now().astimezone()
    previous = None
    for _ in range(15):
        # The worker replaces files atomically. Avoid decoding a year of runs on each poll.
        stamp = path.stat()
        signature = (stamp.st_ino, stamp.st_mtime_ns)
        if signature == previous:
            sleep(1)
            continue
        previous = signature
        plan = load(path)
        view = platform_policy.briefing_settings(plan)
        if (not view['enabled'] or not view['background_sync']
                or (now.hour, now.minute) < (view['hour'], view['minute'])
                or str(now.date()) in plan.s.get('briefings', {})):
            return
        sleep(1)


def morning(plan, current, connect, *, for_chat=False, resume_after=None, weather_rows=()):
    """Both schedulers use this operation under the runner's process lock."""
    saved_only = for_chat and platform_policy.current() and not platform_policy.role(plan.path.parent)['can_plan']
    result = _morning(plan, current, connect, for_chat=for_chat, resume_after=resume_after,
                      weather_rows=weather_rows, saved_only=saved_only)
    if saved_only and 'message' in result:
        result['message'] = notification_summary(plan, result['message'], result['date'], single=True, today=str(current.date()))
        result['coaching'] = notification_coaching(plan, current.date())
        result['notification_only'] = True
    elif for_chat and result['status'] == 'ready' and platform_policy.current():
        result['coaching'] = daily_decision.for_briefing(
            plan, decision_facts(plan, current.date()), result['message'])
    return result


def _morning(plan, current, connect, *, for_chat, resume_after, weather_rows, saved_only=False):
    s = plan.s
    config = s.get('daily') or {}
    enabled = platform_policy.enabled(plan,for_chat=for_chat)
    if not enabled and (for_chat or not config.get('background_sync')):
        return dict(status='disabled')
    due = (platform_policy.clock(config, platform_policy.current() or 'claude') if for_chat else
           platform_policy.worker_slots(config, platform_policy.subscriptions(plan.path.parent, config))[0])
    if (current.hour, current.minute) < due:
        return dict(status='not_due')
    day = current.date()
    key = day.isoformat()
    if not enabled:
        # Only continue batches already authorized for automatic delivery.
        if not s.get('account'):
            return dict(status='not_connected')
        run = s.get('morning_run') or {}
        if run.get('date') != key or run.get('activity_sync') != 'ok':
            run, api = import_morning_activities(plan, current, connect)
        else:
            api = None
        if run['activity_sync']=='ok' and s['auto'] and set(s.get('continuations',[])).intersection(s['queue']):
            plan.flush(api or connect(plan), earliest_first=True, only=s['continuations'])
        s.setdefault('daily_review', dict(at=run['at'], status='pending'))
        review_morning(plan, day, run, stats_only=True)
        return dict(status='sync_only', sync=run['activity_sync'])
    if saved_only and not isinstance(s.get('briefings', {}).get(key), dict):
        return dict(status='not_prepared', date=key, notification_only=True)
    saved = s.setdefault('briefings', {})
    deliveries = platform_policy.delivery_table(s,create=for_chat)
    record = deliveries.get(key)
    legacy = platform_policy.current() in (None,'claude') and key in s.get('chat_briefing_dates', [])
    if record is None and legacy and isinstance(saved.get(key), dict):
        # Prior versions recorded retrieval without a delivery receipt.
        record = deliveries[key] = dict(id=uuid4().hex, attempt_id=uuid4().hex, retry_after=0)
        plan.save()
    if for_chat and record:
        if record.get('confirmed_by'):
            return dict(status='already_reported', date=key)
        result = delivery_result(day, saved[key])
        result.update(delivery_id=record['id'], attempt_id=record['attempt_id'])
        if resume_after != record['attempt_id']:
            result['status'] = 'delivery_pending' if current.timestamp() < record['retry_after'] else 'delivery_unconfirmed'
            return result
        record['attempt_id'] = result['attempt_id'] = uuid4().hex
        record['retry_after'] = current.timestamp() + 300
        plan.save()
        return result
    if saved_only:
        return issue_delivery(plan, day, saved[key], deliveries, current)
    # A second client gets its own receipt for the same facts, without a second sync or publication.
    if key in saved and platform_policy.handled(s,key):
        if for_chat:
            return issue_delivery(plan, day, saved[key], deliveries, current)
        # A failed import may be retried, without replacing facts already shown to a runner.
        return delivery_result(day,prepare_morning(plan,current,connect))
    refresh = False
    previous = s.get('morning_run') or {}
    if for_chat and previous.get('date') == key and previous.get('activity_sync') == 'ok' and previous.get('at'):
        # A delayed first chat delivery should include uploads after the local worker ran.
        age = current.timestamp() - datetime.fromisoformat(previous['at']).timestamp()
        scheduled = current.replace(hour=due[0], minute=due[1], second=0, microsecond=0)
        # A later platform running on time isn't a delayed briefing.
        if age >= 900 and current.timestamp() - scheduled.timestamp() >= 900:
            refresh = True
    message = prepare_morning(plan, current, connect, refresh=refresh)
    if plan.s['races']:
        reports = weather.attempt(lambda:weather.briefing(plan,current)) if weather_rows==() else weather_rows
        if reports:
            message['race_weather']=reports
        elif reports is None:
            message['weather_status']='unavailable'
    notice = saved[key].get('release') if isinstance(saved.get(key), dict) else None
    if notice and notice != updates.pending_notice(plan):
        notice = None
    if not notice and not record:
        notice = updates.monthly_notice(plan, day)
    if notice:
        message['release'] = notice
    if for_chat:
        return issue_delivery(plan, day, message, deliveries, current)
    if remember_briefing(s, key, message):
        plan.save()
    return delivery_result(day, message)


def remember_briefing(state, key, message, *, posting=False):
    """Local reads do not issue receipts. Never replace a good snapshot on a later worker tick."""
    saved = state['briefings']
    prior = saved.get(key)
    if prior == message:
        return False
    if prior is not None:
        retry = isinstance(prior, dict) and (prior.get('sync') == 'failed' or prior.get('review_status') == 'failed')
        if not posting and not retry:
            return False
        # Preserve the first snapshot even when a failed import recovers or chat delivery is delayed.
        state.setdefault('original_briefings', {}).setdefault(key, prior)
    saved[key] = message
    return True


def issue_delivery(plan,day,message,deliveries,current):
    key=day.isoformat()
    record = deliveries[key] = dict(id=uuid4().hex, attempt_id=uuid4().hex, retry_after=current.timestamp()+300)
    remember_briefing(plan.s, key, message, posting=True)
    plan.save()
    result = delivery_result(day,message)
    result.update(delivery_id=record['id'], attempt_id=record['attempt_id'])
    return result
