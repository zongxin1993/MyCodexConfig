#!/usr/bin/env python3
"""Convert a Spec Kit feature spec.md into a MyCodexConfig contract draft.

Deterministic, stdlib-only. Reads `specs/<feature>/spec.md` artifacts
(FR-nnn requirement lines, user stories with Independent Test and
Given/When/Then acceptance scenarios) and emits a contract-shaped JSON draft
with source-bound provenance (reference, verbatim quote, sha256). This is a
DRAFT for the planner: approvals are PENDING, lanes use the single placeholder
lane `spec-kit` that must be remapped onto policy lanes, and risk defaults to
medium until reviewed. It never approves, validates behavior or accepts work.
"""
import hashlib
import json
import re
import sys
from pathlib import Path

FR = re.compile(r'^\s*(?:[-*]\s*)?(?:\*\*)?(FR-\d+)(?:\*\*)?\s*[:：]\s*(.*)$')
STORY = re.compile(r'^#{2,4}\s*User Story\s*(\d+)\s*[-–—]?\s*(.*)$', re.MULTILINE)
TEST = re.compile(r'\*\*Independent Test\*\*\s*[:：]?\s*(.*)$')
GWT = re.compile(
    r'\*\*Given\*\*\s*(.+?)\s*,?\s*\*\*When\*\*\s*(.+?)\s*,?\s*\*\*Then\*\*\s*(.+?)\s*\.?\s*$',
    re.IGNORECASE | re.DOTALL)
REQUIRED_WORDS = ('MUST', '必须', 'SHALL')
OPTIONAL_WORDS = ('optional', 'may ', '可选', '非必须')
NEGATIVE = ('reject', 'refuse', 'fail', 'invalid', 'error', 'deny', 'never',
            '拒绝', '不允许', '失败', '错误', '不应')
BOUNDARY = ('empty', 'zero', 'only ', 'exactly', 'single', 'max', 'min',
            'boundary', 'blank', 'empty file', '空', '零', '边界', '仅有', '恰好')


def scenario_kind(text):
    low = text.lower()
    if any(word in low for word in NEGATIVE):
        return 'negative'
    if any(word in low for word in BOUNDARY):
        return 'boundary'
    return 'positive'


def source_item(reference, quote):
    return {'reference': reference, 'quote': quote,
            'sha256': hashlib.sha256(quote.encode('utf-8')).hexdigest()}


def parse_spec(path):
    text = Path(path).read_text(encoding='utf-8')
    lines = text.splitlines()
    requirements = []
    i = 0
    while i < len(lines):
        match = FR.match(lines[i])
        if match:
            quote = lines[i].strip()
            statement = match.group(2).strip()
            j = i + 1
            while j < len(lines) and lines[j].strip() and not FR.match(lines[j]) \
                    and not STORY.match(lines[j]) and not lines[j].startswith('#'):
                quote += '\n' + lines[j].strip()
                statement += ' ' + lines[j].strip()
                j += 1
            low = statement.lower()
            required = (any(word in statement for word in REQUIRED_WORDS)
                        or any(word in low for word in ('must', 'shall'))) \
                and not any(word in low for word in OPTIONAL_WORDS)
            requirements.append({
                'id': match.group(1),
                'source': path.name + '#' + match.group(1),
                'statement': re.sub(r'\*\*', '', statement).strip(),
                'required': required,
                'original_source': source_item(str(path), quote),
            })
            i = j
            continue
        i += 1

    stories = {}
    order = []
    blocks = re.split(r'(?m)^(?=#{2,4}\s*User Story\s*\d+)', text)
    for block in blocks:
        title = STORY.match(block)
        if not title:
            continue
        key = 'US-' + title.group(1)
        statement = re.sub(r'\*\*', '', title.group(2)).strip() or ('User Story ' + title.group(1))
        quote = title.group(0).strip()
        test = re.search(r'\*\*Independent Test\*\*\s*[:：]?\s*(.+?)(?=\n\s*\*\*|\n#{2,4}|\n---|\Z)',
                         block, re.DOTALL)
        if test:
            statement = re.sub(r'\s+', ' ', test.group(1)).strip()
            quote = re.sub(r'\s+', ' ', test.group(0)).strip()
        clar = {'examples': []}
        scenarios = re.split(r'(?m)^\s*\d+\.\s', block)
        for chunk in scenarios:
            # A final example can be followed by another section or a divider.
            body = re.split(r'(?m)^\s*(?:#{1,6}\s|---\s*$|\*\*FR-\d+)', chunk, maxsplit=1)[0]
            flat = re.sub(r'\s+', ' ', body).strip()
            gwt = GWT.match(flat)
            if not gwt:
                continue
            given, when, then = (gwt.group(k).strip() for k in (1, 2, 3))
            clar['examples'].append({
                'id': key + '-E' + str(len(clar['examples']) + 1),
                'kind': scenario_kind(given + ' ' + when + ' ' + then),
                'given': given, 'when': when, 'then': then,
            })
        if clar['examples']:
            clar['trigger'] = clar['examples'][0]['when']
            clar['response'] = clar['examples'][0]['then']
            clar['preconditions'] = [clar['examples'][0]['given']]
        else:
            clar['preconditions'] = ['The user story applies.']
            clar['trigger'] = 'the story scenario occurs'
            clar['response'] = statement
            clar['examples'] = [{'id': key + '-E1', 'kind': 'positive',
                                 'given': 'The story precondition holds',
                                 'when': 'the story is exercised end to end',
                                 'then': statement}]
        stories[key] = {
            'id': key,
            'source': path.name + '#' + key,
            'statement': statement,
            'required': True,
            'original_source': source_item(str(path), quote),
            'clarification': clar,
        }
        order.append(key)

    for req in requirements:
        text_low = req['statement'].lower()
        req['clarification'] = {
            'preconditions': ['The feature specification item applies.'],
            'trigger': req['statement'],
            'response': req['statement'],
            'examples': [{'id': req['id'] + '-E1',
                          'kind': scenario_kind(text_low),
                          'given': 'A system implementing this requirement',
                          'when': 'the stated condition occurs',
                          'then': req['statement']}],
        }
    ordered = [stories[key] for key in order] + requirements
    return ordered, stories, order


