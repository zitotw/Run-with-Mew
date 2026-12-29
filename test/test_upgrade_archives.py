"""Real released code, synthetic data and no Garmin network access."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, skipIf
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
LEGACY = "fcb8afccda2303793d30427ef4b8fda703cd9c9846dae89029e9dc108ccb0937"
TARGET = json.loads((ROOT / "manifest.json").read_bytes())["version"]
FIXTURE = ROOT / "test/fixtures/legacy-017.json"
SEED = """
import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from personal import Plan
p=Plan(Path(sys.argv[2]))
p.profile(dict(version=0,availability='Tuesday',goal='Sample 10k',races=[
    dict(name='Demo',date='2099-04-04',km=10,role='primary')]))
p.s.update(year_history_synced=True, query_window={'start':'2026-01-01','end':'2026-12-31'},
    daily=dict(enabled=False,language='zh-Hant',hour=5,minute=0),
    checked='2026-12-31T04:00:00+08:00',feedback=[dict(date='2026-12-31',note='OK')],
    matches={'done':['141']},queue=['next'],registry={'next':dict(workout_id=55,pending={'op':'schedule'})},
    runs={'141':dict(id='141',start='2026-12-31T07:00:00',seconds=1200,km=3)},
    draft=dict(key='hold',changes={},reason='review'),season='Base')
for key,day in [('done','2026-12-31'),('next','2099-01-01')]:
    p.s['sessions'][key]=dict(id=key,name='Easy',date=day,removed=False,
                                steps=[dict(kind='run',unit='seconds',value=1200)])
p.s['history']=[dict(changes=p.s['sessions'],reason='Sample')]
p.save()
"""
VERIFY = """
import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from personal import Plan
p=Plan(Path(sys.argv[2]))
assert p.context('2026-12-31')['week']['2026-12-31'][0]['activities']==['141']
assert p.context('2099-01-01')['race_catalog'][0]['race_id']
assert p.saved_draft('plan') == dict(status='stale')
p.profile(dict(version=p.s['version'],availability='Saturday'))
p=Plan(p.path)
assert p.s['registry']['next']['pending']['op']=='schedule'
assert p.s['queue']==['next'] and p.s['draft']['key']=='hold' and p.s['year_history_synced']
assert p.s['daily']['enabled'] is False and p.s['daily']['language']=='zh-Hant'
"""


def synthesize(home, source, expected):
    if hashlib.sha256(source.read_bytes()).hexdigest() != expected:
        raise ValueError("Unexpected legacy package")
    with ZipFile(source) as z:
        z.extractall(home / "old")
    server = home / "old" / ("server" if source.suffix == ".mcpb" else "plugins/coach-mew/server")
    subprocess.run(
        [sys.executable, "-IB", "-c", SEED, str(server), str(home / "synthetic")],
        check=True,
        env=dict(HOME=str(home)),
    )
    return (home / "synthetic").read_bytes()


@skipIf(os.environ.get("MEW_MATRIX_FAST") == "1", "Covered by the upgrade matrix job")
class ArchiveTest(TestCase):
    def test_legacy_and_jump_install(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        from previous import PINNED

        for version, digest in {"0.9.17": LEGACY, **PINNED}.items():
            with self.subTest(version=version), TemporaryDirectory() as tmp:
                home = Path(tmp)
                src = (
                    ROOT
                    / "dist"
                    / (
                        f"marathon-coach-v{version}.mcpb"
                        if version == "0.9.17"
                        else f"coach-mew-desktop-v{version}.zip"
                    )
                )
                if version == "0.9.17" and not src.exists():
                    data = FIXTURE.read_bytes()
                else:
                    data = synthesize(home, src, digest)
                    if version == "0.9.17":
                        self.assertEqual(json.loads(data), json.loads(FIXTURE.read_bytes()))
                state = home / "Library/Application Support/MarathonCoach/personal/runner.json"
                state.parent.mkdir(parents=True)
                state.write_bytes(data)
                cwd = home / "candidate"
                with ZipFile(ROOT / "dist" / f"coach-mew-desktop-v{TARGET}.zip") as z:
                    z.extractall(cwd)
                env = dict(HOME=tmp, PATH=os.environ["PATH"], CODEX_HOME=tmp + "/.codex")
                subprocess.run(
                    ["node", "install.cjs", "claude"],
                    cwd=cwd,
                    env=env,
                    check=True,
                    timeout=45,
                    capture_output=True,
                )
                self.assertEqual(state.read_bytes(), data)
                self.assertTrue(
                    any(p.read_bytes() == data for p in state.parent.glob("backups/*/runner.json"))
                )
                subprocess.run(
                    [sys.executable, "-IB", "-c", VERIFY, str(cwd / "plugins/coach-mew/server"), str(state)],
                    cwd=cwd,
                    env=env,
                    check=True,
                    timeout=30,
                )

    def test_released_client_moves_candidate_workout_and_new_client_detects_it(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        from previous import PINNED

        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            state = home / "runner.json"
            legacy = max(PINNED, key=lambda v: tuple(map(int, v.split("."))))
            for folder, version in [("new", TARGET), ("prior", legacy)]:
                source = ROOT / "dist" / f"coach-mew-desktop-v{version}.zip"
                if version == legacy:
                    self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), PINNED[version])
                with ZipFile(source) as z:
                    z.extractall(home / folder)

            def run(folder, code):
                server = home / folder / "plugins/coach-mew/server"
                init = """import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from personal import Plan
