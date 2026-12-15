"""Order dependent calendar changes and isolate recoverable conflicts."""
from datetime import date
from publish import CoachError, check, iso, open_rotation, send


def publication_groups(keys, sessions, registry):
    """Move the occupant of a destination first. A cycle must free one slot."""
    occupants = {registry[k]['date']: k for k in keys if registry.get(k, {}).get('date')}
    visited = set()
    for start in keys:
        path = []
        position = {}
        key = start
        while key is not None and key not in visited:
            visited.add(key)
            position[key] = len(path)
            path.append(key)
            item = sessions[key]
            occupant = None if item['removed'] else occupants.get(item['date'])
            key = None if occupant == key else occupant
        if key in position:
            cycle_start = position[key]
            yield path[cycle_start:][::-1]
            path = path[:cycle_start]
        for key in reversed(path):
            yield [key]


class PublicationQueue:
    def flush(self, api, limit=5, earliest_first=False):
        check(self.s['auto'], "課表自動同步已關閉")
        self.bind(api)
        queue = self.s['queue']
        sessions = self.s['sessions']
        registry = self.s['registry']
        today = date.today()
        eligible = [k for k in queue if iso(sessions[k]['date']) >= today and not self.s['matches'].get(k)
                    and (sessions[k]['removed'] or k not in self.s.get('skipped', {}))]
        if eligible != queue:
            queue[:] = eligible
            self.save()
        if earliest_first:
            eligible.sort(key=lambda k: sessions[k]['date'])

        published = []
        blocked = []
        result = dict(published=published, blocked=blocked, watch_receipt='unknown')
        for group in publication_groups(eligible, sessions, registry):
            remaining = limit - len(published)
            if remaining <= 0:
                break
            if remaining < min(limit, len(group)):
                continue
            try:
                if len(group) > 1:
                    open_rotation(api, registry, sessions, group, self.save)
                for key in group[:remaining]:
                    item = sessions[key]
                    dest = None if item['removed'] else item['date']
                    receipt = send(api, registry, key, item['name'], item['steps'], dest, self.save, item['removed'])
                    queue.remove(key)
                    self.save()
                    published.append(dict(receipt, session_id=key))
            except CoachError as err:
                # A conflict belongs to these sessions. Leave them queued, give
                # other sessions a turn, and keep each partial write journal.
                for key in group:
                    if key in queue:
                        blocked.append(dict(session_id=key, date=sessions[key]['date'], reason=str(err)))
                        queue.remove(key)
                        queue.append(key)
                self.save()
            except Exception:
                uncertain = any(registry.get(key, {}).get('pending') for key in group)
                result.update(status='pending_review', retry='reconcile' if uncertain else 'retry',
                              reason='連線或寫入中斷，待確認 Garmin 結果')
                break
        if blocked:
            result['status'] = 'pending_review'
        result['pending'] = len(queue)
        return result
