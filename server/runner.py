"""Commands shared by the desktop clients and the local daily job."""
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
from worker import worker_owner_removed
import references
import updates
import notices
import maintenance
import workspace_state as workspace
import support
import platform_policy
import runner_data
import season
import weather
import planning
from publication_queue import outstanding, unverified
import storage
from insights import feedback_context, intervals, observation
from run_analysis import brief_run, fetch_fit, visible_run, garmin_profile_zones, read_activity_zones, sensor_flags, number
from personal import Plan, now
from publish import CoachError, AuthenticationRequired, NotConnected, check, iso

def connect(plan):
    if not (g.AUTH/'garmin_tokens.json').is_file():
        raise NotConnected('disconnected' if g.state().get('status') == 'disconnected' else 'not_connected')
    try:
        Garmin = g.load_sdk()
    except (OSError, ImportError, subprocess.SubprocessError) as err:
        raise CoachError('Garmin 元件尚未完成驗證，請確認 PyPI 連線後重試') from err
    api=Garmin(retry_attempts=1)
    try:
        api.login(str(g.AUTH))
    except Exception as err:
        if type(err).__name__=='GarminConnectAuthenticationError':
            raise AuthenticationRequired('authentication_required') from err
        raise
    plan.bind(api)
    return api

def garmin_laps(api, activity):
    """Normalise the fallback source to the same units and sensor rules as FIT laps."""
    fields = {'duration':'total_timer_time', 'distance':'total_distance'}
    quality = activity['sensor_quality']
    if quality['hr'] != 'excluded':
        fields.update(averageHR='avg_heart_rate', maxHR='max_heart_rate')
    if activity['terrain'] != 'reported_flat' and quality['altitude'] != 'excluded':
        fields['elevationGain'] = 'total_ascent'
    try:
        rows = api.get_activity_splits(activity['id'])['lapDTOs']
    except Exception:
        return []
    if not isinstance(rows, list) or not all(isinstance(lap, dict) for lap in rows):
        return []
    return [{field:lap[key] for key, field in fields.items() if number(lap.get(key))} for lap in rows]


MAX_SPLITS = 100


def split_range(args, detail):
    check(detail == 'splits' or not {'offset', 'limit', 'last'}.intersection(args),
          'Lap ranges are for splits only')
    if 'last' in args:
        check('offset' not in args and 'limit' not in args, 'Use last alone or offset and limit')
        offset, limit = None, args['last']
    else:
        offset, limit = args.get('offset', 0), args.get('limit', MAX_SPLITS)
        check(type(offset) is int and offset >= 0, 'Use a non-negative lap offset')
    check(type(limit) is int and 1 <= limit <= MAX_SPLITS, f'Use a lap count of 1–{MAX_SPLITS}')
    return offset, limit


def lap_detail(state, activity, detail, client, offset, limit):
    laps = activity['fit'].get('laps', [])
    source = 'fit'
    # FIT stores at most 200 laps. Its last cached lap may not be the finish.
    truncated = len(laps) >= 200
    if not laps or (detail == 'splits' and truncated and (offset is None or offset >= len(laps))):
        laps = garmin_laps(client(), activity)
        source = 'garmin_splits'
        truncated = False
    if detail == 'splits':
        if offset is None:
            offset = max(0, len(laps) - limit)
        end = min(offset + limit, len(laps))
        fields = ('total_timer_time', 'total_distance', 'avg_heart_rate', 'max_heart_rate', 'total_ascent')
        page = []
        for lap in laps[offset:end]:
            row = {field:lap[field] for field in fields if number(lap.get(field))}
            if activity['terrain'] == 'reported_flat' or activity['sensor_quality']['altitude'] == 'excluded':
                row.pop('total_ascent', None)
            if lap.get('intensity') in ('active', 'interval', 'rest', 'recovery', 'warmup', 'cooldown'):
                row['intensity'] = lap['intensity']
            page.append(row)
        return dict(splits=page, source=source if laps else 'unavailable', offset=offset,
                    next_offset=end if end < len(laps) or truncated else None,
                    possibly_truncated=truncated)
    analysis = activity.get('intervals')
    if source == 'garmin_splits' and 1 < len(laps) < 200:
        linked = next((k for k, ids in state['matches'].items() if ids == [activity['id']]), None)
        steps = state['sessions'].get(linked, {}).get('steps')
        quality = activity['sensor_quality']
        analysis = intervals(laps, steps, speed=quality['speed'] != 'excluded', hr=quality['hr'] != 'excluded')
    if analysis:
        return dict(intervals=dict(analysis, data_source=source))
    return dict(intervals=None, status='insufficient_laps' if laps else 'unavailable')


