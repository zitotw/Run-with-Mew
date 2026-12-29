'use strict';
// Bundled at the ZIP root. Only the selected host is modified.
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
const {randomUUID} = require('node:crypto');
const {join} = path;
const home = os.homedir();
const support = join(home,'Library/Application Support/MarathonCoach');
const source = join(__dirname,'plugins/coach-mew');
const ag = join(home,'.gemini/config/plugins/coach-mew');
const market = join(support,'marketplace');
const codex = '/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex';
const app = {claude:'Claude', codex:'ChatGPT', antigravity:'Antigravity'};
const plugin = 'coach-mew@run-with-mew';
const meta = file => JSON.parse(fs.readFileSync(file,'utf8'));
const manifest = meta(join(source,'manifest.json'));
const exists = fs.existsSync;

function run(file, args, options={}) {
  return execFileSync(file,args,{encoding:'utf8', timeout:30000, stdio:'pipe', ...options});
}
function cli(...args) {
  return run(exists(codex) ? codex : 'codex', ['plugin',...args]);
}
function owned(dir) {
  if (fs.lstatSync(dir).isSymbolicLink()) throw Error('Refusing a linked destination.');
  const m = meta(join(dir,'manifest.json'));
  if (m.name !== manifest.name || m.repository?.url !== manifest.repository.url)
    throw Error('Existing installation belongs to another project.');
}
function checkMarket() {
  const item = JSON.parse(cli('marketplace','list','--json')).marketplaces.find(x=>x.name==='run-with-mew');
  if (!item) return null;
  if (item.marketplaceSource?.sourceType!=='local') throw Error('Nonlocal marketplace preserved.');
  const entries=meta(join(item.root,'.agents/plugins/marketplace.json')).plugins;
  if (entries.length!==1 || entries[0].name!=='coach-mew') throw Error('Shared marketplace preserved.');
  owned(join(item.root,'plugins/coach-mew'));
  return fs.realpathSync(item.root);
}
function probe(folder, host) {
  const {probeServer} = require(join(source,'server/probe.cjs'));
  return probeServer(process.execPath, join(folder,'server/main.cjs'), host);
}
function doctor(host) {
  const hosts = host ? [host] : Object.keys(app);
  const report = {version:manifest.version, node:process.versions.node, hosts:{}, garmin:'not_contacted'};
  for (const name of hosts) {
    const row = report.hosts[name] = {app: ['/Applications',join(home,'Applications')].some(dir=>exists(join(dir,app[name]+'.app')))};
    row.python = probe(source, name);
    row.packaged_mcp = 'ok';
    row.registration = 'not_verified';
    try {
      if (name==='claude') {
        const installed = run(process.execPath,[join(source,'scripts/install.cjs'),'check','--json']);
        row.installed_version=JSON.parse(installed).version;
      }
      if (name==='antigravity') { owned(ag); probe(ag,name); row.installed_version=meta(join(ag,'manifest.json')).version; }
      if (name==='codex') {
        const found = JSON.parse(cli('list','--marketplace','run-with-mew','--json')).installed.find(x=>x.pluginId===plugin&&x.enabled);
        if (!found) throw Error('Missing Codex registration');
        row.installed_version=found.version;
      }
      row.registration='verified';
    } catch { /* Not yet installed or needs repair. */ }
  }
  const state=join(support,'personal/runner.json');
  report.runner=exists(state) ? 'present' : 'new';
  if (exists(state)) {
    try {
      const saved=meta(state);
      if (!saved.sessions || !saved.runs || !Number.isInteger(saved.version)) throw Error();
      report.runner='readable';
      const scheduled=saved.daily?.enabled || saved.daily?.background_sync;
      report.daily=!scheduled ? 'off_or_unconfigured' :
        !exists(join(home,'Library/LaunchAgents/org.marathoncoach.daily.plist')) ? 'job_missing' :
        saved.daily.enabled ? 'configured' : 'sync_only';
    } catch {report.runner='needs_recovery';}
  }
  return report;
}
function stagedInstall(host) {
  const isCodex = host==='codex';
  const dest=isCodex ? market : ag;
  const registered=isCodex && checkMarket();
  const migrate=registered && (!exists(market) || registered!==fs.realpathSync(market));
  const parent=path.dirname(dest);
  const folder=dir=>isCodex ? join(dir,'plugins/coach-mew') : dir;
  fs.mkdirSync(parent,{recursive:true,mode:0o700});
  if (exists(dest)) {
    if (fs.lstatSync(dest).isSymbolicLink()) throw Error('Linked installation. Preserved.');
    owned(folder(dest));
  }
  const stage=fs.mkdtempSync(join(parent,'.coach-stage-'));
  const prev=join(parent,'.coach-previous-'+randomUUID());
  let switched=false, added=false, detached=false;
  try {
    const names = ['manifest.json','README.md','LICENSE','THIRD_PARTY_NOTICES.md',
      'scripts','server','.codex-plugin','.mcp.json','.antigravity-plugin','mcp_config.json'];
    for (const name of names) fs.cpSync(join(source,name),join(folder(stage),name),
      {recursive:true,filter:file=>path.basename(file)!=='__pycache__'});
    if (isCodex) fs.cpSync(join(__dirname,'.agents/plugins/marketplace.json'),join(stage,'.agents/plugins/marketplace.json'));
    probe(folder(stage),host);
    if (exists(dest)) fs.renameSync(dest,prev);
    fs.renameSync(stage,dest);
    switched=true;
    if (isCodex) {
      if (migrate) {cli('marketplace','remove','run-with-mew'); detached=true;}
      if (!registered || migrate) {cli('marketplace','add',market); added=true;}
      cli('add',plugin);
    }
    const result=doctor(host).hosts[host];
    if (result.registration!=='verified' || result.installed_version!==manifest.version)
      throw Error('Cannot verify installed version.');
  } catch (error) {
    if (added) { try {cli('marketplace','remove','run-with-mew');} catch {} }
    if (switched) fs.rmSync(dest,{recursive:true,force:true});
    if (exists(prev)) {
      fs.renameSync(prev,dest);
      if (registered && !migrate) cli('add',plugin);
    }
    if (detached) {
      cli('marketplace','add',registered);
      cli('add',plugin);
    }
    throw error;
  } finally {
    fs.rmSync(stage,{recursive:true,force:true});
  }
  if (exists(prev)) fs.rmSync(prev,{recursive:true});
}
async function main() {
  const [verb, target] = process.argv.slice(2);
  const action=['uninstall','doctor','install'].includes(verb)?verb:'install';
  const host=action==='install' && verb!=='install'?verb:target;
  if (process.platform!=='darwin'||Number(process.versions.node.split('.')[0])<18)
    throw Error('Requires macOS and Node.js 18 or later.');
  if (!(action==='doctor' && !host) && !Object.hasOwn(app,host))
    throw Error('node install.cjs [install|uninstall|doctor] codex|claude|antigravity');
  if (action==='doctor') return console.log(JSON.stringify(doctor(host),null,2));
  const {supervise} = require(join(source,'server/runtime.cjs'));
  if(action==='install' && process.env.MEW_INSTALL_CHILD!=='1'){
    const chosen=[...new Set(process.argv.slice(verb==='install'?3:2))];
    if(!chosen.every(name=>Object.hasOwn(app,name))) throw Error('Unknown platform.');
    for(const name of chosen) await supervise('desktop',process.execPath,__filename,name,name);
    return;
  }
  if (host==='claude') {
    run(process.execPath,[join(source,'scripts/install.cjs'),action],{stdio:'inherit'});
    return;
  }
  if (action==='install') stagedInstall(host);
  else if (host==='antigravity') {
    if (exists(ag)) { owned(ag); fs.rmSync(ag,{recursive:true}); }
  } else {
    const registered=checkMarket();
    if (!registered) return console.log('No Coach Mew marketplace registered.');
    const installed = JSON.parse(cli('list','--marketplace','run-with-mew','--json')).installed;
    if (installed.some(x=>x.pluginId===plugin)) cli('remove',plugin);
    cli('marketplace','remove','run-with-mew');
    if (exists(market) && registered===fs.realpathSync(market)) fs.rmSync(market,{recursive:true});
  }
  if(action==='uninstall') await supervise('removed',host);
  console.log(action+' completed. Restart '+app[host]+'. Runner data preserved.');
}
Promise.resolve().then(main).catch(error=>{
  console.error(error.stderr?.toString().trim() || error.message);
  process.exitCode=1;
});
