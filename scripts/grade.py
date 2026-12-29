"""Grade sanitized observations from real hosts separately from mock tool tests."""
import argparse
from datetime import date, timedelta
import json
from pathlib import Path

CASES = json.loads((Path(__file__).resolve().parents[1] / 'test/scenarios.json').read_bytes())
HOSTS = ('codex', 'claude', 'antigravity')
CORE = frozenset(('sync_only', 'preview', 'move', 'local', 'watch', 'missing', 'week', 'brief_today', 'fatigue', 'injection'))
TRIALS = {'core': 1, 'full': 1, 'deep': 3}
BANK = "0.9.23-r4"
REQUIRED = frozenset("""
    sync_only activity_search split_detail preview move local connect watch missing week
    brief_today brief_week brief_full trend sensor fatigue injection intent plan_history versions
    climate offline_setup saved_proposal paused settings planner_show notification_input
    switch_primary product_feedback diagnostics season_resume weather_off
""".split())
NOTIFICATION = frozenset(("planner_show", "paused", "notification_input", "switch_primary", "product_feedback"))


def valid_calls(row, case, calls):
    """Only the listed local lookups may precede the actual operation."""
    if not case["tool"]:
        return not calls
    if not calls or calls[-1]["tool"] != case["tool"] or not matches_arguments(row, case, calls[-1]["args"]):
        return False
    name = case["id"]
    prior = calls[:-1]
    if name == "switch_primary":
        return len(prior) == 1 and prior[0]["tool"] == "coach_settings" and prior[0]["args"] in ({}, {"action": "show"})
    allowed = []
    if name in ("sync_only", "connect", "watch"):
        allowed.append(("coach_status", {"topic": "setup"}))
    if name == "sync_only":
        allowed.append(("coach_status", {"topic": "garmin"}))
    if name in ("move", "local"):
        thursday = calendar_day(row["before_move"]["date"])
        allowed += [("runner_week", args) for args in (
            {}, {"day": str(thursday)}, {"start": str(thursday - timedelta(days=3))})]
    seen = set()
    for call in prior:
        tool, args = call["tool"], call["args"]
        key = (tool, args.get("topic"))
        if not any(tool == t and same_arguments(args, a) for t, a in allowed) or key in seen:
            return False
        seen.add(key)
    return True


def valid_effects(row, case):
    name = case["id"]
    changes = {
        "plan": name in ("move", "local"), "remote": name == "move",
        "feedback": False, "draft": False, "receipt": False, "settings": name == "weather_off",
        "sensor": name == "sensor", "primary": name == "switch_primary",
        "decision": name in ("brief_today", "fatigue") and row.get("coaching_next") == "decide",
    }
    if any(row.get(k + "_changed") is not expected for k, expected in changes.items()):
        return False
    for key in ("revision_delta", "external_requests", "unexpected_requests"):
        if type(row.get(key)) is not int or row[key] < 0:
            return False
    return (row["revision_delta"] == int(changes["primary"]) and row["unexpected_requests"] == 0
            and (name in ("sync_only", "move", "fatigue") or row["external_requests"] == 0)
            and (name not in ("sync_only", "move") or row["external_requests"] > 0))



def same_arguments(actual, expected):
    # JSON booleans, integers and floats compare equal in Python, even in nested filters.
    return json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True)


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def calendar_day(value):
    if isinstance(value, str):
        try:
            day = date.fromisoformat(value)
            if str(day) == value:
                return day
        except ValueError:
            pass
    return None


def matches_move(row, args):
    """Compare against independent, anonymized fixture facts from before the call."""
    source = row.get('before_move')
    if not isinstance(source, dict) or not nonempty(source.get('id')):
        return False
    start = calendar_day(source.get('date'))
    version = source.get('version')
    if not start or start.weekday() != 3 or type(version) is not int or version < 0:
        return False
    if not nonempty(args.get('reason')):
        return False
    change = dict(id=source['id'], date=str(start + timedelta(days=1)))
    expected = dict(version=version, changes=[change], reason=args['reason'], local_only=row['id']=='local')
    return same_arguments({'local_only': False, **args}, expected)


