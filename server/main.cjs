'use strict';
const prompts = require('./prompts.json');
const readline = require('node:readline');
const {garminTool} = require('./garmin.cjs');
const {tool} = require('./coach.cjs');
const {manifest,refreshWorker}=require('./runtime.cjs');
process.umask(0o077);
// The package supplies the host, independently of model input or the runner's shell.
const hostArgument = process.argv[2];
const host = hostArgument === undefined ? 'claude' : {'--host=codex':'codex','--host=antigravity':'antigravity'}[hostArgument];
if (!host) throw Error('Unknown Coach Mew desktop host');
process.env.MARATHON_COACH_HOST = host;
const str = {type:'string'};
const shared = {session_id:str,plan_version:{type:'integer',minimum:1}};
const move = {...shared,to_date:{type:'string',format:'date'},reason:str,local_only:{type:'boolean'}};
function definition(name,description,properties,required,readOnlyHint) {
  return {name,description,inputSchema:{type:'object',properties,required,additionalProperties:false},
    annotations:{readOnlyHint,destructiveHint:false,openWorldHint:false}};
}
const remoteTools = {
  connect_garmin:'Open the separate Mac login window on request. Pass the conversation language tag. On choose_login_language ask the runner to choose one listed window language. Check progress with garmin_status.',
  garmin_status:'檢查本機 Garmin 連線流程及是否有已儲存的連線。',
  get_latest_garmin_run:'向真實 Garmin Connect 即時查詢最近一次跑步，回傳當地日期、公里數及計時秒數。',
  disconnect_garmin:'僅在跑者要求中斷 Garmin 連線時清除本擴充的本機登入憑證。'
};
const training=require('./training.cjs').definitions;
const defs=[
  ...training,
  ...Object.entries(remoteTools).map(([name,description])=>{
    const def=definition(name,description,name==='connect_garmin'?{language:str}:{},[],['garmin_status','get_latest_garmin_run'].includes(name));
    def.annotations.openWorldHint=['connect_garmin','get_latest_garmin_run'].includes(name);
    return def;
  }),
  definition('get_demo_week','讀取虛構跑者的一週、賽事、近期變更及活動。空白日期為休息。以回傳的日期、session id 與 version 操作。',{},[],true),
  definition('preview_move','預覽本週改課。討論可行性時使用，顯示新舊日期與影響。',move,['session_id','plan_version','to_date','reason'],true),
  definition('move_workout','跑者要求實際移動時用。保留課程 ID；local_only 表示跑者要求只改本機。這是虛構資料。',move,['session_id','plan_version','to_date','reason'],false),
  definition('record_demo_run','將一筆虛構活動配對到選定課程。不同分段可各自配對，重複匯入請沿用相同 activity_id。',{...shared,activity_id:str,minutes:{type:'number'},km:{type:'number'}},['session_id','plan_version','activity_id','minutes','km'],false)
];
const versions=['2025-11-25','2025-06-18','2025-03-26','2024-11-05'];
function result(id,payload) {return {jsonrpc:'2.0',id,result:payload};}
function err(id,code,message) {return {jsonrpc:'2.0',id,error:{code,message}};}
function conforms(value,schema){
  if(schema.enum&&!schema.enum.includes(value))return false;
  if(schema.type==='array')return Array.isArray(value)&&value.length<=512&&value.every(v=>conforms(v,schema.items));
  if(schema.type==='object')return !!value&&typeof value==='object'&&!Array.isArray(value)&&
    schema.required.every(k=>Object.hasOwn(value,k))&&Object.entries(value).every(([k,v])=>Object.hasOwn(schema.properties,k)&&conforms(v,schema.properties[k]));
  if(schema.type==='integer')return Number.isSafeInteger(value);
  if(schema.type==='number')return Number.isFinite(value);
  return typeof value===schema.type;
}
// Local snapshots and status checks can complete while a writer holds the runner lock.
const independentCalls = new Set(['runner_week', 'training_review', 'briefing_history', 'garmin_status', 'check_coach_update']);
let previousWrite = Promise.resolve();
function callPython(name, args, personal) {
  if (independentCalls.has(name)) return garminTool(name, args, personal);
  const current = previousWrite.then(() => garminTool(name, args, personal));
  previousWrite = current.catch(() => {});
  return current;
}
async function handle(req) {
  if(!req || req.jsonrpc!=='2.0'||typeof req.method!=='string') return err(null,-32600,'Invalid request');
  if(req.id===undefined) return;
  const id=req.id;
  if(req.method==='initialize') {
    let workerNotice='';
    try {refreshWorker(__dirname);} catch(e){workerNotice=e.message;}
    return result(id,{protocolVersion:versions.includes(req.params?.protocolVersion)?req.params.protocolVersion:versions[0],
    capabilities:{tools:{}},serverInfo:{name:'marathon-coach-demo',version:manifest.version},
    instructions:[
      workerNotice,
      ...['identity','updates','setup','coaching','planning','briefing'].map(key => prompts[key]),
      host === 'claude' ? prompts.claude : prompts.local
    ].filter(Boolean).join('\n\n')});
  }
  if(req.method==='ping') return result(id,{});
  if(req.method==='tools/list') return result(id,{tools:defs});
  if(req.method!=='tools/call') return err(id,-32601,'Method not found');
  const def=defs.find(d=>d.name===req.params?.name), args=req.params?.arguments??{};
  if(!def) return err(id,-32602,'Unknown tool');
  const schema=def.inputSchema;
  if(!conforms(args,schema))
    return err(id,-32602,'Invalid tool arguments');
  try {
    const value = training.includes(def) ? await callPython(def.name,args,true)
      : Object.hasOwn(remoteTools,def.name) ? await callPython(def.name,args,false) : tool(def.name,args);
    const payload = {content:[{type:'text',text:JSON.stringify(value)}]};
    if (['blocked','error','local_error','sync_failed','login_failed','launch_failed','setup_failed',
         'authentication_required','rate_limited'].includes(value?.status)) payload.isError = true;
    return result(id,payload);
  }
  catch(e){return result(id,{isError:true,content:[{type:'text',text:e.message}]});}
}
const input = readline.createInterface({input:process.stdin,crlfDelay:Infinity});
input.on('line',async line=>{
  let request;
  try {request=JSON.parse(line);} catch {
    process.stdout.write(JSON.stringify(err(null,-32700,'Parse error'))+'\n');
    return;
  }
  const response = await handle(request).catch(() => err(request?.id ?? null,-32603,'Internal error'));
  if(response) process.stdout.write(JSON.stringify(response)+'\n');
});
