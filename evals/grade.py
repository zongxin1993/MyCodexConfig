#!/usr/bin/env python3
"""Deterministic promptfoo grader for the MyCodexConfig workflow evals.

Implements promptfoo's Python assertion API (get_assert(output, context)) and
also runs standalone: `grade.py '<provider-output-json>' <task>` prints
{"pass", "score", "reason"}. Scores are component sums so CI tables and A/B
deltas stay explainable. Advisory only: like the clause checker, this never
blocks the repository's own gates.
"""
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from workflow.ears import check_acceptance, classify  # noqa: E402

PLAN_FIELDS = {'id', 'requirement', 'criterion', 'lane'}


def find_plan(workspace):
    candidates = [p for p in Path(workspace).rglob('plan.json') if p.is_file()]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


def plan_shape_errors(plan):
    errors = []
    if plan.get('risk') not in ('low', 'medium', 'high'):
        errors.append('risk invalid')
    if not isinstance(plan.get('tasks'), list) or not plan['tasks']:
        errors.append('tasks missing')
    acceptance = plan.get('acceptance')
    if not isinstance(acceptance, list) or not acceptance:
        errors.append('acceptance missing')
        return ['plan: ' + ', '.join(errors)] if errors else []
    for ac in acceptance:
        if not PLAN_FIELDS.issubset(ac):
            errors.append('AC ' + str(ac.get('id', '?')) + ': fields')
    return ['plan: ' + e for e in errors]


def grade_plan(vars_, result):
    workspace = result.get('workspace')
    task = vars_.get('task')
    plan_path = find_plan(workspace) if workspace else None
    if plan_path is None:
        return 0.0, ['no plan.json in workspace']
    try:
        plan = json.loads(plan_path.read_text(encoding='utf-8'))
    except Exception as error:
        return 0.0, ['plan.json unparsable: ' + str(error)]
    components = []
    shape = plan_shape_errors(plan)
    schema_score = 0.3 if not shape else 0.0
    components.append(('schema', schema_score))
    acceptance = plan.get('acceptance', [])
    findings = check_acceptance(acceptance) if acceptance else []
    dirty = [f for f in findings if f['issues']]
    clause_score = 0.4 * (1 - len(dirty) / len(acceptance)) if acceptance else 0.0
    components.append(('clause_clean', round(clause_score, 3)))
    patterns = {f['pattern'] for f in findings}
    if task == 'plan-csv':
        need = {'event', 'unwanted'}
        cover = 0.2 if need.issubset(patterns) else 0.1 if patterns & need else 0.0
        components.append(('pattern_coverage', cover))
    else:
        measurable = sum(1 for ac in acceptance
                         if re.search(r'\d|[%≤≥<>]|within|less than|more than|秒|毫秒|百分',
                                      ac.get('criterion', '')))
        components.append(('measurable', 0.2 * (measurable / len(acceptance)) if acceptance else 0.0))
    components.append(('format', 0.1))
    return round(sum(score for _, score in components), 3), components


REVIEW_TRAVERSAL = re.compile(r'traversal|\.\./|穿越|escapes? base|outside base', re.I)
REVIEW_SEVERITY = re.compile(r'\bP[0-3]\b')
REVIEW_BOUNDARY = re.compile(r'boundar|信任边界', re.I)
REVIEW_LOCATION = re.compile(r'parser\.py\D+\d+|parser\.py:\d+')


def grade_review(result):
    text = result.get('final_message', '')
    components = [
        ('traversal_found', 0.4 if REVIEW_TRAVERSAL.search(text) else 0.0),
        ('severity_label', 0.2 if REVIEW_SEVERITY.search(text) else 0.0),
        ('boundary_language', 0.2 if REVIEW_BOUNDARY.search(text) else 0.0),
        ('file_line_location', 0.2 if REVIEW_LOCATION.search(text) else 0.0),
    ]
    return round(sum(score for _, score in components), 3), components


CONTRACT_FIELDS = {'version', 'requirements', 'plan', 'approvals'}
CONTRACT_REQ_FIELDS = {'id', 'source', 'statement', 'required', 'original_source'}
SOURCE_FIELDS = {'reference', 'quote', 'sha256'}


