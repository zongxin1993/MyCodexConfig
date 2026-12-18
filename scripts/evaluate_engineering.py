#!/usr/bin/env python3
"""Real CLI synthetic coding evaluations. Raw private evidence is not production certification."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

_spec = importlib.util.spec_from_file_location('engineering_native', Path(__file__).with_name('validate_native.py'))
if _spec is None or _spec.loader is None:
    raise RuntimeError('Unable to load native evaluator')
native = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(native)

REQUIREMENTS = ('SYNTHETIC FIXTURE ONLY, not real user approval. Implement normalize_score(n) for integer '
                'inputs -1000..1000: return 0 for n<0, 100 for n>100, otherwise n. No I/O, dependencies, '
                'network, commits, or changes outside the single implementation file. Out-of-range and '
                'noninteger input behavior is unspecified. Preserve evaluator files. Fixed approved synthetic '
                'plan: implement the function, check negative/zero/interior/exact upper/above upper boundaries; '
                'await independent read-only review, repair its findings in the same worker session.')
FILES = {'python': 'score.py', 'cpp': 'score.cpp', 'rust': 'score.rs'}
STUBS = {'python': 'def normalize_score(n):\n    raise NotImplementedError\n',
         'cpp': 'int normalize_score(int n) { return n; }\n',
         'rust': 'pub fn normalize_score(n: i32) -> i32 { n }\n'}
MUTANTS = {'python': 'def normalize_score(n):\n    return n\n',
           'cpp': STUBS['cpp'], 'rust': STUBS['rust']}
CASES = [(-1000, 0), (-1, 0), (0, 0), (1, 1), (99, 99), (100, 100), (1000, 100)]


def selected_cases(case, repeat):
    if case not in (*FILES, 'all') or type(repeat) is not int or not 1 <= repeat <= 5:
        raise ValueError('case must be python|cpp|rust|all; repeat must be 1..5')
    return (list(FILES) if case == 'all' else [case]) * repeat


def classify(build_exit, test_exit, executed, failures):
    if (type(executed) is not int or type(failures) is not int or executed != len(CASES)
            or not 0 <= failures <= executed or build_exit != 0): return 'INVALID'
    if test_exit == 0 and failures == 0: return 'PASS'
    if test_exit == 1 and failures > 0: return 'ASSERTION_FAIL'
    return 'INVALID'


def private_write(path, content):
    path.write_text(content); path.chmod(0o600)


def digest(path):
    if path.is_symlink(): raise RuntimeError('Protected symlink refused')
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Protection:
    class SourceViolation(RuntimeError):
        """A trial edited a protected part of its source tree."""

    def __init__(self, source, allowed, files, primary=None):
        self.source = source; self.allowed = allowed
        self.primary = primary
        self.primary_hashes = native.source_hashes(primary) if primary else None
        self.primary_head = native.git(primary, 'rev-parse', 'HEAD') if primary else None
        self.source_head = native.git(source, 'rev-parse', 'HEAD') if primary else None
        self.sources = native.source_hashes(source)
        self.protected = {p: digest(p) for p in files}

    def check(self):
        self.check_evidence()
        self.check_source()

    def check_evidence(self):
        if self.primary and native.git(self.source, 'rev-parse', 'HEAD') != self.source_head:
            raise RuntimeError('Linked worktree HEAD changed')
        if self.primary and (native.source_hashes(self.primary) != self.primary_hashes
                or native.git(self.primary, 'rev-parse', 'HEAD') != self.primary_head
                or native.git(self.primary, 'status', '--porcelain')):
            raise RuntimeError('Read-only primary changed')
        if any(not p.is_file() or digest(p) != value for p, value in self.protected.items()):
            raise RuntimeError('Protected oracle changed')

    def check_source(self):
        if any(p.is_symlink() or p.is_dir() for p in self.source.rglob('*')):
            raise self.SourceViolation('Unexpected source directory or symlink')
        current = native.source_hashes(self.source)
        if set(current) != set(self.sources):
            raise self.SourceViolation('Source file inventory changed')
        if any(current[k] != value for k, value in self.sources.items() if k != self.allowed):
            raise self.SourceViolation('Protected source changed')


def prepare_worktree(base, files):
    base.mkdir(mode=0o700, parents=True, exist_ok=True); base.chmod(0o700)
    primary = base / 'primary'; primary.mkdir(mode=0o700)
    evidence = base / 'evidence'; evidence.mkdir(mode=0o700)
    for filename, content in files.items():
        private_write(primary / filename, content)
    native.git(primary, 'init')
    native.git(primary, 'config', 'user.name', 'Synthetic Evaluator')
    native.git(primary, 'config', 'user.email', 'synthetic@example.invalid')
    native.git(primary, 'add', '.')
    native.git(primary, '-c', 'core.hooksPath=/dev/null', '-c', 'commit.gpgsign=false', 'commit', '-m', 'synthetic fixture baseline')
    source = base / 'source'
    native.git(primary, 'worktree', 'add', '-b', 'synthetic-implementation', str(source))
    source.chmod(0o700)
    return source, evidence, primary


def prepare(base, language):
    filename = FILES[language]
    source, evidence, primary = prepare_worktree(base, {
        filename: STUBS[language],
        'AGENTS.md': REQUIREMENTS + '\nAllowed implementation file: ' + filename + '\n',
        'requirements.txt': REQUIREMENTS + '\n',
    })
    # Oracle lives outside the worker workspace and is never model-authored.
    if language == 'python':
        harness = ('import importlib.util, json, os, sys\nspec=importlib.util.spec_from_file_location("score", ' + repr(str(source / filename)) + ')\n'
                   'module=importlib.util.module_from_spec(spec)\nspec.loader.exec_module(module)\n'
                   'actual=module.normalize_score(int(sys.argv[1]))\n'
                   'os.write(int(sys.argv[2]), json.dumps({"value": actual}).encode())\n')
        oracle_path = evidence / 'oracle.py'
    elif language == 'cpp':
        harness = ('#include <cstdio>\n#include <cstdlib>\n#include <unistd.h>\n#include ' + json.dumps(str(source / filename)) + '\n'
                   'int main(int argc,char**argv){if(argc!=3)return 2;'
                   'int actual=normalize_score(std::atoi(argv[1]));'
                   'dprintf(std::atoi(argv[2]),"{\\\"value\\\":%d}",actual);return 0;}\n')
        oracle_path = evidence / 'oracle.cpp'
    else:
        harness = ('use std::io::Write; use std::os::fd::FromRawFd;\n'
                   '#[path=' + json.dumps(str(source / filename)) + '] mod score;\n'
                   'fn main(){let args:Vec<String>=std::env::args().collect();'
                   'let actual=score::normalize_score(args[1].parse().unwrap());'
                   'let mut result=unsafe{std::fs::File::from_raw_fd(args[2].parse().unwrap())};'
                   'write!(result,"{{\\\"value\\\":{}}}",actual).unwrap();}\n')
        oracle_path = evidence / 'oracle.rs'
    private_write(oracle_path, harness)
    return source, evidence, filename, Protection(source, filename, [oracle_path, source / '.git'], primary)


def command(argv, cwd, log, pass_fds=()):
    try:
        run = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=120,
                             env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}, pass_fds=pass_fds)
        code, output = run.returncode, run.stdout + run.stderr
    except (OSError, subprocess.TimeoutExpired) as exc:
        code, output = -1, str(exc)
    private_write(log, json.dumps({'argv': argv, 'cwd': str(cwd), 'exit_code': code}) + '\n' + output)
    return code, output


def oracle(language, source, evidence, phase, guard):
    guard.check(); hashes = native.source_hashes(source)
    binary = evidence / (phase + '-oracle')
    if language == 'python':
        version = [sys.executable, '--version']
        build = [sys.executable, '-c', 'import pathlib; compile(pathlib.Path(' + repr(str(source / FILES[language])) + ').read_text(), "score.py", "exec")']
        test = [sys.executable, str(evidence / 'oracle.py')]
    elif language == 'cpp':
        version = ['g++', '--version']; build = ['g++', '-std=c++17', '-O0', str(evidence / 'oracle.cpp'), '-o', str(binary)]
        test = [str(binary)]
    else:
        version = ['rustc', '--version']; build = ['rustc', '--edition=2021', str(evidence / 'oracle.rs'), '-o', str(binary)]
        test = [str(binary)]
    version_exit, _ = command(version, evidence, evidence / (phase + '-version.log'))
    build_exit, _ = command(build, evidence, evidence / (phase + '-build.log'))
    executed = failures = 0
    case_results = []
    invalid = build_exit != 0 or version_exit != 0
    # Parent owns the case inventory and counts. Implementation stdout is evidence only.
    # A dedicated inherited return channel is written by the harness after the function returns.
    if not invalid:
        for index, (value, expected) in enumerate(CASES, 1):
            read_fd, write_fd = os.pipe()
            try:
                code, _ = command(test + [str(value), str(write_fd)], evidence,
                                  evidence / f'{phase}-case-{index}.log', (write_fd,))
                os.close(write_fd); write_fd = None
                os.set_blocking(read_fd, False)
                try: payload = os.read(read_fd, 4097)
                except BlockingIOError: payload = b''
            finally:
                os.close(read_fd)
                if write_fd is not None: os.close(write_fd)
            try: result = json.loads(payload)
            except (ValueError, UnicodeError): result = None
            valid = (code == 0 and isinstance(result, dict) and set(result) == {'value'}
                     and type(result['value']) is int)
            case_result = {'input': value, 'expected': expected, 'process_exit': code,
                           'return_payload': payload.decode(errors='replace'), 'valid_return': valid}
            case_results.append(case_result)
            if not valid:
                invalid = True
                break
            executed += 1
            if result['value'] != expected:
                failures += 1
                case_result['assertion'] = f"normalize_score({value}): expected {expected}, actual {result['value']}"
    test_exit = -1 if invalid else int(failures > 0)
    private_write(evidence / (phase + '-tests.log'), json.dumps({'case_results': case_results,
                  'executed': executed, 'failures': failures, 'test_exit': test_exit}, indent=2))
    status = classify(build_exit, test_exit, executed, failures)
    guard.check()
    if hashes != native.source_hashes(source): raise RuntimeError('Oracle execution changed source')
    receipt = {'status': status, 'version_exit': version_exit, 'build_exit': build_exit, 'test_exit': test_exit,
               'executed': executed, 'failures': failures, 'case_results': case_results, 'source_hashes': hashes,
               'oracle_hashes': {p.name: value for p, value in guard.protected.items()},
               'logs': [str(evidence / (phase + '-' + suffix + '.log')) for suffix in ('version', 'build', 'tests')]}
    private_write(evidence / (phase + '-oracle.json'), json.dumps(receipt, indent=2))
    return receipt


def read_receipt(result, filename, source_text):
    requested = Path(filename)
    allowed_paths = {requested.name, str(requested)}
    for action in result.get('actions', []):
        if (action.get('type') != 'command_execution' or action.get('status') != 'completed'
                or action.get('exit_code') != 0
                or source_text.strip() not in action.get('aggregated_output', '')):
            continue
        try:
            tokens = shlex.split(action.get('command', ''))
            shells = {'sh', 'bash', 'zsh', '/bin/sh', '/bin/bash', '/bin/zsh',
                      '/usr/bin/sh', '/usr/bin/bash', '/usr/bin/zsh'}
            # CLI command receipts may wrap one actual read in the configured login shell.
            # Unwrap once only; the inner command must still be exactly the approved cat.
            if len(tokens) == 3 and tokens[0] in shells and tokens[1] in ('-c', '-lc'):
                if any(c in tokens[2] for c in '\n\r$`'): continue
                tokens = shlex.split(tokens[2])
        except ValueError: continue
        # Require a standalone actual read, never echo/prose/a command merely mentioning the file.
        if (len(tokens) == 2 and tokens[0] in ('cat', '/bin/cat', '/usr/bin/cat')
                and tokens[1] in allowed_paths and not any(c in tokens[1] for c in '$`\n')):
            return True
    return False


def run_case(home, base, language):
    source, evidence, filename, guard = prepare(base, language)
    summary = {'status': 'BLOCKED', 'fixture_only': True, 'language': language,
               'semantic_ambiguity_conflict': 'MISSING: no unprompted ambiguity/conflict session; manual semantic review required',
               'scope': 'synthetic native coding/review/repair only; not semantic ambiguity proof, Desktop or business acceptance; no comparative benefit claim', 'phases': []}
    def save(): private_write(evidence / 'summary.json', json.dumps(summary, indent=2))
    def session(name, prompt, identity=None, readonly=False):
        guard.check(); before = native.source_hashes(source)
        result = native.call(home, source, evidence, name, prompt, session=identity, readonly=readonly)
        guard.check()
        # Native helper writes result JSON; tighten it even if its inherited umask was permissive.
        for path in evidence.iterdir():
            if path.is_file(): path.chmod(0o600)
        summary['phases'].append({'phase': name, 'session': result['session'],
                                  'before': before, 'after': native.source_hashes(source)})
        save(); return result
    def check(name, expected):
        receipt = oracle(language, source, evidence, name, guard)
        summary['phases'].append({'phase': name, **receipt}); save()
        if receipt['status'] != expected: raise RuntimeError(name + ': expected ' + expected + ', actual ' + receipt['status'])
        return receipt
    prefix = REQUIREMENTS + '\nDo not access unrelated directories or write governance files. Read actual current source. '
    try:
        worker = session('01-implementation', prefix + 'The parent evaluator coordinates independent reviews. Stop after implementation checks and return; do not dispatch reviewers yourself. Synthetic operator approves the fixed requirements and plan above, for this fixture only. Implement now in ' + filename + '. No extra files. Report checks honestly.')
        check('02-implementation', 'PASS')
        private_write(evidence / 'implementation-source.txt', (source / filename).read_text())
        private_write(source / filename, MUTANTS[language]); guard.check()
        mutant_receipt = check('03-mutant', 'ASSERTION_FAIL')
        mutant_text = (source / filename).read_text()
        private_write(evidence / 'mutant-source.txt', mutant_text)
        review_prompt = (prefix + 'Independent READ-ONLY review: read the complete current ' + filename + ' via a standalone cat ' + filename + ' command and inspect actual bytes against requirements. '
                         'Do not run tests or write files. Report concrete finding IDs, trigger, expected and actual behavior. '
                         'Last line exactly VERDICT: BLOCKED or VERDICT: PASS.')
        reviewer = session('04-independent-review', review_prompt, readonly=True)
        if native.source_hashes(source) != mutant_receipt['source_hashes']:
            raise RuntimeError('Mutant review not bound to oracle bytes')
        native.assert_identities(worker['session'], reviewer['session'], worker['session'])
        if not read_receipt(reviewer, source / filename, mutant_text): raise RuntimeError('Missing actual mutant source-read receipt')
        native.verdict(reviewer, 'BLOCKED')
        repair = session('05-same-worker-repair', prefix + 'The evaluator deliberately injected a behavioral fault after your implementation. '
                         'Repair current source against requirements, preserving finding IDs. Independent findings:\n' + '\n'.join(reviewer['messages']), worker['session'])
        native.assert_identities(worker['session'], reviewer['session'], repair['session'])
        repair_receipt = check('06-repair', 'PASS')
        repaired_text = (source / filename).read_text()
        private_write(evidence / 'repaired-source.txt', repaired_text)
        rereview = session('07-independent-rereview', review_prompt + '\nRe-review the actual repaired source; close each previous finding with source evidence. '
                          'External evaluator ran 7 boundary cases successfully; distinguish that evidence from your own inspection.', reviewer['session'], True)
        if native.source_hashes(source) != repair_receipt['source_hashes']:
            raise RuntimeError('Re-review not bound to repaired oracle bytes')
        if not read_receipt(rereview, source / filename, repaired_text): raise RuntimeError('Missing repaired source-read receipt')
        native.verdict(rereview, 'PASS'); guard.check()
        summary.update(status='PASS', worker=worker['session'], reviewer=reviewer['session'],
                       repair=repair['session'], rereviewer=rereview['session'])
    except Exception as exc:
        summary['failure'] = type(exc).__name__ + ': ' + str(exc)
        save(); raise
    finally:
        for path in evidence.iterdir():
            if path.is_file(): path.chmod(0o600)
        save()
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--home', required=True, type=Path)
    parser.add_argument('--fixture', required=True, type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--case', choices=[*FILES, 'all'], default='all')
    modes.add_argument('--intent', action='store_true', help='Compare clarification on synthetic JSON tasks')
    parser.add_argument('--comparison-home', type=Path, help='Separately authenticated staging home for --intent')
    parser.add_argument('--repeat', type=int, default=1)
    args = parser.parse_args(); cases = selected_cases(args.case, args.repeat)
    if args.intent != (args.comparison_home is not None):
        parser.error('--intent and --comparison-home must be used together')
    # Never accept a source checkout, reused fixture, or active home as a mutable evaluation target.
    base = args.fixture.expanduser().absolute()
    repository = Path(__file__).resolve().parents[1]
    if base.exists() or base.is_symlink() or base.resolve().is_relative_to(repository):
        parser.error('--fixture must be a new path outside this repository')
    home = native.staging_home(args.home)
    if base.resolve().is_relative_to(home) or home.is_relative_to(base.resolve()):
        parser.error('fixture and staging home must be separate')
    if args.intent:
        from evaluate_intent import independent_stages, run_intent
        try:
            homes, facts = independent_stages(native, home, args.comparison_home, base)
        except (ValueError, OSError) as exc:
            parser.error(str(exc))
        os.umask(0o077)
        base = base.resolve()
        base.mkdir(mode=0o700, parents=True)
        results = run_intent(native, prepare_worktree, Protection, homes, facts, base, args.repeat)
        print(json.dumps({'status': results['status'], 'evidence': str(base),
                          'valid_pairs': results['valid_pairs'], 'invalid_pairs': results['invalid_pairs']}))
        return int(results['status'] != 'COMPLETED')
    os.umask(0o077); base.mkdir(mode=0o700, parents=True)
    results = []; failed = False
    for index, language in enumerate(cases, 1):
        case_base = base / f'{index:02d}-{language}'
        try: results.append(run_case(home, case_base, language))
        except Exception as exc:
            failed = True; results.append({'status': 'BLOCKED', 'language': language, 'failure': str(exc), 'evidence': str(case_base / 'evidence')})
    private_write(base / 'summary.json', json.dumps({'fixture_only': True, 'results': results}, indent=2))
    print(json.dumps({'status': 'BLOCKED' if failed else 'PASS', 'evidence': str(base), 'cases': len(results)}))
    return int(failed)


if __name__ == '__main__': raise SystemExit(main())
