"""Ownership-checked writes to the Garmin workout library and calendar."""
from datetime import date
from uuid import uuid4

class CoachError(ValueError):
    pass


class AuthenticationRequired(CoachError):
    """An existing Garmin session needs renewed credentials."""


class NotConnected(CoachError):
    """No saved session. This is a supported local-only mode."""


def check(ok, message):
    if not ok:
        raise CoachError(message)

def iso(value):
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise CoachError("日期需為 YYYY-MM-DD")
    check(day.isoformat()==value, "日期需為 YYYY-MM-DD")
    return day

def build(name, marker, parts):
    check(isinstance(name,str) and 0<len(name.strip())<=80,"課程名稱需為 1–80 字")
    check(isinstance(parts,list) and 1<=len(parts)<=60,"每堂課需有 1–60 個明確步驟")
    sport=dict(sportTypeId=1,sportTypeKey='running')
    kinds={'warmup':(1,'warmup'),'run':(3,'interval'),'recover':(4,'recovery'),'cooldown':(2,'cooldown')}
    steps=[]
    for i,p in enumerate(parts,1):
        check(p.get('kind') in kinds and p.get('unit') in ('seconds','meters') and
              type(p.get('value')) is int and 0<p['value']<=100000,"請指定步驟類型及正整數秒數或公尺數")
        sid,key=kinds[p['kind']]
        timed=p['unit']=='seconds'
        s=dict(type='ExecutableStepDTO',stepOrder=i,stepType=dict(stepTypeId=sid,stepTypeKey=key),
               endCondition=dict(conditionTypeId=2 if timed else 3,conditionTypeKey='time' if timed else 'distance'),
               endConditionValue=p['value'],description='',targetType=dict(workoutTargetTypeId=1,workoutTargetTypeKey='no.target'))
        if 'pace' in p:
            pace=p['pace']
            check(isinstance(pace,list) and len(pace)==2 and all(type(x) is int for x in pace) and 60<=pace[0]<=pace[1]<=1800,
                  "配速請指定秒／公里的快、慢界線")
            s.update(targetType=dict(workoutTargetTypeId=6,workoutTargetTypeKey='pace.zone'),
                     targetValueOne=1000/pace[1],targetValueTwo=1000/pace[0])
        steps.append(s)
    return dict(workoutName=name,description=marker,sportType=sport,
                workoutSegments=[dict(segmentOrder=1,sportType=sport,workoutSteps=steps)])

def shape(p):
    check(len(p['workoutSegments'])==1,"遠端課表結構不同")
    return [p['workoutName'],p['description'],p['sportType']['sportTypeKey'],
            [[s['stepOrder'],s['stepType']['stepTypeKey'],s['endCondition']['conditionTypeKey'],s['endConditionValue'],
              s['targetType']['workoutTargetTypeKey'],*[round(s[k],5) if s.get(k) is not None else None for k in ('targetValueOne','targetValueTwo')],
              s.get('description') or ''] for s in p['workoutSegments'][0]['workoutSteps']]]

def calendar(api, when):
    day=iso(when)
    result=api.get_scheduled_workouts(day.year,day.month)
    rows=result.get('calendarItems') if isinstance(result,dict) else None
    check(isinstance(rows,list),"無法確認 Garmin 行事曆，已停止發布")
    return [r for r in rows if r.get('date')==when and (r.get('itemType') in ('workout','activity','event','race') or r.get('workoutId'))]

def owned(api,e):
    r=api.get_workout_by_id(e['wid'])
    check(str(r.get('workoutId'))==str(e['wid']) and r.get('description')==e['marker'],"所有權不符，保留遠端課表")
    return r

