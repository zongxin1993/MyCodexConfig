"""Collect optional review context from the managed OCR delegate."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import selectors
import shutil
import subprocess
import sys
import tempfile
import time


OUTPUT_LIMIT = 120_000
# A preview includes the excluded-file inventory as well as reviewable paths.
PREVIEW_LIMIT = 768 * 1024
TIMEOUT = 25
IDENTITY_RESERVE = 5
RULE_BATCH = 32
COLLECTION_ERRORS = (OSError, ValueError, subprocess.SubprocessError, RecursionError)


def invoke(argv, cwd, env, deadline, commands, *, output_limit=OUTPUT_LIMIT, stdout_sink=None):
    evidence = {'argv': argv, 'exit_code': None}
    commands.append(evidence)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('OCR review collection timed out')
    with subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        output = {'stdout': bytearray(), 'stderr': bytearray()}
        try:
            with selectors.DefaultSelector() as reader:
                reader.register(process.stdout, selectors.EVENT_READ, 'stdout')
                reader.register(process.stderr, selectors.EVENT_READ, 'stderr')
                while reader.get_map():
                    remaining = deadline - time.monotonic()
                    events = reader.select(remaining) if remaining > 0 else []
                    if not events:
                        raise TimeoutError('OCR review collection timed out')
                    for key, _ in events:
                        chunk = os.read(key.fd, 8192)
                        if not chunk:
                            reader.unregister(key.fileobj)
                            continue
                        if key.data == 'stdout' and stdout_sink is not None:
                            stdout_sink(chunk)
                            continue
                        limit = output_limit - sum(map(len, output.values()))
                        output[key.data].extend(chunk[:limit])
                        if len(chunk) > limit:
                            raise ValueError(f'{Path(argv[0]).name} {argv[1]} output exceeded its limit')
            evidence['exit_code'] = process.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError('OCR review collection timed out') from exc
        finally:
            if process.poll() is None:
                process.kill()
            for name, data in output.items():
                evidence[name] = data.decode('utf-8', errors='replace')
    if evidence['exit_code'] != 0:
        raise ValueError(f'{Path(argv[0]).name} {argv[1]} exited {evidence["exit_code"]}')
    return bytes(output['stdout'])


def git_environment(root, env, deadline):
    # Desktop can bundle a newer Git than the system Git selected by PATH.
    bundled = Path(sys.executable).absolute().parent.parent.parent / 'bin/fallback/git'
    for candidate in (shutil.which('git'), str(bundled) if bundled.is_file() else None):
        if not candidate:
            continue
        try:
            version = invoke([candidate, '--version'], root, env, deadline, [])
        except (OSError, ValueError):
            continue
        match = re.search(rb'git version (\d+)\.(\d+)', version)
        if match and tuple(map(int, match.groups())) >= (2, 41):
            return {**env, 'PATH': str(Path(candidate).parent) + os.pathsep + env.get('PATH', '')}
    raise ValueError('OCR delegate requires Git 2.41 or later')


def git_identity(root, env, deadline):
    head = invoke(['git', 'rev-parse', 'HEAD'], root, env, deadline, []).decode().strip()
    index = hashlib.sha256()
    invoke(['git', 'ls-files', '--stage', '-z'], root, env, deadline, [], stdout_sink=index.update)
    return {'head': head, 'index_sha256': index.hexdigest()}


def rule_path(root, value):
    if not isinstance(value, str) or not value or '\x00' in value:
        return False
    path = PurePosixPath(value)
    if path.is_absolute() or '..' in path.parts or path.as_posix() != value:
        return False
    current = root
    for part in path.parts:
        current /= part
        if current.is_symlink():
            return False
    return current != root and current.is_file()


def delegate(exe, args, root, env, deadline, commands):
    output_limit = PREVIEW_LIMIT if args[0] == 'preview' else OUTPUT_LIMIT
    value = json.loads(invoke([str(exe), 'delegate', *args], root, env, deadline, commands,
                             output_limit=output_limit))
    if not isinstance(value, dict) or value.get('schema_version') != '1':
        raise ValueError('Unrecognized OCR delegate JSON schema')
    return value


def validate_rules(result, batch):
    groups = result.get('groups')
    if not isinstance(groups, list):
        raise ValueError('Invalid OCR rule groups')
    requested = set(batch)
    matched = set()
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get('files'), list):
            raise ValueError('Invalid OCR rule group')
        for path in group['files']:
            if not isinstance(path, str) or path not in requested:
                raise ValueError('OCR rule group contains an unrequested path')
            matched.add(path)
    if matched != requested:
        raise ValueError('OCR returned incomplete rule coverage')


def require_collection_time(deadline):
    if time.monotonic() >= deadline:
        raise TimeoutError('OCR review collection timed out')


def retain_evidence(report, evidence, record_fits, deadline, **fields):
    require_collection_time(deadline)
    candidate = {**report, **fields, 'commands': [*report['commands'], *evidence]}
    fits = record_fits is None or record_fits(candidate)
    require_collection_time(deadline)
    if not fits:
        raise ValueError('OCR evidence would exceed the Guard record size limit')
    report.update(candidate)


def collect_commands(root, exe, env, deadline, report, record_fits):
    batch_number = 0
    try:
        evidence = []
        preview = delegate(exe, ['preview', '--format', 'json'], root, env, deadline, evidence)
        reviewable = preview.get('reviewable_files')
        if preview.get('mode') != 'workspace' or not isinstance(reviewable, list):
            raise ValueError('Unexpected OCR workspace preview')
        paths = {}
        for item in reviewable:
            if time.monotonic() >= deadline:
                raise TimeoutError('OCR review collection timed out while checking preview paths')
            if not isinstance(item, dict):
                raise ValueError('Invalid OCR preview entry')
            path = item.get('path')
            if rule_path(root, path):
                paths[path] = None
        paths = list(paths)
        report['eligible_count'] = len(paths)
        if not paths:
            retain_evidence(report, evidence, record_fits, deadline, status='preview-only',
                            reason='No eligible regular files for rules')
            return
        retain_evidence(report, evidence, record_fits, deadline, status='complete')
        for batch_number, start in enumerate(range(0, len(paths), RULE_BATCH), 1):
            batch = paths[start:start + RULE_BATCH]
            evidence = []
            result = delegate(exe, ['rule', '--format', 'json', '--', *batch], root, env, deadline, evidence)
            validate_rules(result, batch)
            retain_evidence(report, evidence, record_fits, deadline, covered_count=start + len(batch))
    except COLLECTION_ERRORS as exc:
        report.update(status='partial' if report['commands'] else 'failed', reason=str(exc)[:400])
        if batch_number:
            report['failed_batch'] = batch_number


def fit_partial_record(report, record_fits):
    if record_fits is None or record_fits(report):
        return
    # Failure metadata can make a previously valid prefix too large.
    report['reason'] = report['reason'][:335] + '. Some earlier evidence exceeded the Guard record size limit.'
    commands = report['commands']
    while commands and not record_fits(report):
        commands.pop()
        report['covered_count'] = max(0, len(commands) - 1) * RULE_BATCH
    if not commands:
        report['status'] = 'failed'


def discard_evidence(report, status, reason):
    if report['status'] in ('partial', 'failed') and report.get('reason'):
        reason = reason[:220] + '. OCR collection: ' + report['reason']
    report.pop('git', None)
    return {**report, 'status': status, 'reason': reason[:400], 'commands': [], 'covered_count': 0}


def collect(root, exe, *, record_fits=None):
    root = Path(root)
    report = {'status': 'failed', 'commands': [], 'covered_count': 0}
    deadline = time.monotonic() + TIMEOUT
    collection_deadline = deadline - IDENTITY_RESERVE
    try:
        if not exe.is_file() or not os.access(exe, os.X_OK):
            return {**report, 'reason': 'Managed OCR executable is unavailable'}
        # OCR may maintain its own local state. Keep it outside the reviewed source.
        with tempfile.TemporaryDirectory(prefix='mycodex-review-ocr-') as directory:
            env = git_environment(root, {**os.environ, 'OCR_HOME': directory, 'GIT_OPTIONAL_LOCKS': '0'},
                                  collection_deadline)
            report['git'] = git_identity(root, env, collection_deadline)
            collect_commands(root, exe, env, collection_deadline, report, record_fits)
            try:
                final_identity = git_identity(root, env, deadline)
                if time.monotonic() >= deadline:
                    raise TimeoutError('Git identity check timed out')
            except COLLECTION_ERRORS as exc:
                return discard_evidence(report, 'failed', f'Could not confirm Git HEAD and index: {exc}')
            if final_identity != report['git']:
                return discard_evidence(report, 'stale', 'Git HEAD or index changed during OCR collection')
        if report['status'] == 'partial':
            fit_partial_record(report, record_fits)
    except COLLECTION_ERRORS as exc:
        return discard_evidence(report, 'failed', str(exc))
    return report
