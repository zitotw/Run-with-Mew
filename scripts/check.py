"""Check the release source and preserve the identity of the tested ZIP."""
import argparse
import ast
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
    gate, publish = release['steps'][-2:]
    require(gate.get('run') == 'python3 scripts/acceptance.py "$TAG" --sha256 "$DIGEST"'
            and gate.get('env') == {'TAG': '${{ needs.build.outputs.tag }}', 'DIGEST': '${{ needs.build.outputs.sha256 }}'}
            and 'if' not in gate and publish.get('run') == 'bash scripts/release.sh',
            'Require evidence for the tested ZIP immediately before publication')
    matrix = jobs['test']['strategy']['matrix']
    expected = {('3.12', '18'), ('3.13', '22'), ('3.14', '24')}
    require(set(matrix) == {'include'} and len(matrix['include']) == len(expected)
            and {(row['python'], row['node']) for row in matrix['include']} == expected,
            'All supported Python and Node.js test pairs are required')
    steps = jobs['test']['steps']
    require(any(step.get('run') == 'python scripts/check.py --test-candidate'
                and 'if' not in step and step.get('env', {}).get('CANDIDATE_SHA256') == '${{ needs.build.outputs.sha256 }}'
                and step['env'].get('MEW_MATRIX_FAST') == "${{ matrix.python == '3.13' && '0' || '1' }}"
                for step in steps), 'Test the built ZIP in every matrix job')
    require(any(step.get('if') == "github.event_name == 'push' && startsWith(github.ref, 'refs/heads/test/v') && matrix.python == '3.13'"
                and step.get('env') == gate['env']
                and step.get('run', '').strip().splitlines() == [
                    'test "$GITHUB_REF_NAME" = "test/$TAG"', 'python scripts/acceptance.py "$TAG" --sha256 "$DIGEST"']
                for step in steps), 'Validate reports on candidate branches without publishing')
    require(any('python scripts/previous.py' in step.get('run','') and step.get('if')=="matrix.python == '3.13'" for step in steps)
            and '3.13' in [row['python'] for row in jobs['test']['strategy']['matrix']['include']],
            'Genuine historical releases are required')
    for name, job in jobs.items():
        if name in ('build', 'test'):
            require('if' not in job, 'Build and test jobs must always run')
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
    files = [ROOT / name for name in ['AGENTS.md', 'README.md', 'CHANGELOG.md', 'SECURITY.md', 'scripts/INSTALL.md']]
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


def check_runtime_files(folder):
    # Missing or unreferenced files need review. Never delete an apparent orphan automatically.
    catalog = json.loads((folder / 'runtime-files.json').read_bytes())
    files = catalog['worker'] + catalog['desktop']
    require(len(files) == len(set(files)), 'Duplicate runtime file')
    actual = {file.name for file in folder.iterdir() if file.is_file() and not file.name.startswith('.')}
    expected = set(files) | {'runtime-files.json'}
    require(actual == expected, 'Review unlisted or missing runtime files: ' + str(sorted(actual ^ expected)))
    # These processes are launched by the scheduler, installer, or desktop clients.
    pending = ['main.cjs', 'probe.cjs', 'runner.py', 'garmin.py', 'worker.py', 'upgrade.py']
    modules = {name for name in files if name.endswith(('.py', '.cjs'))}
    seen = set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        require(name in modules, 'Missing runtime entry: ' + name)
        seen.add(name)
        source = (folder / name).read_text()
        if name.endswith('.cjs'):
            pending.extend(re.findall(r'''require\(['"]\./([\w.-]+\.cjs)['"]\)''', source))
        else:
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.Import):
                    imports = [item.name for item in node.names]
                elif isinstance(node, ast.ImportFrom):
                    imports = [node.module]
                else:
                    continue
                pending.extend(module + '.py' for module in imports if module and module + '.py' in modules)
    require(seen == modules, 'Review unreachable runtime modules: ' + str(sorted(modules - seen)))


def check_source():
    check_runtime_files(ROOT / 'server')
    run(sys.executable, '-m', 'ruff', 'check', '--no-cache', '--select', 'E9,F,B006,B012,B023,PLE', 'scripts', 'server', 'test')
    run('sh', '-n', 'scripts/start-mcp.sh')
    run('bash', '-n', 'scripts/release.sh')
    for folder in ('server', 'scripts', 'test'):
        for path in (ROOT / folder).glob('*.cjs'):
            run('node', '--check', path)
    check_workflow((ROOT / '.github/workflows/test.yml').read_text())
    check_guides()


# R15 applies to distributed code and documentation, including generated installer copies.
# "marathon-coach-demo" remains an installation identity, and the startup probe is production code.
DEV_FILE = re.compile(r'(?:^|/)(?:tests?|fixtures?|dev|developer|examples?)(?:/|$)|'
                      r'(?:^|/)(?:demo|mock|fixture|dev|test|sample|garmin_acceptance)(?:[._-]|$)|'
                      r'[._-](?:test|spec|fixture|mock)[.]', re.I)
DEV_OPERATION = re.compile(
    r'(?<![a-z0-9_])(?:(?:test|dev|demo|fixture|mock)_[a-z0-9_]+|watch_trial|(?:cancel-)?watch-test|device-acceptance|'
    r'get_demo_week|record_demo_run|preview_move|move_workout|garmin_acceptance|'
    r'Coach Mew Test|馬拉松教練測試)(?![a-z0-9_])', re.I)


def check_distribution_boundary(name, data):
    require(not DEV_FILE.search(name), 'Development file in release: ' + name)
    if not name.endswith(('.py', '.cjs', '.json', '.sh', '.md')):
        return
    text = data.decode('utf-8')
    if name.endswith('.json'):
        text = json.dumps(json.loads(text), ensure_ascii=False)
    require(not DEV_OPERATION.search(text), 'Development operation in release: ' + name)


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
            check_distribution_boundary(key, data)
            if key in source:
                require(data == (ROOT / source[key]).read_bytes(), 'Wrong source for ' + key)
            if not key.endswith('.zip'):
                require(not PRIVATE.search(data), 'Possible private material in ' + key)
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
