"""Check the release source and preserve the identity of the tested ZIP."""
import argparse
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from zipfile import ZipFile

import yaml

ROOT = Path(__file__).resolve().parents[1]
VERSION = json.loads((ROOT / 'manifest.json').read_bytes())['version']
TAG = 'v' + VERSION
ZIP = ROOT / 'dist' / f'coach-mew-desktop-{TAG}.zip'
PLUGIN = 'plugins/coach-mew/'
PRIVATE = re.compile(rb'-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----|(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{30,}|/Users/[^/\s]+/|/home/[^/\s]+/')
FORBIDDEN = {'runner.json', 'garmin_tokens.json', 'credentials.json', 'auth.json', 'token.json'}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def run(*args, **kwargs):
    subprocess.run(args, cwd=ROOT, check=True, **kwargs)


def check_workflow(text):
    doc = yaml.load(text, Loader=yaml.BaseLoader)
    jobs = doc['jobs']
    require(doc['permissions'] == {'contents': 'read'}, 'Read-only default required')
    require(doc['on']['workflow_dispatch']['inputs']['publish']['default'] == 'false', 'Disable publish by default')
    release = jobs['release']
    require(set(release['needs']) == {'build', 'test'} and jobs['test']['needs'] == 'build',
            'Release must wait for the entire test matrix')
    require(release['if'] == "github.event_name == 'workflow_dispatch' && inputs.publish == true && github.ref == 'refs/heads/main'",
            'Publishing requires explicit dispatch on main')
    for name, job in jobs.items():
        permissions = job.get('permissions', doc['permissions'])
        required = 'write' if name == 'release' else 'read'
        require(permissions == {'contents': required}, 'Incorrect permission for ' + name)
        require('continue-on-error' not in job, 'Required job must block on failure')
        for step in job['steps']:
            require('continue-on-error' not in step, 'Required step must block on failure')
            if 'uses' in step:
                require(re.fullmatch(r'actions/[a-z-]+@[0-9a-f]{40}', step['uses']), 'Pin action revisions')
            if 'run' in step:
                run('bash', '-n', input=step['run'], text=True)


def check_guides():
    files = [ROOT / name for name in ['AGENTS.md', 'CHANGELOG.md', 'SECURITY.md', 'scripts/INSTALL.md']]
    files += sorted((ROOT / 'docs').glob('*.md'))
    files += sorted((ROOT / '.agents/skills').glob('*/SKILL.md'))
    for file in files:
        for link in re.findall(r'\]\(([^)#]+)', file.read_text()):
            if '://' not in link:
                target = (file.parent / link).resolve()
                require(target.is_relative_to(ROOT) and target.is_file(), f'Broken reference in {file.name}: {link}')
    require('## ' + TAG + '（' in (ROOT / 'CHANGELOG.md').read_text(), 'Missing version in CHANGELOG.md')
    review = date.fromisoformat((ROOT / 'docs/last-review.txt').read_text().strip())
    if (date.today() - review).days >= 90:
        print('::warning::Review project instructions, obsolete rules and uncovered failure cases.')


def check_source():
    run(sys.executable, '-m', 'ruff', 'check', '--no-cache', '--select', 'E9,F,B006,B012,B023,PLE', 'scripts', 'server', 'test')
    run('sh', '-n', 'scripts/start-mcp.sh')
    run('bash', '-n', 'scripts/release.sh')
    for folder in ('server', 'scripts', 'test'):
        for path in (ROOT / folder).glob('*.cjs'):
            run('node', '--check', path)
    check_workflow((ROOT / '.github/workflows/test.yml').read_text())
    check_guides()


