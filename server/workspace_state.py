"""Shared preferences, data boundaries and upgrades under the existing operation lock."""

import hashlib
import json
import re
from publish import check
import maintenance
import storage

FIRST = "0.9.23"
LOCATION = frozenset(
    (
        "weather_cell",
        "activity_weather",
        "activity_conditions",
        "personal_comparison",
        "weather_samples",
        "weather_index",
        "cell",
        "startLatitude",
        "startLongitude",
        "start_latitude",
        "start_longitude",
        "temperature_c",
        "watch_temperature",
    )
)


RUN_LOCATION = LOCATION | {
    "latitude", "longitude", "lat", "lon", "lng", "weather", "temperature",
    "endLatitude", "endLongitude", "end_latitude", "end_longitude",
    "position_lat", "position_long", "start_position_lat", "start_position_long",
    "end_position_lat", "end_position_long",
}


def clean(value, *, excluded=LOCATION):
    """Remove activity locations in one pass, including nested cached reports."""
    if isinstance(value, (list, tuple)):
        return [clean(item, excluded=excluded) for item in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        if key in excluded:
            continue
        if key == "runs" and isinstance(item, dict):
            result[key] = {k: clean(row, excluded=RUN_LOCATION) for k, row in item.items()}
        elif key in ("latitude", "longitude") and type(item) in (float, int):
            result[key] = round(item, 2)
        elif isinstance(item, (dict, list, tuple)):
            result[key] = clean(item, excluded=RUN_LOCATION if key == "runs" else excluded)
        else:
            result[key] = item
    return result


def prefs(path):
    return maintenance.read(path.parent / "preferences.json")


def update_prefs(path, **changes):
    with maintenance.edit(path.parent / "preferences.json") as data:
        data.update(changes)
    return data


def quarantine(path, raw):
    folder = path.parent / "quarantine"
    check(not folder.is_symlink(), "Linked quarantine directory")
    folder.mkdir(mode=0o700, exist_ok=True)
    target = folder / (hashlib.sha256(raw).hexdigest() + ".snapshot")
    check(not target.is_symlink(), "Linked snapshot")
    if not target.exists():
        storage.replace(target, raw)
    check(target.read_bytes() == raw, "Cannot verify isolated original")


def isolate_backup(path, raw):
    """Only retire a corrupt rolling copy after verifying an exact isolated copy."""
    quarantine(path, raw)
    check(not path.is_symlink() and path.read_bytes() == raw, "Backup changed during isolation")
    path.unlink()


def sanitized_previous(path, raw, state):
    original = json.loads(raw)
    if clean(original) == original:
        return raw
    quarantine(path, raw)
    return storage.encode(state)


def numeric(version):
    check(
        isinstance(version, str) and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version),
        "Cannot verify this installation version. Check coach_status versions.",
    )
    return tuple(map(int, version.split(".")))


def access(root, *, write, version=None):
    from updates import current_version

    policy = maintenance.read(root / "format.json")
    if not policy and not (root / "format.json").exists():
        return
    version = version or current_version()
    current = numeric(version)
    check(policy.get("format") == 2, "Unsupported data format. Update before opening runner data.")
    for mode in ("read", "write", "roles") if write else ("read", "roles"):
        minimum = policy.get("min_" + mode, FIRST if mode == "roles" else None)
        check(
            current >= numeric(minimum)
            and version not in policy.get("blocked_" + mode, []),
            f"Update required for {mode} access. Minimum {minimum}. Update and restart this platform.",
        )


def differences(root, current):
    hosts = maintenance.installed(root)
    active = {
        host: {k: v[k] for k in ("installed", "loaded", "status", "last_installed") if k in v}
        for host, v in hosts.items()
        if not v.get("removed")
    }
    versions = [current] + [
        v for row in active.values() for k, v in row.items() if k in ("installed", "loaded") and v
    ]
    latest = max(versions, key=numeric)
    changes = {}
    for host, row in active.items():
        if row.get("last_installed") and not row.get("installed"):
            changes[host] = dict(row, action="verify", recommended=latest)
            continue
        if not row.get("installed") and not row.get("loaded"):
            continue
        if not row.get("installed") and row.get("loaded") == latest and not row.get("last_installed"):
            continue
        if row.get("installed") == latest and row.get("loaded") == latest:
            continue
        action = "restart" if row.get("installed") == latest else "update"
        changes[host] = dict(row, action=action, recommended=latest)
    return changes


def required_updates(root, hosts=None):
    """Check both what will launch and what is still running, even after migration."""
    hosts = maintenance.installed(root) if hosts is None else hosts
    record = root / "format.json"
    policy = maintenance.read(record)
    valid = not record.exists() or policy.get("format") == 2
    modes = ("read", "write", "roles")
    minimum = max(numeric(FIRST), *(numeric(policy.get("min_" + mode, FIRST)) for mode in modes))
    blocked = {v for mode in modes for v in policy.get("blocked_" + mode, [])}

    def incompatible(version):
        return not valid or numeric(version) < minimum or version in blocked

    actions = {}
    for host, row in hosts.items():
        if row.get("removed"):
            continue
        installed, loaded = row.get("installed"), row.get("loaded")
        if installed and incompatible(installed):
            actions[host] = "update"
        elif not installed and row.get("last_installed") and (
            incompatible(row["last_installed"]) or not loaded or incompatible(loaded)
        ):
            actions[host] = "verify"
        elif loaded and incompatible(loaded):
            actions[host] = "restart" if installed else "update"
        elif installed and (row.get("restart_pending") or (
            not loaded and row.get("status") == "restart_required"
        )):
            actions[host] = "restart"
    return actions


