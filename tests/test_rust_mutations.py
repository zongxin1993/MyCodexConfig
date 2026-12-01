import importlib.util
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))


class RustMutationTests(unittest.TestCase):
    def test_only_compiled_behavioral_failures_kill_rust_mutants(self):
        path = Path(__file__).resolve().parents[1] / 'scripts/check_rust_mutations.py'
        spec = importlib.util.spec_from_file_location('rust_mutations', path)
        probe = importlib.util.module_from_spec(spec); spec.loader.exec_module(probe)
        valid = 'running 2 tests\ntest boundary_properties ... FAILED\ntest result: FAILED. 0 passed; 2 failed; 0 ignored\n'
        self.assertEqual(probe.classify(0, 101, valid, 'assertion `left == right` failed'), 'killed')
        for compiled, code, stdout, stderr in ((1, 101, valid, 'assertion failed'),
                (0, 0, 'test result: ok. 2 passed', ''),
                (0, 101, '', 'compilation error'), (0, 101, valid, 'external failure')):
            with self.subTest(compiled=compiled, code=code, stderr=stderr):
                self.assertNotEqual(probe.classify(compiled, code, stdout, stderr), 'killed')


if __name__ == '__main__': unittest.main()