def verify_zip(path, expected=''):
    require(path.stat().st_size <= 16 * 1024 * 1024, 'ZIP exceeds the updater size limit')
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    require(not expected or expected == digest, 'Candidate digest mismatch')
    catalog = json.loads((ROOT / 'server/runtime-files.json').read_bytes())
    names = ['manifest.json', 'README.md', *catalog['notices'], 'scripts/INSTALL.md', 'scripts/install.cjs',
             'scripts/desktop.cjs', 'scripts/start-mcp.sh', 'scripts/package.py', 'server/runtime-files.json']
    names += ['server/' + f for f in catalog['worker'] + catalog['desktop']]
    source = {PLUGIN + f: f for f in names}
    source.update({'AGENTS.md': 'scripts/INSTALL.md', 'install.cjs': 'scripts/desktop.cjs',
                   **{name: name for name in ['README.md', *catalog['notices']]}})
    generated = ['.agents/plugins/marketplace.json', PLUGIN + '.codex-plugin/plugin.json',
                 PLUGIN + '.antigravity-plugin/plugin.json', PLUGIN + '.mcp.json', PLUGIN + 'mcp_config.json']
    with ZipFile(path) as z:
        entries = z.infolist()
        require(len(entries) == len({f.filename.casefold() for f in entries}), 'Colliding ZIP entries')
        require(set(z.namelist()) == set(source).union(generated), 'Unexpected ZIP contents')
        require(sum(f.file_size for f in entries) <= 64 * 1024 * 1024, 'Archive exceeds expanded size limit')
        for item in entries:
            key = item.filename
            parts = key.split('/')
            require(all(re.fullmatch(r'[A-Za-z0-9._-]+', part) and part not in ('.', '..') for part in parts)
                    and item.external_attr >> 28 == 8, 'Unsafe ZIP entry')
            require(parts[-1].lower() not in FORBIDDEN and not parts[-1].startswith('runner.backup-'),
                    'Private state in release')
            data = z.read(item)
            if key in source:
                require(data == (ROOT / source[key]).read_bytes(), 'Wrong source for ' + key)
            if not key.endswith('.zip'):
                require(not PRIVATE.search(data), 'Possible private material in ' + key)
            if key.endswith('.json'):
                json.loads(data)
        market = json.loads(z.read(generated[0]))
        entry, = market['plugins']
        require(market['name'] == 'run-with-mew' and entry['name'] == 'coach-mew'
                and entry['source'] == {'source': 'local', 'path': './plugins/coach-mew'}, 'Wrong marketplace')
        for key in generated[1:3]:
            plugin = json.loads(z.read(key))
            require(plugin['version'] == VERSION and plugin['name'] == 'coach-mew', 'Plugin identity mismatch')
    print(f'{digest}  {path.name}', flush=True)
    return digest


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--build-only', action='store_true')
    mode.add_argument('--test-candidate', action='store_true')
    args = parser.parse_args()
    require(os.getenv('REQUESTED_TAG', '') in ('', TAG), 'Requested tag differs from manifest')
    if args.test_candidate:
        digest = os.environ['CANDIDATE_SHA256']
        require(re.fullmatch('[0-9a-f]{64}', digest), 'Missing candidate digest')
        verify_zip(ZIP, digest)
        run(sys.executable, 'scripts/package.py', '--legacy-only')
    else:
        check_source()
        run(sys.executable, 'scripts/package.py')
        digest = verify_zip(ZIP)
    if args.build_only:
        if os.getenv('GITHUB_OUTPUT'):
            with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
                print(f'filename={ZIP.name}\ntag={TAG}\nsha256={digest}', file=output)
        return
    run(sys.executable, '-m', 'unittest', 'discover', '-s', 'test')
    env = dict(os.environ, PATH=str(Path(sys.executable).parent) + os.pathsep + os.environ['PATH'],
               MEW_EXPECT_PYTHON=f'{sys.version_info.major}.{sys.version_info.minor}.')
    run('node', '--test', *sorted((ROOT / 'test').glob('*.test.cjs')), env=env)
    verify_zip(ZIP, digest)


if __name__ == '__main__':
    main()