def inspect_run(plan, args):
    """Read one view of one activity. Opening the summary never contacts Garmin."""
    state, key = plan.s, args['activity_id']
    run = state['runs'].get(key)
    check(run, "歷史同步清單中找不到此活動")
    check(not run.get('absent_since'), "最近完整同步未找到此活動，請先核對")
    detail = args.get('detail', 'summary')
    check(detail in ('summary','fit','splits','intervals','zones','recovery'), 'Unknown run detail')
    offset, limit = split_range(args, detail)
    if detail == 'summary':
        return dict(activity=brief_run(state, run))
    if detail == 'recovery':
        return dict(activity=dict(id=key, recovery=daily.recovery_for(connect(plan), run['start'][:10], state)))

    api = None
    def client():
        nonlocal api
        if api is None:
            api = connect(plan)
        return api

    if detail == 'zones':
        if sensor_flags(state, run).get('hr') == 'excluded':
            return dict(activity=dict(id=key, hr_zones=dict(status='sensor_excluded')))
        if not state.get('hr_zones') and not run.get('garmin_activity_zones'):
            read_activity_zones(client(), run)
            if not run.get('garmin_activity_zones') and not state.get('garmin_zone_profile', {}).get('settings'):
                state['garmin_zone_profile'] = garmin_profile_zones(client())
            plan.save()
        zones = visible_run(state, run, analyse_intervals=False).get('hr_zones', dict(status='settings_unavailable'))
        if zones['status'] != 'point_data_required':
            return dict(activity=dict(id=key, hr_zones=zones))

    if detail != 'splits' and run.get('fit', {}).get('status') != 'available':
        run['fit'] = fetch_fit(client(), key)
        plan.save()
    activity = visible_run(state, run, analyse_intervals=detail == 'intervals')
    if detail == 'zones':
        return dict(activity=dict(id=key, hr_zones=activity['hr_zones']))
    if detail == 'fit':
        fit = {k:activity['fit'][k] for k in ('status','rpe','feel','points') if k in activity['fit']}
        return dict(activity=dict(id=key, fit=fit))
    return dict(activity=dict(id=key, **lap_detail(state, activity, detail, client, offset, limit)))


def get_hr_zones(plan, args):
    if plan.s.get('hr_zones'):
        return dict(status='available', settings=plan.s['hr_zones'])
    profile = garmin_profile_zones(connect(plan))
    plan.s['garmin_zone_profile'] = profile
    plan.save()
    return profile


