"""Bounded native dependency graphs, not module/call or runtime architecture proof.

Policy: {"forbidden_edges": [["front", "storage"]]}. Names are exact.
CMake reads an existing build only: request codemodel-v2 AND cmakeFiles-v1
before explicitly configuring it. This module never configures business builds.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess

from workflow.structure import check_structure


def _names(value):
    if not isinstance(value, list) or not value or any(not isinstance(x, str) or not x.strip() for x in value):
        raise ValueError('Expected nonempty list of names')
    if len(set(value)) != len(value):
        raise ValueError('Duplicate names')
    return value


def _pairs(value, nodes, allow_empty=False):
    if not isinstance(value, list) or (not value and not allow_empty):
        raise ValueError('Expected explicit edge list')
    result = []
    for edge in value:
        if not isinstance(edge, list) or len(edge) != 2 or any(not isinstance(x, str) or x not in nodes for x in edge):
            raise ValueError('Malformed edge or unknown endpoint')
        result.append(tuple(edge))
    if len(result) != len(set(result)):
        raise ValueError('Duplicate edges')
    return set(result)


def evaluate(graph, policy, baseline=None):
    if not isinstance(graph, dict) or not isinstance(policy, dict) or set(policy) != {'forbidden_edges'}:
        raise ValueError('Expected graph and explicit forbidden_edges policy only')
    nodes = _names(graph.get('nodes'))
    edges = _pairs(graph.get('edges'), nodes, allow_empty=True)
    forbidden = _pairs(policy['forbidden_edges'], nodes)
    scope = graph.get('scope')
    if not isinstance(scope, dict) or not scope:
        raise ValueError('Missing graph scope')
    if 'targets' in scope or scope.get('language') in ('rust', 'cmake'):
        selected = _names(scope.get('targets'))
        if set(selected) - set(nodes) or any(source not in selected for source, _ in forbidden):
            raise ValueError('Policy source is outside selected graph targets')
    violations = edges & forbidden
    old = set()
    if baseline is not None:
        if not isinstance(baseline, dict) or baseline.get('schema_version') != 1:
            raise ValueError('Malformed baseline report')
        if baseline.get('scope') != scope or baseline.get('policy') != policy:
            raise ValueError('Baseline scope/policy mismatch')
        old_nodes = _names(baseline.get('nodes'))
        old_edges = _pairs(baseline.get('edges'), old_nodes, allow_empty=True)
        old = old_edges & _pairs(policy['forbidden_edges'], old_nodes)
        if _pairs(baseline.get('violations'), old_nodes, allow_empty=True) != old:
            raise ValueError('Baseline violations do not match graph')
        if baseline.get('status') != ('BLOCKED' if old else 'PASS'):
            raise ValueError('Baseline status does not match graph')
    ordered = lambda values: [list(x) for x in sorted(values)]
    return {'schema_version': 1, 'status': 'BLOCKED' if violations else 'PASS',
            'nodes': sorted(nodes), 'edges': ordered(edges), 'scope': scope,
            'policy': policy, 'violations': ordered(violations),
            'new_violations': ordered(violations - old),
            'preexisting_violations': ordered(violations & old),
            'resolved_violations': ordered(old - violations),
            'checks': len(forbidden), 'graph_edge_count': len(edges),
            'limitations': 'Dependency graph only; no module, call, runtime or build-success proof. '
                           'Input hashes record integrity, not authenticity. File API input mtimes '
                           'reject newer inputs but cannot detect backdated edits. Cargo without '
                           '--platform includes dependencies for all target platforms.'}


def run_native(argv, root, logs, timeout=60):
    """Preserve exact stdout/stderr and command even on missing tools/timeouts."""
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError('Timeout must be positive and finite')
    logs = Path(logs); logs.mkdir(parents=True, mode=0o700, exist_ok=False)
    stdout = stderr = ''; code = None; error = None
    try:
        result = subprocess.run(argv, cwd=root, capture_output=True, text=True, timeout=timeout)
        stdout, stderr, code = result.stdout, result.stderr, result.returncode
    except (OSError, subprocess.TimeoutExpired) as exc:
        decode = lambda x: x.decode(errors='replace') if isinstance(x, bytes) else (x or '')
        stdout, stderr = decode(getattr(exc, 'stdout', None)), decode(getattr(exc, 'stderr', None))
        error = str(exc)
    for name, value in [('stdout.log', stdout), ('stderr.log', stderr),
                        ('command.json', json.dumps({'command': argv, 'cwd': str(root), 'exit_code': code,
                                                     'error': error, 'timeout_seconds': timeout}, indent=2))]:
        path = logs / name; path.write_text(value); path.chmod(0o600)
    if code != 0 or not stdout.strip():
        raise ValueError('Native command failed, timed out or returned empty output; logs: ' + str(logs))
    return stdout


def cargo_graph(metadata, targets=None):
    try:
        packages = metadata['packages']; members = metadata['workspace_members']
        resolved = metadata['resolve']['nodes']
        if not isinstance(packages, list) or not isinstance(resolved, list):
            raise ValueError('Malformed Cargo graph')
        names = {p['id']: p['name'] for p in packages}
        _names(list(names.values())); _names(members)
        if len(names) != len(packages) or any(x not in names for x in members):
            raise ValueError('Duplicate or unknown Cargo package ID')
        workspace = [names[x] for x in members]
        selected = _names(targets) if targets is not None else workspace
        if set(selected) - set(workspace):
            raise ValueError('Unknown selected workspace target')
        ids = [n['id'] for n in resolved]
        if len(ids) != len(set(ids)) or set(ids) != set(names):
            raise ValueError('Incomplete or duplicate resolved package graph')
        edges = set()
        for node in resolved:
            if not isinstance(node['deps'], list):
                raise ValueError('Malformed resolved dependency list')
            for dep in node['deps']:
                if dep['pkg'] not in names:
                    raise ValueError('Unknown resolved dependency')
                if names[node['id']] in selected:
                    edges.add((names[node['id']], names[dep['pkg']]))
        return {'nodes': sorted(names.values()), 'edges': [list(x) for x in sorted(edges)],
                'scope': {'language': 'rust', 'targets': sorted(selected)}}
    except (KeyError, TypeError) as exc:
        raise ValueError('Malformed Cargo graph') from exc


def _json(path):
    return json.loads(Path(path).read_text())


def workspace_graph(metadata, targets=None):
    """Workspace-member-only Cargo graph; member names are unique by Cargo design.

    cargo_graph keys every resolved package by name and rejects duplicates,
    which real large workspaces legitimately violate through multi-version
    same-name third-party packages. Member-to-member edges keep the direction
    policy meaningful; external packages are excluded from edges and reported
    as per-member counts (dependents of an external crate never change the
    blast radius of workspace edits).
    """
    try:
        packages = {p['id']: p for p in metadata['packages']}
        members = metadata['workspace_members']
        if len(members) != len(set(members)) or any(x not in packages for x in members):
            raise ValueError('Unknown or duplicate workspace member id')
        names = {mid: packages[mid]['name'] for mid in members}
        if len(set(names.values())) != len(names):
            raise ValueError('Duplicate workspace member names')
        selected = sorted(targets) if targets else sorted(names.values())
        if set(selected) - set(names.values()):
            raise ValueError('Unknown selected workspace member')
        edges = set()
        external = {name: set() for name in names.values()}
        for node in metadata['resolve']['nodes']:
            if node['id'] not in names:
                continue
            source = names[node['id']]
            for dep in node['deps']:
                if dep['pkg'] in names:
                    edges.add((source, names[dep['pkg']]))
                else:
                    external[source].add(dep['pkg'])
        return ({'nodes': sorted(names.values()),
                 'edges': [list(x) for x in sorted(edges)],
                 'scope': {'language': 'rust', 'targets': sorted(selected),
                           'graph_kind': 'workspace members only'}},
                {name: len(values) for name, values in sorted(external.items())})
    except (KeyError, TypeError) as exc:
        raise ValueError('Malformed Cargo workspace graph') from exc


def _digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def cmake_graph(root, build, logs, targets=None, configuration=None):
    """Read codemodel-v2 and cmakeFiles-v1 replies; reject stale CMake inputs."""
    root, build, logs = Path(root).resolve(strict=True), Path(build).resolve(strict=True), Path(logs)
    reply = build / '.cmake/api/v1/reply'
    indexes = sorted(reply.glob('index-*.json'), key=lambda p: p.name)
    if not indexes:
        raise ValueError('Missing CMake File API index; request codemodel-v2 and cmakeFiles-v1 before configure')
    index = indexes[-1]; consumed = {}

    def read(name):
        if not isinstance(name, str) or Path(name).name != name or not name.endswith('.json'):
            raise ValueError('Unsafe File API reply name')
        path = reply / name
        if path.is_symlink():
            raise ValueError('Symlink File API reply')
        payload = path.read_bytes()
        data = json.loads(payload); consumed[name] = hashlib.sha256(payload).hexdigest()
        logs.mkdir(parents=True, mode=0o700, exist_ok=True)
        snapshot = logs / name
        snapshot.write_bytes(payload); snapshot.chmod(0o600)
        return data

    try:
        idx = read(index.name)
        def object_of(kind, major):
            objects = [x for x in idx['objects'] if x['kind'] == kind and x['version']['major'] == major]
            if len(objects) != 1:
                raise ValueError('Missing or ambiguous File API ' + kind)
            return read(objects[0]['jsonFile'])
        model = object_of('codemodel', 2)
        if Path(model['paths']['source']).resolve() != root or Path(model['paths']['build']).resolve() != build:
            raise ValueError('File API source/build scope mismatch')
        inputs = object_of('cmakeFiles', 1)
        hashes = {}
        if not inputs['inputs']:
            raise ValueError('Missing CMake input inventory')
        for item in inputs['inputs']:
            if item.get('isGenerated'):
                continue
            path = Path(item['path'])
            if not path.is_absolute():
                path = root / path
            if path.stat().st_mtime_ns > index.stat().st_mtime_ns:
                raise ValueError('Stale File API: CMake input newer than configure index: ' + str(path))
            hashes[str(path)] = _digest(path)
        configs = model['configurations']
        if configuration is None and len(configs) != 1:
            raise ValueError('Select an explicit CMake configuration')
        choices = [x for x in configs if configuration is None or x['name'] == configuration]
        if len(choices) != 1:
            raise ValueError('Unknown or ambiguous CMake configuration')
        config = choices[0]; entries = config['targets']
        names = {x['id']: x['name'] for x in entries}
        _names(list(names.values()))
        if len(entries) != len(names):
            raise ValueError('Duplicate CMake target IDs')
        selected = _names(targets) if targets is not None else list(names.values())
        if set(selected) - set(names.values()):
            raise ValueError('Unknown selected CMake target')
        edges = set()
        for entry in entries:
            target = read(entry['jsonFile'])
            if target['id'] != entry['id'] or target['name'] != entry['name']:
                raise ValueError('CMake target reply identity mismatch')
            for dep in target.get('dependencies', []):
                if dep['id'] not in names:
                    raise ValueError('Unknown CMake dependency ID')
                if entry['name'] in selected:
                    edges.add((entry['name'], names[dep['id']]))
        return {'nodes': sorted(names.values()), 'edges': [list(x) for x in sorted(edges)],
                'scope': {'language': 'cmake', 'root': str(root), 'build_dir': str(build),
                          'configuration': config['name'], 'targets': sorted(selected)},
                'provenance': {'file_api_sha256': consumed, 'cmake_input_sha256': hashes,
                               'generator': idx['cmake']['generator'], 'cmake': idx['cmake']['version']}}
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError('Malformed CMake File API graph') from exc


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--language', choices=('python', 'rust', 'cmake'), required=True)
    parser.add_argument('--scope', choices=('all', 'workspace'), default='all',
                        help='rust graph scope: all packages (legacy default) or '
                             'workspace members only (required for large workspaces '
                             'with multi-version same-name external packages)')
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--policy', type=Path, required=True)
    parser.add_argument('--log-dir', type=Path, required=True)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--target', action='append')
    parser.add_argument('--source', action='append')
    parser.add_argument('--build-dir', type=Path)
    parser.add_argument('--configuration')
    parser.add_argument('--feature', action='append', default=[])
    parser.add_argument('--all-features', action='store_true')
    parser.add_argument('--no-default-features', action='store_true')
    parser.add_argument('--platform')
    parser.add_argument('--timeout', type=float, default=60)
    args = parser.parse_args(argv)
    try:
        root = args.root.resolve(strict=True); logs = args.log_dir.resolve()
        if root == logs or root in logs.parents:
            raise ValueError('Logs must be outside source root')
        if not root.is_dir() or not math.isfinite(args.timeout) or args.timeout <= 0:
            raise ValueError('Invalid root or timeout')
        if args.language != 'rust' and (args.feature or args.all_features or args.no_default_features or args.platform):
            raise ValueError('Cargo selectors require Rust')
        if args.language != 'cmake' and (args.build_dir or args.configuration):
            raise ValueError('CMake selectors require CMake')
        if args.language != 'python' and args.source:
            raise ValueError('Source paths require Python')
        if args.scope != 'all' and args.language != 'rust':
            raise ValueError('Graph scope selection requires Rust')
        logs.mkdir(parents=True, mode=0o700, exist_ok=False)
        policy = _json(args.policy)
        provenance = {}
        if args.language == 'rust':
            version = run_native(['cargo', '--version'], root, logs / 'version', args.timeout)
            command = ['cargo', 'metadata', '--format-version', '1', '--offline', '--locked',
                       '--manifest-path', str(root / 'Cargo.toml')]
            if args.feature: command += ['--features', ','.join(args.feature)]
            if args.all_features: command += ['--all-features']
            if args.no_default_features: command += ['--no-default-features']
            if args.platform: command += ['--filter-platform', args.platform]
            metadata = json.loads(run_native(command, root, logs / 'metadata', args.timeout))
            if args.scope == 'workspace':
                graph, external = workspace_graph(metadata, args.target)
                provenance = {'cargo_version': version.strip(),
                              'metadata_sha256': _digest(logs / 'metadata/stdout.log'),
                              'manifest_sha256': {str(p['manifest_path']): _digest(p['manifest_path'])
                                                  for p in metadata['packages']
                                                  if p['id'] in metadata['workspace_members']},
                              'external_dependency_counts': external,
                              'lock_sha256': _digest(root / 'Cargo.lock')}
            else:
                graph = cargo_graph(metadata, args.target)
                provenance = {'cargo_version': version.strip(),
                              'metadata_sha256': _digest(logs / 'metadata/stdout.log'),
                              'manifest_sha256': {str(p['manifest_path']): _digest(p['manifest_path'])
                                                  for p in metadata['packages']},
                              'lock_sha256': _digest(root / 'Cargo.lock')}
            graph['scope'].update(root=str(root), features=sorted(args.feature), all_features=args.all_features,
                                  no_default_features=args.no_default_features, platform=args.platform,
                                  dependency_kinds='all resolved kinds, including dev/build')
        elif args.language == 'cmake':
            if not args.build_dir:
                raise ValueError('CMake requires existing --build-dir')
            version = run_native(['cmake', '--version'], root, logs / 'version', args.timeout)
            graph = cmake_graph(root, args.build_dir, logs / 'file-api', args.target, args.configuration)
            provenance = graph.pop('provenance'); provenance['observed_cmake_version'] = version.strip()
        else:
            if not args.source or args.target:
                raise ValueError('Python requires --source and does not accept --target')
            if not isinstance(policy, dict) or set(policy) != {'forbidden_edges'} or not isinstance(policy['forbidden_edges'], list):
                raise ValueError('Malformed Python policy')
            nodes = set()
            for pair in policy['forbidden_edges']:
                if not isinstance(pair, list) or len(pair) != 2 or any(not isinstance(x, str) or not x or ':' in x for x in pair):
                    raise ValueError('Malformed Python forbidden edge')
                nodes.update(pair)
            files = set()
            for source in args.source:
                path = (root / source).resolve(strict=True)
                if root not in path.parents:
                    raise ValueError('Source escaped root or selected root itself')
                files.update(path.rglob('*.py') if path.is_dir() else [path])
            if not files or any(p.suffix != '.py' or p.is_symlink() or root not in p.resolve().parents for p in files):
                raise ValueError('No Python files or unsafe selected source')
            modules = ['.'.join(p.relative_to(root).with_suffix('').parts).removesuffix('.__init__') for p in files]
            if any(not any(m == source or m.startswith(source + '.') for m in modules)
                   for source, _ in policy['forbidden_edges']):
                raise ValueError('Python policy source does not match selected modules')
            source_hashes = {str(p.relative_to(root)): _digest(p) for p in sorted(files)}
            result = check_structure(root, args.source, [':'.join(pair) for pair in policy['forbidden_edges']])
            if source_hashes != {str(p.relative_to(root)): _digest(p) for p in sorted(files)}:
                raise ValueError('Python source changed during import check')
            (logs / 'python-imports.json').write_text(json.dumps(result, indent=2))
            edges = set()
            for source, target in policy['forbidden_edges']:
                if any((v['module'] == source or v['module'].startswith(source + '.')) and
                       (v['forbidden_import'] == target or v['forbidden_import'].startswith(target + '.'))
                       for v in result['violations']):
                    edges.add((source, target))
            graph = {'nodes': sorted(nodes), 'edges': [list(x) for x in sorted(edges)],
                     'scope': {'language': 'python', 'root': str(root), 'sources': sorted(args.source),
                               'graph_kind': 'policy-matched static imports only'}}
            provenance = {'checked_files': result['checks'], 'checker': 'workflow.structure.check_structure',
                          'source_sha256': source_hashes}
        result = evaluate(graph, policy, _json(args.baseline) if args.baseline else None)
        result['provenance'] = provenance; result['log_dir'] = str(logs)
        (logs / 'report.json').write_text(json.dumps(result, indent=2) + '\n')
        print(json.dumps(result)); return 0 if result['status'] == 'PASS' else 1
    except (OSError, ValueError, SyntaxError) as exc:
        print(json.dumps({'status': 'BLOCKED', 'error': str(exc), 'log_dir': str(args.log_dir)}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
