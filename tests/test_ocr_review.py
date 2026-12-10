from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workflow import ocr_review


class OcrReviewTests(unittest.TestCase):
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
