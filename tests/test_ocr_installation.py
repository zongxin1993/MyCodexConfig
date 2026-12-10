import contextlib
import hashlib
from http.client import IncompleteRead
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import URLError

import install
import setup_ocr


class OcrInstallationTests(unittest.TestCase):
    binary = b'#!/bin/sh\nprintf "%s\\n" "open-code-review v1.14.10 fixture"\n'

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = root / 'home with spaces'
        self.config = self.home / '.codex/config.toml'
        self.config.parent.mkdir(parents=True)
        self.original = b'model = "user-model"\n'
        self.config.write_bytes(self.original)
        self.source = root / 'offline-ocr'
        self.enterContext(patch.dict(setup_ocr.ASSET_SHA256, {
            'linux-amd64': hashlib.sha256(self.binary).hexdigest(),
        }))

    def invoke(self, *args):
        output = io.StringIO()
        argv = ['install.py', '--home', str(self.home), *args]
        with (patch.object(sys, 'argv', argv),
              patch.object(sys, 'platform', 'linux'),
              patch.object(setup_ocr.platform, 'machine', return_value='x86_64'),
              contextlib.redirect_stdout(output)):
            code = install.main()
        return code, json.loads(output.getvalue())

    def test_platform_assets(self):
        for system, machine, target in (
            ('darwin', 'arm64', 'darwin-arm64'), ('darwin', 'x86_64', 'darwin-amd64'),
            ('linux', 'aarch64', 'linux-arm64'), ('linux', 'x86_64', 'linux-amd64'),
        ):
            with self.subTest(system=system, machine=machine):
                self.assertEqual(setup_ocr.asset_target(system, machine), target)
        for system, machine in (('win32', 'AMD64'), ('linux', 'riscv64')):
            with self.subTest(system=system, machine=machine):
                with self.assertRaisesRegex(ValueError, 'supports macOS and Linux'):
                    setup_ocr.asset_target(system, machine)

    def test_default_downloads_then_reuses_managed_executable(self):
        with patch.object(setup_ocr, 'urlopen', return_value=io.BytesIO(self.binary)) as download:
            code, first = self.invoke()
            self.assertEqual(code, 0, first)
            self.assertEqual(first['status'], 'INSTALLED')
            code, second = self.invoke('--without-rust')
            self.assertEqual(code, 0, second)
            self.assertEqual(second['status'], 'UNCHANGED')
            download.assert_called_once_with(
                setup_ocr.RELEASE_URL + '/v1.14.10/opencodereview-linux-amd64', timeout=60)
        exe = Path(first['ocr']['path'])
        self.assertEqual(exe.read_bytes(), self.binary)
        self.assertTrue(exe.stat().st_mode & 0o100)
        release = Path(first['release'])
        metadata = json.loads((release / 'release.json').read_text())
        self.assertEqual(metadata['files']['bin/ocr'], hashlib.sha256(self.binary).hexdigest())
        installed = self.home / '.codex/skills/codex-quality-review/references/ocr-delegate.md'
        self.assertIn(str(exe), installed.read_text())
        exe.chmod(0o600)
        code, broken = self.invoke()
        self.assertEqual((code, broken['status']), (1, 'BLOCKED'))
        self.assertIn('not runnable', broken['reason'])

    def test_offline_file_and_rollback_do_not_download(self):
        self.source.write_bytes(self.binary)
        with patch.object(setup_ocr, 'urlopen', side_effect=AssertionError('unexpected network')):
            code, installed = self.invoke('--ocr-binary', str(self.source))
            self.assertEqual(code, 0, installed)
            code, rolled_back = self.invoke('--rollback', installed['backup'])
            self.assertEqual((code, rolled_back['status']), (0, 'ROLLED_BACK'))
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_download_and_invalid_asset_leave_configuration_intact(self):
        with patch.object(setup_ocr, 'urlopen', side_effect=URLError('offline')):
            code, result = self.invoke()
        self.assertEqual((code, result['status']), (1, 'BLOCKED'))
        self.assertIn('download failed', result['reason'])
        self.source.write_bytes(b'wrong release')
        code, result = self.invoke('--ocr-binary', str(self.source))
        self.assertEqual((code, result['status']), (1, 'BLOCKED'))
        self.assertIn('SHA-256', result['reason'])
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_truncated_http_response_is_reported_as_blocked(self):
        response = io.BytesIO()
        with (patch.object(response, 'read', side_effect=IncompleteRead(b'incomplete')),
              patch.object(setup_ocr, 'urlopen', return_value=response)):
            code, result = self.invoke()
        self.assertEqual((code, result['status']), (1, 'BLOCKED'))
        self.assertIn('download failed', result['reason'])
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_unreadable_cached_release_does_not_prevent_later_reuse(self):
        releases = self.home / '.local/share/mycodexconfig/releases'
        inaccessible = releases / ('0' * 20) / 'bin/ocr'
        unreadable = releases / ('1' * 20) / 'bin/ocr'
        verified = releases / ('2' * 20) / 'bin/ocr'
        for path in (inaccessible, unreadable, verified):
            path.parent.mkdir(parents=True)
            path.write_bytes(self.binary)
        original_lstat = Path.lstat
        original_open = Path.open

        def lstat_cached(path):
            if path == inaccessible:
                raise PermissionError('inaccessible cache directory fixture')
            return original_lstat(path)

        def open_cached(path, *args, **kwargs):
            if path == unreadable:
                raise PermissionError('unreadable fixture')
            return original_open(path, *args, **kwargs)

        with (patch.object(Path, 'lstat', lstat_cached),
              patch.object(Path, 'open', open_cached),
              patch.object(setup_ocr, 'urlopen', side_effect=AssertionError('unexpected network'))):
            code, result = self.invoke()
        self.assertEqual(code, 0, result)
        self.assertEqual(Path(result['ocr']['path']).read_bytes(), self.binary)

    def test_unstartable_verified_binary_prevents_configuration_change(self):
        data = b'#!/nonexistent-interpreter\n'
        self.source.write_bytes(data)
        with patch.dict(setup_ocr.ASSET_SHA256, {'linux-amd64': hashlib.sha256(data).hexdigest()}):
            code, result = self.invoke('--ocr-binary', str(self.source))
        self.assertEqual((code, result['status']), (1, 'BLOCKED'))
        self.assertIn('could not start', result['reason'])
        self.assertEqual(self.config.read_bytes(), self.original)
        releases = self.home / '.local/share/mycodexconfig/releases'
        self.assertEqual(list(releases.glob('*')), [])
