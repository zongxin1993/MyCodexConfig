import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import install


class QualityInstallationTests(unittest.TestCase):
    def test_installed_engineering_and_architecture_commands_run_outside_source(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td).resolve()
            release = Path(install.install(home)['release'])
            for relative in ('scripts/check_architecture.py', 'scripts/evaluate_engineering.py'):
                with self.subTest(helper=relative):
                    command = subprocess.run([sys.executable, str(release / relative), '--help'],
                        cwd=home, capture_output=True, text=True, timeout=10)
                    self.assertEqual(command.returncode, 0, command.stderr)
            command = subprocess.run([sys.executable, '-m', 'workflow.traceability', '--help'],
                cwd=release, capture_output=True, text=True, timeout=10)
            self.assertEqual(command.returncode, 0, command.stderr)

    def test_installed_evaluator_and_environment_are_self_contained(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td).resolve(); original = home / '.codex'; original.mkdir()
            config = 'model="user-model"\n[features]\nhooks=true\n'
            (original / 'config.toml').write_text(config)
            (original / 'hooks.json').write_text('{"hooks":{}}')
            (original / 'auth.json').write_text('private-fixture-auth')
            result = install.install(home)
            release = Path(result['release'])
            for relative in ('workflow/environment.py', 'scripts/evaluate_workflow.py',
                             'scripts/validate_native.py', 'examples/workflow-evals.json',
                             'scripts/check_cpp_fixture.py', 'scripts/check_rust_fixture.py',
                             'scripts/check_rust_mutations.py',
                             'scripts/check_rust_semantic_evidence.py',
                             'skills/codex-cpp-workflow/SKILL.md'):
                self.assertTrue((release / relative).is_file(), relative)
            command = subprocess.run([sys.executable, str(release / 'scripts/evaluate_workflow.py'), '--help'],
                cwd=home, capture_output=True, text=True, timeout=10)
            self.assertEqual(command.returncode, 0, command.stderr)
            self.assertEqual((original / 'auth.json').read_text(), 'private-fixture-auth')
            self.assertEqual(json.loads((original / 'hooks.json').read_text()), {'hooks': {}})
            self.assertEqual(install.tomllib.loads((original / 'config.toml').read_text())['model'], 'user-model')
            relative = Path('skills/codex-quality-review/references/ocr-delegate.md')
            installed = home / '.codex' / relative
            self.assertEqual(installed.read_text(), (release / relative).read_text().replace('@RUNTIME@', str(release)))
            self.assertEqual(install.install(home)['status'], 'UNCHANGED')


if __name__ == '__main__': unittest.main()
