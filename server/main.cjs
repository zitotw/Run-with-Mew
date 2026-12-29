'use strict';
const prompts = require('./prompts.json');
const readline = require('node:readline');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const {garminTool} = require('./garmin.cjs');
const {definitions,notificationDefinitions,compatibilityDefinitions,resolveTool} = require('./training.cjs');
const {manifest,refreshWorker,supervise}=require('./runtime.cjs');
process.umask(0o077);
// The package supplies the host, independently of model input or the runner's shell.
const hostArgument = process.argv[2];
const host = hostArgument === undefined ? 'claude' : {'--host=codex':'codex','--host=antigravity':'antigravity'}[hostArgument];
if (!host) throw Error('Unknown Coach Mew desktop host');
process.env.MARATHON_COACH_HOST = host;
delete process.env.MEW_DAILY_WORKER;
delete process.env.MEW_REQUEST_REVISION;
const personalRoot = path.join(os.homedir(),'Library/Application Support/MarathonCoach/personal');
let initialized = false;
let lastRole;
let protectionPending = false;
function observeRole(view) {
  if (!['primary','notification'].includes(view?.role)) throw Error('Unable to confirm Coach Mew platform role.');
  const key = JSON.stringify([view.role,view.planner,view.revision,view.available,view.required_updates]);
  if (initialized && lastRole && lastRole !== key) {
    process.stdout.write(JSON.stringify({jsonrpc:'2.0',method:'notifications/tools/list_changed'})+'\n');
  }
  lastRole = key;
  return view;
}
async function readRole() {
  return observeRole(await garminTool('platform_role',{},true));
}
// This refreshes cached menus only. Authorization never depends on the watcher.
function watchRole() {
  // Preferences are atomically replaced. Watch file metadata, including creation
  // of a previously absent file, instead of relying on directory events.
  const files = ['preferences.json','installations.json','format.json'].map(name=>path.join(personalRoot,name));
  let timer;
  const refresh = (current, prior)=>{
    if (current.ino===prior.ino && current.mtimeMs===prior.mtimeMs) return;
    clearTimeout(timer);
    timer = setTimeout(()=>readRole().catch(()=>{}),100);
    timer.unref();
  };
  for (const file of files) fs.watchFile(file,{persistent:false,interval:2000},refresh);
  input.once('close',()=>{
    clearTimeout(timer);
    for (const file of files) fs.unwatchFile(file,refresh);
  });
}
function instructions(view) {
  if (view.required_updates) return [prompts.identity,prompts.compatibility,JSON.stringify(view.required_updates)];
  if (view.can_plan) return [
    ...['identity','updates','setup','coaching','planning','weather','briefing'].map(key=>prompts[key]),
    host==='claude'?prompts.claude:prompts.local
  ];
  return [prompts.identity,prompts.notification,
    host==='claude'?prompts.claude:''];
}
const versions=['2025-11-25','2025-06-18','2025-03-26','2024-11-05'];
function result(id,payload) {return {jsonrpc:'2.0',id,result:payload};}
function err(id,code,message) {return {jsonrpc:'2.0',id,error:{code,message}};}
// Local snapshots and status checks can complete while a writer holds the runner lock.
const independentCalls = new Set(['runner_week', 'training_review', 'briefing_history', 'garmin_status', 'check_coach_update']);
let previousWrite = Promise.resolve();
function callPython(name, args, personal) {
  if (independentCalls.has(name) || (name==='coach_settings' && args.action==='feedback'))
    return garminTool(name, args, personal);
  // Snapshot before the promise queue, even if two switches restore the same role.
  let revision = 0;
  try {
    revision = JSON.parse(fs.readFileSync(path.join(personalRoot,'preferences.json'),'utf8')).planner_revision ?? 0;
  } catch (error) {
    if (error.code !== 'ENOENT') throw Error('Unable to read primary platform settings.');
  }
  const current = previousWrite.then(() => garminTool(name, args, personal, revision));
  previousWrite = current.catch(() => {});
  return current;
}
async function handle(req) {
  if(!req || req.jsonrpc!=='2.0'||typeof req.method!=='string') return err(null,-32600,'Invalid request');
  if(req.id===undefined) {
    if(req.method==='notifications/initialized' && !initialized) {
      initialized = true;
      watchRole();
    }
    return;
  }
  const id=req.id;
  if(req.method==='initialize') {
    const notices=[];
    if (!process.env.MEW_PROBE) {
      try {refreshWorker(__dirname);} catch(e){notices.push(e.message);}
      try {
        await supervise('loaded',host);
        protectionPending=false;
      } catch(e) {
        protectionPending=e.message.startsWith('Protection pending.');
        notices.push(e.message);
      }
    }
    const view = await readRole();
    return result(id,{protocolVersion:versions.includes(req.params?.protocolVersion)?req.params.protocolVersion:versions[0],
      capabilities:{tools:{listChanged:true}},serverInfo:{name:'marathon-coach-demo',version:manifest.version},
      instructions:[...notices,...instructions(view)].filter(Boolean).join('\n\n')});
  }
  if(req.method==='ping') return result(id,{});
  if(req.method==='tools/list') {
    const view=await readRole();
    if (view.required_updates) return result(id,{tools:compatibilityDefinitions(view.choice_required || view.planner===host)});
    return result(id,{tools:view.can_plan ? definitions : notificationDefinitions(host)});
  }
  if(req.method!=='tools/call') return err(id,-32601,'Method not found');
  const call=resolveTool(req.params?.name,req.params?.arguments ?? {});
  if (call === undefined) return err(id,-32601,'Unknown tool');
  if (call === null) return err(id,-32602,'Invalid tool arguments');
  try {
    // A busy shared lock at startup is not permission to begin coaching.
    const feedback = call.operation==='coach_settings' && call.args.action==='feedback';
    if (protectionPending && call.operation!=='coach_installations' && !feedback) {
      await supervise('loaded',host);
      protectionPending=false;
    }
    // Local research terms are the sole route which can return without Python dispatch.
    let value;
    if (call.result !== undefined) {
      const view = await readRole();
      value = view.required_updates ? {status:'blocked',required_updates:view.required_updates,message:prompts.compatibility}
        : view.can_plan ? call.result : {status:'blocked',primary:view.planner,
        message:'Use the primary platform or explicitly switch in coach_settings.'};
    } else {
      value = await callPython(call.operation,call.args,call.personal);
      if (call.operation==='coach_settings' && value?.planning) {
        observeRole(value.planning);
        if (call.args.action==='planner' && value.status==='saved')
          value.next='Refresh tools or start a new chat. Do not replay any prior request.';
      }
    }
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
