"""Network-free tests exercise the pinned SDK boundary, never a real account."""
import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from garminconnect import GarminConnectAuthenticationError

path = Path(__file__).resolve().parents[1] / "server/garmin.py"
spec = importlib.util.spec_from_file_location("coach_garmin", path)
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)


class TestGarmin(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve() / "garmin"
        root.mkdir()
        locations = patch.multiple(g, ROOT=root, AUTH=root/"session", STATUS=root/"status.json",
                                   LOCK=root/"lock")
        import os
        language = patch.dict(os.environ, COACH_LOGIN_LANGUAGE='en')
        language.start()
        self.addCleanup(language.stop)
        locations.start()
        self.addCleanup(locations.stop)

    def test_login_mfa_and_disconnect(self):
        client = Mock(profile_id=17)
        def dump(folder):
            (Path(folder)/"garmin_tokens.json").write_text("synthetic")
        client.client.dump.side_effect = dump
        def login_client(email, password, prompt_mfa, retry_attempts):
            self.assertEqual((email, password, prompt_mfa()), ("fixture", "dummy", "000000"))
            return client
        with patch.object(g, "dialog", side_effect=["fixture","dummy","000000"]), patch("garminconnect.Garmin", side_effect=login_client):
            self.assertEqual(g.sdk_task("login")["status"], "connected")
        self.assertTrue(g.state()["session_saved"])
        self.assertEqual(g.main("disconnect_garmin")["status"], "disconnected")
        self.assertFalse(g.state()["session_saved"])
        self.assertEqual(g.main("get_latest_garmin_run")["status"], "not_connected")

    def test_sdk_read_filter_and_reduction(self):
        with patch("garminconnect.Garmin") as factory:
            api = factory.return_value
            api.profile_id = 17
            api.get_activities.return_value = [dict(startTimeLocal="2026-12-02 08:12:10",distance=7500,duration=2800,locationName="private")]
            actual = g.sdk_task("fetch")
            self.assertEqual(set(actual), {"source","status","start_local","distance_km","duration_seconds","checked_at"})
            self.assertEqual(actual["distance_km"], 7.5)
            self.assertEqual(actual["duration_seconds"], 2800)
            api.get_activities.assert_called_once_with(start=0,limit=1,activitytype="running")
            api.get_activities.return_value = []
            self.assertEqual(g.sdk_task("fetch")["status"], "no_runs")
            api.get_activities.return_value = [{"unexpected":"payload"}]
            self.assertEqual(g.sdk_task("fetch")["status"], "sync_failed")
            api.login.side_effect=GarminConnectAuthenticationError("private upstream message")
            denied=g.sdk_task("fetch")
            self.assertEqual(denied["status"],"authentication_required")
            self.assertNotIn("private",str(denied))

    def test_new_login_and_latest_run_both_require_the_bound_account(self):
        original = Mock(profile_id=73)
        g.bind_profile(original)
        g.AUTH.mkdir()
        saved = g.AUTH / 'garmin_tokens.json'
        saved.write_text('original-test-session')
        other = Mock(profile_id=29)
        other.client.dump.side_effect = lambda folder: (Path(folder)/saved.name).write_text('different-test-session')
        with patch.object(g, 'dialog', side_effect=['test','test']), patch('garminconnect.Garmin',return_value=other):
            self.assertEqual(g.sdk_task('login')['status'], 'blocked')
            self.assertEqual(g.sdk_task('fetch')['status'], 'blocked')
        self.assertEqual(saved.read_text(), 'original-test-session')
        other.get_activities.assert_not_called()

    def test_normal_and_mfa_login_with_guarded_sdk_transport(self):
        import json
        import requests
        from urllib.parse import urlsplit
        from garminconnect import client
        for mfa in (False, True):
            with self.subTest(mfa=mfa):
                visited = []
                def answer(adapter, request, *, visited=visited, mfa=mfa, **kwargs):
                    path = urlsplit(request.url).path
                    visited.append(path)
                    if path.endswith('/api/login') and mfa:
                        data = {'responseStatus':{'type':'MFA_REQUIRED'}, 'customerMfaInfo':{'mfaLastMethodUsed':'email'}}
                    elif path.endswith(('/api/login','/mfa/verifyCode')):
                        data = {'responseStatus':{'type':'SUCCESSFUL'}, 'serviceTicketId':'fixture'}
                    elif path.endswith('/oauth/token'):
                        data = {'access_token':'fixture-access', 'refresh_token':'fixture-refresh'}
                    elif path.endswith('/socialProfile'):
                        data = {'profileId':73,'displayName':'fixture'}
                    else:
                        self.assertIn('user-settings', path)
                        data = {'userData':{'measurementSystem':'metric'}}
                    reply = requests.Response()
                    reply.status_code, reply.url, reply.request = 200, request.url, request
                    reply._content = json.dumps(data).encode()
                    return reply
                with patch.object(requests.adapters.HTTPAdapter,'send',answer), patch.object(
                        g,'dialog',side_effect=['synthetic','synthetic']+(['000000'] if mfa else [])):
                    g.login()
                    self.assertEqual(g.state()['status'],'connected',visited)
                self.assertEqual(any('/mfa/' in url for url in visited),mfa)
                self.assertIn('/di-oauth2-service/oauth/token', visited)
                self.assertFalse(client.HAS_CFFI)

    def test_only_garmin_destinations_pass_the_transport_guard(self):
        import requests
        from garminconnect import client
        g.guarded_sdk()
        with patch.object(requests.Session,'send') as send, client.requests.Session() as session:
            session.get('https://sso.garmin.com/login')
            self.assertEqual(send.call_count,1)
            with self.assertRaises(g.CoachError):
                session.get('https://example.org/')
            self.assertEqual(send.call_count,1)

    def test_dependency_change_rebuilds_and_failed_install_is_retryable(self):
        lock = g.ROOT / 'garmin.lock'
        lock.write_text('one')
        def build(args, **kwargs):
            if 'venv' in args:
                python = Path(args[-1])/'bin/python'
                python.parent.mkdir(parents=True,exist_ok=True)
                python.touch()
            if 'install' in args:
                self.assertIn('--require-hashes',args)
            return Mock(returncode=0)
        with patch.object(g,'HERE',g.ROOT/'garmin.py'), patch.object(g.subprocess,'run',side_effect=build) as work:
            first = g.setup()
            work.reset_mock()
            self.assertEqual(g.setup(),first)
            work.assert_not_called()
            lock.write_text('two')
            def interrupted(args, **kwargs):
                if 'install' in args:
                    raise subprocess.CalledProcessError(1,args)
                return build(args,**kwargs)
            work.side_effect=interrupted
            with self.assertRaises(subprocess.CalledProcessError):
                g.setup()
            work.side_effect=build
            second=g.setup()
            self.assertNotEqual(first,second)
            self.assertTrue(first.is_file() and second.is_file())

    def test_login_uses_only_bundled_text(self):
        import os
        for tag, expected in [('zh-TW','zh-Hant'),('zh-Hans','zh-Hans'),('ja-JP','ja'),('fr-CA','fr')]:
            with patch.dict(os.environ,COACH_LOGIN_LANGUAGE=tag), patch.object(g.subprocess,'run') as ui:
                ui.return_value.returncode=0
                ui.return_value.stdout=b'fixture'
                g.dialog('email')
                self.assertEqual(ui.call_args.args[0][-1],g.LOGIN_TEXT[expected][0])
        with patch.dict(os.environ,COACH_LOGIN_LANGUAGE='unlisted'), patch.object(g,'start_login') as start:
            self.assertEqual(g.main('connect_garmin')['status'],'choose_login_language')
            start.assert_not_called()

    def test_busy_after_cancel_and_interruption(self):
        with g.acquire():
            self.assertEqual(g.main("disconnect_garmin")["status"],"busy")
        g.save(status="signing_in")
        self.assertEqual(g.main("garmin_status")["status"],"interrupted")
        with patch.object(g,"dialog",side_effect=g.Cancelled):
            self.assertEqual(g.sdk_task("login")["status"],"cancelled")

    def test_launcher_returns_before_dialog_and_child_holds_lock(self):
        import sys
        real_popen=subprocess.Popen
        child=[]
        def substitute(args, **kwargs):
            # Real inherited lock and exec behaviour, without network or UI.
            p=real_popen([sys.executable,"-c","import os,sys; os.execv(sys.executable,[sys.executable,'-c','import time;time.sleep(2)'])"],**kwargs)
            child.append(p)
            return p
        with patch.object(g.subprocess,"Popen",side_effect=substitute):
            self.assertEqual(g.main("connect_garmin")["status"],"preparing")
        try:
            self.assertEqual(g.main("connect_garmin")["status"],"busy")
        finally:
            child[0].wait(timeout=5)
        self.assertEqual(g.main("garmin_status")["status"],"interrupted")