def require_transition(root, actions=None):
    if actions is None:
        actions = required_updates(root)
    if actions:
        steps = ", ".join(f"{action} {host}" for host, action in actions.items())
        check(False, f"Platform compatibility required. {steps}. Close older copies, or uninstall unused "
                     "integrations. Keep your training records and plan. Do not restore from an old app.")


def protect_legacy(path):
    """Under operation.lock, fence legacy clients without activating roles or changing preferences."""
    root = path.parent
    maintenance.require_writable(root)
    access(root, write=True)
    check(not path.is_symlink(), "Linked runner file")
    missing = not path.exists() and storage.backups_exist(path)
    storage.protect_archives(path)
    for file in [*(storage.backup(path, i) for i in (1, 2, 3)), path]:
        check(not file.is_symlink(), "Linked runner file")
        if file.exists():
            raw = file.read_bytes()
            try:
                state = storage.decode(raw)
            except ValueError:
                if file == path:
                    raise
                isolate_backup(file, raw)
                continue
            if state.get("schema_version") == 2:
                continue
            quarantine(file, raw)
        elif file == path and not missing:
            from personal import Plan
            state = Plan(path).s
            raw = None
        else:
            continue
        state["schema_version"] = 2
        payload = storage.encode(state)
        check(storage.decode(payload) == state, "Cannot verify protected runner")
        check((file.read_bytes() if file.exists() else None) == raw, "Runner changed during protection")
        storage.replace(file, payload)


def activate(path):
    """Called under the lock. Complete each idempotent step before enabling format 2."""
    root = path.parent
    access(root, write=True)
    require_transition(root)
    if (root / "format.json").is_file():
        return
    storage.protect_archives(path)
    state = storage.load(path) if path.exists() else {}
    for file in [*(storage.backup(path, i) for i in (1, 2, 3)), path]:
        if not file.exists():
            continue
        check(not file.is_symlink(), "Linked runner file")
        raw = file.read_bytes()
        try:
            decoded = storage.decode(raw)
        except ValueError:
            if file == path:
                raise
            isolate_backup(file, raw)
            continue
        safe = sanitized_previous(file, raw, decoded)
        if file != path and decoded.get("schema_version") != 2:
            decoded["schema_version"] = 2
            safe = storage.encode(decoded)
        if safe != raw:
            check(storage.decode(safe) == decoded, "Migration changed training data")
            storage.replace(file, safe)
    cache = root / "weather.json"
    if cache.is_file():
        raw = cache.read_bytes()
        try:
            data = json.loads(raw)
            check(isinstance(data, dict), "Unexpected weather cache")
            safe = clean({k: v for k, v in data.items() if k != "runs"})
        except ValueError:
            data, safe = None, {}
        if safe != data:
            quarantine(cache, raw)
            maintenance.write(cache, safe)
    settings = prefs(path)
    initial = {}
    if state.get("daily") and "daily" not in settings:
        daily = state["daily"].copy()
        daily.setdefault("hour", 4)
        daily.setdefault("minute", 0)
        if "background_sync" not in daily:
            if settings.get("worker_removed") or daily.get("worker_removed"):
                daily.update(enabled=False, background_sync=False)
                initial["worker_removed"] = True
            elif daily.get("enabled"):
                daily["background_sync"] = True
            else:
                initial["confirm_background"] = True
        initial["daily"] = daily
    if type(state.get("race_weather")) is bool and "race_weather" not in settings:
        initial["race_weather"] = state["race_weather"]
    if state and "publishing" not in settings:
        initial["publishing"] = state["auto"]
    if initial:
        update_prefs(path, **initial)
    if state:
        state["schema_version"] = 2
        state.pop("daily", None)
        if type(state.get("race_weather")) is bool:
            state.pop("race_weather")
        payload = storage.encode(state)
        check(storage.decode(payload) == state, "Cannot verify converted runner")
        storage.replace(path, payload)
    maintenance.write(root / "format.json", dict(format=2, min_read=FIRST, min_write=FIRST, min_roles=FIRST))


def notice(root, current):
    changes = differences(root, current)
    with maintenance.edit(root / "version-notice.json") as record:
        if record.get("shown", {}) == changes:
            return None
        record["shown"] = changes
        return changes or None


def privacy_status(root):
    isolated = list((root / "quarantine").glob("*.snapshot"))
    originals = (
        list(storage.archives(root / "runner.json"))
        + list(root.glob("*.damaged"))
        + list(root.glob("*conflict*"))
        + list(root.glob("backups/*/conflict-*.json"))
    )
    return dict(
        quarantined=len(isolated),
        protected_originals=len(originals),
        review_required=bool(isolated or originals),
    )
