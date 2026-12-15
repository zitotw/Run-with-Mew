"""Install an optional macOS user LaunchAgent with a stable local worker copy."""
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import plistlib
import subprocess
from tempfile import NamedTemporaryFile
import sys
from publish import CoachError, check, iso

from uuid import uuid4

import updates
import re
from calendar_review import calendar_context, data_quality
from insights import feedback_context
from run_analysis import fetch_fit, number, read_activity_zones
from worker import LABEL, install_worker, remove_script_owner, worker_owner_removed


def replace_file(path, contents):
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(contents)
    os.replace(tmp.name, path)


def configure(root, enabled, hour, minute, *, retiring_worker=False):
    check(type(hour) is int and 0 <= hour < 24 and type(minute) is int and 0 <= minute < 60,
          '請指定有效的本地時間')
    plist = Path.home() / 'Library/LaunchAgents' / f'{LABEL}.plist'
    domain = f'gui/{os.getuid()}'
    previous = plist.read_bytes() if plist.exists() else None
    if previous is not None:
        job = plistlib.loads(previous)
        args = job.get('ProgramArguments', [])
        check(job.get('Label') == LABEL and args[1:] == ['-I', str(root / 'daily-worker/runner.py'), 'daily_tick'],
              'An existing macOS job has a different owner. Its schedule was preserved.')
    if enabled:
        folder = root / 'daily-worker'
        install_worker(folder, Path(__file__).resolve().parent)
        plist.parent.mkdir(parents=True, exist_ok=True)
        job = dict(Label=LABEL, ProgramArguments=[sys._base_executable, '-I', str(folder / 'runner.py'), 'daily_tick'],
                   StartCalendarInterval=dict(Hour=hour, Minute=minute), ProcessType='Background')
    if previous is not None:
        # When the current process is the job, bootout can terminate it immediately.
        if retiring_worker:
            plist.unlink()
            subprocess.run(['/bin/launchctl', 'bootout', f'{domain}/{LABEL}'], capture_output=True)
            return
        stopped = subprocess.run(['/bin/launchctl', 'bootout', domain, str(plist)], capture_output=True)
        if stopped.returncode:
            loaded = subprocess.run(['/bin/launchctl', 'print', f'{domain}/{LABEL}'], capture_output=True)
            check(loaded.returncode != 0, 'macOS 無法停止原有排程，請重試')
    if enabled:
        replace_file(plist, plistlib.dumps(job))
        command = ['/bin/launchctl', 'bootstrap', domain, str(plist)]
        if subprocess.run(command, capture_output=True).returncode:
            if previous is None:
                plist.unlink(missing_ok=True)
            else:
                replace_file(plist, previous)
                subprocess.run(command, capture_output=True)
            raise CoachError('macOS 無法啟用本機晨報排程，請重新設定晨報')
    else:
        plist.unlink(missing_ok=True)
    return dict(enabled=enabled, hour=hour, minute=minute, timezone='Mac local')

TASK_NAME = '馬拉松教練晨報'
TASK_PROMPT = json.loads(Path(__file__).with_name('prompts.json').read_bytes())['scheduled']


def uninstall_script_schedule(plan, args):
    if remove_script_owner(plan.path.parent / 'daily-worker', args.get('source')):
        return dict(status='shared_schedule_retained')
    return disable_schedule(plan)


def disable_schedule(plan, *, retiring_worker=False):
    config = plan.s.get('daily') or {}
    # Preserve data and make any already-started worker inert first.
    if config.get('enabled'):
        config['enabled'] = False
        plan.save()
    configure(plan.path.parent, False, config.get('hour', 4), config.get('minute', 0), retiring_worker=retiring_worker)
    return dict(status='disabled', cowork_task=config.get('task_name', TASK_NAME) if config else None)


def language_tag(value):
    check(isinstance(value,str) and len(value)<=64 and re.fullmatch(r'[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*',value),
          'Expected a language tag such as en, ja or zh-Hant.')
    return value


def set_schedule(plan, args):
    old = plan.s.get('daily') or {}
    if args.get('initial_setup') and old:
        if old.get('enabled'):
            result = schedule_result(old)
            if not (Path.home() / 'Library/LaunchAgents' / (LABEL + '.plist')).is_file():
                result.update(status='job_missing', repair='set_daily_sync')
            return result
        return dict(old)
    enabled = args.get('enabled', old.get('enabled', True))
    language = language_tag(args['language']) if 'language' in args else old.get('language')
    if enabled and not language:
        return dict(status='needs_language', field='language', source='runner_conversation', existing_settings=old)
    task_name = old.get('task_name', TASK_NAME) if old else args.get('task_name', 'Coach Mew')
    check(isinstance(task_name, str) and 0 < len(task_name.strip()) <= 96 and task_name.isprintable(),
          'Invalid task name')
    hour = args.get('hour', old.get('hour', 4))
    minute = args.get('minute', old.get('minute', 0))
    plist = Path.home() / 'Library/LaunchAgents' / (LABEL + '.plist')
    unchanged = old and (old['enabled'], old['hour'], old['minute']) == (enabled, hour, minute)
    if unchanged and 'language' in args and plist.is_file() == enabled:
        config = dict(old)
    else:
        config = configure(plan.path.parent, enabled, hour, minute)
    config['task_name'] = task_name
    if language:
        config['language'] = language
    plan.s['daily'] = config
    plan.save()
    return schedule_result(config)


