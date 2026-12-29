"""Independent desktop installer supervisor. Never imports Garmin SDK or drains the queue."""

from __future__ import annotations
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from uuid import uuid4

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import maintenance as m
import storage
from publish import check, CoachError
from updates import manifest_path, version_number

VERSION = m.read(manifest_path(HERE))["version"]
KEY = "marathon-coach-demo"
LABEL = "org.marathoncoach.daily"
ROOT = m.support()
PERSONAL = ROOT / "personal"
RUNNER = PERSONAL / "runner.json"
JOURNAL = PERSONAL / "migration.json"
BACKUPS = PERSONAL / "backups"
JOB = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
WORKER = PERSONAL / "daily-worker"
CONFIG = ROOT.parent / "Claude/claude_desktop_config.json"
HOST_DIRS = {"codex": ROOT / "marketplace", "antigravity": Path.home() / ".gemini/config/plugins/coach-mew"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def saved(path):
    return path.read_bytes() if path.is_file() else None


def preflight(root=PERSONAL):
    path = root / "runner.json"
    state = storage.load(path) if path.exists() else {}
    if not state:
        check(not storage.backups_exist(path), "Missing runner file. Review coach_status (backups) first.")
    check(state.get("schema_version", 1) in (1, m.SCHEMA), "Unsupported runner format")
    available = shutil.disk_usage(root if root.exists() else Path.home()).free
    required = 64 * 1024 * 1024 + 3 * (path.stat().st_size if path.exists() else 0)
    check(available >= required, "Insufficient storage for installation and recovery")
    pending = sum(bool(row.get("pending")) for row in state.get("registry", {}).values())
    return dict(
        free_bytes=available,
        required_bytes=required,
        pending_review=pending,
        python=sys.version.split()[0],
        runner="existing" if state else "new",
    )


def before_download(root, hosts):
    check(sys.platform == "darwin", "Coach Mew requires macOS")
    check((3, 12) <= sys.version_info[:2] <= (3, 14), "Use Python 3.12–3.14 for the desktop ZIP")
    # Set by the trusted desktop launcher. Legacy/manual clients verify Node during installation.
    major = os.environ.get("MARATHON_COACH_NODE_MAJOR")
    check(major is None or (major.isdigit() and int(major) >= 18), "Use Node.js 18 or above")
    lease = root.parent / "garmin/operation.lock"
    lease.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with lease.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise CoachError("Another operation is busy. Finish it before updating.") from None
        m.require_writable(root, resuming=hosts[0] if len(hosts) == 1 else None)
        return preflight(root)


def compatible(raw):
    """Migrate a copy. Legacy rows stay byte-identical on disk until their next normal save."""
    old = storage.decode(raw)
    new = storage.decode(raw)
    check(new.get("schema_version", 1) in (1, m.SCHEMA), "Unknown schema")
    new.setdefault("schema_version", 1)
    check(all(new[k] == v for k, v in old.items()), "Migration changed runner data")
    return new


def previous(host):
    if host == "claude":
        try:
            entry = m.read(CONFIG).get("mcpServers", {}).get(KEY)
        except (AttributeError, ValueError):
            raise CoachError("Claude 設定格式有誤，保留原設定。") from None
        if entry is None:
            return None
        check(
            isinstance(entry, dict)
            and isinstance(entry.get("args"), list)
            and entry["args"]
            and isinstance(entry["args"][0], str),
            "已有同名的其他整合，已保留原設定。",
        )
        file = Path(entry["args"][0])
        check(
            file.parent.parent == ROOT / "runtime"
            and file.name == "main.cjs"
            and re.fullmatch("[0-9a-f]{64}", file.parent.name),
            "已有同名的其他整合，已保留原設定。",
        )
        return file.parent
    path = HOST_DIRS[host]
    if not path.exists():
        return None
    check(not path.is_symlink(), "Linked installation")
    return path


def package_dir(host, path):
    return path / "plugins/coach-mew" if host == "codex" else path


def identify(host, folder):
    if not folder:
        return None
    manifest = m.read(package_dir(host, folder) / "manifest.json")
    check(manifest.get("name") == KEY, "Unrecognized installation")
    return manifest["version"]


def tree_hash(folder):
    h = hashlib.sha256()
    for file in sorted(folder.rglob("*")):
        check(not file.is_symlink(), "Linked file in installation")
        if file.is_file() and "__pycache__" not in file.parts:
            h.update(str(file.relative_to(folder)).encode() + b"\0")
            h.update(hashlib.sha256(file.read_bytes()).digest())
    return h.hexdigest()


def preferences_digest():
    # Ignore key order and formatting. Recovery never writes an old preferences file back.
    prefs = m.read(PERSONAL / "preferences.json")
    return digest(json.dumps(prefs, sort_keys=True, separators=(",", ":")).encode())


def snapshot(host, old):
    raw = saved(RUNNER)
    prior = previous(host)
    if prior:
        need = sum(p.stat().st_size for p in prior.rglob("*") if p.is_file())
        check(
            shutil.disk_usage(PERSONAL).free >= need + preflight()["required_bytes"],
            "Insufficient backup space",
        )
    BACKUPS.mkdir(mode=0o700, exist_ok=True)
    dest = BACKUPS / uuid4().hex
    dest.mkdir(mode=0o700)
    info = dict(
        host=host,
        target=VERSION,
        previous=old,
        at=m.stamp(),
        status="prepared",
        runner=digest(raw) if raw else None,
        preferences=preferences_digest(),
        backup=dest.name,
        session_saved=(ROOT / "garmin/session/garmin_tokens.json").is_file(),
        package=tree_hash(HERE),
        zip_digest=os.environ.get("MEW_ZIP_SHA256"),
        job=digest(JOB.read_bytes()) if JOB.is_file() else None,
    )
    if raw:
        storage.replace(dest / "runner.json", raw)
        copy = (dest / "runner.json").read_bytes()
        check(copy == raw, "Invalid backup")
        compatible(copy)
    if prior:
        info["files"] = tree_hash(prior)
        shutil.copytree(prior, dest / "program", symlinks=True, ignore=shutil.ignore_patterns("__pycache__"))
        check(tree_hash(dest / "program") == info["files"], "Invalid program backup")
    if host == "claude" and prior:
        info["entry"] = dict(
            command=m.read(CONFIG)["mcpServers"][KEY]["command"], args=[str(prior / "main.cjs")]
        )
    for path in (JOB, WORKER / "owner.json", PERSONAL / "installations.json", JOURNAL):
        if path.is_file():
            storage.replace(dest / path.name, path.read_bytes())
    if (WORKER / "runner.py").is_symlink():
        info["worker"] = os.readlink(WORKER / "runner.py")
    m.write(dest / "snapshot.json", info)
    return info


def mark(info, status, reason=None):
    info.update(status=status, updated=m.stamp())
    if reason:
        info["reason"] = reason
    host = info["host"]
    dest = BACKUPS / info["backup"]
    m.write(dest / "snapshot.json", info)
    with m.edit(JOURNAL) as data:
        data["schema"] = m.SCHEMA
        data.setdefault("hosts", {})[host] = {k: v for k, v in info.items() if k != "entry"}


def prune(root):
    backups = root / "backups"
    if not backups.is_dir():
        return
    done = []
    for folder in backups.iterdir():
        if not re.fullmatch("[0-9a-f]{32}", folder.name) or folder.is_symlink():
            continue
        row = m.read(folder / "snapshot.json")
        if row.get("status") == "verified":
            done.append((row["updated"], folder))
    for _, folder in sorted(done, reverse=True)[3:]:
        shutil.rmtree(folder)


def verify_data(info):
    if "preferences" in info:
        check(info["preferences"] == preferences_digest(),
              "Runner preferences changed during installation. Review the latest settings and retry.")
    check(
        not info.get("session_saved") or (ROOT / "garmin/session/garmin_tokens.json").is_file(),
        "Garmin connection settings are missing",
    )
    raw = saved(RUNNER)
    check((digest(raw) if raw is not None else None) == info["runner"], "Runner changed during installation")
    if raw:
        compatible(raw)
    check((digest(JOB.read_bytes()) if JOB.is_file() else None) == info["job"], "Morning schedule changed")


def restore_registration(info):
    host = info["host"]
    dest = BACKUPS / info["backup"]
    prior = dest / "program"
    if info["previous"]:
        check(tree_hash(prior) == info["files"], "Recovery copy changed")
    if host == "claude":
        cfg = m.read(CONFIG)
        servers = cfg.setdefault("mcpServers", {})
        current = previous(host)
        if current:
            check(
                identify(host, current) in (info["previous"], info["target"]), "Claude registration changed"
            )
        if info.get("entry"):
            old = Path(info["entry"]["args"][0]).parent
            check(old.parent == ROOT / "runtime", "Unknown recovery destination")
            if not old.exists():
                shutil.copytree(prior, old)
            servers[KEY] = info["entry"]
        else:
            servers.pop(KEY, None)
        if CONFIG.is_file() or servers:
            m.write(CONFIG, cfg)
    else:
        folder = HOST_DIRS[host]
        if folder.exists():
            check(
                identify(host, previous(host)) in (info["previous"], info["target"]), "Installation changed"
            )
            folder.rename(dest / ("failed-" + uuid4().hex))
        if info["previous"]:
            shutil.copytree(prior, folder)
        if host == "codex":
            cli = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"
            if info["previous"]:
                subprocess.run(
                    [cli if Path(cli).exists() else "codex", "plugin", "add", "coach-mew@run-with-mew"],
                    check=True,
                    timeout=40,
                    capture_output=True,
                )
    if info.get("worker"):
        link = WORKER / ("restore-" + uuid4().hex)
        link.symlink_to(info["worker"])
        os.replace(link, WORKER / "runner.py")
    if (dest / "owner.json").exists():
        storage.replace(WORKER / "owner.json", (dest / "owner.json").read_bytes())
    check(identify(host, previous(host)) == info["previous"], "Previous version could not be restored")


def recover(info, verify):
    dest = BACKUPS / info["backup"]
    try:
        # A rollback restores program files only. Protect the preferences that
        # actually exist at rollback start and retain the original digest for audit.
        latest = preferences_digest()
        changed = info.get("preferences", latest) != latest
        raw = saved(RUNNER)
        if (digest(raw) if raw is not None else None) != info["runner"]:
            if raw is not None:
                storage.replace(dest / ("conflict-" + uuid4().hex + ".json"), raw)
                # The migration never overwrites runner.json. Any differing bytes are concurrent.
                raise CoachError("Concurrent changes require review")
            if info["runner"]:
                backup = storage.archive_file(dest).read_bytes()
                check(digest(backup) == info["runner"], "Recovery backup changed")
                compatible(backup)
                storage.replace(RUNNER, backup)
        restore_registration(info)
        verify_data(dict(info, preferences=latest))
        if info["previous"]:
            verify(info["previous"])
        mark(info, "restored", "preferences_changed" if changed else "installation_failed")
        m.record(
            PERSONAL,
            info["host"],
            installed=info["previous"],
            removed=not info["previous"],
            status="restored",
        )
    except Exception:
        mark(info, "needs_repair", "conflict_or_restore_failed")
        raise CoachError("Repair required. Retained both states in " + str(dest)) from None


def command(node, script, args, host, nested):
    env = dict(os.environ, MEW_INSTALL_CHILD="1", MARATHON_COACH_HOST=host)

    def run(*params):
        return subprocess.run([node, str(script), *params], capture_output=True, env=env, timeout=160)

    def verify(version):
        result = run("check", "--json") if nested else run("doctor", host)
        check(result.returncode == 0, "Installed server probe failed")
        row = json.loads(result.stdout)
        if nested:
            check(row["version"] == version, "Claude verification failed")
        else:
            row = row["hosts"][host]
            check(
                row.get("registration") == "verified" and row.get("installed_version") == version,
                "Registration failed",
            )

    preflight()
    current = previous(host)
    old = identify(host, current)
    loaded = m.installed(PERSONAL).get(host, {}).get("loaded")
    check(
        all(not version or version_number(version) <= version_number(VERSION) for version in (old, loaded)),
        "Refusing downgrade",
    )
    if "--from-entry" in args:
        check(
            current
            and (current / "main.cjs").resolve() == Path(args[args.index("--from-entry") + 1]).resolve(),
            "Claude 已切換安裝版本。請重開後重新檢查。",
        )
    prior = m.read(JOURNAL).get("hosts", {}).get(host, {})
    check(prior.get("status") != "needs_repair", "Resolve the earlier installation conflict first")
    m.require_writable(PERSONAL, resuming=host)
    info = None
    if prior.get("status") in ("prepared", "switching"):
        name = prior["backup"]
        check(re.fullmatch("[0-9a-f]{32}", name), "Invalid migration record")
        info = m.read(BACKUPS / name / "snapshot.json")
        check(info.get("host") == host and info.get("backup") == name, "Invalid recovery record")
        if "preferences" in info and preferences_digest() != info["preferences"]:
            recover(info, verify)
            raise CoachError("Earlier upgrade restored. Review the latest preferences before retrying.")
        verify_data(info)
        if info["target"] != VERSION or info["package"] != tree_hash(HERE):
            recover(info, verify)
            raise CoachError("Earlier upgrade restored. Recheck the selected release.")
    if not info:
        info = snapshot(host, old)
        mark(info, "prepared")
    mark(info, "switching")
    try:
        result = run(*args)
        if result.returncode:
            raise CoachError("Installation failed. " + result.stderr.decode(errors="replace")[:240])
        verify(VERSION)
        verify_data(info)
        check(identify(host, previous(host)) == VERSION, "Package version mismatch")
        m.record(
            PERSONAL, host, installed=VERSION, method="zip", status="restart_required", checked_at=m.stamp()
        )
        mark(info, "restart_required")
        print("Verified " + host + " " + VERSION + ". Restart to confirm activation.")
    except Exception:
        recover(info, verify)
        raise


def main():
    os.umask(0o077)
    action = sys.argv[1]
    if action == "loaded":
        host=sys.argv[2]
        m.launched(HERE, host, VERSION)
        if os.environ.get("MEW_PROBE") == "1":
            return
        import workspace_state
        hosts = m.installed(PERSONAL)
        blocked = workspace_state.required_updates(PERSONAL, hosts)
        resume = ((RUNNER.is_file() or JOB.is_file()) and (WORKER/'owner.json').exists()
                  and hosts.get(host,{}).get('status')=='active')
        # A manually started old program may never have reported its version.
        # Protect existing data at real startup, before even the first role choice.
        protect = blocked or (not (PERSONAL / "format.json").exists() and (
            RUNNER.exists() or sum(not row.get("removed") for row in hosts.values()) > 1
        ))
        if protect or resume:
            import daily
            lease=ROOT/'garmin/operation.lock'
            lease.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            with lease.open('a') as handle:
                try:
                    fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:
                    check(not protect, "Protection pending. Close old apps and restart Coach Mew after sync.")
                    return
                if protect:
                    # Pre-ledger apps never reported their running version. Replacing only
                    # their files is not evidence that the process has restarted.
                    for name, action in blocked.items():
                        row = hosts[name]
                        if action == "update" and name in m.HOSTS and row.get("installed") and not row.get("loaded"):
                            m.record(PERSONAL, name, installed=row["installed"], restart_pending=True)
                    workspace_state.protect_legacy(RUNNER)
                if not resume or workspace_state.required_updates(PERSONAL):
                    return
                m.require_writable(PERSONAL)
                workspace_state.access(PERSONAL,write=True)
                if JOB.is_file():
                    daily.refresh_calendar(RUNNER, JOB)
                else:
                    daily.resume_legacy(RUNNER)
        return
    if action == "removed":
        m.record(PERSONAL, sys.argv[2], removed=True, status="removed")
        return
    node, script, host, *args = sys.argv[2:]
    check(host in m.HOSTS, "Unknown installer host")
    PERSONAL.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = ROOT / "garmin/operation.lock"
    lock.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with lock.open("a") as lease:
        try:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise CoachError(
                "Finish other operations first. If using an older updater, install from the verified ZIP."
            )
        if "MEW_REQUEST_REVISION" in os.environ:
            import platform_policy
            platform_policy.request(PERSONAL, "apply_coach_update", {})
        command(node, Path(script), args, host, action == "nested")


if __name__ == "__main__":
    try:
        main()
    except CoachError as error:
        sys.exit(str(error))
    except Exception:
        sys.exit("Installation could not be verified. Check the local recovery status.")
