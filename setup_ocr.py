"""Prepare the pinned OpenCodeReview release for MyCodexConfig."""
import hashlib
from http.client import HTTPException
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
from urllib.request import urlopen


OCR_VERSION = 'v1.14.10'
RELEASE_URL = 'https://github.com/alibaba/open-code-review/releases/download'
MAX_ASSET_BYTES = 80 * 1024 * 1024
ASSET_SHA256 = {
    'darwin-amd64': 'fa8bc1c498ff8db56037f6aac3d8b70959b5eb9829cf102eb82f338aba22945a',
    'darwin-arm64': '46b1ede86557eec930968765a87ea6c82c9de86c0a8659823845d2f9fdad40da',
    'linux-amd64': 'f9f94d264a238ab76b8034393cfb649dcab5f5cf1f0a9b2a75fbe2e41fd5c00f',
    'linux-arm64': '1ec2a29d295c00b420045253a80ad507e5f029ea06536e6782b1ffea1b42a866',
}


def asset_target(system, machine):
    arch = {'x86_64': 'amd64', 'amd64': 'amd64', 'aarch64': 'arm64', 'arm64': 'arm64'}.get(machine.lower())
    target = f'{system}-{arch}'
    if target not in ASSET_SHA256:
        raise ValueError(f'Required OCR installation supports macOS and Linux on x86-64 or arm64; got {system}/{machine}')
    return target


def read_asset(stream):
    return stream.read(MAX_ASSET_BYTES + 1)


def matches_digest(data, expected):
    return len(data) <= MAX_ASSET_BYTES and hashlib.sha256(data).hexdigest() == expected


def prepare_ocr(home, source=None):
    target = asset_target(sys.platform, platform.machine())
    relative = 'bin/ocr'
    expected = ASSET_SHA256[target]
    if source is not None:
        if not source.is_file():
            raise ValueError(f'OCR release input must be a regular file: {source}')
        with source.open('rb') as stream:
            data = read_asset(stream)
    else:
        releases = home / '.local/share/mycodexconfig/releases'
        for release in sorted(releases.glob('*')):
            if not re.fullmatch(r'[0-9a-f]{20}', release.name):
                continue
            candidate = release / relative
            try:
                if (any(p.is_symlink() for p in (release, candidate.parent, candidate))
                        or not candidate.is_file()):
                    continue
                with candidate.open('rb') as stream:
                    cached = read_asset(stream)
            except OSError:
                continue
            if matches_digest(cached, expected):
                return relative, cached
        url = f'{RELEASE_URL}/{OCR_VERSION}/opencodereview-{target}'
        try:
            with urlopen(url, timeout=60) as stream:
                data = read_asset(stream)
        except (OSError, HTTPException) as exc:
            raise ValueError(f'Required OCR {OCR_VERSION} download failed: {exc}. Supply --ocr-binary for offline installation.') from exc
    if not matches_digest(data, expected):
        raise ValueError(f'Required OCR {OCR_VERSION} asset failed SHA-256 verification for {target}')
    return relative, data


def probe_ocr(path):
    if not os.access(path, os.X_OK):
        raise ValueError(f'Required OCR executable is not runnable: {path}')
    try:
        result = subprocess.run([str(path), '--version'], cwd=path.parent, capture_output=True,
                                text=True, errors='replace', timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f'Required OCR executable could not start: {path}: {exc}') from exc
    if result.returncode != 0 or result.stdout.split()[:2] != ['open-code-review', OCR_VERSION]:
        raise ValueError(f'Required OCR executable did not report {OCR_VERSION}: {path}')
