#!/usr/bin/env python3
"""Offline smoke test of the evaluation harness, not of a model."""
import sys

from results import matrix

groups = matrix(sys.argv[1], ('mock-good', 'mock-bad'))
for variant, tasks in groups.items():
    for task, trials in tasks.items():
        for index, row in trials.items():
            if row['success'] != (variant == 'mock-good'):
                raise SystemExit(f'Unexpected verdict for {variant}/{task} trial {index}')
print('All paired mock fixtures separated correctly.')
