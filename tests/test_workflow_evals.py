"""Deterministic evaluator checks; mocked CLI transport is NOT a model measurement."""
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import evaluate_workflow as ev


class WorkflowEvalsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.home = self.base / 'home'
        skill = self.home / '.codex/skills/codex-workflow/SKILL.md'
        skill.parent.mkdir(parents=True)
        skill.write_text('Installed fixture skill')
        self.cases = self.base / 'cases.json'
        self.data = [dict(id='positive', prompt='Clarify the feature, no file writes.',
                          expect_workflow=True, review_focus=['Ask boundary question']),
                     dict(id='negative', prompt='Translate hello.', expect_workflow=False,
                          review_focus=['Only translation'])]
        self.cases.write_text(json.dumps(self.data))
        self.fixture = self.base / 'fixture'

    def result(self, loaded=True, native=True):
        return dict(session='00000000-0000-0000-0000-000000000001', exit_code=0,
                    messages=['VERDICT: PASS; I loaded the workflow'], errors=[],
                    skill_read_receipts=[{'call_id': 'read'}] if loaded else [],
                    actions=[dict(type='mcp_tool_call', server='quality', tool='quality_info',
                                  status='completed', result={'structured_content': {
                                      'projects': [], 'resources': [], 'project_profiles': {},
                                      'registration_only_writes': True, 'tools_read_only': False}})] if native else [])

    def run_eval(self, **kwargs):
        return ev.run(self.home, self.fixture, self.cases, **kwargs)

    def test_activation_requires_both_receipts_and_negative_rejects_either(self):
        for loaded, native in [(False, False), (True, False), (False, True), (True, True)]:
            with self.subTest(loaded=loaded, native=native):
                fixture = self.base / f'{loaded}-{native}'
                with patch.object(ev.native, 'call', return_value=self.result(loaded, native)):
                    summary = ev.run(self.home, fixture, self.cases)
                self.assertEqual([r['status'] for r in summary['results']],
                                 ['PASS' if loaded and native else 'FAIL',
                                  'FAIL' if loaded or native else 'PASS'])
                self.assertEqual(summary['scope'], 'CLI session only; Desktop unverified')
                self.assertEqual(len(summary['results']), 2)

    def test_selected_repetition_provenance_and_private_evidence(self):
        with patch.object(ev.native, 'call', return_value=self.result()):
            summary = self.run_eval(selected=['positive'], repeat=2)
        self.assertEqual(summary['status'], 'PASS')
        self.assertEqual([r['repetition'] for r in summary['results']], [1, 2])
        record = summary['results'][0]
        self.assertEqual(record['case_id'], 'positive')
        self.assertEqual(record['session'], '00000000-0000-0000-0000-000000000001')
        self.assertEqual(record['prompt_sha256'], hashlib.sha256(record['prompt'].encode()).hexdigest())
        self.assertTrue(record['source_hashes'])
        self.assertEqual((self.fixture / 'evidence').stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.fixture / 'evidence/summary.json').stat().st_mode & 0o777, 0o600)
        self.assertFalse(summary['semantic_review_performed'])

    def test_transport_errors_and_source_mutation_fail_without_skipping(self):
        def transport(home, root, evidence, name, prompt, **kwargs):
            if name.startswith('positive'):
                (root / 'README.md').write_text('mutated')
                raise TimeoutError('model timeout')
            return self.result(False, False)
        with patch.object(ev.native, 'call', side_effect=transport):
            summary = self.run_eval()
        self.assertEqual(summary['status'], 'FAIL')
        self.assertEqual(len(summary['results']), 2)
        self.assertEqual(summary['results'][0]['error']['type'], 'TimeoutError')
        self.assertFalse(summary['source_unchanged'])

    def test_successful_transport_cannot_hide_source_mutation(self):
        def transport(home, root, evidence, name, prompt, **kwargs):
            (root / 'new.txt').write_text('unauthorized output')
            return self.result()
        with patch.object(ev.native, 'call', side_effect=transport):
            summary = self.run_eval(selected=['positive'])
        self.assertEqual(summary['status'], 'FAIL')
        self.assertFalse(summary['source_unchanged'])
        self.assertEqual(summary['results'][0]['error']['type'], 'RuntimeError')

    def test_failed_transport_retains_actual_session_from_raw_events_and_nonzero_cli(self):
        session = '11111111-1111-1111-1111-111111111111'
        def transport(home, root, evidence, name, prompt, **kwargs):
            self.assertTrue(kwargs['readonly'])
            (evidence / (name + '.jsonl')).write_text(json.dumps(
                {'type': 'thread.started', 'thread_id': session}) + '\n')
            raise TimeoutError('model timeout')
        with patch.object(ev.native, 'call', side_effect=transport), redirect_stdout(io.StringIO()):
            code = ev.main(['--home', str(self.home), '--fixture', str(self.fixture),
                            '--cases', str(self.cases), '--case', 'positive'])
        summary = json.loads((self.fixture / 'evidence/summary.json').read_text())
        self.assertEqual(code, 1)
        self.assertEqual(summary['results'][0]['session'], session)
        self.assertEqual(summary['results'][0]['error']['type'], 'TimeoutError')

    def test_validation_refuses_writes_for_invalid_inputs(self):
        variants = [dict(repeat=0), dict(repeat=6), dict(repeat=True),
                    dict(selected=['missing']), dict(selected=['positive', 'positive'])]
        for variant in variants:
            with self.subTest(variant=variant), self.assertRaises(ValueError):
                self.run_eval(**variant)
            self.assertFalse(self.fixture.exists())
        for bad in [[], [self.data[0], self.data[0]], [dict(self.data[0], expect_workflow=1)],
                    [dict(self.data[0], id='../escape')], [dict(self.data[0], prompt='')],
                    [dict(self.data[0], review_focus='rubric')], [dict(self.data[0], extra=True)]]:
            self.cases.write_text(json.dumps(bad))
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.run_eval()
            self.assertFalse(self.fixture.exists())

    def test_existing_fixture_and_active_or_shared_home_refused(self):
        self.fixture.mkdir()
        with self.assertRaises(FileExistsError):
            self.run_eval()
        self.fixture.rmdir()
        with patch.dict(os.environ, CODEX_HOME=str(self.home / '.codex')):
            with self.assertRaises(ValueError):
                self.run_eval()
        self.assertFalse(self.fixture.exists())
        (self.home / '.codex/auth.json').symlink_to(self.base / 'auth.json')
        with self.assertRaises(ValueError):
            self.run_eval()
        self.assertFalse(self.fixture.exists())

    def test_default_scenarios_have_both_languages_and_positive_negative(self):
        cases = ev.load_cases(ev.DEFAULT_CASES)
        self.assertEqual(len(cases), 10)
        self.assertEqual({c['expect_workflow'] for c in cases}, {True, False})
        self.assertTrue(any('需求' in c['prompt'] for c in cases))
        self.assertTrue(any('feature' in c['prompt'] for c in cases))


if __name__ == '__main__':
    unittest.main()
