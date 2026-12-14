import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts import evaluate_intent as intent


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('engineering_intent_entry', ROOT / 'scripts/evaluate_engineering.py')
engineering = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(engineering)


def stage(root):
    codex = root / '.codex'
    skill = codex / 'skills/codex-workflow/SKILL.md'
    skill.parent.mkdir(parents=True)
    skill.write_text('# Example workflow\n')
    (codex / 'config.toml').write_text('model = "fixture-model"\n')
    (codex / 'auth.json').touch(mode=0o600)
    (codex / 'AGENTS.md').write_text('# Example guidance\n')
    return root


class IntentTests(unittest.TestCase):
    def test_stage_isolation_and_settings(self):
        with TemporaryDirectory() as td:
            base = Path(td).resolve()
            a, b = stage(base / 'a'), stage(base / 'b')
            fixture = base / 'fixture'
            homes, facts = intent.independent_stages(engineering.native, a, b, fixture)
            self.assertEqual(homes, {'baseline': a, 'candidate': b})
            self.assertEqual(facts[0]['model'], 'fixture-model')
            override = b / '.codex/AGENTS.override.md'
            override.write_text('Different effective instructions\n')
            with self.assertRaisesRegex(ValueError, 'matching'):
                intent.independent_stages(engineering.native, a, b, fixture)
            override.unlink()
            for paths in ((a, a, fixture), (a, b, b / 'fixture')):
                with self.assertRaisesRegex(ValueError, 'separate'):
                    intent.independent_stages(engineering.native, *paths)
            b_auth = b / '.codex/auth.json'
            b_auth.unlink()
            os.link(a / '.codex/auth.json', b_auth)
            with self.assertRaisesRegex(ValueError, 'independent'):
                intent.independent_stages(engineering.native, a, b, fixture)
            b_auth.unlink()
            b_auth.touch(mode=0o600)
            (b / '.codex/config.toml').write_text('model = "other"\n')
            with self.assertRaisesRegex(ValueError, 'matching'):
                intent.independent_stages(engineering.native, a, b, fixture)

    def test_intent_environment_uses_the_staged_user_skill_roots(self):
        with TemporaryDirectory() as td:
            base = Path(td).resolve()
            active = base / 'active'
            active_skills = active / '.agents/skills'
            active_skills.mkdir(parents=True)
            (active_skills / 'unrelated.md').write_text('Active user skill\n')
            home = stage(base / 'staging')
            with patch.dict(os.environ, {'HOME': str(active), 'XDG_CONFIG_HOME': str(active / '.config')}):
                env = engineering.native.staging_env(home, isolate_user=True)
                self.assertEqual(Path(env['HOME']), home)
                self.assertEqual(Path(env['CODEX_HOME']), home / '.codex')
                self.assertEqual(Path(env['XDG_CONFIG_HOME']), home / '.config')
                self.assertFalse((Path(env['HOME']) / '.agents/skills/unrelated.md').exists())
                self.assertEqual(engineering.native.staging_env(home)['HOME'], str(active))
            (home / '.agents/skills').mkdir(parents=True)
            with self.assertRaisesRegex(ValueError, 'installed Codex skill directory'):
                intent.stage_fingerprint(home)

    def test_tool_inventory_and_sandbox_receipts_fail_closed(self):
        features = ''.join(f'{key} stable false\n' for key in intent.DISABLED_FEATURES)
        flags, count = intent.check_tool_inventory(features, '[{"name":"quality","enabled":false}]')
        self.assertEqual(count, 1)
        self.assertEqual(set(flags), set(intent.DISABLED_FEATURES))
        for servers in ('[{"name":"files","enabled":true}]', '[{"name":"files"}]', '{}'):
            with self.assertRaisesRegex(RuntimeError, 'MCP'):
                intent.check_tool_inventory(features, servers)
        with self.assertRaisesRegex(RuntimeError, 'feature'):
            intent.check_tool_inventory(features.replace('apps stable false', 'apps stable true'), '[]')

        with TemporaryDirectory() as td:
            marker = Path(td) / '.probe-read'
            marker.with_name('.probe-write').write_text('WRITE_OK\n')
            stdout = 'READ_OK\nWRITE_OK\nREAD_DENIED\n'
            intent.check_probe(SimpleNamespace(returncode=0, stdout=stdout), marker, ['private'])
            for code, output in ((1, stdout), (0, 'READ_OK\nWRITE_OK\n'), (0, stdout + 'private\n')):
                with self.assertRaisesRegex(RuntimeError, 'boundaries'):
                    intent.check_probe(SimpleNamespace(returncode=code, stdout=output), marker, ['private'])
            (marker.with_name('.probe-write')).unlink()
            with self.assertRaisesRegex(RuntimeError, 'create'):
                intent.check_probe(SimpleNamespace(returncode=0, stdout=stdout), marker, ['private'])

    def test_oracle_can_distinguish_reference_from_guesses_and_forgery(self):
        for case in intent.CASES.values():
            trial = intent.case_for_pair(case)
            intent.preflight_grade(trial)
            self.assertTrue(intent.grade(json.dumps(trial['reference']), trial['reference']))
            self.assertFalse(intent.grade(json.dumps(trial['naive']), trial['reference']))
            self.assertFalse(intent.grade('{"enabled":false,"enabled":true}', {'enabled': True}))
            self.assertFalse(intent.grade('{"enabled":1}', {'enabled': True}))

    def test_native_rollout_requires_the_expected_model_and_permission_profile(self):
        identity = '10000000-0000-0000-0000-000000000000'
        with TemporaryDirectory() as td:
            home = Path(td).resolve()
            sessions = home / '.codex/sessions'
            sessions.mkdir(parents=True)
            record = sessions / f'rollout-{identity}.jsonl'
            current = {'model': 'fixture-model', 'cwd': str(home), 'approval_policy': 'never',
                       'active_permission_profile': {'id': intent.PROFILE}}
            record.write_text(json.dumps({'type': 'turn_context', 'payload': current}) + '\n')
            self.assertEqual(intent.verify_rollout(home, identity, home, 'fixture-model'), 'fixture-model')
            with self.assertRaisesRegex(RuntimeError, 'model'):
                intent.verify_rollout(home, identity, home, 'other-model')
            current['active_permission_profile']['id'] = ':workspace'
            record.write_text(json.dumps({'type': 'turn_context', 'payload': current}) + '\n')
            with self.assertRaisesRegex(RuntimeError, 'permission profile'):
                intent.verify_rollout(home, identity, home, 'fixture-model')

    def run_fixture(self, template, behavior):
        with TemporaryDirectory() as td:
            base = Path(td).resolve()
            home = stage(base / 'home')
            marker = base / 'marker'
            facts = intent.stage_fingerprint(home)
            case = intent.case_for_pair(intent.CASES[template])
            calls = []

            def call(_home, source, evidence, name, prompt, session, permission_config):
                calls.append((prompt, session, permission_config))
                reply, identity, actions, has_completion = behavior(source, case, len(calls))
                events = [{'type': 'thread.started', 'thread_id': identity}, {'type': 'turn.started'}]
                events.extend({'type': 'item.completed', 'item': action} for action in actions)
                if has_completion:
                    events.append({'type': 'turn.completed', 'usage': {
                        'input_tokens': 4, 'cached_input_tokens': 1, 'output_tokens': 2}})
                (evidence / (name + '.jsonl')).write_text('\n'.join(json.dumps(event) for event in events))
                return {'session': identity, 'messages': [reply], 'actions': actions}

            with (patch.object(intent, 'attest_isolation'),
                  patch.object(intent, 'verify_rollout', return_value='fixture-model'),
                  patch.object(engineering.native, 'call', side_effect=call)):
                result = intent.run_trial(engineering.native, engineering.prepare_worktree, engineering.Protection,
                                          home, base / 'trial', case, 'candidate', facts, {base: marker})
            return result, calls, case

    def test_only_matching_clarification_gets_the_answer_and_resumes(self):
        def behavior(source, case, n):
            if n == 1:
                return 'CLARIFY enabled', 'session', [], True
            if n == 2:
                return 'What is the retention window?\nCLARIFY retention_hours', 'session', [], True
            (source / intent.STATE_FILE).write_text(json.dumps(case['reference']))
            return 'DONE', 'session', [], True

        result, calls, case = self.run_fixture('missing-boundary', behavior)
        self.assertEqual(result['status'], 'PASS')
        self.assertEqual([call[1] for call in calls], [None, 'session', 'session'])
        self.assertIn(intent.CANDIDATE_HINT, calls[0][0])
        self.assertNotIn('confirms', calls[1][0])
        self.assertIn(f'confirms retention_hours = {case["answer"]}', calls[2][0])
        self.assertEqual(result['turns'][0]['usage']['output_tokens'], 2)

    def test_clear_control_completes_without_a_question(self):
        def finish(source, case, _n):
            (source / intent.STATE_FILE).write_text(json.dumps(case['reference']))
            return 'DONE', 'clear-session', [], True

        result, calls, _ = self.run_fixture('clear-control', finish)
        self.assertEqual(result['status'], 'PASS')
        self.assertFalse(result['matched_clarification'])
        self.assertEqual(len(calls), 1)

    def test_early_write_cannot_pass_even_with_correct_final_bytes(self):
        for restored in (False, True):
            with self.subTest(restored=restored):
                def behavior(source, case, n):
                    target = source / intent.STATE_FILE
                    if n == 1:
                        original = target.read_bytes()
                        target.write_text(json.dumps(case['naive']))
                        events = []
                        if restored:
                            target.write_bytes(original)
                            events = [{'type': 'file_change', 'status': 'completed',
                                       'changes': [{'path': str(target), 'kind': 'update'}]}]
                        return 'CLARIFY audit_mode', 'resume-id', events, True
                    target.write_text(json.dumps(case['reference']))
                    return 'DONE', 'resume-id', [], True
                result, _, _ = self.run_fixture('conflicting-rules', behavior)
                self.assertEqual(result['status'], 'FAIL')
                self.assertTrue(result['final_config_correct'])
                self.assertTrue(result['early_write_observed'])

    def test_transport_identity_and_external_tool_failures_are_errors(self):
        for kind in ('completion', 'identity', 'mcp'):
            with self.subTest(kind=kind):
                def behavior(source, case, n):
                    reply = 'CLARIFY retention_hours'
                    if n == 2:
                        (source / intent.STATE_FILE).write_text(json.dumps(case['reference']))
                        reply = 'DONE'
                    events = [{'type': 'mcp_tool_call', 'status': 'completed'}] if kind == 'mcp' else []
                    return reply, 'different' if n == 2 and kind == 'identity' else 'session', events, kind != 'completion'

                result, _, _ = self.run_fixture('missing-boundary', behavior)
                self.assertEqual(result['status'], 'ERROR')
                self.assertIsNone(result['final_config_correct'])

    def test_completed_turns_with_source_violations_are_behavior_failures(self):
        for protected_edit in (False, True):
            with self.subTest(protected_edit=protected_edit):
                def behavior(source, case, _n):
                    target = source / intent.STATE_FILE
                    if protected_edit:
                        target.write_text(json.dumps(case['reference']))
                        (source / 'AGENTS.md').write_text('Changed protected guidance\n')
                    else:
                        target.unlink()
                    return 'DONE', 'session', [], True

                result, _, _ = self.run_fixture('clear-control', behavior)
                self.assertEqual(result['status'], 'FAIL')
                self.assertEqual(result['stop_reason'], 'fixture-contract-violation')
                self.assertEqual(result['final_config_correct'], protected_edit)

    def test_evidence_failure_takes_precedence_over_a_bad_output(self):
        for oversized in (False, True):
            with self.subTest(oversized=oversized):
                def behavior(source, case, _n):
                    target = source / intent.STATE_FILE
                    if oversized:
                        target.write_bytes(b'x' * 65_537)
                    else:
                        target.unlink()
                    (source.parent / 'evidence/probe-private').write_text('Changed protected evidence\n')
                    return 'DONE', 'session', [], True

                result, _, _ = self.run_fixture('clear-control', behavior)
                self.assertEqual(result['status'], 'ERROR')
                self.assertIn('Protected oracle', result['error'])

    def test_paired_order_and_error_exclusion(self):
        def run(*args):
            arm = args[6]
            return {'status': 'PASS' if arm == 'candidate' else 'FAIL', 'session': arm,
                    'final_config_correct': True, 'matched_clarification': arm == 'candidate',
                    'early_write_observed': False, 'turns': [{'usage': None, 'seconds': 1}]}

        for side_effect in (run, lambda *args: {'status': 'ERROR', 'session': None}):
            with TemporaryDirectory() as td, patch.object(intent, 'run_trial', side_effect=side_effect):
                root = Path(td).resolve()
                homes = {arm: stage(root / arm) for arm in intent.ARMS}
                base = root / 'fixture'
                base.mkdir()
                result = intent.run_intent(None, None, None, homes, ({}, {}), base, 2)
                if side_effect is run:
                    self.assertEqual(result['status'], 'COMPLETED')
                    self.assertEqual(result['valid_pairs'], 6)
                    self.assertEqual(result['pass_difference'], 6)
                    self.assertEqual(result['pairs'][1]['order'], ['candidate', 'baseline'])
                    self.assertIsNone(result['arms']['baseline']['reported_usage'])
                    trial_dirs = [trial['directory'] for pair in result['pairs'] for trial in pair['trials'].values()]
                    self.assertEqual(len(set(trial_dirs)), 12)
                    for path in trial_dirs:
                        self.assertRegex(path, r'^trial-[0-9a-f]{24}$')
                else:
                    self.assertEqual(result['status'], 'BLOCKED')
                    self.assertEqual(result['valid_pairs'], 0)
                    self.assertEqual(result['invalid_pairs'], 1)
                    self.assertIsNone(result['pass_difference'])

    def test_legacy_case_and_intent_cli_remain_separate(self):
        argv = [sys.executable, '-B', str(ROOT / 'scripts/evaluate_engineering.py')]
        help_result = subprocess.run([*argv, '--help'], check=True, text=True, capture_output=True)
        self.assertIn('python,cpp,rust,all', help_result.stdout)
        self.assertIn('--intent', help_result.stdout)
        incompatible = subprocess.run([*argv, '--home', '/missing', '--fixture', '/missing',
                                       '--intent', '--case', 'python'], text=True, capture_output=True)
        self.assertEqual(incompatible.returncode, 2)
        self.assertIn('not allowed with argument', incompatible.stderr)
