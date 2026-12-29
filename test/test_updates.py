"""Exercise both install routes in a temporary home with synthetic release responses."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from test_publication import runner

updates = runner.updates
ROOT = Path(__file__).resolve().parents[1]
REPO = 'fixture-owner/marathon-coach'
VERSION = json.loads((ROOT / 'manifest.json').read_bytes())['version']
NEW = '.'.join([*VERSION.split('.')[:2], str(int(VERSION.split('.')[2]) + 1)])
ASSET = f'coach-mew-desktop-v{NEW}.zip'


class UpdateTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.support = self.home / 'Library/Application Support/MarathonCoach'
        self.config = self.support.parent / 'Claude/claude_desktop_config.json'
        self.config.parent.mkdir(parents=True)
        self.config.write_text(json.dumps(dict(mcpServers={'other': {'command':'keep'}})))
        self.node = shutil.which('node')
        env = patch.dict(os.environ, HOME=str(self.home), MARATHON_COACH_NODE=self.node)
        env.start()
        self.addCleanup(env.stop)
        self.checkout = self.home / 'extension'
        with ZipFile(ROOT / 'dist' / f'marathon-coach-v{VERSION}.mcpb') as package:
            package.extractall(self.checkout)
        mf = self.checkout / 'manifest.json'
        manifest = json.loads(mf.read_bytes())
        manifest['repository'] = dict(type='git', url='https://github.com/' + REPO + '.git')
        mf.write_text(json.dumps(manifest))
        data = io.BytesIO()
        with ZipFile(data, 'w', ZIP_DEFLATED) as package:
            for item in self.checkout.rglob('*'):
                if item.is_file():
                    body = json.dumps(dict(manifest, version=NEW)).encode() if item == mf else item.read_bytes()
                    package.writestr('plugins/coach-mew/' + item.relative_to(self.checkout).as_posix(), body)
        self.data = data.getvalue()
        self.url = f'https://github.com/{REPO}/releases/download/v{NEW}/{ASSET}'
        self.release = dict(tag_name='v' + NEW, draft=False, prerelease=False, body='改善週報。',
                            assets=[dict(name=ASSET, state='uploaded', size=len(self.data),
                                         browser_download_url=self.url, digest='sha256:' + hashlib.sha256(self.data).hexdigest())])
        self.plist = self.home / 'Library/LaunchAgents/org.marathoncoach.daily.plist'
        self.worker = self.support / 'personal/daily-worker/runner.py'
        self.plan = runner.Plan(self.support / 'personal/runner.json')
        self.plan.s.update(availability='週一與週六', method=dict(source='自訂方法'), auto=False,
                           sessions={'m': dict(id='m', name='輕鬆跑', date='2026-12-28', removed=False,
                                               steps=[dict(kind='run', value=1500, unit='seconds')])})
        self.plan.save()

    def download(self, url, limit):
        if url == f'https://api.github.com/repos/{REPO}/releases/latest':
            return json.dumps(self.release).encode()
        self.assertEqual(url, self.url)
        return self.data

    def configured_entry(self):
        config = json.loads(self.config.read_bytes())
        self.assertEqual(config['mcpServers']['other'], {'command':'keep'})
        return Path(config['mcpServers'][updates.BUNDLE_ID]['args'][0])

    def test_zip_only_release_updates_script_installs_and_guides_legacy_extensions(self):
        asset = ASSET
        with patch.object(updates, 'download', self.download):
            self.assertEqual(updates.latest(self.checkout / 'server')['asset'], asset)
            with patch.object(updates.subprocess, 'run') as launch:
                legacy = updates.apply(NEW, self.checkout / 'server')
                self.assertEqual(legacy['status'], 'manual_install_required')
                self.assertTrue(Path(legacy['file']).is_file())
                launch.assert_not_called()
            old_entry = self.install()
            result = updates.apply(NEW, old_entry.parent)
            self.assertEqual(result['status'], 'restart_required')
            self.assertEqual(self.handshake(self.configured_entry()), NEW)

    def test_desktop_hosts_select_the_zip_for_their_own_installer(self):
        asset = f'coach-mew-desktop-v{NEW}.zip'
        url = self.url.replace(ASSET, asset)
        self.release['assets'].append(dict(self.release['assets'][0], name=f'marathon-coach-v{NEW}.mcpb'))
        for host in ('codex', 'antigravity'):
            with self.subTest(host=host), patch.dict(os.environ, MARATHON_COACH_HOST=host), \
                    patch.object(updates, 'download', self.download), patch.object(updates.subprocess, 'run') as open_app:
                self.assertEqual(updates.latest(self.checkout / 'server')['asset'], asset)
                result = updates.apply(NEW, self.checkout / 'server')
                self.assertEqual((result['status'], result['host'], result['url']),
                                 ('manual_install_required', host, url))
                open_app.assert_not_called()

    def test_removing_claude_preserves_the_other_hosts_worker(self):
        self.seed_legacy_worker(True)
        self.install()
        plugin = self.home / 'another host'
        shutil.copytree(self.checkout, plugin)
        with patch.dict(os.environ, MARATHON_COACH_HOST='antigravity'):
            runner.daily.install_worker(self.worker.parent, plugin / 'server')
            result = runner.daily.set_schedule(self.plan, {'initial_setup': True})
            self.assertEqual(result['chat_delivery'], 'local_history_only')
            self.assertNotIn('chat_task', result)
        removed = runner.daily.uninstall_script_schedule(self.plan, {'source': str(self.configured_entry().parent)})
        self.assertEqual(removed['status'], 'shared_schedule_retained')
        self.assertTrue(self.plist.is_file())

    def seed_legacy_worker(self, enabled):
        self.plan.s['daily'] = dict(enabled=enabled, hour=6, minute=15, timezone='Mac local')
        self.plan.save()
        self.worker.parent.mkdir()
        self.worker.write_text('# old background program\n')
        if enabled:
            self.plist.parent.mkdir(parents=True)
            self.plist.write_bytes(plistlib.dumps(dict(Label=runner.daily.LABEL,
                StartCalendarInterval=dict(Hour=6, Minute=15),
                ProgramArguments=[sys.executable, '-I', str(self.worker), 'daily_tick'])))

    def install(self):
        subprocess.run([self.node, str(self.checkout / 'scripts/install.cjs'), 'install'],
                       check=True, capture_output=True)
        return self.configured_entry()

    def morning(self, entry, when, op):
        # Start a new process for every scheduler call, including the installed worker path.
        # The release API and clock are simulated. Locks, persisted state and code come from the installed version.
        script = """