p=Plan(Path(sys.argv[2]))
def change(row):
    draft=p.prepare_draft(dict(version=p.s['version'],changes=[row],reason='Calendar',local_only=True))
    p.commit(draft['preview'])
"""
                subprocess.run(
                    [sys.executable, "-IB", "-c", init + code, str(server), str(state)],
                    cwd=home,
                    env=dict(HOME=tmp),
                    check=True,
                    timeout=15,
                )

            run(
                "new",
                """
p.profile(dict(version=0,availability='Weekdays',races=[dict(name='Demo',km=10,date='2099-05-05',role='primary',
          timezone='Asia/Tokyo',start_time='09:30',latitude=35.6,longitude=139.6,expected_minutes=60)]))
change(dict(name='Easy',date='2099-01-07',steps=[dict(kind='run',unit='seconds',value=1200)],
            purpose='Aerobic',placement='Before travel',priority='key'))
""",
            )
            original = json.loads(state.read_bytes())
            run("prior", """change(dict(id=next(iter(p.s['sessions'])),date='2099-01-15'))""")
            moved = json.loads(state.read_bytes())
            for field in ("schema_version", "race_book", "session_basis", "registry", "queue"):
                self.assertEqual(moved[field], original[field])
            run(
                "new",
                """
row=p.context('2099-01-15')['week']['2099-01-15'][0]['rationale']
assert row['original']['purpose']=='Aerobic' and row['needs_review'] and row['current'] is None
assert p.context('2099-01-15')['race_catalog'][0]['timezone']=='Asia/Tokyo'
try:
    p.profile(dict(version=p.s['version']-1,goal='stale'))
except ValueError:
    pass
else:
    raise AssertionError('stale write accepted')
change(dict(id=next(iter(p.s['sessions'])),date='2099-01-16',placement='After travel',preserved=True))
""",
            )
            last = json.loads(state.read_bytes())
            self.assertEqual(next(iter(last["session_basis"].values()))["original"]["purpose"], "Aerobic")
            self.assertEqual(last["queue"], [])
            # Use the unmodified installed legacy API, including its implicit draft storage.
            run("prior", """
from references import method_preview
p.draft(dict(version=p.s['version'], changes=[dict(id=next(iter(p.s['sessions'])),date='2099-01-20')],
             reason='Saved before upgrade',local_only=True))
method_preview(p,dict(mode='principles',source='My rules',rules='Keep weekends open'))
""")
            run("new", """
from references import method_accept
stored=p.path.read_bytes()
p.draft(dict(version=p.s['version'],changes=[],reason='Only exploring'))
assert p.path.read_bytes()==stored
p.adopt(p.saved_draft('plan')['preview']['key'])
method_accept(p,dict(key=p.saved_draft('method')['key']))
assert p.s['method']['rules']=='Keep weekends open' and not p.s['queue']
assert next(iter(p.s['sessions'].values()))['date']=='2099-01-20'
""")
