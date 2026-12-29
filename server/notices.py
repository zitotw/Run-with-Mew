"""One local release lookup per month. Acknowledgments are scoped to host and version."""

from datetime import date
import os
import maintenance as m

from publish import check


def _versions(root, current):
    versions = {
        host: row.get("installed") or row.get("loaded")
        for host, row in m.installed(root).items()
        if host in m.HOSTS and not row.get("removed")
    }
    host = os.environ.get("MARATHON_COACH_HOST")
    if not host and not versions and os.environ.get("MEW_DAILY_WORKER") != "1":
        host = "claude"
    if host in m.HOSTS and not versions.get(host):
        versions[host] = current
    return {h: v for h, v in versions.items() if v}


def older(root, latest, current):
    from updates import version_number

    return sorted(
        h for h, v in _versions(root, current).items() if version_number(v) < version_number(latest)
    )


def _notice(root, state, current):
    release = state.get("release")
    if not release:
        return
    v = release["version"]
    hosts = [h for h in older(root, v, current) if state.get("ack", {}).get(h) != v]
    if hosts:
        return dict(**release, hosts=hosts)


def _claim(root, state, current):
    """Offer one notice per platform and release, independently of delivery evidence."""
    notice = _notice(root, state, current)
    if not notice:
        return None
    version = notice["version"]
    offered = state.setdefault("offered", {})
    hosts = [host for host in notice["hosts"] if offered.get(host) != version]
    if not hosts:
        return None
    for host in hosts:
        offered[host] = version
    return dict(notice, hosts=hosts)


def status(plan, current):
    root = plan.path.parent
    state = m.read(root / "updates.json")
    if not state and plan.s.get("pending_release"):
        state = dict(release=plan.s["pending_release"])
    return _notice(root, state, current)


def due(root, today, current):
    """Read-only hint. The locked lookup still decides whether to fetch or claim."""
    try:
        data = m.read(root / "updates.json")
        if data.get("month") != today.strftime("%Y-%m"):
            return True
        if not data.get("done"):
            return data.get("attempts", 0) < 4 and data.get("last_try") != str(today)
        release = data.get("release") or {}
        return any(data.get("offered", {}).get(host) != release["version"]
                   and data.get("ack", {}).get(host) != release["version"]
                   for host in older(root, release["version"], current))
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return False


def lookup(root, today, fetch, current, manual=False, legacy=None, silent=False):
    month = today.strftime("%Y-%m")
    with m.edit(root / "updates.json") as data:
        if not data and legacy:
            data.update(
                release=legacy.get("pending_release"),
                ack={h: v for v in legacy.get("release_notices", [])[-1:] for h in m.HOSTS},
            )
        if data.get("month") != month:
            data.update(month=month, attempts=0, done=False)
        if not manual and data["done"]:
            return None if silent else _claim(root, data, current)
        if not manual and (data["attempts"] >= 4 or data.get("last_try") == str(today)):
            return None
        if not manual:
            data.update(attempts=data["attempts"] + 1, last_try=str(today))
        result = fetch()
        if result["status"] in ("available", "up_to_date"):
            data.update(done=True, checked_at=m.stamp())
            v = result.get("latest", current)
            data["release"] = dict(version=v, summary=result.get("summary", ""))
            result = dict(result, platforms=older(root, v, current))
        if manual:
            if "platforms" in result:
                _claim(root, data, current)
            return result
        return _claim(root, data, current) if data["done"] and not silent else None


def respond(plan, args, current):
    root = plan.path.parent
    v = args["version"]
    action = args.get("action", "received")
    check(action in ("received", "later", "skip", "now"), "Unknown update preference")
    if action == "received":
        check(args.get("evidence") in ("runner_acknowledged", "host_receipt"), "Delivery evidence required.")
    with m.edit(root / "updates.json") as data:
        release = data.get("release") or plan.s.get("pending_release")
        if not release or release.get("version") != v:
            if v in data.get("ack", {}).values():
                return dict(status="already_confirmed")
            check(False, "Unknown release notice.")
        data["release"] = release
        targets = older(root, v, current)
        hosts = args.get("hosts", targets)
        check(set(hosts) <= set(targets), "Check the current installation versions first.")
        ack = data.setdefault("ack", {})
        for host in hosts:
            if action == "later":
                ack.pop(host, None)
                data.setdefault("offered", {}).pop(host, None)
            else:
                ack[host] = v
        data["last_choice"] = dict(version=v, hosts=hosts, action=action, at=m.stamp())
        data.pop("reminder", None)
    return dict(status="confirmed" if action == "received" else action, hosts=hosts, version=v)


def automatic(plan, today, fetch, current):
    root = plan.path.parent
    return lookup(root, today, fetch, current, legacy=plan.s)


def manual(root, fetch, current):
    return lookup(root, date.today(), fetch, current, manual=True)
