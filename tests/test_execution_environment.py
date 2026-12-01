import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_quality import contract, policy
from workflow.evidence import collect_evidence, validate_evidence
from workflow.runner import run_lane
from workflow.schema import check


class ExecutionEnvironmentTests(unittest.TestCase):
    def test_receipt_records_allowlisted_environment_and_lockfiles(self):
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as logs:
            root = Path(td); (root / 'Cargo.lock').write_text('locked')
            lane = dict(policy()['lanes'][0], parser='exitcode', argv=[sys.executable, '-c', 'pass'])
            with patch.dict(os.environ, {'QUALITY_SECRET_TEST': 'must-not-appear'}):
                result = run_lane(root, lane, Path(logs))
            self.assertEqual(result['status'], 'PASS')
            self.assertEqual(result['checks'], 1)
            environment = result['environment']
            self.assertEqual(environment['python_executable'], str(Path(sys.executable).resolve()))
            self.assertEqual([item['path'] for item in environment['lockfiles']], ['Cargo.lock'])
            self.assertNotIn('must-not-appear', json.dumps(result))
            self.assertEqual(check({'version': 1, 'contract_id': 'c', 'policy_id': 'p',
                'snapshot_id': 's', 'run_id': '0' * 32, 'lanes': [result]}, 'evidence'), [])

    def test_nonzero_and_missing_external_commands_cannot_pass(self):
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as logs:
            root = Path(td); (root / 'source.py').write_text('baseline')
            for argv in ([sys.executable, '-c', 'raise SystemExit(4)'], ['missing-quality-tool-xyz']):
                with self.subTest(argv=argv):
                    lane = dict(policy()['lanes'][0], parser='exitcode', argv=argv)
                    self.assertEqual(run_lane(root, lane, Path(logs))['status'], 'FAIL')

    def test_environment_drift_during_execution_fails(self):
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as logs:
            root = Path(td); (root / 'source.py').write_text('baseline')
            lane = dict(policy()['lanes'][0], parser='exitcode', argv=[sys.executable, '-c', 'pass'])
            with patch('workflow.environment.platform.system', side_effect=['before', 'after']):
                result = run_lane(root, lane, Path(logs))
            self.assertEqual(result['status'], 'FAIL')
            self.assertIn('environment changed', result['reason'])

    def test_evidence_detects_changed_environment_and_accepts_legacy_receipts(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); (root / 'test_x.py').write_text(
                'import unittest\nclass T(unittest.TestCase):\n def test_ok(self): pass\n')
            c, p = contract(), policy()
            evidence = collect_evidence(root, c, p, root / '.quality/logs')
            self.assertEqual(validate_evidence(root, c, p, evidence), [])
            with patch('workflow.environment.platform.system', return_value='different-platform'):
                self.assertTrue(any('environment' in e for e in validate_evidence(root, c, p, evidence)))
            legacy = copy.deepcopy(evidence)
            legacy['lanes'][0].pop('environment')
            (root / '.quality/runs' / (legacy['run_id'] + '.json')).write_text(json.dumps(legacy))
            started = root / '.quality/runs' / (legacy['run_id'] + '-started.json')
            marker = json.loads(started.read_text()); marker.pop('environment_recorded', None)
            started.write_text(json.dumps(marker))
            self.assertEqual(validate_evidence(root, c, p, legacy), [])

    def test_new_receipt_cannot_drop_environment_metadata(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); (root / 'source.py').write_text('baseline')
            c, p = contract(), policy()
            p['lanes'][0].update(parser='exitcode', argv=[sys.executable, '-c', 'pass'])
            evidence = collect_evidence(root, c, p, root / '.quality/logs')
            evidence['lanes'][0].pop('environment')
            (root / '.quality/runs' / (evidence['run_id'] + '.json')).write_text(json.dumps(evidence))
            self.assertTrue(any('environment' in e.lower() for e in validate_evidence(root, c, p, evidence)))

    def test_malformed_attempt_receipt_returns_validation_errors(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); (root / 'source.py').write_text('baseline')
            c, p = contract(), policy()
            p['lanes'][0].update(parser='exitcode', argv=[sys.executable, '-c', 'pass'])
            evidence = collect_evidence(root, c, p, root / '.quality/logs')
            started = root / '.quality/runs' / (evidence['run_id'] + '-started.json')
            for value in (None, [], {}, {'environment_recorded': 'false'}):
                started.write_text(json.dumps(value))
                with self.subTest(value=value):
                    self.assertTrue(validate_evidence(root, c, p, evidence))

    def test_relative_path_search_uses_child_working_directory(self):
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as logs:
            root = Path(td); tool = root / 'quality-local-command'
            tool.write_text('#!/bin/sh\nexit 0\n'); tool.chmod(0o700)
            lane = dict(policy()['lanes'][0], parser='exitcode', argv=[tool.name])
            with patch.dict(os.environ, {'PATH': '.'}):
                result = run_lane(root, lane, Path(logs))
            self.assertEqual(result['status'], 'PASS')
            self.assertEqual(result['environment']['command_executable'], str(tool.resolve()))

    def test_external_command_timeout_cannot_pass(self):
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as logs:
            root = Path(td); (root / 'source.py').write_text('baseline')
            lane = dict(policy()['lanes'][0], parser='exitcode', timeout=.05,
                argv=[sys.executable, '-c', 'import time; time.sleep(5)'])
            result = run_lane(root, lane, Path(logs))
            self.assertEqual(result['status'], 'FAIL')
            self.assertEqual(result['reason'], 'timeout')

    def test_exitcode_policy_is_explicit_and_counts_a_command_not_cases(self):
        p = policy(); p['lanes'][0]['parser'] = 'exitcode'
        self.assertEqual(check(p, 'policy'), [])
        p['lanes'][0]['parser'] = 'unknown-tool-format'
        self.assertTrue(check(p, 'policy'))


if __name__ == '__main__': unittest.main()
