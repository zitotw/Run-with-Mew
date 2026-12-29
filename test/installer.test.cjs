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
  for(const command of ['watch-test','cancel-watch-test']){
    const result=require('node:child_process').spawnSync(process.execPath,['install.cjs',command],
      {cwd,env,encoding:'utf8',timeout:15000});
    assert.equal(result.status,1);
    assert.match(result.stderr,/install\|uninstall\|doctor/);
    assert.ok(!fs.existsSync(join(home,'Library/Application Support/MarathonCoach/garmin')));
  }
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

test('upgrade and uninstall preserve data and report the installed version', {timeout:180000,skip:process.env.MEW_MATRIX_FAST==='1'}, t=>{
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
  const priorRelease=()=>{
    const folder=join(__dirname,'../dist');
    const versions=fs.readdirSync(folder).map(name=>/^coach-mew-desktop-v(\d+\.\d+\.\d+)\.zip$/.exec(name)?.[1]).filter(Boolean);
    const compare=(a,b)=>a.localeCompare(b,'en',{numeric:true});
    const latest=versions.filter(v=>compare(v,version)<0).sort(compare).at(-1);
    assert.ok(latest,'Fetch the previous verified release with scripts/previous.py');
    return join(folder,'coach-mew-desktop-v'+latest+'.zip');
  };
  const archive=process.env.MEW_PREVIOUS_ZIP||priorRelease();
  const expected=/coach-mew-desktop-v([0-9]+[.][0-9]+[.][0-9]+)[.]zip$/.exec(archive)?.[1];
  assert.ok(expected && expected.localeCompare(version,'en',{numeric:true}) < 0,'A genuine previous release is required');
  extract(archive,prior);
  const file=join(prior,'plugins/coach-mew/manifest.json');
  assert.equal(JSON.parse(fs.readFileSync(file)).version,expected);
  t.diagnostic('Using local previous archive v'+expected);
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
  let snapshot=fs.readFileSync(state);
  assert.equal(JSON.parse(snapshot).goal,'Fixture goal');
  const doctor=host=>JSON.parse(command(current,'doctor',host)).hosts[host];
  for (const host of hosts) {
    assert.equal(doctor(host).installed_version,expected,host);
    if (host==='antigravity') {
      // Reject only the first post-switch probe, then let the real doctor verify the restored app.
      const wrapper=join(home,'fail-first-check.cjs');
      fs.writeFileSync(wrapper,`
        const fs=require('node:fs');
        const path=require('node:path');
        const args=process.argv.slice(2);
        const flag=path.join(__dirname,'checked-once');
        if(args[0]==='doctor' && !fs.existsSync(flag)){
          fs.writeFileSync(flag,'attempted');
          process.exit(1);
        }
        require('node:child_process').execFileSync(process.execPath,
          [path.join(__dirname,'current','install.cjs'),...args],{stdio:'inherit'});
      `);
      const supervisor=join(current,'plugins/coach-mew/server/upgrade.py');
      const check=require('node:child_process').spawnSync('python3',
        ['-IB',supervisor,'desktop',process.execPath,wrapper,host,host],{env,encoding:'utf8',timeout:60000});
      assert.equal(check.status,1);
      assert.equal(fs.readFileSync(join(home,'checked-once'),'utf8'),'attempted');
      const log=JSON.parse(fs.readFileSync(join(state,'..','migration.json')));
      assert.equal(log.hosts.antigravity.status,'restored');
      assert.equal(doctor('claude').installed_version,version);
      assert.equal(doctor(host).installed_version,expected);
      if(hosts.includes('codex')) assert.equal(doctor('codex').installed_version,expected);
      assert.deepEqual(fs.readFileSync(state),snapshot);
    }
    command(current,host);
    const status=doctor(host);
    assert.equal(status.registration,'verified');
    assert.equal(status.installed_version,version);
    assert.deepEqual(fs.readFileSync(state),snapshot);
  }
  assert.notEqual(entry(),previousEntry);
  const send=(method,params={})=>JSON.parse(execFileSync(process.execPath,[entry()],{
    env,input:JSON.stringify({jsonrpc:'2.0',method,params,id:1})+'\n',encoding:'utf8',timeout:30000
  })).result;
  const installations=()=>JSON.parse(send('tools/call',{name:'coach_status',arguments:{topic:'versions'}}).content[0].text);
  const select=()=>JSON.parse(send('tools/call',{name:'coach_settings',
    arguments:{action:'planner',planner:'claude',revision:0,confirmed:true}}).content[0].text);
  assert.equal(select().status,'blocked');
  assert.deepEqual(fs.readFileSync(state),snapshot);
  assert.equal(installations().hosts.claude.status,'restart_required');
  // Starting with v0.9.22 the installer itself should refuse a downgrade.
  let legacy=prior, legacyVersion=expected;
  if (expected.localeCompare('0.9.22','en',{numeric:true}) >= 0) {
    const denied=require('node:child_process').spawnSync(process.execPath,['install.cjs','antigravity'],
      {cwd:prior,env,encoding:'utf8',timeout:60000});
    assert.equal(denied.status,1);
    assert.match(denied.stderr,/Refusing downgrade/);
    assert.equal(doctor('antigravity').installed_version,version);
    assert.deepEqual(fs.readFileSync(state),snapshot);
    legacyVersion='0.9.21';
    legacy=join(home,'legacy');
    extract(join(__dirname,'../dist/coach-mew-desktop-v'+legacyVersion+'.zip'),legacy);
    assert.equal(JSON.parse(fs.readFileSync(join(legacy,'plugins/coach-mew/manifest.json'))).version,legacyVersion);
  }
  assert.equal(send('initialize').serverInfo.version,version);
  assert.equal(installations().hosts.claude.status,'active');
  assert.equal(installations().upgrades.claude.status,'verified');
  assert.equal(installations().required_updates.antigravity,'restart');
  assert.equal(select().status,'blocked');
  const protectedPlan=JSON.parse(fs.readFileSync(state));
  const originalPlan=JSON.parse(snapshot);
  const {auto,...unchanged}=originalPlan;
  assert.deepEqual(protectedPlan,{...unchanged,schema_version:2,publication:auto});
  const hash=require('node:crypto').createHash('sha256').update(snapshot).digest('hex');
  assert.deepEqual(fs.readFileSync(join(state,'..','quarantine',hash+'.snapshot')),snapshot);
  snapshot=fs.readFileSync(state);
  for (const host of hosts.filter(h=>h!=='claude')) {
    const base=host==='codex' ? join(home,'Library/Application Support/MarathonCoach/marketplace') :
      join(home,'.gemini/config');
    const main=join(base,'plugins/coach-mew/server/main.cjs');
    const init=JSON.parse(execFileSync(process.execPath,[main,'--host='+host],{
      env,input:JSON.stringify({jsonrpc:'2.0',method:'initialize',params:{},id:1})+'\n',encoding:'utf8',timeout:30000
    })).result;
    assert.equal(init.serverInfo.version,version);
  }
  assert.equal(select().planning.planner,'claude');
  assert.deepEqual(installations().required_updates,{});
  assert.deepEqual(fs.readFileSync(state),snapshot);
  // An older installer can still change the files without notifying a newer client.
  command(legacy,'antigravity');
  const changed=installations().hosts.antigravity;
  assert.equal(changed.installed,legacyVersion);
  assert.equal(changed.status,'unverified');
  assert.equal(installations().required_updates.antigravity,'update');
  assert.deepEqual(fs.readFileSync(state),snapshot);
  command(current,'antigravity');
  assert.equal(installations().hosts.antigravity.installed,version);
  for (const host of hosts) {
    command(current,'uninstall',host);
    assert.equal(doctor(host).registration,'not_verified');
    assert.deepEqual(fs.readFileSync(state),snapshot);
  }
  assert.deepEqual(JSON.parse(fs.readFileSync(config)),original);
  command(current,'install',...hosts);
  for (const host of hosts) {
    assert.equal(doctor(host).installed_version,version);
    assert.deepEqual(fs.readFileSync(state),snapshot);
    command(current,'uninstall',host);
  }
  assert.deepEqual(fs.readFileSync(state),snapshot);
  assert.deepEqual(JSON.parse(fs.readFileSync(config)),original);
});
