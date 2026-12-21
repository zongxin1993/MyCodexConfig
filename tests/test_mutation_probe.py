"""Fault-probe checks; hook fixtures do not prove native Desktop approval."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_guard as fixture_module


class GuardPrerequisiteTests(unittest.TestCase):
    def test_incomplete_test_evidence_cannot_accept(self):
        fixture = fixture_module.GuardTests()
        fixture.setUp()
        try:
            fixture.prepare()
            fixture.action('check')
            fixture.review('code')
            self.assertIn('VERIFIED', fixture.event('Stop')['systemMessage'])
            # Preserve review binding but withdraw completion evidence. A prior
            # successful review cannot substitute for a completed test receipt.
            with fixture_module.g.Store(fixture.states, fixture.session).locked() as state:
                state['test']['status'] = 'running'
            result = fixture.event('Stop')
            self.assertNotIn('VERIFIED', result.get('systemMessage', ''), '[probe:final-test-prerequisite]')
            self.assertIn('run approved checks', result.get('reason', result.get('systemMessage', '')))
        finally:
            fixture.tearDown()

    def test_foreign_example_does_not_become_local_when_fully_covered(self):
        from workflow.contract import validate_behavior_links
        requirements = [dict(id=key, clarification=dict(examples=[dict(id=example)]))
                        for key, example in [('R1', 'own'), ('R2', 'other')]]
        plan = dict(tasks=[], acceptance=[
            dict(id='AC1', requirement='R1', examples=['own']),
            dict(id='AC2', requirement='R2', examples=['other'])])
        self.assertEqual(validate_behavior_links(requirements, plan), [])
        plan['acceptance'][0]['examples'].append('other')
        self.assertTrue(validate_behavior_links(requirements, plan), '[probe:foreign-example]')


class MutationClassificationTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / 'scripts/check_guard_mutations.py'
        spec = importlib.util.spec_from_file_location('guard_mutations', path)
        self.probe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.probe)

    def test_unrelated_assertion_cannot_kill(self):
        with tempfile.TemporaryDirectory() as tmp:
            tests = Path(tmp)/'tests'
            tests.mkdir()
            target = 'sample.Case.test_target'
            for body, expected in [
                    ('self.fail("setup failed")', 'unrelated-failure'),
                    ('self.skipTest("unsupported")', 'skipped'),
                    ('raise ImportError("missing")', 'test-error'),
                    ('bad syntax', 'build-error'),
                    ('self.assertFalse(True, "[probe:sample]")', 'killed'),
                    ('self.assertFalse(True, "[probe:other]")', 'unrelated-failure')]:
                (tests/'sample.py').write_text('import unittest\nclass Case(unittest.TestCase):\n'
                                               '    def test_target(self):\n        ' + body + '\n')
                with self.subTest(body=body):
                    report = self.probe.run_target(tmp, target, 'sample')
                    self.assertEqual(report['outcome'], expected, report)
                    # unittest exits zero for a skip. The probe still rejects that outcome.
                    self.assertEqual(report['exit_code'], 0 if expected == 'skipped' else 1)

    def test_malformed_timeout_and_empty_results_fail_closed(self):
        for result, reason in [
                (subprocess.TimeoutExpired('target', 1), 'timeout'),
                (subprocess.CompletedProcess([], 1, 'not json', 'crash'), 'invalid-result'),
                (subprocess.CompletedProcess([], 0, '{}', ''), 'invalid-result')]:
            with patch.object(self.probe.subprocess, 'run',
                              side_effect=result if isinstance(result, Exception) else None,
                              return_value=result):
                output = self.probe.run_target('.', 'sample.Case.test_target', 'sample')
                self.assertEqual(output['outcome'], reason)
        for checks in (0, 2, True):
            self.assertNotEqual(self.probe.classify(dict(checks=checks, failures=1, errors=0,
                                skipped=0, matched=True)), 'killed')

    def test_baseline_and_marker_failures_never_count_as_kills(self):
        probe = self.probe
        name, target, old, new = probe.MUTATIONS[0]
        output = io.StringIO()
        with patch.object(probe, 'MUTATIONS', ((name, target, old, new),)), \
                patch.object(probe, 'run_target', return_value=dict(outcome='test-error')):
            with contextlib.redirect_stdout(output):
                self.assertEqual(probe.main(), 1)
        self.assertEqual(json.loads(output.getvalue())['probes'][0]['outcome'], 'baseline-failed')
        with patch.object(probe, 'MUTATIONS', ((name, target, 'if ', new),)), \
                patch.object(probe, 'run_target', return_value=dict(outcome='survived')):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(probe.main(), 1)
            self.assertEqual(json.loads(output.getvalue())['probes'][0]['outcome'], 'mutation-marker-error')

    def test_only_assertion_failures_kill_mutants(self):
        probe = self.probe
        self.assertNotEqual(probe.classify({'checks': 1, 'failures': 1, 'errors': 0, 'skipped': 0}), 'killed')
        for report in (
            {'checks': 1, 'failures': 0, 'errors': 0, 'skipped': 0},
            {'checks': 1, 'failures': 0, 'errors': 1, 'skipped': 0},
            {'checks': 0, 'failures': 0, 'errors': 0, 'skipped': 0},
            {'checks': 1, 'failures': 1, 'errors': 1, 'skipped': 0},
            {'checks': 1, 'failures': 1, 'errors': 0, 'skipped': 1},
        ):
            self.assertNotEqual(probe.classify(report), 'killed')
        self.assertEqual(probe.classify({'checks': 1, 'failures': 0, 'errors': 0, 'skipped': 0}), 'survived')

    def test_surviving_noop_mutation_makes_probe_fail(self):
        probe = self.probe
        name, target, old, _ = probe.MUTATIONS[0]
        output = io.StringIO()
        with patch.object(probe, 'MUTATIONS', ((name, target, old, old),)):
            with contextlib.redirect_stdout(output):
                self.assertEqual(probe.main(), 1)
        result = json.loads(output.getvalue())
        self.assertEqual(result['failures'], 1)
        self.assertEqual(result['probes'][0]['outcome'], 'survived')
