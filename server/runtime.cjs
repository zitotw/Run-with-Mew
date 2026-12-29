'use strict';
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const {spawnSync} = require('node:child_process');

const catalog = require('./runtime-files.json');
const files = ['runtime-files.json', ...catalog.worker, ...catalog.desktop];
const localManifest = path.join(__dirname, 'manifest.json');
const manifestPath = fs.existsSync(localManifest) ? localManifest : path.join(__dirname, '..', 'manifest.json');
const manifest = JSON.parse(fs.readFileSync(manifestPath, 'utf8'));

function refreshWorker(server) {
  const library = path.join(os.homedir(), 'Library');
  const job = path.join(library, 'LaunchAgents', 'org.marathoncoach.daily.plist');
  if (!fs.existsSync(job)) return;
  const runtimePython = path.join(library, 'Application Support/MarathonCoach/garmin/python-0.2/bin/python');
  const python = [runtimePython, '/opt/homebrew/bin/python3', '/usr/local/bin/python3', '/usr/bin/python3'].find(fs.existsSync);
  const result = spawnSync(python, ['-I', path.join(server, 'worker.py')], {encoding:'utf8', timeout:10000});
  if (result.status !== 0) throw Error('晨報背景程式更新未完成。請重新開啟目前使用的應用程式以重試。');
}
async function supervise(action, ...args) {
  const python = await require('./garmin.cjs').findPython(true,false);
  const result = spawnSync(python, ['-I',path.join(__dirname,'upgrade.py'),action,...args],
    {encoding:'utf8',timeout:200000});
  if(result.status!==0) throw Error(result.stderr?.trim() || 'Upgrade status pending verification');
  if(result.stdout) process.stdout.write(result.stdout);
}
module.exports = {supervise,files, notices: catalog.notices, manifest, manifestPath, refreshWorker};
