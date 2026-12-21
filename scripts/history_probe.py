"""Child-side observations for the historical tasks. No verdicts or expected values."""
import json
import os
from pathlib import Path
import shlex
import sys

WORK = Path.cwd()
SCRATCH = WORK / 'scratch'
sys.path.insert(0, str(WORK / 'source'))


def observe_guard():
    from workflow import guard
    store = guard.Store(SCRATCH / 'test state', 'sample')
    interpreter = SCRATCH / 'local Python'
    interpreter.symlink_to(sys.executable)
    flags = ['--state-dir', str(store.directory), '--session', store.session]

    def query(python, args, tail=''):
        command = shlex.join([str(python), guard.__file__, *args]) + tail
        return guard.status_query({'tool_name': 'Bash', 'tool_input': {'command': command}}, store)

    return {
        'ordinary': query(sys.executable, ['status', *flags]),
        'spaced': query(interpreter, ['status', *flags]),
        'reordered': query(sys.executable, [*flags, 'status']),
        'equals': query(sys.executable, ['--session=sample', 'status', '--state-dir=' + str(store.directory)]),
        'escaped': guard.read_only_command('cat file\\ ; git remote -v'),
        'other_session': query(sys.executable, ['status', *flags[:-1], 'other']),
        'extra': query(sys.executable, ['status', *flags], '; pwd'),
        'write': guard.read_only_command('cat file; touch other'),
    }


def observe_report(task):
    from workflow import architecture_report as report
    root = SCRATCH / 'source'
    alias = SCRATCH / 'alias'
    for name, source in [('core', 'pub fn first() {}\npub async fn second() {}\npub use net::other;\n'),
                         ('net', 'pub fn other() {}\n')]:
        crate = root / name
        (crate / 'src').mkdir(parents=True)
        (crate / 'Cargo.toml').touch()
        (crate / 'src/lib.rs').write_text(source)
    alias.symlink_to(root, target_is_directory=True)
    policy = SCRATCH / 'policy.json'
    policy.write_text(json.dumps({'forbidden_edges': [['core', 'net']]}))

    # Replay only external Git output and Cargo metadata. Both versions use
    # their actual report CLI and read real files through the symlink.
    def git_output(directory, argv):
        if argv == ['rev-parse', 'HEAD']:
            return 'b' * 40
        if argv == ['diff', '--name-only', 'base...' + 'b' * 40]:
            return 'core/src/lib.rs\n'
        raise ValueError('Unexpected Git query')

    report.git_output = git_output

    def read(path):
        metadata = SCRATCH / 'metadata.json'
        members = ['core', 'net']
        metadata.write_text(json.dumps({
            'packages': [{'id': m, 'name': m, 'manifest_path': str(path/m/'Cargo.toml')} for m in members],
            'workspace_members': members, 'resolve': {'nodes': [{'id': m, 'deps': []} for m in members]},
        }))
        output = SCRATCH / (path.name + '.json')
        code = report.main(['--root', str(path), '--policy', str(policy), '--log-dir', str(SCRATCH/'logs'),
                            '--metadata', str(metadata), '--diff-base', 'base', '--out', str(output)])
        if code:
            raise RuntimeError('Report CLI failed')
        return json.loads(output.read_text())

    def surface(data):
        return sorted([item[k] for k in ('crate', 'file', 'line', 'kind', 'name')]
                      for item in data['public_surface']['items'])

    ordinary = read(root)
    observations = {'ordinary': ordinary['impact']['changed_nodes'], 'surface': surface(ordinary)}
    if task == 'alias':
        via_alias = read(alias)
        observations.update(alias=via_alias['impact']['changed_nodes'], alias_surface=surface(via_alias))
    else:
        observations.update(positions={i['name']: i['position'] for i in ordinary['public_surface']['items']
                                       if 'position' in i},
                            symbols=sorted(ordinary.get('changed_symbols', []), key=lambda item: item['name']))
    return observations


if __name__ == '__main__':
    task, channel = sys.argv[1:]
    observations = observe_guard() if task == 'guard' else observe_report(task)
    os.write(int(channel), json.dumps(observations, allow_nan=False).encode())
