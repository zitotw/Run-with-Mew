"""Atomic local snapshots. Never replay a possibly stale publication journal."""
import hashlib
import json
import re
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from publish import check, CoachError


def _unpack(data):
    """Validate the wire format before any read, rotation or replacement."""
    state = json.loads(data)
    if not isinstance(state,dict) or type(state.get('schema_version',1)) is not int or state.get('schema_version',1) not in (1,2):
        raise ValueError('Unsupported state format')
    if state.get('schema_version') == 2:
        if 'auto' in state or 'publication' not in state:
            raise ValueError('Invalid publication settings')
        state['auto'] = state.pop('publication')
    valid = {'sessions':dict, 'runs':dict, 'registry':dict, 'matches':dict, 'queue':list,
             'version':int, 'history':list, 'feedback':list, 'races':list, 'auto':bool}
    if not isinstance(state, dict) or any(type(state.get(k)) is not t for k,t in valid.items()):
        raise ValueError('Invalid runner state')
    if not {'availability','goal','limits','baseline','account','sync','season','method','checked'} <= state.keys():
        raise ValueError('Incomplete runner state')
    if not all(isinstance(s,dict) and {'id','steps','date','name','removed'} <= s.keys()
               for s in state['sessions'].values()):
        raise ValueError('Invalid session')
    return state


def decode(data):
    from workspace_state import clean
    return clean(_unpack(data))


def encode(state):
    from workspace_state import clean
    data = clean(state)
    if data.get('schema_version') == 2:
        data['publication'] = data.pop('auto')
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
    _unpack(payload)
    return payload


def load(path):
    try:
        return decode(path.read_bytes())
    except ValueError as error:
        raise CoachError('Runner file damaged. Writes paused. Use coach_status (backups) before restore_backup.') from error


def replace(path, data):
    temp = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            temp = Path(handle.name)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        if temp:
            temp.unlink(missing_ok=True)


# Derived views and import receipts belong in the current state, but shouldn't
# evict training restore points. Unknown fields and publication journals count.
VOLATILE = frozenset({
    'review_cursor', 'sync', 'checked', 'query_window', 'query_attempt', 'range_query', 'history_window',
    'morning_run', 'advice_run', 'daily_review', 'briefing_delivery', 'platform_deliveries',
    'chat_briefing_dates', 'briefings', 'original_briefings',
})


def training_changed(previous, state):
    if any(key not in VOLATILE and key != 'runs' and previous.get(key) != state.get(key)
           for key in previous.keys() | state.keys()):
        return True
    runs, prior = state['runs'], previous['runs']
    if runs.keys() != prior.keys():
        return True
    for key, run in runs.items():
        old = prior[key]
        if old == run:
            continue
        if not isinstance(old, dict) or not isinstance(run, dict):
            return True
        if (old | {'observed_at': None}) != (run | {'observed_at': None}):
            return True
    return False


def save(path, state):
    payload = encode(state)
    if path.is_file():
        previous = path.read_bytes()
        if payload == previous:
            return
        prior_state = _unpack(previous)
        if prior_state.get('schema_version') == 2 and state.get('schema_version') != 2:
            raise CoachError('Update required before writing this data format.')
        from workspace_state import clean, quarantine
        safe = clean(prior_state)
        if safe != prior_state:
            quarantine(path, previous)
            previous = encode(safe)
        if training_changed(safe, state):
            rotate(path, previous)
    replace(path, payload)


def backup(path, index):
    check(type(index) is int and 1 <= index <= 3, 'Choose a backup from 1 to 3.')
    return path.with_name(f'runner.backup-{index}.json')


def rotate(path, previous):
    """Validate before moving. Keep the two newest readable copies even with a gap."""
    from workspace_state import isolate_backup
    slots = [backup(path, i) for i in (1, 2, 3)]
    valid = []
    for file in slots:
        check(not file.is_symlink(), 'Linked backup')
        if not file.exists():
            continue
        raw = file.read_bytes()
        try:
            _unpack(raw)
        except ValueError:
            isolate_backup(file, raw)
        else:
            valid.append(file)
    for source, dest in reversed(list(zip(valid, slots[1:]))):
        if source != dest:
            os.replace(source, dest)
    replace(slots[0], previous)


def manual_files(path):
    return (path.parent / 'manual').glob('*.json')


