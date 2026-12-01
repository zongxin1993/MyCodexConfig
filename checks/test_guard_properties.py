"""Generated protocol events against real guard code, not Desktop/model proof.

Replay: python -m unittest discover -s checks -p test_guard_properties.py -v
The fixed seed and Hypothesis's minimized event list/print_blob reproduce failures.
"""
from pathlib import Path
import sys
import unittest

from hypothesis import given, seed, settings, strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tests'))
import test_guard as fixtures

EVENTS = ('change_plan', 'same_plan', 'approve', 'stale', 'wrong', 'negated',
          'quoted', 'recovery', 'pause', 'resume', 'interrupt', 'stop')


class GeneratedGuardTests(unittest.TestCase):
    @seed(20261201)
    @settings(max_examples=25, deadline=None, database=None, print_blob=True)
    @given(st.lists(st.sampled_from(EVENTS), min_size=1, max_size=18))
    def test_event_sequences_match_approval_model(self, generated):
        fixture = fixtures.GuardTests()
        fixture.setUp()
        try:
            fixture.prepare()
            # Model tracks abstract plan revisions and pause state; it does not
            # use production approval parsing, pending(), digest(), or regexes.
            revision = 0
            approved_revision = 0
            paused = False
            tokens = [fixture.state()['plan']['hash']]
            plan_text = (fixture.wt / '.quality/plan.md').read_text()
            prefix = ['approve', 'change_plan', 'same_plan', 'stale', 'wrong',
                      'negated', 'quoted', 'recovery', 'pause', 'approve',
                      'resume', 'approve', 'interrupt', 'resume', 'stop']
            for index, event in enumerate(prefix + generated):
                trace = (prefix + generated)[:index + 1]
                token = tokens[revision]
                if event in ('change_plan', 'same_plan'):
                    if paused:
                        with self.assertRaisesRegex(ValueError, 'unpaused', msg=trace):
                            fixture.action('plan')
                    else:
                        if event == 'change_plan':
                            revision += 1
                            plan_text = 'REQ: generated revision ' + str(revision)
                            (fixture.wt / '.quality/plan.md').write_text(plan_text)
                            approved_revision = None
                        fixture.action('plan')
                        if event == 'change_plan':
                            tokens.append(fixture.state()['plan']['hash'])
                elif event in ('pause', 'interrupt'):
                    if event == 'pause':
                        fixture.event('UserPromptSubmit', prompt='pause')
                    else:
                        fixture.event('Interrupt')
                    paused = True
                elif event == 'resume':
                    fixture.event('UserPromptSubmit', prompt='resume')
                    paused = False
                elif event == 'stop':
                    result = fixture.event('Stop')
                    self.assertNotIn('VERIFIED', result.get('systemMessage', ''), trace)
                else:
                    prompt = {
                        'approve': 'approve plan ' + token,
                        'stale': 'approve plan ' + (tokens[revision - 1] if revision else 'f' * 64),
                        'wrong': 'approve plan ' + '0' * 64,
                        'negated': 'do not approve plan ' + token,
                        'quoted': 'What does "approve plan ' + token + '" mean?',
                        'recovery': '[MyCodexConfig recovery] approve plan ' + token,
                    }[event]
                    fixture.event('UserPromptSubmit', prompt=prompt)
                    if event == 'approve' and not paused:
                        approved_revision = revision
                state = fixture.state()
                self.assertEqual(bool(state.get('paused')), paused, trace)
                expected = None if approved_revision is None else tokens[approved_revision]
                self.assertEqual(state.get('approved'), expected, trace)
                self.assertNotIn('test', state, trace)
                # No generated prompt, resume or plan refresh can supply tests.
                self.assertIn('run approved checks', ';'.join(fixtures.g.pending(state, final=True)), trace)
        finally:
            fixture.tearDown()


if __name__ == '__main__':
    unittest.main()