def setup_status(plan):
    state = plan.s
    config = state.get('daily')
    saved = (g.AUTH/'garmin_tokens.json').is_file()
    pending = []
    # A legacy process launched outside the registered locations may not identify itself.
    if plan.path.is_file() and state.get('schema_version', 1) == 1:
        pending.append('close_manual_legacy_copies')
    planning_access = platform_policy.planning(plan.path.parent,plan.preferences)
    if planning_access['choice_required']:
        pending.append('choose_planner')
    if plan.preferences.get('confirm_background') or (config and not config.get('enabled')
            and 'background_sync' not in config and not plan.preferences.get('worker_removed')):
        pending.append('confirm_background_sync')
    elif not config and not plan.preferences.get('worker_removed'):
        pending.append('set_daily_sync')
    elif config and (config.get('enabled') or config.get('background_sync')) and not (Path.home()/'Library/LaunchAgents'/(daily.LABEL+'.plist')).is_file():
        pending.append('repair_daily_sync')
    if saved and not state.get('year_history_synced'):
        pending.append('sync_runs')
    if not state['availability'].strip():
        pending.append('availability_for_planning')
    return dict(version=state['version'], python=sys.version.split()[0], session_saved=saved, pending_release=updates.pending_notice(plan), pending=pending,
                update_due=notices.due(plan.path.parent, date.today(), updates.current_version()),
                garmin_optional=True, race_optional=True, briefing_configured=bool(config),
                briefing_enabled=platform_policy.enabled(plan,for_chat=True), planning=planning_access,
                first_history_imported=bool(state.get('year_history_synced')))


def publication_status(plan):
    state = plan.s
    items = []
    for key, session in state['sessions'].items():
        remote = state['registry'].get(key, {})
        queued = key in state['queue']
        pending = remote.get('pending')
        if not queued and not pending and iso(session['date']) < date.today():
            continue
        items.append(dict(session_id=key, date=session['date'], cancelled=session['removed'],
                          queued=queued, last_verified_date=remote.get('date'),
                          suspended=key in state.get('suspended_publications',[]),
                          local_only=key in state.get('local_sessions',{}),
                          needs_review=bool(pending), operation=(pending or {}).get('op')))
    return dict(items=items, auto=state['auto'], watch_receipt='unknown',
                review_required=bool(state.get('publication_paused') or unverified(state)))


def runner_week(plan, args):
    if 'draft' in args:
        check(set(args)<={'draft','inspect_stale'} and args['draft'] in ('plan', 'method'), 'Read one saved draft alone')
        result = plan.saved_draft(args['draft'])
        if result['status'] == 'stale' and args.get('inspect_stale'):
            old = plan.s['draft']
            result.update(prior_key=old.get('key'), review={k:v for k,v in old.items() if k!='key'})
        return result
    if 'reason_for' in args:
        key = args['reason_for']
        check(len(args)==1 and key in plan.s['sessions'], 'Select one known session')
        return dict(version=plan.s['version'],session_id=key,reason=planning.rationale(plan.s,key))
    if 'day' in args:
        check(len(args)==1, 'Select one day alone')
        day = iso(args['day'])
        context = feedback_context(plan.s, date.today())
        return dict(date=str(day), version=plan.s['version'], sessions=plan.schedule(day, 1)[str(day)],
                    **planning.season_context(plan.s), week_plan=planning.weekly(plan.s, day, single=True),
                    limits=plan.s['limits'],runner_context={k:context[k] for k in ('ongoing','recent')})
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    start = iso(args.get('start', str(monday)))
    if args.get('history') is True:
        check(not ('session_id' in args and 'start' in args), 'Choose a week or a session')
        return planning.revision_history(plan.s, start, args.get('session_id'))
    check('session_id' not in args, 'Use history=true for one session')
    week = plan.context(str(start))
    week['race_catalog'] = [{k:v for k,v in race.items() if k not in ('latitude','longitude')}
                            for race in week['race_catalog']]
    context = feedback_context(plan.s,today)
    changes = planning.week_changes(plan.s, str(start), str(start + timedelta(days=6)))
    if changes:
        week['changes'] = changes
    sessions = [row for rows in week['week'].values() for row in rows]
    planning.share_reasons(week, sessions + changes, week['week_plan'])
    guide = references.PLAN_GUIDES[week['planning_mode']] + '\n' + references.GUIDE
    return dict(week, setup=setup_status(plan), runner_context={k:context[k] for k in ('recent','ongoing')},
                hr_zones=plan.s.get('hr_zones') or plan.s.get('garmin_zone_profile', {}).get('settings'),
                guide=guide, evidence=references.EVIDENCE,
                daily=platform_policy.briefing_settings(plan) if plan.s.get('daily') else None)


