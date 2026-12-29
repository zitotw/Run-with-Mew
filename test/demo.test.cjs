'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'), path=require('node:path'), os=require('node:os');
const {spawn, spawnSync}=require('node:child_process');
const {createInterface}=require('node:readline');
const {setTimeout: delay}=require('node:timers/promises');
const root=path.resolve(__dirname,'..');
const bundle='marathon-coach-v'+require('../manifest.json').version+'.mcpb';
function temp(t) {
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'marathon-e2e-'));
  t.after(()=>fs.rmSync(dir,{recursive:true,force:true}));return dir;
}
function execute(cmd,args,opts={}) {
  const r=spawnSync(cmd,args,{encoding:'utf8',timeout:15000,...opts});
  assert.equal(r.status,0,r.stderr||r.error?.message);
  return r.stdout;
}
function call(entry,home,method,params) {
  const json=execute(process.execPath,[entry],{env:{...process.env,HOME:home},
    input:JSON.stringify({jsonrpc:'2.0',id:1,method,params})+'\n'});
  return JSON.parse(json);
}
test('a paused activity import allows live checks and local reads while writes stay ordered', async t => {
  const home = temp(t);
  const unpack = path.join(home, 'extension');
  execute('/usr/bin/unzip', ['-q', path.join(root, 'dist', bundle), '-d', unpack]);
  // Pause the import inside the real Python operation lock. Use files to release it deterministically.
  const runner = path.join(unpack, 'server/runner.py');
  fs.renameSync(runner, path.join(unpack, 'server/packaged_runner.py'));
  fs.writeFileSync(runner, `
import json
from pathlib import Path
import sys
import time
sys.path.insert(0, str(Path(__file__).resolve().parent))
import packaged_runner

def paused_import(self, api):
    (Path.home() / 'import-started').touch()
    deadline = time.monotonic() + 10
    while not (Path.home() / 'resume-import').exists():
        if time.monotonic() >= deadline:
            raise TimeoutError('test did not release the import')
        time.sleep(0.02)
    self.s['sync'] = 'ok'
    self.save()
    return {'sync': 'ok'}
packaged_runner.connect = lambda plan: None
packaged_runner.Plan.sync_activities = paused_import
print(json.dumps(packaged_runner.main(sys.argv[1], json.load(sys.stdin))))
`);
  const child = spawn(process.execPath, [path.join(unpack, 'server/main.cjs')], {env: {...process.env, HOME: home}});
  const replies = createInterface({input: child.stdout})[Symbol.asyncIterator]();
  const request = (id, method, params) => child.stdin.write(JSON.stringify({jsonrpc:'2.0', id, method, params}) + '\n');
  const use = (id, name, args = {}) => request(id, 'tools/call', {name, arguments: args});
  const next = async () => JSON.parse((await replies.next()).value);
  const value = response => JSON.parse(response.result.content[0].text);
  try {
    use(1, 'runner_profile', {availability: 'Saturday'});
    assert.equal(value(await next()).version, 1);
    use(2, 'sync_runs');
    const started = path.join(home, 'import-started');
    for (let i = 0; i < 250 && !fs.existsSync(started); i++) await delay(20);
    assert.ok(fs.existsSync(started));
    use(3, 'runner_profile', {availability:'Sunday', version:1});
    request(4, 'ping');
    request(5, 'tools/list');
    use(6, 'runner_week');
    use(8,'coach_status',{topic:'garmin'});
    const checks = [await next(), await next(), await next(), await next()].sort((a, b) => a.id - b.id);
    assert.deepEqual(checks.map(r => r.id), [4,5,6,8]);
    assert.deepEqual(checks[0].result, {});
    assert.ok(checks[1].result.tools.some(row => row.name === 'runner_week'));
    assert.equal(value(checks[2]).availability, 'Saturday');
    assert.equal(value(checks[3]).status, 'busy');
    fs.writeFileSync(path.join(home, 'resume-import'), '');
    assert.equal(value(await next()).sync, 'ok');
    assert.equal(value(await next()).version, 2);
    use(7, 'runner_week');
    assert.equal(value(await next()).availability, 'Sunday');
  } finally {
    fs.writeFileSync(path.join(home, 'resume-import'), '');
    child.stdin.end();
    child.kill();
  }
});
test('packed extension: handshake, Garmin status, briefing and input validation',t=>{
  const home=temp(t), pkg=path.join(root,'dist',bundle);
  const unpack=path.join(home,'extensions with spaces');
  execute('/usr/bin/unzip',['-q',pkg,'-d',unpack]);
  const manifest=JSON.parse(fs.readFileSync(path.join(unpack,'manifest.json')));
  // The onboarding fixture uses an unbound development build and never contacts GitHub.
  delete manifest.repository;
  fs.writeFileSync(path.join(unpack,'manifest.json'), JSON.stringify(manifest));
  const entry=manifest.server.mcp_config.args[0].replace('${__dirname}',unpack);
  assert.equal(entry,path.join(unpack,manifest.server.entry_point));
  const handshake=call(entry,home,'initialize',{protocolVersion:'2025-06-18'}).result;
  assert.equal(handshake.protocolVersion,'2025-06-18');
  assert.equal(manifest.display_name,'Coach Mew');
  assert.match(handshake.instructions,/中文自稱「喵喵教練」.*「Coach Mew」/);
  const tools=call(entry,home,'tools/list',{}).result.tools;
  assert.ok(tools.some(t=>t.name==='plan_preview'));
  for (const name of ['test_workout','watch_trial']) {
    assert.ok(!tools.some(t=>t.name===name));
    assert.equal(call(entry,home,'tools/call',{name,arguments:{action:'library'}}).error.code,-32601);
  }
  function use(name,args={}) {
    const r=call(entry,home,'tools/call',{name,arguments:args});
    if(r.error) throw Error(r.error.message);
    if(r.result.isError)throw Error(r.result.content[0].text);
    return JSON.parse(r.result.content[0].text);
  }
  assert.equal(use('check_coach_update',{automatic:true}).status,'quiet');
  assert.equal(use('check_coach_update').status,'source_unconfigured');
  assert.equal(use('coach_status',{topic:'garmin'}).status,'not_connected');
  assert.equal(use('morning_briefing').status, 'disabled');
  assert.deepEqual(use('briefing_history').briefings, []);
  const state = path.join(home, 'Library/Application Support/MarathonCoach/personal/runner.json');
  use('runner_profile', {availability:'週六'});
  const plan = JSON.parse(fs.readFileSync(state));
  plan.daily = {enabled:true, hour:0, minute:0};
  fs.writeFileSync(state, JSON.stringify(plan));
  const morning = use('morning_briefing');
  assert.equal(morning.status, 'ready');
  assert.equal(morning.sync, 'not_connected');
  assert.equal(morning.message.quality.sync, 'not_connected');
  assert.ok(morning.message.schedule.length);
  assert.equal(morning.message.reply_language, null);
  const history=use('briefing_history');
  assert.equal(history.start, morning.date);
  assert.equal(history.end, morning.date);
  assert.equal(history.briefings[0].summary.sync,'not_connected');
  assert.ok(!('message' in history.briefings[0]));
  assert.throws(()=>use('briefing_history',{full:'true'}),/Invalid tool arguments/);
  assert.deepEqual(use('briefing_history', {start:morning.date, days:1, full:true}).briefings,
    [{date:morning.date, message:morning.message}]);
  assert.equal(use('run_details',{latest_garmin:true}).status,'not_connected');
  assert.throws(()=>use('connect_garmin',{password:'dummy'}),/Invalid tool arguments/);
  for (const old of ['coach.cjs','conditions.py']) assert.equal(fs.existsSync(path.join(unpack,'server',old)),false);
});
test('development fixture exercises moves, conflicts and split activities outside the package',t=>{
  const home=temp(t);
  const use=(name,args={})=>require('./demo-fixture.cjs').tool(home,name,args);
  const before=use('get_demo_week'), long=before.sessions.find(w=>w.label==='長跑');
  const options={session_id:long.id,to_date:before.days[5].date,plan_version:before.version,reason:'週日沒空',local_only:true};
  assert.equal(use('preview_move',options).change.from,long.date);
  assert.deepEqual(use('get_demo_week'),before);
  assert.throws(()=>use('move_workout',{...options,to_date:before.days[1].date}),/空白/);
  use('move_workout',options);
  assert.throws(()=>use('move_workout',options),/版本/);
  const after=use('get_demo_week');
  assert.equal(after.history.at(-1).reason,'週日沒空');
  assert.equal(after.days[5].session,long.id);assert.equal(after.days[6].session,null);
  assert.equal(after.sessions.find(w=>w.id===long.id).delivery,'只改本機');
  const activity={session_id:long.id,activity_id:'sample-5',minutes:52,km:8,plan_version:after.version};
  const completed=use('record_demo_run',activity);
  const duplicate=use('record_demo_run',{...activity,plan_version:completed.version});
  assert.equal(duplicate.already_recorded,true);
  const split=use('record_demo_run',{...activity,activity_id:'sample-6',minutes:10,km:2,plan_version:completed.version});
  assert.equal(split.recorded_minutes,62);
  assert.throws(()=>use('move_workout',{...options,to_date:before.days[4].date,plan_version:split.version}),/已完成/);
});
test('a recipient can edit and rebuild the exact bundle with its license and source', t => {
  const unpack = temp(t);
  const published = path.join(root, 'dist', bundle);
  execute('/usr/bin/unzip', ['-q', published, '-d', unpack]);
  const rebuild = () => execute('python3', [path.join(unpack, 'scripts/package.py')]);
  rebuild();
  const rebuilt = path.join(unpack, 'dist', bundle);
  const entries = archive => execute('/usr/bin/unzip', ['-Z1', archive]).trim().split('\n').sort();
  assert.deepEqual(entries(rebuilt), entries(published));
  const checked = temp(t);
  execute('/usr/bin/unzip', ['-q', rebuilt, '-d', checked]);
  for (const name of entries(rebuilt)) {
    assert.deepEqual(fs.readFileSync(path.join(checked,name)), fs.readFileSync(path.join(unpack,name)));
  }
  const prompt = 'server/daily.py';
  const addition = "\nTASK_PROMPT += ' Use the running club instructions.'\n";
  fs.appendFileSync(path.join(unpack, prompt), addition);
  rebuild();
  assert.ok(execute('/usr/bin/unzip', ['-p', rebuilt, prompt]).endsWith(addition));
  for (const name of ['LICENSE','THIRD_PARTY_NOTICES.md']) {
    assert.equal(execute('/usr/bin/unzip', ['-p', rebuilt, name]), fs.readFileSync(path.join(root, name), 'utf8'));
  }
});
test('packaging rejects display names and versions that become invalid file names', t => {
  const unpack = temp(t);
  execute('/usr/bin/unzip', ['-q', path.join(root, 'dist', bundle), '-d', unpack]);
  const file = path.join(unpack, 'manifest.json');
  const original = JSON.parse(fs.readFileSync(file));
  for (const change of [{display_name:'Coach / Mew'}, {display_name:'Coach: Mew'},
                        {version:'0.9/18'}, {name:'coach/mew'}]) {
    fs.writeFileSync(file, JSON.stringify({...original, ...change}));
    const run = spawnSync('python3', [path.join(unpack, 'scripts/package.py')], {encoding:'utf8'});
    assert.notEqual(run.status, 0);
    assert.match(run.stderr, /display_name|version|name/);
  }
});

