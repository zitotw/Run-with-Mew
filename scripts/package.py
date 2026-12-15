"""Build both desktop packages from the same public runtime and manifest."""
import argparse
import json
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument('--repository', metavar='OWNER/REPO', help='set the release source in both checkout and bundle')
args = parser.parse_args()
manifest_path = root / 'manifest.json'
manifest = json.loads(manifest_path.read_bytes())
if manifest.get('display_name') != 'Coach Mew':
    parser.error('display_name must be Coach Mew for desktop installation')
if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', manifest.get('name', '')):
    parser.error('name must contain only lowercase ASCII letters, digits and hyphens')
if not re.fullmatch(r'(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)', manifest.get('version', '')):
    parser.error('version must use three numeric components')
if args.repository:
    if (not re.fullmatch(r'[A-Za-z0-9-]+/[A-Za-z0-9_.-]+', args.repository)
            or args.repository.split('/')[1] in ('.', '..')):
        parser.error('expected a public GitHub OWNER/REPO')
    manifest['repository'] = dict(type='git', url=f'https://github.com/{args.repository}.git')
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
catalog = json.loads((root / 'server/runtime-files.json').read_text())
files = ['manifest.json', 'README.md', 'AGENTS.md', 'scripts/install.cjs', 'scripts/desktop.cjs', 'scripts/package.py',
         'scripts/start-mcp.sh', *catalog['notices']]
files += ['server/' + name for name in ['runtime-files.json', *catalog['worker'], *catalog['desktop']]]


def archive(name, members):
    out = root / 'dist' / name
    out.parent.mkdir(exist_ok=True)
    with ZipFile(out, 'w') as package:
        for member, data in members.items():
            if not all(re.fullmatch(r'[A-Za-z0-9_.-]+', part) and part not in ('.', '..')
                       for part in member.split('/')):
                raise ValueError('Invalid package path: ' + member)
            info = ZipInfo(member, (2026, 1, 1, 0, 0, 0))
            info.external_attr = 0o100644 << 16
            package.writestr(info, data, compress_type=ZIP_DEFLATED)
    print(out.name)


def metadata(value):
    return json.dumps(value, ensure_ascii=False, indent=2) + '\n'


def local_server(host):
    # Codex resolves a relative cwd against the installed plugin. Antigravity expands PLUGIN_ROOT.
    base = '.' if host == 'codex' else '${PLUGIN_ROOT}'
    return {'command': '/bin/sh', 'cwd': base, 'args': [base + '/scripts/start-mcp.sh',
            base + '/server/main.cjs', '--host=' + host]}


version = manifest['version']
payload = {name: (root / name).read_bytes() for name in files}
archive(f'marathon-coach-v{version}.mcpb', payload)

name = 'coach-mew'
plugin = dict(name=name, version=version, description=manifest['description'])
display = manifest['display_name']
folder = 'plugins/' + name
plugin_files = {
    **payload,
    '.codex-plugin/plugin.json': metadata({**plugin, 'mcpServers': './.mcp.json',
                                           'interface': {'displayName': display}}),
    '.mcp.json': metadata({'mcpServers': {name: local_server('codex')}}),
    '.antigravity-plugin/plugin.json': metadata({**plugin, 'displayName': display}),
    'mcp_config.json': metadata({'mcpServers': {name: local_server('antigravity')}}),
}
marketplace = {'name': 'run-with-mew', 'plugins': [
    {'name': name, 'source': {'source': 'local', 'path': './' + folder},
     'policy': {'installation': 'AVAILABLE', 'authentication': 'ON_INSTALL'}, 'category': 'Productivity'}]}
archive(f'coach-mew-desktop-v{version}.zip', {
    'install.cjs': payload['scripts/desktop.cjs'],
    'AGENTS.md': payload['AGENTS.md'],
    '.agents/plugins/marketplace.json': metadata(marketplace),
    **{doc: payload[doc] for doc in ['README.md', *catalog['notices']]},
    **{folder + '/' + member: data for member, data in plugin_files.items()}})
