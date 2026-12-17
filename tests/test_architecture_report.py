"""Deterministic regressions for the architecture review report layer."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import install
from workflow.architecture_report import (build_report, cycles, main, map_files_to_nodes,
                                          public_surface, render_mermaid, reverse_closure,
                                          workspace_graph)

ROOT = Path(__file__).resolve().parents[1]


def graph(nodes, edges):
    return {'nodes': sorted(nodes), 'edges': [list(edge) for edge in edges],
            'scope': {'language': 'rust', 'targets': sorted(nodes)}}


class CycleTests(unittest.TestCase):
    def test_detects_components_and_self_loops_only(self):
        found = cycles(graph(['a', 'b', 'c', 'd', 'e'],
                             [('a', 'b'), ('b', 'c'), ('c', 'a'), ('d', 'd'), ('e', 'a')]))
        self.assertEqual(found, [['a', 'b', 'c'], ['d']])

    def test_acyclic_has_no_cycles(self):
        self.assertEqual(cycles(graph(['a', 'b', 'c'], [('a', 'b'), ('b', 'c')])), [])

    def test_deep_chain_without_recursion_limit(self):
        chain = [('n%04d' % i, 'n%04d' % (i + 1)) for i in range(5000)]
        nodes = ['n%04d' % i for i in range(5001)]
        self.assertEqual(cycles(graph(nodes, chain)), [])


class ImpactTests(unittest.TestCase):
    def test_longest_package_prefix_wins_and_unknown_files_are_unmapped(self):
        roots = {'/repo': 'root-pkg', '/repo/crates/core': 'core'}
        changed, unmapped = map_files_to_nodes(
            ['/repo/crates/core/src/lib.rs', '/repo/Cargo.toml', '/elsewhere/file'], roots)
        self.assertEqual(changed, ['core', 'root-pkg'])
        self.assertEqual(unmapped, ['/elsewhere/file'])

    def test_reverse_closure_collects_transitive_dependents(self):
        closure = reverse_closure(graph(['app', 'kernel', 'core'],
                                        [('app', 'kernel'), ('kernel', 'core')]))
        self.assertEqual(closure['core'], ['app', 'kernel'])
        self.assertEqual(closure['app'], [])


class PublicSurfaceTests(unittest.TestCase):
    SOURCE = (
        'pub fn alpha() {}\n'
        'pub(crate) fn hidden() {}\n'
        'pub struct Beta;\n'
        'pub use crate::other::Gamma;\n'
        'pub async fn delta() {}\n'
        'pub trait Marker {}\n'
        'mod inner {\n    pub fn nested() {}\n}\n'
    )

    def test_inventory_keeps_public_and_drops_restricted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'core' / 'src'
            source.mkdir(parents=True)
            (source / 'lib.rs').write_text(self.SOURCE, encoding='utf-8')
            surface = public_surface(root, {str(root / 'core'): 'core'})
            names = {item['kind'] + ' ' + item['name'] for item in surface['items']}
            self.assertIn('fn alpha', names)
            self.assertIn('struct Beta', names)
            self.assertIn('use crate::other::Gamma', names)
            self.assertIn('fn delta', names)
            self.assertIn('trait Marker', names)
            self.assertFalse(any('hidden' in name for name in names))
            self.assertEqual(surface['counts']['core'], len(surface['crates']['core']))
            self.assertEqual(len(surface['items_sha256']), 64)

    def test_changed_files_gain_navigation_positions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'core' / 'src'
            source.mkdir(parents=True)
            (source / 'lib.rs').write_text(self.SOURCE, encoding='utf-8')
            surface = public_surface(root, {str(root / 'core'): 'core'}, ['core/src/lib.rs'])
            anchored = {item['name']: item for item in surface['items'] if 'position' in item}
            self.assertEqual(anchored['alpha']['position'], {'line': 0, 'character': 7})
            self.assertEqual(anchored['delta']['position'], {'line': 4, 'character': 13})
            self.assertEqual(anchored['nested']['position'], {'line': 7, 'character': 11})
            self.assertNotIn('Gamma', anchored)
            unanchored = public_surface(root, {str(root / 'core'): 'core'})
            self.assertFalse(any('position' in item for item in unanchored['items']))


class MermaidTests(unittest.TestCase):
    def test_render_is_graph_data_with_impact_classes(self):
        model = graph(['onlyalpha-core', 'onlyalpha-net'], [('onlyalpha-net', 'onlyalpha-core')])
        text = render_mermaid(model, {'changed_nodes': ['onlyalpha-core'],
                                      'affected_nodes': ['onlyalpha-net']}, frozenset())
        self.assertTrue(text.startswith('flowchart TD'))
        self.assertIn('["onlyalpha-core"]', text)
        self.assertIn('-->', text)
        self.assertIn('classDef changed', text)
        self.assertIn('classDef affected', text)

    def test_quotes_in_labels_cannot_break_the_diagram(self):
        text = render_mermaid(graph(['we"ird'], []))
        self.assertIn('["we\'ird"]', text)


class ReportTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / 'repo'
        for crate, text in (('core', 'pub fn core_api() {}\n'), ('net', 'pub use core::core_api;\n')):
            source = self.root / 'crates' / crate / 'src'
            source.mkdir(parents=True)
            (source / 'lib.rs').write_text(text, encoding='utf-8')
            (self.root / 'crates' / crate / 'Cargo.toml').write_text(
                '[package]\nname = "%s"\nversion = "0.1.0"\n' % crate, encoding='utf-8')
        (self.root / 'Cargo.toml').write_text('[workspace]\nmembers = []\n', encoding='utf-8')
        self.metadata = {
            'packages': [
                {'id': 'core', 'name': 'core', 'manifest_path': str(self.root / 'crates/core/Cargo.toml')},
                {'id': 'net', 'name': 'net', 'manifest_path': str(self.root / 'crates/net/Cargo.toml')},
                {'id': 'log', 'name': 'log', 'manifest_path': '/outside/registry/log/Cargo.toml'},
                {'id': 'log2', 'name': 'log', 'manifest_path': '/outside/registry/log2/Cargo.toml'},
            ],
            'workspace_members': ['core', 'net'],
            'resolve': {'nodes': [{'id': 'core', 'deps': [{'pkg': 'log'}]},
                                  {'id': 'net', 'deps': [{'pkg': 'core'}]},
                                  {'id': 'log', 'deps': []}, {'id': 'log2', 'deps': []}]},
        }
        git = ['git', '-c', 'user.name=T', '-c', 'user.email=t@example.invalid',
               '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=/dev/null']
        run = lambda *args: subprocess.run(git + ['-C', str(self.root), *args],
                                           capture_output=True, text=True, check=True)
        run('init', '--template=', '--initial-branch=main')
        run('add', '--all')
        run('commit', '-m', 'base')
        self.base = subprocess.run(
            git + ['-C', str(self.root), 'rev-parse', 'HEAD'],
            capture_output=True, text=True, check=True).stdout.strip()
        (self.root / 'crates/core/src/lib.rs').write_text(
            'pub fn core_api() {}\npub fn new_api() {}\n', encoding='utf-8')
        run('add', '--all')
        run('commit', '-m', 'touch core')

    def _member_view(self):
        model, external = workspace_graph(self.metadata)
        member_dirs = {str(self.root / 'crates/core'): 'core',
                       str(self.root / 'crates/net'): 'net'}
        return model, external, member_dirs

    def test_workspace_graph_excludes_multi_version_external_packages(self):
        model, external = workspace_graph(self.metadata)
        self.assertEqual(model['nodes'], ['core', 'net'])
        self.assertEqual(model['edges'], [['net', 'core']])
        self.assertEqual(external, {'core': 1, 'net': 0})

    def test_report_status_impact_surface_and_diagram(self):
        model, external, member_dirs = self._member_view()
        report = build_report(self.root, model, {'forbidden_edges': [['core', 'net']]},
                              metadata=self.metadata, diff_base=self.base,
                              member_dirs=member_dirs, external_counts=external)
        self.assertEqual(report['status'], 'PASS')
        self.assertEqual(report['cycles'], [])
        self.assertEqual(report['impact']['changed_nodes'], ['core'])
        self.assertEqual(report['impact']['affected_nodes'], ['net'])
        self.assertTrue(any(item['kind'] == 'fn' and item['name'] == 'new_api'
                            for item in report['public_surface']['items']))
        self.assertEqual(report['changed_symbols'],
                         [{'crate': 'core', 'kind': 'fn', 'name': 'core_api',
                           'file': 'crates/core/src/lib.rs', 'line': 0, 'character': 7},
                          {'crate': 'core', 'kind': 'fn', 'name': 'new_api',
                           'file': 'crates/core/src/lib.rs', 'line': 1, 'character': 7}])
        self.assertIn('flowchart TD', report['mermaid'])
        self.assertIn('Advisory report', report['limitations'])

    def test_forbidden_edge_blocks_ratchet_but_report_still_advisory(self):
        model, external, member_dirs = self._member_view()
        report = build_report(self.root, model, {'forbidden_edges': [['net', 'core']]},
                              external_counts=external)
        self.assertEqual(report['status'], 'BLOCKED')
        self.assertEqual(report['ratchet']['new_violations'], [['net', 'core']])

    def test_cli_replay_end_to_end(self):
        with tempfile.TemporaryDirectory() as logs_dir:
            metadata_path = Path(self._tmp.name) / 'metadata.json'
            metadata_path.write_text(json.dumps(self.metadata), encoding='utf-8')
            policy_path = Path(self._tmp.name) / 'policy.json'
            policy_path.write_text(json.dumps({'forbidden_edges': [['core', 'net']]}), encoding='utf-8')
            out = Path(self._tmp.name) / 'report.json'
            diagram = Path(self._tmp.name) / 'graph.mmd'
            code = main(['--root', str(self.root), '--policy', str(policy_path),
                         '--log-dir', logs_dir + '/logs', '--metadata', str(metadata_path),
                         '--diff-base', self.base, '--out', str(out),
                         '--mermaid-out', str(diagram)])
            self.assertEqual(code, 0)
            report = json.loads(out.read_text(encoding='utf-8'))
            self.assertEqual(report['impact']['changed_nodes'], ['core'])
            self.assertTrue(diagram.read_text(encoding='utf-8').startswith('flowchart TD'))

    @unittest.skipUnless(hasattr(os, 'symlink'), 'requires symlinks')
    def test_cli_replay_under_symlinked_root(self):
        # macOS runners hand out /var -> /private/var temp paths; a symlinked
        # --root must not silently empty the member mapping.
        with tempfile.TemporaryDirectory() as logs_dir:
            alias = Path(self._tmp.name) / 'alias'
            os.symlink(self.root, alias)
            alias_metadata = json.loads(json.dumps(self.metadata))
            for package in alias_metadata['packages']:
                package['manifest_path'] = package['manifest_path'].replace(
                    str(self.root), str(alias), 1)
            metadata_path = Path(self._tmp.name) / 'metadata2.json'
            metadata_path.write_text(json.dumps(alias_metadata), encoding='utf-8')
            policy_path = Path(self._tmp.name) / 'policy2.json'
            policy_path.write_text(json.dumps({'forbidden_edges': [['core', 'net']]}),
                                   encoding='utf-8')
            out = Path(self._tmp.name) / 'report2.json'
            code = main(['--root', str(alias), '--policy', str(policy_path),
                         '--log-dir', logs_dir + '/logs2', '--metadata', str(metadata_path),
                         '--diff-base', self.base, '--out', str(out)])
            self.assertEqual(code, 0)
            report = json.loads(out.read_text(encoding='utf-8'))
            self.assertEqual(report['impact']['changed_nodes'], ['core'])
            self.assertTrue(report['public_surface']['items'])

    def test_cli_usage_error_is_exit_two(self):
        with tempfile.TemporaryDirectory() as logs_dir:
            code = main(['--root', str(self.root / 'missing'), '--policy',
                         str(self.root / 'policy.json'), '--log-dir', logs_dir + '/logs'])
            self.assertEqual(code, 2)

    def test_install_payload_ships_the_report_entrypoint(self):
        self.assertIn('scripts/architecture_report.py', install.payload())


if __name__ == '__main__':
    unittest.main()
