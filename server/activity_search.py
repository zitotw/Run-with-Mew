"""Bounded activity lookup over local data. Never fetch a FIT file to satisfy a filter."""
from calendar_review import local_window
from planning import TRAINING_TYPES
from publish import check, iso
from run_analysis import brief_run, number, sensor_flags

SETTINGS = ('road', 'track', 'trail', 'indoor', 'treadmill', 'outdoor')
RANGES = {'km': (0, float('inf')), 'rpe': (0, 10), 'hr': (1, 250)}
FILTERS = {'start', 'end', 'setting', 'training_type', 'session_name', 'limit', 'offset'}
FILTERS.update(prefix + field for field in RANGES for prefix in ('min_', 'max_'))


def validate(filters):
    check(isinstance(filters, dict) and filters.keys() <= FILTERS, 'Unknown activity filter')
    for key in ('start', 'end'):
        if key in filters:
            iso(filters[key])
    check(filters.get('start', '') <= filters.get('end', '9999-12-31'), 'Invalid date range')
    for key, options in (('setting', SETTINGS), ('training_type', TRAINING_TYPES)):
        check(key not in filters or filters[key] in options, 'Unknown ' + key)
    if 'session_name' in filters:
        name = filters['session_name']
        check(isinstance(name, str) and 0 < len(name.strip()) <= 80, 'Invalid session name')
    for field, (low, high) in RANGES.items():
        # An omitted upper distance bound is unlimited. User input must still be finite.
        lower, upper = 'min_' + field, 'max_' + field
        check((lower not in filters or number(filters[lower], low, high))
              and (upper not in filters or number(filters[upper], low, high))
              and filters.get(lower, low) <= filters.get(upper, high),
              'Invalid ' + field + ' range')
    limit, offset = filters.get('limit', 5), filters.get('offset', 0)
    check(type(limit) is int and 1 <= limit <= 25 and type(offset) is int and offset >= 0,
          'Use limit 1–25 and a nonnegative offset')
    return offset, limit


def matched_sessions(state):
    """A scheduled date or a similar distance alone cannot identify a workout."""
    result = {}
    for key, ids in state['matches'].items():
        session = state['sessions'].get(key)
        if not session or session['removed'] or key in state.get('skipped', {}):
            continue
        basis = state.get('session_basis', {}).get(key, {})
        intent = basis.get('current') if basis.get('snapshot') == session else None
        for activity_id in ids:
            result[activity_id] = (session['name'], (intent or {}).get('training_type'))
    return result


def matches(run, flags, name, kind, filters):
    """An unknown measurement is never counted as a confirmed match or mismatch."""
    unknown = False
    for field, value in (('training_type', kind), ('setting', run.get('setting')), ('session_name', name)):
        if field not in filters:
            continue
        if not value or value == 'unknown':
            unknown = True
        elif field == 'session_name':
            if filters[field].strip().casefold() not in value.casefold():
                return False
        elif value != filters[field]:
            return False
    metrics = {
        'km': None if 'km' in run.get('cached_fields', {}) else run.get('km'),
        'hr': None if flags.get('hr') == 'excluded' else run.get('hr'),
        'rpe': run.get('fit', {}).get('rpe'),
    }
    for field, value in metrics.items():
        low, high = 'min_' + field, 'max_' + field
        if low not in filters and high not in filters:
            continue
        if not number(value, *RANGES[field]):
            unknown = True
        elif (low in filters and value < filters[low]) or (high in filters and value > filters[high]):
            return False
    return None if unknown else True


def search(state, filters):
    offset, limit = validate(filters)
    sessions = matched_sessions(state)
    found = []
    unknown = absent = 0
    for run in state['runs'].values():
        if not filters.get('start', '') <= run['start'][:10] <= filters.get('end', '9999-12-31'):
            continue
        if run.get('absent_since'):
            absent += 1
            continue
        name, kind = sessions.get(run['id'], (None, None))
        match = matches(run, sensor_flags(state, run), name, kind, filters)
        if match is None:
            unknown += 1
        elif match:
            found.append(run)
    found.sort(key=lambda row: (row['start'], row['id']), reverse=True)
    activities = []
    for run in found[offset:offset + limit]:
        row = brief_run(state, run)
        if run['id'] in sessions:
            name, kind = sessions[run['id']]
            row.update(session_name=name, training_type=kind)
        activities.append(row)
    return dict(focus='activities', sync=state['sync'], checked=state['checked'],
                history_window=local_window(state), absent=absent, unknown=unknown, total=len(found),
                activities=activities, next_offset=offset+limit if offset+limit < len(found) else None)
