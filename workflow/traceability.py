"""Read-only requirement deltas and declared test mappings; never an approval gate.

A manifest binds contract_id, policy_id, snapshot_id, run_id and evidence_id
(the canonical digest of the evidence). Its tests array contains objects with
id, lane, acceptance (AC IDs), and status (PASS/FAIL/SKIP). Each mapped lane
must emit this same tests array in its JSON log alongside checks/skipped/failures.
This checks recorded declarations and integrity, not writer authenticity or the
semantic adequacy of test assertions. Aggregate lanes never verify an AC.
"""
import argparse
import json
from pathlib import Path
import sys

from .contract import contract_id, digest, validate_contract
from .evidence import validate_evidence
from .schema import check, validate

_ID = {'type': 'string', 'pattern': '[A-Za-z][A-Za-z0-9_.-]*'}
_TEST = {'type': 'object', 'properties': {
    'id': _ID, 'lane': _ID, 'acceptance': {'type': 'array', 'items': _ID},
    'status': {'type': 'string', 'enum': ['PASS', 'FAIL', 'SKIP']}},
    'required': ['id', 'lane', 'acceptance', 'status'], 'additionalProperties': False}
_MANIFEST = {'type': 'object', 'properties': {
    **{key: {'type': 'string', 'minLength': 1} for key in
       ('contract_id', 'policy_id', 'snapshot_id', 'run_id', 'evidence_id')},
    'tests': {'type': 'array', 'items': _TEST, 'minItems': 1}},
    'required': ['contract_id', 'policy_id', 'snapshot_id', 'run_id', 'evidence_id', 'tests'],
    'additionalProperties': False}


def _validate_links(contract):
    """Reject duplicate task references (the existing schema permits arrays)."""
    for task in contract['plan']['tasks']:
        if len(task['requirements']) != len(set(task['requirements'])):
            raise ValueError(task['id'] + ': duplicate requirement mapping')


def _mapped_tests(contract, policy, root, evidence, manifest):
    if root is None or evidence is None:
        raise ValueError('Test mappings require root and actual evidence')
    errors = validate(manifest, _MANIFEST)
    if errors:
        raise ValueError('; '.join(errors))
    for key in ('contract_id', 'policy_id', 'snapshot_id', 'run_id'):
        if manifest[key] != evidence[key]:
            raise ValueError('Test manifest binding mismatch: ' + key)
    if manifest['evidence_id'] != digest(evidence):
        raise ValueError('Test manifest evidence binding mismatch')
    acceptance = {ac['id']: ac for ac in contract['plan']['acceptance']}
    lanes = {lane['id']: lane for lane in evidence['lanes']}
    configured = {lane['id']: lane for lane in policy['lanes']}
    seen = set(); grouped = {}; mapped = {}
    for test in manifest['tests']:
        if test['id'] in seen:
            raise ValueError('Duplicate test ID: ' + test['id'])
        seen.add(test['id'])
        if test['lane'] not in lanes:
            raise ValueError('Unknown test lane: ' + test['lane'])
        if len(test['acceptance']) != len(set(test['acceptance'])):
            raise ValueError('Duplicate acceptance mapping')
        for aid in test['acceptance']:
            if aid not in acceptance or acceptance[aid]['lane'] != test['lane']:
                raise ValueError('Unknown/mismatched acceptance mapping: ' + aid)
            mapped.setdefault(aid, []).append(test)
        grouped.setdefault(test['lane'], []).append(test)
    for lid, tests in grouped.items():
        lane = lanes[lid]
        if configured[lid]['parser'] != 'json':
            raise ValueError('Per-test mapping requires JSON lane log')
        try:
            record = json.loads(Path(lane['log']).read_text())
        except (OSError, ValueError) as exc:
            raise ValueError('Invalid per-test lane log') from exc
        if not isinstance(record, dict) or record.get('tests') != tests:
            raise ValueError('Test mapping differs from recorded lane tests')
        counts = {'checks': len(tests), 'skipped': sum(t['status'] == 'SKIP' for t in tests),
                  'failures': sum(t['status'] == 'FAIL' for t in tests)}
        if any(type(record.get(k)) is not int or record[k] != v or lane[k] != v for k, v in counts.items()):
            raise ValueError('Per-test counts differ from lane counts')
    return mapped