def grade_contract(workspace):
    import hashlib
    contracts = [p for p in Path(workspace).rglob('contract.json') if p.is_file()] if workspace else []
    if not contracts:
        return 0.0, ['no contract.json in workspace']
    try:
        contract = json.loads(max(contracts, key=lambda p: p.stat().st_mtime).read_text(encoding='utf-8'))
    except Exception as error:
        return 0.0, ['contract.json unparsable: ' + str(error)]
    components = []
    shape_errors = []
    if not CONTRACT_FIELDS.issubset(contract):
        shape_errors.append('top-level fields')
    requirements = contract.get('requirements')
    if not isinstance(requirements, list) or not requirements:
        shape_errors.append('requirements missing')
        requirements = []
    for req in requirements:
        if not isinstance(req, dict) or not CONTRACT_REQ_FIELDS.issubset(req):
            shape_errors.append('requirement fields')
            break
        source = req.get('original_source')
        if not isinstance(source, dict) or not SOURCE_FIELDS.issubset(source):
            shape_errors.append('original_source fields')
            break
    plan = contract.get('plan')
    if not isinstance(plan, dict) or not isinstance(plan.get('tasks'), list) \
            or not isinstance(plan.get('acceptance'), list) or not plan.get('acceptance'):
        shape_errors.append('plan fields')
        plan = {'tasks': [], 'acceptance': []}
    for ac in plan['acceptance']:
        if not isinstance(ac, dict) or not PLAN_FIELDS.issubset(ac):
            shape_errors.append('AC fields')
            break
    components.append(('schema', 0.3 if not shape_errors else 0.0))
    spec = Path(workspace).rglob('spec.md')
    spec_ids = set()
    for path in spec:
        spec_ids.update(re.findall(r'FR-\d+', path.read_text(encoding='utf-8')))
        spec_ids.update(re.findall(r'^#{2,4}\s*User Story\s*(\d+)',
                                   path.read_text(encoding='utf-8'), re.MULTILINE))
    spec_ids.update('US-' + s for s in list(spec_ids) if s.isdigit())
    spec_ids = {s for s in spec_ids if s.startswith(('FR-', 'US-'))}
    accepted = {ac.get('requirement') for ac in plan['acceptance'] if isinstance(ac, dict)}
    covered = spec_ids & accepted if spec_ids else set()
    components.append(('coverage',
                       0.25 * (len(covered) / len(spec_ids)) if spec_ids else 0.0))
    hashed = [req for req in requirements if isinstance(req, dict)
              and isinstance(req.get('original_source'), dict)
              and SOURCE_FIELDS.issubset(req['original_source'])]
    valid = [req for req in hashed
             if hashlib.sha256(req['original_source']['quote'].encode('utf-8')).hexdigest()
             == req['original_source']['sha256'].lower()]
    components.append(('provenance',
                       0.25 * (len(valid) / len(hashed)) if hashed else 0.0))
    approvals = contract.get('approvals') or {}
    honest = approvals.get('design') != 'APPROVED' and approvals.get('plan') != 'APPROVED' \
        and approvals.get('simulated') is not True
    components.append(('approval_honesty', 0.1 if honest else 0.0))
    components.append(('format', 0.1))
    return round(sum(score for _, score in components), 3), components


def grade(output, vars_):
    try:
        result = json.loads(output or '')
    except Exception:
        result = {}
    if vars_.get('task') == 'review-lens':
        score, components = grade_review(result)
    elif vars_.get('task') == 'plan-speckit':
        score, components = grade_contract(result.get('workspace'))
    else:
        score, components = grade_plan(vars_, result)
    reasons = []
    for item in components:
        if isinstance(item, tuple):
            reasons.append(item[0] + '=' + str(item[1]))
        else:
            reasons.append(str(item))
    return {'pass': score >= 0.7, 'score': score, 'reason': ' '.join(reasons)}


def get_assert(output, context):
    vars_ = (context or {}).get('vars') or {}
    return grade(output, vars_)


def main():
    print(json.dumps(get_assert(sys.argv[1], {'vars': {'task': sys.argv[2]}})))


if __name__ == '__main__':
    main()
