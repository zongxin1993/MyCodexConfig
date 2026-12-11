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
RULE_BATCH = 32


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


def collect(root, exe):
    root = Path(root)
    commands = []
    report = {'status': 'failed', 'commands': commands}
    deadline = time.monotonic() + TIMEOUT
    try:
        if not exe.is_file() or not os.access(exe, os.X_OK):
            return {**report, 'reason': 'Managed OCR executable is unavailable'}
        # OCR may maintain its own local state. Keep it outside the reviewed source.
        with tempfile.TemporaryDirectory(prefix='mycodex-review-ocr-') as directory:
            env = git_environment(root, {**os.environ, 'OCR_HOME': directory, 'GIT_OPTIONAL_LOCKS': '0'}, deadline)
            report['git'] = git_identity(root, env, deadline)
            preview = delegate(exe, ['preview', '--format', 'json'], root, env, deadline, commands)
            reviewable = preview.get('reviewable_files')
            if preview.get('mode') != 'workspace' or not isinstance(reviewable, list):
                raise ValueError('Unexpected OCR workspace preview')
            paths = []
            for item in reviewable:
                if not isinstance(item, dict):
                    raise ValueError('Invalid OCR preview entry')
                path = item.get('path')
                if rule_path(root, path):
                    paths.append(path)
            paths = list(dict.fromkeys(paths))
            if paths:
                # Limit both argument size and the number of rule calls per request.
                batch = paths[:RULE_BATCH]
                result = delegate(exe, ['rule', '--format', 'json', '--', *batch], root, env, deadline, commands)
                groups = result.get('groups')
                if not isinstance(groups, list):
                    raise ValueError('Invalid OCR rule groups')
                matched = set()
                for group in groups:
                    if not isinstance(group, dict) or not isinstance(group.get('files'), list):
                        raise ValueError('Invalid OCR rule group')
                    if any(not isinstance(path, str) or path not in batch for path in group['files']):
                        raise ValueError('OCR rule group contains an unrequested path')
                    matched.update(group['files'])
                if matched != set(batch):
                    raise ValueError('OCR returned incomplete rule coverage')
            if git_identity(root, env, deadline) != report['git']:
                return {'status': 'stale', 'reason': 'Git HEAD or index changed during OCR collection', 'commands': []}
            if not paths:
                return {**report, 'status': 'preview-only', 'reason': 'No eligible regular files for rules'}
            if len(paths) > RULE_BATCH:
                return {**report, 'status': 'partial', 'reason': f'Rule lookup limited to {RULE_BATCH} eligible paths'}
            return {**report, 'status': 'complete'}
    except (OSError, ValueError, subprocess.SubprocessError, RecursionError) as exc:
        status = 'partial' if commands and commands[0]['exit_code'] == 0 else 'failed'
        return {**report, 'status': status, 'reason': str(exc)[:400]}