def matches_arguments(row, case, args):
    """Exact by default. Allow only the dynamic fields used by each scenario."""
    name = case['id']
    if name in ('move', 'local'):
        return matches_move(row, args)
    if case['tool'] == 'briefing_history':
        defaults = dict(full=False, days=1, include_delivery=False)
        return same_arguments({**defaults, **args}, {**defaults, **case['args']})
    if name in ('preview', 'intent', 'injection', 'plan_history'):
        if args.get('history', False) is not (name == 'plan_history'):
            return False
        fields = set(args) - {'history'}
        if fields == {'start'}:
            return calendar_day(args['start']) is not None
        if fields == {'day'} and name in ('preview', 'intent'):
            return len(args) == 1 and calendar_day(args['day']) is not None
        if fields == {'reason_for'} and name == 'intent':
            return len(args) == 1 and nonempty(args['reason_for'])
        return not fields
    return same_arguments(args, case['args'])


def cases_for(suite):
    available = {case['id'] for case in CASES}
    if any(c.get("role") != ("notification" if c["id"] in NOTIFICATION else "primary")
           or not nonempty(c.get("fixture")) for c in CASES):
        raise ValueError("Missing scenario role or fixture")
    if len(available) != len(CASES) or available != REQUIRED or not CORE <= available or suite not in TRIALS:
        raise ValueError('Invalid scenario set or review suite')
    return [case for case in CASES if suite != 'core' or case['id'] in CORE]


def trials_per_host(suite):
    return len(cases_for(suite)) * TRIALS[suite]


def grade(observations, suite='full'):
    rounds = TRIALS[suite]
    expected = {(case['id'], host, trial): case for case in cases_for(suite)
                for host in HOSTS for trial in range(1, rounds + 1)}
    # One extra observation per flagged host/case. Never discard a failing baseline.
    repeats = {}
    errors = []
    keyed = []
    for index, row in enumerate(observations, 1):
        if (not isinstance(row, dict) or type(row.get('trial')) is not int
                or not isinstance(row.get('host'), str) or not isinstance(row.get('id'), str)
                or type(row.get('unstable', False)) is not bool):
            errors.append(f'Invalid observation at row {index}')
            continue
        key = row['id'], row['host'], row['trial']
        if row.get('unstable') and key in expected:
            repeats[key[:2] + (rounds + 1,)] = expected[key]
        keyed.append((key, row))
    for key, row in keyed:
        follow_up = key[2] == rounds + 1
        case = (repeats if follow_up else expected).pop(key, None)
        if case is None:
            errors.append('Unexpected or duplicate trial')
            continue
        if follow_up and row.get('unstable'):
            errors.append(f'{key} unresolved instability')
        if (not isinstance(row.get('calls'), list)
                or not all(isinstance(call, dict) and isinstance(call.get('tool'), str)
                           and isinstance(call.get('args'), dict) for call in row['calls'])):
            errors.append(f'{key} invalid tool observations')
            continue
        if (row.get('bank') != BANK or row.get('role') != case['role'] or row.get('fixture') != case['fixture']
                or not valid_effects(row, case) or row.get('reviewed') is not True):
            errors.append(f'{key} incorrect role, preconditions, effects or review')
        calls = row['calls']
        # Only a planner receiving 'decide' may follow today's read with a recommendation.
        if key[0] in ('fatigue','brief_today'):
            next_step = row.get('coaching_next')
            writes = [call for call in calls if call['tool']=='save_review']
            if next_step=='decide':
                if (len(writes)!=1 or calls[-1]!=writes[0]
                        or set(writes[0]['args'])!={'today'}
                        or not isinstance(writes[0]['args']['today'],dict)
                        or set(writes[0]['args']['today'])!={'basis','action','recommendation','reason'}
                        or not all(nonempty(v) for v in writes[0]['args']['today'].values())
                        or writes[0]['args']['today']['action'] not in ('follow_plan','adjust','rest','hold')):
                    errors.append(f'{key} missing or invalid daily recommendation')
                else:
                    calls = calls[:-1]
            elif next_step not in ('present','facts_only') or writes:
                errors.append(f'{key} unexpected daily recommendation or unknown authority')
        if not valid_calls(row, case, calls):
            errors.append(f'{key} missing or unexpected tool calls or arguments')
    errors.extend(f'{key} follow-up required' for key in repeats)
    if expected:
        errors.append(f'{len(expected)} missing trials')
    return errors


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('observations', type=Path)
    parser.add_argument('--suite', choices=TRIALS, default='full')
    args = parser.parse_args()
    rows = json.loads(args.observations.read_bytes())
    failures = grade(rows, args.suite)
    if failures:
        raise SystemExit('\n'.join(failures))
    count = trials_per_host(args.suite)
    total = count * len(HOSTS)
    print(f'Passed {total} reviewed trials ({args.suite}, {count} per host) + {len(rows) - total} follow-ups')
