'use strict';
const {execFile} = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {promisify} = require('node:util');

const execute = promisify(execFile);
const interpreters = new Map();

async function findPython(personal, update) {
  const prefixes = ['/opt/homebrew/bin', '/usr/local/bin', '/Library/Frameworks/Python.framework/Versions/Current/bin'];
  const names = ['python3', 'python3.14', 'python3.13', 'python3.12'];
  const candidates = prefixes.flatMap(dir => names.map(name => path.join(dir, name)));
  // Include a supported Python installed by setup-python, pyenv or another explicit PATH.
  for (const dir of (process.env.PATH || '').split(path.delimiter)) {
    if (path.isAbsolute(dir)) candidates.push(...names.map(name=>path.join(dir,name)));
  }
  if (personal) candidates.push(path.join(os.homedir(), 'Library/Application Support/MarathonCoach/garmin/python-0.2/bin/python'));
  if (update) candidates.push('/usr/bin/python3');
  const minimum = update ? 9 : 12;
  for (const python of candidates) {
    if (!fs.existsSync(python)) continue;
    try {
      await execute(python, ['-I', '-c', 'import sys; sys.exit(not ((3,' + minimum + ') <= sys.version_info[:2] <= (3,14)))'], {timeout: 4000});
      return python;
    } catch {
      // A missing or incompatible interpreter does not disqualify later candidates.
    }
  }
  if (update) throw Error('檢查或安裝更新需要 macOS 版 Python 3.9–3.14。');
  throw Error('Garmin 連線需要 macOS 版 Python 3.12–3.14。請從 python.org 安裝後再試；範例課表可獨立使用。');
}

async function garminTool(action, args = {}, personal = false) {
  const update = action === 'check_coach_update' || action === 'apply_coach_update';
  const group = update ? 'update' : personal ? 'runner' : 'garmin';
  if (!interpreters.has(group)) interpreters.set(group, findPython(personal, update));
  const selection = interpreters.get(group);
  let python;
  try {
    python = await selection;
  } catch (error) {
    if (interpreters.get(group) === selection) interpreters.delete(group);
    throw error;
  }
  const script = path.join(__dirname, personal ? 'runner.py' : 'garmin.py');
  const task = execute(python, ['-I', script, action], {
    encoding: 'utf8', timeout: personal || action === 'get_latest_garmin_run' ? 450000 : 45000,
    env: {...process.env, MARATHON_COACH_NODE: process.execPath,
      COACH_LOGIN_LANGUAGE: action === 'connect_garmin' ? args.language ?? '' : ''},
    maxBuffer: 8 * 1024 * 1024
  });
  // A child that exits early can close stdin before the write finishes.
  task.child.stdin.on('error', () => {});
  task.child.stdin.end(JSON.stringify(args));
  let stdout;
  try {
    ({stdout} = await task);
  } catch (error) {
    if (error.code === 'ENOENT' && interpreters.get(group) === selection) interpreters.delete(group);
    throw Error('本機 Garmin 程序中斷，請查詢連線狀態。');
  }
  try {
    return JSON.parse(stdout);
  } catch {
    throw Error('本機 Garmin 程序未回傳有效結果。');
  }
}
module.exports = {garminTool};
