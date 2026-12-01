"""Read-only traceability never promotes aggregate execution to semantic coverage."""
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from workflow.contract import contract_id, digest, validate_contract
from workflow.evidence import collect_evidence
from workflow.schema import check

ROOT = Path(__file__).resolve().parents[1]


def fixture():
    return (json.loads((ROOT / 'examples/contract.example.json').read_text()),
            json.loads((ROOT / 'examples/project-quality.python.json').read_text()))


def sourced():
    quote = 'Only accept integers. 不修改鉴权。'
    return {'original_source': {'reference': 'chat:42', 'quote': quote,
                               'sha256': hashlib.sha256(quote.encode('utf-8')).hexdigest()},
            'intent': 'Validate input', 'non_goals': ['New endpoint'],
            'forbidden_changes': ['Authentication']}


class SourceTests(unittest.TestCase):
    def test_optional_source_and_distinct_scope_preserve_legacy(self):
        contract, policy = fixture()
        self.assertEqual(validate_contract(contract, policy, approved=False), [])
        contract['requirements'][0].update(sourced())
        self.assertEqual(check(contract['requirements'], 'requirements'), [])
        self.assertEqual(validate_contract(contract, policy, approved=False), [])
        self.assertTrue(validate_contract(contract, policy))  # Quote is not plan approval.

    def test_hash_integrity_and_schema_reject_malformed_source(self):
        for field, value in [('original_source', {}), ('intent', ' '), ('non_goals', 'none'),
                             ('forbidden_changes', [' ']),
                             ('original_source', dict(sourced()['original_source'], sha256='BAD'))]:
            contract, policy = fixture()
            contract['requirements'][0][field] = value
            self.assertTrue(check(contract['requirements'], 'requirements'))
            self.assertTrue(validate_contract(contract, policy, approved=False))
        contract, policy = fixture()
        contract['requirements'][0].update(sourced())
        contract['requirements'][0]['original_source']['quote'] += '!'
        self.assertTrue(any('integrity' in e for e in validate_contract(contract, policy, approved=False)))

    def test_every_source_and_scope_field_changes_semantic_identity(self):
        contract, _ = fixture()
        contract['requirements'][0].update(sourced())
        before = contract_id(contract)
        for field, value in sourced().items():
            changed = copy.deepcopy(contract)
            changed['requirements'][0][field] = dict(value, reference='chat:43') if isinstance(value, dict) else ('Other' if isinstance(value, str) else ['Other'])
            self.assertNotEqual(before, contract_id(changed))


