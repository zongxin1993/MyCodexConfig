"""Deterministic architecture review report: ratchet, cycles, change impact, pub surface.

Advisory layer only. The blocking gate stays workflow.architecture (check_architecture.py);
this report never changes gate semantics. Everything a review may claim about structure
must cite this JSON: ratchet nodes/edges, cycle components, impact closure ids or
file:line entries from the public surface inventory. Mermaid is rendered from the same
graph data so the report author cannot draw edges that do not exist.
"""
import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
from pathlib import Path

from .architecture import cargo_graph, cmake_graph, evaluate, run_native, _digest, _json

PUB = re.compile(
    r'^\s*pub\s+(?:(?:unsafe|async|extern|default|auto)\s+)*'
    r'(?P<kind>fn|struct|enum|union|trait|type|const|static|mod|use)\b'
    r'[^=;{(]*?(?P<name>[A-Za-z_][A-Za-z0-9_]*)')
PUB_USE = re.compile(r'^\s*pub\s+use\s+(?P<target>[^;]+)')


def workspace_graph(metadata, targets=None):
    """Workspace-member-only Cargo graph; member names are unique by Cargo design.

    cargo_graph keys every resolved package by name and rejects duplicates, which
    real large workspaces violate through multi-version third-party packages. The
    review graph only needs member-to-member edges; external dependencies become
    per-member counts (dependents of an external crate never change blast radius).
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


def cycles(graph):
    """Tarjan strongly connected components with size>1 or a self-loop."""
    nodes = graph['nodes']
    edges = [tuple(edge) for edge in graph['edges']]
    edge_set = set(edges)
    adjacency = {node: [] for node in nodes}
    for source, target in edges:
        adjacency[source].append(target)
    index_of = {}
    low = {}
    stack = []
    on_stack = set()
    result = []
    counter = [0]

    def strongconnect(root):
        work = [(root, iter(adjacency[root]))]
        index_of[root] = low[root] = counter[0]
        counter[0] += 1
        stack.append(root)
        on_stack.add(root)
        while work:
            node, children = work[-1]
            advanced = False
            for child in children:
                if child not in index_of:
                    index_of[child] = low[child] = counter[0]
                    counter[0] += 1
                    stack.append(child)
                    on_stack.add(child)
                    work.append((child, iter(adjacency[child])))
                    advanced = True
                    break
                if child in on_stack:
                    low[node] = min(low[node], index_of[child])
            if advanced:
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index_of[node]:
                component = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                if len(component) > 1 or (node, node) in edge_set:
                    result.append(sorted(component))
        return

    for node in nodes:
        if node not in index_of:
            strongconnect(node)
    return sorted(result)


def map_files_to_nodes(files, package_roots):
    """Longest-prefix file->node mapping in one path namespace; '' matches any path."""
    changed = set()
    unmapped = []
    for file in files:
        best = None
        for directory, node in package_roots.items():
            prefix = '' if directory in ('', '.') else directory.rstrip('/') + '/'
            if prefix == '' or file == directory or file.startswith(prefix):
                if best is None or len(prefix) > best[0]:
                    best = (len(prefix), node)
        if best is None:
            unmapped.append(file)
        else:
            changed.add(best[1])
    return sorted(changed), sorted(unmapped)


def reverse_closure(graph):
    """node -> set of nodes that transitively depend on it (dependents)."""
    reverse = {node: set() for node in graph['nodes']}
    for source, target in graph['edges']:
        reverse[target].add(source)
    affected = {}
    for node in graph['nodes']:
        seen = set()
        frontier = [node]
        while frontier:
            current = frontier.pop()
            for dependent in reverse[current]:
                if dependent not in seen:
                    seen.add(dependent)
                    frontier.append(dependent)
        affected[node] = sorted(seen)
    return affected


def public_surface(root, package_roots):
    """Stdlib regex inventory of top-level `pub` items; pub(crate) etc. are not public."""
    crates = {}
    items = []
    for directory, node in sorted(package_roots.items(), key=lambda x: x[1]):
        source = Path(directory) / 'src'
        found = set()
        if not source.is_dir():
            crates[node] = []
            continue
        for path in sorted(source.rglob('*.rs')):
            if path.is_symlink() or 'target' in path.parts:
                continue
            text = path.read_text(encoding='utf-8', errors='replace')
            for number, line in enumerate(text.splitlines(), 1):
                match = PUB.match(line)
                if not match:
                    continue
                kind = match.group('kind')
                if kind == 'use':
                    use = PUB_USE.match(line)
                    label = use.group('target').strip() if use else match.group('name')
                else:
                    label = match.group('name')
                found.add(kind + ' ' + label)
                items.append({'crate': node, 'kind': kind, 'name': label,
                              'file': str(path.relative_to(root)), 'line': number})
        crates[node] = sorted(found)
    digest = hashlib.sha256(json.dumps(items, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return {'method': 'regex-stdlib', 'crates': crates, 'items': items,
            'counts': {node: len(values) for node, values in crates.items()},
            'items_sha256': digest}


def render_mermaid(graph, impact=None, cycle_nodes=frozenset()):
    """Mermaid flowchart rendered from the graph data itself; ids are positional."""
    node_id = {node: 'N%d' % index for index, node in enumerate(graph['nodes'])}
    lines = ['flowchart TD']
    for node in graph['nodes']:
        lines.append('%s["%s"]' % (node_id[node], node.replace('"', "'")))
    for source, target in graph['edges']:
        lines.append('%s --> %s' % (node_id[source], node_id[target]))
    classes = {}
    if impact:
        for name in impact.get('changed_nodes', []):
            classes.setdefault('changed', []).append(name)
        for name in impact.get('affected_nodes', []):
            classes.setdefault('affected', []).append(name)
    if cycle_nodes:
        classes['cycle'] = sorted(cycle_nodes & set(graph['nodes']))
    if classes.get('changed'):
        lines.append('classDef changed stroke:#c0392b,stroke-width:2px')
        lines.append('class ' + ','.join(node_id[n] for n in classes['changed']) + ' changed')
    if classes.get('affected'):
        lines.append('classDef affected stroke:#e67e22')
        lines.append('class ' + ','.join(node_id[n] for n in classes['affected']) + ' affected')
    if classes.get('cycle'):
        lines.append('classDef cycle stroke:#8e44ad,stroke-width:2px')
        lines.append('class ' + ','.join(node_id[n] for n in classes['cycle']) + ' cycle')
    return '\n'.join(lines) + '\n'


def git_output(root, argv):
    result = subprocess.run(['git', '-C', str(root), *argv], capture_output=True, text=True)
    if result.returncode != 0:
        raise ValueError('git %s failed: %s' % (' '.join(argv), result.stderr.strip()))
    return result.stdout


def build_report(root, graph, policy, baseline=None, metadata=None, diff_base=None,
                 member_dirs=None, external_counts=None):
    ratchet = evaluate(graph, policy, baseline)
    found = cycles(graph)
    report = {'schema_version': 1, 'status': ratchet['status'], 'ratchet': ratchet,
              'cycles': found}
    if external_counts is not None:
        report['external_dependency_counts'] = external_counts
    if metadata is not None and diff_base:
        rel_roots = {}
        for directory, name in (member_dirs or {}).items():
            try:
                relative = Path(directory).relative_to(root)
            except ValueError:
                continue
            rel_roots['' if str(relative) == '.' else str(relative)] = name
        head = git_output(root, ['rev-parse', 'HEAD']).strip()
        files = git_output(root, ['diff', '--name-only', diff_base + '...' + head]).splitlines()
        changed, unmapped = map_files_to_nodes(files, rel_roots)
        closure = reverse_closure(graph)
        affected = sorted({node for changed_node in changed for node in closure[changed_node]})
        report['impact'] = {'diff_base': diff_base, 'head': head,
                            'changed_files': files, 'unmapped_files': unmapped,
                            'changed_nodes': changed, 'affected_nodes': affected}
    if member_dirs is not None:
        report['public_surface'] = public_surface(root, member_dirs)
    cycle_nodes = {node for component in found for node in component}
    report['mermaid'] = render_mermaid(graph, report.get('impact'), frozenset(cycle_nodes))
    report['limitations'] = (
        'Advisory report; the blocking gate remains check_architecture (same ratchet). '
        'Graph is scoped to workspace members; external packages appear only as '
        'per-member counts. Public surface is a top-level pub regex inventory, not a '
        'resolved API signature list. Impact closure is crate-level over resolved '
        'dependency edges; file-level call impact needs per-symbol analysis. Cycles are '
        'graph-level (Cargo itself rejects package cycles, so empty rust cycles are '
        'expected). Mermaid is rendered from this JSON graph and must not be hand-edited.')
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--language', choices=('rust', 'cmake'), default='rust')
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--policy', type=Path, required=True)
    parser.add_argument('--log-dir', type=Path, required=True)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--metadata', type=Path,
                        help='pre-captured cargo metadata JSON (skips cargo invocation)')
    parser.add_argument('--build-dir', type=Path)
    parser.add_argument('--configuration')
    parser.add_argument('--target', action='append')
    parser.add_argument('--feature', action='append', default=[])
    parser.add_argument('--all-features', action='store_true')
    parser.add_argument('--no-default-features', action='store_true')
    parser.add_argument('--platform')
    parser.add_argument('--diff-base', help='git revision for the change impact closure')
    parser.add_argument('--online', action='store_true',
                        help='allow cargo metadata to fetch missing registry cache entries')
    parser.add_argument('--timeout', type=float, default=60)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--mermaid-out', type=Path)
    args = parser.parse_args(argv)
    try:
        root = args.root.resolve(strict=True)
        logs = args.log_dir.resolve()
        if root == logs or root in logs.parents:
            raise ValueError('Logs must be outside source root')
        if not math.isfinite(args.timeout) or args.timeout <= 0:
            raise ValueError('Invalid timeout')
        policy = _json(args.policy)
        metadata = None
        member_dirs = None
        external_counts = None
        if args.language == 'rust':
            if args.metadata:
                metadata = _json(args.metadata)
                graph, external_counts = workspace_graph(metadata, args.target)
                graph['scope'].update(root=str(root), metadata_replay=True)
                provenance = {'metadata_sha256': _digest(args.metadata), 'metadata_replay': True}
            else:
                command = ['cargo', 'metadata', '--format-version', '1',
                           *([] if args.online else ['--offline']), '--locked',
                           '--manifest-path', str(root / 'Cargo.toml')]
                if args.feature:
                    command += ['--features', ','.join(args.feature)]
                if args.all_features:
                    command += ['--all-features']
                if args.no_default_features:
                    command += ['--no-default-features']
                if args.platform:
                    command += ['--filter-platform', args.platform]
                logs.mkdir(parents=True, mode=0o700, exist_ok=False)
                metadata = json.loads(run_native(command, root, logs / 'metadata', args.timeout))
                graph, external_counts = workspace_graph(metadata, args.target)
                graph['scope'].update(root=str(root))
                provenance = {'metadata_sha256': _digest(logs / 'metadata/stdout.log')}
            packages = {p['id']: p for p in metadata['packages']}
            member_dirs = {}
            for member_id in metadata['workspace_members']:
                # Resolve symlinks (macOS /var -> /private/var) so member dirs
                # share root.resolve()'s namespace; otherwise mapping is
                # silently empty under symlinked workspace paths.
                directory = str(Path(packages[member_id]['manifest_path']).parent.resolve())
                if Path(directory).is_relative_to(root):
                    member_dirs[directory] = packages[member_id]['name']
        else:
            if not args.build_dir:
                raise ValueError('CMake requires existing --build-dir')
            logs.mkdir(parents=True, mode=0o700, exist_ok=False)
            graph = cmake_graph(root, args.build_dir, logs / 'file-api', args.target,
                                args.configuration)
            graph.pop('provenance', None)
            provenance = {'cmake_file_api': True}
        report = build_report(root, graph, policy,
                              baseline=_json(args.baseline) if args.baseline else None,
                              metadata=metadata if args.language == 'rust' else None,
                              diff_base=args.diff_base,
                              member_dirs=member_dirs, external_counts=external_counts)
        report['provenance'] = provenance
        payload = json.dumps(report, indent=2) + '\n'
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(payload, encoding='utf-8')
        else:
            print(payload)
        if args.mermaid_out:
            args.mermaid_out.parent.mkdir(parents=True, exist_ok=True)
            args.mermaid_out.write_text(report['mermaid'], encoding='utf-8')
        return 0
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(json.dumps({'status': 'ERROR', 'error': str(exc)}), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
