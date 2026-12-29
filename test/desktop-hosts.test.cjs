'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
const {version} = require('../manifest.json');

test('all packaged desktop entries share one plan across separate installs and processes', t => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "喵喵 Coach Mew ' & $ desktop test "));
  t.after(() => fs.rmSync(home, {recursive:true, force:true}));
  const dist = path.resolve(__dirname, '../dist');
  function unpack(file, folder) {
    const dest = path.join(home, folder);
    execFileSync('/usr/bin/unzip', ['-q', path.join(dist, file), '-d', dest]);
    return dest;
  }
  const json = (dir, file) => JSON.parse(fs.readFileSync(path.join(dir, file)));
  function client(dir, config) {
    const resolve = value => value.replace('${PLUGIN_ROOT}',dir).replace('${__dirname}',dir);
    const command = config.command === 'node' ? process.execPath : config.command;
    const cwd = config.cwd ? path.resolve(dir, resolve(config.cwd)) : home;
    return (method, params) => {
      const output = execFileSync(command, config.args.map(resolve), {
        cwd, env:{...process.env, HOME:home}, encoding:'utf8', timeout:15000,
        input:JSON.stringify({jsonrpc:'2.0', id:1, method, params}) + '\n'
      });
      const {result, error} = JSON.parse(output);
      assert.ok(result, JSON.stringify(error));
      assert.ok(!result.isError, result.content?.[0]?.text);
      return result.content ? JSON.parse(result.content[0].text) : result;
    };
  }
  const desktop = 'coach-mew-desktop-v' + version + '.zip';
  const market = unpack(desktop, 'Codex marketplace');
  const plugin = json(market, '.agents/plugins/marketplace.json').plugins[0];
  const codexDir = path.resolve(market, plugin.source.path);
  const codexManifest = json(codexDir, '.codex-plugin/plugin.json');
  const codex = client(codexDir, json(codexDir, codexManifest.mcpServers).mcpServers['coach-mew']);
  const agDir = path.join(unpack(desktop,'Antigravity installation'), 'plugins/coach-mew');
  assert.equal(json(agDir, '.antigravity-plugin/plugin.json').version, version);
  const gemini = client(agDir, json(agDir, 'mcp_config.json').mcpServers['coach-mew']);
  const claudeDir = unpack(desktop, 'Claude ZIP installation');
  const configDir = path.join(home, 'Library/Application Support/Claude');
  const claudeConfig = () => json(configDir, 'claude_desktop_config.json').mcpServers;
  const installClaude = action => execFileSync(process.execPath, ['plugins/coach-mew/scripts/install.cjs', action],
    {cwd:claudeDir, env:{...process.env, HOME:home}, timeout:15000});
  installClaude('install');
  installClaude('check');
  const claude = client(claudeDir, claudeConfig()['marathon-coach-demo']);
  const use = (host, name, args = {}) => host('tools/call', {name, arguments:args});
  const select=(host,planner,revision)=>use(host,'coach_settings',{action:'planner',planner,revision,confirmed:true});
  for(const host of [codex,gemini,claude]) host('initialize',{});
  const before = use(claude, 'coach_settings');
  assert.equal(before.planning.choice_required,true);
  assert.throws(()=>use(codex, 'runner_profile',{availability:'Thursday'}),/Choose one primary platform/);
  let revision=0;
  for (const [host,name] of [[gemini,'antigravity'],[claude,'claude'],[codex,'codex']]) {
    assert.equal(select(host,name,revision++).planning.planner,name);
    const init = host('initialize', {protocolVersion:'2025-06-18'});
    assert.equal(init.serverInfo.version, version);
    assert.equal(/Cowork.*schedule/i.test(init.instructions), host === claude);
    const tools = host('tools/list', {}).tools;
    for (const row of require('./scenarios.json')) {
      if (row.tool === null) {
        assert.equal(row.id,'climate');
        assert.ok(!tools.some(t=>['activity_conditions','weather_adaptation'].includes(t.name)));
        continue;
      }
      const tool = tools.find(tool=>tool.name===row.tool);
      assert.ok(tool,row.id);
      for (const [field,value] of Object.entries(row.args)) {
        const schema = tool.inputSchema.properties[field];
        assert.ok(schema && (!schema.enum || schema.enum.includes(value)),row.id);
      }
    }
    assert.match(init.instructions, /watch receipt as unknown/);
    assert.match(init.instructions, /plan_preview/);
    assert.match(init.instructions, /plan_generate/);
  }
  const future = days => new Date(Date.now() + days * 86400000).toISOString().slice(0, 10);
  const first = future(8), next = future(9);
  const profile = use(codex, 'runner_profile', {availability:'Thursday'});
  function generate(host, version, changes) {
    const plan = use(host, 'plan_generate', {version, local_only:true, changes, reason:'Schedule change'});
    assert.equal(plan.committed, true);
  }
  assert.equal(use(claude,'coach_settings').planning.planner,'codex');
  generate(codex, profile.version, [{name:'Easy run', purpose:'Base', placement:'Before travel', priority:'key', date:first, steps:[{kind:'run',unit:'seconds',value:1200}]}]);
  assert.throws(()=>use(claude,'today_advice'),/Primary platform: codex/);
  assert.equal(use(claude,'morning_briefing').status,'disabled');
  const decision = use(codex,'today_advice').coaching;
  assert.equal(decision.next,'decide');
  const today = {basis:decision.basis, action:'hold', recommendation:'Review first',reason:'No recent data'};
  assert.throws(()=>use(claude,'save_review',{today}),/Primary platform: codex/);
  assert.throws(()=>use(codex,'save_review',{today,version:profile.version}),/Invalid tool arguments/);
  const approved = use(codex,'save_review',{today});
  assert.equal(approved.next,'present');
  assert.throws(()=>use(gemini,'today_advice'),/Primary platform: codex/);
  assert.throws(()=>use(gemini,'runner_week'),/Primary platform: codex/);
  const planned = use(codex, 'runner_week', {start:first});
  const session = planned.week[first][0];
  assert.equal(planned.setup.planning.can_plan,true);
  assert.throws(()=>generate(gemini,planned.version,[{id:session.id,date:next}]),/Primary platform: codex/);
  assert.equal(select(gemini,'antigravity',revision++).planning.planner,'antigravity');
  assert.equal(use(gemini,'today_advice').coaching.status,'stale');
  assert.throws(()=>use(codex,'save_review',{today}),/Primary platform: antigravity/);
  assert.throws(()=>generate(codex,planned.version,[{id:session.id,date:next}]),/Primary platform: antigravity/);
  generate(gemini, planned.version, [{id:session.id, date:next}]);
  const changed = use(gemini, 'runner_week', {start:first});
  assert.deepEqual(changed.week[first], []);
  const revised=changed.week[next][0].rationale;
  assert.equal(revised.original.purpose,'Base');
  assert.equal(revised.current.priority,'key');
  assert.equal(revised.needs_review,true);
  assert.ok(!('revisions' in revised));
  const history = use(gemini, 'runner_week', {history:true, session_id:session.id});
  assert.equal(history.intent_history[session.id].at(-1).previous,first);
  assert.deepEqual(changed.week[next], [{...session, date:next, rationale:revised}]);
  const {setup,...shared}=changed;
  assert.equal(setup.planning.planner,'antigravity');
  const comparePlan=host=>{
    const {setup,...plan}=use(host,'runner_week',{start:first});
    assert.deepEqual(plan,shared);
    assert.equal(setup.planning.can_plan,true);
  };
  assert.throws(()=>comparePlan(codex),/Primary platform: antigravity/);
  select(codex,'codex',revision++);
  comparePlan(codex);
  select(gemini,'antigravity',revision++);
  installClaude('uninstall');
  assert.equal(claudeConfig()['marathon-coach-demo'], undefined);
  comparePlan(gemini);
});
