"""Architecture graph controls; native lane: ARCHITECTURE_NATIVE=1 unittest ... ."""
import json
import hashlib
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / 'scripts/check_architecture.py'
sys.path.insert(0, str(ROOT))


class GraphRules(unittest.TestCase):
    def setUp(self):
        from workflow import architecture
        self.api = architecture
        self.graph = {'nodes': ['core', 'front', 'storage'],
                      'edges': [['front', 'core']],
                      'scope': {'language': 'test', 'targets': ['front']}}
        self.policy = {'forbidden_edges': [['front', 'storage']]}

    def test_positive_new_and_preexisting_edges_never_waive_debt(self):
        baseline = self.api.evaluate(self.graph, self.policy)
        self.assertEqual(baseline['status'], 'PASS')
        self.graph['edges'].append(['front', 'storage'])
        new = self.api.evaluate(self.graph, self.policy, baseline)
        self.assertEqual(new['new_violations'], [['front', 'storage']])
        self.assertEqual(new['status'], 'BLOCKED')
        old = self.api.evaluate(self.graph, self.policy, new)
        self.assertEqual(old['preexisting_violations'], [['front', 'storage']])
        self.assertEqual(old['status'], 'BLOCKED')

    def test_empty_malformed_unknown_and_duplicate_policy_fail_closed(self):
        for policy in ({}, {'forbidden_edges': []}, {'forbidden_edges': ['front:storage']},
                       {'forbidden_edges': [['front', 'missing']]},
                       {'forbidden_edges': [['front', 'storage']] * 2},
                       {'forbidden_edges': [['front', 'storage']], 'waive': True}):
            with self.subTest(policy=policy), self.assertRaises(ValueError):
                self.api.evaluate(self.graph, policy)
        for graph in ({}, {**self.graph, 'nodes': []},
                      {**self.graph, 'edges': [['front', 'missing']]}):
            with self.subTest(graph=graph), self.assertRaises(ValueError):
                self.api.evaluate(graph, self.policy)

    def test_baseline_tampering_and_scope_mismatch_rejected(self):
        baseline = self.api.evaluate(self.graph, self.policy)
        for field, value in [('scope', {'language': 'different'}),
                             ('violations', [['front', 'storage']]),
                             ('policy', {'forbidden_edges': [['core', 'storage']]})]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.api.evaluate(self.graph, self.policy, {**baseline, field: value})

    def metadata(self):
        return {'workspace_members': ['f', 'c'], 'packages': [
            {'id': 'f', 'name': 'front'}, {'id': 'c', 'name': 'core'}],
            'resolve': {'nodes': [{'id': 'f', 'deps': [{'pkg': 'c'}]}, {'id': 'c', 'deps': []}]}}

    def test_cargo_graph_uses_resolved_package_ids_and_selected_sources(self):
        graph = self.api.cargo_graph(self.metadata(), ['front'])
        self.assertEqual(graph['edges'], [['front', 'core']])
        with self.assertRaises(ValueError):
            self.api.cargo_graph(self.metadata(), ['missing'])

    def test_rust_unselected_policy_source_cannot_pass_empty_graph(self):
        graph = self.api.cargo_graph(self.metadata(), ['core'])
        self.assertEqual(graph['edges'], [])
        with self.assertRaises(ValueError):
            self.api.evaluate(graph, {'forbidden_edges': [['front', 'core']]})
        self.assertEqual(self.api.evaluate(graph, {'forbidden_edges': [['core', 'front']]})['status'], 'PASS')

    def test_cargo_empty_unresolved_duplicate_and_dangling_graph_rejected(self):
        for metadata in ({}, {**self.metadata(), 'resolve': None},
                         {**self.metadata(), 'workspace_members': []},
                         {**self.metadata(), 'packages': [{'id': 'f', 'name': 'x'}, {'id': 'c', 'name': 'x'}]},
                         {**self.metadata(), 'resolve': {'nodes': [{'id': 'f', 'deps': [{'pkg': 'unknown'}]}]}}):
            with self.subTest(metadata=metadata), self.assertRaises(ValueError):
                self.api.cargo_graph(metadata)

    def test_workspace_graph_tolerates_duplicate_external_names(self):
        metadata = self.metadata()
        metadata['packages'] += [
            {'id': 'log1', 'name': 'log'}, {'id': 'log2', 'name': 'log'},
            {'id': 'libc', 'name': 'libc'},
        ]
        metadata['resolve']['nodes'] += [
            {'id': 'log1', 'deps': []}, {'id': 'log2', 'deps': []}, {'id': 'libc', 'deps': []},
        ]
        metadata['resolve']['nodes'][0]['deps'] += [{'pkg': 'log1'}]
        metadata['resolve']['nodes'][1]['deps'] += [{'pkg': 'log2'}, {'pkg': 'libc'}]
        with self.assertRaises(ValueError):
            self.api.cargo_graph(metadata)  # legacy scope still rejects duplicate names
        graph, external = self.api.workspace_graph(metadata)
        self.assertEqual(graph['nodes'], ['core', 'front'])
        self.assertEqual(graph['edges'], [['front', 'core']])
        self.assertEqual(graph['scope']['graph_kind'], 'workspace members only')
        self.assertEqual(external, {'core': 2, 'front': 1})

    def test_workspace_graph_rejects_bad_members_and_targets(self):
        for metadata in ({**self.metadata(), 'workspace_members': ['f', 'f']},
                         {**self.metadata(), 'workspace_members': ['f', 'ghost']},
                         {**self.metadata(), 'packages': [
                             {'id': 'f', 'name': 'x'}, {'id': 'c', 'name': 'x'}]}):
            with self.subTest(members=metadata['workspace_members']), self.assertRaises(ValueError):
                self.api.workspace_graph(metadata)
        with self.assertRaises(ValueError):
            self.api.workspace_graph(self.metadata(), ['missing'])

    def test_native_runner_retains_failed_timeout_and_empty_logs(self):
        with tempfile.TemporaryDirectory() as td:
            for number, argv in enumerate(([sys.executable, '-c', 'raise SystemExit(7)'],
                                           [sys.executable, '-c', 'import time; time.sleep(1)'],
                                           [sys.executable, '-c', 'pass'],
                                           ['/nonexistent-architecture-command'])):
                log = Path(td) / str(number)
                with self.subTest(argv=argv), self.assertRaises(ValueError):
                    self.api.run_native(argv, Path(td), log, timeout=0.05)
                self.assertTrue((log / 'command.json').is_file())
                self.assertTrue((log / 'stdout.log').is_file())
                self.assertTrue((log / 'stderr.log').is_file())

    def cmake_reply(self, base):
        root = base / 'source'; root.mkdir(); (root / 'CMakeLists.txt').write_text('# fixture\n')
        build = base / 'build'; reply = build / '.cmake/api/v1/reply'; reply.mkdir(parents=True)
        documents = {
            'model.json': {'paths': {'source': str(root), 'build': str(build)},
                           'configurations': [{'name': 'Debug', 'targets': [
                               {'id': 'f', 'name': 'front', 'jsonFile': 'front.json'},
                               {'id': 's', 'name': 'storage', 'jsonFile': 'storage.json'}]}]},
            'files.json': {'inputs': [{'path': 'CMakeLists.txt'}]},
            'front.json': {'id': 'f', 'name': 'front', 'dependencies': [{'id': 's'}]},
            'storage.json': {'id': 's', 'name': 'storage'},
            'index-01.json': {'cmake': {'generator': {'name': 'fixture'}, 'version': {'string': 'fixture'}},
                              'objects': [{'kind': 'codemodel', 'version': {'major': 2}, 'jsonFile': 'model.json'},
                                          {'kind': 'cmakeFiles', 'version': {'major': 1}, 'jsonFile': 'files.json'}]}}
        for name, document in documents.items():
            (reply / name).write_text(json.dumps(document))
        return root, build, reply

    def test_cmake_reply_forbidden_edge_and_unknown_config_target(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td); root, build, reply = self.cmake_reply(base)
            graph = self.api.cmake_graph(root, build, base / 'snapshots', ['front'], 'Debug')
            self.assertEqual(graph['edges'], [['front', 'storage']])
            self.assertEqual(self.api.evaluate(graph, self.policy)['status'], 'BLOCKED')
            for targets, config in [(['missing'], 'Debug'), (None, 'Release')]:
                with self.subTest(targets=targets, config=config), self.assertRaises(ValueError):
                    self.api.cmake_graph(root, build, base / 'snapshots', targets, config)

    def test_cmake_unselected_policy_source_cannot_pass_empty_graph(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td); root, build, _ = self.cmake_reply(base)
            graph = self.api.cmake_graph(root, build, base / 'snapshots', ['storage'], 'Debug')
            self.assertEqual(graph['edges'], [])
            with self.assertRaises(ValueError):
                self.api.evaluate(graph, self.policy)
            self.assertEqual(self.api.evaluate(graph, {'forbidden_edges': [['storage', 'front']]})['status'], 'PASS')

    def test_cmake_snapshots_preserve_original_bytes_and_recorded_hashes(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td); root, build, reply = self.cmake_reply(base)
            graph = self.api.cmake_graph(root, build, base / 'snapshots')
            for name, digest in graph['provenance']['file_api_sha256'].items():
                payload = (base / 'snapshots' / name).read_bytes()
                self.assertEqual(payload, (reply / name).read_bytes())
                self.assertEqual(hashlib.sha256(payload).hexdigest(), digest)

    def test_cmake_stale_empty_malformed_and_missing_graph_rejected(self):
        for mutation in ('stale', 'empty', 'dangling', 'missing', 'escape', 'scope'):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as td:
                base = Path(td); root, build, reply = self.cmake_reply(base)
                if mutation == 'stale':
                    timestamp = (reply / 'index-01.json').stat().st_mtime_ns + 1000000000
                    os.utime(root / 'CMakeLists.txt', ns=(timestamp, timestamp))
                elif mutation == 'missing':
                    (reply / 'index-01.json').unlink()
                else:
                    name = 'front.json' if mutation == 'dangling' else 'model.json'
                    data = json.loads((reply / name).read_text())
                    if mutation == 'empty': data['configurations'][0]['targets'] = []
                    if mutation == 'dangling': data['dependencies'] = [{'id': 'unknown'}]
                    if mutation == 'scope': data['paths']['source'] = str(base)
                    if mutation == 'escape': data['configurations'][0]['targets'][0]['jsonFile'] = '../outside.json'
                    (reply / name).write_text(json.dumps(data))
                with self.assertRaises(ValueError):
                    self.api.cmake_graph(root, build, base / 'snapshots')


