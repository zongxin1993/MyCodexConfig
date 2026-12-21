"""Task-local GrillMe receipts. Reviewers assess the meaning of the recorded decisions."""
import hashlib
import json
from pathlib import Path
import re
import secrets

from .schema import SCHEMAS, validate
from .shellreads import commands

GUIDE = Path('skills/codex-workflow/references/grillme.md')
FIELDS = {'task', 'goal', 'scope', 'sources', 'constraints', 'acceptance', 'failure', 'rounds'}


VERSION = 2
UPGRADE = 'GrillMe: legacy round receipt. Start with 新任务：<request> or New task: <request> and repeat analysis.'


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def guide_command(release, command):
    path = str(release / GUIDE)
    parts = commands(command, compound=False)
    return parts in ([['cat', path]], [['rtk', 'read', path]], [['rtk', 'bypass', 'cat', path]])


def read_guide(state, release, command, output):
    if not guide_command(release, command):
        return
    text = (release / GUIDE).read_text().strip()
    if text and (text in output or json.dumps(text, ensure_ascii=False)[1:-1] in output):
        if 'grill' not in state:
            state['grill'] = dict(version=VERSION, task=secrets.token_hex(16), history=[], used=[])
        state['grill']['guide'] = fingerprint(text)


def require(condition, message):
    if not condition:
        raise ValueError('GrillMe: ' + message)


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def valid_guide(info):
    text = (Path(__file__).resolve().parents[1] / GUIDE).read_text().strip()
    return bool(text and info.get('guide') == fingerprint(text))


def validate_questions(info, questions):
    require(isinstance(questions, list) and 0 < len(questions) <= 100, 'invalid questions')
    ids = {}
    for question in questions:
        require(isinstance(question, dict) and set(question) == {'id', 'question', 'recommendation', 'reason'}
                and all(map(nonempty, question.values())), 'invalid question')
        key = question['id']
        require(re.fullmatch(r'Q[1-9]\d{0,5}', key) and key not in ids, 'invalid or duplicate question ID')
        ids[key] = fingerprint(question)
    if info.get('open'):
        require(ids == info['open'], 'repeat exactly the OPEN questions first')
    else:
        require(not set(ids).intersection(info['used']), 'question ID already answered')
    return ids


def close_round(info, item):
    require(set(item) == {'questions', 'receipt', 'answers'}
            and 'receipt' in info and item['receipt'] == info['receipt'], 'direct answer required')
    answers = item['answers']
    require(isinstance(answers, dict) and answers.keys() == info['pending'].keys(),
            'record every question, including OPEN')
    for key, answer in answers.items():
        require(fingerprint(answer) == info['evidence'][key], 'answer does not match receipt for ' + key)
    info['open'] = {key: info['pending'][key] for key, value in answers.items() if value['status'] == 'OPEN'}
    info['used'].extend(key for key in answers if key not in info['open'])
    info['history'].append(fingerprint(item))
    for key in ('waiting', 'questions', 'receipt', 'pending', 'evidence'):
        del info[key]


def validate_rules(rules, sources, question_ids):
    """Use the existing example vocabulary without requiring a portable contract."""
    require(isinstance(rules, list) and rules, 'expected rules')
    fields = json.loads((SCHEMAS / 'requirements.schema.json').read_text())['items']['properties']
    examples = fields['clarification']['properties']['examples']
    required = {'id', 'source', 'statement', 'examples'}
    seen = set()
    for rule in rules:
        require(isinstance(rule, dict) and required <= rule.keys() <= required | {'questions', 'invariants'},
                'invalid rule fields')
        key = rule['id']
        require(not validate(key, fields['id']) and key not in seen, 'invalid or duplicate rule ID')
        seen.add(key)
        require(nonempty(rule['statement']) and rule['source'] in sources, 'missing statement or unknown source')
        require(not validate(rule['examples'], examples), 'invalid examples for ' + key)
        ids = [ex['id'] for ex in rule['examples']]
        require(len(ids) == len(set(ids)), 'duplicate example ID for ' + key)
        for name in ('invariants', 'questions'):
            values = rule.get(name, [])
            require(isinstance(values, list) and all(map(nonempty, values))
                    and len(set(values)) == len(values), 'invalid ' + name + ' for ' + key)
        require(set(rule.get('questions', [])) <= question_ids, 'unknown question for ' + key)


