'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const os=require('node:os');
const {join}=require('node:path');
const {execFileSync}=require('node:child_process');
const {version}=require('../manifest.json');

test('unified setup, repeat, doctor and removal in a clean Mac home',t=>{
  const home=fs.mkdtempSync(join(os.tmpdir(),"Coach Test 測試 ' "));
  t.after(()=>fs.rmSync(home,{recursive:true,force:true}));
  const env={...process.env,HOME:home,CODEX_HOME:join(home,'.codex')};
  fs.mkdirSync(env.CODEX_HOME);
  const cwd=join(home,'extract');
  execFileSync('/usr/bin/unzip',['-q',join(__dirname,'../dist/coach-mew-desktop-v'+version+'.zip'),'-d',cwd]);
  const install=(...args)=>execFileSync(process.execPath,['install.cjs',...args],{cwd,env,encoding:'utf8',timeout:60000});
  const hosts=['antigravity','claude'];
  if (fs.existsSync('/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex')) hosts.push('codex');
  for (const host of hosts) {
    install(host);
    install('install',host);
    const status=JSON.parse(install('doctor',host)).hosts[host];
    assert.equal(status.registration,'verified');
    if (process.env.MEW_EXPECT_PYTHON)
      assert.ok(status.python.startsWith(process.env.MEW_EXPECT_PYTHON),host+' selected Python '+status.python);
  }
  for (const host of hosts) {
    install('uninstall',host);
    assert.equal(JSON.parse(install('doctor',host)).hosts[host].registration,'not_verified');
  }
  assert.ok(!fs.existsSync(join(home,'Library/Application Support/MarathonCoach/personal/runner.json')));
});

test('upgrade and uninstall preserve data and report the installed version', {timeout:120000}, t=>{
  const home=fs.mkdtempSync(join(os.tmpdir(),'Mew upgrade 測試 '));
  t.after(()=>fs.rmSync(home,{recursive:true,force:true}));
  const env={...process.env,HOME:home,CODEX_HOME:join(home,'.codex')};
  fs.mkdirSync(env.CODEX_HOME);
  const config=join(home,'Library/Application Support/Claude/claude_desktop_config.json');
  const original={mcpServers:{unrelated:{command:'example'}},preferences:{theme:'fixture'}};
  fs.mkdirSync(join(config,'..'),{recursive:true});
  fs.writeFileSync(config,JSON.stringify(original));
  const zip=join(__dirname,'../dist/coach-mew-desktop-v'+version+'.zip');
  const current=join(home,'current'), prior=join(home,'previous');
  const extract=(file,dir)=>execFileSync('/usr/bin/unzip',['-q',file,'-d',dir]);
  extract(zip,current);
  extract(process.env.MEW_PREVIOUS_ZIP||zip,prior);
  const file=join(prior,'plugins/coach-mew/manifest.json');
  if (!process.env.MEW_PREVIOUS_ZIP) {
    const meta=JSON.parse(fs.readFileSync(file));
    meta.version='0.9.20';
    fs.writeFileSync(file,JSON.stringify(meta));
    t.diagnostic('Simulated old metadata. Supply MEW_PREVIOUS_ZIP for a real upgrade.');
  } else t.diagnostic('Using v0.9.20 desktop archive');
  assert.equal(JSON.parse(fs.readFileSync(file)).version,'0.9.20');
  const command=(cwd,...args)=>execFileSync(process.execPath,['install.cjs',...args],
    {cwd,env,encoding:'utf8',timeout:60000});
  const hosts=['claude','antigravity'];
  if (fs.existsSync('/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex')) hosts.push('codex');
  t.diagnostic('Isolated install and upgrade: '+hosts.join(', '));
  for (const host of hosts) command(prior,host);
  const entry=()=>JSON.parse(fs.readFileSync(config)).mcpServers['marathon-coach-demo'].args[0];
  const previousEntry=entry();
  const request={jsonrpc:'2.0',id:1,method:'tools/call',
    params:{name:'runner_profile',arguments:{availability:'Thursday',goal:'Fixture goal'}}};
  const response=execFileSync(process.execPath,[previousEntry],
    {env,input:JSON.stringify(request)+'\n',encoding:'utf8',timeout:30000});
  assert.ok(JSON.parse(response).result?.content);
  const state=join(home,'Library/Application Support/MarathonCoach/personal/runner.json');
  const snapshot=fs.readFileSync(state);
  assert.equal(JSON.parse(snapshot).goal,'Fixture goal');
  const doctor=host=>JSON.parse(command(current,'doctor',host)).hosts[host];
  for (const host of hosts) {
    assert.equal(doctor(host).installed_version,'0.9.20',host);
    command(current,host);
    const status=doctor(host);
    assert.equal(status.registration,'verified');
    assert.equal(status.installed_version,version);
    assert.deepEqual(fs.readFileSync(state),snapshot);
  }
  assert.notEqual(entry(),previousEntry);
  for (const host of hosts) {
    command(current,'uninstall',host);
    assert.equal(doctor(host).registration,'not_verified');
    assert.deepEqual(fs.readFileSync(state),snapshot);
  }
  assert.deepEqual(JSON.parse(fs.readFileSync(config)),original);
});
