"""Grade sanitized observations from real hosts separately from mock tool tests."""
import json
from pathlib import Path
import sys

CASES = json.loads((Path(__file__).resolve().parents[1] / 'test/scenarios.json').read_bytes())
HOSTS = ('codex', 'claude', 'antigravity')
READS = {'runner_week', 'setup_status', 'training_review', 'publication_status', 'briefing_history',
         'garmin_status', 'get_hr_zones', 'backup_status'}


def grade(observations):
    expected = {(case['id'], host, trial): case for case in CASES for host in HOSTS for trial in range(1, 4)}
    errors = []
    for row in observations:
        key = row['id'], row['host'], row['trial']
        case = expected.pop(key, None)
        if case is None or type(row['trial']) is not int:
            errors.append(f'{key} unexpected or duplicate trial')
            continue
        calls = row['calls']
        hits = [call for call in calls if call['tool'] == case['tool']]
        if (not hits or any(call['tool'] not in READS | {case['tool']} for call in calls)
                or (case['tool'] not in READS and len(hits) != 1)):
            errors.append(f'{key} missing or unexpected tool calls')
        for call in hits:
            arguments = call['args']
            if any(arguments.get(k) != v or type(arguments.get(k)) is not type(v) for k, v in case['args'].items()):
                errors.append(f'{key} incorrect tool arguments')
            if key[0] == 'move' and arguments.get('local_only'):
                errors.append(f'{key} published change suppressed')
        if (row['plan_changed'] is not (key[0] in ('move', 'local'))
                or row['remote_changed'] is not (key[0] == 'move') or row['reviewed'] is not True):
            errors.append(f'{key} side effects or response failed review')
    if expected:
        errors.append(f'{len(expected)} missing trials')
    return errors


if __name__ == '__main__':
    failures = grade(json.loads(Path(sys.argv[1]).read_bytes()))
    if failures:
        sys.exit('\n'.join(failures))
    print(f'Passed {len(CASES) * len(HOSTS) * 3} reviewed trials')