test('agent install from a clean git clone, survives removal of clone, preserves existing config, supports removal',t=>{
  const tmp=temp(t),repo=path.join(tmp,'repo'),client=path.join(tmp,'fresh checkout'),home=path.join(tmp,'home');
  fs.cpSync(root,repo,{recursive:true,filter:p=>!['.git','__pycache__','dist','.venv','.ruff_cache'].includes(path.basename(p))});
  execute('git',['init','-q',repo]);
  execute('git',['-C',repo,'add','.']);
  execute('git',['-C',repo,'-c','user.name=Fixture','-c','user.email=fixture@example.invalid',
    '-c','commit.gpgsign=false','commit','-qm','fixture']);
  // Use Git transport as a remote clone would. Never hard-link the fixture's temporary pack files.
  execute('git',['clone','--no-local','-q',repo,client]);
  assert.equal(execute('git',['-C',client,'rev-parse','HEAD']), execute('git',['-C',repo,'rev-parse','HEAD']));
  const config=path.join(home,'Library/Application Support/Claude/claude_desktop_config.json');
  fs.mkdirSync(path.dirname(config),{recursive:true});
  const original={preferences:{theme:'example'},mcpServers:{old:{command:'example'}}};
  fs.writeFileSync(config,JSON.stringify(original));
  const env={...process.env,HOME:home};
  function install(which,action){return execute(process.execPath,[path.join(which,'scripts/install.cjs'),action],{env});}
  install(client,'install');const bytes=fs.readFileSync(config,'utf8');
  install(client,'install');assert.equal(fs.readFileSync(config,'utf8'),bytes);
  assert.deepEqual(JSON.parse(bytes).mcpServers.old,original.mcpServers.old);
  fs.rmSync(client,{recursive:true});install(repo,'check');
  assert.equal(fs.existsSync(path.join(home,'Library/Application Support/MarathonCoach/demo')),false);
  const entry=JSON.parse(bytes).mcpServers['marathon-coach-demo'].args[0];
  for (const name of ['LICENSE','THIRD_PARTY_NOTICES.md']) {
    assert.deepEqual(fs.readFileSync(path.join(path.dirname(entry),name)), fs.readFileSync(path.join(root,name)));
  }
  assert.equal(call(entry,home,'tools/call',{name:'get_demo_week'}).error.code,-32601);
  assert.ok(call(entry,home,'tools/call',{name:'runner_week'}).result.content);
  install(repo,'uninstall');assert.deepEqual(JSON.parse(fs.readFileSync(config)),original);
  fs.writeFileSync(config,'{"mcpServers":{"marathon-coach-demo":{"command":"other"}}}');
  const conflict=fs.readFileSync(config,'utf8');
  assert.throws(()=>install(repo,'install'),/同名/);assert.equal(fs.readFileSync(config,'utf8'),conflict);
  fs.writeFileSync(config,'invalid');assert.throws(()=>install(repo,'install'),/設定格式/);
  assert.equal(fs.readFileSync(config,'utf8'),'invalid');
});