def schedule_result(config):
    if os.environ.get('MARATHON_COACH_HOST') in ('codex', 'antigravity'):
        return dict(config, chat_delivery='local_history_only')
    return dict(config, chat_task=chat_schedule(config))


def chat_schedule(config):
    zone = str(Path('/etc/localtime').resolve()).partition('/zoneinfo/')[2] or 'Mac local'
    return dict(name=config.get('task_name',TASK_NAME), action='create_or_update' if config['enabled'] else 'pause',
                frequency='daily', time=f"{config['hour']:02d}:{config['minute']:02d}",
                timezone=zone, reply_language=config.get('language'),
                instructions=TASK_PROMPT + (' Setup language: ' + config['language'] + '.' if config.get('language') else ''), confirmation='required_in_claude')


def delivery_state(record):
    evidence = (record or {}).get('confirmed_by')
    return {'host_receipt':'host_reported_posted','runner_acknowledged':'runner_acknowledged'}.get(evidence,'generated')


def history(plan, start=None, days=7, include_delivery=False):
    check(type(days) is int and 1 <= days <= 31, '請指定 1 到 31 天')
    first = iso(start) if start is not None else date.today() - timedelta(days=days - 1)
    last = first + timedelta(days=days - 1)
    entries = plan.s.get('briefings', {})
    rows = [dict(date=k, message=entries[k]) for k in sorted(entries) if str(first) <= k <= str(last)]
    for row in rows:
        original = plan.s.get('original_briefings',{}).get(row['date'])
        if original:
            row['original'] = original
    if include_delivery:
        for row in rows:
            record = plan.s.get('briefing_delivery', {}).get(row['date'])
            row['delivery'] = {'status':delivery_state(record)}
            if record:
                row['delivery'].update(delivery_id=record['id'])
                if record.get('confirmed_by'):
                    row['delivery']['evidence'] = record['confirmed_by']
    return dict(start=str(first), end=str(last), briefings=rows)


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


def briefing_facts(plan, day, run, facts=None):
    state = plan.s
    if facts is None:
        facts = calendar_context(state, day, include_week=day.weekday() == 0)
    sessions = {v['date']:v for v in state['sessions'].values() if not v['removed']}
    days = [str(day + timedelta(days=i)) for i in range(7 if day.weekday()==0 else 1)]
    schedule = []
    for when in days:
        session = sessions.get(when)
        skipped = bool(session and session['id'] in state.get('skipped', {}))
        schedule.append(dict(date=when, session=None if skipped else session,
                             skipped=skipped, skipped_session=session if skipped else None))
    today_id=schedule[0]['session']['id'] if schedule[0]['session'] else None
    decision=next((h for h in reversed(state['history']) if today_id in h.get('changes',{})),None)
    rationale=dict(reason=decision['reason'],sources=decision.get('sources',[])) if decision else None
    recovery = run.get('recovery', dict(date=str(day), values={}, missing=['sleep_seconds','resting_hr','hrv']))
    if state.get('sensor_quality', {}).get('hr') == 'excluded':
        recovery = dict(recovery, values={k:v for k,v in recovery['values'].items() if k not in ('resting_hr','hrv')},
                        missing=list(dict.fromkeys([*recovery['missing'], 'resting_hr', 'hrv'])))
    return dict(**facts, date=str(day), reply_language=state.get('daily',{}).get('language'),
                adopted_method=state.get('method'), today_plan_rationale=rationale,
                today_recovery=recovery,
                schedule=schedule,
                feedback=feedback_context(state,day)['recent'], runner_context=feedback_context(state,day),
                sync=run['activity_sync'], pending=len(state['queue']), reason=run.get('reason'),
                review_status=run.get('review_status'), review_reason=run.get('review_reason'))


