"""Commands shared by Claude and the optional local daily job."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from datetime import date, datetime, timedelta

# -I keeps user site packages and PYTHONPATH out; these modules ship in the same bundle.
sys.path.insert(0,str(Path(__file__).resolve().parent))
import garmin as g
import daily
import references
import updates
from run_analysis import fetch_fit, visible_run, garmin_profile_zones, read_activity_zones
from personal import Plan, now
from publish import CoachError, check, iso, send

def connect(plan):
    check((g.AUTH/'garmin_tokens.json').is_file(),"尚未連接 Garmin，請先使用 connect_garmin")
    try:
        Garmin = g.load_sdk()
    except (OSError, ImportError, subprocess.SubprocessError) as err:
        raise CoachError('Garmin 元件尚未完成驗證，請確認 PyPI 連線後重試') from err
    api=Garmin(retry_attempts=1);api.login(str(g.AUTH));plan.bind(api)
    return api

def confirm(text):
    # text consists of fixed labels and validated ISO dates only.
    script='button returned of (display dialog "'+text+'" with title "Coach Mew · Garmin Connect" default button 1)'
    r=subprocess.run(['/usr/bin/osascript','-e',script],capture_output=True,timeout=60)
    check(r.returncode==0,"跑者未確認，此操作未執行")

def inspect_run(plan,api,key):
    r=plan.s['runs'].get(key);check(r,"歷史同步清單中找不到此活動")
    check(not r.get('absent_since'), "最近完整同步未找到此活動，請先核對")
    if not plan.s.get('hr_zones') and plan.s.get('sensor_quality', {}).get('hr') != 'excluded':
        read_activity_zones(api, r)
        if not r.get('garmin_activity_zones'):
            plan.s['garmin_zone_profile'] = garmin_profile_zones(api)
    refreshed = fetch_fit(api,key)
    if refreshed['status']=='available' or r.get('fit',{}).get('status')!='available':
        r['fit'] = refreshed
    plan.save()
    activity = visible_run(plan.s,r)
    recovery = daily.recovery_for(api, r['start'][:10], plan.s)
    result = dict(activity=activity, fit_fetch=refreshed['status'], recovery_date=recovery['date'],
                  missing=list(recovery['missing']), **recovery['values'])
    try:
        fields = ('lapIndex','distance','duration','averageHR','maxHR','elevationGain')
        result['splits'] = [{k:lap.get(k) for k in fields} for lap in api.get_activity_splits(key)['lapDTOs'][:200]]
    except Exception:
        result['splits'] = []
    if not result['splits']:
        result['missing'].append('splits')
    for lap in result.get('splits', []):
        if activity['terrain']=='reported_flat' or activity['sensor_quality']['altitude']=='excluded':
            lap.pop('elevationGain',None)
        if activity['sensor_quality']['hr']=='excluded':
            lap.pop('averageHR',None)
            lap.pop('maxHR',None)
    return result

def get_hr_zones(plan, args):
    if plan.s.get('hr_zones'):
        return dict(status='available', settings=plan.s['hr_zones'])
    profile = garmin_profile_zones(connect(plan))
    plan.s['garmin_zone_profile'] = profile
    plan.save()
    return profile


def runner_week(plan, args):
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    week = plan.context(args.get('start', str(monday)))
    guide = references.PLAN_GUIDES[week['planning_mode']] + '\n' + references.GUIDE
    return dict(week, hr_zones=plan.s.get('hr_zones') or plan.s.get('garmin_zone_profile', {}).get('settings'), guide=guide, evidence=references.EVIDENCE, daily=plan.s.get('daily'))


def publish_plan(plan, result, *, limit=None):
    state = plan.s
    if state['queue'] and state['auto'] and not result['local_only']:
        try:
            result['delivery'] = plan.flush(connect(plan), limit=len(state['queue']) if limit is None else limit)
        except Exception as err:
            reason = str(err) if isinstance(err, CoachError) else '連線或寫入待核對'
            result['delivery'] = dict(status='pending_review', reason=reason, pending=len(state['queue']))
    result['pending'] = len(state['queue'])
    return result


def generate_plan(plan, args):
    prepared = plan.prepare_draft(args, sources=references.decision_sources(plan.s, args))
    result = plan.commit(prepared['preview'])
    result['publication_destination'] = prepared['publication_destination']
    result['changes'] = prepared['preview']['changes']
    return publish_plan(plan, result)


def sync_runs(plan, args):
    if args:
        check('start' in args and 'end' in args, '請指定補查起日與迄日')
        start, end = iso(args['start']), iso(args['end'])
        check(start <= end <= date.today(), '請指定有效的歷史日期範圍')
        return plan.resync_range(connect(plan), start, end)
    try:
        sync = plan.import_runs(connect(plan))
    except Exception:
        if plan.s['sync'] != 'failed':
            plan.s['sync'] = 'failed'
            plan.save()
        raise
    try:
        return plan.review()
    except Exception:
        return dict(status='local_error', sync=sync, checked=plan.s['checked'],
                    message='本機訓練回顧暫時無法產生。', retry_with='training_review')


def save_review(plan, args):
    state = plan.s
    check(args['decision'] in ('maintain', 'short_term', 'season') and args['reason'].strip(), '需要決定與依據')
    check(args['version'] == state['version'], '請讀取最新課表')
    record = dict(at=now(), decision=args['decision'], reason=args['reason'], version=state['version'],
                  last_sync=state['checked'], sources=references.decision_sources(state, args))
    state['analysis'] = record
    state['history'].append(record)
    plan.save()
    return record


def test_workout(plan, args):
    api = connect(plan)
    mode = args['action']
    key = 'device-acceptance'
    state = plan.s
    entry = state['registry'].get(key, {})
    minutes = args.get('main_minutes', state.get('test_duration', 10))
    check(type(minutes) is int and 1 <= minutes <= 60, '測試主課需為 1–60 分鐘')
    parts = [dict(kind=kind, unit='seconds', value=duration * 60)
             for kind, duration in [('warmup', 5), ('run', minutes), ('cooldown', 5)]]
    destination = entry.get('date')
    if mode == 'library':
        check(not destination, '測試課已排入日曆，請明確要求改期或取消')
    elif mode == 'schedule':
        check(entry.get('wid'), '請先建立獨立測試課')
        destination = args['date']
        check(iso(destination) >= date.today(), '請指定今天或未來的空白日期')
        confirm('Garmin Connect · 📅 ' + destination + ' · 🏃？')
    elif mode == 'cancel':
        check(entry.get('wid'), '沒有已登記的測試課')
        destination = None
    else:
        raise CoachError('未知測試操作')
    receipt = send(api, state['registry'], key, '馬拉松教練測試', parts, destination, plan.save, mode == 'cancel')
    state.update(device_test=receipt, test_duration=minutes)
    plan.save()
    return receipt


def morning_report(plan, args, *, for_chat=False):
    if not for_chat and daily.worker_owner_removed(plan.path.parent):
        return daily.disable_schedule(plan, retiring_worker=True)
    return daily.morning(plan, datetime.now().astimezone(), connect, for_chat=for_chat,
                         resume_after=args.get('resume_after'))


# These handlers only read the last atomically saved runner.json.
SNAPSHOT_TOOLS = {
    'runner_week': runner_week,
    'training_review': lambda plan, args: plan.review(args.get('focus')),
    'briefing_history': lambda plan, args: daily.history(plan, **args),
}

TOOLS = {
    **SNAPSHOT_TOOLS,
    'runner_profile': Plan.profile,
    'runner_feedback': lambda plan, args: plan.record_feedback(args['date'], args['note']),
    'plan_preview': lambda plan, args: plan.draft(args, sources=references.decision_sources(plan.s, args)),
    'plan_generate': generate_plan,
    'plan_accept': lambda plan, args: publish_plan(plan, plan.adopt(args['draft_key']), limit=5),
    'publish_pending': lambda plan, args: plan.flush(connect(plan)),
    'publishing_preference': lambda plan, args: plan.set_publishing(args['enabled']),
    'record_skipped_session': lambda plan, args: plan.set_skipped(args['session_id'], args['skipped']),
    'match_runs': lambda plan, args: plan.match(args['session_id'], args['activity_ids'], args.get('replace', False)),
    'sync_runs': sync_runs,
    'run_details': lambda plan, args: inspect_run(plan, connect(plan), args['activity_id']),
    'get_hr_zones': get_hr_zones,
    'set_hr_zones': Plan.set_hr_zones,
    'sensor_quality': lambda plan, args: plan.set_sensor_quality(args['sensor'], args['status']),
    'activity_terrain': lambda plan, args: plan.set_terrain(args['activity_id'], args['terrain']),
    'save_review': save_review,
    'test_workout': test_workout,
    'choose_training_file': references.choose_training_file,
    'read_training_section': references.read_training_section,
    'method_preview': references.method_preview,
    'method_accept': references.method_accept,
    'search_research': references.search_research,
    'read_research_section': references.read_research_section,
    'set_daily_sync': daily.set_schedule,
    'uninstall_daily': daily.uninstall_script_schedule,
    'daily_tick': morning_report,
    'morning_briefing': lambda plan, args: morning_report(plan, args, for_chat=True),
    'confirm_briefing_delivery': lambda plan, args: daily.confirm_delivery(
        plan, args['date'], args['delivery_id'], args['evidence']),
}


def dispatch(plan, operation, args):
    handler = TOOLS.get(operation)
    check(handler is not None, '未知操作')
    return handler(plan, args)


def main(operation, args):
    if operation == 'check_coach_update':
        if not args.get('automatic'):
            return updates.latest()
        if date.today().day != 1:
            return dict(status='quiet')
    path = g.ROOT.parent / 'personal' / 'runner.json'
    if operation in SNAPSHOT_TOOLS:
        return dispatch(Plan(path), operation, args)
    g.ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = g.acquire()
    if operation in ('daily_tick', 'morning_briefing'):
        deadline = time.monotonic() + 25
        while lock is None and time.monotonic() < deadline:
            time.sleep(0.5)
            lock = g.acquire()
    if lock is None:
        return dict(status='busy', message='其他同步或登入進行中，請稍後重試')
    with lock:
        if operation == 'check_coach_update':
            plan = Plan(path)
            notice = updates.monthly_notice(plan, date.today())
            if notice:
                plan.save()
            return dict(status='notice', release=notice) if notice else dict(status='quiet')
        if operation == 'apply_coach_update':
            return updates.apply(args['version'])
        return dispatch(Plan(path), operation, args)


if __name__ == '__main__':
    os.umask(0o077)
    os.environ.pop('GARMINTOKENS', None)
    try:
        operation = sys.argv[1]
        args = {} if operation == 'daily_tick' else json.load(sys.stdin)
        result = main(operation, args)
    except CoachError as error:
        result = dict(status='blocked', message=str(error))
    except (ValueError, KeyError, TypeError):
        result = dict(status='error', message='輸入、文件或遠端回應格式不符，請檢查後重試。')
    except Exception:
        result = dict(status='error', message='操作未完成，請確認連線與權限。遠端寫入需先核對。')
    print(json.dumps(result, ensure_ascii=False))
