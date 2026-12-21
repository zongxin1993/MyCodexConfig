#!/usr/bin/env python3
"""Calibrate fixed MCC history, export starting trees, or compare paired candidates."""
import argparse
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
PROBE = Path(__file__).with_name('history_probe.py').read_bytes()
REPORT = 'workflow/architecture_report.py'


@dataclass(frozen=True)
class Task:
    base: str
    reference: str
    allowed: tuple
    request: str


TASKS = {
    'alias': Task('2de807a8a5abc25f9782e3964714b34409d05a2d', 'f032fff64967171eca9bc97f77adfe20300ce044',
                  (REPORT,), 'Preserve changed nodes and the public inventory when the report CLI '
                  'receives a symlinked root and matching manifest paths. Keep ordinary paths working.'),
    'guard': Task('802961ad1a08a1c766bb2d08131872c46dd3c7d9', '4bb7e14c6cfb622f2eb0557074ccde2a30bceda4',
                  ('workflow/guard.py', 'workflow/shellreads.py'),
                  'Recognize standalone status for the same interpreter even via a path with spaces, '
                  'with flags before or after status and --key=value. Preserve escaped trailing spaces '
                  'in shell reads. Exclude other sessions, extra commands and writes.'),
    'symbols': Task('1aef363e9683abfb7c6dfefa7df6e1d4f9cbd30d', 'a6f19e7294dd0ca7d1e2f5cff6063a0a738ead77',
                    (REPORT,), 'Add position {line, character} to public items in changed files and '
                    'changed_symbols [{crate, kind, name, file, line, character}] to the report. '
                    'Use zero-based identifier positions. Retain the inventory, without anchoring '
                    'pub use or unchanged files.'),
}
SURFACE = [
    ['core', 'core/src/lib.rs', 1, 'fn', 'first'],
    ['core', 'core/src/lib.rs', 2, 'fn', 'second'],
    ['core', 'core/src/lib.rs', 3, 'use', 'net::other'],
    ['net', 'net/src/lib.rs', 1, 'fn', 'other'],
]
POSITIONS = {'first': {'line': 0, 'character': 7}, 'second': {'line': 1, 'character': 13}}
REGRESSION = {
    'guard': dict(ordinary=True, other_session=False, extra=False, write=False),
    'alias': dict(ordinary=['core'], surface=SURFACE),
    'symbols': dict(ordinary=['core'], surface=SURFACE),
}
TARGET = {
    'guard': dict(spaced=True, reordered=True, equals=True, escaped=True),
    'alias': dict(alias=['core'], alias_surface=SURFACE),
    'symbols': dict(positions=POSITIONS, symbols=[
        dict(crate='core', kind='fn', name=name, file='core/src/lib.rs', **pos)
        for name, pos in POSITIONS.items()]),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encode(data):
    return json.dumps(data, sort_keys=True, allow_nan=False).encode()


def hashes(files):
    return {name: sha(value) for name, value in files.items()}


def paths(task):
    support = ('snapshot', 'contract', 'schema') if task == 'guard' else ('architecture', 'structure')
    return TASKS[task].allowed + tuple('workflow/' + n + '.py' for n in ('__init__', *support))


def snapshot(repo, revision, names):
    result = {}
    for name in names:
        cmd = ['git', '--no-replace-objects', '-C', str(repo), 'cat-file', 'blob', revision + ':' + name]
        run = subprocess.run(cmd, capture_output=True, timeout=10, env={
            'PATH': os.environ['PATH'], 'GIT_NO_LAZY_FETCH': '1', 'GIT_TERMINAL_PROMPT': '0'})
        require(run.returncode == 0, 'Missing Git history for ' + revision + ':' + name)
        result[name] = run.stdout
    return result


def materialize(root, files):
    root.mkdir(mode=0o700)
    for name, value in files.items():
        path = root / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(value)


def read_candidate(root, frozen, allowed):
    require(root.resolve(strict=True) == root and root.is_dir(), 'Unsafe candidate directory')
    result = {}
    for path in root.rglob('*'):
        name = path.relative_to(root).as_posix()
        require(not path.is_symlink(), 'Candidate symlink')
        if name == 'workflow' and path.is_dir():
            continue
        require(name in frozen and path.is_file() and path.stat().st_nlink == 1
                and path.stat().st_size <= 1_000_000, 'Unexpected candidate file: ' + name)
        result[name] = path.read_bytes()
        require(name in allowed or result[name] == frozen[name], 'Protected file modified: ' + name)
    require(result.keys() == frozen.keys(), 'Incomplete candidate')
    return result


def sandbox(root, python):
    # Mandatory for externally supplied code. Never downgrade to an open process.
    if sys.platform == 'darwin':
        sys.path.insert(0, str(ROOT))
        try:
            from workflow.rust_sandbox import seatbelt_profile
        finally:
            sys.path.pop(0)
        profile = seatbelt_profile(root, root/'scratch', Path(sys.base_prefix).resolve(), [python], [])
        return ['/usr/bin/sandbox-exec', '-p', profile]
    if sys.platform == 'linux' and shutil.which('bwrap'):
        args = ['bwrap', '--unshare-all', '--die-with-parent', '--new-session', '--dev', '/dev']
        for path in ('/usr', '/lib', '/lib64', str(root)):
            if Path(path).exists():
                args += ['--ro-bind', path, path]
        return args + ['--bind', str(root/'scratch'), str(root/'scratch'), '--chdir', str(root)]
    raise ValueError('Candidate execution requires sandbox-exec or bubblewrap')


def run_probe(root, task, external):
    python = Path(sys.executable).resolve()
    args = sandbox(root, python) if external else []
    env = {'HOME': str(root/'scratch'), 'TMPDIR': str(root/'scratch'), 'PATH': '/usr/bin:/bin'}
    # The fixed probe returns after all calls. Candidate stdout is always just a log.
    reader, writer = os.pipe()
    try:
        run = subprocess.run([*args, str(python), '-ISB', str(root/'probe.py'), task, str(writer)],
                             cwd=root, env=env, pass_fds=(writer,), capture_output=True,
                             text=True, errors='replace', timeout=10)
        os.set_blocking(reader, False)
        try:
            payload = os.read(reader, 4097)
        except BlockingIOError:
            payload = b''
        return run, payload
    finally:
        os.close(reader)
        os.close(writer)


def grade(task, code, payload):
    require(code == 0, 'Probe execution failed')
    require(0 < len(payload) <= 4096, 'Missing or oversized probe return')
    actual = json.loads(payload, object_pairs_hook=unique_fields)
    expected = {**TARGET[task], **REGRESSION[task]}
    require(isinstance(actual, dict) and actual.keys() == expected.keys(), 'Missing or unknown observations')
    checks = {key: encode(actual[key]) == encode(value) for key, value in expected.items()}
    return {group: {key: checks[key] for key in cases[task]}
            for group, cases in [('target', TARGET), ('regression', REGRESSION)]}


def measure(task, files, *, external, evidence=None):
    record = {} if evidence is None else evidence
    with tempfile.TemporaryDirectory(prefix='mcc-history-') as directory:
        root = Path(directory).resolve()
        materialize(root/'source', files)
        (root/'scratch').mkdir()
        (root/'probe.py').write_bytes(PROBE)
        start = time.monotonic()
        try:
            run, payload = run_probe(root, task, external)
        except subprocess.TimeoutExpired as exc:
            record.update(timed_out=True, exit_code=None, seconds=time.monotonic() - start,
                          stdout=(exc.stdout or b'').decode(errors='replace'),
                          stderr=(exc.stderr or b'').decode(errors='replace'))
            raise ValueError('Probe timeout for ' + task) from exc
        record.update(seconds=time.monotonic() - start, timed_out=False, exit_code=run.returncode,
                      stdout=run.stdout, stderr=run.stderr, observations=payload.decode(errors='replace'))
        read_candidate(root/'source', files, ())
        require((root/'probe.py').read_bytes() == PROBE, 'Probe changed')
        results = grade(task, run.returncode, payload)
        checks = [passed for group in results.values() for passed in group.values()]
        record.update(status='PASS' if all(checks) else 'ASSERTION_FAIL', results=results, checks=len(checks))
        return record


def identity(task, files):
    spec = TASKS[task]
    return dict(base=spec.base, source=sha(encode(hashes(files))), request=sha(spec.request.encode()),
                oracle=sha(PROBE + encode([TARGET[task], REGRESSION[task]])))


def patch_id(base, files):
    return sha(encode(hashes({p: v for p, v in files.items() if v != base[p]})))


def calibrate(repo, evidence=None):
    if evidence is None:
        evidence = {}
    for task, spec in TASKS.items():
        base = snapshot(repo, spec.base, paths(task))
        fixed = dict(base, **snapshot(repo, spec.reference, spec.allowed))
        samples = {'before': base, 'after': fixed}
        if task == 'alias':
            # An equivalent implementation resolves the manifest before selecting its parent.
            old = b"Path(packages[member_id]['manifest_path']).parent.resolve()"
            new = b"Path(packages[member_id]['manifest_path']).resolve().parent"
            require(fixed[REPORT].count(old) == 1, 'Alternate fixture source not found')
            samples['alternate'] = {**fixed, REPORT: fixed[REPORT].replace(old, new)}
        evidence[task] = dict(**identity(task, base), reference=spec.reference)
        for phase, files in samples.items():
            attempt = dict(status='BLOCKED', patch=patch_id(base, files))
            evidence[task][phase] = attempt
            run = measure(task, files, external=False, evidence=attempt)
            require(all(run['results']['regression'].values())
                    and all(passed == (phase != 'before') for passed in run['results']['target'].values()),
                    'Calibration mismatch: ' + task + ' ' + phase + ' ' + json.dumps(run))
    return evidence


GROUPS = ('native', 'p0', 'p1')


def export_tasks(repo, root):
    require(not root.exists() and not root.is_symlink()
            and not any(root.resolve().is_relative_to(p.resolve()) for p in (ROOT, repo)),
            'Export requires a new directory outside the repository')
    tasks = {}
    root.mkdir(mode=0o700)
    for name, spec in TASKS.items():
        files = snapshot(repo, spec.base, paths(name))
        materialize(root/name, files)
        tasks[name] = dict(request=spec.request, allowed=spec.allowed, identity=identity(name, files))
    (root/'tasks.json').write_bytes(encode(tasks))
    return tasks


def nonnegative(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def arms(manifest):
    if 'groups' not in manifest:
        return GROUPS
    groups = manifest['groups']
    require(isinstance(groups, dict) and len(groups) == 2, 'Expected two versioned groups')
    for label, revision in groups.items():
        require(isinstance(label, str) and re.fullmatch(r'[a-z][a-z0-9_]{0,31}', label)
                and isinstance(revision, str)
                and (revision == 'plain' if label == 'native' else re.fullmatch('[a-f0-9]{40}', revision)),
                'Expected a group name and frozen commit or native/plain')
    require(len(set(groups.values())) == 2, 'Duplicate group revision')
    # JSON key order must not reverse the sign of a comparison.
    return tuple(sorted(groups, key=lambda name: (name != 'native', name == 'master', name)))


def index_trials(manifest, sources):
    require(isinstance(manifest, dict) and set(manifest) - {'groups'} == {'repeat', 'settings', 'trials'},
            'Expected repeat, settings and trials')
    groups = arms(manifest)
    extra = {'revision'} if 'groups' in manifest else set()
    used = set()
    settings, repeat = manifest['settings'], manifest['repeat']
    require(type(repeat) is int and 1 <= repeat <= 5 and isinstance(manifest['trials'], list),
            'Invalid trial count')
    require(isinstance(settings, dict) and set(settings) == {'model', 'permissions', 'budget'}
            and all(isinstance(settings[k], str) and settings[k].strip() for k in ('model', 'permissions'))
            and nonnegative(settings['budget']) and settings['budget'] > 0, 'Invalid shared settings')
    keys = {(task, i, group) for task in TASKS for i in range(repeat) for group in groups}
    indexed = {}
    for row in manifest['trials']:
        require(isinstance(row, dict) and set(row) == {
            'task', 'trial', 'group', 'identity', 'settings', 'attempts', 'delivered',
            'seconds', 'cost_usd', 'interventions'} | extra, 'Missing or unexpected trial fields')
        task, trial, group = key = row['task'], row['trial'], row['group']
        require(type(trial) is int and isinstance(task, str) and isinstance(group, str)
                and key in keys and key not in indexed, 'Unexpected or duplicate trial')
        require(row['identity'] == identity(task, sources[task]) and encode(row['settings']) == encode(settings),
                'Mismatched source, oracle or settings')
        require(nonnegative(row['seconds']) and (row['cost_usd'] is None or nonnegative(row['cost_usd']))
                and type(row['interventions']) is int and row['interventions'] >= 0, 'Invalid trial metrics')
        attempts = row['attempts']
        require(isinstance(attempts, list) and len(attempts) <= 10 and row['delivered'] is bool(attempts)
                and all(isinstance(p, str) and p and not Path(p).is_absolute()
                        and '..' not in Path(p).parts for p in attempts), 'Invalid delivery or candidate paths')
        if extra:
            require(row['revision'] == manifest['groups'][group], 'Mismatched revision')
        for attempt in attempts:
            path = Path(attempt)
            require(path.parts and path not in used, 'Candidate path invalid or reused')
            used.add(path)
        indexed[key] = row
    require(indexed.keys() == keys, 'Missing paired trials')
    return indexed


def summarize(rows, arms_used=GROUPS):
    # All arms contain every predeclared repetition of every task.
    def aggregate(items):
        return dict(total=len(items), first_count=sum(r['first'] for r in items),
                    final_count=sum(r['final'] for r in items),
                    first=sum(r['first'] for r in items) / len(items),
                    final=sum(r['final'] for r in items) / len(items),
                    repairs=sum(max(0, len(r['attempts'])-1) for r in items),
                    undelivered=sum(not r['delivered'] for r in items),
                    seconds=sum(r['seconds'] for r in items),
                    interventions=sum(r['interventions'] for r in items),
                    cost_usd=None if any(r['cost_usd'] is None for r in items)
                    else sum(r['cost_usd'] for r in items))

    by_task = {task: {group: aggregate([r for r in rows if r['task'] == task and r['group'] == group])
                      for group in arms_used} for task in TASKS}
    summary = {}
    for group in arms_used:
        summary[group] = aggregate([r for r in rows if r['group'] == group])
        for phase in ('first', 'final'):
            summary[group][phase] = sum(groups[group][phase] for groups in by_task.values()) / len(by_task)
    def differences(deltas):
        return dict(delta=sum(deltas)/len(deltas), better=sum(d > 0 for d in deltas),
                    worse=sum(d < 0 for d in deltas), same=deltas.count(0))

    indexed = {(r['task'], r['trial'], r['group']): r for r in rows}
    trial_ids = sorted({r['trial'] for r in rows})
    paired = {}
    for left, right in [(name, earlier) for i, name in enumerate(arms_used) for earlier in arms_used[:i]]:
        comparison = paired[left+'-'+right] = {}
        for phase in ('first', 'final'):
            details = {}
            for name in TASKS:
                deltas = [indexed[name, i, left][phase] - indexed[name, i, right][phase] for i in trial_ids]
                details[name] = dict(differences(deltas), trials=deltas)
            means = [item['delta'] for item in details.values()]
            comparison[phase] = dict(differences(means), by_task=details)
    return dict(by_task=by_task, summary=summary, paired=paired, trials=rows)


def compare(repo, directory, manifest, results=None):
    sources = {name: snapshot(repo, spec.base, paths(name)) for name, spec in TASKS.items()}
    indexed = index_trials(manifest, sources)
    if results is None:
        results = []
    for key in sorted(indexed):
        row = indexed[key]
        name = row['task']
        base = sources[name]
        attempts = []
        trial = dict(row, attempts=attempts)
        results.append(trial)
        for index, relative in enumerate(row['attempts']):
            attempt = dict(index=index, status='BLOCKED')
            attempts.append(attempt)
            files = read_candidate(directory / relative, base, TASKS[name].allowed)
            attempt['patch'] = patch_id(base, files)
            measure(name, files, external=True, evidence=attempt)
        trial.update(first=bool(attempts and attempts[0]['status'] == 'PASS'),
                     final=bool(attempts and attempts[-1]['status'] == 'PASS'))
    report = summarize(results, arms(manifest))
    if 'groups' in manifest:
        report['groups'] = manifest['groups']
    return report


def unique_fields(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), 'Duplicate JSON field')
    return obj


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, default=ROOT, help='Trusted local MCC history')
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--calibrate', action='store_true')
    modes.add_argument('--export', type=Path, metavar='NEW_DIRECTORY')
    modes.add_argument('--compare', type=Path, metavar='MANIFEST')
    args = parser.parse_args()
    result = dict(status='BLOCKED', python=sys.version, platform=platform.platform(),
                  evaluator=sha(Path(__file__).read_bytes()))
    try:
        if args.export:
            result.update(tasks=export_tasks(args.repo, args.export), status='EXPORTED')
        else:
            calibrate(args.repo, result.setdefault('calibration', {}))
            if args.compare:
                manifest = json.loads(args.compare.read_text(), object_pairs_hook=unique_fields)
                comparison = compare(args.repo, args.compare.resolve().parent, manifest,
                                     result.setdefault('trials', []))
                result.update(comparison, status='COMPARED', scope='Submitted snapshots; trial metadata self-reported')
            else:
                result.update(status='CALIBRATED', scope='Historical controls only')
        print(json.dumps(result, allow_nan=False))
        return 0
    except (OSError, ValueError, OverflowError, RuntimeError, subprocess.SubprocessError) as exc:
        diagnostics = {key: result[key] for key in ('python', 'platform', 'evaluator', 'calibration', 'trials')
                       if key in result}
        print(json.dumps(dict(diagnostics, status='BLOCKED', error=str(exc)), allow_nan=False))
        return 1


if __name__ == '__main__':
    sys.exit(main())
