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
  for (const host of [codex, gemini, claude]) {
    const init = host('initialize', {protocolVersion:'2025-06-18'});
    assert.equal(init.serverInfo.version, version);
    assert.equal(init.instructions.includes('matching Cowork schedule'), host === claude);
    const tools = host('tools/list', {}).tools;
    for (const row of require('./scenarios.json')) {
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
  const use = (host, name, args = {}) => host('tools/call', {name, arguments:args});
  const future = days => new Date(Date.now() + days * 86400000).toISOString().slice(0, 10);
  const first = future(8), next = future(9);
  const profile = use(codex, 'runner_profile', {availability:'Thursday'});
  function generate(host, version, changes) {
    const plan = use(host, 'plan_generate', {version, local_only:true, changes, reason:'Schedule change'});
    assert.equal(plan.committed, true);
  }
  generate(codex, profile.version, [{name:'Easy run', date:first, steps:[{kind:'run',unit:'seconds',value:1200}]}]);
  const planned = use(gemini, 'runner_week', {start:first});
  const session = planned.week[first][0];
  generate(gemini, planned.version, [{id:session.id, date:next}]);
  const changed = use(claude, 'runner_week', {start:first});
  assert.deepEqual(changed.week[first], []);
  assert.deepEqual(changed.week[next], [{...session, date:next}]);
  assert.deepEqual(changed, use(codex, 'runner_week', {start:first}));
  installClaude('uninstall');
  assert.equal(claudeConfig()['marathon-coach-demo'], undefined);
  assert.deepEqual(changed, use(gemini, 'runner_week', {start:first}));
});