test('packed runner keeps single-session changes separate from recurring preferences', t => {
  const home = temp(t);
  const unpack = path.join(home, 'extension');
  execute('/usr/bin/unzip', ['-q', path.join(root, 'dist', bundle), '-d', unpack]);
  const entry = path.join(unpack, 'server/main.cjs');
  function use(name, args = {}, expectError = false) {
    const response = call(entry, home, 'tools/call', {name, arguments: args});
    assert.ok(response.result, JSON.stringify(response.error));
    assert.equal(Boolean(response.result.isError), expectError, response.result.content[0].text);
    return JSON.parse(response.result.content[0].text);
  }
  const thursday = new Date();
  thursday.setUTCDate(thursday.getUTCDate() + 7 + (4 - thursday.getUTCDay() + 7) % 7);
  function dateLater(days) {
    const day = new Date(thursday);
    day.setUTCDate(day.getUTCDate() + days);
    return day.toISOString().slice(0, 10);
  }
  const races = [
    {name:'主賽', km:42.195, role:'primary', date:dateLater(120)},
    {name:'10K', km:10, role:'secondary', date:dateLater(35)}
  ];
  const settings = {races, availability:'週二、四、日', goal:'完賽', limits:'平日最多 40 分鐘', baseline:'最近長跑 50 分鐘'};
  const firstWeek = use('runner_profile', {availability:'週四'});
  assert.equal(firstWeek.planning_mode, 'weekly');
  assert.deepEqual(firstWeek.races, []);
  const initial = use('runner_profile', {...settings, version:firstWeek.version});
  assert.deepEqual(initial.races, races);
  const steps = [{kind:'warmup',unit:'seconds',value:300},{kind:'run',unit:'seconds',value:1500,pace:[360,390]}];
  function week(offset = 0) { return use('runner_week', {start:dateLater(offset)}); }
  function adopt(changes, reason) {
    const options = {version:week().version, local_only:true, changes, reason};
    const trial = use('plan_preview', options);
    assert.equal(trial.saved, false);
    assert.equal(trial.preview.key, undefined);
    assert.equal(use('runner_week', {draft:'plan'}).status, 'no_draft');
    const draft = use('plan_preview', {...options, save_draft:true});
    assert.equal(use('runner_week', {draft:'plan'}).preview.key, draft.preview.key);
    assert.equal(use('plan_accept', {draft_key:draft.preview.key}).committed, true);
  }
  adopt([0,7].map(offset => ({name:'輕鬆跑',date:dateLater(offset),steps})), '預先排兩堂週四課');
  const first = week().week[dateLater(0)][0];
  const second = week(7).week[dateLater(7)];
  adopt([{id:first.id, date:dateLater(1)}], '這週四那堂改週五');
  const moved = week();
  assert.deepEqual(moved.week[dateLater(0)], []);
  const rationale=moved.week[dateLater(1)][0].rationale;
  assert.equal(rationale.original,null);
  assert.equal(rationale.needs_review,true);
  assert.equal(rationale.reason,'這週四那堂改週五');
  assert.ok(!('history' in moved));
  const revisions = use('runner_week', {history:true, session_id:first.id});
  assert.equal(revisions.history.at(-1).reason, rationale.reason);
  assert.deepEqual(moved.week[dateLater(1)], [{...first, date:dateLater(1),rationale}]);
  assert.deepEqual(moved.race_catalog, initial.race_catalog);
  assert.deepEqual(moved.race_catalog.map(({race_id, ...race}) => race), races);
  assert.ok(moved.race_catalog.every(r=>r.race_id));
  assert.ok(!('races' in moved));
  assert.deepEqual(week(7).week[dateLater(7)], second);
  for (const key of ['availability','goal','limits','baseline']) assert.deepEqual(moved[key], settings[key]);

  const changed = use('runner_profile', {version:moved.version, availability:'週二、五、日'});
  const after = week();
  assert.equal(after.version, changed.version);
  assert.equal(after.availability, '週二、五、日');
  assert.deepEqual(after.race_catalog, initial.race_catalog);
  for (const key of ['goal','limits','baseline']) assert.deepEqual(after[key], settings[key]);
  assert.deepEqual(after.week, moved.week);
  assert.deepEqual(week(7).week[dateLater(7)], second);
  assert.equal(after.pending, 0);
  assert.equal(use('runner_profile', {availability:after.availability}).version, after.version);
  assert.equal(use('runner_profile', {goal:'過期',version:moved.version}, true).status, 'blocked');
  assert.equal(use('runner_profile', {races:races.map(r => ({...r, role:'primary'})),goal:'意外變更'}, true).status, 'blocked');
  assert.deepEqual(week(), after);
  use('runner_profile', {goal:'', version:after.version});
  assert.equal(week().goal, '');
  assert.equal(week().limits, settings.limits);
});