import json, sys
from pathlib import Path
from datetime import datetime
from unittest.mock import patch
sys.path.insert(0, str(Path(sys.argv[1]).resolve().parent))
import runner
clock = datetime.fromisoformat(sys.argv[2])
with patch.object(runner, 'datetime') as time, patch.object(runner.updates, 'download', return_value=sys.stdin.buffer.read()):
    time.now.return_value.astimezone.return_value = clock
    print(json.dumps(runner.main(sys.argv[3], {})))
"""
        # Simulate the same caller identity that the Claude MCP launcher supplies.
        env = os.environ.copy()
        if op == "morning_briefing":
            env["MARATHON_COACH_HOST"] = "claude"
        result = subprocess.run([sys.executable, '-I', '-c', script, str(entry), when, op], env=env,
                                input=json.dumps(self.release).encode(), capture_output=True, check=True)
        return json.loads(result.stdout)

    def mcp(self, entry, method, params):
        request = dict(jsonrpc='2.0', id=1, method=method, params=params)
        r = subprocess.run([self.node, str(entry)], input=json.dumps(request) + '\n',
                           text=True, capture_output=True, check=True)
        return json.loads(r.stdout)['result']

    def handshake(self, entry):
        return self.mcp(entry, 'initialize', {})['serverInfo']['version']

    def tool(self, entry, name, expect_error=False, **args):
        result = self.mcp(entry, 'tools/call', {'name':name, 'arguments':args})
        self.assertEqual(bool(result.get('isError')), expect_error, result)
        return json.loads(result['content'][0]['text'])

    def test_script_upgrade_then_one_monday_briefing_at_custom_time(self):
        # Only the fixture's old runtime substitutes the network transport. The normal MCP,
        # installer, verified new bundle, and its restarted server are exercised end to end.
        (self.home / 'release.json').write_text(json.dumps(self.release))
        (self.home / ASSET).write_bytes(self.data)
        fixture_transport = '''
def download(url, limit):
    if url == 'https://api.github.com/repos/fixture-owner/marathon-coach/releases/latest':
        return (Path.home() / 'release.json').read_bytes()
    return (Path.home() / url.rsplit('/', 1)[1]).read_bytes()
'''
        with (self.checkout / 'server/updates.py').open('a') as source:
            source.write(fixture_transport)
        old = self.install()
        self.seed_legacy_worker(True)
        job = self.plist.read_bytes()
        # The installer registers a pending restart. A real MCP launch confirms the version.
        self.assertEqual(self.handshake(old), VERSION)
        first = self.morning(old, '2026-12-01T06:15:00+08:00', 'morning_briefing')
        self.assertEqual(first['message']['release']['summary'],'改善週報。')
        # Simulate another scheduler polling before the configured time.
        earlier = self.morning(old, '2026-12-28T06:14:00+08:00', 'morning_briefing')
        self.assertEqual(earlier['status'], 'not_due')
        before = self.plan.path.read_bytes()
        checked = self.tool(old, 'check_coach_update')
        self.assertEqual((checked['status'], checked['latest']), ('available', NEW))
        result = self.tool(old, 'apply_coach_update', version=NEW)
        self.assertEqual(result['status'], 'restart_required', result)
        stale = self.tool(old, 'apply_coach_update', expect_error=True, version=NEW)
        self.assertEqual(stale['status'], 'blocked')
        self.assertIn('切換安裝版本', stale['message'])
        active = self.configured_entry()
        self.assertNotEqual(old, active)
        self.assertEqual(self.handshake(active), NEW)
        self.assertEqual(self.plan.path.read_bytes(), before)
        self.assertEqual(self.plist.read_bytes(), job)
        self.assertEqual(json.loads(self.worker.resolve().with_name('manifest.json').read_bytes())['version'], NEW)
        when = '2026-12-28T06:15:00+08:00'
        self.assertEqual(self.morning(self.worker, when, 'daily_tick')['status'], 'ready')
        monday = self.morning(active, when, 'morning_briefing')
        self.assertEqual(monday['status'], 'ready')
        self.assertTrue(monday['includes_week'])
        self.assertEqual(len(monday['message']['schedule']), 7)
        self.assertEqual(monday['message']['schedule'][0]['session']['name'],'輕鬆跑')
        self.assertNotIn('release', monday['message'])
        pending = self.morning(active, when, 'morning_briefing')
        self.assertEqual(pending['status'], 'delivery_pending')
        self.assertEqual(pending['message'], monday['message'])
        self.tool(active,'confirm_briefing_delivery', date=monday['date'], delivery_id=monday['delivery_id'],
                  evidence='host_receipt')
        again = self.morning(active, when, 'morning_briefing')
        self.assertEqual(again, {'status':'already_reported', 'date':'2026-12-28'})
        self.assertEqual(len(list(self.plist.parent.glob('*.plist'))), 1)
        kept = runner.Plan(self.plan.path).s
        self.assertEqual(kept['briefings']['2026-12-28'], monday['message'])
        for key in ('availability', 'method', 'auto', 'sessions'):
            self.assertEqual(kept[key], self.plan.s[key])
        self.assertEqual(kept['daily'],dict(self.plan.s['daily'],background_sync=True))

    def test_notice_once_and_chat_before_worker_keeps_archived_message(self):
        entry = self.checkout / 'server/main.cjs'
        self.seed_legacy_worker(True)
        when = '2026-12-01T06:15:00+08:00'
        notice = self.morning(entry, when, 'morning_briefing')['message']
        self.morning(entry, when, 'daily_tick')
        next_day = self.morning(entry, '2026-12-28T06:15:00+08:00', 'morning_briefing')
        self.assertIn('改善週報',notice['release']['summary'])
        self.assertNotIn('release',next_day['message'])
        self.assertEqual(runner.Plan(self.plan.path).s['briefings']['2026-12-01'], notice)

    def test_only_mcpb_for_new_release_is_rejected(self):
        legacy = f'marathon-coach-v{NEW}.mcpb'
        self.release['assets'][0].update(name=legacy, browser_download_url=self.url.replace(ASSET, legacy))
        self.seed_legacy_worker(False)
        config = self.config.read_bytes()
        before = self.plan.path.read_bytes()
        with patch.object(updates, 'download', self.download), patch.object(updates.subprocess, 'run') as opener:
            self.assertEqual(updates.apply(NEW, self.checkout / 'server')['status'], 'unavailable')
            self.assertFalse((self.support / 'updates' / legacy).exists())
            opener.assert_not_called()
        entry = self.checkout / 'server/main.cjs'
        self.assertFalse(self.plist.exists())
        self.assertFalse(self.worker.is_symlink())
        self.assertEqual(self.config.read_bytes(), config)
        self.assertEqual(self.plan.path.read_bytes(), before)
        self.assertEqual(self.morning(entry, '2026-12-28T06:15:00+08:00', 'morning_briefing')['status'], 'disabled')

    def test_085_extension_activation_with_two_chat_tasks_and_one_worker(self):
        legacy = self.home / 'original extension'
        with ZipFile(ROOT / 'test/fixtures/marathon-coach-v0.8.5.mcpb') as package:
            package.extractall(legacy)
        # Run the old release's configuration code, substituting only macOS job registration.
        script = """
