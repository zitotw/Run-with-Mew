"""Switch the existing LaunchAgent's worker atomically, without rescheduling it."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

LABEL = 'org.marathoncoach.daily'
CATALOG = json.loads(Path(__file__).with_name('runtime-files.json').read_text())
FILES = ['runtime-files.json', *CATALOG['worker']]


def active_owners(folder):
    marker = folder / 'owner.json'
    if not marker.is_file():
        return {}
    saved = json.loads(marker.read_text())
    if isinstance(saved, str):  # Single-host releases stored only the Claude source path.
        saved = {'claude': saved}
    return {host: source for host, source in saved.items() if (Path(source) / 'main.cjs').is_file()}


def remove_script_owner(folder, source):
    """Unregister the Claude script without stopping another installed client's worker."""
    if not folder.is_dir():
        return False
    with (folder / 'worker.lock').open('a') as lock, TemporaryDirectory(dir=folder) as stage:
        fcntl.flock(lock, fcntl.LOCK_EX)
        owners = active_owners(folder)
        if source and owners.get('claude') == str(Path(source).resolve()):
            del owners['claude']
        marker = Path(stage) / 'owner.json'
        marker.write_text(json.dumps(owners))
        os.replace(marker, folder / 'owner.json')
        return bool(owners)


def worker_owner_removed(root):
    folder = root / 'daily-worker'
    # Only the detached worker needs to check the extension is still installed.
    if Path(__file__).resolve().parent.parent != folder.resolve():
        return False
    return not active_owners(folder)


def install_worker(folder, source):
    manifest = source / 'manifest.json'
    if not manifest.is_file():
        manifest = source.parent / 'manifest.json'
    parts = {name: (source / name).read_bytes() for name in FILES}
    parts['manifest.json'] = manifest.read_bytes()
    for notice in CATALOG['notices']:
        parts[notice] = (manifest.parent / notice).read_bytes()
    digest = hashlib.sha256()
    for name, data in parts.items():
        digest.update(name.encode() + b'\0' + data + b'\0')
    dest = folder / digest.hexdigest()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    entry = folder / 'runner.py'
    with (folder / 'worker.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with TemporaryDirectory(dir=folder) as stage:
            owners = active_owners(folder)
            owners[os.environ.get('MARATHON_COACH_HOST', 'claude')] = str(source.resolve())
            marker = Path(stage) / 'owner.json'
            marker.write_text(json.dumps(owners))
            os.replace(marker, folder / 'owner.json')
        if entry.is_symlink():
            active = entry.resolve().with_name('manifest.json')
            if active.is_file():
                def number(data):
                    return tuple(map(int, json.loads(data)['version'].split('.')))
                if number(active.read_bytes()) > number(parts['manifest.json']):
                    return
        with TemporaryDirectory(dir=folder) as stage:
            stage = Path(stage)
            if entry.is_symlink() and entry.resolve().parent == dest:
                return
            if not dest.exists():
                payload = stage / 'payload'
                payload.mkdir()
                for name, data in parts.items():
                    (payload / name).write_bytes(data)
                payload.rename(dest)
            link = stage / 'runner.py'
            link.symlink_to(dest.name + '/runner.py')
            os.replace(link, entry)


if __name__ == '__main__':
    os.umask(0o077)
    home = Path.home()
    if (home / 'Library/LaunchAgents' / (LABEL + '.plist')).is_file():
        install_worker(home / 'Library/Application Support/MarathonCoach/personal/daily-worker', Path(__file__).resolve().parent)
