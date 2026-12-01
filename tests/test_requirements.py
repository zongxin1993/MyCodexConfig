"""Optional clarification stays backward compatible and fails closed on unknown facts."""
import copy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from workflow.contract import contract_id, validate_contract
from workflow.schema import check

ROOT = Path(__file__).resolve().parents[1]


def fixture():
    contract = json.loads((ROOT / 'examples/contract.example.json').read_text())
    contract['approvals']['plan'] = 'User approved this fixture plan'
    policy = json.loads((ROOT / 'examples/project-quality.python.json').read_text())
    return contract, policy


def clarification():
    return {
        'preconditions': ['The input endpoint is available'],
        'trigger': 'A client submits a value',
        'response': 'Accept integers and reject other values',
        'examples': [
            {'id': 'EX-positive', 'kind': 'positive', 'given': 'Endpoint ready',
             'when': 'Submit 1', 'then': 'Accept 1'},
            {'id': 'EX-negative', 'kind': 'negative', 'given': 'Endpoint ready',
             'when': 'Submit a string', 'then': 'Reject the value'},
            {'id': 'EX-boundary', 'kind': 'boundary', 'given': 'Endpoint ready',
             'when': 'Submit 0', 'then': 'Accept 0'},
        ],
        'assumptions': [
            {'id': 'AS-1', 'statement': 'Zero is an integer',
             'source': 'User confirmed in requirement discussion',
             'status': 'confirmed', 'critical': True}
        ],
    }


class RequirementsTests(unittest.TestCase):
    def test_legacy_contract_is_accepted_without_clarification(self):
        contract, policy = fixture()
        self.assertEqual(check(contract['requirements'], 'requirements'), [])
        self.assertEqual(validate_contract(contract, policy), [])

    def test_structured_examples_and_confirmed_assumptions_are_accepted(self):
        contract, policy = fixture()
        contract['requirements'][0]['clarification'] = clarification()
        self.assertEqual(check(contract['requirements'], 'requirements'), [])
        self.assertEqual(validate_contract(contract, policy), [])

    def test_clarification_fields_are_individually_optional(self):
        for field, value in clarification().items():
            with self.subTest(field=field):
                contract, policy = fixture()
                contract['requirements'][0]['clarification'] = {field: value}
                self.assertEqual(validate_contract(contract, policy), [])

    def test_malformed_clarification_is_rejected_by_both_schemas(self):
        invalid = [None, 'prose', {'preconditions': 'ready'},
                   {'preconditions': [' ']}, {'trigger': []}, {'response': ' '},
                   {'typo': True}, {'examples': {}}, {'examples': []}, {'assumptions': {}}]
        for collection, item in [('examples', clarification()['examples'][0]),
                                 ('assumptions', clarification()['assumptions'][0])]:
            for field in item:
                incomplete = copy.deepcopy(item)
                del incomplete[field]
                invalid.append({collection: [incomplete]})
            for field, value in item.items():
                malformed = copy.deepcopy(item)
                malformed[field] = 1 if isinstance(value, bool) else ' '
                invalid.append({collection: [malformed]})
            invalid.append({collection: [dict(item, extra='unexpected')]})
        invalid += [{'examples': [dict(clarification()['examples'][0], kind='recovery')]},
                    {'assumptions': [dict(clarification()['assumptions'][0], status='resolved')]}]
        for value in invalid:
            with self.subTest(value=value):
                contract, policy = fixture()
                contract['requirements'][0]['clarification'] = value
                self.assertTrue(check(contract['requirements'], 'requirements'))
                self.assertTrue(validate_contract(contract, policy))

    def test_critical_proposed_assumptions_block_even_without_approval_check(self):
        for approved in (True, False):
            for critical, status, blocked in [(True, 'proposed', True),
                                               (False, 'proposed', False),
                                               (True, 'confirmed', False)]:
                with self.subTest(approved=approved, critical=critical, status=status):
                    contract, policy = fixture()
                    detail = clarification()
                    detail['assumptions'][0].update(critical=critical, status=status)
                    contract['requirements'][0]['clarification'] = detail
                    errors = validate_contract(contract, policy, approved=approved)
                    self.assertEqual(bool(errors), blocked)
                    if blocked:
                        self.assertTrue(any('AS-1' in error and 'critical' in error for error in errors))

    def test_duplicate_example_and_assumption_ids_are_rejected(self):
        for collection in ('examples', 'assumptions'):
            contract, policy = fixture()
            detail = clarification()
            detail[collection].append(copy.deepcopy(detail[collection][0]))
            contract['requirements'][0]['clarification'] = detail
            self.assertTrue(any('duplicate id' in error for error in validate_contract(contract, policy)))

    def test_meaning_and_provenance_changes_invalidate_contract_id(self):
        contract, _ = fixture()
        contract['requirements'][0]['clarification'] = clarification()
        before = contract_id(contract)
        changes = [lambda d: d['preconditions'].append('User is signed in'),
                   lambda d: d.update(trigger='A client deletes a value'),
                   lambda d: d.update(response='Reject all input'),
                   lambda d: d['examples'][0].update(then='Reject 1'),
                   lambda d: d['assumptions'][0].update(statement='Zero is excluded'),
                   lambda d: d['assumptions'][0].update(source='Unverified inference'),
                   lambda d: d['assumptions'][0].update(status='proposed')]
        for mutate in changes:
            changed = copy.deepcopy(contract)
            mutate(changed['requirements'][0]['clarification'])
            self.assertNotEqual(contract_id(changed), before)


if __name__ == '__main__':
    unittest.main()