import json, sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
import runner
with patch('daily.subprocess.run') as launch:
    launch.return_value.returncode = 0
    result = runner.main('set_daily_sync', {'enabled':True, 'hour':6, 'minute':15})
    assert result['enabled']
"""
        subprocess.run([sys.executable, '-I', '-c', script, str(legacy / 'server')], check=True, capture_output=True)
        self.assertFalse(self.worker.is_symlink())
        before = self.plist.read_bytes()
        plan_bytes = self.plan.path.read_bytes()
        entry = self.checkout / 'server/main.cjs'
        self.assertEqual(self.handshake(entry), VERSION)
        self.assertTrue(self.worker.is_symlink())
        self.assertEqual(self.plist.read_bytes(), before)
        # Before the first scheduled write the wire format closes the legacy write path.
        snapshot = self.plan.path.parent / 'quarantine' / (hashlib.sha256(plan_bytes).hexdigest() + '.snapshot')
        self.assertEqual(snapshot.read_bytes(), plan_bytes)
        self.assertEqual(runner.storage.load(self.plan.path), dict(runner.storage.decode(plan_bytes), schema_version=2))
        self.assertFalse((self.plan.path.parent / 'format.json').exists())
        when = '2026-12-28T06:15:00+08:00'
        with ThreadPoolExecutor(max_workers=3) as pool:
            tick = pool.submit(self.morning, self.worker, when, 'daily_tick')
            tasks = [pool.submit(self.morning, entry, when, 'morning_briefing') for _ in range(2)]
            self.assertEqual(tick.result()['status'], 'ready')
            results = [task.result() for task in tasks]
        self.assertCountEqual([r['status'] for r in results], ['ready', 'delivery_pending'])
        chat = next(r for r in results if r['status'] == 'ready')
        self.assertTrue(chat['includes_week'])
        self.assertEqual(runner.Plan(self.plan.path).s['briefings'], {'2026-12-28':chat['message']})

    def test_uninstall_stops_owned_schedule_and_preserves_runner(self):
        self.seed_legacy_worker(True)
        self.install()
        # In this temporary checkout only, substitute the macOS job manager.
        with (self.checkout / 'server/daily.py').open('a') as f:
            f.write("\nfrom unittest.mock import Mock\nsubprocess = Mock()\nsubprocess.run.return_value.returncode = 0\n")
        result=subprocess.run([self.node,str(self.checkout/'scripts/install.cjs'),'uninstall'],
                              check=True,capture_output=True,text=True)
        self.assertIn('Cowork',result.stdout)
        state=runner.Plan(self.plan.path).s
        self.assertFalse(state['daily']['enabled'])
        self.assertEqual(state['availability'],self.plan.s['availability'])
        self.assertFalse(self.plist.exists())
        self.assertEqual(json.loads(self.config.read_text())['mcpServers'],{'other':{'command':'keep'}})
        self.assertEqual(self.morning(self.worker,'2026-12-28T08:00:00+08:00','daily_tick')['status'],'disabled')

    def test_worker_retires_when_bundle_disappears(self):
        self.seed_legacy_worker(True)
        self.handshake(self.checkout/'server/main.cjs')
        self.checkout.rename(self.home/'removed')
        script = """
import sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(sys.argv[1]).resolve().parent))
import runner
with patch('daily.subprocess.run') as launch, patch('runner.connect') as connect:
    assert runner.main('daily_tick', {})['status'] == 'disabled'
    connect.assert_not_called()
    launch.assert_called_once()
"""
        subprocess.run([sys.executable,'-I','-c',script,str(self.worker)],capture_output=True,check=True)
        self.assertFalse(self.plist.exists())
        self.assertFalse(runner.Plan(self.plan.path).s['daily']['enabled'])

    def test_update_rejects_names_with_path_or_control_characters(self):
        for name in ('MANIFEST.json', 'server/MAIN.cjs', '../escape', '/absolute', 'server/../escape', 'C:/escape', 'server/name:part',
                     'server/name\\part', 'server/name\npart'):
            with self.subTest(name=name):
                archive = io.BytesIO(self.data)
                with ZipFile(archive, 'a') as package:
                    package.writestr('plugins/coach-mew/' + name if name in ('MANIFEST.json', 'server/MAIN.cjs') else name, b'fixture')
                archive.seek(0)
                with ZipFile(archive) as package, self.assertRaises(runner.CoachError):
                    updates.verify_bundle(package, dict(latest=NEW, repository=REPO, asset=ASSET))

    def test_wrong_hash_or_changed_release_leaves_config_and_worker_intact(self):
        entry = self.install()
        self.seed_legacy_worker(True)
        before = (self.config.read_bytes(), self.worker.read_bytes(), self.plist.read_bytes())
        with patch.object(updates, 'download', self.download):
            with self.assertRaisesRegex(runner.CoachError, '版本已變更'):
                updates.apply(VERSION, entry.parent)
            self.release['assets'][0]['digest'] = 'sha256:' + '0' * 64
            with self.assertRaisesRegex(runner.CoachError, 'SHA-256'):
                updates.apply(NEW, entry.parent)
        self.assertEqual(before, (self.config.read_bytes(), self.worker.read_bytes(), self.plist.read_bytes()))
