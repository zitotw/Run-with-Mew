"""Small local control records, independent of runner snapshots and the Garmin lock."""

import fcntl
import json
import os
import re
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from publish import check
from storage import replace

HOSTS = ("codex", "claude", "antigravity")
SCHEMA = 2


def stamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def read(path):
    if not path.exists():
        return {}
    data = json.loads(path.read_bytes())
    check(isinstance(data, dict), "Invalid local maintenance record")
    return data


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    replace(path, json.dumps(data, ensure_ascii=False, allow_nan=False).encode())


@contextmanager
def edit(path, *, reset=False):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.with_suffix(".lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        state = {} if reset else read(path)
        before = None if reset else json.dumps(state)
        yield state
        if json.dumps(state) != before:
            write(path, state)


def support():
    return Path.home() / "Library/Application Support/MarathonCoach"


def require_writable(root, resuming=None):
    for host, entry in read(root / "migration.json").get("hosts", {}).items():
        if host == resuming and entry.get("status") in ("prepared", "switching"):
            continue
        check(
            entry.get("status") not in ("prepared", "switching", "needs_repair"),
            "Writes paused. Check coach_status (versions) and resolve the interrupted " + host + " installation.",
        )


def discovered(root):
    base = support()
    if root != base / "personal":
        return {}
    observed = {}
    # Older releases had no installation ledger. Only trust Coach Mew's own manifests.
    candidates = {
        "codex": base / "marketplace/plugins/coach-mew",
        "antigravity": Path.home() / ".gemini/config/plugins/coach-mew",
    }
    try:
        config = read(base.parent / "Claude/claude_desktop_config.json")
        entry = config.get("mcpServers", {}).get("marathon-coach-demo", {})
        file = Path(entry.get("args", [""])[0])
        if (
            file.parent.parent == base / "runtime"
            and file.name == "main.cjs"
            and re.fullmatch("[a-f0-9]{64}", file.parent.name)
        ):
            candidates["claude"] = file.parent
    except (ValueError, OSError, AttributeError, TypeError, IndexError):
        pass
    worker = root / "daily-worker/runner.py"
    if worker.is_symlink():
        try:
            target = worker.resolve()
            if target.parent.parent == worker.parent.resolve() and target.name == "runner.py":
                candidates["worker"] = target.parent
        except (OSError, RuntimeError):
            pass
    for host, folder in candidates.items():
        main = {"claude": "main.cjs", "worker": "runner.py"}.get(host, "server/main.cjs")
        try:
            if folder.is_symlink() or not (folder / main).is_file():
                continue
            manifest = read(folder / "manifest.json")
            version = manifest.get("version")
            if manifest.get("name") != "marathon-coach-demo" or not re.fullmatch(
                r"[0-9]+\.[0-9]+\.[0-9]+", version or ""
            ):
                continue
        except (ValueError, OSError, TypeError):
            continue
        observed[host] = (version, (folder / main).parent)
    return observed


def installed(root):
    hosts = read(root / "installations.json")
    observed = discovered(root)
    for host, (version, _) in observed.items():
        row = hosts.setdefault(host, {})
        if row.get("installed") != version:
            row.update(installed=version, method="worker" if host == "worker" else "zip", status="unverified")
            row.pop("removed", None)
    if root == support() / "personal":
        for host, row in hosts.items():
            if host not in observed and row.get("installed") and not row.get("removed"):
                row["status"] = "unverified"
                row["last_installed"] = row.pop("installed")
    return hosts


def record(root, host, **values):
    check(host in HOSTS + ("worker",), "Unknown host")
    with edit(root / "installations.json") as data:
        row = data.setdefault(host, {})
        row.update(values)
        if values.get("removed"):
            row.pop("installed", None)
            row.pop("loaded", None)
            row.pop("last_installed", None)
            row.pop("restart_pending", None)
        elif values.get("installed"):
            row.pop("removed", None)
            if values.get("status") == "active":
                row.pop("restart_pending", None)


def download_path(root, digest):
    check(re.fullmatch("sha256:[0-9a-f]{64}", digest or ""), "Invalid update digest")
    return root.parent / "updates" / ("verified-" + digest[7:] + ".zip")


def retain_download(root, version, digest, hosts, payload):
    path = download_path(root, digest)
    with edit(root / "downloads.json") as tasks:
        pending = tasks.get(digest, {}).get("pending", [])
        replace(path, payload)
        tasks[digest] = dict(version=version, pending=sorted(set(pending) | set(hosts)), updated=stamp())


def confirm_download(root, host, version, digest):
    if not digest or not (root / "downloads.json").is_file():
        return
    with edit(root / "downloads.json") as tasks:
        task = tasks.get(digest, {})
        if task.get("version") != version or host not in task.get("pending", []):
            return
        task["pending"].remove(host)
        if not task["pending"]:
            download_path(root, digest).unlink(missing_ok=True)
            del tasks[digest]


def launched(server, host, version):
    root = support() / "personal"
    if os.environ.get("MEW_PROBE") == "1":
        return
    active, folder = discovered(root).get(host, (None, None))
    matched = active == version and folder and folder.resolve() == server.resolve()
    if active == version and not matched and host == "codex":
        # Codex may run from its own cache. Require the bundled code to match the marketplace.
        import upgrade

        matched = server.is_dir() and upgrade.tree_hash(folder) == upgrade.tree_hash(server)
    if not matched:
        record(root, host, loaded=version, last_seen=stamp(), status="unverified")
        return
    record(
        root,
        host,
        installed=version,
        loaded=version,
        last_seen=stamp(),
        status="active",
        method="worker" if host == "worker" else "zip",
    )
    if host == "worker":
        return
    # A probe or a stale process must never confirm another version.
    with edit(root / "migration.json") as log:
        entry = log.get("hosts", {}).get(host, {})
        if entry.get("target") == version and entry.get("status") == "restart_required":
            entry.update(status="verified", verified_at=stamp())
            import upgrade

            key = entry.get("backup", "")
            if re.fullmatch("[0-9a-f]{32}", key):
                path = root / "backups" / key / "snapshot.json"
                if path.is_file():
                    write(path, dict(read(path), status="verified", updated=stamp()))
                    upgrade.prune(root)
        if entry.get("target") == version and entry.get("status") == "verified":
            confirm_download(root, host, version, entry.get("zip_digest"))


def report(root):
    from workspace_state import access, required_updates
    hosts = installed(root)
    actions = required_updates(root, hosts)
    for row in hosts.values():
        if row.get("removed"):
            row["status"] = "removed"
        elif row.get("status") == "unverified":
            continue
        elif row.get("installed") and row.get("loaded") != row["installed"]:
            row["status"] = "restart_required"
        else:
            row.setdefault("status", "unverified")
    journal = read(root / "migration.json")
    try:
        access(root,write=False)
        file = root / "runner.json"
        data_format = read(file).get("schema_version", "legacy") if file.is_file() else "absent"
    except (OSError, ValueError):
        data_format = "unreadable"
    return dict(
        hosts=hosts,
        required_updates=actions,
        data_format=data_format,
        supported_format=SCHEMA,
        access_policy=read(root/"format.json"),
        upgrades={
            h: {k: r[k] for k in ("target", "status", "reason") if k in r}
            for h, r in journal.get("hosts", {}).items()
        },
    )