def publish_plan(plan, result, changes, *, limit=None):
    state = plan.s
    keys = set(changes)
    if keys.intersection(state['queue']) and state['auto'] and not result['local_only']:
        try:
            result['delivery'] = plan.flush(connect(plan), only=keys, limit=limit or len(keys))
        except NotConnected as err:
            for key in keys:
                if key in state['queue'] and not state['registry'].get(key,{}).get('pending'):
                    state['queue'].remove(key)
                    state.setdefault('local_sessions',{})[key] = str(err)
            plan.save()
            result['delivery'] = dict(status=str(err))
        except Exception as err:
            reason = str(err) if isinstance(err, CoachError) else '連線或寫入待核對'
            result['delivery'] = dict(status='pending_review', reason=reason, pending=len(outstanding(state)))
    elif getattr(plan,'detached',False) and not result['local_only'] and keys:
        result['delivery'] = dict(status=plan.detached)
    result['pending'] = len(outstanding(state))
    result['pending_current'] = len(keys.intersection(state['queue']))
    if keys:
        result['watch_receipt']='unknown'
        result['confirmed_count']=len(result.get('delivery',{}).get('published',[]))
    if len(keys)>5:
        dates = [item['date'] for item in changes.values()]
        result.update(start=min(dates),end=max(dates),weeks=len({iso(d).isocalendar()[:2] for d in dates}))
        delivery = result.get('delivery',{})
        if 'published' in delivery:
            delivery['verified_count'] = len(delivery.pop('published'))
    return result


def generate_plan(plan, args, *, request=None):
    if 'progress' in args:
        return season.prepare(plan,args,generate_plan)
    check(args['changes'] or args.get('weeks') or args.get('week_plan') or args.get('season',plan.s['season']) != plan.s['season'], 'No changes to save.')
    prepared = plan.prepare_draft(args, sources=references.decision_sources(plan.s, args))
    changes = prepared['preview']['changes']
    result = plan.commit(prepared['preview'],request=request)
    result['publication_destination'] = 'local_only' if getattr(plan,'detached',False) else prepared['publication_destination']
    if len(changes)<=5:
        result['changes'] = changes
    return publish_plan(plan, result, changes, limit=5)


def accept_plan(plan, args):
    changes = (plan.s.get('draft') or {}).get('changes',{})
    result = plan.adopt(args['draft_key'],args.get('local_only',False))
    return publish_plan(plan,result,changes,limit=5)


def sync_runs(plan, args):
    if args:
        check('start' in args and 'end' in args, '請指定補查起日與迄日')
        start, end = iso(args['start']), iso(args['end'])
        check(start <= end <= date.today(), '請指定有效的歷史日期範圍')
        return plan.resync_range(connect(plan), start, end)
    try:
        return plan.sync_activities(connect(plan))
    except (NotConnected, AuthenticationRequired):
        raise
    except Exception:
        if plan.s['sync'] != 'failed':
            plan.s['sync'] = 'failed'
            plan.save()
        raise


def save_review(plan, args):
    if 'today' in args:
        check(set(args) == {'today'}, 'Save a daily recommendation separately')
        return daily.save_decision(plan, args['today'])
    state = plan.s
    check(args['decision'] in ('maintain', 'short_term', 'season') and args['reason'].strip(), '需要決定與依據')
    check(args['version'] == state['version'], '請讀取最新課表')
    record = dict(at=now(), decision=args['decision'], reason=args['reason'], version=state['version'],
                  last_sync=state['checked'], sources=references.decision_sources(state, args))
    if args.get('observation'):
        record['observation']=observation(state,args['observation'])
    state['analysis'] = record
    state['history'].append(record)
    plan.save()
    return record


