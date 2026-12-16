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


def grade(output, vars_):
    try:
        result = json.loads(output or '')
    except Exception:
        result = {}
    if vars_.get('task') == 'review-lens':
        score, components = grade_review(result)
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
