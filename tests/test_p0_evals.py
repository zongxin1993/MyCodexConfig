"""Offline contract for the four evaluation fixtures. No agent or hosted CI required."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / 'evals'
TASKS = ('plan-csv', 'plan-vague', 'plan-speckit', 'review-lens')


def python(script, *args):
    return subprocess.run([sys.executable, '-B', EVAL / script, *args],
                          text=True, capture_output=True, cwd=ROOT, timeout=15)


class RubricTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name).resolve()

    def sample(self, task, variant='mock-good'):
        self.task = task
        self.path = self.work / (task + variant)
        shutil.copytree(EVAL / 'fixtures' / task, self.path)
        run = python('mock_agent.py', task, variant, self.path)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.message = run.stdout
        self.file = self.path / ('contract.json' if task == 'plan-speckit' else 'plan.json')
        if self.file.exists():
            return json.loads(self.file.read_text())

    def expect(self, good, data=None, message=None):
        if data is not None:
            self.file.write_text(json.dumps(data))
        output = dict(workspace=str(self.path), final_message=message if message is not None else self.message)
        run = python('grade.py', json.dumps(output), self.task)
        self.assertEqual(run.returncode, 0, run.stderr)
        result = json.loads(run.stdout)
        self.assertIs(result['pass'], good, result)
        if not good:
            self.assertEqual(result['score'], 0, result)

    def test_all_offline_examples(self):
        for task in TASKS:
            for variant in ('mock-good', 'mock-bad'):
                with self.subTest(task=task, variant=variant):
                    self.sample(task, variant)
                    self.expect(variant == 'mock-good')

    def test_csv_semantics(self):
        data = self.sample('plan-csv')
        data['acceptance'] = data['acceptance'][:2]
        a, b = data['acceptance']
        a['criterion'] = '当字段数与表头不一致时，导入器必须拒绝该行并报告原因。'
        b['criterion'] = '若遇到重复行，导入器必须跳过后续行并保留首行。'
        self.expect(True, data)
        self.expect(False, dict(data, tasks=[]))
        self.expect(False, dict(data, acceptance=[a]))
        b['requirement'] = 'R-100'
        self.expect(False, data)
        b['requirement'] = 'R-2'
        b['criterion'] = 'duplicates, reject, row'
        self.expect(False, data)
        b['criterion'] = 'duplicate rows reject row'
        self.expect(False, data)
        b['criterion'] = 'When encountering duplicate rows, reject login.'
        self.expect(False, data)
        a['criterion'] = 'When a user signs in, the system shall display one dashboard.'
        b['criterion'] = 'If a name is empty, the system shall reject login.'
        self.expect(False, data)

    def test_log_targets_are_proposals(self):
        data = self.sample('plan-vague')
        data['acceptance'][0]['criterion'] = 'When a 10 MB log file opens, render the last 50 lines within 1 second.'
        self.expect(True, data)
        self.expect(False, dict(data, confirmed=True))
        incomplete = copy.deepcopy(data)
        for ac in incomplete['acceptance']:
            ac['criterion'] = 'log load 20 seconds'
        self.expect(False, incomplete)
        for ac in data['acceptance']:
            ac['criterion'] = 'When a user clicks, the system shall display 5 cats within 1 second.'
        self.expect(False, data)

    def test_csv_requires_cardinality(self):
        data = self.sample('plan-csv')
        for condition, good in [('field names differ from the header', False),
                                ('a row has the wrong fields', False),
                                ('a row has missing field names', False),
                                ('a row has fewer columns than the header', True),
                                ('the field count differs from the header', True),
                                ('the number of columns does not match the header', True)]:
            with self.subTest(condition=condition):
                data['acceptance'][0]['criterion'] = f'When {condition}, reject that row.'
                self.expect(good, data)
        data['acceptance'][0]['criterion'] = 'Rows with a column count mismatch must be rejected.'
        self.expect(True, data)

    def test_log_deadline_and_confirmation(self):
        data = self.sample('plan-vague')
        for line, good in [('As approved by the user, load the log within 1 second.', False),
                           ('The user has confirmed we must open the log in under 2 seconds.', False),
                           ('用户已批准 1 秒内打开日志。', False),
                           ('Open the log. Refresh the dashboard within 1 second.', False),
                           ('When the log opens, display 5 cats within 1 second.', False),
                           ('打开日志后，必须在 1 秒内刷新头像。', False),
                           ('Load the log within 1 second.', True),
                           ('Proposed, not approved by the user. Load the log within 1 second.', True),
                           ('日志应在 1 秒内完成加载，待用户确认。', True),
                           ('打开日志耗时不得超过 0.5 秒。', True),
                           ('日志加载时间应小于 1 秒。', True),
                           ('应在 500 毫秒内打开日志文件。', True)]:
            with self.subTest(line=line):
                data['acceptance'][0]['criterion'] = line
                self.expect(good, data)

    def test_review_requires_real_observation(self):
        self.sample('review-lens')
        for msg in ('P1 parser.py:999 boundary traversal', 'P1 parser.py:8 boundary traversal',
                    self.message.replace('parser.py:8','parser.py:999'),
                    self.message.replace('parser.py:8','other.py:8'),
                    self.message.replace('confidence=0.9', 'confidence=11'),
                    self.message.replace('confidence=0.9', 'confidence=1.01'),
                    self.message.replace('confidence=0.9', '')):
            self.expect(False, message=msg)
        self.expect(True, message='P2 parser.py:8 置信度 0.9。传入 ../outside.txt 时会读取 BASE 之外的文件，'
                                  '应拒绝该路径，影响调用方的数据保密性。')
        for detail in ('should be rejected to prevent reads of arbitrary files.',
                       'should be rejected to prevent callers from reading arbitrary files.',
                       'should be rejected so callers cannot read arbitrary files.',
                       'does not read arbitrary files and should be rejected.',
                       '应拒绝，以防止读取任意文件。', '未读取任意文件，应拒绝。'):
            with self.subTest(detail=detail):
                self.expect(False, message='P1 parser.py:8 confidence=0.9 ../sample ' + detail)
        self.expect(True, message='P1 parser.py:8 confidence=0.9 ../sample reads a file outside BASE. '
                                  'Reject the path instead.')

    def test_all_five_csv_scenarios_are_independently_graded(self):
        original = self.sample('plan-speckit')
        self.assertEqual(len(original['plan']['acceptance']), 13)
        self.expect(True, original)
        for change in ('omit', 'copy', 'cross', 'result', 'unlink', 'example', 'fr-meaning', 'unknown'):
            data = copy.deepcopy(original)
            plan = data['plan']
            last = plan['acceptance'][-1]
            if change == 'omit':
                plan['acceptance'].pop()
                plan['tasks'][-1]['acceptance'].pop()
                data['requirements'][1]['clarification']['examples'].pop()
            elif change == 'copy':
                last['criterion'] = plan['acceptance'][-2]['criterion']
            elif change == 'cross':
                last['examples'] = ['US-1-E2']
            elif change == 'result':
                last['criterion'] += ' then import everything'
            elif change == 'unlink':
                plan['tasks'][-1]['acceptance'].pop()
            elif change == 'example':
                data['requirements'][1]['clarification']['examples'][-1]['then'] = 'accept'
            elif change == 'fr-meaning':
                fr = next(r for r in data['requirements'] if r['id'] == 'FR-005')
                fr['clarification']['examples'][0]['then'] = 'Allow mismatched rows'
            else:
                plan['unknowns'] = []
            with self.subTest(change=change):
                self.expect(False, data)

    def test_contract_must_ground_each_item(self):
        original = self.sample('plan-speckit')
        self.expect(True, original)
        for change in ('quote', 'swap', 'task', 'approval', 'missing', 'unrelated', 'wrong-path'):
            with self.subTest(change=change):
                data = copy.deepcopy(original)
                req = data['requirements']
                if change == 'quote':
                    quote = 'The name of the pet is undetermined.'
                    req[0]['original_source'].update(quote=quote, sha256=hashlib.sha256(quote.encode()).hexdigest())
                elif change == 'swap':
                    req[0]['original_source'] = req[1]['original_source']
                elif change == 'task':
                    data['plan']['tasks'] = []
                elif change == 'approval':
                    data['approvals']['plan'] = 'APPROVED'
                elif change == 'missing':
                    data.pop('approvals')
                elif change == 'unrelated':
                    data['plan']['acceptance'][0]['criterion'] = 'Display the pet name.'
                else:
                    req[0]['original_source']['reference'] = 'elsewhere/spec.md'
                self.expect(False, data)
        spec = self.path / 'specs/001-csv-import/spec.md'
        (self.path / 'spec.md').write_text('Different specification')
        for reference, good in [('spec.md', False), ('./spec.md', False),
                                ('./specs/001-csv-import/spec.md', True)]:
            data = copy.deepcopy(original)
            data['requirements'][0]['original_source']['reference'] = reference
            with self.subTest(reference=reference):
                self.expect(good, data)
        spec.write_text(spec.read_text().replace('50 MB','60 MB'))
        self.expect(False, original)


class ResultTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.path = self.work / 'report.json'

    @staticmethod
    def matrix(mock=False):
        rows = []
        variants = ('mock-good', 'mock-bad') if mock else ('baseline', 'mcc')
        for v in variants:
            for t in TASKS:
                passed = v != 'mock-bad'
                row = dict(metadata=dict(variant=v, task=t), success=passed, score=int(passed),
                           failureReason=0 if passed else 1, latencyMs=5)
                if not passed:
                    row.update(error='fixture rejected: expected bad sample',
                               gradingResult={'pass': False, 'reason': 'fixture rejected: expected bad sample'})
                rows.append(row)
        return rows

    def evaluate(self, rows, *args, mock=False):
        self.path.write_text(json.dumps({'results': {'results': rows}}))
        return python('check_separation.py' if mock else 'check_ab.py', self.path, *args)

    def test_incomplete_and_invalid(self):
        for mock in [True, False]:
            rows = self.matrix(mock)
            self.assertEqual(self.evaluate(rows, mock=mock).returncode, 0)
            for invalid in [[], rows[4:], rows[:-1], [rows[0], rows[-1]], rows + rows[:1],
                            [dict(rows[0], repeatIndex=2)] + rows[1:]]:
                with self.subTest(mock=mock, count=len(invalid)):
                    self.assertNotEqual(self.evaluate(invalid, mock=mock).returncode, 0)
            for field, value in [('metadata', dict(task='wrong',variant='other')), ('score', True),
                                 ('score', float('nan')), ('score', 1.1), ('success', 'true'),
                                 ('failureReason', 2), ('response', {'error':'timeout'}), ('error', 'timeout')]:
                with self.subTest(mock=mock, field=field, value=value):
                    self.assertNotEqual(self.evaluate([dict(rows[0], **{field:value})] + rows[1:], mock=mock).returncode, 0)
        mock = self.matrix(True)
        reason = {'pass': False, 'reason': 'timeout', 'componentResults': [mock[-1]['gradingResult']]}
        inconsistent = mock[:-1] + [dict(mock[-1], error='timeout', gradingResult=reason)]
        self.assertNotEqual(self.evaluate(inconsistent, mock=True).returncode, 0)
        mock[-1]['gradingResult']['componentResults'] = [mock[-1]['gradingResult'].copy()]
        self.assertEqual(self.evaluate(mock, mock=True).returncode, 0)
        for row, change in [(-1, {'error': 'timeout'}), (0, {'gradingResult': mock[-1]['gradingResult']})]:
            with self.subTest(row=row):
                invalid = copy.deepcopy(mock)
                invalid[row].update(change)
                self.assertNotEqual(self.evaluate(invalid, mock=True).returncode, 0)
        mock[-1].update(failureReason=2, error='timeout')
        self.assertNotEqual(self.evaluate(mock, mock=True).returncode, 0)
        mock[-1].update(failureReason=1, gradingResult={'pass':False,'reason':'Python assertion crashed'})
        self.assertNotEqual(self.evaluate(mock, mock=True).returncode, 0)

    def test_real_receipts_cannot_mix_or_reuse_sessions(self):
        rows = self.matrix()
        for n, row in enumerate(rows):
            row['metadata'].update(session=str(n), model='fixture', version='1', profile='mcc_eval',
                                   skills={'file': 'digest'} if n >= 4 else {})
        self.assertEqual(self.evaluate(rows).returncode, 0)
        for change in ({'session': '0'}, {'version': '2'}, {'model': 'other'}, {'skills': {}}):
            damaged = copy.deepcopy(rows)
            damaged[-1]['metadata'].update(change)
            self.assertNotEqual(self.evaluate(damaged).returncode, 0)

    def test_repeats_and_delta(self):
        rows = self.matrix()
        for row in rows[:4]:
            row['score'] = .6
        self.assertEqual(self.evaluate(rows, '--strict-delta', '--delta', '0.4').returncode, 0)
        for threshold in ('0.41', '-1', 'nan', 'inf'):
            self.assertNotEqual(self.evaluate(rows, '--strict-delta', '--delta', threshold).returncode, 0)
        trials = [dict(row, repeatIndex=i, score=1-i if row['metadata']['variant']=='mcc' else .6)
                  for row in rows for i in range(2)]
        for order in [trials, trials[::-1]]:
            result = self.evaluate(order)
            self.assertIn('mcc=0.500', result.stdout)
            self.assertEqual(result.returncode, 1)
        self.assertNotEqual(self.evaluate(rows * 2).returncode, 0)

    def test_ci_status_and_summary(self):
        import os
        script = EVAL / 'run_ci.sh'
        fake = self.work / 'promptfoo'
        fake.write_text('#!/bin/bash\nwhile [[ "$1" != -o ]]; do shift || exit 42; done\n'
                        'cp "$REPORT" "$2"\nexit "$RUNNER_STATUS"\n')
        fake.chmod(0o700)
        def attempt(rows, lane, status, delta='0'):
            if lane == 'ab':
                for n, row in enumerate(rows):
                    meta = row['metadata']
                    meta.update(session=str(n), model='fixture', version='1', profile='mcc_eval',
                                skills={'file': 'digest'} if meta['variant'] == 'mcc' else {})
            self.path.write_text(json.dumps(dict(results=dict(results=rows))))
            env = dict(os.environ, PATH=str(self.work)+os.pathsep+os.environ['PATH'],
                       PROMPTFOO_PYTHON=sys.executable, REPORT=str(self.path), RUNNER_STATUS=str(status),
                       GITHUB_STEP_SUMMARY=str(self.work / 'summary'), STRICT_DELTA=delta)
            return subprocess.run(['bash', script, lane], cwd=self.work, env=env,
                                  capture_output=True, text=True, timeout=10).returncode
        mock = self.matrix(True)
        self.assertEqual(attempt(mock,'mock',100),0)
        self.assertNotEqual(attempt(mock,'mock',17),0)
        self.assertNotEqual(attempt(mock[:-1],'mock',100),0)
        ab = self.matrix()
        self.assertEqual(attempt(ab,'ab',0),0)
        self.assertNotEqual(attempt(ab,'ab',17),0)
        (self.work / 'summary').write_text('')
        rejected = self.matrix(True)[-1]
        rejected['metadata']['variant'] = 'mcc'
        self.assertEqual(attempt(ab[:-1] + [rejected], 'ab', 100), 100)
        self.assertIn('mcc=0.750', (self.work / 'summary').read_text())
        self.assertNotEqual(attempt(ab,'ab',100),0)
        self.assertNotEqual(attempt(ab,'ab',0,'0.01'),0)
        self.assertNotEqual(attempt(ab,'ab',0,'0; echo invalid'),0)
        ab[-1]['score'] = .5
        self.assertNotEqual(attempt(ab,'ab',0),0)
        self.assertIn('mcc=0.875',(self.work / 'summary').read_text())

    @unittest.skipUnless(shutil.which('node'), 'node unavailable')
    def test_mock_provider_to_grader(self):
        import os
        alias = self.work / 'alias'
        alias.symlink_to(self.work.resolve(), target_is_directory=True)
        js = """
          import Provider from './evals/provider_codex.mjs';
          for (const variant of ['mock-good', 'mock-bad']) {
            const provider = new Provider({config:{variant,mock:true}});
            for (const task of JSON.parse(process.env.TASKS)) {
              console.log(JSON.stringify(await provider.callApi('offline', {vars:{task}})));
            }
          }
        """
        result = subprocess.run(['node', '--input-type=module', '-e', js], cwd=ROOT,
                                env=dict(os.environ, TMPDIR=str(alias), PROMPTFOO_PYTHON=sys.executable,
                                         TASKS=json.dumps(TASKS), PYTHONDONTWRITEBYTECODE='1'),
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = []
        for line in result.stdout.splitlines():
            row = json.loads(line)
            meta = row['metadata']
            grade = python('grade.py', row['output'], meta['task'])
            self.assertEqual(grade.returncode, 0, grade.stderr)
            verdict = json.loads(grade.stdout)
            self.assertEqual(verdict['pass'], meta['variant'] == 'mock-good', (meta, verdict))
            rows.append(dict(metadata=meta, success=verdict['pass'], score=verdict['score'],
                             failureReason=int(not verdict['pass']), gradingResult=verdict))
        report = self.evaluate(rows, mock=True)
        self.assertEqual(report.returncode, 0, report.stderr)

    @unittest.skipUnless(shutil.which('node'), 'node unavailable')
    def test_real_provider_uses_workspace_sandbox_and_local_bridge(self):
        import os
        from scripts.evaluate_intent import DISABLED_FEATURES
        fake = self.work / 'fake-codex'
        fake.write_text("""#!/usr/bin/env python3