class ArchitectureCLI(unittest.TestCase):
    def test_python_unmatched_policy_source_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td); source = base / 'source'; source.mkdir()
            (source / 'front.py').write_text('value = 1\n')
            policy = base / 'policy.json'
            policy.write_text(json.dumps({'forbidden_edges': [['unknown', 'storage']]}))
            result = subprocess.run([sys.executable, str(CLI), '--language', 'python',
                                     '--root', str(source), '--source', 'front.py',
                                     '--policy', str(policy), '--log-dir', str(base / 'logs')],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)

    def test_python_forbidden_import_is_detected_by_existing_checker(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td); source = base / 'source'; source.mkdir()
            (source / 'front.py').write_text('import storage\n')
            policy = base / 'policy.json'
            policy.write_text(json.dumps({'forbidden_edges': [['front', 'storage']]}))
            result = subprocess.run([sys.executable, str(CLI), '--language', 'python',
                                     '--root', str(source), '--source', 'front.py',
                                     '--policy', str(policy), '--log-dir', str(base / 'logs')],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 1, result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report['violations'], [['front', 'storage']])
            self.assertEqual(report['status'], 'BLOCKED')


@unittest.skipUnless(os.environ.get('ARCHITECTURE_NATIVE') == '1', 'Opt-in real Cargo/CMake fixture lane')
class NativeArchitecture(unittest.TestCase):
    """Only copies these synthetic fixtures; never configures another project."""
    def setUp(self):
        parent = os.environ.get('ARCHITECTURE_EVIDENCE')
        self.base = Path(tempfile.mkdtemp(prefix='vnext-architecture-', dir=parent))
        self.commands = []

    def run_command(self, argv, label, expected=0):
        result = subprocess.run(argv, cwd=self.base, capture_output=True, text=True, timeout=180)
        (self.base / (label + '.stdout.log')).write_text(result.stdout)
        (self.base / (label + '.stderr.log')).write_text(result.stderr)
        self.commands.append({'command': argv, 'cwd': str(self.base), 'exit_code': result.returncode})
        (self.base / 'commands.json').write_text(json.dumps(self.commands, indent=2))
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def check_graph(self, language, root, label, expected=0, extra=()):
        result = self.run_command([sys.executable, str(CLI), '--language', language, '--root', str(root),
                                  '--policy', str(ROOT / 'examples/architecture/policy.json'),
                                  '--log-dir', str(self.base / label), *extra], label, expected)
        return json.loads(result.stdout)

    def test_real_offline_rust_compile_positive_and_forbidden_edge(self):
        source = self.base / 'rust'; shutil.copytree(ROOT / 'examples/architecture/rust', source)
        self.run_command(['cargo', '--version'], 'cargo-version')
        self.run_command(['rustc', '--version'], 'rustc-version')
        self.run_command(['cargo', 'check', '--offline', '--locked', '--manifest-path', str(source / 'Cargo.toml'),
                          '--target-dir', str(self.base / 'rust-build')], 'rust-positive-build')
        positive = self.check_graph('rust', source, 'rust-positive')
        self.assertEqual(positive['status'], 'PASS')
        self.run_command(['cargo', 'check', '--offline', '--locked', '--manifest-path', str(source / 'Cargo.toml'),
                          '--features', 'front/storage', '--target-dir', str(self.base / 'rust-build')], 'rust-forbidden-build')
        forbidden = self.check_graph('rust', source, 'rust-forbidden', 1, ['--feature', 'front/storage'])
        self.assertEqual(forbidden['violations'], [['front', 'storage']])
        self.assertEqual(forbidden['provenance']['manifest_sha256'].keys(), positive['provenance']['manifest_sha256'].keys())
        scoped = self.check_graph('rust', source, 'rust-workspace-scope', extra=['--scope', 'workspace'])
        self.assertEqual(scoped['status'], 'PASS')
        self.assertEqual(scoped['scope']['graph_kind'], 'workspace members only')
        self.assertIn('external_dependency_counts', scoped['provenance'])
        self.assertTrue(set(scoped['nodes']).issubset(positive['nodes']))

    def test_real_cmake_compile_positive_and_forbidden_edge(self):
        source = self.base / 'cmake'; shutil.copytree(ROOT / 'examples/architecture/cmake', source)
        build = self.base / 'cmake-build'; query = build / '.cmake/api/v1/query'; query.mkdir(parents=True)
        for name in ('codemodel-v2', 'cmakeFiles-v1'): (query / name).touch()
        self.run_command(['g++', '--version'], 'compiler-version')
        self.run_command(['cmake', '-S', str(source), '-B', str(build), '-DCMAKE_BUILD_TYPE=Debug',
                          '-DCMAKE_CXX_COMPILER=g++'], 'cmake-positive-configure')
        self.run_command(['cmake', '--build', str(build)], 'cmake-positive-build')
        positive = self.check_graph('cmake', source, 'cmake-positive', extra=['--build-dir', str(build)])
        self.assertEqual(positive['status'], 'PASS')
        self.run_command(['cmake', '-S', str(source), '-B', str(build), '-DLINK_STORAGE=ON'], 'cmake-forbidden-configure')
        self.run_command(['cmake', '--build', str(build)], 'cmake-forbidden-build')
        forbidden = self.check_graph('cmake', source, 'cmake-forbidden', 1,
                                     ['--build-dir', str(build), '--baseline', str(self.base / 'cmake-positive/report.json')])
        self.assertEqual(forbidden['new_violations'], [['front', 'storage']])
        repeated = self.check_graph('cmake', source, 'cmake-existing', 1,
                                    ['--build-dir', str(build), '--baseline', str(self.base / 'cmake-forbidden/report.json')])
        self.assertEqual(repeated['preexisting_violations'], [['front', 'storage']])


if __name__ == '__main__':
    unittest.main()