def confirm_delivery(plan, day, delivery_id, evidence):
    iso(day)
    record = plan.s.get('briefing_delivery', {}).get(day)
    check(record and record['id'] == delivery_id and evidence in ('host_receipt', 'runner_acknowledged'),
          'The confirmation must match the stored briefing and its delivery evidence')
    if 'confirmed_by' not in record or evidence == 'runner_acknowledged':
        record['confirmed_by'] = evidence
        plan.save()
    release = plan.s.get('briefings', {}).get(day, {}).get('release')
    if release and release == plan.s.get('pending_release'):
        updates.confirm_notice(plan, dict(version=release['version'], evidence=evidence))
    return dict(status='already_reported', date=day, delivery_status=delivery_state(record))


def delivery_result(day, message):
    return dict(status='ready', date=day.isoformat(), includes_week=day.weekday()==0,
                sync=message['sync'], last_success=message['quality']['last_success'],
                pending=message['pending'], message=message)


def import_morning_activities(plan, current, connect, *, live=False):
    state = plan.s
    day = current.date()
    key = day.isoformat()
    api = None
    run = dict(date=key, at=current.isoformat(timespec='seconds'))
    try:
        api = connect(plan)
        run['activity_sync'] = plan.import_runs(api)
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
            if not state.get('hr_zones') and state.get('sensor_quality', {}).get('hr') != 'excluded':
                read_activity_zones(api, activity)
            if activity.get('fit', {}).get('status') != 'available':
                activity['fit'] = fetch_fit(api, activity['id'])
    if live:
        plan.save()
        return run, api
    state['morning_run'] = run
    state['daily_review'] = dict(at=run['at'], status='pending')
    plan.save()
    return run, api


def today_advice(plan, current, connect):
    """Refresh today's evidence without scheduling, sending or changing past messages."""
    day = current.date()
    run, _ = import_morning_activities(plan, current, connect, live=True)
    run['review_status'] = 'sync_unavailable' if run['activity_sync']=='failed' else 'ready'
    message = briefing_facts(plan, day, run)
    prior = plan.s.get('briefings', {}).get(str(day))
    fields = ('yesterday','yesterday_runs','today_recovery','schedule','feedback','runner_context')
    changed = [k for k in fields if prior and prior.get(k) != message.get(k)]
    return dict(status='refreshed', message=message, changed_since_briefing=changed,
                original_available=bool(prior), release=updates.pending_notice(plan))


def review_morning(plan, day, run):
    state = plan.s
    review = state['daily_review']
    previous_status = run.get('review_status')
    facts = None
    try:
        facts = calendar_context(state, day, include_week=day.weekday() == 0)
        if run['activity_sync'] == 'failed':
            run['review_status'] = 'sync_unavailable'
        elif previous_status != 'ready':
            summary = plan.review()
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
                review['delivery'] = plan.flush(client, earliest_first=True)
            except Exception:
                review['delivery'] = dict(status='pending_review', retry='reconcile', pending=len(state['queue']))
        delivery = review.get('delivery', {})
        run['publication_checked'] = not delivery.get('retry')
        plan.save()
    return briefing_facts(plan, day, run, facts)


def morning(plan, current, connect, *, for_chat=False, resume_after=None):
    """Both schedulers use this operation under the runner's process lock."""
    s = plan.s
    config = s.get('daily') or {}
    if not config.get('enabled'):
        return dict(status='disabled')
    if (current.hour, current.minute) < (config['hour'], config['minute']):
        return dict(status='not_due')
    day = current.date()
    key = day.isoformat()
    saved = s.setdefault('briefings', {})
    deliveries = s.setdefault('briefing_delivery', {})
    record = deliveries.get(key)
    legacy = key in s.get('chat_briefing_dates', [])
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
    refresh = False
    previous = s.get('morning_run') or {}
    if for_chat and previous.get('date') == key and previous.get('activity_sync') == 'ok' and previous.get('at'):
        # A delayed first chat delivery should include uploads after the local worker ran.
        age = current.timestamp() - datetime.fromisoformat(previous['at']).timestamp()
        if age >= 900:
            if key in saved:
                s.setdefault('original_briefings', {}).setdefault(key, saved[key])
            refresh = True
    message = prepare_morning(plan, current, connect, refresh=refresh)
    if day.day == 1:
        notice = (saved.get(key) or {}).get('release')
        if notice and notice['version'] in s.get('release_notices',[]):
            notice = None
        if not notice and not record:
            notice = updates.monthly_notice(plan, day)
        if notice:
            message['release'] = notice
    if for_chat:
        record = deliveries[key] = dict(id=uuid4().hex, attempt_id=uuid4().hex, retry_after=current.timestamp()+300)
        # Older running hosts consult this list to suppress duplicate sends.
        s.setdefault('chat_briefing_dates', []).append(key)
        saved[key] = message
        plan.save()
    elif not record and saved.get(key) != message:
        saved[key] = message
        plan.save()
    result = delivery_result(day, message)
    if for_chat:
        result.update(delivery_id=record['id'], attempt_id=record['attempt_id'])
    return result
