#!/usr/bin/env python3
"""Run the C++ fixture with real CMake/CTest; retain source-bound private logs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from xml.etree import ElementTree


def source_hashes(root):
    result = {}
    for path in sorted(root.rglob('*')):
        if '.git' in path.relative_to(root).parts:
            continue
        if path.is_symlink():
            raise ValueError('Fixture source must not contain symlinks: ' + str(path))
        if path.is_file():
            result[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def ctest_report(path):
    try:
        suite = ElementTree.parse(path).getroot()
    except (OSError, ElementTree.ParseError, LookupError, ValueError):
        return 0, False
    if suite.tag != 'testsuite':
        return 0, False
    cases = suite.findall('testcase')
    count = len(cases)
    valid = (count > 0 and suite.get('tests') == str(count)
             and all(suite.get(field) == '0' for field in ('failures', 'disabled', 'skipped'))
             and suite.get('errors', '0') == '0'
             and all(case.get('status') == 'run'
                     and all(case.find(tag) is None for tag in ('failure', 'error', 'skipped'))
                     for case in cases))
    return count, valid


def check(root, evidence, compiler='g++', profiles=('Debug', 'Release'),
          sanitizers=False, probe_faults=False, timeout=180):
    if not profiles or any(p not in ('Debug', 'Release') for p in profiles):
        raise ValueError('Only Debug and Release profiles are supported')
    if compiler not in ('g++', 'clang++') and not Path(compiler).is_absolute():
        raise ValueError('Compiler must be g++, clang++, or an absolute executable path')
    if timeout <= 0:
        raise ValueError('Timeout must be positive')
    root = root.resolve(strict=True)
    evidence = evidence.resolve()
    if not root.is_dir():
        raise ValueError('Fixture root must be a directory')
    if root == evidence or root in evidence.parents:
        raise ValueError('Evidence must be outside the source tree')
    before = source_hashes(root)
    evidence.mkdir(parents=True, mode=0o700, exist_ok=False)
    checks = []
    versions = {}

    def run(argv, label, junit=None):
        error = None
        try:
            process = subprocess.run(argv, cwd=root, capture_output=True, text=True,
                                     timeout=timeout, env=os.environ.copy())
            output = process.stdout + process.stderr
            exit_code = process.returncode
        except (OSError, subprocess.TimeoutExpired) as exc:
            def decoded(value):
                return value.decode(errors='replace') if isinstance(value, bytes) else (value or '')
            output = decoded(getattr(exc, 'stdout', None)) + decoded(getattr(exc, 'stderr', None))
            error = type(exc).__name__ + ': ' + str(exc)
            output += '\n' + error + '\n'
            exit_code = None
        log = evidence / f'{len(checks):02d}-{label}.log'
        log.write_text(output)
        log.chmod(0o600)
        row = {'command': argv, 'cwd': str(root), 'exit_code': exit_code,
               'log': log.name, 'error': error}
        if junit is not None:
            count, valid = ctest_report(junit)
            row['junit'] = junit.name
            row['test_count'] = count
            row['valid_tests'] = valid and not (
                sanitizers and re.search(r'runtime error:|ERROR: AddressSanitizer', output))
        checks.append(row)
        return row, output

    tools_ready = True
    for argv, label in (([compiler, '--version'], 'compiler-version'),
                        (['cmake', '--version'], 'cmake-version'),
                        (['ctest', '--version'], 'ctest-version')):
        row, output = run(argv, label)
        versions[label] = output.strip()
        tools_ready = tools_ready and row['exit_code'] == 0 and bool(output.strip())
    if tools_ready:
        for profile in profiles:
            build = evidence / ('build-' + profile.lower())
            argv = ['cmake', '-S', str(root), '-B', str(build),
                    '-DCMAKE_BUILD_TYPE=' + profile, '-DCMAKE_CXX_COMPILER=' + compiler,
                    '-DRESERVATION_SANITIZERS=' + ('ON' if sanitizers else 'OFF')]
            row, _ = run(argv, profile.lower() + '-configure')
            if row['exit_code'] != 0:
                continue
            row, _ = run(['cmake', '--build', str(build), '--config', profile], profile.lower() + '-build')
            if row['exit_code'] != 0:
                continue
            label = profile.lower() + '-test'
            junit = evidence / f'{len(checks):02d}-{label}.xml'
            run(['ctest', '--test-dir', str(build), '-C', profile, '--output-on-failure',
                 '--no-tests=error', '--verbose', '--output-junit', str(junit)], label, junit=junit)
    source_error = None
    try:
        after = source_hashes(root)
    except (OSError, ValueError) as exc:
        after = {}
        source_error = str(exc)
    tests = [row for row in checks if 'test_count' in row]
    passed = (tools_ready and source_error is None and before == after and len(tests) == len(profiles)
              and all(row['exit_code'] == 0 for row in checks)
              and all(row['valid_tests'] for row in tests))
    result = {'status': 'PASS' if passed else 'BLOCKED', 'toolchain': versions,
              'compiler': compiler, 'profiles': list(profiles), 'sanitizers': sanitizers,
              'source_hashes_before': before, 'source_hashes_after': after,
              'source_unchanged': source_error is None and before == after,
              'source_error': source_error, 'checks': checks}
    if probe_faults:
        result['fault_probes'] = probe(root, evidence, compiler, profiles, sanitizers, timeout) if passed else []
        if not result['fault_probes'] or not all(item['killed'] for item in result['fault_probes']):
            result['status'] = 'BLOCKED'
    path = evidence / 'checks.json'
    path.write_text(json.dumps(result, indent=2) + '\n')
    path.chmod(0o600)
    return result


def probe(root, evidence, compiler, profiles, sanitizers, timeout):
    """Mutate only private copies, requiring successful builds and real CHECK failures."""
    mutations = [('reject-exact', 'reservation.hpp', 'amount > available', 'amount >= available', 'CHECK failed:'),
                 ('accept-zero', 'reservation.hpp', 'amount == 0 || ', '', 'CHECK failed:')]
    if sanitizers:
        insertion = ('        volatile std::int32_t ub = std::numeric_limits<std::int32_t>::max();\n'
                     '        volatile std::int32_t overflow = ub + 1;\n        (void)overflow;\n')
        mutations.append(('signed-overflow', 'tests.cpp', '        constexpr auto max =',
                          insertion + '        constexpr auto max =', 'runtime error: signed integer overflow'))
    results = []
    for name, filename, old, new, diagnostic in mutations:
        copied = evidence / ('fault-source-' + name)
        shutil.copytree(root, copied)
        header = copied / filename
        original = header.read_text()
        if original.count(old) != 1:
            results.append({'name': name, 'killed': False, 'error': 'Mutation site is not unique'})
            continue
        header.write_text(original.replace(old, new, 1))
        logs = evidence / ('fault-logs-' + name)
        receipt = check(copied, logs, compiler, profiles, sanitizers, timeout=timeout)
        builds = [row for row in receipt['checks'] if '--build' in row['command']]
        tests = [row for row in receipt['checks'] if 'test_count' in row]
        killed = (len(builds) == len(profiles) and len(tests) == len(profiles)
                  and all(row['exit_code'] == 0 for row in builds)
                  and all(row['exit_code'] not in (None, 0) and
                          diagnostic in (logs / row['log']).read_text() for row in tests))
        results.append({'name': name, 'killed': killed, 'receipt': str(logs / 'checks.json')})
    return results


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, type=Path)
    parser.add_argument('--evidence', required=True, type=Path)
    parser.add_argument('--compiler', default='g++')
    parser.add_argument('--profile', action='append', choices=('Debug', 'Release'))
    parser.add_argument('--sanitizers', action='store_true')
    parser.add_argument('--probe-faults', action='store_true')
    parser.add_argument('--timeout', type=float, default=180)
    args = parser.parse_args()
    try:
        receipt = check(args.root, args.evidence, args.compiler, args.profile or ('Debug', 'Release'),
                        args.sanitizers, args.probe_faults, args.timeout)
    except (OSError, ValueError) as error:
        parser.exit(1, str(error) + '\n')
    print(json.dumps(receipt, indent=2))
    raise SystemExit(0 if receipt['status'] == 'PASS' else 1)
