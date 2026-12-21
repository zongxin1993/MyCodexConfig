#!/usr/bin/env python3
"""Bounded fault probes. Mutate only disposable copies after a passing baseline."""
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
     "    complete = test.get('status') == 'complete'",
     '    complete = True  # fault probe: omit completed-check prerequisite'),
    ('open-question', 'test_guard.GuardTests.test_grill_per_question_receipts',
     "and not info.get('open') and not info.get('waiting')", "and not info.get('waiting')"),
    ('foreign-example', 'test_mutation_probe.GuardPrerequisiteTests.test_foreign_example_does_not_become_local_when_fully_covered',
     'not scoped <= examples', 'not set(refs) <= {eid for _, eid in examples}'),
)
MODULES = {'open-question': 'grillme.py', 'foreign-example': 'contract.py'}

# Bind the exact test and its designated assertion. Never grep traceback text:
# unexecuted source lines, unrelated setup failures and logs can also mention a marker.
RUNNER = '''import json, sys, unittest
sys.path.insert(0, 'tests')
target, name = sys.argv[1:]

class Result(unittest.TextTestResult):
    matched = False
    build_error = False
    identity = None

    def startTest(self, test):
        self.identity = test.id()
        super().startTest(test)

    def addFailure(self, test, err):
        self.matched = (test.id() == target and err[0] is AssertionError
                        and str(err[1]).endswith(" : [probe:" + name + "]"))
        super().addFailure(test, err)

    def addError(self, test, err):
        self.build_error = issubclass(err[0], SyntaxError)
        super().addError(test, err)

try:
    suite = unittest.defaultTestLoader.loadTestsFromName(target)
except (SyntaxError, ImportError) as exc:
    import traceback
    traceback.print_exc()
    print(json.dumps(dict(checks=0, failures=0, errors=1, skipped=0, matched=False,
                          identity=None, build_error=isinstance(exc, SyntaxError), unexpected=0)))
    sys.exit(1)
r = unittest.TextTestRunner(stream=sys.stderr, verbosity=2, resultclass=Result).run(suite)
print(json.dumps(dict(checks=r.testsRun, failures=len(r.failures), errors=len(r.errors),
                      skipped=len(r.skipped), matched=r.matched, identity=r.identity,
                      build_error=r.build_error, unexpected=len(r.unexpectedSuccesses) + len(r.expectedFailures))))
sys.exit(0 if r.wasSuccessful() else 1)
'''


def classify(report):
    fields = ('checks', 'failures', 'errors', 'skipped')
    if any(type(report[k]) is not int or report[k] < 0 for k in fields):
        return 'invalid-result'
    if report['errors']:
        return 'build-error' if report.get('build_error') else 'test-error'
    if report['checks'] != 1:
        return 'test-count'
    if report['skipped']:
        return 'skipped'
    if report.get('unexpected') or report['failures'] > 1:
        return 'invalid-result'
    if report['failures']:
        return 'killed' if report.get('matched') is True else 'unrelated-failure'
    return 'survived'


def run_target(copy, target, name):
    result = None
    try:
        result = subprocess.run([sys.executable, '-B', '-c', RUNNER, target, name], cwd=copy,
                                capture_output=True, text=True, timeout=30)
        report = json.loads(result.stdout)
        if (not isinstance(report, dict) or type(report.get('matched')) is not bool
                or type(report.get('build_error')) is not bool or type(report.get('unexpected')) is not int
                or report['matched'] and not report['failures']
                or report['build_error'] and not report['errors']):
            raise ValueError('invalid test evidence')
        outcome = classify(report)
        expected_exit = 1 if report['failures'] or report['errors'] else 0
        if result.returncode != expected_exit:
            raise ValueError('unexpected test process exit')
        if outcome in ('survived', 'killed') and report['identity'] != target:
            raise ValueError('wrong test identity')
        return {**report, 'outcome': outcome, 'log': result.stderr, 'exit_code': result.returncode}
    except (OSError, subprocess.TimeoutExpired, ValueError, TypeError, KeyError) as exc:
        if isinstance(exc, subprocess.TimeoutExpired):
            reason = 'timeout'
        elif isinstance(exc, OSError):
            reason = 'tool-error'
        else:
            reason = 'invalid-result'
        return dict(checks=0, failures=0, errors=1, skipped=0, outcome=reason,
                    exit_code=result.returncode if result else None,
                    log=str(exc) if not result else str(exc) + '\n' + result.stderr + result.stdout)


def main():
    probes = []
    with tempfile.TemporaryDirectory(prefix='guard-mutations-') as directory:
        for name, target, old, new in MUTATIONS:
            copy = Path(directory) / name
            copy.mkdir()
            for folder in ('workflow', 'schemas', 'skills/codex-workflow'):
                shutil.copytree(ROOT / folder, copy / folder,
                                ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            (copy / 'tests').mkdir()
            for filename in ('test_guard.py', 'test_mutation_probe.py'):
                shutil.copyfile(ROOT / 'tests' / filename, copy / 'tests' / filename)
            module = copy / 'workflow' / MODULES.get(name, 'guard.py')
            source = module.read_text()
            original = (ROOT / module.relative_to(copy)).read_bytes()
            baseline = run_target(copy, target, name)
            probe = dict(name=name, target=target, baseline=baseline)
            if baseline['outcome'] != 'survived':
                probe['outcome'] = 'baseline-failed'
            elif source.count(old) != 1:
                probe['outcome'] = 'mutation-marker-error'
            else:
                module.write_text(source.replace(old, new, 1))
                probe['mutant'] = run_target(copy, target, name)
                probe['outcome'] = probe['mutant']['outcome']
            if (ROOT / module.relative_to(copy)).read_bytes() != original:
                probe['outcome'] = 'source-changed'
            probes.append(probe)
    failures = sum(probe['outcome'] != 'killed' for probe in probes)
    skipped = sum(p.get('mutant', p['baseline']).get('skipped', 0) for p in probes)
    print(json.dumps({'checks': len(probes), 'skipped': skipped, 'failures': failures,
                      'probes': probes}, indent=2))
    return int(not probes or bool(failures))


if __name__ == '__main__':
    raise SystemExit(main())
