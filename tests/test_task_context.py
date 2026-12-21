"""Check selection on saved source, independently of analyzer availability."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import install
import tools
from workflow.snapshot import snapshot

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT / 'examples/rust-navigation-evidence'
CORE = 'nav-core/src/lib.rs'
APP = 'nav-app/src/lib.rs'
ADAPTER = 'nav-adapter/src/lib.rs'


def span(path, line, end=None, origin='explicit'):
    return dict(path=path, line=line, end=end or line, origin=origin)


FOCUS = span(CORE, 15, 17)
CANDIDATES = [
    span(CORE, 1, 3, 'ast'), span(ADAPTER, 5, 9), span(ADAPTER, 15, 19),
    span(ADAPTER, 21, 22), span(ADAPTER, 24, 25), span(ADAPTER, 27, 29),
    span('nav-adapter/Cargo.toml', 6, 7), span(APP, 4, 6, 'search'),
    span(APP, 4, 6, 'architecture'), span('nav-app/tests/contract.rs', 1, 5),
    span('nav-app/tests/contract.rs', 7, 10), span('nav-adapter/tests/contract.rs', 4, 7),
]


def invoke(*args, root=WORKSPACE, focus=FOCUS, candidates=CANDIDATES, runtime=ROOT):
    return subprocess.run([sys.executable, '-B', '-S', str(runtime / 'tools.py'),
                           'context', '--root', str(root), '--focus', json.dumps(focus),
                           '--candidates', json.dumps(candidates), *args],
                          cwd=runtime, capture_output=True, timeout=10)


class ContextTests(unittest.TestCase):
    def output(self, result):
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        return json.loads(result.stdout)

    def test_discover_only_explicit_files_with_stable_hints(self):
        args = ['--discover', APP, '--discover', CORE]
        run = invoke(*args, candidates=[])
        rows = self.output(run)['snippets']
        self.assertEqual(run.stdout, invoke('--discover', CORE, '--discover', APP,
                                           '--discover', APP, candidates=[]).stdout)
        found = {row['role']: row for row in rows}
        self.assertEqual(found['caller']['path'], APP)
        self.assertIn('dispatch(&Current)', found['caller']['text'])
        self.assertEqual(found['interface']['line'], 1)
        self.assertTrue(all(s['evidence'] == 'hint' and s['origins'] == ['search'] for s in rows[1:]))
        self.assertNotIn('implementation', found)
        self.assertNotIn(APP.encode(), invoke('--discover', CORE, candidates=[]).stdout)

    def test_discovery_limits_and_private_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'm.py').write_text('def action(): pass')
            (root / 'c.py').write_text('action() # SENTINEL\n' * 257)
            (root / 'auth.json').write_text('action() # SENTINEL')
            (root / 'link').symlink_to('c.py')
            for path in ('c.py', 'auth.json', '../m.py', 'link'):
                run = invoke('--discover', path, root=root, focus=span('m.py', 1), candidates=[])
                self.assertEqual(run.returncode, 2)
                self.assertEqual(json.loads(run.stdout)['status'], 'BLOCKED')
                self.assertNotIn(b'SENTINEL', run.stdout + run.stderr)

    def test_only_related_active_spans(self):
        for features, selected in [((), 'Basic'), (('--feature', 'nav-adapter/alternate'), 'Alternate')]:
            report = self.output(invoke(*features))
            self.assertEqual(report['missing'], [])
            self.assertEqual(report['navigation']['status'], 'off')
            rows = report['snippets']
            self.assertEqual(rows[0]['role'], 'target')
            self.assertEqual({(s['path'], s['line']) for s in rows}, {
                (CORE, 15), (CORE, 1), (ADAPTER, 5), (APP, 4),
                ('nav-adapter/Cargo.toml', 6), ('nav-app/tests/contract.rs', 1),
                (ADAPTER, 21 if not features else 24),
            } | ({(ADAPTER, 15)} if features else set()))
            self.assertIn(f'pub use {selected} as Selected', '\n'.join(s['text'] for s in rows))
            caller, = [s for s in rows if s['role'] == 'caller']
            self.assertEqual(caller['origins'], ['architecture', 'search'])
            self.assertEqual(caller['evidence'], 'hint')
            self.assertIn('索引😀', caller['text'])
            for row in rows:
                self.assertEqual(row['text'], '\n'.join((WORKSPACE / row['path']).read_text().splitlines()[
                    row['line'] - 1:row['end']]))
                self.assertTrue(row['reason'])

    def test_order_duplicates_and_exact_wire_bytes(self):
        full = invoke()
        report = self.output(full)
        size = len(full.stdout)
        self.assertEqual(report['trimmed'], 0)
        shuffled = list(reversed(CANDIDATES)) + [CANDIDATES[0], FOCUS]
        self.assertEqual(invoke('--budget', str(size), candidates=shuffled).stdout, full.stdout)
        short = invoke('--budget', str(size - 1))
        trimmed = self.output(short)
        self.assertLess(len(short.stdout), size)
        self.assertGreater(trimmed['trimmed'], 0)
        self.assertEqual(trimmed['snippets'][0], report['snippets'][0])
        alone = self.output(invoke(candidates=[]))
        self.assertIn('test', alone['missing'])
        for budget in ('1', '24001'):
            self.assertEqual(invoke('--budget', budget).returncode, 2)

    def test_invalid_inputs_never_emit_contents(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'main.py').write_text('def focus(): pass\n')
            (root/'other').write_text('DO_NOT_EMIT')
            (root/'link').symlink_to(root/'other')
            (root/'binary').write_bytes(b'DO_NOT_EMIT\x00')
            os.mkfifo(root/'pipe')
            private = ('.env', '.private/x', '.aws/key', 'credentials.json', '.codex/x', 'auth.json')
            for name in private:
                (root/name).parent.mkdir(exist_ok=True)
                (root/name).write_text('DO_NOT_EMIT')
            for item in [span(name, 1) for name in (*private, 'link', 'binary', 'pipe',
                                                     '../other', str(root/'other'), '.')] + [
                    span('other', True), span('other', 0), span('other', 1, 2), span('other', 2, 1)]:
                with self.subTest(item=item):
                    run = invoke(root=root, focus=span('main.py', 1), candidates=[item])
                    self.assertEqual(run.returncode, 2)
                    self.assertNotIn(b'DO_NOT_EMIT', run.stdout + run.stderr)
                    self.assertEqual(json.loads(run.stdout)['status'], 'BLOCKED')

    def test_limits_checked_before_filtering(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'main.py').write_text('def focus(): pass\n')
            for i in range(72):
                (root/str(i)).write_bytes(b'a' * (524288 if i < 8 else 1))
            (root/'big').write_bytes(b'x' * 524289)
            for candidates in [[span('big', 1)], [span('8', 1)] * 257,
                               [span(str(i), 1) for i in range(8)],
                               [span(str(i), 1) for i in range(8, 72)]]:
                run = invoke(root=root, focus=span('main.py', 1), candidates=candidates)
                self.assertEqual(run.returncode, 2)
                self.assertIn('limit', json.loads(run.stdout)['reason'].lower())

    def test_an_explicit_symbol_disambiguates_a_reference(self):
        result = self.output(invoke('--symbol', 'dispatch', focus=span(APP, 5),
                                    candidates=[span(CORE, 15, 17), span(ADAPTER, 27, 29)]))
        self.assertEqual(result['snippets'][0]['reason'], 'dispatch')
        self.assertEqual(invoke('--symbol', 'unknown').returncode, 2)

    def test_non_code_mentions_are_not_callers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'api.py').write_text('def f(): pass\n# f()\n')
            (root / 'README.md').write_text('Do not call f() before startup.')
            result = self.output(invoke(root=root, focus=span('api.py', 1),
                                        candidates=[span('api.py', 2), span('README.md', 1)]))
            self.assertEqual([s['role'] for s in result['snippets']], ['target', 'constraint'])

    def test_installed_plain_python_context_without_site_packages(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            for path, value in install.payload().items():
                target = runtime / path
                target.parent.mkdir(exist_ok=True, parents=True)
                target.write_bytes(value)
            (runtime/'user.py').write_text('def charge(): pass\ndef bill(): charge()\ndef recharge(): pass\n')
            report = self.output(invoke(runtime=runtime, root=runtime, focus=span('user.py', 1),
                                        candidates=[span('user.py', 2), span('user.py', 3)]))
            self.assertEqual([s['line'] for s in report['snippets']], [1, 2])

    def test_invalid_toolchain_degrades_to_source_only(self):
        report = self.output(invoke('--toolchain', str(WORKSPACE/'no-such-toolchain')))
        self.assertEqual(report['navigation']['status'], 'degraded')
        self.assertTrue(report['navigation']['reason'])
        self.assertFalse(any(s['evidence'] == 'navigation' for s in report['snippets']))

    def test_replayed_navigation_pairs_query_and_checks_snapshot(self):
        # Fixture replay only. Use the actual selector and independent saved query coordinates.
        from workflow.task_context import context
        expected = json.loads((WORKSPACE/'expected.json').read_text())['navigation']
        queries = [dict(row) for row in expected['queries'] if row['method'] in
                   ('incoming', 'outgoing', 'implementation')]
        answers = []
        for query in queries:
            locations = [dict(path=p, line=l, character=c) for p, l, c in
                         expected['default'][query.pop('id')]]
            answers.append(dict(query=query, locations=locations, outside_workspace=0))
        # The reference to Render in dispatch resolves to the trait declaration.
        answers.append(dict(query=dict(path=CORE, method='definition', line=14, character=29),
                            locations=[dict(path=CORE, line=0, character=10)], outside_workspace=0))
        evidence = dict(status='OK', workspace=str(WORKSPACE), snapshot=snapshot(WORKSPACE)['id'],
                        features=[], queries=answers[::-1], target='native')

        def replay(record):
            with patch('workflow.rust_navigation.navigate', return_value=record):
                return json.loads(context(WORKSPACE, FOCUS, CANDIDATES, tools.source,
                                          toolchain='fixture'))

        report = replay(evidence)
        self.assertEqual({(s['path'], s['line']) for s in report['snippets']
                          if s['evidence'] == 'navigation'}, {(APP, 4), (CORE, 1), (ADAPTER, 5)})
        for mismatch in [dict(features=['alternate']), dict(snapshot='old'),
                         dict(queries=answers[:-1]), dict(queries=[answers[0]] * 3),
                         dict(queries=[dict(answers[0], locations=[]), *answers[1:]]),
                         dict(queries=[dict(answers[0], locations=[dict(path=APP, line=3, character=999)]),
                                       *answers[1:]]),
                         dict(queries=[dict(answers[0], query=dict(queries[0], line=1)), *answers[1:]])]:
            report = replay(dict(evidence, **mismatch))
            self.assertEqual(report['navigation']['status'], 'degraded')
            self.assertFalse(any(s['evidence'] == 'navigation' for s in report['snippets']))

    def test_cargo_private_sources_are_rejected_as_focus_or_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'.cargo').mkdir()
            (root/'lib.rs').write_text('fn target() {}')
            for path in ('.cargo/credentials.toml', '.cargo/credentials'):
                (root/path).write_text('target = "SENTINEL"')
                for focus, rows in [(span(path, 1), []), (span('lib.rs', 1), [span(path, 1)])]:
                    with self.subTest(path=path, focus=focus):
                        run = invoke(root=root, focus=focus, candidates=rows)
                        self.assertEqual(run.returncode, 2)
                        self.assertNotIn(b'SENTINEL', run.stdout + run.stderr)

    def test_lsp_lines_ignore_embedded_separators(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'lib.rs').write_bytes('// Before\u2028not_a_line\fstill_comment\r\nfn target() {}\r\n'
                                        'fn caller() { target(); }\r\n'.encode())
            report = self.output(invoke(root=root, focus=span('lib.rs', 2), candidates=[span('lib.rs', 3)]))
            self.assertEqual([(s['line'], s['text']) for s in report['snippets']],
                             [(2, 'fn target() {}'), (3, 'fn caller() { target(); }')])

    def test_multiple_constraint_reasons_do_not_duplicate_a_span(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            name = 'nav-adapter/Cargo.toml'
            for row in [FOCUS, *CANDIDATES]:
                path = root / row['path']
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes((WORKSPACE / row['path']).read_bytes())
            manifest = root/name
            manifest.write_text(manifest.read_text().replace('alternate = []', 'alternate = [] # dispatch'))
            report = self.output(invoke(root=root, candidates=CANDIDATES + [span(name, 6, 7, 'search')]))
            constraints = [s for s in report['snippets'] if s['path'] == name]
            self.assertEqual(len(constraints), 1)
            self.assertEqual(constraints[0]['origins'], ['explicit', 'search'])

    def test_same_name_trait_does_not_confirm_an_unrelated_implementation(self):
        from workflow.task_context import context
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            other = 'other.rs'
            for name in (CORE, APP, ADAPTER):
                (root/name).parent.mkdir(parents=True)
                (root/name).write_bytes((WORKSPACE/name).read_bytes())
            (root/other).write_text('pub trait Render {}\nimpl Render for Other {}\n')
            candidates = [span(CORE, 1, 3), span(APP, 4, 6), span(ADAPTER, 5, 9),
                          span(other, 1), span(other, 2)]

            def analyzer(workspace, _, toolchain, features, target, queries, *args, **kwargs):
                locations = {
                    ('definition', CORE, 14, 29): (CORE, 0, 10),
                    ('incoming', CORE, 14, 7): (APP, 3, 7),
                    ('outgoing', CORE, 14, 7): (CORE, 1, 7),
                    ('implementation', CORE, 0, 10): (ADAPTER, 4, 16),
                    ('implementation', other, 0, 10): (other, 1, 16),
                }
                answers = []
                for q in reversed(queries):
                    p, l, c = locations[q['method'], q['path'], q['line'], q['character']]
                    answers.append(dict(query=q, locations=[dict(path=p, line=l, character=c)]))
                return dict(status='OK', workspace=str(root), snapshot=snapshot(root)['id'],
                            features=[], queries=answers, target='native')

            with patch('workflow.rust_navigation.navigate', side_effect=analyzer):
                report = json.loads(context(root, FOCUS, candidates, tools.source, toolchain='fixture'))
            verified = {row['path'] for row in report['snippets'] if row['evidence'] == 'navigation'}
            self.assertIn(ADAPTER, verified)
            self.assertNotIn(other, verified)
