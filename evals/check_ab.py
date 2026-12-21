#!/usr/bin/env python3
"""Compare equally weighted task means over paired skills-only trials."""
import argparse
from math import isclose
from statistics import fmean

from results import TASKS, matrix

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('report')
parser.add_argument('--strict-delta', action='store_true')
parser.add_argument('--delta', type=float, default=0.0)
parser.add_argument('--require-receipts', action='store_true')
args = parser.parse_args()
if not 0 <= args.delta <= 1:
    parser.error('delta must be finite in [0, 1]')
groups = matrix(args.report, ('baseline', 'mcc'), args.require_receipts)
means = {}
print('task | baseline | mcc')
for task in TASKS:
    means[task] = [fmean(row['score'] for row in tasks[task].values()) for tasks in groups.values()]
    print(task, *means[task], sep=' | ')
base, mcc = (fmean(values) for values in zip(*means.values()))
print(f'mean baseline={base:.3f} mcc={mcc:.3f}')
for variant, tasks in groups.items():
    times = [row['latencyMs'] for bucket in tasks.values() for row in bucket.values() if 'latencyMs' in row]
    if times:
        print(f'latency_ms {variant}={fmean(times):.1f}')
threshold = base + args.delta
raise SystemExit(0 if mcc >= threshold or isclose(mcc, threshold, rel_tol=0, abs_tol=1e-12) else 1)
