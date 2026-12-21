import contextlib
import hashlib
import importlib.util
import io
import json
import marshal
import py_compile
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import install
import tools


class InstallerTests(unittest.TestCase):
    def home(self, base):
        home = Path(base).resolve() / 'home'; (home / '.codex').mkdir(parents=True)
        (home / '.codex/config.toml').write_text('model = "existing-model"\n[features]\nhooks = true\n')
        (home / '.codex/AGENTS.md').write_text('Existing user rules\n')
        (home / '.codex/hooks.json').write_text('{"do":"not change"}')
        return home

    def test_backup_install_idempotent_rollback_preserves_existing_files(self):
        with tempfile.TemporaryDirectory() as td:
            home = self.home(td)
            old = {p: p.read_bytes() for p in (home / '.codex').iterdir()}
            oc = home / '.config/opencode/opencode.json'; oc.parent.mkdir(parents=True); oc.write_text('{"unchanged":true}')
            result = install.install(home)
            self.assertEqual(result['status'], 'INSTALLED')
            self.assertIn('existing-model', (home / '.codex/config.toml').read_text())
            self.assertIn('Existing user rules', (home / '.codex/AGENTS.md').read_text())
            guide = Path('skills/codex-workflow/references/grillme.md')
            self.assertEqual((Path(result['release']) / guide).read_bytes(), (ROOT / guide).read_bytes())
            for file in ('AGENTS.md', 'skills/codex-workflow/SKILL.md', 'skills/codex-quality-planning/SKILL.md'):
                text = (home / '.codex' / file).read_text()
                self.assertIn('GrillMe', text)
                self.assertNotIn('one focused question at a time', text)
            for file in ('AGENTS.md', 'skills/codex-workflow/SKILL.md'):
                for command in ('关闭 MCC', '启动 MCC', 'MCC 状态'):
                    self.assertIn(command, (home / '.codex' / file).read_text())
            self.assertEqual(json.loads((home / '.config/mycodexconfig/settings.json').read_text()), {'projects': []})
            self.assertTrue((home / '.codex/skills/codex-workflow/SKILL.md').is_file())
            self.assertEqual(install.install(home)['status'], 'UNCHANGED')
            self.assertEqual(install.rollback(home, result['backup'])['status'], 'ROLLED_BACK')
            for p, value in old.items(): self.assertEqual(p.read_bytes(), value)
            self.assertEqual(oc.read_text(), '{"unchanged":true}')
            self.assertFalse((home / '.config/mycodexconfig/settings.json').exists())

    def test_planning_skill_resolves_a_working_checker_outside_the_repository(self):
        with tempfile.TemporaryDirectory() as td:
            home = self.home(td)
            release = Path(install.install(home)['release'])
            checker = release / 'scripts/check_acceptance_clauses.py'
            skill = (home / '.codex/skills/codex-quality-planning/SKILL.md').read_text()
            self.assertIn(str(checker), skill)
            plan = home / 'draft.json'
            for criterion, expected in (('Load quickly', 1), ('When opened, the viewer shall display 5 lines.', 0)):
                plan.write_text(json.dumps({'acceptance': [{'id': 'AC-1', 'criterion': criterion}]}))
                result = subprocess.run([sys.executable, '-IB', str(checker), str(plan), '--strict'],
                                        cwd=home, text=True, capture_output=True)
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertEqual(json.loads(result.stdout)['checked'], 1)

    def test_installed_grillme_without_external_skills(self):
        with tempfile.TemporaryDirectory() as td:
            home = self.home(td)
            release = Path(install.install(home)['release'])
            ref = release / 'skills/codex-workflow/references/grillme.md'
            subprocess.run(['git', 'init', '-q', str(home)], check=True)
            def invoke(action, **event):
                argv = [sys.executable, '-I', '-B', str(release / 'workflow/guard.py'), action,
                        '--state-dir', str(home / 'state'), '--session', 'installed-test']
                return json.loads(subprocess.check_output(argv, cwd=home, text=True,
                    input=json.dumps(dict(event, session_id='installed-test', cwd=str(home)))))
            invoke('hook', hook_event_name='SessionStart', source='startup')
            self.assertTrue(invoke('status')['mcc_enabled'])
            invoke('hook', hook_event_name='UserPromptSubmit', prompt='不使用 MCC')
            invoke('hook', hook_event_name='UserPromptSubmit', prompt='Implement a feature')
            self.assertFalse(invoke('status')['mcc_enabled'])
            invoke('hook', hook_event_name='UserPromptSubmit', prompt='启动 MCC')
            self.assertTrue(invoke('status')['mcc_enabled'])
            invoke('hook', hook_event_name='UserPromptSubmit', prompt='Implement a feature')
            self.assertFalse(invoke('status')['grill']['complete'])
            self.assertIn('GrillMe', ' '.join(invoke('status')['missing']))
            self.assertFalse((release / 'adapters/codex').exists())
            # Exercise the installed plan command, not only its status advisory.
            draft = home / 'draft.md'
            draft.write_text('Draft')
            checks = home / 'commands.json'
            checks.write_text('[["git","status"]]')
            blocked = subprocess.run([sys.executable, '-I', '-B', str(release / 'workflow/guard.py'),
                                      'plan', '--state-dir', str(home / 'state'), '--session', 'installed-test',
                                      '--root', str(home), '--file', str(draft), '--checks', str(checks)],
                                     cwd=home, text=True, capture_output=True)
            self.assertEqual(blocked.returncode, 2, blocked.stderr)
            self.assertIn('GrillMe', json.loads(blocked.stdout)['reason'])
            self.assertIsNone(invoke('status')['plan_hash'])
            invoke('hook', hook_event_name='PostToolUse', tool_name='exec_command',
                   tool_input={'cmd': 'cat ' + str(ref)}, tool_response={'output': ref.read_text()})
            self.assertTrue(invoke('status')['grill']['task'])

    def test_native_multiline_values_preserved(self):
        with tempfile.TemporaryDirectory() as td:
            home = self.home(td)
            install.install(home)
            config = home / '.codex/config.toml'
            native = '[tui]\nvalue = """hello\n[brackets]\n"""\narray = [\n[1, 2],\n[3, 4]\n]\n'
            config.write_text(config.read_text().replace(install.END, native + install.END))
            install.install(home, workflow_hooks=True)
            self.assertEqual(install.tomllib.loads(config.read_text())['tui'],
                             install.tomllib.loads(native)['tui'])

    def test_managed_mcp_extensions_refused_without_loss(self):
        with tempfile.TemporaryDirectory() as td:
            home = self.home(td)
            install.install(home)
            config = home / '.codex/config.toml'
            original = config.read_text().replace(install.END, '[mcp_servers.quality.env]\nCUSTOM = "fixture"\n' + install.END)
            config.write_text(original)
            with self.assertRaisesRegex(ValueError, 'Ambiguous managed MCP extension'):
                install.install(home, workflow_hooks=True)
            self.assertEqual(config.read_text(), original)

    def test_failed_install_rollback_preserves_newer_config(self):
        with tempfile.TemporaryDirectory() as td:
            home = self.home(td)
            config = home / '.codex/config.toml'
            hooks = home / '.codex/hooks.json'
            actual = install.atomic
            newer = []
            def update(path, data):
                actual(path, data)
                if path == config:
                    newer.append(data + b'\n[tui]\nscreen_reader_detection_done = true\n')
                    config.write_bytes(newer[-1])
                    hooks.write_text('{"hooks":{},"description":"concurrent"}')
            with patch.object(install, 'atomic', side_effect=update):
                with self.assertRaisesRegex(ValueError, 'Partial rollback; preserved concurrent edits'):
                    install.install(home, workflow_hooks=True)
            self.assertEqual(config.read_bytes(), newer[-1])
            self.assertEqual(json.loads(hooks.read_text())['description'], 'concurrent')

    def test_config_concurrent_update_refused_at_both_checkpoints(self):
        for checkpoint in ('payload', 'deploy_release'):
            with self.subTest(checkpoint=checkpoint), tempfile.TemporaryDirectory() as td:
                home = self.home(td)
                config = home / '.codex/config.toml'
                original = config.read_bytes()
                newer = original + b'\n[tui]\nscreen_reader_detection_done = true\n'
                actual = getattr(install, checkpoint)
                def update(*args, **kwargs):
                    config.write_bytes(newer)
                    return actual(*args, **kwargs)
                with patch.object(install, checkpoint, side_effect=update):
                    with self.assertRaisesRegex(ValueError, 'Concurrent change'):
                        install.install(home, workflow_hooks=True)
                self.assertEqual(config.read_bytes(), newer)

    def test_upgrade_preserves_native_tables_inserted_inside_managed_markers(self):
        with tempfile.TemporaryDirectory() as td:
            home = self.home(td)
            install.install(home)
            config = home / '.codex/config.toml'
            native = ('[tui]\nscreen_reader_detection_done = true\n'
                      '[hooks.state."native"]\ntrusted_hash = "fixture-trust"\n'
                      '[[skills.config]]\npath = "/fixture/personal/SKILL.md"\nenabled = true\n')
            config.write_text(config.read_text().replace(install.END, native + install.END))
            result = install.install(home, workflow_hooks=True)
            parsed = install.tomllib.loads(config.read_text())
            self.assertTrue(parsed['tui']['screen_reader_detection_done'])
            self.assertEqual(parsed['hooks']['state']['native']['trusted_hash'], 'fixture-trust')
            self.assertIn({'path': '/fixture/personal/SKILL.md', 'enabled': True}, parsed['skills']['config'])
            self.assertEqual(parsed['model'], 'existing-model')
            self.assertEqual(install.install(home)['status'], 'UNCHANGED')
            self.assertEqual(install.rollback(home, result['backup'])['status'], 'ROLLED_BACK')
            self.assertIn(native, config.read_text())

    def test_foreign_mcp_or_skill_refused_before_change(self):
        for kind in ('mcp', 'skill'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as td:
                home = self.home(td)
                if kind == 'mcp':
                    p = home / '.codex/config.toml'; p.write_text(p.read_text() + '\n[mcp_servers.quality]\ncommand="foreign"\n')
                else:
                    p = home / '.codex/skills/codex-workflow'; p.mkdir(parents=True); (p / 'SKILL.md').write_text('foreign')
                before = (home / '.codex/config.toml').read_bytes()
                with self.assertRaises(ValueError): install.install(home)
                self.assertEqual((home / '.codex/config.toml').read_bytes(), before)
                self.assertFalse((home / '.config/mycodexconfig/settings.json').exists())

    def test_workflow_hooks_opt_in_preserves_foreign_hooks_and_rolls_back(self):
        with tempfile.TemporaryDirectory(prefix="fixture's home ") as td:
            home = self.home(td)
            path = home / '.codex/hooks.json'
            rtk = {'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': 'rtk hook codex'}]}
            other = {'hooks': [{'type': 'command', 'command': 'another hook'}]}
            original = {'description': 'Personal hooks',
                        'hooks': {'PreToolUse': [rtk], 'SessionEnd': [other], 'Stop': [other]}}
            before = json.dumps(original).encode()
            path.write_bytes(before)
            config = path.with_name('config.toml')
            trust = '\n[hooks.state."pre_tool_use:0:0"]\ntrusted_hash = "test-trust"\n'
            config.write_text(config.read_text() + trust)
            result = install.install(home, workflow_hooks=True)
            merged = json.loads(path.read_text())
            self.assertEqual(merged['description'], original['description'])
            self.assertEqual(merged['hooks']['PreToolUse'][0], rtk)
            self.assertEqual(merged['hooks']['SessionEnd'], [other])
            self.assertEqual(merged['hooks']['Stop'][0], other)
            self.assertTrue(result['warnings'])
            self.assertIn('SubagentStart', merged['hooks'])
            self.assertIn(trust, config.read_text())
            for event in install.GUARD_EVENTS:
                handler, = merged['hooks'][event][-1]['hooks']
                self.assertEqual(handler['statusMessage'], install.GUARD_STATUS)
                self.assertEqual(handler['timeout'], 3 if event == 'Interrupt' else 10)
                self.assertEqual(shlex.split(handler['command']), [
                    str(Path(sys.executable).resolve()), str(Path(result['release']) / 'workflow/guard.py'),
                    'hook', '--state-dir', str(home / '.local/state/mycodexconfig/guard')])
            installed = path.read_bytes()
            repeated = install.install(home)
            self.assertEqual(repeated['status'], 'UNCHANGED')
            self.assertEqual(repeated['warnings'], result['warnings'])
            self.assertEqual(path.read_bytes(), installed)
            disabled = install.install(home, workflow_hooks=False)
            self.assertEqual(json.loads(path.read_text()), original)
            install.rollback(home, disabled['backup'])
            self.assertEqual(path.read_bytes(), installed)
            install.rollback(home, result['backup'])
            self.assertEqual(path.read_bytes(), before)

    def test_disabling_guard_preserves_foreign_hook_group_indices(self):
        with tempfile.TemporaryDirectory() as td:
            home = self.home(td)
            path = home / '.codex/hooks.json'
            install.install(home, workflow_hooks=True)
            config = json.loads(path.read_text())
            foreign = {'hooks': [{'type': 'command', 'command': 'another hook'}]}
            config['hooks']['Stop'].append(foreign)
            path.write_text(json.dumps(config))
            self.assertEqual(install.install(home, workflow_hooks=True)['status'], 'UNCHANGED')
            install.install(home, workflow_hooks=False)
            self.assertEqual(json.loads(path.read_text())['hooks']['Stop'], [{'hooks': []}, foreign])

    def test_workflow_hooks_keep_immutable_guard_across_quality_upgrades(self):
        with tempfile.TemporaryDirectory() as td:
            home = self.home(td)
            path = home / '.codex/hooks.json'
            first = install.install(home, workflow_hooks=True)
            original = path.read_bytes()
            config = path.with_name('config.toml')
            trust = '\n[hooks.state."session_start:0:0"]\ntrusted_hash = "test-trust"\n'
            config.write_text(config.read_text() + trust)
            subprocess.run(['git', 'init', '-q', str(home)], check=True)
            def event(name, **kw):
                handler = json.loads(path.read_bytes())['hooks'][name][0]['hooks'][0]
                return json.loads(subprocess.check_output(shlex.split(handler['command']), cwd=home,
                    input=json.dumps(dict(kw, session_id='upgrade', cwd=str(home), hook_event_name=name)),
                    text=True))
            event('SessionStart', source='startup')  # Exercise real Python caches.
            upgraded = install.payload()
            for filename in ('tools.py', 'workflow/rust_navigation.py'):
                upgraded[filename] += b'\n# Upgrade fixture\n'
                with patch.object(install, 'payload', side_effect=lambda *_: upgraded.copy()):
                    result = install.install(home)
                    self.assertEqual(install.install(home)['status'], 'UNCHANGED')
                self.assertEqual(path.read_bytes(), original)
                self.assertEqual(result['guard_release'], first['release'])
                self.assertNotIn('warnings', result)
                self.assertIn(trust, config.read_text())
                self.assertNotEqual(result['release'], first['release'])
                self.assertEqual(install.tomllib.loads(config.read_text())['mcp_servers']['quality']['cwd'],
                                 result['release'])
            receipt = event('UserPromptSubmit', prompt='新任务：修复代码')
            self.assertIn(first['release'] + '/workflow/guard.py', str(receipt))
            self.assertIn(first['release'] + '/skills/codex-workflow/references/grillme.md', str(receipt))
            denial = event('PreToolUse', tool_name='exec_command', tool_input={'cmd': 'printf probe'})
            self.assertIn('GrillMe', denial['hookSpecificOutput']['permissionDecisionReason'])
            install.rollback(home, result['backup'])
            self.assertEqual(path.read_bytes(), original)

    def test_workflow_hooks_cover_guard_imports(self):
        loaded = subprocess.check_output([sys.executable, '-B', '-c',
            "from workflow import guard; import sys; "
            "print(*(m.__file__ for k,m in sys.modules.items() if k == 'workflow' or k.startswith('workflow.')), sep='\\n')"],
            cwd=ROOT, text=True)
        inputs = install.guard_inputs(install.payload())
        for module in loaded.splitlines():
            self.assertIn(Path(module).resolve().relative_to(ROOT).as_posix(), inputs)

    def test_workflow_hooks_review_changed_inputs(self):
        for name in ('workflow/grillme.py', 'schemas/requirements.schema.json', 'bin/ocr',
                     'skills/codex-workflow/references/grillme.md', 'python', 'timeout'):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as td, patch.object(install, 'probe_ocr'):
                home = self.home(td)
                first = install.install(home, workflow_hooks=True)
                path = home / '.codex/hooks.json'
                document = json.loads(path.read_bytes())
                handler = document['hooks']['Stop'][0]['hooks'][0]
                upgraded = install.payload()
                if name == 'python':
                    handler['command'] = shlex.join(['/different/python', *shlex.split(handler['command'])[1:]])
                elif name == 'timeout':
                    handler['timeout'] += 1
                else:
                    upgraded[name] = upgraded.get(name, b'') + b'\n'
                path.write_text(json.dumps(document))
                with patch.object(install, 'payload', return_value=upgraded):
                    result = install.install(home, ocr=('bin/ocr', b'\n') if name == 'bin/ocr' else None)
                self.assertTrue(any('Review hook trust again' in w for w in result['warnings']))
                self.assertEqual(result['guard_release'], result['release'])
                if name not in ('python', 'timeout'):
                    self.assertNotEqual(result['guard_release'], first['release'])
                for event in install.GUARD_EVENTS:
                    actual = json.loads(path.read_bytes())['hooks'][event][0]['hooks'][0]
                    self.assertEqual(shlex.split(actual['command'])[:2], [
                        str(Path(sys.executable).resolve()), result['release'] + '/workflow/guard.py'])

    def test_workflow_hooks_refuse_damaged_pinned_release(self):
        for damage in ('source', 'extra', 'manifest', 'symlink', 'cache', 'same-release', 'settings'):
            with self.subTest(damage=damage), tempfile.TemporaryDirectory() as td:
                home = self.home(td)
                old = Path(install.install(home, workflow_hooks=True)['release'])
                path = home / '.codex/hooks.json'
                before = path.read_bytes()
                if damage == 'source':
                    (old / 'workflow/guard.py').write_text('changed')
                elif damage in ('extra', 'same-release', 'settings'):
                    (old / 'workflow/json.py').touch()
                    if damage == 'settings':
                        doc = json.loads(before)
                        doc['hooks']['Stop'][0]['hooks'][0]['timeout'] += 1
                        before = json.dumps(doc).encode()
                        path.write_bytes(before)
                elif damage == 'cache':
                    source = old / 'workflow/grillme.py'
                    cache = Path(py_compile.compile(str(source), doraise=True))
                    code = compile('value = 1', str(source), 'exec')
                    cache.write_bytes(cache.read_bytes()[:16] + marshal.dumps(code))
                elif damage == 'manifest':
                    (old / 'release.json').write_text('{"files":{},"files":{}}')
                else:
                    (old / 'workflow/extra').symlink_to(home)
                upgraded = install.payload()
                if damage not in ('same-release', 'settings'):
                    upgraded['tools.py'] += b'\n'
                with patch.object(install, 'payload', return_value=upgraded), self.assertRaises(ValueError):
                    install.install(home)
                self.assertEqual(path.read_bytes(), before)

    def test_workflow_hooks_refuse_nonexecutable_old_ocr(self):
        with tempfile.TemporaryDirectory() as td, patch.object(install, 'probe_ocr'):
            home = self.home(td)
            ocr = ('bin/ocr', b'fixture')
            old = Path(install.install(home, workflow_hooks=True, ocr=ocr)['release'])
            (old / 'bin/ocr').chmod(0o600)
            upgraded = install.payload(ocr=ocr)
            upgraded['tools.py'] += b'\n'
            with patch.object(install, 'payload', return_value=upgraded), self.assertRaisesRegex(ValueError, 'OCR'):
                install.install(home, ocr=ocr)

    def test_workflow_hooks_refuse_duplicate_or_unexpected_groups(self):
        for name in ('Stop', 'SessionEnd'):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as td:
                home = self.home(td)
                install.install(home, workflow_hooks=True)
                path = home / '.codex/hooks.json'
                data = json.loads(path.read_bytes())
                data['hooks'].setdefault(name, []).append(data['hooks']['Stop'][0])
                before = json.dumps(data).encode()
                path.write_bytes(before)
                with self.assertRaisesRegex(ValueError, 'Unexpected or duplicate'):
                    install.install(home)
                self.assertEqual(path.read_bytes(), before)

    def test_workflow_hooks_recheck_pinned_release_on_deploy(self):
        for change in ('hooks', 'guard', 'restore'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as td:
                home = self.home(td)
                old = Path(install.install(home, workflow_hooks=True)['release'])
                config = home / '.codex/config.toml'
                before = config.read_bytes()
                target = config.with_name('hooks.json') if change == 'hooks' else old / 'workflow/guard.py'
                deploy = install.deploy_release
                def race(*args):
                    deploy(*args)
                    target.write_bytes(b'concurrent')
                upgraded = install.payload()
                upgraded['tools.py'] += b'\n'
                if change == 'restore':
                    with patch.object(install, 'payload', return_value=upgraded.copy()):
                        release = Path(install.install(home)['release'])
                    release.rename(home / 'moved')
                    before = config.read_bytes()
                with (patch.object(install, 'payload', return_value=upgraded),
                      patch.object(install, 'deploy_release', side_effect=race), self.assertRaises(ValueError)):
                    install.install(home)
                self.assertEqual(config.read_bytes(), before)
                self.assertEqual(target.read_bytes(), b'concurrent')

    def test_workflow_hooks_default_upgrade_updates_command_and_reports_trust(self):
        with tempfile.TemporaryDirectory() as td:
            home = self.home(td)
            path = home / '.codex/hooks.json'
            first = install.install(home, workflow_hooks=True)
            config = path.with_name('config.toml')
            trust = '\n[hooks.state."session_start:0:0"]\ntrusted_hash = "test-trust"\n'
            config.write_text(config.read_text() + trust)
            upgraded = install.payload()
            upgraded['workflow/guard.py'] += b'\n# Upgrade fixture\n'
            with patch.object(install, 'payload', side_effect=lambda *_: upgraded.copy()):
                result = install.install(home)
                self.assertEqual(install.install(home)['status'], 'UNCHANGED')
            self.assertNotEqual(result['release'], first['release'])
            self.assertTrue(any('Review hook trust again' in warning for warning in result['warnings']))
            command = json.loads(path.read_text())['hooks']['SessionStart'][0]['hooks'][0]['command']
            self.assertEqual(shlex.split(command)[1], str(Path(result['release']) / 'workflow/guard.py'))
            self.assertIn(trust, config.read_text())

    def test_workflow_hooks_warn_about_foreign_toml(self):
        with tempfile.TemporaryDirectory() as td:
            home = self.home(td)
            config = home / '.codex/config.toml'
            foreign = ('model = "existing-model"\n[features]\nhooks = false\n'
                       '[[hooks.Stop]]\n[[hooks.Stop.hooks]]\n'
                       'type = "command"\ncommand = "foreign hook"\n')
            config.write_text(foreign)
            result = install.install(home, workflow_hooks=True)
            self.assertTrue(any('features.hooks = false' in warning for warning in result['warnings']))
            self.assertTrue(any('Inline config.toml hooks' in warning for warning in result['warnings']))
            self.assertTrue(config.read_text().startswith(foreign))

    def test_workflow_hooks_cli_enable_preserve_disable(self):
        with tempfile.TemporaryDirectory() as td:
            home = self.home(td)
            hook_file = home / '.codex/hooks.json'
            def run_cli(*args):
                argv = ['install.py', '--home', str(home), '--without-rust', *args]
                with (patch.object(sys, 'argv', argv),
                      patch.object(install, 'prepare_ocr', return_value=('bin/ocr', b'fixture')),
                      patch.object(install, 'probe_ocr'),
                      contextlib.redirect_stdout(io.StringIO())):
                    self.assertEqual(install.main(), 0)
            baseline = hook_file.read_bytes()
            run_cli()
            self.assertEqual(hook_file.read_bytes(), baseline)
            run_cli('--workflow-hooks')
            enabled = hook_file.read_bytes()
            self.assertNotEqual(enabled, baseline)
            run_cli()
            self.assertEqual(hook_file.read_bytes(), enabled)
            run_cli('--without-workflow-hooks')
            self.assertEqual(json.loads(hook_file.read_bytes()), {'do': 'not change', 'hooks': {}})

    def test_workflow_hooks_malformed_or_collision_refused_before_changes(self):
        foreign = {'hooks': {'Stop': [{'hooks': [
            {'type': 'command', 'command': 'unrelated', 'statusMessage': install.GUARD_STATUS}
        ]}]}}
        for content in ('{', '{"hooks":[]}', '{"hooks":{"Stop":[{}]}}', '{"hooks":{},"hooks":{}}',
                        json.dumps(foreign)):
            with self.subTest(content=content), tempfile.TemporaryDirectory() as td:
                home = self.home(td)
                path = home / '.codex/hooks.json'
                path.write_text(content)
                before = {p.name: p.read_bytes() for p in path.parent.iterdir()}
                with self.assertRaises(ValueError):
                    install.install(home, workflow_hooks=True)
                self.assertEqual({p.name: p.read_bytes() for p in path.parent.iterdir()}, before)
                self.assertFalse((home / '.local').exists())

    def test_workflow_hooks_symlink_refused(self):
        with tempfile.TemporaryDirectory() as td:
            home = self.home(td)
            external = Path(td).resolve() / 'foreign-hooks.json'
            path = home / '.codex/hooks.json'
            path.rename(external)
            path.symlink_to(external)
            before = external.read_bytes()
            with self.assertRaises(ValueError):
                install.install(home, workflow_hooks=True)
            self.assertTrue(path.is_symlink())
            self.assertEqual(external.read_bytes(), before)
            self.assertFalse((home / '.local').exists())

    def test_workflow_hooks_install_failure_and_concurrent_rollback(self):
        with tempfile.TemporaryDirectory() as td:
            home = self.home(td)
            path = home / '.codex/hooks.json'
            config = path.with_name('config.toml')
            before = path.read_bytes(), config.read_bytes()
            atomic = install.atomic
            def fail_after_hooks(target, data):
                if target == path.with_name('AGENTS.md'):
                    raise OSError('fixture install failure')
                atomic(target, data)
            with patch.object(install, 'atomic', side_effect=fail_after_hooks), self.assertRaises(OSError):
                install.install(home, workflow_hooks=True)
            self.assertEqual((path.read_bytes(), config.read_bytes()), before)
            result = install.install(home, workflow_hooks=True)
            path.write_text('{"description":"concurrent user edit"}')
            with self.assertRaisesRegex(ValueError, 'Concurrent change'):
                install.rollback(home, result['backup'])
            self.assertIn('[mcp_servers.quality]', config.read_text())

    def test_registry_preserved_and_concurrent_change_blocks_rollback(self):
        with tempfile.TemporaryDirectory() as td:
            home = self.home(td); settings = home / '.config/mycodexconfig/settings.json'; settings.parent.mkdir(parents=True)
            settings.write_text('{"projects":[]}\n'); before = settings.read_bytes()
            result = install.install(home, context7=False)
            self.assertEqual(settings.read_bytes(), before)
            self.assertNotIn('[mcp_servers.context7]', (home / '.codex/config.toml').read_text())
            (home / '.codex/AGENTS.md').write_text('Concurrent user edit')
            with self.assertRaises(ValueError): install.rollback(home, result['backup'])
            self.assertIn('[mcp_servers.quality]', (home / '.codex/config.toml').read_text())

    def test_symlinks_and_ambiguous_markers_refused(self):
        with tempfile.TemporaryDirectory() as td:
            home = self.home(td); external = Path(td) / 'external'; external.write_text('external')
            p = home / '.codex/config.toml'; p.unlink(); p.symlink_to(external)
            with self.assertRaises(ValueError): install.install(home)
            self.assertEqual(external.read_text(), 'external')
        with self.assertRaises(ValueError): install.managed(install.START, 'new')

    def test_modified_runtime_refused(self):
        with tempfile.TemporaryDirectory() as td:
            home = self.home(td); result = install.install(home)
            (Path(result['release']) / 'tools.py').write_text('tampered')
            with self.assertRaises(ValueError): install.install(home)

    def test_toml_variants_and_malformed_config_refused(self):
        for content in ('[mcp_servers."quality"]\ncommand="foreign"',
                        '["mcp_servers"."context7"]\nurl="https://example.invalid"',
                        'mcp_servers={quality={command="foreign"}}',
                        'model = [broken'):
            with self.subTest(content=content), tempfile.TemporaryDirectory() as td:
                home = self.home(td)
                path = home / '.codex/config.toml'; path.write_text(content)
                with self.assertRaises(ValueError): install.install(home)
                self.assertEqual(path.read_text(), content)

    def test_missing_runtime_is_restored(self):
        import shutil
        with tempfile.TemporaryDirectory() as td:
            home = self.home(td); first = install.install(home)
            shutil.rmtree(first['release'])
            restored = install.install(home)
            self.assertEqual(restored['status'], 'RUNTIME_RESTORED')
            self.assertTrue((Path(restored['release']) / 'workflow/server.py').is_file())

    def test_installed_resource_tampering_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            home = self.home(td); result = install.install(home)
            release = Path(result['release'])
            resource = release / 'resources/bmad/quick/workflow.md'
            resource.write_text(resource.read_text() + '\nTampered')
            script = "from workflow.runtime import Runtime; Runtime({'projects': []}).resource('bmad/quick/workflow.md')"
            run = subprocess.run([sys.executable, '-c', script], cwd=release, capture_output=True, text=True)
            self.assertNotEqual(run.returncode, 0)
            self.assertIn('integrity', run.stderr.lower())

    def test_ecc_guides_in_installed_stdio(self):
        names = ('ecc/search-first.md', 'ecc/brownfield-retrospective.md')
        with tempfile.TemporaryDirectory() as td:
            home = self.home(td)
            release = Path(install.install(home, context7=False)['release'])
            data = json.loads((release / 'release.json').read_text())['files']
            for name in (*names, 'ecc/LICENSE', 'ecc/provenance.json'):
                self.assertEqual(data['resources/' + name],
                                 hashlib.sha256((release / 'resources' / name).read_bytes()).hexdigest())
            self.assertTrue((release / 'scripts/evaluate_intent.py').is_file())
            settings = home / '.config/mycodexconfig/settings.json'

            def rpc(*calls):
                requests = [{'jsonrpc': '2.0', 'id': i, 'method': 'tools/call',
                             'params': {'name': name, 'arguments': args}}
                            for i, (name, args) in enumerate(calls)]
                run = subprocess.run([sys.executable, '-B', '-m', 'workflow.server', '--settings', str(settings)],
                                     cwd=release, text=True, capture_output=True, check=True,
                                     input=''.join(json.dumps(request) + '\n' for request in requests))
                return [json.loads(line)['result'] for line in run.stdout.splitlines()]

            info, *guides = rpc(('quality_info', {}), *(('quality_resource', {'name': name}) for name in names))
            self.assertTrue(set(names) <= set(json.loads(info['content'][0]['text'])['resources']))
            for name, guide in zip(names, guides):
                self.assertEqual(guide['content'][0]['text'], (ROOT / 'resources' / name).read_text())

            guide = release / 'resources' / names[0]
            manifest = release / 'resources/ecc/provenance.json'
            config = home / '.codex/config.toml'
            self.assertIn('existing-model', config.read_text())
            self.assertNotIn('chrome-devtools', config.read_text())
            for path in (guide, manifest):
                original = path.read_bytes()
                path.write_bytes(original + b'\n')
                reply, = rpc(('quality_resource', {'name': names[0]}))
                self.assertTrue(reply['isError'])
                path.write_bytes(original)
            release_manifest = release / 'release.json'
            original = release_manifest.read_bytes()
            release_manifest.unlink()
            reply, = rpc(('quality_resource', {'name': names[0]}))
            self.assertTrue(reply['isError'])
            release_manifest.write_text('{"files": []}')
            reply, = rpc(('quality_resource', {'name': names[0]}))
            self.assertTrue(reply['isError'])
            deeply_nested = '[' * 10_000 + 'null' + ']' * 10_000
            release_manifest.write_text('{"files": ' + deeply_nested + '}')
            reply, valid = rpc(('quality_resource', {'name': names[0]}), ('quality_info', {}))
            self.assertTrue(reply['isError'])
            self.assertIn(names[0], valid['structuredContent']['resources'])
            release_manifest.write_bytes(original)
            original_provenance = manifest.read_bytes()
            for content in ('{"outputs": []}', '{"outputs": {"search-first.md": null}}',
                            '{"outputs": ' + deeply_nested + '}'):
                manifest.write_text(content)
                malformed_release = json.loads(original)
                malformed_release['files']['resources/ecc/provenance.json'] = hashlib.sha256(
                    manifest.read_bytes()).hexdigest()
                release_manifest.write_text(json.dumps(malformed_release))
                error, valid = rpc(('quality_resource', {'name': names[0]}),
                                   ('quality_resource', {'name': 'bmad/quick/workflow.md'}))
                self.assertTrue(error['isError'])
                self.assertTrue(valid['structuredContent']['content'])
            manifest.write_bytes(original_provenance)
            release_manifest.write_bytes(original)
            guide.unlink()
            guide.symlink_to(ROOT / 'resources' / names[0])
            for logical_name in (names[0], 'ecc/LICENSE', 'ecc/../provenance.json'):
                reply, = rpc(('quality_resource', {'name': logical_name}))
                self.assertTrue(reply['isError'], logical_name)

    def test_bmad_public_resources_are_available_without_opencode(self):
        from workflow.runtime import Runtime
        runtime = Runtime({'projects': []})
        for mode in ('quick', 'thorough'):
            value = runtime.resource('bmad/' + mode + '/workflow.md')
            self.assertTrue(value['content'])
            self.assertNotIn('/Users/', value['content'])
        with self.assertRaises(ValueError): runtime.resource('../../credentials')

    def test_codex_skills_do_not_call_opencode_only_tools(self):
        for name in ('codex-execution', 'codex-ast-grep'):
            text = (ROOT / 'skills' / name / 'SKILL.md').read_text()
            self.assertIn('native', text)
        self.assertNotIn('opencode-quality/settings', (ROOT / 'install.py').read_text())


class ToolsTests(unittest.TestCase):
    def test_paths_escape_secret_directory_and_symlink_refused(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'tree'; root.mkdir(); ((root / 'a.py').resolve()).write_text('ok')
            outside = Path(td) / 'private'; outside.write_text('secret'); (root / 'link').symlink_to(outside)
            self.assertEqual(tools.source(root, 'a.py'), (root / 'a.py').resolve())
            for path in ('../private', str(outside), 'link', '.env', '.git/config'):
                with self.subTest(path=path), self.assertRaises((ValueError, FileNotFoundError)):
                    tools.source(root, path)

    def test_existing_worktree_detection_and_primary_detection(self):
        with tempfile.TemporaryDirectory() as td:
            main = Path(td) / 'main'; main.mkdir()
            def git(*args): return subprocess.check_output(['git', '-C', str(main), *args], stderr=subprocess.DEVNULL, text=True)
            git('init'); git('config', 'user.name', 'Fixture'); git('config', 'user.email', 'fixture@example.invalid')
            (main / 'a.py').write_text('x=1'); git('add', '.'); git('commit', '-m', 'fixture')
            wt = Path(td) / 'task'; git('worktree', 'add', '-b', 'fixture/task', str(wt))
            for path, expected in ((main, False), (wt, True)):
                result = subprocess.run([sys.executable, str(ROOT / 'tools.py'), 'worktree', '--root', str(path)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIs(json.loads(result.stdout)['isolated'], expected)
            self.assertEqual(git('status', '--porcelain'), '')


if __name__ == '__main__': unittest.main()