def archives(path):
    for name in ("runner.json", "runner.snapshot"):
        yield from path.parent.glob("backups/*/" + name)


def archive_file(folder):
    protected = folder / "runner.snapshot"
    return protected if protected.exists() else folder / "runner.json"


def protect_archives(path):
    """Keep the verified bytes and backup ID, hide the old restore entry point from v0.9.22."""
    for file in path.parent.glob("backups/*/runner.json"):
        folder = file.parent
        if not re.fullmatch("[a-f0-9]{32}", folder.name):
            continue
        target = folder / "runner.snapshot"
        check(not any(p.is_symlink() for p in (file, folder, folder.parent, target)), "Linked backup")
        check(not target.exists(), "Conflicting upgrade backups")
        file.rename(target)


def backups_exist(path):
    return (any(backup(path, i).exists() for i in (1, 2, 3))
            or any(manual_files(path)) or any(archives(path)))


def upgrade_backup(path, key):
    check(isinstance(key,str) and re.fullmatch('[a-f0-9]{32}',key),'Invalid upgrade backup identifier')
    folder=path.parent/'backups'/key
    check(not folder.is_symlink() and not folder.parent.is_symlink(),'Linked backup')
    details=json.loads((folder/'snapshot.json').read_bytes())
    check(isinstance(details,dict) and details.get('backup')==key,'Unrecognized backup')
    source = archive_file(folder)
    check(not source.is_symlink(), 'Linked backup')
    raw=source.read_bytes()
    check(hashlib.sha256(raw).hexdigest()==details.get('runner'),'Backup does not match the upgrade snapshot')
    return decode(raw),details


def status(path):
    entries = []
    for i in range(1, 4):
        file = backup(path, i)
        if file.is_file():
            try:
                state = load(file)
                entries.append(dict(index=i, version=state['version'], checked=state.get('checked'),
                                    runs=len(state['runs']), sessions=len(state['sessions'])))
            except CoachError:
                continue
    result=dict(backups=entries)
    from runner_data import manual
    for entry in manual_files(path):
        try:
            state=manual(path,entry.stem)
            result.setdefault('manual',[]).append(dict(backup=entry.stem,version=state['version'],
                                                       sessions=len(state['sessions']),runs=len(state['runs'])))
        except (ValueError,OSError,TypeError):
            result['invalid_backups']=result.get('invalid_backups',0)+1
    upgrades=[]
    for saved in archives(path):
        try:
            state,info=upgrade_backup(path,saved.parent.name)
            upgrades.append(dict(upgrade_id=saved.parent.name,version=state['version'],
                                 runs=len(state['runs']),sessions=len(state['sessions']),
                                 at=info.get('at',''),status=info.get('status','unknown')))
        except (OSError,ValueError,TypeError):
            continue
    if upgrades:
        result['upgrades']=sorted(upgrades,key=lambda row:row['at'],reverse=True)
    return result


def restore(path, args):
    check(args.get('confirmed') is True, 'Explicit runner approval required.')
    if path.exists():
        try:
            decode(path.read_bytes())
        except ValueError:
            pass
        else:
            raise CoachError('Current plan is readable. Refusing to replace it.')
    check(sum(k in args for k in ('index','upgrade_id','backup'))==1,'Select one backup')
    if 'backup' in args:
        from runner_data import manual
        state=manual(path,args['backup'])
    elif 'upgrade_id' in args:
        state,_=upgrade_backup(path,args['upgrade_id'])
    else:
        state=load(backup(path,args['index']))
        state.update(queue=[],draft=None)
        state.pop('skipped_pending',None)
    # No restore can silently reissue old or uncertain network writes.
    from workspace_state import prefs, update_prefs
    settings = prefs(path)
    update_prefs(path, publishing=settings.get('publishing', state['auto']))
    state.pop('suspended_publications',None)
    state.pop('continuations',None)
    state.update(auto=False,publication_paused=True,version=state['version']+1)
    if (path.parent/'format.json').is_file():
        state['schema_version'] = 2
    if 'daily' in settings:
        state.pop('daily',None)
    if path.exists():
        damaged = path.with_suffix('.damaged')
        if damaged.exists():
            from workspace_state import quarantine
            quarantine(path,damaged.read_bytes())
        replace(damaged, path.read_bytes())
    replace(path, encode(state))
    return dict(status='restored', publishing_enabled=False, review_garmin_calendar=True,
                version=state['version'])
