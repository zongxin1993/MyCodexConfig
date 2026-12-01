"""Small allowlist of execution facts; never dump environment variables or credentials."""
import hashlib
import os
from pathlib import Path
import platform
import shutil
import sys

LOCKFILES = ('Cargo.lock', 'uv.lock', 'poetry.lock', 'requirements-dev.txt',
             'package-lock.json', 'pnpm-lock.yaml', 'yarn.lock', 'go.sum',
             'go.mod', 'rust-toolchain.toml', '.python-version', 'CMakePresets.json')


def execution_environment(root, lane):
    root = Path(root).resolve(strict=True)
    command = lane['argv'][0]
    if '/' in command:
        executable = str((root / command).resolve())
    else:
        search_path = os.pathsep.join(str(root / part) for part in os.get_exec_path())
        executable = shutil.which(command, path=search_path) or 'unavailable'
        if executable != 'unavailable': executable = str(Path(executable).resolve())
    locks = []
    for name in LOCKFILES:
        path = root / name
        if path.is_symlink(): raise ValueError('Symlink environment input refused: ' + name)
        if path.is_file():
            if path.stat().st_size > 10_000_000: raise ValueError('Oversized environment input: ' + name)
            locks.append({'path': name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
    return {'system': platform.system(), 'release': platform.release(), 'machine': platform.machine(),
            'python': platform.python_version(), 'python_executable': str(Path(sys.executable).resolve()),
            'command_executable': executable, 'declared': lane['environment'], 'lockfiles': locks}
