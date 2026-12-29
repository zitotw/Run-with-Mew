'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const path = require('node:path');
const fs = require('node:fs');
const os = require('node:os');

function batch(t, calls, flags=[]) {
  const home = fs.mkdtempSync(path.join(os.tmpdir(),'coach-contract-'));
  t.after(()=>fs.rmSync(home,{recursive:true,force:true}));
  const input = calls.map(([name,args={}], id)=>JSON.stringify({
    jsonrpc:'2.0', id, method:name.startsWith('tools/') || name==='initialize' ? name : 'tools/call',
    params:{name,arguments:args}
  })).join('\n')+'\n';
  const result = execFileSync(process.execPath,[path.resolve(__dirname,'../server/main.cjs'),...flags],
    {input,encoding:'utf8',timeout:25000,env:{...process.env,HOME:home,MEW_PROBE:'1'}});
  const replies=result.trim().split('\n').map(line=>JSON.parse(line)).sort((a,b)=>a.id-b.id);
  assert.equal(replies.length, calls.length);
  return replies;
}

const retired = ['get_demo_week','preview_move','move_workout','record_demo_run','test_workout','watch_trial','weather_adaptation','activity_conditions'];
test('one public catalog, no sample data or activity weather on any host',t=>{
  let reference;
  for(const flags of [[],['--host=codex'],['--host=antigravity']]){
    const [init,list,...blocked]=batch(t,[['initialize'],['tools/list'],...retired.map(name=>[name])], flags);
    const tools=list.result.tools;
    t.diagnostic('MCP '+(flags[0] || 'claude')+' count='+tools.length+
      ' tools_bytes='+Buffer.byteLength(JSON.stringify(tools))+' instructions_bytes='+Buffer.byteLength(init.result.instructions));
    reference ??= tools;
    assert.deepEqual(tools,reference);
    assert.equal(new Set(tools.map(d=>d.name)).size,tools.length);
    assert.ok(!tools.some(t=>/^(test_|demo_|dev_)/i.test(t.name)));
    for(const name of retired){
      assert.ok(!JSON.stringify([tools,init.result.instructions]).includes(name),name);
    }
    for(const reply of blocked) assert.equal(reply.error.code,-32601);
    for(const name of ['coach_status','plan_preview','plan_generate','plan_accept','restore_backup','race_weather',
      'check_coach_update','apply_coach_update','training_review','today_advice','record_session','research','activity_correction'])
      assert.ok(tools.some(d=>d.name===name),name);
  }
});
test('mixed modes and missing evidence are rejected before dispatch',t=>{
  const bad=[
    ['runner_week',{draft:'plan',start:'2026-01-01'}],['runner_week',{draft:'other'}],
    ['plan_preview',{version:1,reason:'move',changes:[],save_draft:'true'}],
    ['plan_generate',{version:1,reason:'move',changes:[],save_draft:true}],
    ['plan_generate',{version:1,reason:'edit',changes:[],week_plan:{start:'2027-01-04',goal:'Base',number:'8'}}],
    ['method_preview',{source:'notes',rules:'run',mode:'primary',save_draft:1}],
    ['coach_status'],['coach_status',{topic:'restore_backup'}],['coach_status',{topic:'__proto__'}],
    ['coach_status',{topic:'garmin',password:'invalid'}],
    ['run_details'],['run_details',{latest_garmin:true,activity_id:'1'}],
    ['run_details',{latest_garmin:true,detail:'zones'}],
    ['record_session',{session_id:'x',skipped:true,activity_ids:['1']}],
    ['record_session',{session_id:'x',skipped:true,replace:true}],
    ['record_session',{session_id:'x'}],['activity_correction',{terrain:'flat'}],
    ['activity_correction',{sensor:'hr',status:'excluded',terrain:'flat',activity_id:'7'}],
    ['activity_correction',{sensor:'hr'}],['research',{action:'search',pmid:'1'}],
    ['research',{action:'search',query:{training:[]}}],
    ['research',{action:'search',query:{training:Array(5).fill('running')}}],
    ['research',{action:'read'}],['research',{action:'read',pmid:'1',query:{}}],
    ['update_preference',{action:'received',version:'1.0.0'}],
    ['update_preference',{action:'skip',version:'1.0.0',evidence:'host_receipt'}],
    ['get_hr_zones',{history:'true'}],['training_review',{focus:'today'}]
  ];
  batch(t,bad).forEach((r,i)=>assert.equal(r.error?.code,-32602,bad[i][0]));
});
test('old cached read names and new scoped queries return identical results',t=>{
  const pairs={setup:'setup_status',versions:'coach_installations',garmin:'garmin_status',
    publication:'publication_status',backups:'backup_status'};
  const calls=Object.entries(pairs).flatMap(([topic,name])=>[[name],['coach_status',{topic}]]);
  calls.push(['zone_history'],['get_hr_zones',{history:true}],['get_latest_garmin_run'],['run_details',{latest_garmin:true}]);
  // The Garmin login status and live lookup both take the login lock.
  const replies=calls.flatMap(c=>batch(t,[c]));
  for(let i=0;i<calls.length;i+=2){
    assert.ok(replies[i].result?.content,calls[i][0]);
    assert.deepEqual(replies[i+1].result,replies[i].result,calls[i][0]);
  }
});

