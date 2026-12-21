"""Validate the complete Promptfoo export before comparing fixtures or variants."""
import json
import math
from pathlib import Path

TASKS = ('plan-csv', 'plan-vague', 'plan-speckit', 'review-lens')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def rejected_by_fixture(grading):
    # Both configurations have one Python assertion. Promptfoo propagates its
    # failure reason to the aggregate. A component cannot excuse a runner error.
    return (isinstance(grading, dict) and grading.get('pass') is False
            and str(grading.get('reason', '')).startswith('fixture rejected:'))


def verify_sessions(rows):
    sessions, inventories, settings = set(), {}, set()
    for row in rows:
        meta = row['metadata']
        session, variant, skills = meta['session'], meta['variant'], meta['skills']
        require(isinstance(session, str) and session and session not in sessions, 'missing or reused session')
        sessions.add(session)
        require(isinstance(skills, dict) and bool(skills) == (variant == 'mcc')
                and inventories.setdefault(variant, skills) == skills, 'inconsistent skill installation')
        config = (meta['model'], meta['version'], meta['profile'])
        require(all(isinstance(v, str) and v for v in config), 'missing execution settings')
        settings.add(config)
    require(len(settings) == 1, 'mixed model, CLI or permissions')


def matrix(path, variants, require_receipts=False):
    try:
        rows = json.loads(Path(path).read_text(encoding='utf8'))['results']['results']
        require(isinstance(rows, list) and rows, 'missing evaluation rows')
        grouped = {v: {task: {} for task in TASKS} for v in variants}
        explicit = set()
        for row in rows:
            meta = row['metadata']
            variant, task = meta['variant'], meta['task']
            require(variant in grouped and task in TASKS, 'unexpected variant/task')
            score = row['score']
            require(type(score) in (int, float) and 0 <= score <= 1, 'invalid score')
            elapsed = row.get('latencyMs', 0)
            require(type(elapsed) in (int, float) and math.isfinite(elapsed) and elapsed >= 0,
                    'invalid latency')
            success = row['success']
            reason = row.get('failureReason', 0 if success else 1)
            require(type(success) is bool and type(reason) is int and reason == (0 if success else 1)
                    and not (row.get('response') or {}).get('error'), 'invalid execution')
            grading = row.get('gradingResult')
            if not success:
                require(score == 0 and rejected_by_fixture(grading)
                        and (not row.get('error') or row['error'] == grading.get('reason')),
                        'expected a negative fixture assertion, not an execution error')
            else:
                require(not row.get('error') and (grading is None or grading.get('pass') is True),
                        'runner error or contradictory grading result')
            explicit.add('repeatIndex' in row)
            trial = row.get('repeatIndex', 0)
            bucket = grouped[variant][task]
            require(type(trial) is int and trial >= 0 and trial not in bucket,
                    'invalid or duplicate repeatIndex')
            bucket[trial] = row

        trials = set(grouped[variants[0]][TASKS[0]])
        require(len(explicit) == 1 and trials and trials == set(range(len(trials))),
                'missing or mixed trial identities')
        for variant, tasks in grouped.items():
            for task, bucket in tasks.items():
                require(bucket.keys() == trials, f'missing or unpaired results for {variant}/{task}')
        if require_receipts or any('session' in row['metadata'] for row in rows):
            verify_sessions(rows)
        return grouped
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise SystemExit(f'Invalid evaluation: {exc}') from exc
