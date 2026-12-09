'use strict';
// Self-contained local installer. It edits only the named Claude Desktop MCP entry.
const fs=require('node:fs'), path=require('node:path'), os=require('node:os');
const {spawnSync}=require('node:child_process');
const {randomUUID,createHash}=require('node:crypto');
const root=path.resolve(__dirname,'..');
const support=path.join(os.homedir(),'Library','Application Support');
const runtime=path.join(support,'MarathonCoach','runtime');
const cfg=path.join(support,'Claude','claude_desktop_config.json');
const key='marathon-coach-demo';
const {files, notices, manifestPath, refreshWorker}=require('../server/runtime.cjs');
function owned(entry) {
  const p=entry?.args?.[0];
  return typeof p==='string' && path.dirname(path.dirname(p))===runtime &&
    /^[0-9a-f]{64}$/.test(path.basename(path.dirname(p))) && path.basename(p)==='main.cjs';
}
function probe(command,server){
  const home=fs.mkdtempSync(path.join(os.tmpdir(),'marathon-probe-'));
  try {
    const requests=[
      {id:1,method:'initialize',params:{protocolVersion:'2025-06-18',capabilities:{},clientInfo:{name:'install-check',version:'1'}}},
      {method:'notifications/initialized'},{id:2,method:'tools/list'},{id:3,method:'tools/call',params:{name:'get_demo_week',arguments:{}}}
    ];
    const r=spawnSync(command,[server],{encoding:'utf8',timeout:10000,env:{...process.env,HOME:home},
      input:requests.map(x=>JSON.stringify({jsonrpc:'2.0',...x})).join('\n')+'\n'});
    if(r.status!==0) throw Error('MCP 服務啟動失敗');
    const [init,list,week]=r.stdout.trim().split('\n').map(x=>JSON.parse(x));
    if(init.result?.serverInfo?.name!==key || !['runner_week','plan_preview','test_workout','get_latest_garmin_run'].every(name=>list.result?.tools?.some(t=>t.name===name)) ||
      !JSON.parse(week.result.content[0].text).sample) throw Error('MCP 自我檢查失敗');
  } finally {fs.rmSync(home,{recursive:true,force:true});}
}
function readConfig(){
  try { return fs.readFileSync(cfg,'utf8'); } catch(e){if(e.code==='ENOENT') return null; throw e;}
}
async function main() {
  const action=process.argv[2]||'install';
  if(!['install','check','uninstall'].includes(action)) throw Error('用法：node scripts/install.cjs [install|check|uninstall]');
  if(process.platform!=='darwin'||Number(process.versions.node.split('.')[0])<18) throw Error('此版需要 macOS 與 Node.js 18 以上。');
  const dir=path.dirname(cfg);
  if(action==='check'){
    const entry=JSON.parse(readConfig()||'{}').mcpServers?.[key];
    if(!owned(entry)) throw Error('尚未註冊本機安裝版本');
    probe(entry.command,entry.args[0]); console.log('Claude Desktop 設定與範例 MCP 自我檢查通過。');return;
  }
  fs.mkdirSync(dir,{recursive:true,mode:0o700});
  const lock=cfg+'.marathon-install.lock';
  const lockFd=fs.openSync(lock,'a',0o600);
  let tmp;
  try {
    // macOS lockf locks the inherited open file description. Closing the last descriptor releases it.
    const held = spawnSync('/usr/bin/lockf', ['-s', '3'], {stdio:['ignore','ignore','pipe',lockFd]});
    if (held.status !== 0) throw Error('無法取得安裝鎖，請稍後重試。');
    const original=readConfig(), config=JSON.parse(original??'{}');
    if(!config || typeof config!=='object'||Array.isArray(config)||
      (config.mcpServers!==undefined && (!config.mcpServers||typeof config.mcpServers!=='object'||Array.isArray(config.mcpServers))))
      throw Error('無法辨識現有 Claude 設定。');
    if(!config.mcpServers) config.mcpServers={};
    const old=config.mcpServers[key];
    if(old!==undefined && !owned(old)) throw Error('已有同名的其他整合，已保留原設定。');
    const expected = process.argv[3] === '--from-entry' && process.argv[4];
    if(expected && (!owned(old) || fs.realpathSync(old.args[0]) !== fs.realpathSync(expected)))
      throw Error('Claude 已切換安裝版本。請重開後重新檢查。');
    let installed;
    let sharedSchedule = false;
    if(action==='uninstall'){
      const personal = path.join(support,'MarathonCoach','personal','runner.json');
      const job = path.join(os.homedir(),'Library','LaunchAgents','org.marathoncoach.daily.plist');
      if(fs.existsSync(personal) || fs.existsSync(job)){
        const {garminTool} = require('../server/garmin.cjs');
        const stopped = await garminTool('uninstall_daily', {source:old && path.dirname(old.args[0])}, true);
        sharedSchedule = stopped.status === 'shared_schedule_retained';
        if(!sharedSchedule && stopped.status !== 'disabled') throw Error(stopped.message || '請稍後重試以停用本機排程。');
        if(stopped.cowork_task) console.log('請在 Cowork 的 Scheduled 暫停任務：' + stopped.cowork_task);
      }
      if(old===undefined){console.log('已完成本機排程清理。');return;}
      delete config.mcpServers[key];
    } else {
      const names=[...files,'manifest.json',...notices];
      const parts=[...files.map(f=>fs.readFileSync(path.join(root,'server',f))),fs.readFileSync(manifestPath),
        ...notices.map(name=>fs.readFileSync(path.join(root,name)))];
      const hash=createHash('sha256');parts.forEach(b=>hash.update(b).update('\0'));
      const dest=path.join(runtime,hash.digest('hex'));
      fs.mkdirSync(dest,{recursive:true,mode:0o700});
      names.forEach((name,i)=>{
        const file=path.join(dest,name);
        try{fs.writeFileSync(file,parts[i],{flag:'wx',mode:0o600});}
        catch(e){if(e.code!=='EEXIST'||!fs.readFileSync(file).equals(parts[i]))throw Error('安裝目錄內容有衝突。');}
      });
      installed=dest;
      const cmd={command:process.execPath,args:[path.join(dest,'main.cjs')]};
      if(old?.command===cmd.command&&old.args.length===1&&old.args[0]===cmd.args[0]){
        refreshWorker(dest);
        console.log('已安裝相同版本。');return;
      }
      probe(cmd.command,cmd.args[0]);
      config.mcpServers[key]=cmd;
    }
    tmp=cfg+'.'+randomUUID()+'.tmp';
    fs.writeFileSync(tmp,JSON.stringify(config,null,2)+'\n',{flag:'wx',mode:0o600});
    if(readConfig()!==original)throw Error('Claude 設定剛被其他程式修改，請重試。');
    fs.renameSync(tmp,cfg);
    if(installed) refreshWorker(installed);
    console.log(action==='install'?'安裝完成。請完整退出並重新開啟 Claude Desktop。':
      sharedSchedule?'已取消 Claude 註冊。其他入口沿用本機晨報排程。':'已取消 Claude 註冊並停用本機晨報，跑者紀錄已保留。');
  } finally {if(tmp)fs.rmSync(tmp,{force:true}); fs.closeSync(lockFd);}
}
main().catch(e => {
  console.error(e instanceof SyntaxError ? 'Claude 設定格式有誤，保留原設定。' : e.message);
  process.exitCode = 1;
});
