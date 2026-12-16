#!/usr/bin/env python3
"""CI gate for the offline mock lane: mock-good must pass every task and
mock-bad must fail every task. Proves the eval plumbing (provider, fixtures,
grader, thresholds) end to end without any model call."""
import json
import sys

path = sys.argv[1]
data = json.load(open(path))
good = bad = 0
good_total = bad_total = 0
for row in data['results']['results']:
    variant = str((row.get('metadata') or {}).get('variant'))
    if variant == 'mock-good':
        good += bool(row['success'])
        good_total += 1
    elif variant == 'mock-bad':
        bad += bool(row['success'])
        bad_total += 1
ok = good_total > 0 and bad_total > 0 and good == good_total and bad == 0
print(f'mock-good {good}/{good_total} pass, mock-bad {bad}/{bad_total} pass (want all/none)')
sys.exit(0 if ok else 1)