class ReportTests(unittest.TestCase):
    def report(self, *args, **kwargs):
        from workflow.traceability import build_report
        return build_report(*args, **kwargs)

    def test_delta_by_stable_id_and_links_without_inferred_pass(self):
        base, policy = fixture()
        base['requirements'].append(dict(base['requirements'][0], id='REQ-removed', required=False))
        current = copy.deepcopy(base)
        current['requirements'].pop()
        current['requirements'][0]['statement'] = 'Only integers'
        current['requirements'].append(dict(current['requirements'][0], id='REQ-added', required=False))
        result = self.report(base, current, policy)
        self.assertEqual(result['delta'], {'added': ['REQ-added'], 'modified': ['REQ-1'], 'removed': ['REQ-removed']})
        self.assertEqual(result['requirements'][0]['tasks'], ['TASK-1'])
        self.assertEqual(result['requirements'][0]['acceptance'][0],
                         {'id': 'AC-1', 'lane': 'tests', 'coverage': 'UNVERIFIED', 'tests': []})
        self.assertFalse(result['approval_verified'])
        self.assertFalse(result['semantic_correctness_verified'])

    def test_unknown_and_duplicate_plan_links_fail_closed(self):
        for mutate in (lambda c: c['plan']['tasks'][0]['requirements'].append('REQ-1'),
                       lambda c: c['plan']['tasks'][0]['requirements'].append('REQ-unknown'),
                       lambda c: c['requirements'].append(copy.deepcopy(c['requirements'][0]))):
            contract, policy = fixture()
            mutate(contract)
            with self.assertRaises(ValueError): self.report(contract, contract, policy)

    def test_cli_is_read_only_and_malformed_input_has_nonzero_exit(self):
        contract, policy = fixture()
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as directory:
            path = Path(directory)
            for name, value in [('base', contract), ('current', contract), ('policy', policy)]:
                (path / name).write_text(json.dumps(value))
            args = [sys.executable, '-m', 'workflow.traceability', '--baseline', str(path / 'base'),
                    '--current', str(path / 'current'), '--policy', str(path / 'policy')]
            before = {p.name: p.read_bytes() for p in path.iterdir()}
            run = subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(run.stdout)['delta']['modified'], [])
            self.assertEqual(before, {p.name: p.read_bytes() for p in path.iterdir()})
            (path / 'current').write_text('{}')
            self.assertNotEqual(subprocess.run(args, cwd=ROOT, capture_output=True).returncode, 0)

    def test_manifest_requires_actual_receipt_source_and_exact_mapping(self):
        contract, policy = fixture()
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as directory:
            root = Path(directory) / 'source'; root.mkdir()
            tests = [{'id': 'case.integer', 'lane': 'tests', 'acceptance': ['AC-1'], 'status': 'PASS'}]
            output = json.dumps({'checks': 1, 'failures': 0, 'skipped': 0, 'tests': tests})
            (root / 'check.py').write_text('print(' + repr(output) + ')\n')
            policy['lanes'][0].update(argv=[sys.executable, 'check.py'], parser='json')
            evidence = collect_evidence(root, contract, policy, Path(directory) / 'logs')
            manifest = {key: evidence[key] for key in ('contract_id', 'policy_id', 'snapshot_id', 'run_id')}
            manifest.update(evidence_id=digest(evidence), tests=[{'id': 'case.integer', 'lane': 'tests', 'acceptance': ['AC-1'], 'status': 'PASS'}])
            aggregate = self.report(contract, contract, policy, root=root, evidence=evidence)
            self.assertEqual(aggregate['requirements'][0]['acceptance'][0]['coverage'], 'UNVERIFIED')
            mapped = self.report(contract, contract, policy, root=root, evidence=evidence, test_manifest=manifest)
            self.assertEqual(mapped['requirements'][0]['acceptance'][0]['coverage'], 'TEST_PASS')
            for mutate in (lambda m: m.update(run_id='0' * 32),
                           lambda m: m.update(snapshot_id='stale'),
                           lambda m: m.update(evidence_id='stale'),
                           lambda m: m['tests'].append(copy.deepcopy(m['tests'][0])),
                           lambda m: m['tests'][0].update(id=''),
                           lambda m: m['tests'][0].update(extra='unknown'),
                           lambda m: m['tests'][0].update(id='invented.test'),
                           lambda m: m['tests'][0].update(acceptance=[]),
                           lambda m: m['tests'][0].update(status='FAIL'),
                           lambda m: m['tests'][0].update(status='SKIP'),
                           lambda m: m['tests'][0].update(lane='unknown'),
                           lambda m: m['tests'][0].update(acceptance=['unknown']),
                           lambda m: m['tests'][0].update(acceptance=['AC-1', 'AC-1']),
                           lambda m: m.update(tests=[])):
                bad = copy.deepcopy(manifest); mutate(bad)
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    self.report(contract, contract, policy, root=root, evidence=evidence, test_manifest=bad)
            with self.assertRaises(ValueError): self.report(contract, contract, policy, evidence=evidence, test_manifest=manifest)
            (root / 'check.py').write_text('print("different bytes")')
            with self.assertRaises(ValueError): self.report(contract, contract, policy, root=root, evidence=evidence, test_manifest=manifest)

    def test_log_test_counts_cannot_be_replaced_by_aggregate_pass(self):
        contract, policy = fixture()
        tests = [{'id': 'case.integer', 'lane': 'tests', 'acceptance': ['AC-1'], 'status': 'PASS'}]
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as directory:
            root = Path(directory) / 'source'; root.mkdir()
            # Valid successful aggregate evidence, but only one declared test of two.
            output = json.dumps({'checks': 2, 'failures': 0, 'skipped': 0, 'tests': tests})
            (root / 'check.py').write_text('print(' + repr(output) + ')\n')
            policy['lanes'][0].update(argv=[sys.executable, 'check.py'], parser='json')
            evidence = collect_evidence(root, contract, policy, Path(directory) / 'logs')
            manifest = {key: evidence[key] for key in ('contract_id', 'policy_id', 'snapshot_id', 'run_id')}
            manifest.update(evidence_id=digest(evidence), tests=tests)
            with self.assertRaisesRegex(ValueError, 'counts'):
                self.report(contract, contract, policy, root=root, evidence=evidence, test_manifest=manifest)

    def test_unmapped_acceptance_in_same_lane_remains_unverified(self):
        contract, policy = fixture()
        contract['plan']['acceptance'].append(dict(contract['plan']['acceptance'][0], id='AC-2'))
        tests = [{'id': 'case.integer', 'lane': 'tests', 'acceptance': ['AC-1'], 'status': 'PASS'},
                 {'id': 'case.unmapped', 'lane': 'tests', 'acceptance': [], 'status': 'PASS'}]
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as directory:
            root = Path(directory) / 'source'; root.mkdir()
            output = json.dumps({'checks': 2, 'failures': 0, 'skipped': 0, 'tests': tests})
            (root / 'check.py').write_text('print(' + repr(output) + ')\n')
            policy['lanes'][0].update(argv=[sys.executable, 'check.py'], parser='json')
            evidence = collect_evidence(root, contract, policy, Path(directory) / 'logs')
            manifest = {key: evidence[key] for key in ('contract_id', 'policy_id', 'snapshot_id', 'run_id')}
            manifest.update(evidence_id=digest(evidence), tests=tests)
            report = self.report(contract, contract, policy, root=root, evidence=evidence, test_manifest=manifest)
            self.assertEqual([ac['coverage'] for ac in report['requirements'][0]['acceptance']],
                             ['TEST_PASS', 'UNVERIFIED'])


if __name__ == '__main__': unittest.main()