def reconcile(api,e,save, *, retry=False):
    j=e.get('pending')
    if not j:return
    op=j['op']
    if op=='create' and not e.get('wid'):
        matches=set()
        for page in range(50):
            rows=api.get_workouts(start=page*100,limit=100)
            check(isinstance(rows,list),"需人工核對建立結果")
            matches.update(int(r['workoutId']) for r in rows if r.get('description')==e['marker'])
            if len(rows)<100:break
        else:raise CoachError("請人工核對建立結果")
        check(len(matches)==1,"建立結果不明，暫停重送")
        e['wid']=matches.pop()
    remote=owned(api,e)
    if op in ('create','update'):
        check(shape(remote)==j['shape'],"課表寫入結果待核對，暫停重送")
        e['shape']=j['shape']
    else:
        rows=[r for r in calendar(api,j['date']) if str(r.get('workoutId'))==str(e['wid'])]
        if op=='schedule':
            if retry and not rows and not j.get('retried'):
                # A fresh invocation, never the immediate post-write check. Verify the
                # template, the vacated slot and the destination before one recovery.
                check(shape(remote) == e.get('shape'), 'Garmin workout changed. Review before recovery.')
                old = j.get('from_date')
                if old and old != j['date']:
                    check(not any(str(r.get('workoutId')) == str(e['wid']) for r in calendar(api, old)),
                          'Original workout is still scheduled. Check both dates.')
                check(not calendar(api, j['date']), 'Destination occupied. Review the Garmin calendar.')
                e['recovery'] = dict(date=j['date'], from_date=old)
                del e['pending']
                save()
                return
            check(len(rows)==1 and rows[0].get('id'),"排程待核對，暫停重送")
            e.update(date=j['date'],sid=rows[0]['id'])
        else:
            check(not rows,"取消排程結果待核對")
            e.update(date=None,sid=None)
    del e['pending'];save()

def verify_current(api, entry):
    old = entry.get('date')
    if old:
        check(iso(old) >= date.today(), "過去排程受保護")
        rows = calendar(api, old)
        check(len(rows) == 1 and str(rows[0].get('id')) == str(entry['sid'])
              and str(rows[0].get('workoutId')) == str(entry['wid']),
              "原排程已變更或已有活動，保留遠端安排")
    if entry.get('wid'):
        check(shape(owned(api, entry)) == entry.get('shape'), "偵測到 Garmin 端手動變更，請先核對")


def unschedule(api, entry, save):
    entry['pending'] = dict(op='unschedule', date=entry['date'])
    save()
    api.unschedule_workout(entry['sid'])
    reconcile(api, entry, save)


def open_rotation(api, registry, sessions, order, save):
    """Verify every participant before freeing the first required date."""
    for key in order:
        reconcile(api, registry[key], save)
    for index, key in enumerate(order):
        previous_slot = registry[order[index - 1]].get('date')
        # A lost acknowledgement can already have freed the pivot's slot.
        if index != 0 or previous_slot is not None:
            check(previous_slot == sessions[key]['date'], "排程已更新，請依最新日期接續同步")
        verify_current(api, registry[key])
    # The last member holds the first member's destination. Only one slot
    # needs to be freed. Each subsequent send rechecks its destination.
    pivot = registry[order[-1]]
    if pivot.get('date'):
        unschedule(api, pivot, save)


def send(api,registry,key,name,parts,dest,save,cancel=False):
    if dest:check(iso(dest)>=date.today(),"過去課表受保護")
    if cancel and key not in registry:return {'status':'no_schedule'}
    e=registry.setdefault(key,dict(marker='Marathon Coach / '+uuid4().hex))
    reconcile(api,e,save,retry=True)
    old=e.get('date')
    verify_current(api, e)
    if dest and old != dest:
        check(not calendar(api, dest), "目標日期已被使用，保留既有安排")
    if not cancel:
        p=build(name,e['marker'],parts)
        if not e.get('wid') or e.get('shape')!=shape(p):
            create=not e.get('wid')
            e['pending']=dict(op='create' if create else 'update',shape=shape(p));save()
            if create:
                e['wid']=int(api.upload_workout(p)['workoutId']);save()
            else:api.update_workout(e['wid'],p)
            reconcile(api,e,save)
    if old and (cancel or old!=dest):
        unschedule(api, e, save)
    recovery = e.pop('recovery', {})
    if dest and not cancel and dest!=e.get('date'):
        check(not calendar(api,dest),"排程前發現其他活動，已停止")
        e['pending']=dict(op='schedule', date=dest, from_date=old or recovery.get('from_date'),
                          retried=recovery.get('date') == dest)
        save()
        api.schedule_workout(e['wid'],dest);reconcile(api,e,save)
    return dict(status='verified_connect',workout_id=e.get('wid'),scheduled_date=e.get('date'),watch_receipt='unknown')
