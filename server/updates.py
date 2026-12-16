"""Update this extension from the public GitHub repository named in its manifest."""
import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import BadZipFile, ZipFile

from publish import CoachError, check

SERVER = Path(__file__).resolve().parent
BUNDLE_ID = 'marathon-coach-demo'
REPO = re.compile(r'https://github\.com/([A-Za-z0-9-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?\Z')
VERSION = re.compile(r'(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}\Z')
MAX_BUNDLE = 16 * 1024 * 1024


def manifest_path(server):
    local = server / 'manifest.json'
    return local if local.is_file() else server.parent / 'manifest.json'


def repository(manifest):
    source = manifest.get('repository') or {}
    match = REPO.fullmatch(source.get('url', '')) if isinstance(source, dict) else None
    if match and match[1].split('/')[1] not in ('.', '..'):
        return match[1]


def version_number(value):
    check(isinstance(value, str) and VERSION.fullmatch(value), '版本格式無法辨識。')
    return tuple(map(int, value.split('.')))


class ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if url.scheme != 'https' or url.netloc not in (
                'github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com'):
            raise CoachError('更新來源重新導向至無法辨識的網址。')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url, limit):
    request = Request(url, headers={'User-Agent': 'MarathonCoach-Updater', 'Accept':
                      'application/vnd.github+json' if url.startswith('https://api.github.com/') else 'application/octet-stream'})
    with build_opener(ReleaseRedirect()).open(request, timeout=6) as response:
        data = response.read(limit + 1)
    check(len(data) <= limit, '更新檔案超過大小限制。')
    return data


