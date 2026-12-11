import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from workflow import ocr_review


class OcrReviewTests(unittest.TestCase):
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
            preview = {'schema_version': '1', 'mode': 'workspace',
                       'reviewable_files': [{'path': 'demo.py'}]}
            rules = {'schema_version': '1', 'groups': [{'files': ['demo.py']}]}
            with (patch.object(ocr_review, 'git_environment', return_value=env),
                  patch.object(ocr_review, 'delegate', side_effect=[preview, rules]) as delegate):
                report = ocr_review.collect(repo, exe)
            self.assertEqual(report['status'], 'complete', report)
            self.assertEqual(report['git']['index_sha256'], expected)
            self.assertEqual([call.args[1][0] for call in delegate.call_args_list],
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
