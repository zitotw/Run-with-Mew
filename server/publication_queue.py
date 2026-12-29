"""Order dependent calendar changes and isolate recoverable conflicts."""
from datetime import date
from publish import CoachError, build, check, iso, open_rotation, reconcile, send, shape


def unverified(state):
    return {k for k, entry in state.get('registry', {}).items() if entry.get('pending')}


def outstanding(state):
    return unverified(state).union(state.get('queue', ()))


def completed(entry, session):
    if not session:
        return False
    if session['removed']:
        return not entry.get('date')
    return (entry.get('date') == session['date'] and
            entry.get('shape') == shape(build(session['name'], entry['marker'], session['steps'])))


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
    def _verify(self, api, keys, eligible, limit):
        # Read receipts independently of eligibility. Never invoke send or retry a write.
        cursor = self.s.get('review_cursor', '')
        batch = sorted(keys, key=lambda key: (key <= cursor, key))[:limit]
        verified = 0
        for key in batch:
            entry = self.s['registry'][key].copy()
            try:
                check(entry['pending']['op'] in ('create', 'update', 'schedule', 'unschedule'),
                      'Unknown Garmin operation')
                reconcile(api, entry, lambda: None, retry=False)
            except Exception:
                # Incomplete lookup or conflict. The original journal remains intact.
                continue
            self.s['registry'][key] = entry
            if completed(entry, self.s['sessions'].get(key)):
                self._set_pending_publication(key, False)
            elif key in self.s['queue'] and key not in eligible:
                self.s['queue'].remove(key)
            verified += 1
        # An unresolved first batch must not starve later receipts.
        if len(keys) > len(batch) and batch:
            self.s['review_cursor'] = batch[-1]
        else:
            self.s.pop('review_cursor', None)
        if verified or self.s.get('review_cursor', '') != cursor:
            self.save()
        return verified

    def flush(self, api, limit=5, earliest_first=False, only=None, *, review_only=False):
        check(type(review_only) is bool, "Invalid review mode")
        check(review_only or (self.s['auto'] and not self.s.get('publication_paused')), "課表自動同步已關閉")
        from workspace_state import access
        access(self.path.parent,write=True)
        self.bind(api)
        queue = self.s['queue']
        sessions = self.s['sessions']
        registry = self.s['registry']
        today = date.today()
        eligible = [k for k in queue if k not in self.s.get('local_sessions',{}) and iso(sessions[k]['date']) >= today and not self.s['matches'].get(k)
                    and (sessions[k]['removed'] or k not in self.s.get('skipped', {}))]
        if not review_only and eligible != queue:
            queue[:] = eligible
            self.save()
        verified = 0
        if only is None:
            keys = unverified(self.s)
            if not review_only:
                keys.difference_update(eligible)
            verified = self._verify(api, keys, eligible, limit)
        if review_only:
            eligible = []
        if only is not None:
            eligible = [key for key in eligible if key in only]
        if earliest_first:
            eligible.sort(key=lambda k: (not registry.get(k,{}).get('pending'),sessions[k]['date']))

        published = []
        blocked = []
        result = dict(published=published, blocked=blocked, watch_receipt='unknown')
        for key in list(eligible):
            original = sessions[key].get('makeup_for')
            if not original:
                continue
            missed_date = sessions[original]['date']
            if self.s['matches'].get(original) or any(
                    r['start'][:10] == missed_date and not r.get('absent_since') for r in self.s['runs'].values()):
                blocked.append(dict(session_id=key,date=sessions[key]['date'],reason='Check the late activity before rescheduling.'))
                eligible.remove(key)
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
        if verified or review_only:
            result['verified'] = verified
        if blocked or unverified(self.s):
            result['status'] = 'pending_review'
        result['pending'] = len(outstanding(self.s))
        return result