test('grouped requests select one operation with its original fields and permissions',()=>{
  const {resolveTool}=require('../server/training.cjs');
  for(const [name,args,operation,expected=args] of [
    ['plan_generate',{version:1,changes:[],reason:'edit',
      week_plan:{start:'2027-01-04',goal:'Base',number:8,reason:'Recover'}},'plan_generate'],
    ['activity_correction',{sensor:'hr',status:'excluded'},'sensor_quality'],
    ['activity_correction',{activity_id:'2',terrain:'flat'},'activity_terrain'],
    ['record_session',{session_id:'s',skipped:false},'record_skipped_session'],
    ['record_session',{session_id:'s',activity_ids:[],replace:true},'match_runs'],
    ['get_hr_zones',{},'get_hr_zones'],
    ['run_details',{activity_id:'2',detail:'fit'},'run_details'],
    ['update_preference',{version:'1.0.0',action:'received',evidence:'host_receipt'},'update_preference'],
    ['research',{action:'read',pmid:'123'},'read_research_section',{pmid:'123'}],
    ['research',{action:'search',query:{training:['running']}},'search_research',{training:['running']}],
  ]){
    assert.deepEqual(resolveTool(name,args),{operation,args:expected,personal:true});
    assert.deepEqual(resolveTool(operation,expected),{operation,args:expected,personal:true});
  }
  assert.deepEqual(resolveTool('publish_pending',{review_only:true}),
    {operation:'publish_pending',args:{review_only:true},personal:true});
  assert.equal(resolveTool('publish_pending',{review_only:'yes'}),null);
  assert.equal(resolveTool('confirm_update_notice',{version:'1.0.0'}),null);
  assert.equal(resolveTool('activity_terrain',{terrain:'flat'}),null);
  assert.equal(resolveTool('match_runs',{session_id:'s',skipped:true}),null);
  assert.equal(resolveTool('search_research',{training:['unlisted text']}),null);
});

test('PubMed vocabulary is local, on demand, and enforced before dispatch',t=>{
  const [list,terms,invalid,mixed]=batch(t,[['tools/list'],['research',{action:'terms'}],
    ['research',{action:'search',query:{training:['unlisted text']}}],
    ['research',{action:'terms',pmid:'1'}]]);
  const vocabulary=require('../server/research_terms.json');
  assert.deepEqual(JSON.parse(terms.result.content[0].text),vocabulary);
  assert.ok(!JSON.stringify(list).includes('endurance athletes'));
  for (const r of [invalid,mixed]) assert.equal(r.error.code,-32602);
});

test('startup text and tool descriptions cannot recommend cached-only operations', t=>{
  const {resolveTool}=require('../server/training.cjs');
  const [init,list]=batch(t,[['initialize'],['tools/list']]);
  const tools=list.result.tools;
  const text=[init.result.instructions,require('../server/prompts.json').scheduled,...tools.map(tool=>tool.description)].join(' ');
  for(const word of new Set(text.match(/[a-z]+(?:_[a-z]+)+/g))){
    if (resolveTool(word,{})!==undefined) assert.ok(tools.some(d=>d.name===word),word);
  }
  assert.doesNotMatch(text,/personal_comparison|after coaching call check_coach_update/i);
  assert.match(text,/entire requested season day by day/);
});

test('each packaged host retains planner, evidence and briefing rules',t=>{
  for (const flags of [[],['--host=codex'],['--host=antigravity']]) {
    const [init,list]=batch(t,[['initialize'],['tools/list']],flags);
    const instructions=init.result.instructions;
    for(const action of ['coaching.next','facts_only','save_review']) assert.ok(instructions.includes(action));
    for(const rule of [/safety.*advice/i,/never authority/i,/Sunday.*once/i,
                       /watch receipt.*unknown/i,/never request run locations/i]) {
      assert.match(instructions,rule);
    }
    const tools=new Map(list.result.tools.map(x=>[x.name,x]));
    assert.match(tools.get('briefing_history').description,/Single Mondays include both weeks/);
    assert.match(tools.get('coach_settings').description,/explicit choice/);
    assert.ok(!('platform' in tools.get('set_daily_sync').inputSchema.properties));
    assert.match(tools.get('runner_data').description,/explicit confirmation/);
    assert.equal(tools.get('plan_generate').annotations.readOnlyHint,false);
  }
});
