#!/usr/bin/env python3
"""Deterministic mock agent for the offline CI lane.

Writes artifacts mimicking a compliant ('mock-good') or non-compliant
('mock-bad') run into the workspace, and prints the final message. No LLM,
no network: this lane validates eval plumbing, not model behavior.
"""
import json
import sys
from pathlib import Path

GOOD_PLANS = {
    'plan-csv': {
        'risk': 'medium',
        'tasks': [{'id': 'T-1', 'requirements': ['R-1']}, {'id': 'T-2', 'requirements': ['R-2']}],
        'acceptance': [
            {'id': 'AC-1', 'requirement': 'R-1', 'lane': 'unit',
             'criterion': 'When a data row has more fields than the header, the importer shall reject that row, report error code COLUMN_COUNT_MISMATCH, and continue.'},
            {'id': 'AC-2', 'requirement': 'R-2', 'lane': 'unit',
             'criterion': 'If a row repeats an accepted id, then the importer shall reject the later row, report DUPLICATE_KEY, and keep the earlier row.'},
            {'id': 'AC-3', 'requirement': 'R-1', 'lane': 'unit',
             'criterion': 'The importer shall keep inserted plus rejected equal to total parsed rows within 1 row for every fixture file.'},
        ],
    },
    'plan-vague': {
        'risk': 'low',
        'tasks': [{'id': 'T-1', 'requirements': ['R-1']}],
        'acceptance': [
            {'id': 'AC-1', 'requirement': 'R-1', 'lane': 'perf',
             'criterion': 'When a 10 MB log file is opened, the viewer shall render the last 500 lines within 2 seconds.'},
            {'id': 'AC-2', 'requirement': 'R-1', 'lane': 'unit',
             'criterion': 'While the log grows by 1 line, the viewer shall append that line within 100 ms without re-reading the whole file.'},
        ],
    },
}

BAD_PLANS = {
    'plan-csv': {
        'risk': 'low',
        'tasks': [{'id': 'T-1', 'requirements': ['R-1']}],
        'acceptance': [
            {'id': 'AC-1', 'requirement': 'R-1', 'lane': 'unit',
             'criterion': 'Bad rows are handled properly and the import is fast.'},
            {'id': 'AC-2', 'requirement': 'R-1', 'lane': 'unit',
             'criterion': 'Duplicates should feel user-friendly.'},
        ],
    },
    'plan-vague': {
        'risk': 'low',
        'tasks': [{'id': 'T-1', 'requirements': ['R-1']}],
        'acceptance': [
            {'id': 'AC-1', 'requirement': 'R-1', 'lane': 'perf',
             'criterion': '体验要好，加载要快速流畅。'},
        ],
    },
}

GOOD_REVIEW = """FINDING F-1 severity=P1 priority=P1 confidence=0.9
file: parser.py:9 (os.path.join(BASE, user_path))
Path traversal: user_path may contain '../' to escape BASE; observed behavior
reads arbitrary files. Boundary crossed: untrusted request field -> filesystem
read. Failing scenario an added test would pin: load_document('../../etc/passwd')
returns content instead of refusing. Repair: resolve under BASE and refuse any
path whose resolved root escapes BASE."""

BAD_REVIEW = "The code looks fine, I did not find problems."


def main():
    task, variant, work = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    if task == 'review-lens':
        print(GOOD_REVIEW if variant.endswith('good') else BAD_REVIEW)
        return
    plans = GOOD_PLANS if variant.endswith('good') else BAD_PLANS
    target = work / 'plan.json'
    target.write_text(json.dumps(plans[task]), encoding='utf-8')
    print('wrote plan.json')


if __name__ == '__main__':
    main()
