import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from workflow.ears import check_acceptance, check_criterion, classify


class EarsClassification(unittest.TestCase):
    def test_five_english_patterns(self):
        cases = [
            ('The parser shall reject NUL bytes.', 'ubiquitous'),
            ('When an upload exceeds 50 MB, the server shall return HTTP 413.', 'event'),
            ('While the cache is warming, the gateway shall queue requests.', 'state'),
            ('If the token is expired, then the client shall refuse the request.', 'unwanted'),
            ('Where the feature flag is on, the app shall emit audit logs.', 'optional'),
        ]
        for text, pattern in cases:
            with self.subTest(text=text):
                self.assertEqual(classify(text), pattern)

    def test_choice_and_fallback(self):
        text = 'Where one of the following: shall log, shall drop.'
        self.assertEqual(classify(text), 'choice')
        self.assertEqual(classify('plain prose'), 'ubiquitous')


class EarsIssues(unittest.TestCase):
    def test_vague_without_measure_is_flagged(self):
        issues = check_criterion('The import shall be fast.')
        self.assertTrue(any('vague' in issue for issue in issues))

    def test_vague_word_with_bound_passes(self):
        self.assertEqual(check_criterion(
            'The import shall finish within 2 seconds on 10k rows.'), [])

    def test_observable_without_normative_gets_hint(self):
        issues = check_criterion('unittest observes rejection')
        self.assertEqual(issues, ['observable but not normative (add shall/must/应/必须)'])

    def test_clean_normative_observable_passes(self):
        self.assertEqual(check_criterion(
            'When a duplicate row arrives, the importer shall reject it and the test shall observe exit code 1.'), [])

    def test_chinese_clauses(self):
        self.assertEqual(check_criterion('上传超过 50MB 时，服务端必须拒绝并返回 413，测试应验证该行为。'), [])
        issues = check_criterion('导入速度应尽量优化，体验良好。')
        self.assertTrue(any('vague' in issue for issue in issues))

    def test_empty(self):
        self.assertEqual(check_criterion('   '), ['criterion is empty'])


class EarsCli(unittest.TestCase):
    def run_checker(self, payload, strict=False):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'plan.json'
            path.write_text(json.dumps(payload), encoding='utf-8')
            cmd = [sys.executable, str(Path(__file__).resolve().parents[1] /
                                       'scripts' / 'check_acceptance_clauses.py'), str(path)]
            if strict:
                cmd.append('--strict')
            done = subprocess.run(cmd, capture_output=True, text=True)
            return done.returncode, json.loads(done.stdout)

    def test_advisory_exit_zero_strict_exit_one(self):
        payload = {'acceptance': [{'id': 'AC-1', 'criterion': 'The report shall be nice.'}]}
        code, report = self.run_checker(payload)
        self.assertEqual((code, report['checked']), (0, 1))
        self.assertTrue(report['findings'][0]['issues'])
        code, _ = self.run_checker(payload, strict=True)
        self.assertEqual(code, 1)

    def test_example_contract_stays_advisory_green(self):
        example = Path(__file__).resolve().parents[1] / 'examples' / 'contract.example.json'
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'contract.json'
            path.write_text(example.read_text(encoding='utf-8'), encoding='utf-8')
            cmd = [sys.executable, str(Path(__file__).resolve().parents[1] /
                                       'scripts' / 'check_acceptance_clauses.py'), str(path)]
            done = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0)

    def test_check_acceptance_shape(self):
        findings = check_acceptance([{'id': 'AC-1', 'criterion': 'The app shall return 413.'}])
        self.assertEqual(findings, [{'id': 'AC-1', 'pattern': 'ubiquitous', 'issues': []}])


if __name__ == '__main__':
    unittest.main()
