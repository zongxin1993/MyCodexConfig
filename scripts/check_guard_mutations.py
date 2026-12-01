#!/usr/bin/env python3
"""Two bounded guard fault probes in disposable copies, never source edits."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
MUTATIONS = (
    ('plan-approval-invalidation', 'test_guard.GuardTests.test_plan_approval_requires_exact_hash_and_direct_prompt',
     '            if value != old:', '            if False:  # fault probe: retain stale approval'),
    ('final-test-prerequisite', 'test_mutation_probe.GuardPrerequisiteTests.test_incomplete_test_evidence_cannot_accept',
     "            reasons.append('run approved checks on current source using guard check')",
     '            pass  # fault probe: omit completed-check prerequisite'),
)
RUNNER = '''import json, sys, unittest
sys.path.insert(0, 'tests')
suite = unittest.defaultTestLoader.loadTestsFromName(sys.argv[1])
r = unittest.TextTestRunner(stream=sys.stderr, verbosity=2).run(suite)
print(json.dumps(dict(checks=r.testsRun, failures=len(r.failures), errors=len(r.errors), skipped=len(r.skipped))))
sys.exit(0 if r.wasSuccessful() else 1)
'''


def classify(report):
    if report['checks'] != 1 or report['errors'] or report['skipped']:
        return 'error'
    return 'killed' if report['failures'] else 'survived'


def run_target(copy, target):
    try:
        result = subprocess.run([sys.executable, '-B', '-c', RUNNER, target], cwd=copy,
                                capture_output=True, text=True, timeout=30)
        report = json.loads(result.stdout)
        expected_exit = 1 if report['failures'] or report['errors'] else 0
        if result.returncode != expected_exit:
            raise ValueError('unexpected test process exit')
        return {**report, 'outcome': classify(report), 'log': result.stderr}
    except (subprocess.TimeoutExpired, ValueError, KeyError) as exc:
        return {'checks': 0, 'failures': 0, 'errors': 1, 'skipped': 0,
                'outcome': 'error', 'log': str(exc)}


def main():
    probes = []
    with tempfile.TemporaryDirectory(prefix='guard-mutations-') as directory:
        for name, target, old, new in MUTATIONS:
            copy = Path(directory) / name
            copy.mkdir()
            # Explicit allowlist avoids .git, environments, logs and user projects.
            for folder in ('workflow', 'skills/codex-workflow'):
                shutil.copytree(ROOT / folder, copy / folder,
                                ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            (copy / 'tests').mkdir()
            for filename in ('test_guard.py', 'test_mutation_probe.py'):
                shutil.copyfile(ROOT / 'tests' / filename, copy / 'tests' / filename)
            baseline = run_target(copy, target)
            probe = {'name': name, 'baseline': baseline}
            guard = copy / 'workflow/guard.py'
            source = guard.read_text()
            if baseline['outcome'] != 'survived':
                probe['outcome'] = 'baseline-failed'
            elif source.count(old) != 1:
                probe['outcome'] = 'mutation-marker-error'
            else:
                guard.write_text(source.replace(old, new, 1))
                probe['mutant'] = run_target(copy, target)
                probe['outcome'] = probe['mutant']['outcome']
            probes.append(probe)
    failures = sum(probe['outcome'] != 'killed' for probe in probes)
    print(json.dumps({'checks': len(probes), 'skipped': 0, 'failures': failures,
                      'probes': probes}, indent=2))
    return int(bool(failures))


if __name__ == '__main__':
    raise SystemExit(main())