def build_contract(spec_path, lane='spec-kit'):
    spec_path = Path(spec_path)
    all_items, stories, order = parse_spec(spec_path)
    requirements = [item for item in all_items if not item['id'].startswith('US-')]
    if not requirements:
        raise ValueError('No FR-nnn requirements found in ' + str(spec_path))
    tasks, acceptance = [], []
    for req in [*requirements, *(stories[key] for key in order)]:
        key = req['id']
        refs = []
        for i, example in enumerate(req['clarification']['examples']):
            ac_id = 'AC-' + (example['id'] if i else key)
            refs.append(ac_id)
            criterion = req['statement']
            if key in stories:
                criterion = (f"Given {example['given']}, when {example['when']}, "
                             f"the system shall {example['then']}")
            acceptance.append(dict(id=ac_id, requirement=key, criterion=criterion,
                                   lane=lane, examples=[example['id']]))
        tasks.append(dict(id='T-' + key, requirements=[key], acceptance=refs))
    contract = {
        'version': 1,
        'requirements': all_items,
        'plan': {
            'risk': 'medium',
            'tasks': tasks,
            'acceptance': acceptance,
            'architecture': [{'id': 'ARCH-SPECKIT',
                              'statement': 'The spec carries no architecture constraints; '
                                           'the planner must state module ownership and '
                                           'dependency direction before approval.',
                              'lane': lane}],
            'unknowns': [{'question': 'Remap the placeholder lane `' + lane + '` onto policy lanes and review default risk before approval.',
                          'critical': True, 'resolved': False}],
        },
        'approvals': {'design': 'PENDING', 'plan': 'PENDING', 'simulated': False},
    }
    warnings = ['Draft only: approvals are PENDING and critical unknowns are unresolved.',
                'All acceptance items use the placeholder lane ' + lane + '.',
                'Review each scenario and any fallback derived from a story without examples.']
    return contract, warnings


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print('usage: speckit_bridge.py <spec.md> [--out contract.json] [--lane LANE]',
              file=sys.stderr)
        return 2
    lane = 'spec-kit'
    if '--lane' in argv:
        lane = argv[argv.index('--lane') + 1]
        if not lane.strip():
            print('error: --lane requires a non-empty lane id', file=sys.stderr)
            return 2
    contract, warnings = build_contract(argv[0], lane)
    payload = json.dumps(contract, ensure_ascii=False, indent=2)
    if '--out' in argv:
        target = Path(argv[argv.index('--out') + 1])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(payload + '\n', encoding='utf-8')
    else:
        print(payload)
    for warning in warnings:
        print('warning: ' + warning, file=sys.stderr)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
