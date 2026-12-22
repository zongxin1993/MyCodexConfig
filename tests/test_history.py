"""Offline contract tests. No full Git history, network, credentials or model required."""
import copy
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import evaluate_history as history


class HistoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def test_real_probes_on_current_sources(self):
        for task in history.TASKS:
            with self.subTest(task=task):
                files = {name: (history.ROOT / name).read_bytes() for name in history.paths(task)}
                if task == 'guard':
                    for name in ('workflow/ocr_review.py', 'workflow/grillme.py', 'workflow/delivery.py'):
                        files[name] = (history.ROOT / name).read_bytes()
                evidence = history.measure(task, files, external=False)
                self.assertEqual(evidence['status'], 'PASS', evidence)
                self.assertGreater(evidence['checks'], 1)
                self.assertEqual(evidence['exit_code'], 0)
                self.assertTrue(evidence['observations'])

    def test_stdout_is_not_a_probe_return(self):
        files = {name: (history.ROOT/name).read_bytes() for name in history.paths('symbols')}
        replay = json.dumps({**history.TARGET['symbols'], **history.REGRESSION['symbols']})
        files[history.REPORT] = f'print({replay!r})\nraise SystemExit(0)\n'.encode()
        with self.assertRaises(ValueError):
            history.measure('symbols', files, external=False)

    def test_extra_logging_and_original_inventory_lines(self):
        files = {name: (history.ROOT/name).read_bytes() for name in history.paths('symbols')}
        files[history.REPORT] += b'\nprint("debug output")\n'
        evidence = history.measure('symbols', files, external=False)
        self.assertEqual(evidence['status'], 'PASS')
        self.assertIn('debug output', evidence['stdout'])
        files[history.REPORT] += b"""
original = public_surface
def public_surface(*args, **kwargs):
    surface = original(*args, **kwargs)
    for item in surface['items']:
        item['line'] -= 1
    return surface
"""
        broken = history.measure('symbols', files, external=False)
        self.assertEqual(broken['status'], 'ASSERTION_FAIL')
        self.assertFalse(broken['results']['regression']['surface'])
        self.assertTrue(all(broken['results']['target'].values()))

    def test_no_observations_or_runner_failure_cannot_count_as_negative(self):
        for code, out in [(0, '{}'), (0, '{"status":"PASS"}'), (1, '{}'), (0, 'null')]:
            with self.subTest(code=code, out=out), self.assertRaises(ValueError):
                history.grade('symbols', code, out)
        with patch.object(history, 'run_probe', side_effect=subprocess.TimeoutExpired('probe', 1)):
            with self.assertRaisesRegex(ValueError, 'timeout'):
                history.measure('guard', {}, external=False)

    def test_reject_source_changes_and_links(self):
        directory = self.root / 'trial'
        files = {'workflow/guard.py': b'x', 'workflow/schema.py': b'y'}
        history.materialize(directory, files)
        allowed = history.TASKS['guard'].allowed
        (directory / 'workflow/guard.py').write_text('edited')
        self.assertEqual(history.read_candidate(directory, files, allowed)['workflow/guard.py'], b'edited')
        frozen = directory / 'workflow/schema.py'
        frozen.write_text('edited')
        with self.assertRaises(ValueError):
            history.read_candidate(directory, files, allowed)
        frozen.unlink()
        frozen.symlink_to(directory / 'workflow/guard.py')
        with self.assertRaises(ValueError):
            history.read_candidate(directory, files, allowed)

    def test_every_known_historical_defect_must_reproduce(self):
        incomplete = dict(status='ASSERTION_FAIL', results=dict(regression={'ordinary': True},
                                                              target={'alias': True, 'alias_surface': False}))
        with patch.object(history, 'snapshot', return_value={
                history.REPORT: b"Path(packages[member_id]['manifest_path']).parent.resolve()"
        }), patch.object(history, 'measure', side_effect=[incomplete]):
            with self.assertRaisesRegex(ValueError, 'Calibration mismatch'):
                history.calibrate(self.root)

    def test_unknown_sandbox_cannot_fall_back(self):
        with patch.object(sys, 'platform', 'unsupported'), self.assertRaisesRegex(ValueError, 'requires'):
            history.measure('guard', {}, external=True)

    def test_installed_cli_missing_history(self):
        import install
        for name, contents in install.payload().items():
            dest = self.root / name
            dest.parent.mkdir(exist_ok=True, parents=True)
            dest.write_bytes(contents)
        cli = [sys.executable, '-IB', self.root / 'scripts/evaluate_history.py']
        run = subprocess.run([*cli, '--calibrate'], cwd=self.root, capture_output=True, text=True)
        self.assertNotEqual(run.returncode, 0)
        self.assertEqual(json.loads(run.stdout)['status'], 'BLOCKED')
        self.assertIn('history', run.stdout.lower())


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = {'workflow/guard.py': b'old', history.REPORT: b'old'}
        for label, content in [('old', b'old'), ('fix', b'correct')]:
            for task in history.TASKS:
                files = dict(self.source)
                files[history.TASKS[task].allowed[0]] = content
                history.materialize(self.root / (task + label), files)
        self.settings = dict(model='offline', permissions='isolated', budget=9)
        self.rows = []
        for task in history.TASKS:
            for trial in range(2):
                for group, paths in [('native', ['old']), ('p0', ['old', 'fix']),
                                     ('p1', ['fix'] if trial else [])]:
                    copies = []
                    for index, label in enumerate(paths):
                        path = f'{task}-{trial}-{group}-{index}'
                        shutil.copytree(self.root / (task + label), self.root / path)
                        copies.append(path)
                    self.rows.append(dict(task=task, group=group, trial=trial, settings=self.settings.copy(),
                                          identity=history.identity(task, self.source), seconds=1.5,
                                          interventions=0, cost_usd=None, attempts=copies,
                                          delivered=bool(paths)))
        self.manifest = dict(repeat=2, settings=self.settings, trials=self.rows)

    def compare(self):
        def measure(task, files, *, external, evidence):
            self.assertTrue(external)
            status = 'PASS' if b'correct' in files.values() else 'ASSERTION_FAIL'
            evidence.update(status=status, checks=1)
            return evidence

        with patch.object(history, 'snapshot', return_value=self.source), patch.object(history, 'measure', measure):
            return history.compare(self.root, self.root, self.manifest)

    def test_order_independent_first_final_and_missing_delivery(self):
        result = self.compare()
        self.rows.reverse()
        self.assertEqual(self.compare(), result)
        self.assertEqual(result['summary']['p0']['first'], 0)
        self.assertEqual(result['summary']['p0']['final'], 1)
        self.assertEqual(result['summary']['p0']['repairs'], 6)
        self.assertEqual(result['summary']['p1']['final'], .5)
        self.assertIsNone(result['summary']['native']['cost_usd'])
        self.assertEqual(result['paired']['p1-p0']['final']['worse'], 3)
        self.assertEqual(result['paired']['p1-p0']['first']['better'], 3)

    def test_two_versioned_arms(self):
        groups = {'native': 'plain', 'master': 'a' * 40}
        self.rows[:] = [row for row in self.rows if row['group'] != 'p0']
        for row in self.rows:
            if row['group'] == 'p1':
                row['group'] = 'master'
            row['revision'] = groups[row['group']]
        self.manifest['groups'] = groups
        report = self.compare()
        self.assertEqual(report['summary']['master']['first_count'], 3)
        self.assertEqual(report['summary']['master']['total'], 6)
        self.assertEqual(report['paired']['master-native']['first']['better'], 3)
        self.rows.reverse()
        self.assertEqual(report, self.compare())
        for bad in ({'native': 'plain'}, dict(groups, native=groups['master']),
                    dict(groups, master='master'), dict(groups, master='b' * 40)):
            self.manifest['groups'] = bad
            with self.assertRaises(ValueError):
                self.compare()

    def test_duplicate_candidate_directory_is_not_a_new_observation(self):
        self.rows[1]['attempts'][0] = './' + self.rows[0]['attempts'][0]
        with self.assertRaisesRegex(ValueError, 'reused'):
            self.compare()

    def test_missing_all_last_repeats_and_mismatches(self):
        for bad in [self.rows[:1], self.rows[:-1], self.rows+self.rows[:1],
                    [row for row in self.rows if row['trial'] == 0]]:
            self.manifest['trials'] = bad
            with self.assertRaises(ValueError):
                self.compare()
        for field, value in [('identity', {}), ('trial', False), ('settings', dict(self.settings, budget=8)),
                             ('seconds', float('nan')), ('cost_usd', -1), ('attempts', ['../unsafe']),
                             ('interventions', True), ('group', 'other'), ('delivered', False),
                             ('status', 'PASS'), ('attempts', []), ('command', 'true')]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.manifest['trials'] = copy.deepcopy(self.rows)
                self.manifest['trials'][0][field] = value
                self.compare()

    def test_opposite_trial_changes_survive_equal_task_means(self):
        for row in self.rows:
            if row['task'] == 'guard' and row['group'] == 'p0':
                row['attempts'] = ['guardold' if row['trial'] else 'guardfix']
        result = self.compare()
        for phase in ('first', 'final'):
            diff = result['paired']['p1-p0'][phase]['by_task']['guard']
            self.assertEqual(diff, dict(delta=0, better=1, worse=1, same=0, trials=[-1, 1]))
        self.rows.reverse()
        self.assertEqual(result, self.compare())

    def test_late_timeout_retains_evidence_without_summary(self):
        path = self.root/'manifest.json'
        path.write_text(json.dumps(self.manifest))
        log = io.StringIO()
        failure = subprocess.TimeoutExpired('probe', 1, output=b'partial', stderr=b'stalled')
        with patch.object(history, 'snapshot', return_value=self.source), \
                patch.object(history, 'calibrate', return_value={}), \
                patch.object(history, 'run_probe', side_effect=failure), \
                patch.object(sys, 'argv', ['program', '--compare', str(path)]), redirect_stdout(log):
            original = history.measure
            def interrupt(task, files, **kwargs):
                if files[history.REPORT] == b'correct':
                    return original(task, files, **kwargs)
                kwargs['evidence'].update(status='ASSERTION_FAIL', checks=4, stdout='earlier')
                return kwargs['evidence']
            with patch.object(history, 'measure', side_effect=interrupt):
                self.assertEqual(history.main(), 1)
        blocked = json.loads(log.getvalue())
        self.assertEqual(blocked['status'], 'BLOCKED')
        self.assertNotIn('summary', blocked)
        self.assertNotIn('paired', blocked)
        self.assertEqual(blocked['trials'][0]['attempts'][0]['stdout'], 'earlier')
        last = blocked['trials'][-1]
        self.assertEqual((last['task'], last['trial'], last['group']), ('alias', 0, 'p0'))
        self.assertEqual(last['attempts'][0]['stdout'], 'earlier')
        attempt = last['attempts'][1]
        self.assertTrue(attempt['timed_out'])
        self.assertEqual((attempt['stdout'], attempt['stderr']), ('partial', 'stalled'))
        self.assertEqual(len(attempt['patch']), 64)

    def test_export_contains_only_start_and_public_task(self):
        with patch.object(history, 'snapshot', return_value=self.source):
            tasks = history.export_tasks(history.ROOT, self.root / 'export')
        self.assertEqual(set(tasks), set(history.TASKS))
        case = tasks['guard']
        self.assertEqual(case['identity'], history.identity('guard', self.source))
        self.assertNotIn('reference', case)
        self.assertTrue(case['request'])
        self.assertEqual((self.root/'export/guard/workflow/guard.py').read_bytes(), b'old')
