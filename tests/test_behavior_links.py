"""Optional dependency, AC and scoped example links on portable contracts."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from workflow.contract import contract_id, validate_contract
from workflow.schema import check
from workflow.traceability import build_report

ROOT = Path(__file__).resolve().parents[1]


def fixture():
    data = json.loads((ROOT/'examples/contract.example.json').read_text())
    policy = json.loads((ROOT/'examples/project-quality.python.json').read_text())
    one = data['requirements'][0]
    one['clarification'] = dict(examples=[
        dict(id='bad', given='Ready', when='Submit text', then='Reject', kind='negative')])
    two = dict(one, id='REQ-2', statement='Keep integer input',
               clarification=dict(examples=[dict(id='ok', given='Ready', when='Submit 1',
                                                  then='Keep 1', kind='positive')]))
    data['requirements'].append(two)
    data['plan']['tasks'] = [
        dict(id='reject', requirements=['REQ-1'], depends_on=['parse'], acceptance=['AC-1']),
        dict(id='accept', requirements=['REQ-2'], depends_on=['parse'], acceptance=['AC-2']),
        dict(id='parse', requirements=['REQ-1', 'REQ-2'])]
    ac = data['plan']['acceptance'][0]
    ac.update(examples=['bad'])
    data['plan']['acceptance'].append(dict(ac, id='AC-2', requirement='REQ-2',
                                           examples=['ok'], criterion='The parser shall retain 1'))
    return data, policy


class BehaviorLinks(unittest.TestCase):
    def test_shared_prerequisite_and_schema_parity(self):
        data, policy = fixture()
        self.assertEqual(validate_contract(data, policy, approved=False), [])
        self.assertEqual(check(data['plan'], 'plan'), [])
        plan = json.loads((ROOT/'schemas/plan.schema.json').read_text())
        embedded = json.loads((ROOT/'schemas/contract.schema.json').read_text())['properties']['plan']
        self.assertEqual({k: v for k, v in plan.items() if k not in ('$schema', 'title')}, embedded)
        changed = copy.deepcopy(data)
        changed['plan']['tasks'][0]['depends_on'].append('accept')
        self.assertNotEqual(contract_id(changed), contract_id(data))
        self.assertEqual(validate_contract(changed, policy, approved=False), [])

    def test_invalid_references_and_coverage(self):
        for change in (
            lambda t, ac: t[2].update(depends_on=['reject']),
            lambda t, ac: t[0].update(depends_on=['reject']),
            lambda t, ac: t[0].update(depends_on=['parse', 'parse']),
            lambda t, ac: t[0].update(depends_on=['unknown']),
            lambda t, ac: t[1].update(acceptance=['AC-1']),
            lambda t, ac: t[1].update(acceptance=['AC-2', 'AC-2']),
            lambda t, ac: t[1].update(acceptance=['AC-3']),
            lambda t, ac: t[1].pop('acceptance'),
            lambda t, ac: t[0].update(requirements=['REQ-1', 'REQ-2']),
            lambda t, ac: ac.append(dict(ac[0], id='AC-unowned')),
            lambda t, ac: ac[0].update(examples=['ok']),
            lambda t, ac: ac[0].update(examples=['bad', 'bad']),
            lambda t, ac: ac[0].update(examples=[]),
            lambda t, ac: ac[1].pop('examples'),
        ):
            data, policy = fixture()
            change(data['plan']['tasks'], data['plan']['acceptance'])
            with self.subTest(plan=data['plan']):
                self.assertTrue(validate_contract(data, policy, approved=False))

    def test_scoped_ids_and_extra_uncovered_example(self):
        data, policy = fixture()
        example = data['requirements'][1]['clarification']['examples'][0]
        example['id'] = 'bad'  # IDs are local to each requirement.
        data['plan']['acceptance'][1]['examples'] = ['bad']
        self.assertEqual(validate_contract(data, policy, approved=False), [])
        data['requirements'][1]['clarification']['examples'].append(dict(example, id='extra'))
        self.assertTrue(validate_contract(data, policy, approved=False))

    def test_delta_shows_rebinding_and_preserves_no_inferred_pass(self):
        base, policy = fixture()
        current = copy.deepcopy(base)
        plan = current['plan']
        plan['tasks'][1]['depends_on'] = ['reject']
        plan['tasks'][0]['acceptance'] = ['replacement']
        plan['acceptance'][0]['id'] = 'replacement'
        plan['acceptance'][1].update(criterion='The parser shall preserve integers', lane='second')
        policy['lanes'].append(dict(policy['lanes'][0], id='second'))
        current['requirements'][0]['clarification']['examples'][0]['then'] = 'Return error'
        report = build_report(base, current, policy)
        changes = report['changes']
        self.assertEqual(changes['tasks']['accept']['before']['depends_on'], ['parse'])
        self.assertEqual(changes['tasks']['reject']['after']['acceptance'], ['replacement'])
        self.assertIsNone(changes['acceptance']['AC-1']['after'])
        self.assertIsNone(changes['acceptance']['replacement']['before'])
        self.assertEqual(changes['acceptance']['AC-2']['after']['lane'], 'second')
        self.assertEqual(changes['examples']['REQ-1/bad']['after']['then'], 'Return error')
        ac = report['requirements'][0]['acceptance'][0]
        self.assertEqual((ac['tasks'], ac['examples'], ac['coverage']), (['reject'], ['bad'], 'UNVERIFIED'))
        self.assertFalse(report['semantic_correctness_verified'])

    def test_installed_mapped_example_outside_source(self):
        import install
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            for path, value in install.payload().items():
                target = home / path
                target.parent.mkdir(exist_ok=True, parents=True)
                target.write_bytes(value)
            example = 'examples/contract.mapped.json'
            cmd = [sys.executable, '-B', '-m', 'workflow.traceability', '--baseline', example,
                   '--current', example, '--policy', 'examples/project-quality.python.json']
            run = subprocess.run(cmd, cwd=home, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertTrue(json.loads(run.stdout)['requirements'][0]['acceptance'][0]['examples'])
