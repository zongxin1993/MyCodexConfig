#!/usr/bin/env python3
"""Run real Cargo gates; retain original private logs and source-bound receipt."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from workflow.rust_evidence import _read, _run

COMMANDS = [
    ['cargo', 'fmt', '--all', '--', '--check'],
    ['cargo', 'build', '--workspace', '--all-targets', '--locked', '--offline'],
    ['cargo', 'clippy', '--workspace', '--all-targets', '--locked', '--offline', '--', '-D', 'warnings'],
    ['cargo', 'test', '--workspace', '--locked', '--offline'],
    ['cargo', 'test', '--workspace', '--doc', '--locked', '--offline'],
    ['cargo', 'test', '--workspace', '--release', '--locked', '--offline'],
]


def source_hashes(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob('*')) if p.is_file()
            and not any(part in ('.git', 'target') for part in p.relative_to(root).parts)}


def check(root, evidence):
    root = root.resolve(strict=True); evidence = evidence.resolve()
    if evidence == root or root in evidence.parents:
        raise ValueError('Evidence must be outside the source tree')
    evidence.mkdir(parents=True, mode=0o700, exist_ok=False)
    deadline = time.monotonic() + 105
    before = source_hashes(root)
    env = os.environ.copy()
    env['CARGO_TARGET_DIR'] = str(evidence / 'target')
    versions = {}
    for index, args in enumerate((['rustc', '-Vv'], ['cargo', '-V'], ['cargo', 'clippy', '-V'])):
        row = run_logged(args, root, env, evidence, f'version-{index}', deadline)
        versions[' '.join(args)] = row['stdout'].strip() if row['exit_code'] == 0 else None
    checks = []
    for index, args in enumerate(COMMANDS):
        observed = run_logged(args, root, env, evidence, f'{index:02d}-{args[1]}', deadline)
        log = evidence / f'{index:02d}-{args[1]}.log'
        log.write_text(observed['stdout'] + observed['stderr']); log.chmod(0o600)
        row = {'command': args, 'cwd': str(root), 'exit_code': observed['exit_code'], 'log': log.name,
               'timed_out': observed['timed_out'], 'duration': observed['duration']}
        if args[:2] == ['cargo', 'test']:
            summaries = re.findall(r'test result: ok\. (\d+) passed; (\d+) failed; (\d+) ignored;',
                                   observed['stdout'])
            row['test_count'] = sum(int(s[0]) for s in summaries)
            row['valid_tests'] = bool(summaries and row['test_count'] > 0
                and all(int(s[1]) == 0 and int(s[2]) == 0 for s in summaries))
        checks.append(row)
    after = source_hashes(root)
    passed = bool(before == after and all(versions.values())
                  and all(c['exit_code'] == 0 and c.get('valid_tests', True) for c in checks))
    receipt = {'status': 'PASS' if passed else 'BLOCKED', 'toolchain': versions,
               'source_hashes': after, 'source_unchanged': before == after, 'checks': checks}
    p = evidence / 'checks.json'; p.write_text(json.dumps(receipt, indent=2)); p.chmod(0o600)
    return receipt


def run_logged(argv, cwd, env, evidence, name, deadline):
    record = _run(argv, cwd, evidence / (name + '.stdout'), evidence / (name + '.stderr'),
                  deadline, env, name)
    return {**record, 'stdout': _read(record, 'stdout'), 'stderr': _read(record, 'stderr')}


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', required=True, type=Path); p.add_argument('--evidence', required=True, type=Path)
    args = p.parse_args(); result = check(args.root, args.evidence)
    print(json.dumps(result, indent=2)); raise SystemExit(0 if result['status'] == 'PASS' else 1)
