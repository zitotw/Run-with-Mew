"""Atomic local snapshots. Never replay a possibly stale publication journal."""
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from publish import check, CoachError


def decode(data):
    state = json.loads(data)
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


def load(path):
    try:
        return decode(path.read_bytes())
    except ValueError as error:
        raise CoachError('Runner file damaged. Writes paused. Use backup_status before restore_backup.') from error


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


def save(path, state):
    payload = json.dumps(state, ensure_ascii=False, allow_nan=False).encode()
    decode(payload)
    if path.is_file():
        previous = path.read_bytes()
        decode(previous)
        if payload == previous:
            return
        # Keep independent copies so even an in-place corruption is recoverable.
        for index in (3, 2):
            prior = backup(path, index - 1)
            if prior.is_file():
                os.replace(prior, backup(path, index))
        replace(backup(path, 1), previous)
    replace(path, payload)


def backup(path, index):
    check(type(index) is int and 1 <= index <= 3, 'Choose a backup from 1 to 3.')
    return path.with_name(f'runner.backup-{index}.json')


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
    return dict(backups=entries)


def restore(path, args):
    check(args.get('confirmed') is True, 'Explicit runner approval required.')
    if path.exists():
        try:
            decode(path.read_bytes())
        except ValueError:
            pass
        else:
            raise CoachError('Current plan is readable. Refusing to replace it.')
    state = load(backup(path, args['index']))
    # Restored plans cannot silently reissue old or uncertain network writes.
    state.update(auto=False, queue=[], draft=None, version=state['version'] + 1)
    state.pop('skipped_pending', None)
    if path.exists():
        replace(path.with_suffix('.damaged'), path.read_bytes())
    replace(path, json.dumps(state, ensure_ascii=False, allow_nan=False).encode())
    return dict(status='restored', publishing_enabled=False, review_garmin_calendar=True,
                version=state['version'])