def morning_report(plan, args, *, for_chat=False):
    if not for_chat and worker_owner_removed(plan.path.parent):
        return daily.disable_schedule(plan, retiring_worker=True)
    config = plan.s.get('daily') or {}
    if (not for_chat and not platform_policy.enabled(plan,for_chat=False) and config.get('background_sync')
            and (datetime.now().hour,datetime.now().minute)>=(config['hour'],config['minute'])):
        # Refresh the cache without consuming the next visible notification.
        updates.monthly_notice(plan, date.today(), silent=True)
        if not (g.AUTH/'garmin_tokens.json').is_file():
            return dict(status=getattr(plan,'detached',None) or 'not_connected')
    return daily.morning(plan, datetime.now().astimezone(), connect, for_chat=for_chat,
                         resume_after=args.get('resume_after'), weather_rows=getattr(plan,'weather_rows',None))


# These handlers only read the last atomically saved runner.json.
SNAPSHOT_TOOLS = {
    'coach_installations': lambda plan,args: maintenance.report(plan.path.parent),
    'runner_week': runner_week,
    'setup_status': lambda plan,args: setup_status(plan),
    'publication_status': lambda plan,args: publication_status(plan),
    'zone_history': lambda plan,args: dict(history=plan.s.get('zone_history',[])),
    'training_review': lambda plan, args: plan.review(**args),
    'briefing_history': lambda plan, args: daily.history(plan, **args),
}

TOOLS = {
    **SNAPSHOT_TOOLS,
    'today_advice': lambda plan,args: daily.today_advice(plan,datetime.now().astimezone(),connect,seen=args.get('seen_delivery')),
    'confirm_update_notice': updates.confirm_notice,
    'update_preference': updates.confirm_notice,
    'runner_profile': Plan.profile,
    'race_weather': weather.race_weather,
    'runner_feedback': lambda plan, args: plan.record_feedback(args['date'],args['note'],args.get('scope'),args.get('until'),args.get('resolves')),
    'plan_preview': lambda plan, args: plan.draft(args, sources=references.decision_sources(plan.s, args)),
    'plan_generate': generate_plan,
    'plan_accept': accept_plan,
    'publish_pending': lambda plan, args: plan.flush(connect(plan), review_only=args.get('review_only', False)),
    'publishing_preference': lambda plan, args: plan.set_publishing(args['enabled'],args.get('reviewed',False)),
    'record_skipped_session': lambda plan, args: plan.set_skipped(args['session_id'], args['skipped']),
    'match_runs': lambda plan, args: plan.match(args['session_id'], args['activity_ids'], args.get('replace', False), args.get('cross_date_confirmed',False)),
    'sync_runs': sync_runs,
    'run_details': inspect_run,
    'get_hr_zones': get_hr_zones,
    'set_hr_zones': Plan.set_hr_zones,
    'sensor_quality': lambda plan, args: plan.set_sensor_quality(args['sensor'],args['status'],args.get('activity_id')),
    'activity_terrain': lambda plan, args: plan.set_terrain(args['activity_id'], args['terrain']),
    'save_review': save_review,
    'choose_training_file': references.choose_training_file,
    'read_training_section': references.read_training_section,
    'method_preview': references.method_preview,
    'method_accept': references.method_accept,
    'search_research': references.search_research,
    'read_research_section': references.read_research_section,
    'coach_settings': support.manage,
    'runner_data': runner_data.manage,
    'set_daily_sync': daily.set_schedule,
    'uninstall_daily': daily.uninstall_script_schedule,
    'daily_tick': morning_report,
    'morning_briefing': lambda plan, args: morning_report(plan, args, for_chat=True),
    'confirm_briefing_delivery': lambda plan, args: daily.confirm_delivery(
        plan, args['date'], args['delivery_id'], args['evidence']),
}


def resolve_handler(path, operation, args):
    handler = TOOLS.get(operation)
    check(handler is not None, '未知操作')
    platform_policy.authorize(path.parent, operation, args)
    return handler


