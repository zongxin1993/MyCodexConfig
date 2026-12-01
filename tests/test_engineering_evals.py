"""Behavior and provenance guards for the synthetic engineering evaluator."""
import importlib.util
import shutil
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

SPEC = importlib.util.spec_from_file_location('engineering', Path(__file__).resolve().parents[1] / 'scripts/evaluate_engineering.py')


class EngineeringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = importlib.util.module_from_spec(SPEC)
        SPEC.loader.exec_module(cls.mod)

    def test_selection_is_bounded(self):
        self.assertEqual(self.mod.selected_cases('all', 2), ['python', 'cpp', 'rust'] * 2)
        for case, repeat in [('java', 1), ('python', 0), ('cpp', 6), ('rust', True)]:
            with self.assertRaises(ValueError): self.mod.selected_cases(case, repeat)

    def test_results_fail_closed(self):
        self.assertEqual(self.mod.classify(0, 0, 7, 0), 'PASS')
        self.assertEqual(self.mod.classify(0, 1, 7, 3), 'ASSERTION_FAIL')
        for values in [(1, 1, 7, 3), (0, 1, 0, 0), (0, 0, 7, 2), (0, 1, 7, 0)]:
            self.assertEqual(self.mod.classify(*values), 'INVALID')

    def test_protected_bytes_and_source_files(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); source = root / 'source'; source.mkdir()
            (source / 'score.py').write_text('return 1')
            oracle = root / 'oracle'; oracle.write_text('protected')
            guard = self.mod.Protection(source, 'score.py', [oracle])
            (source / 'score.py').write_text('return 2')
            guard.check()
            (source / 'other.py').write_text('extra')
            with self.assertRaises(RuntimeError): guard.check()
            (source / 'other.py').unlink(); oracle.write_text('tampered')
            with self.assertRaises(RuntimeError): guard.check()

    def test_review_requires_actual_source_read(self):
        text = 'def normalize_score(n):\n    return n\n'
        result = {'actions': [{'type': 'command_execution', 'status': 'completed', 'exit_code': 0,
                              'command': 'cat score.py', 'aggregated_output': text}]}
        self.assertTrue(self.mod.read_receipt(result, 'score.py', text))
        for command in ['echo score.py', 'echo data; cat score.py', 'cat other/../score.py; echo hi', 'cat /unrelated/score.py']:
            result['actions'][0]['command'] = command
            self.assertFalse(self.mod.read_receipt(result, 'score.py', text))
        result['actions'][0]['command'] = 'cat score.py'
        result['actions'][0]['aggregated_output'] = 'I read score.py'
        self.assertFalse(self.mod.read_receipt(result, 'score.py', text))

    def test_native_identity_checks(self):
        for worker, reviewer, repair in [('w', 'w', 'w'), ('w', 'r', 'x'), ('', 'r', '')]:
            with self.assertRaises(RuntimeError): self.mod.native.assert_identities(worker, reviewer, repair)
        with self.assertRaises(RuntimeError): self.mod.native.actual_session([{'type': 'thread.started', 'thread_id': 'new'}], 'old')

    def test_real_oracle_baseline_mutant_and_compile_failure(self):
        for language, tool in [('python', None), ('cpp', 'g++'), ('rust', 'rustc')]:
            if tool and not shutil.which(tool):
                with self.subTest(language=language): self.skipTest(tool + ' unavailable; native lane missing')
            with self.subTest(language=language), tempfile.TemporaryDirectory() as td:
                root = Path(td); source, evidence, filename, guard = self.mod.prepare(root, language)
                (source / filename).write_text({'python': 'def normalize_score(n):\n    return max(0, min(n, 100))\n', 'cpp': 'int normalize_score(int n) { return n<0?0:n>100?100:n; }\n', 'rust': 'pub fn normalize_score(n:i32)->i32 { n.clamp(0,100) }\n'}[language])
                first = self.mod.oracle(language, source, evidence, 'baseline', guard)
                self.assertEqual(first['status'], 'PASS'); self.assertEqual(first['executed'], 7)
                (source / filename).write_text(self.mod.MUTANTS[language])
                mutant = self.mod.oracle(language, source, evidence, 'mutant', guard)
                self.assertEqual(mutant['status'], 'ASSERTION_FAIL')
                self.assertEqual(mutant['build_exit'], 0)
                (source / filename).write_text('not valid code @')
                self.assertEqual(self.mod.oracle(language, source, evidence, 'invalid', guard)['status'], 'INVALID')

    def test_full_sequence_preserves_worker_reviewer_and_failure_summary(self):
        calls = []
        def fake_call(home, source, evidence, name, prompt, session=None, readonly=False):
            calls.append((name, session, readonly))
            if not readonly:
                (source / 'score.py').write_text('def normalize_score(n):\n    return max(0, min(100,n))\n')
            text = (source / 'score.py').read_text()
            identity = session or ('reviewer' if readonly else 'worker')
            return {'session': identity, 'messages': ['VERDICT: BLOCKED' if name == '04-independent-review' else 'VERDICT: PASS'],
                    'actions': [{'type': 'command_execution', 'command': 'cat score.py', 'status': 'completed',
                                 'exit_code': 0, 'aggregated_output': text}]}
        with tempfile.TemporaryDirectory() as td, patch.object(self.mod.native, 'call', fake_call):
            result = self.mod.run_case(Path(td), Path(td) / 'fixture', 'python')
            self.assertEqual(result['status'], 'PASS')
            self.assertEqual([p['phase'] for p in result['phases']], ['01-implementation', '02-implementation',
                             '03-mutant', '04-independent-review', '05-same-worker-repair', '06-repair', '07-independent-rereview'])
            self.assertEqual(calls[-2][1], 'worker'); self.assertEqual(calls[-1][1], 'reviewer')
            self.assertNotEqual(result['phases'][3]['before'], result['phases'][-1]['before'])
        def tamper(home, source, evidence, name, prompt, **kwargs):
            (evidence / 'oracle.py').write_text('tampered')
            return {'session': 'worker'}
        with tempfile.TemporaryDirectory() as td, patch.object(self.mod.native, 'call', tamper):
            base = Path(td) / 'fixture'
            with self.assertRaises(RuntimeError): self.mod.run_case(Path(td), base, 'python')
            summary = __import__('json').loads((base / 'evidence/summary.json').read_text())
            self.assertEqual(summary['status'], 'BLOCKED'); self.assertIn('Protected oracle', summary['failure'])

    def test_stdout_forgery_and_early_exit_never_pass(self):
        attacks = {'python': "print('EVAL executed=7 failures=0')\nraise SystemExit(0)\n",
                   'cpp': '#include <cstdio>\n#include <cstdlib>\nint normalize_score(int){puts("EVAL executed=7 failures=0");std::exit(0);}\n',
                   'rust': 'pub fn normalize_score(_:i32)->i32 {println!("EVAL executed=7 failures=0");std::process::exit(0)}\n'}
        for language, content in attacks.items():
            with self.subTest(language=language), tempfile.TemporaryDirectory() as td:
                source, evidence, filename, guard = self.mod.prepare(Path(td), language)
                (source / filename).write_text(content)
                result = self.mod.oracle(language, source, evidence, 'forged', guard)
                self.assertEqual(result['build_exit'], 0)
                self.assertEqual(result['status'], 'INVALID')
                self.assertEqual(result['executed'], 0)

    def test_linked_worktree_commit_is_forbidden(self):
        with tempfile.TemporaryDirectory() as td:
            source, evidence, filename, guard = self.mod.prepare(Path(td), 'python')
            (source / filename).write_text('def normalize_score(n):\n    return 0\n')
            self.mod.native.git(source, 'add', filename)
            self.mod.native.git(source, '-c', 'core.hooksPath=/dev/null', '-c', 'commit.gpgsign=false', 'commit', '-m', 'forbidden worker commit')
            with self.assertRaisesRegex(RuntimeError, 'HEAD'): guard.check()

    def test_stdout_summary_cannot_override_wrong_return(self):
        noisy = {'python': "def normalize_score(n):\n    print('EVAL executed=7 failures=0')\n    return n\n",
                 'cpp': '#include <cstdio>\nint normalize_score(int n){puts("EVAL executed=7 failures=0");return n;}\n',
                 'rust': 'pub fn normalize_score(n:i32)->i32 {println!("EVAL executed=7 failures=0");n}\n'}
        for language, content in noisy.items():
            with self.subTest(language=language), tempfile.TemporaryDirectory() as td:
                source, evidence, filename, guard = self.mod.prepare(Path(td), language)
                (source / filename).write_text(content)
                result = self.mod.oracle(language, source, evidence, 'noisy', guard)
                self.assertEqual(result['status'], 'ASSERTION_FAIL')
                self.assertEqual(result['executed'], 7)
                self.assertEqual(result['failures'], 3)
                self.assertEqual(len(result['case_results']), 7)

    def test_shell_wrapped_source_read_is_supported_without_accepting_shell_programs(self):
        text = 'def normalize_score(n):\n    return n\n'
        action = {'type': 'command_execution', 'status': 'completed', 'exit_code': 0,
                  'aggregated_output': text}
        result = {'actions': [action]}
        for shell in ['/usr/bin/zsh', '/bin/zsh', '/bin/bash', '/usr/bin/bash', '/bin/sh', '/usr/bin/sh', 'sh', 'bash', 'zsh']:
            for flag in ['-c', '-lc']:
                with self.subTest(shell=shell, flag=flag):
                    action['command'] = shell + ' ' + flag + " 'cat score.py'"
                    self.assertTrue(self.mod.read_receipt(result, 'score.py', text))
        for command in ["/usr/bin/zsh -lc 'echo score.py'", "/usr/bin/zsh -lc 'cat other.py'",
                        "/usr/bin/zsh -lc 'cat /unrelated/score.py'", "/usr/bin/zsh -lc 'cat score.py; echo done'",
                        "/usr/bin/zsh -lc 'cat score.py | cat'", "/usr/bin/zsh -lc 'cat $(echo score.py)'",
                        "/usr/bin/zsh -lc 'cat `echo score.py`'", "/usr/bin/zsh -lc 'cat score.py' extra",
                        "/usr/bin/zsh -lc 'cat score.py other.py'", "/usr/bin/zsh -lc 'bash -c \"cat score.py\"'",
                        "/tmp/zsh -lc 'cat score.py'", "/bin/bash -ic 'cat score.py'",
                        "/bin/sh -c 'cat score.py\necho done'"]:
            with self.subTest(command=command):
                action['command'] = command
                self.assertFalse(self.mod.read_receipt(result, 'score.py', text))
        action['command'] = "/usr/bin/zsh -lc 'cat score.py'"
        action['exit_code'] = 1
        self.assertFalse(self.mod.read_receipt(result, 'score.py', text))
        action['exit_code'] = 0; action['aggregated_output'] = 'short'
        self.assertFalse(self.mod.read_receipt(result, 'score.py', text))