def behavior_changes(baseline, current):
    """Expose both ends of deleted and rebound links without judging equivalence."""
    def inventory(contract):
        tasks = {task['id']: task for task in contract['plan']['tasks']}
        criteria = {}
        examples = {}
        for ac in contract['plan']['acceptance']:
            owners = sorted(k for k, t in tasks.items() if ac['id'] in t.get('acceptance', []))
            criteria[ac['id']] = dict(ac, tasks=owners)
        for req in contract['requirements']:
            for ex in req.get('clarification', {}).get('examples', []):
                links = sorted(k for k, ac in criteria.items() if ac['requirement'] == req['id']
                               and ex['id'] in ac.get('examples', []))
                examples[req['id'] + '/' + ex['id']] = dict(ex, acceptance=links)
        return dict(tasks=tasks, acceptance=criteria, examples=examples)

    old, new = inventory(baseline), inventory(current)
    return {kind: {key: {'before': old[kind].get(key), 'after': new[kind].get(key)}
                   for key in sorted(old[kind].keys() | new[kind].keys())
                   if old[kind].get(key) != new[kind].get(key)}
            for kind in old}


def build_report(baseline, current, policy, *, root=None, evidence=None, test_manifest=None):
    """Compare contracts; invalid/stale evidence is an error, never a partial PASS.

    root and evidence are optional together. Supplying them uses the existing
    receipt/latest-attempt/log/source/environment validation. Test mappings also
    require both. Approval strings are deliberately not authenticated here.
    """
    errors = check(baseline, 'contract') + validate_contract(current, policy, approved=False)
    if errors:
        raise ValueError('; '.join(errors))
    # Validate baseline semantics with its own historical lanes: removal or policy
    # changes need not make a valid historical contract unreportable.
    historical_policy = dict(policy, lanes=[dict(policy['lanes'][0], id=lid) for lid in sorted(
        {ac['lane'] for ac in baseline['plan']['acceptance']} |
        {rule['lane'] for rule in baseline['plan']['architecture']})])
    errors = validate_contract(baseline, historical_policy, approved=False)
    if errors:
        raise ValueError('; '.join(errors))
    _validate_links(baseline); _validate_links(current)
    if evidence is not None:
        if root is None:
            raise ValueError('Evidence validation requires source root')
        errors = validate_evidence(root, current, policy, evidence)
        if errors:
            raise ValueError('; '.join(errors))
    mapped = _mapped_tests(current, policy, root, evidence, test_manifest) if test_manifest is not None else {}
    before = {req['id']: req for req in baseline['requirements']}
    after = {req['id']: req for req in current['requirements']}
    rows = []
    for rid in sorted(after):
        criteria = []
        for ac in current['plan']['acceptance']:
            if ac['requirement'] != rid:
                continue
            tests = mapped.get(ac['id'], [])
            coverage = 'UNVERIFIED'
            if tests:
                coverage = 'TEST_PASS' if all(t['status'] == 'PASS' for t in tests) else 'TEST_FAIL_OR_SKIP'
            criteria.append({'id': ac['id'], 'lane': ac['lane'], 'coverage': coverage,
                             'tests': [dict(t) for t in tests]})
            if 'examples' in ac:
                criteria[-1]['examples'] = list(ac['examples'])
            owners = [task['id'] for task in current['plan']['tasks'] if ac['id'] in task.get('acceptance', [])]
            if owners:
                criteria[-1]['tasks'] = owners
        rows.append({'id': rid, 'tasks': [t['id'] for t in current['plan']['tasks'] if rid in t['requirements']],
                     'acceptance': criteria})
    return {'version': 1, 'scope': 'declared-test-mapping', 'approval_verified': False,
            'semantic_correctness_verified': False, 'contract_id': contract_id(current),
            'changes': behavior_changes(baseline, current),
            'delta': {'added': sorted(after.keys() - before.keys()),
                      'modified': sorted(rid for rid in before.keys() & after.keys() if before[rid] != after[rid]),
                      'removed': sorted(before.keys() - after.keys())},
            'evidence_validated': evidence is not None, 'requirements': rows}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ('baseline', 'current', 'policy'):
        parser.add_argument('--' + name, required=True, help='JSON file: ' + name)
    parser.add_argument('--root', help='Source root for actual receipt/source validation')
    parser.add_argument('--evidence', help='Existing evidence JSON file; requires --root')
    parser.add_argument('--test-manifest', help='Bound per-test JSON manifest; requires evidence and root')
    args = parser.parse_args(argv)
    try:
        def read(path):
            return json.loads(Path(path).read_text()) if path else None
        report = build_report(read(args.baseline), read(args.current), read(args.policy),
                              root=args.root, evidence=read(args.evidence), test_manifest=read(args.test_manifest))
        print(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print('traceability: ' + str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
