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
    const r=spawnSync(command,args,{encoding:'utf8',timeout:20000,env:{...process.env,HOME:home},
      input:requests.map(x=>JSON.stringify({jsonrpc:'2.0',...x})).join('\n')+'\n'});
    if (r.status!==0) throw Error('MCP startup failed. Check Node.js and Python.');
    const replies = r.stdout.trim().split('\n').map(x=>JSON.parse(x)).sort((a,b)=>a.id-b.id);
    const [init,list,week]=replies.map(x=>x.result);
    if (init?.serverInfo?.name!=='marathon-coach-demo' ||
        !['runner_week','plan_generate','setup_status','today_advice'].every(name=>list?.tools?.some(t=>t.name===name)))
      throw Error('Coach Mew MCP self-test failed.');
    if (!week || week.isError || JSON.parse(week.content[0].text).version!==0)
      throw Error('Personal runner check failed. Verify Python 3.12–3.14.');
    const python = JSON.parse(week.content[0].text).setup.python;
    return details ? {python, version:init.serverInfo.version} : python;
  } finally {fs.rmSync(home,{recursive:true,force:true});}
}
module.exports = {probeServer};
