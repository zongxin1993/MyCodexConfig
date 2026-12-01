"""C++ receipt regressions: a green configure/build is not behavioral evidence."""
import importlib.util
import json
from pathlib import Path
import subprocess
import shutil
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('cpp_checks', ROOT / 'scripts/check_cpp_fixture.py')
checks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checks)

PASS_REPORT = ('<testsuite tests="1" failures="0" disabled="0" skipped="0">'
               '<testcase name="reservation_contract" status="run" />'
               '</testsuite>')
OLD_SUMMARY = '100% tests passed, 0 tests failed out of 1\n'


def ctest_result(argv, stdout=OLD_SUMMARY, report=PASS_REPORT, *, returncode=0, stderr=''):
    if report is not None and '--output-junit' in argv:
        Path(argv[argv.index('--output-junit') + 1]).write_text(report)
    return subprocess.CompletedProcess(argv, returncode, stdout, stderr)


class CppReceiptTests(unittest.TestCase):
    def run_fixture(self, behavior=None, **options):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'src'
            root.mkdir()
            manifest = root / 'CMakeLists.txt'
            manifest.write_text('fixture')
            def run(argv, **kwargs):
                result = behavior(argv, manifest) if behavior else None
                if result is not None:
                    return result
                if '--output-on-failure' in argv:
                    return ctest_result(argv)
                return subprocess.CompletedProcess(argv, 0, 'actual tool version\n', '')
            with patch.object(checks.subprocess, 'run', side_effect=run):
                result = checks.check(root, Path(td) / 'logs', **options)
            self.assertEqual(json.loads((Path(td) / 'logs/checks.json').read_text()), result)
            logs = [(Path(td) / 'logs' / row['log']).read_text() for row in result['checks']]
            return result, logs

    def test_nonzero_test_keeps_original_log_and_blocks(self):
        def fail(argv, manifest):
            if '--output-on-failure' in argv:
                return ctest_result(argv, 'real assertion failed\n', returncode=8, stderr='original stderr\n')
        result, logs = self.run_fixture(fail)
        self.assertEqual(result['status'], 'BLOCKED')
        self.assertIn('real assertion failed\noriginal stderr\n', logs)

    def test_zero_ctest_tests_blocks_success_exit(self):
        def empty(argv, manifest):
            if '--output-on-failure' in argv:
                report = '<testsuite tests="0" failures="0" disabled="0" skipped="0" />'
                return ctest_result(argv, 'No tests were found!!!\n', report)
        result, _ = self.run_fixture(empty)
        self.assertEqual(result['status'], 'BLOCKED')

    def test_ctest_4_5_summary_passes_with_junit(self):
        def new_summary(argv, manifest):
            if '--output-on-failure' in argv:
                return ctest_result(argv, '100% tests passed out of 1\n')
        result, logs = self.run_fixture(new_summary)
        self.assertEqual(result['status'], 'PASS')
        self.assertEqual([row['test_count'] for row in result['checks'] if 'test_count' in row], [1, 1])
        self.assertIn('100% tests passed out of 1\n', logs)

    def test_missing_malformed_or_inconsistent_junit_blocks_success_exit(self):
        unknown_encoding = '<?xml version="1.0" encoding="unknown"?>'
        unsupported_encoding = '<?xml version="1.0" encoding="shift_jis"?>'
        for report in (None, '<testsuite', unknown_encoding + PASS_REPORT,
                       unsupported_encoding + PASS_REPORT,
                       PASS_REPORT.replace('tests="1"', 'tests="2"')):
            with self.subTest(report=report):
                def invalid(argv, manifest):
                    if '--output-on-failure' in argv:
                        return ctest_result(argv, report=report)
                result, _ = self.run_fixture(invalid)
                self.assertEqual(result['status'], 'BLOCKED')

    def test_ubsan_diagnostic_with_zero_exit_cannot_pass(self):
        def warning(argv, manifest):
            if '--output-on-failure' in argv:
                return ctest_result(argv, 'runtime error: signed integer overflow\n' + OLD_SUMMARY)
        result, _ = self.run_fixture(warning, sanitizers=True)
        self.assertEqual(result['status'], 'BLOCKED')

    def test_ctest_nonpassing_cases_block_despite_success_exit(self):
        for case in ('<testcase status="notrun"><skipped /></testcase>',
                     '<testcase status="disabled" />',
                     '<testcase status="run"><failure /></testcase>',
                     '<testcase status="run"><error /></testcase>'):
            with self.subTest(case=case):
                def nonpassing(argv, manifest):
                    if '--output-on-failure' in argv:
                        report = PASS_REPORT.replace('<testcase name="reservation_contract" status="run" />', case)
                        return ctest_result(argv, report=report)
                result, _ = self.run_fixture(nonpassing)
                self.assertEqual(result['status'], 'BLOCKED')

    def test_symlink_introduced_by_command_keeps_blocked_receipt(self):
        def escape(argv, manifest):
            if '--build' in argv and not (manifest.parent / 'escape').is_symlink():
                (manifest.parent / 'escape').symlink_to(manifest.parent.parent / 'outside')
        result, _ = self.run_fixture(escape)
        self.assertEqual(result['status'], 'BLOCKED')
        self.assertIn('symlink', result['source_error'])

    def test_source_drift_invalidates_all_green_commands(self):
        def drift(argv, manifest):
            if '--build' in argv:
                manifest.write_text('changed')
        result, _ = self.run_fixture(drift)
        self.assertEqual(result['status'], 'BLOCKED')
        self.assertNotEqual(result['source_hashes_before'], result['source_hashes_after'])

    def test_missing_tool_and_timeout_have_blocked_receipts(self):
        for error in (FileNotFoundError('missing compiler'), subprocess.TimeoutExpired(['cmake'], 1)):
            with self.subTest(error=error):
                def fail(argv, manifest):
                    raise error
                result, _ = self.run_fixture(fail)
                self.assertEqual(result['status'], 'BLOCKED')
                self.assertTrue(result['checks'][0]['error'])

    def test_profiles_are_debug_and_release_and_counts_are_real(self):
        result, _ = self.run_fixture()
        self.assertEqual(result['status'], 'PASS')
        self.assertEqual([row['test_count'] for row in result['checks'] if 'test_count' in row], [1, 1])
        commands = [row['command'] for row in result['checks']]
        for profile in ('Debug', 'Release'):
            self.assertTrue(any('-DCMAKE_BUILD_TYPE=' + profile in argv for argv in commands))

    def test_unknown_profile_rejected_before_writing(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'src'; root.mkdir()
            evidence = Path(td) / 'logs'
            with self.assertRaises(ValueError):
                checks.check(root, evidence, profiles=('Relase',))
            self.assertFalse(evidence.exists())

    def test_evidence_source_overlap_existing_and_symlink_escape_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'src'; root.mkdir()
            with self.assertRaises(ValueError): checks.check(root, root / 'logs')
            with self.assertRaises(FileExistsError): checks.check(root, Path(td))
            (root / 'escape').symlink_to(Path(td) / 'secret')
            (Path(td) / 'secret').write_text('private')
            with self.assertRaises(ValueError): checks.check(root, Path(td) / 'logs')

    def test_unknown_relative_compiler_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                checks.check(Path(td), Path(td).parent / 'unused-cpp-evidence', compiler='ccache g++')

    def test_mutation_compile_error_is_never_a_behavioral_kill(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'src'
            shutil.copytree(ROOT / 'examples/cpp-reservation', root)
            def run(argv, **kwargs):
                is_mutant = 'fault-source-' in str(kwargs['cwd'])
                if is_mutant and '--build' in argv:
                    return subprocess.CompletedProcess(argv, 2, 'compiler error\n', '')
                if '--output-on-failure' in argv:
                    return ctest_result(argv)
                return subprocess.CompletedProcess(argv, 0, 'actual tool version\n', '')
            with patch.object(checks.subprocess, 'run', side_effect=run):
                result = checks.check(root, Path(td) / 'logs', probe_faults=True)
            self.assertEqual(result['status'], 'BLOCKED')
            self.assertEqual([row['killed'] for row in result['fault_probes']], [False, False])
            self.assertEqual(checks.source_hashes(root), result['source_hashes_before'])

    def test_failed_baseline_does_not_claim_mutation_kills(self):
        def fail(argv, manifest):
            if '--output-on-failure' in argv:
                return subprocess.CompletedProcess(argv, 8, 'CHECK failed: baseline\n', '')
        result, _ = self.run_fixture(fail, probe_faults=True)
        self.assertEqual(result['status'], 'BLOCKED')
        self.assertEqual(result['fault_probes'], [])


if __name__ == '__main__':
    unittest.main()
