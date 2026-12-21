"""Generated protocol events against real guard code, not Desktop/model proof.

Replay: python -m unittest discover -s checks -p test_guard_properties.py -v
The fixed seed and Hypothesis's minimized event list/print_blob reproduce failures.
"""
from pathlib import Path
import sys
import unittest

from hypothesis import example, given, seed, settings, strategies as st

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
                self.assertIn('run approved checks', ';'.join(fixture.action('status')['missing']), trace)
        finally:
            fixture.tearDown()


class GeneratedDecisionTests(unittest.TestCase):
    @seed(20261221)
    @settings(max_examples=12, deadline=None, database=None, print_blob=True)
    @example(['yes', None], False)
    @example(['?', 'yes'], True)
    @given(st.lists(st.sampled_from([None, '?', '待定', 'yes', 'no']), min_size=2, max_size=5),
           st.booleans())
    def test_each_question_requires_a_current_decision(self, decisions, reverse):
        guard = fixtures.GuardTests()
        guard.setUp()
        try:
            guard.action('bind')
            questions = [dict(id=f'Q{i}', question=f'Enable {i}?', recommendation='yes',
                              reason='Existing default') for i in range(1, len(decisions) + 1)]
            old = guard.grill_read()
            old.pop('clear')
            old['rounds'].append(dict(questions=questions))
            previous = guard.grill(old)['waiting']
            guard.event('UserPromptSubmit', prompt='New task: implement next change')
            data = guard.grill_read()
            data.pop('clear')
            (guard.wt / '.quality/plan.md').write_text('Apply decisions')
            (guard.wt / '.quality/checks.json').write_text('[["git","status"]]')
            pending = {q['id'] for q in questions}
            proposed = dict(zip((q['id'] for q in questions), decisions))
            # First answer is generated. Follow up only on still-open questions.
            for answers in (proposed, dict.fromkeys(pending, 'yes')):
                active = [q for q in questions if q['id'] in pending]
                item = dict(questions=active)
                data['rounds'].append(item)
                token = guard.grill(data)['waiting']
                pairs = [(q['id'], answers[q['id']]) for q in active if answers[q['id']] is not None]
                if reverse:
                    pairs.reverse()
                body = '; '.join(f'{key}={v}' for key, v in pairs) or active[0]['id'] + '=?'
                for wrong in (previous, 'wrong'):
                    guard.event('UserPromptSubmit', prompt=f'答 {wrong} {body}')
                    self.assertNotIn('receipt', guard.state()['grill'])
                guard.event('UserPromptSubmit', prompt=f'答 {token} {body}')
                receipt = guard.state()['grill']['receipt']
                resolved = {key: val for key, val in pairs if val in ('yes', 'no')}
                recorded = {key: (dict(status='RESOLVED', decision=resolved[key])
                                  if key in resolved else dict(status='OPEN')) for key in pending}
                item.update(receipt='expired', answers=recorded)
                with self.assertRaisesRegex(ValueError, 'GrillMe'):
                    guard.grill(data)
                item.update(receipt=receipt, answers=dict(recorded, **{
                    active[0]['id']: dict(status='RESOLVED', decision='invented')}))
                with self.assertRaisesRegex(ValueError, 'GrillMe'):
                    guard.grill(data)
                item['answers'] = recorded
                pending.difference_update(resolved)
                status = guard.grill(data)
                self.assertEqual(set(status.get('open', {})), pending)
                self.assertEqual(status['complete'], not pending)
                if not pending:
                    break
                with self.assertRaisesRegex(ValueError, 'GrillMe'):
                    guard.action('plan')
                previous = token
            self.assertFalse(pending)
            self.assertTrue(guard.action('plan')['plan_hash'])
        finally:
            guard.tearDown()


def reachable(edges, start):
    """Enumerate paths from a consumer, independent of production topological sorting."""
    seen = set()
    todo = list(edges[start])
    while todo:
        node = todo.pop()
        if node not in seen:
            seen.add(node)
            todo.extend(edges.get(node, []))
    return seen


class GeneratedContractTests(unittest.TestCase):
    @seed(20261221)
    @settings(max_examples=80, deadline=None, database=None, print_blob=True)
    @example([], False, 'normal')
    @example([(2, 0)], True, 'normal')
    @example([], False, 'foreign')
    @example([], False, 'unowned')
    @example([], True, 'orphan')
    @example([(1, 0)], False, 'orphan')
    @example([], True, 'normal')
    @example([(1, 2)], False, 'normal')
    @example([(2, 4)], False, 'normal')
    @given(st.lists(st.tuples(st.integers(0, 3), st.integers(0, 4)), max_size=5),
           st.booleans(), st.sampled_from(['normal', 'foreign', 'unowned', 'duplicate',
                                            'uncovered', 'wrong-owner', 'legacy', 'orphan']))
    def test_graph_and_requirement_scoped_examples(self, extra, shared_id, change):
        from test_behavior_links import fixture
        from workflow.contract import validate_contract

        data, policy = fixture()
        plan = data['plan']
        tasks, checks = plan['tasks'], plan['acceptance']
        tasks.append(dict(id='base', requirements=['REQ-1', 'REQ-2'], depends_on=[]))
        tasks[2]['depends_on'] = ['base']
        if change == 'orphan':
            tasks[1]['depends_on'] = []
        names = [t['id'] for t in tasks] + ['missing']
        for child, parent in extra:
            tasks[child]['depends_on'].append(names[parent])
        if shared_id:
            data['requirements'][1]['clarification']['examples'][0]['id'] = 'bad'
            checks[1]['examples'] = ['bad']
        if change == 'foreign':
            checks[0]['examples'].append('ok')
        elif change == 'duplicate':
            checks[0]['examples'].append('bad')
        elif change == 'unowned':
            tasks[1].pop('acceptance')
        elif change == 'uncovered':
            checks[1].pop('examples')
        elif change == 'wrong-owner':
            tasks[0]['acceptance'].append('AC-2')
        elif change == 'legacy':
            for task in tasks:
                task.pop('acceptance', None)
                task.pop('depends_on')
            for ac in checks:
                ac.pop('examples')
            self.assertEqual(validate_contract(data, policy, approved=False), [])
            return

        edges = {t['id']: t['depends_on'] for t in tasks}
        ancestors = {key: reachable(edges, key) for key in edges}
        graph_ok = all(key not in ancestors[key] and set(deps) <= edges.keys()
                       and len(deps) == len(set(deps)) for key, deps in edges.items())
        # Both base tasks require both behaviors. Each must be reachable from both owners.
        coverage = all({'base', 'parse'} <= ancestors[key] for key in ('accept', 'reject'))
        owners = (tasks[0].get('acceptance') == ['AC-1'] and tasks[1].get('acceptance') == ['AC-2'])
        expected = {r['id']: sorted(e['id'] for e in r['clarification']['examples'])
                    for r in data['requirements']}
        actual = {ac['requirement']: sorted(ac.get('examples', [])) for ac in checks}
        valid = graph_ok and coverage and owners and actual == expected
        errors = validate_contract(data, policy, approved=False)
        self.assertEqual(not errors, valid, (edges, actual, errors))


if __name__ == '__main__':
    unittest.main()
