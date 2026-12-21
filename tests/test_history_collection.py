"""Exercise collection with a controlled transport, never a model measurement."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from evals import collect_history as run


class CollectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.output = Path(temp.name).resolve() / 'private'
        self.files = {name: b'original' for t in run.history.TASKS for name in run.history.paths(t)}
        self.sessions = []
        self.probes = 0

    def agent(self, work, prompt, variant, seconds):
        self.assertNotIn('reference', prompt.lower().replace('references', ''))
        self.assertFalse((work / '.git').exists())
        self.assertFalse((work / 'probe.py').exists())
        self.assertEqual(seconds, 900)
        self.sessions.append(variant)
        if variant == 'mcc':
            path = work / ('workflow/guard.py' if 'workflow/guard.py' in prompt else run.history.REPORT)
            path.write_bytes(b'right' if path.read_bytes() == b'wrong' else b'wrong')
        return dict(session=str(len(self.sessions)), model='offline', version='fixture', message='',
                    profile='mcc_eval', skills={'test': 'fixture'} if variant == 'mcc' else {})

    def collect(self, agent):
        def measure(name, files, *, external, evidence):
            self.assertTrue(external)
            self.probes += 1
            evidence.update(status='PASS' if b'right' in files.values() else 'ASSERTION_FAIL',
                            results={'target': {'behavior': b'right' in files.values()}, 'regression': {'old': True}})
            return evidence

        with patch.object(run.history, 'calibrate', return_value={}), \
                patch.object(run.history, 'snapshot', return_value=self.files), \
                patch.object(run.history, 'measure', side_effect=measure), \
                patch.object(run.runner, 'settings', return_value=('offline', 'http://localhost', None)), \
                patch.object(run.runner, 'invoke', side_effect=agent):
            return run.collect(self.output, 'a' * 40)

    def test_fresh_attempts_alternating_order_and_no_delivery(self):
        result = self.collect(self.agent)
        self.assertEqual(self.sessions[:6], ['baseline', 'mcc', 'mcc', 'mcc', 'mcc', 'baseline'])
        self.assertEqual(len(set(self.sessions)), 2)
        self.assertEqual(self.probes, 18)
        self.assertTrue(all(a['patch'] for r in result['trials'] for a in r['attempts']))
        self.assertEqual(result['summary']['native']['undelivered'], 9)
        self.assertEqual(result['summary']['master']['repairs'], 9)
        self.assertEqual(result['summary']['master']['first_count'], 0)
        self.assertEqual(result['summary']['master']['final_count'], 9)
        rows = json.loads((self.output / 'manifest.json').read_text())['trials']
        self.assertEqual(len(rows), 18)
        self.assertEqual(len({a for r in rows for a in r['attempts']}), 18)

    def test_mixed_tool_or_failed_session_blocks_results(self):
        def mismatch(*args):
            result = self.agent(*args)
            if len(self.sessions) == 2:
                result['version'] = 'changed'
            return result
        with self.assertRaises(ValueError):
            self.collect(mismatch)
        self.assertFalse((self.output / 'report.json').exists())

    def test_cli_startup_warnings_are_not_external_actions(self):
        warning = dict(type='item.completed', item=dict(type='error',
                       message='`[features].multi_agent` is deprecated. It still controls the V1 fallback.'))
        run.runner.check_events([warning, dict(type='turn.started'), dict(type='turn.completed')])
        with self.assertRaises(RuntimeError):
            run.runner.check_events([dict(type='turn.started'), warning, dict(type='turn.completed')])

    def test_external_tools_fail_even_if_the_turn_completes(self):
        for kind in ('web_search', 'collab_tool_call', 'mcp_tool_call', 'unknown'):
            with self.assertRaises(RuntimeError):
                run.runner.check_events([dict(type='thread.started', thread_id='abc'),
                                         dict(type='item.completed', item=dict(type=kind)),
                                         dict(type='turn.completed')])

    def test_reused_session_cannot_supply_fresh_pair(self):
        with self.assertRaises(ValueError):
            self.collect(lambda *args: dict(self.agent(*args), session='reused'))

    def test_failed_execution_leaves_no_completed_manifest(self):
        with self.assertRaises(TimeoutError):
            self.collect(TimeoutError('timeout'))
        self.assertFalse((self.output / 'manifest.json').exists())
        blocked = json.loads((self.output / 'blocked.json').read_text())
        self.assertEqual(blocked['status'], 'BLOCKED')
        self.assertEqual(blocked['attempt'], 'alias-0-native-0')
        self.assertEqual(blocked['reason'], 'TimeoutError')
        self.assertEqual(blocked['trials'], [])

    def test_forbidden_file_preserves_previous_trials(self):
        def illegal(work, *args):
            result = self.agent(work, *args)
            if len(self.sessions) == 2:
                (work / 'private-data').write_text('hidden')
            return result
        with self.assertRaises(ValueError):
            self.collect(illegal)
        text = (self.output / 'blocked.json').read_text()
        blocked = json.loads(text)
        self.assertEqual(len(blocked['trials']), 1)
        self.assertEqual(blocked['attempt'], 'alias-0-master-0')
        self.assertEqual(blocked['stage'], 'candidate')
        self.assertNotIn('private-data', text)
