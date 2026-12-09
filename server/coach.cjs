'use strict';
const {spawnSync} = require('node:child_process');
const {mkdirSync} = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {randomUUID} = require('node:crypto');

function dateString(d) {
  return [d.getFullYear(), String(d.getMonth()+1).padStart(2,'0'), String(d.getDate()).padStart(2,'0')].join('-');
}
function daysAfter(start, n) {
  const d = new Date(start + 'T12:00:00');
  d.setDate(d.getDate() + n);
  return dateString(d);
}
function initial() {
  const now = new Date();
  const monday = daysAfter(dateString(now), (8 - (now.getDay() || 7)) % 7);
  const schedule = [[1,'easy','輕鬆跑',30],[3,'easy','輕鬆跑',35],[6,'long','長跑',65]];
  return {
    sample:true, runner:'小岑（虛構跑者）', week_start:monday, version:1,
    races:[{name:'海岸 10K（虛構）',date:daysAfter(monday,34),role:'練習賽'},
      {name:'春季馬拉松（虛構）',date:daysAfter(monday,83),role:'主要目標'}],
    sessions:schedule.map(([offset,kind,label,minutes])=>({
      id:kind+'-'+offset, date:daysAfter(monday,offset), label, minutes,
      completed:false, delivery:'範例預覽', activities:[]
    })), history:[]
  };
}
function database() {
  const dir = path.join(os.homedir(),'Library','Application Support','MarathonCoach','demo');
  mkdirSync(dir,{recursive:true,mode:0o700});
  return path.join(dir,'plan.sqlite3');
}
function query(file,sql) {
  const r = spawnSync('/usr/bin/sqlite3',['-batch','-bail','-cmd','.timeout 4000',file],{
    input:sql,encoding:'utf8',maxBuffer:8*1024*1024
  });
  if (r.status !== 0 || r.error) throw Error('無法存取本機範例資料庫，請確認磁碟空間及權限後再試。');
  return r.stdout.trim();
}
function sqlText(obj) { return "CAST(X'"+Buffer.from(JSON.stringify(obj)).toString('hex')+"' AS TEXT)"; }
function read(file) {
  const data=query(file,'CREATE TABLE IF NOT EXISTS demo (id INTEGER PRIMARY KEY, rev INTEGER, body TEXT); SELECT body FROM demo WHERE id=1;');
  if(data) return JSON.parse(data);
  query(file,'INSERT OR IGNORE INTO demo VALUES(1,1,'+sqlText(initial())+');');
  return JSON.parse(query(file,'SELECT body FROM demo WHERE id=1;'));
}
function calendar(s) {
  return {...s, days:Array.from({length:7},(_,i)=>{
    const date=daysAfter(s.week_start,i);
    return {date,session:s.sessions.find(w=>w.date===date)?.id || null};
  })};
}
function textArg(x, name, max=300) {
  if(typeof x!=='string'||!x.trim()||x.length>max) throw Error('請提供有效的 '+name);
  return x.trim();
}
function tool(name,args) {
  const file=database(), s=read(file);
  if(name==='get_demo_week') return calendar(s);
  const run=s.sessions.find(w=>w.id===args.session_id);
  if(!run) throw Error('請先查看範例課表並使用其中的 session_id。');
  if(!Number.isInteger(args.plan_version)||s.version!==args.plan_version) throw Error('課表版本已更新，請重新讀取範例課表。');
  let output;
  if(name==='preview_move' || name==='move_workout') {
    const date=textArg(args.to_date,'to_date',10);
    if(!calendar(s).days.some(d=>d.date===date)) throw Error('請選擇範例週內的日期。');
    if(run.completed) throw Error('已完成的課程受保護。');
    if(s.sessions.some(w=>w.date===date)) throw Error('請選擇目前空白的日期。');
    const reason=textArg(args.reason,'reason');
    const change={session_id:run.id,from:run.date,to:date,reason,minutes:run.minutes,
      delivery:args.local_only?'只改本機':'模擬 Garmin 行事曆變更',at:new Date().toISOString()};
    if(name==='preview_move') return {preview:true,plan_version:s.version,change};
    run.date=date; run.delivery=change.delivery; s.history.push(change); output={change};
  } else if(name==='record_demo_run') {
    const id=textArg(args.activity_id,'activity_id',100);
    const minutes=args.minutes, km=args.km;
    if(!Number.isFinite(minutes)||minutes<=0||minutes>1440||!Number.isFinite(km)||km<=0||km>500)
      throw Error('請提供有效的公里數與分鐘數。');
    const existing=s.sessions.find(w=>w.activities.some(a=>a.id===id));
    if(existing) {
      const a=existing.activities.find(a=>a.id===id);
      if(existing.id===run.id&&a.minutes===minutes&&a.km===km) return {already_recorded:true,session:run,version:s.version};
      throw Error('活動 ID 已用於另一筆紀錄。');
    }
    run.activities.push({id,date:run.date,minutes,km});
    run.completed=true;
    output={completed:true,session:run,planned_minutes:run.minutes,
      recorded_minutes:run.activities.reduce((n,a)=>n+a.minutes,0)};
  } else throw Error('未知工具');
  const revision=s.version++;
  if(query(file,'UPDATE demo SET rev='+s.version+',body='+sqlText(s)+' WHERE id=1 AND rev='+revision+'; SELECT changes();')!=='1')
    throw Error('其他對話已變更課表，請重新讀取。');
  return {sample:true,version:s.version,...output};
}
module.exports={tool};
