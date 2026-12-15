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
    assert.equal(JSON.parse(install('doctor',host)).hosts[host].registration,'verified');
  }
  for (const host of hosts) {
    install('uninstall',host);
    assert.equal(JSON.parse(install('doctor',host)).hosts[host].registration,'not_verified');
  }
  assert.ok(!fs.existsSync(join(home,'Library/Application Support/MarathonCoach/personal/runner.json')));
});
