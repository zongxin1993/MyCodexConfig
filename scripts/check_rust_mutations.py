#!/usr/bin/env python3
"""Native Rust behavior probes in disposable copies; compiler errors are not kills."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from check_rust_fixture import source_hashes

MUTATIONS = (
    ('zero-precedence', 'if requested == 0 {', 'if requested == 0 && available != 0 {'),
    ('exact-depletion', '.checked_sub(requested)', '.checked_sub(requested).filter(|remaining| *remaining != 0)'),
)


def classify(compile_exit, test_exit, stdout, stderr):
    if compile_exit != 0: return 'compile-error'
    if test_exit == 0: return 'survived'
    if (test_exit == 101 and 'running 2 tests' in stdout and 'test result: FAILED.' in stdout
            and '0 ignored' in stdout and 'assertion' in (stdout + stderr)):
        return 'killed'
    return 'error'


def check(root, evidence):
    root = Path(root).resolve(strict=True); evidence = Path(evidence).resolve()
    if evidence == root or root in evidence.parents: raise ValueError('Evidence must be outside source')
    for p in (root, *root.rglob('*')):
        if p.is_symlink(): raise ValueError('Symlink fixture source refused')
    evidence.mkdir(parents=True, mode=0o700, exist_ok=False)
    before = source_hashes(root); records = []
    with tempfile.TemporaryDirectory(prefix='rust-probes-') as directory:
        copy = Path(directory) / 'source'
        shutil.copytree(root, copy, ignore=shutil.ignore_patterns('target', '.git'))
        source = copy / 'src/lib.rs'; original = source.read_text()
        env = os.environ.copy(); env['CARGO_TARGET_DIR'] = str(evidence / 'target')
        def run(label, extra=()):
            argv = ['cargo', 'test', '--locked', '--offline', '--test', 'properties', *extra]
            try:
                r = subprocess.run(argv, cwd=copy, env=env, capture_output=True, text=True, timeout=180)
                code, stdout, stderr = r.returncode, r.stdout, r.stderr
            except (OSError, subprocess.TimeoutExpired) as exc:
                code, stdout, stderr = None, '', str(exc)
            log = evidence / (label + '.log'); log.write_text(stdout + stderr); log.chmod(0o600)
            return {'command': argv, 'exit_code': code, 'stdout': stdout, 'stderr': stderr, 'log': log.name}
        baseline = run('baseline')
        valid_baseline = (baseline['exit_code'] == 0 and 'running 2 tests' in baseline['stdout']
                          and '2 passed; 0 failed; 0 ignored' in baseline['stdout'])
        for name, old, new in MUTATIONS:
            record = {'name': name, 'outcome': 'baseline-failed'}
            if valid_baseline and original.count(old) == 1:
                source.write_text(original.replace(old, new, 1))
                compiled = run(name + '-compile', ('--no-run',))
                tested = run(name + '-test') if compiled['exit_code'] == 0 else {'exit_code': None, 'stdout': '', 'stderr': ''}
                record.update(compile=compiled, test=tested,
                    outcome=classify(compiled['exit_code'], tested['exit_code'], tested['stdout'], tested['stderr']))
            elif valid_baseline:
                record['outcome'] = 'mutation-marker-error'
            records.append(record)
    unchanged = before == source_hashes(root)
    failures = sum(r['outcome'] != 'killed' for r in records) + int(not unchanged)
    report = {'status': 'PASS' if not failures else 'BLOCKED', 'checks': len(records),
        'failures': failures, 'skipped': 0, 'baseline': baseline, 'source_unchanged': unchanged,
        'source_hashes': before, 'probes': records}
    path = evidence / 'checks.json'; path.write_text(json.dumps(report, indent=2)); path.chmod(0o600)
    return report


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, required=True); p.add_argument('--evidence', type=Path, required=True)
    a = p.parse_args()
    try:
        result = check(a.root, a.evidence)
    except (OSError, ValueError) as exc:
        result = {'status': 'BLOCKED', 'reason': str(exc)}
    print(json.dumps(result, indent=2)); raise SystemExit(0 if result['status'] == 'PASS' else 1)
