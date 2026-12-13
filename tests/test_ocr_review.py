import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from workflow import ocr_review


def fake_delegate(preview_paths, rules=None):
    def delegate(exe, args, root, env, deadline, commands):
        command = {'argv': [str(exe), 'delegate', *args], 'exit_code': None}
        commands.append(command)
        if args[0] == 'preview':
            response = {'mode': 'workspace', 'reviewable_files': [{'path': path} for path in preview_paths]}
        elif rules is None:
            response = {'groups': [{'files': args[4:]}]}
        else:
            response = rules(args[4:], deadline)
        response['schema_version'] = '1'
        command.update(exit_code=0, stdout=json.dumps(response), stderr='')
        return response
    return delegate


class OcrReviewTests(unittest.TestCase):
    def fixture(self, count):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        exe = root / 'ocr'
        exe.touch(mode=0o700)
        paths = [f'entry-{n:03d}.py' for n in range(count)]
        for path in paths:
            (root / path).touch()
        return root, exe, paths

    def collect_fixture(self, root, exe, paths, rules=None, **kwargs):
        with (patch.object(ocr_review, 'git_environment', return_value={}),
              patch.object(ocr_review, 'git_identity', return_value={'head': 'one', 'index_sha256': 'a'}),
              patch.object(ocr_review, 'delegate', side_effect=fake_delegate(paths, rules))):
            return ocr_review.collect(root, exe, **kwargs)

    def test_ordered_rule_batches_cover_all_eligible_paths(self):
        root, exe, paths = self.fixture(126)
        (root / 'link.py').symlink_to(root / paths[0])
        for count, batch_sizes in ((0, []), (32, [32]), (33, [32, 1]), (126, [32, 32, 32, 30])):
            with self.subTest(count=count):
                expected = list(reversed(paths[:count]))
                preview = ['missing.py', 'link.py', '../outside.py', *expected[:1], *expected]
                report = self.collect_fixture(root, exe, preview)
                self.assertEqual(report['status'], 'complete' if count else 'preview-only', report.get('reason'))
                batches = [cmd['argv'][6:] for cmd in report['commands'][1:]]
                self.assertEqual([len(batch) for batch in batches], batch_sizes)
                self.assertEqual([path for batch in batches for path in batch], expected)
                self.assertEqual((report.get('eligible_count'), report.get('covered_count')), (count, count))

    def test_bad_second_rule_batch_retains_only_verified_prefix(self):
        root, exe, paths = self.fixture(33)
        for failure, matches, diagnostic in (
            ('nonzero', None, 'returned non-zero exit status 7'),
            ('missing', [], 'incomplete rule coverage'),
            ('unrequested', [paths[0]], 'unrequested path'),
            ('bad_type', [1], 'unrequested path'),
        ):
            with self.subTest(failure=failure):
                def rules(batch, deadline):
                    if batch == paths[:32]:
                        return {'groups': [{'files': batch}]}
                    if failure == 'nonzero':
                        raise subprocess.CalledProcessError(7, 'ocr')
                    return {'groups': [{'files': matches}]}

                report = self.collect_fixture(root, exe, paths, rules)
                self.assertEqual(report['status'], 'partial')
                self.assertEqual(report.get('failed_batch'), 2)
                self.assertIn(diagnostic, report['reason'])
                self.assertEqual((report.get('eligible_count'), report.get('covered_count')), (33, 32))
                self.assertEqual([cmd['argv'][2] for cmd in report['commands']], ['preview', 'rule'])
                self.assertEqual(report['commands'][1]['argv'][6:], paths[:32])

    def test_partial_record_reserves_space_for_failure_metadata(self):
        root, exe, paths = self.fixture(33)

        def rules(batch, deadline):
            if batch == paths[32:]:
                raise ValueError('ocr delegate exited 7')
            return {'groups': [{'files': batch}]}

        def size(report):
            return len(json.dumps(report, ensure_ascii=False).encode())

        partial = self.collect_fixture(root, exe, paths, rules)
        prefix = {key: value for key, value in partial.items() if key not in ('reason', 'failed_batch')}
        budget = size({**prefix, 'status': 'complete'})
        report = self.collect_fixture(root, exe, paths, rules, record_fits=lambda candidate: size(candidate) <= budget)

        self.assertLessEqual(size(report), budget)
        self.assertEqual(report['status'], 'partial')
        self.assertEqual((report['eligible_count'], report['covered_count'], report['failed_batch']), (33, 0, 2))
        self.assertEqual([cmd['argv'][2] for cmd in report['commands']], ['preview'])
        self.assertIn('delegate exited 7', report['reason'])
        self.assertIn('record size limit', report['reason'])

    def test_second_batch_timeout_reserves_post_collection_identity_check(self):
        root, exe, paths = self.fixture(33)
        initial = {'head': 'one', 'index_sha256': 'a'}
        cases = (
            (initial, 124.9, 'partial', 32, 'OCR timed out'),
            (initial, 125, 'failed', 0, 'Git identity check timed out'),
            (initial, 126, 'failed', 0, 'Git identity check timed out'),
            ({**initial, 'index_sha256': 'b'}, 121, 'stale', 0, 'index changed'),
            (TimeoutError('Git identity timed out'), 125, 'failed', 0, 'Git identity timed out'),
        )
        for final, finish, status, covered, diagnostic in cases:
            with self.subTest(finish=finish, final=final):
                clock = [100]
                collection_deadlines = []
                identity_calls = []

                def rules(batch, deadline):
                    collection_deadlines.append(deadline)
                    if batch == paths[32:]:
                        clock[0] = deadline
                        raise TimeoutError('OCR timed out')
                    return {'groups': [{'files': batch}]}

                def identity(root, env, deadline):
                    identity_calls.append((clock[0], deadline))
                    if len(identity_calls) == 1:
                        return initial
                    clock[0] = finish
                    if isinstance(final, TimeoutError):
                        raise final
                    return final

                with (patch.object(ocr_review, 'git_environment', return_value={}),
                      patch.object(ocr_review, 'git_identity', side_effect=identity),
                      patch.object(ocr_review, 'delegate', side_effect=fake_delegate(paths, rules)),
                      patch.object(ocr_review.time, 'monotonic', side_effect=lambda: clock[0])):
                    report = ocr_review.collect(root, exe)

                self.assertEqual(collection_deadlines, [120, 120])
                self.assertEqual(identity_calls, [(100, 120), (120, 125)])
                self.assertEqual(report['status'], status)
                self.assertEqual((report.get('eligible_count'), report.get('covered_count')), (33, covered))
                self.assertEqual(report.get('failed_batch'), 2)
                self.assertEqual(len(report['commands']), 2 if covered else 0)
                self.assertIn(diagnostic, report['reason'])

    def test_closed_pipe_wait_timeout_keeps_batch_diagnostic_with_long_arguments(self):
        root, exe, paths = self.fixture(64)
        child_commands = []

        def rules(batch, deadline):
            if batch == paths[32:]:
                code = 'import os, time; os.write(1, b"ready"); os.close(1); os.close(2); time.sleep(30)'
                ocr_review.invoke([sys.executable, '-c', code, *batch], root, os.environ,
                                  min(deadline, time.monotonic() + 1), child_commands)
            return {'groups': [{'files': batch}]}

        report = self.collect_fixture(root, exe, paths, rules)
        self.assertEqual(child_commands[0]['stdout'], 'ready')
        self.assertEqual(report['status'], 'partial')
        self.assertEqual((report['eligible_count'], report['covered_count'], report['failed_batch']), (64, 32, 2))
        self.assertEqual(report['commands'][1]['argv'][6:], paths[:32])
        self.assertIn('timed out', report['reason'])

    def test_second_batch_finishing_evidence_after_cutoff_is_not_counted(self):
        root, exe, paths = self.fixture(33)
        clock = [100]
        events = []

        def rules(batch, deadline):
            if batch == paths[32:]:
                clock[0] = 119
                events.append(('second rule returned', clock[0], deadline))
            return {'groups': [{'files': batch}]}

        def record_fits(report):
            if report['covered_count'] == 33:
                clock[0] = 120
                events.append(('second record prepared', clock[0]))
            if report['status'] == 'partial':
                events.append(('failure record sized', clock[0]))
            return True

        def identity(root, env, deadline):
            events.append(('identity', clock[0], deadline))
            return {'head': 'one', 'index_sha256': 'a'}

        with (patch.object(ocr_review, 'git_environment', return_value={}),
              patch.object(ocr_review, 'git_identity', side_effect=identity),
              patch.object(ocr_review, 'delegate', side_effect=fake_delegate(paths, rules)),
              patch.object(ocr_review.time, 'monotonic', side_effect=lambda: clock[0])):
            report = ocr_review.collect(root, exe, record_fits=record_fits)

        self.assertEqual(report['status'], 'partial')
        self.assertEqual((report['eligible_count'], report['covered_count'], report['failed_batch']), (33, 32, 2))
        self.assertIn('timed out', report['reason'])
        self.assertEqual(report['commands'][1]['argv'][6:], paths[:32])
        self.assertEqual(events, [('identity', 100, 120), ('second rule returned', 119, 120),
                                  ('second record prepared', 120), ('identity', 120, 125),
                                  ('failure record sized', 120)])

    def test_streamed_stdout_does_not_disable_stderr_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            commands = []
            code = 'import os; os.write(2, b"x" * 4096)'
            with self.assertRaisesRegex(ValueError, 'output exceeded its limit'):
                ocr_review.invoke([sys.executable, '-c', code], directory, os.environ,
                                  time.monotonic() + 5, commands, output_limit=1024,
                                  stdout_sink=hashlib.sha256().update)
            self.assertEqual(len(commands[0]['stderr']), 1024)

    def test_large_git_index_reaches_preview_and_rule(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = root / 'repo'
            repo.mkdir()
            exe = root / 'ocr'
            exe.touch(mode=0o700)
            env = {**os.environ, 'GIT_OPTIONAL_LOCKS': '0'}

            def git(*args, input=None):
                return subprocess.check_output(['git', *args], cwd=repo, env=env, input=input)

            git('init', '-q')
            (repo / 'demo.py').write_text('VALUE = 1\n')
            git('add', 'demo.py')
            git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=/dev/null',
                'commit', '-qm', 'baseline')
            oid = git('rev-parse', ':demo.py').strip()
            entries = b''.join(b'100644 ' + oid + f'\tentry-{n:04d}.py\n'.encode()
                               for n in range(2700))
            git('update-index', '--index-info', input=entries)
            (repo / 'demo.py').write_text('VALUE = 2\n')
            index = git('ls-files', '--stage', '-z')
            self.assertGreater(len(index), ocr_review.OUTPUT_LIMIT)
            expected = hashlib.sha256(index).hexdigest()
            with (patch.object(ocr_review, 'git_environment', return_value=env),
                  patch.object(ocr_review, 'delegate', side_effect=fake_delegate(['demo.py']))):
                report = ocr_review.collect(repo, exe)
            self.assertEqual(report['status'], 'complete', report)
            self.assertEqual(report['git']['index_sha256'], expected)
            self.assertEqual([command['argv'][2] for command in report['commands']],
                             ['preview', 'rule'])

    def test_managed_binary_metadata_error_becomes_failure_context(self):
        with patch.object(Path, 'is_file', side_effect=PermissionError('fixture')):
            report = ocr_review.collect(Path('/fixture'), Path('/fixture/ocr'))
        self.assertEqual(report['status'], 'failed')
        self.assertIn('fixture', report['reason'])

    def test_rule_paths_include_only_regular_contained_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'regular.rs').write_text('fn demo() {}')
            (root / 'link.m').symlink_to(root / 'regular.rs')
            (root / 'nested').symlink_to(root, target_is_directory=True)
            self.assertTrue(ocr_review.rule_path(root, 'regular.rs'))
            for path in ('link.m', 'nested/regular.rs', '../outside', '/etc/passwd',
                         './regular.rs', 'regular.rs/', '.', None):
                with self.subTest(path=path):
                    self.assertFalse(ocr_review.rule_path(root, path))

    def test_index_change_discards_context_even_if_worktree_bytes_are_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            exe = root / 'ocr'
            exe.touch(mode=0o700)
            preview = {'schema_version': '1', 'mode': 'workspace', 'reviewable_files': []}
            with (patch.object(ocr_review, 'git_environment', return_value={}),
                  patch.object(ocr_review, 'git_identity',
                               side_effect=[{'head': 'one', 'index_sha256': 'a'},
                                            {'head': 'one', 'index_sha256': 'b'}]),
                  patch.object(ocr_review, 'delegate', return_value=preview)):
                report = ocr_review.collect(root, exe)
            self.assertEqual(report['status'], 'stale')
            self.assertEqual(report['commands'], [])