def dispatch(plan, operation, args, *, path=None):
    path = plan.path if plan is not None else path
    handler = resolve_handler(path, operation, args)
    if operation == 'coach_settings' and args.get('action') == 'planner':
        result = platform_policy.choose(path.parent, args)
        if plan is not None:
            plan.preferences = workspace.prefs(path)
        return result
    return handler(plan, args)


def prefetch_weather(plan, current):
    """Keep external weather I/O outside the Garmin lock and bound all races together."""
    state=plan.s
    config=state.get('daily') or {}
    if not plan.preferences.get('race_weather',True) or not (config.get('enabled') or config.get('background_sync')):
        return []
    if (current.hour,current.minute)<(config['hour'],config['minute']):
        return []
    if not any('timezone' in race and 'start_time' in race for race in planning.races(state)):
        return []
    if platform_policy.handled(state,str(current.date())):
        return []
    def read():
        proc=subprocess.run([sys.executable,'-IB',str(Path(__file__).resolve()),'internal_weather'],
                            input='{}',text=True,capture_output=True,timeout=10,check=True)
        result=json.loads(proc.stdout)
        return result if isinstance(result,list) else None
    rows=weather.attempt(read)
    return rows if rows is not None else weather.attempt(lambda:weather.recent_briefing(plan,current))


def main(operation, args):
    path = g.ROOT.parent / 'personal' / 'runner.json'
    if operation == 'daily_tick' and Path(__file__).resolve().parent.parent.name == 'daily-worker':
        os.environ['MEW_DAILY_WORKER'] = '1'
    if operation == 'daily_tick' and os.environ.get('MEW_DAILY_WORKER') == '1':
        maintenance.launched(Path(__file__).parent,'worker',updates.current_version())
    if operation == 'coach_settings' and args.get('action') == 'feedback':
        return dispatch(None, operation, args, path=path)
    ticket = platform_policy.request(path.parent, operation, args)
    notification = ticket[0]
    if notification and operation == 'coach_settings' and args.get('action','show') == 'show':
        role = platform_policy.role(path.parent)
        if role.get('required_updates'):
            return dict(status='update_required', planning=role, feedback=support.FEEDBACK_MENU, next='update_restart_or_uninstall_unused')
    view = (operation in (*SNAPSHOT_TOOLS,'backup_status')
            or operation=='plan_generate' and args.get('progress',{}).get('action')=='status'
            or operation=='coach_settings' and args.get('action','show') in ('show','reports')
            or operation=='runner_data' and args.get('action')=='view')
    if operation not in ('coach_installations','check_coach_update','apply_coach_update'):
        workspace.access(path.parent,write=not view)
    if operation=='internal_weather':
        workspace.require_transition(path.parent)
        return weather.briefing(Plan(path),datetime.now().astimezone())
    if operation == 'check_coach_update':
        if not args.get('automatic'):
            return notices.manual(path.parent, updates.latest, updates.current_version())
        notice = notices.lookup(path.parent,date.today(),updates.latest,updates.current_version())
        return dict(status='notice', release=notice) if notice else dict(status='quiet')
    if operation == 'apply_coach_update':
        os.environ['MEW_REQUEST_REVISION'] = str(ticket[-1])
        try:
            return updates.apply(args['version'], hosts=args.get('hosts'))
        finally:
            os.environ.pop('MEW_REQUEST_REVISION', None)
    if operation == 'coach_installations':
        return maintenance.report(path.parent)
    if operation == 'backup_status':
        status = storage.status(path)
        privacy = workspace.privacy_status(path.parent)
        if privacy['review_required']:
            status['privacy'] = privacy
        return status
    if view:
        try:
            plan = Plan(path)
        except (CoachError, ValueError, OSError):
            if operation != 'coach_settings' or args.get('action', 'show') != 'show':
                raise
            access = platform_policy.role(path.parent)
            return dict(planning=access, status='recovery_required',
                        next='coach_status backups' if access['can_plan'] else 'choose_primary')
        return dispatch(plan, operation, args)
    check(operation in TOOLS or operation in ('restore_backup', 'confirm_update_notice', 'update_preference'), '未知操作')
    if notification and operation != 'coach_settings':
        workspace.require_transition(path.parent)
        if operation == 'morning_briefing':
            daily.await_preparation(path, Plan, time.sleep)
    morning=not notification and operation in ('daily_tick','morning_briefing')
    if morning:
        workspace.require_transition(path.parent)
        snapshot=Plan(path)
        now = datetime.now().astimezone()
        skip = False
        if operation == 'morning_briefing':
            view = platform_policy.briefing_settings(snapshot)
            skip = not view['enabled'] or (now.hour,now.minute) < (view['hour'],view['minute'])
        reports = [] if skip else prefetch_weather(snapshot,now)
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
        maintenance.require_writable(path.parent)
        # A switch may have completed while this process was waiting for the operation lock.
        platform_policy.recheck(path.parent, operation, args, ticket)
        if notification and operation != 'coach_settings':
            workspace.require_transition(path.parent)
        if operation in ('confirm_update_notice', 'update_preference'):
            return updates.confirm_notice(Plan(path), args)
        if operation == 'restore_backup':
            workspace.access(path.parent,write=True)
            workspace.require_transition(path.parent)
            restored=storage.restore(path,args)
            workspace.activate(path)
            return restored
        handler = TOOLS[operation]
        if operation == 'coach_settings' and args.get('action') == 'planner':
            return dispatch(None, operation, args, path=path)
        if operation == 'run_details':
            workspace.require_transition(path.parent)
        elif not notification and (operation not in ('plan_preview','method_preview','uninstall_daily') or args.get('save_draft')):
            workspace.activate(path)
        plan=Plan(path)
        plan.activate_on_save = operation == 'run_details'
        if not notification and not (g.AUTH/'garmin_tokens.json').is_file():
            plan.detached = 'disconnected' if g.state().get('status')=='disconnected' else 'not_connected'
        if morning:
            plan.weather_rows=reports if planning.races(plan.s)==planning.races(snapshot.s) else None
        return handler(plan, args)


