"""Developer-only Garmin workout checks. Run from a source checkout on an authorized Mac."""
import argparse
from datetime import date, timedelta
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
import runner
from publish import CoachError, calendar, check, iso, reconcile, send, verify_current

# Preserve the two original ledger keys so an existing test never has to be recreated.
KEYS = {'watch': 'watch-test-v0920', 'library': 'device-acceptance'}


def confirm(message):
    script = '''on run argv
        display dialog (item 1 of argv) with title "Coach Mew · Garmin Connect" buttons {"Cancel", "Confirm"} default button 1 cancel button 1
    end run'''
    reply = subprocess.run(['/usr/bin/osascript', '-e', script, message], timeout=60, capture_output=True)
    check(reply.returncode == 0, 'Cancelled. No Garmin change requested.')


def trial(plan, api, occupied, action, *, target=None, when=None, minutes=None):
    """Use the shared ownership checks, journal and calendar reconciliation for both formats."""
    check(action in ('watch', 'library', 'schedule', 'cancel'), 'Unknown operation')
    if action != 'cancel':
        target = 'watch' if action == 'watch' else 'library'
    check(target in KEYS, 'Select a test to cancel')
    key = KEYS[target]
    registry = plan.s['registry']
    entry = registry.get(key, {})
    check(key not in plan.s['sessions'], 'Conflicting training session. Review the ledger.')
    if entry.get('pending'):
        reconcile(api, entry, plan.save)
    current = entry.get('date')
    if action == 'cancel':
        if not current:
            return dict(status='no_schedule')
        verify_current(api, entry)
        confirm(f'Cancel the {target} test schedule on {current}?')
        return send(api, registry, key, '', [], None, plan.save, cancel=True)

    if action == 'watch':
        if current:
            verify_current(api, entry)
            return dict(status='already_scheduled', scheduled_date=current, watch_receipt='unknown')
        days = (str(date.today() + timedelta(days=i)) for i in range(1, 15))
        when = next((d for d in days if d not in occupied and not calendar(api, d)), None)
        check(when, 'No free test date')
        name, steps = 'Coach Mew Test', [('run', 5)]
    else:
        if action == 'library':
            check(not current and when is None, 'Already scheduled. Cancel or reschedule explicitly.')
        else:
            check(entry.get('wid') and when, 'Create the library workout first and specify a date.')
        if minutes is None:
            minutes = plan.s.get('test_duration', 10)
        check(type(minutes) is int and 1 <= minutes <= 60, 'Main block must be 1–60 minutes')
        name, steps = '馬拉松教練測試', [('warmup', 5), ('run', minutes), ('cooldown', 5)]

    if when:
        check(iso(when) >= date.today() and when not in occupied, 'Unavailable test date')
        check(when == current or not calendar(api, when), 'Garmin date occupied')
    duration = sum(length for _, length in steps)
    confirm(f'{name} · {duration} min · {current or "library"} → {when or "library"}?')
    if action == 'watch' and not entry:
        registry[key] = dict(marker='Coach Mew Test ' + uuid4().hex)
        plan.save()
    parts = [dict(kind=kind, unit='seconds', value=length * 60) for kind, length in steps]
    result = send(api, registry, key, name, parts, when, plan.save)
    if target == 'library':
        plan.s.update(device_test=result, test_duration=minutes)
        plan.save()
    return result


def execute(action, *, target=None, **options):
    root = runner.g.ROOT.parent
    runner.g.ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = runner.g.acquire()
    check(lock is not None, 'Garmin is busy')
    with lock:
        runner.maintenance.require_writable(root / 'personal')
        personal = runner.Plan(root / 'personal/runner.json')
        occupied = {s['date'] for s in personal.s['sessions'].values() if not s['removed']}
        kind = target if action == 'cancel' else 'watch' if action == 'watch' else 'library'
        key = KEYS[kind]
        # Only previously registered tests use the old ledger. Keep new tests out of training data.
        path = root / 'developer/runner.json'
        developer = runner.Plan(path)
        legacy = key in personal.s['registry']
        check(not (legacy and key in developer.s['registry']), 'Two ledgers contain this test. Review before continuing.')
        plan = personal if legacy else developer
        if action == 'cancel' and key not in plan.s['registry']:
            return dict(status='no_schedule')
        if personal.s['account']:
            check(plan.s['account'] in (None, personal.s['account']), 'Account mismatch')
            plan.s['account'] = personal.s['account']
        api = runner.connect(plan)
        return trial(plan, api, occupied, action, target=target, **options)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    commands.add_parser('watch', help='Schedule one 5-minute workout on a free date.')
    for action in ('library', 'schedule'):
        command = commands.add_parser(action)
        if action == 'schedule':
            command.add_argument('when', type=lambda value: str(iso(value)), metavar='YYYY-MM-DD')
        command.add_argument('--minutes', type=int, choices=range(1, 61), metavar='1-60')
    commands.add_parser('cancel').add_argument('target', choices=tuple(KEYS))
    args = parser.parse_args()
    os.umask(0o077)
    os.environ.pop('GARMINTOKENS', None)
    try:
        result = execute(**vars(args))
    except CoachError as error:
        parser.exit(1, str(error) + '\n')
    except Exception:
        parser.exit(1, 'Unable to verify the result. Review Garmin Connect before retrying.\n')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