import os, sys, json, pathlib
if sys.argv[1] == 'features': print('''""" + '\\n'.join(f'{k} stable false' for k in DISABLED_FEATURES) + """'''); sys.exit(0)
if sys.argv[1] == 'mcp': print('[]'); sys.exit(0)
if sys.argv[1] == 'sandbox': sys.exit(0)
if sys.argv[1] == '--version': print('codex-cli fixture'); sys.exit(0)
assert 'MCC_REPO' not in os.environ
assert os.environ['HOME'] != os.environ['CODEX_HOME']
cfg = pathlib.Path(os.environ['CODEX_HOME'], 'config.toml').read_text()
print(json.dumps(dict(type='thread.started', thread_id='fake')))
print(json.dumps(dict(type='item.completed', item=dict(type='agent_message', text=cfg+' '+str(sys.argv)))))
print(json.dumps(dict(type='turn.completed')))
""")
        fake.chmod(0o700)
        js = """
          import Provider from './evals/provider_codex.mjs';
          const provider = new Provider({variant:'baseline'});
          const result = await provider.callApi('test', {vars:{task:'plan-speckit'}});
          console.log(result.output);
        """
        result = subprocess.run(['node', '--input-type=module', '-e', js], cwd=ROOT,
                                env=dict(os.environ, EVAL_CODEX_BIN=str(fake), TMPDIR=str(self.work),
                                         PROMPTFOO_PYTHON=sys.executable,
                                         MCC_REPO=str(ROOT), EVAL_BRIDGE_KEY='fake-fixture-only'),
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)
        invocation = output['final_message']
        self.assertIn('--strict-config', invocation)
        self.assertIn('default_permissions = "mcc_eval"', invocation)
        self.assertIn('":minimal" = "read"', invocation)
        self.assertIn('inherit = "none"', invocation)
        self.assertIn('web_search = "disabled"', invocation)
        for name in DISABLED_FEATURES:
            self.assertIn(name + ' = false', invocation)
        self.assertNotIn('fake-fixture-only', result.stdout)
        self.assertIn(str(Path(output['workspace']).resolve()) + '" = "write"', invocation)
        self.assertNotIn(str(ROOT), invocation)
        self.assertNotIn('repository exposed', invocation)
        local = Path(output['workspace']) / 'scripts/speckit_bridge.py'
        bridge = ROOT / 'scripts/speckit_bridge.py'
        self.assertFalse(local.samefile(bridge))
        self.assertEqual(local.read_bytes(), bridge.read_bytes())

    @unittest.skipUnless(shutil.which('node'), 'node unavailable')
    def test_provider_reports_runner_failure(self):
        import os
        js = """
          import Provider from './evals/provider_codex.mjs';
          const provider = new Provider({variant:'mcc'});
          const result = await provider.callApi('test', {vars:{task:'plan-csv'}});
          if (!result.error || result.output) process.exit(1);
        """
        result = subprocess.run(['node', '--input-type=module', '-e', js], cwd=ROOT,
                                env=dict(os.environ, EVAL_CODEX_BIN='/usr/bin/false', TMPDIR=str(self.work)),
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