def latest(server=None):
    manifest = json.loads(manifest_path(server or SERVER).read_bytes())
    current = manifest['version']
    repo = repository(manifest)
    base = dict(current=current, repository=repo)
    if not repo:
        return dict(base, status='source_unconfigured', message='此開發版尚未指定發行用的 GitHub repository。')
    try:
        raw = download(f'https://api.github.com/repos/{repo}/releases/latest', 512 * 1024)
        release = json.loads(raw)
        tag = release['tag_name']
        check(isinstance(tag, str) and tag.startswith('v') and not release['draft'] and not release['prerelease'],
              '無法使用此發行版本。')
        version = tag[1:]
        if version_number(version) <= version_number(current):
            return dict(base, status='up_to_date', latest=version)
        host = os.environ.get('MARATHON_COACH_HOST')
        name = f'coach-mew-desktop-v{version}.zip'
        if host not in ('codex', 'antigravity') and not any(a.get('name') == name for a in release['assets']):
            name = f'marathon-coach-v{version}.mcpb'  # Releases before the shared ZIP.
        url = f'https://github.com/{repo}/releases/download/{tag}/{name}'
        assets = [a for a in release['assets'] if a.get('name') == name and a.get('state') == 'uploaded']
        check(len(assets) == 1, '此版本尚無可用的安裝包。')
        asset = assets[0]
        check(asset['browser_download_url'] == url and type(asset['size']) is int
              and 0 < asset['size'] <= MAX_BUNDLE and re.fullmatch(r'sha256:[0-9a-f]{64}', asset.get('digest') or ''),
              '安裝包的網址、大小或 SHA-256 資料不完整。')
        notes = ' '.join((release.get('body') or release.get('name') or '').split())[:320]
        return dict(base, status='available', latest=version, summary=notes, asset=name, url=url,
                    size=asset['size'], digest=asset['digest'])
    except HTTPError as err:
        if err.code == 404:
            return dict(base, status='no_release', message='目前查不到此來源的公開正式版。')
    except CoachError as err:
        return dict(base, status='unavailable', message=str(err))
    except (HTTPException, URLError, OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return dict(base, status='unavailable', message='這次無法取得 GitHub Releases 更新資訊。')


def monthly_notice(plan, day):
    """Reserve the local first-of-month check under the shared runner lock."""
    month = day.strftime('%Y-%m')
    if day.day != 1 or plan.s.get('release_check_month') == month:
        return None
    plan.s['release_check_month'] = month
    plan.s.pop('next_release_check', None)
    plan.save()
    release = latest()
    if release['status'] == 'available' and release['latest'] not in plan.s.get('release_notices', []):
        notice = dict(version=release['latest'], summary=release['summary'])
        plan.s['pending_release'] = notice
        plan.save()
        return notice
    if release['status'] == 'up_to_date' and plan.s.pop('pending_release', None):
        plan.save()
    return None


def pending_notice(plan):
    notice = plan.s.get('pending_release')
    if notice and notice['version'] not in plan.s.get('release_notices', []):
        current = json.loads(manifest_path(SERVER).read_bytes())['version']
        if version_number(notice['version']) > version_number(current):
            return notice


def confirm_notice(plan, args):
    version = args['version']
    check(args.get('evidence') in ('runner_acknowledged','host_receipt'), 'Delivery evidence required.')
    if version in plan.s.get('release_notices', []):
        return dict(status='already_confirmed')
    check((plan.s.get('pending_release') or {}).get('version') == version, 'Unknown release notice.')
    plan.s.setdefault('release_notices', []).append(version)
    del plan.s['pending_release']
    plan.save()
    return dict(status='confirmed')


def verify_bundle(package, release):
    names = package.namelist()
    prefix = 'plugins/coach-mew/' if release.get('asset', '').endswith('.zip') else ''
    check(len(names) == len({name.casefold() for name in names}) and len(names) <= 256 and prefix + 'manifest.json' in names,
          '更新包目錄無效。')
    total = 0
    for entry in package.infolist():
        parts = entry.filename.split('/')
        mode = entry.external_attr >> 16
        check(all(p not in ('', '.', '..') for p in parts)
              and not any(c in entry.filename for c in ('\\', ':', '\0'))
              and all(ord(c) >= 32 and ord(c) != 127 for c in entry.filename)
              and mode >> 12 in (0, 8), '更新包含無效的檔案路徑或類型。')
        total += entry.file_size
    check(total <= 64 * 1024 * 1024, '解壓縮後的更新包過大。')
    manifest = json.loads(package.read(prefix + 'manifest.json'))
    check(manifest.get('display_name') == 'Coach Mew' and manifest.get('name') == BUNDLE_ID and manifest.get('version') == release['latest']
          and repository(manifest) == release['repository'] and manifest['server']['entry_point'] == 'server/main.cjs'
          and prefix + 'server/main.cjs' in names and prefix + 'scripts/install.cjs' in names,
          '更新包與此擴充、版本或發行來源不符。')
    return prefix


def apply(version, server=None):
    server = server or SERVER
    release = latest(server)
    if release['status'] != 'available':
        return release
    check(release['latest'] == version, '公開版本已變更，請重新檢查版本。')
    host = os.environ.get('MARATHON_COACH_HOST')
    if host in ('codex', 'antigravity'):
        return dict(status='manual_install_required', host=host, version=version,
                    asset=release['asset'], url=release['url'], digest=release['digest'],
                    message='請下載新版 ZIP，依 README 在原應用程式安裝，再開新對話確認版本。')
    support = Path.home() / 'Library/Application Support/MarathonCoach'
    scripted = server.parent.resolve() == (support / 'runtime').resolve() and re.fullmatch('[0-9a-f]{64}', server.name)
    check(scripted or (server.name == 'server' and (server.parent / 'manifest.json').is_file()),
          '無法辨識原安裝方式。')
    folder = support / 'updates'
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        data = download(release['url'], release['size'])
        check(len(data) == release['size'] and 'sha256:' + hashlib.sha256(data).hexdigest() == release['digest'],
              '下載的安裝包與 GitHub SHA-256 不符。')
        with TemporaryDirectory(dir=folder) as tmp:
            tmp = Path(tmp)
            archive = tmp / release['asset']
            archive.write_bytes(data)
            with ZipFile(archive) as package:
                prefix = verify_bundle(package, release)
                if scripted:
                    package.extractall(tmp / 'source')
            if scripted:
                node = os.environ.get('MARATHON_COACH_NODE')
                check(node and Path(node).is_absolute(), '無法取得執行中的 Node.js。')
                result = subprocess.run([node, str(tmp / 'source' / prefix / 'scripts/install.cjs'), 'install',
                                         '--from-entry', str(server / 'main.cjs')], capture_output=True, timeout=40)
                check(result.returncode == 0, result.stderr.decode(errors='replace').strip()[:300] or '更新未完成。')
                return dict(status='restart_required', version=version, message='請完整退出並重開 Claude Desktop 以載入新版。')
            target = folder / release['asset']
            os.replace(archive, target)
            if prefix:
                return dict(status='manual_install_required', version=version, file=str(target),
                            message='請先在 Claude Extensions 移除舊擴充，再解壓縮 ZIP，執行 '
                            'node plugins/coach-mew/scripts/install.cjs install，完整重開 Claude。'
                            '課表和登入資料會保留，若有晨報排程請確認仍啟用。')
            result = subprocess.run(['/usr/bin/open', '-a', 'Claude', str(target)], capture_output=True, timeout=20)
            if result.returncode:
                return dict(status='manual_install_required', version=version, file=str(target),
                            message='請在 Claude Desktop 的 Extensions 選取已下載的安裝包。')
            return dict(status='awaiting_confirmation', version=version, file=str(target),
                        message='請在 Claude Desktop 確認安裝，再依提示重新開啟。')
    except CoachError:
        raise
    except (BadZipFile, HTTPException, KeyError, ValueError, TypeError, AttributeError, OSError, subprocess.SubprocessError) as err:
        raise CoachError('無法下載、驗證或開啟更新。請重新檢查目前版本。') from err
