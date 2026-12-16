#!/usr/bin/env python3
"""CI gate for the real A/B lane: mean score of codex-mcc must not regress
below codex-baseline. With --strict-delta the gap must also be >= --delta.
Prints a per-task table for the job summary."""
import json
import sys

data = json.load(open(sys.argv[1]))
strict = '--strict-delta' in sys.argv
delta = 0.0
if '--delta' in sys.argv:
    delta = float(sys.argv[sys.argv.index('--delta') + 1])
scores = {}
latency = {}
for row in data['results']['results']:
    variant = str((row.get('metadata') or {}).get('variant'))
    task = str((row.get('metadata') or {}).get('task'))
    scores.setdefault(variant, {})[task] = row['score']
    latency.setdefault(variant, []).append(row.get('latencyMs') or 0)
tasks = sorted({t for v in scores.values() for t in v})
print('task | ' + ' | '.join(sorted(scores)))
for t in tasks:
    print(t + ' | ' + ' | '.join(str(scores[v].get(t, '-')) for v in sorted(scores)))
means = {v: sum(s.values()) / len(s) for v, s in scores.items()}
base, mcc = means.get('baseline', 0.0), means.get('mcc', 0.0)
print(f'mean baseline={base:.3f} mcc={mcc:.3f} latency_ms baseline={sum(latency.get("baseline",[0]))//max(len(latency.get("baseline",[1])),1)} mcc={sum(latency.get("mcc",[0]))//max(len(latency.get("mcc",[1])),1)}')
ok = mcc >= base and (not strict or mcc - base >= delta)
sys.exit(0 if ok else 1)