def register(state, path, data):
    info = state.get('grill', {})
    if info and info.get('version') != VERSION:
        raise ValueError(UPGRADE)
    require(valid_guide(info), 'read the complete guide first')
    require(isinstance(data, dict) and data.get('task') == info['task'], 'wrong task')
    rounds = data.get('rounds')
    require(isinstance(rounds, list) and len(rounds) <= 100, 'invalid rounds')
    require(data.keys() - {'rules'} == (FIELDS if rounds else FIELDS | {'clear'}), 'missing or unexpected fields')
    require(all(nonempty(data[k]) for k in data.keys() - {'rounds', 'sources', 'rules'}), 'blank field')
    sources = data['sources']
    require(isinstance(sources, list) and sources and all(map(nonempty, sources)), 'missing sources')
    # A rejected mapping must not partially close a pending round.
    info = dict(info, history=info['history'].copy(), used=info['used'].copy())
    history = info['history']
    require(len(rounds) >= len(history) and
            all(fingerprint(item) == saved for item, saved in zip(rounds, history)), 'history changed')
    remaining = rounds[len(history):]
    if 'waiting' in info:
        require(remaining, 'cannot discard an open round')
        item = remaining[0]
        require(isinstance(item, dict) and fingerprint(item.get('questions')) == info['questions'],
                'pending questions changed')
        if set(item) != {'questions'} or len(remaining) != 1:
            close_round(info, item)
        remaining = remaining[1:]
    if remaining:
        item = remaining[0]
        require(len(remaining) == 1 and isinstance(item, dict) and set(item) == {'questions'},
                'register one unanswered round at a time')
        ids = validate_questions(info, item['questions'])
        info.update(waiting=secrets.token_hex(5), questions=fingerprint(item['questions']), pending=ids)
    if 'rules' in data:
        known = set(info['used']).union(info.get('open', {}), info.get('pending', {}))
        validate_rules(data['rules'], sources, known)
    info.update(file=str(path), digest=fingerprint(data))
    state['grill'] = info


def parse_answers(body, pending):
    """Omitted decisions stay open. A user explicitly declares any exception."""
    results = {}
    for field in re.split(r'[;；\n]', body):
        key, sep, value = field.partition('=')
        key, value = key.strip(), value.strip()
        if not sep or not value or key not in pending or key in results or re.search(r'Q\d+\s*=', value):
            return None
        if (value in ('?', '？') or re.search(r'暂未决定|未决定|未确定|待定|未确认|稍后再定|\b(?:OPEN|TBD|undecided|unresolved)\b',
                                      value, re.I)):
            results[key] = {'status': 'OPEN'}
        elif re.match(r'(?:DEFERRED|NOT_APPLICABLE|RESOLVED)(?![A-Z0-9_])', value, re.I):
            exception = re.fullmatch(r'(DEFERRED|NOT_APPLICABLE)\s+(.+)', value)
            if not exception:
                return None
            kind, reason = exception.groups()
            if kind == 'DEFERRED' and not re.fullmatch(r'(?:本次无影响|no-impact)\s+[^\s?？].*', reason):
                return None
            if reason in ('?', '？'):
                return None
            results[key] = {'status': kind, 'decision': reason}
        else:
            results[key] = {'status': 'RESOLVED', 'decision': value}
    return {key: fingerprint(results.get(key, {'status': 'OPEN'})) for key in pending}


RECOVERY_MARKER = '[MyCodexConfig recovery]'


def direct_prompt(event):
    prompt = event.get('prompt')
    return (event.get('hook_event_name') == 'UserPromptSubmit' and isinstance(prompt, str)
            and not any(event.get(key) for key in ('agent_id', 'parent_tool_use_id', 'is_recovery'))
            and not prompt.lstrip().startswith(RECOVERY_MARKER))


def answer(state, event):
    info = state.get('grill', {})
    token = info.get('waiting')
    if not token or info.get('version') != VERSION or not direct_prompt(event):
        return False
    text = event['prompt'].strip()
    matched = re.fullmatch(r'(?:答|answer)[ \t]+' + re.escape(token) + r'\s+(.+)', text, re.S)
    if not matched:
        return False
    evidence = parse_answers(matched[1], info['pending'])
    if evidence is None:
        return False
    info['evidence'] = evidence
    info['receipt'] = fingerprint([info['task'], info['questions'], token, text])
    return True


def current(state, load):
    info = state.get('grill', {})
    try:
        if (info.get('version') == VERSION and not info.get('open') and not info.get('waiting')
                and info.get('file') and valid_guide(info)):
            data = load(info['file'])
            if (isinstance(data, dict) and data.get('task') == info.get('task')
                    and fingerprint(data) == info.get('digest')):
                return info['digest']
    except (ValueError, OSError):
        pass
    return None
