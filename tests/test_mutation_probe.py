"""Fault-probe checks; hook fixtures do not prove native Desktop approval."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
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
            self.assertNotIn('VERIFIED', result.get('systemMessage', ''))
            self.assertIn('run approved checks', result.get('reason', result.get('systemMessage', '')))
        finally:
            fixture.tearDown()


class MutationClassificationTests(unittest.TestCase):
    def test_only_assertion_failures_kill_mutants(self):
        path = Path(__file__).resolve().parents[1] / 'scripts/check_guard_mutations.py'
        spec = importlib.util.spec_from_file_location('guard_mutations', path)
        probe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(probe)
        self.assertEqual(probe.classify({'checks': 1, 'failures': 1, 'errors': 0, 'skipped': 0}), 'killed')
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
        path = Path(__file__).resolve().parents[1] / 'scripts/check_guard_mutations.py'
        spec = importlib.util.spec_from_file_location('guard_mutations', path)
        probe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(probe)
        name, target, old, _ = probe.MUTATIONS[0]
        output = io.StringIO()
        with patch.object(probe, 'MUTATIONS', ((name, target, old, old),)):
            with contextlib.redirect_stdout(output):
                self.assertEqual(probe.main(), 1)
        result = json.loads(output.getvalue())
        self.assertEqual(result['failures'], 1)
        self.assertEqual(result['probes'][0]['outcome'], 'survived')