if __name__ == '__main__':
    os.umask(0o077)
    os.environ.pop('GARMINTOKENS', None)
    try:
        operation = sys.argv[1]
        args = {} if operation == 'daily_tick' else json.load(sys.stdin)
        result = main(operation, args)
        if (isinstance(result, dict) and operation not in ('daily_tick','internal_weather','coach_installations')
                and not (operation == 'coach_settings' and args.get('action') in ('planner', 'feedback'))):
            try:
                root = g.ROOT.parent / 'personal'
                changed = platform_policy.role(root)['can_plan'] and workspace.notice(root, updates.current_version())
                if changed:
                    result['platform_updates'] = changed
            except (ValueError, OSError, CoachError):
                pass
    except AuthenticationRequired:
        result = dict(status='authentication_required',message='Reconnect Garmin to resume synchronization.')
    except CoachError as error:
        result = dict(status='blocked', message=str(error))
    except PermissionError:
        result = dict(status='error', message='Coach Mew cannot access local storage. Check app or workspace permissions.')
    except (ValueError, KeyError, TypeError):
        result = dict(status='error', message='輸入、文件或遠端回應格式不符，請檢查後重試。')
    except (OSError, subprocess.SubprocessError):
        result = dict(status='error', message='操作未完成，請確認連線與權限。遠端寫入需先核對。')
    except Exception:
        result = dict(status='error', message='操作未完成，請先核對資料及遠端狀態。')
        if not (operation == 'coach_settings' and isinstance(args, dict) and args.get('action') == 'feedback'):
            code = support.unexpected(g.ROOT.parent/'personal'/'runner.json', operation)
            if code:
                result.update(invite_local_report=True, diagnostic_code=code)
    print(json.dumps(result, ensure_ascii=False))
