'use strict';
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const {spawnSync} = require('node:child_process');

function probeServer(command, entry, host='claude', details=false) {
  const home=fs.mkdtempSync(path.join(os.tmpdir(),'coach-mew-probe-'));
  try {
    const requests=[
      {id:1,method:'initialize',params:{protocolVersion:'2025-06-18',capabilities:{},clientInfo:{name:'install-check',version:'1'}}},
      {method:'notifications/initialized'},
      {id:2,method:'tools/list'},
      {id:3,method:'tools/call',params:{name:'runner_week',arguments:{}}}
    ];
    const args=host==='claude'?[entry]:[entry,'--host='+host];
    const r=spawnSync(command,args,{encoding:'utf8',timeout:20000,env:{...process.env,HOME:home,MEW_PROBE:'1'},
      input:requests.map(x=>JSON.stringify({jsonrpc:'2.0',...x})).join('\n')+'\n'});
    if (r.status!==0) throw Error('MCP startup failed. Check Node.js and Python.');
    const replies = r.stdout.trim().split('\n').map(x=>JSON.parse(x)).sort((a,b)=>a.id-b.id);
    const [init,list,week]=replies.map(x=>x.result);
    const required=['runner_week','plan_generate','today_advice'];
    const [major,minor,patch]=String(init?.serverInfo?.version).split('.').map(Number);
    const names=new Set(list?.tools?.map(t=>t.name));
    if (major>0 || minor>9 || (minor===9 && patch>=23) || names.has('coach_status')) {
      if (major>0 || minor>9 || patch>=23) required.push('coach_settings','runner_data');
      required.push('coach_status','race_weather','update_preference','plan_preview','plan_accept','record_session','activity_correction','research');
    } else {
      required.push('setup_status');
      if (minor===9 && patch>=22) required.push('coach_installations','race_weather','weather_adaptation','update_preference');
    }
    if (init?.serverInfo?.name!=='marathon-coach-demo' ||
        !required.every(name=>names.has(name)))
      throw Error('Coach Mew MCP self-test failed.');
    if (!week || week.isError || JSON.parse(week.content[0].text).version!==0)
      throw Error('Personal runner check failed. Verify Python 3.12–3.14.');
    const python = JSON.parse(week.content[0].text).setup.python;
    return details ? {python, version:init.serverInfo.version} : python;
  } finally {fs.rmSync(home,{recursive:true,force:true});}
}
module.exports = {probeServer};
