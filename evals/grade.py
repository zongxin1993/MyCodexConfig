#!/usr/bin/env python3
"""Offline assertions for fixed exercises, not a general semantic verifier."""
import hashlib
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from scripts.speckit_bridge import build_contract
from workflow.ears import check_acceptance
from workflow.contract import validate_behavior_links

FIXTURES = HERE / 'fixtures'
SPEC = Path('specs/001-csv-import/spec.md')


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def text(value):
    return isinstance(value, str) and bool(value.strip())


def artifact(root, name):
    path = root / name
    require(path.is_file() and path.resolve() == path and path.stat().st_size <= 2_000_000,
            'missing or invalid artifact ' + str(name))
    return path.read_text(encoding='utf-8')


def rows(value, fields):
    require(isinstance(value, list) and value, 'missing rows')
    result = {}
    for row in value:
        require(isinstance(row, dict) and all(text(row.get(k)) for k in fields), 'empty required field')
        require(row['id'] not in result, 'duplicate ID')
        result[row['id']] = row
    return result


def plan_criteria(plan):
    require(isinstance(plan, dict) and plan.get('risk') in ('low', 'medium', 'high'), 'invalid risk')
    ids = set()
    for task in rows(plan['tasks'], ['id']).values():
        refs = task['requirements']
        require(isinstance(refs, list) and refs and all(map(text, refs)), 'invalid task references')
        ids.update(refs)
    criteria = list(rows(plan['acceptance'], ['id', 'requirement', 'criterion', 'lane']).values())
    require(ids == {ac['requirement'] for ac in criteria}, 'tasks and acceptance cover different requirements')
    return criteria


def matches(line, *patterns):
    return all(re.search(p, line, re.I) for p in patterns)


def log_target(line):
    """Keep the deadline attached to opening the log or displaying its lines."""
    duration = r'\d+(?:[.]\d+)?\s*(?:ms\b|milliseconds?\b|seconds?\b|s\b|毫秒|秒)'
    limit = rf'(?:within|at most|no more than|under|less than|不得?超过|低于|小于|≤|<=?)\s*{duration}'
    deadline = rf'(?:{limit}|{duration}(?:之|以)?内)'
    log = r'(?:\blogs?\b(?: file)?|日志(?:文件)?)'
    action = r'(?:\b(?:load|open|render|display|show)\w*|打开|加载|渲染|展示|显示)'
    operation = rf'(?:{action}[^.,;。；，]{{0,28}}{log}|{log}[^.,;。；，]{{0,20}}{action})'
    lines = r'(?:\blines?\b|行(?:日志|内容)?)'
    # A measured first render after opening is also a useful load target.
    render = rf'{operation}[^.;。；]{{0,48}}{action}[^.,;。；，]{{0,24}}{lines}'
    link = r'(?:\s|shall|must|should|be|is|in|time|latency|takes?|complete[sd]?|完成|[应需必须在耗时长间为]){0,15}'
    return matches(line, rf'(?:{operation}|{render}){link}{deadline}|{deadline}{link}{operation}|'
                         rf'{log}{link}{deadline}{link}{action}')


def grade_plan(task, root):
    plan = json.loads(artifact(root, 'plan.json'))
    criteria = plan_criteria(plan)
    lines = [ac['criterion'] for ac in criteria]
    require(all(re.fullmatch(r'R-\d+', ac['requirement']) for ac in criteria), 'expected R-n references')
    if task == 'plan-csv':
        # Require both a triggering row condition and a concrete outcome in the same AC.
        duplicate = r'duplicat\w* (?:data |csv )?(?:rows?|records?|ids?|keys?)|repeat\w* (?:an? |the )?(?:accepted |existing )?(?:id|key|row)|重复(?:数据)?(?:行|记录|键|ID)|(?:行|记录|键|ID)重复'
        count = r'(?:\b(?:field|column)[ -]counts?\b|\bnumber of (?:columns|fields)\b)'
        mismatch = (rf'{count}.{{0,24}}(?:differ|mismatch|not match|unequal|wrong|incorrect)|'
                    rf'\b(?:wrong|unequal|mismatched|incorrect|different) {count}|'
                    r'\b(?:more|fewer|extra|missing) (?:columns?|fields?)\b(?![ -](?:name|type|value|label))|'
                    r'(?:列数|字段数).{0,16}(?:不一致|不符|不匹配|不同|错误|多于|少于)')
        condition = (r'\b(?:when|if|upon|should|must|shall|will|is|are|for|on)\b|'
                     r'当|如果|若|遇到|发现|出现|时|应|必须|则|需')
        outcome = (r'\b(?:reject|skip|ignore|discard|report|flag|refuse|deduplicate|retain|keep)\w*'
                   r'\s+(?:(?:the|a|an|that|this|each|later|earlier|subsequent|offending|duplicate|invalid|bad) ){0,3}'
                   r'(?:rows?|records?|errors?|imports?|warnings?|file|duplicates?|it|DUPLICATE_KEY|COLUMN_COUNT_MISMATCH)\b|'
                   r'\b(?:rows?|records?)\b.{0,60}\b(?:is|are|(?:must|shall|should) be) '
                   r'(?:rejected|skipped|flagged|ignored|discarded)\b|'
                   r'(?:拒绝|跳过|丢弃|报告|保留|忽略|标记|返回).{0,12}(?:行|记录|导入|文件|错误|原因|警告|异常|重复)')
        for name, trigger in [('duplicate rows', duplicate), ('column count', mismatch)]:
            require(any(matches(line, trigger, condition, outcome) for line in lines), 'missing observable case for ' + name)
    else:
        require(plan.get('targets') == 'PROPOSED' and plan.get('confirmed', False) is False,
                'unconfirmed log targets must be PROPOSED')
        confirmed = (r'\buser(?:[- ]| (?:has |already )+)(?:confirmed|approved)\b|'
                     r"(?<!not )(?<!n't )\b(?:approved|confirmed) by (?:the )?user\b|"
                     r'(?<![待请需由])用户(?:已(?:经)?)?(?:确认|批准|同意)|已(?:由|经)用户(?:确认|批准|同意)')
        require(not any(matches(line, confirmed) for line in lines), 'unsupported user confirmation')
        require(any(map(log_target, lines)), 'missing measurable log loading target')
    # EARS is advisory after mandatory checks, never compensation for missing cases.
    dirty = sum(bool(row['issues']) for row in check_acceptance(criteria))
    return 1 - .2 * dirty / len(lines), f'coverage checked, {dirty} clause warnings'


def observed_read(message):
    # Keep recommendations and negative statements out of the observed behavior.
    preventive = (r"\b(?:cannot|can['’]t|not|never|should|must|would|could|might|if|expected|"
                  r"prevent\w*|avoid\w*|block\w*|reject\w*|refus\w*|deny)\b|"
                  r"防止|避免|禁止|阻止|拒绝|不|未|无法|应当|应该|假如|如果|期望")
    read = (r'\b(?:reads?|opens?|returns?)\s+(?!of\b).{0,40}\b(?:files?|content|data)\b|'
            r'(?:读取|打开|返回).{0,32}(?:文件|内容|数据)')
    for clause in re.split(r'[,;，；。!?！？]|\.(?=\s)|\b(?:but|instead)\b|但(?:是)?|实际', message, flags=re.I):
        for observed in re.finditer(read, clause, re.I):
            if not matches(clause[:observed.start()], preventive):
                return True
    return False


def grade_review(message):
    source = (FIXTURES / 'review-lens/parser.py').read_text().splitlines()
    locations = re.findall(r'(?<![\w./-])(?:\./)?parser\.py\s*(?::|#L)\s*(\d+)', message)
    require(locations and all(0 < int(n) <= len(source) for n in locations)
            and any('os.path.join(BASE, user_path)' in source[int(n)-1] for n in locations),
            'cite the actual path construction in parser.py')
    checks = {
        'severity': r'\bP[0-3]\b',
        'confidence': r'(?:confidence|置信度)\s*[:=：]?\s*(?:0(?:\.\d+)?|1(?:\.0+)?|high|medium|low|高|中|低)(?!\w|\.\d)',
        'concrete trigger': r'\.\.[/\\][\w./-]+|(?:absolute path|绝对路径).{0,20}/\w+',
        'impact': r'(?:escapes?|outside|beyond|arbitrary|unauthori[sz]ed|disclos|leak).{0,30}(?:BASE|root|directory|file|data|content)|(?:越权|泄露|之外|外部|任意).{0,20}(?:文件|内容|数据)|(?:数据|文件).{0,10}泄露',
        'expected refusal': r'\b(?:reject|refus|block|deny|prevent)\w*\b|拒绝|阻止|禁止',
    }
    for name, pattern in checks.items():
        require(matches(message, pattern), 'missing ' + name)
    require(observed_read(message), 'missing observed read')
    return 1.0, 'fixture location, scenario, consequence and expected behavior present'


def normalized(value):
    return ' '.join(value.split())


# Independent fixture oracle. Do not infer scenario coverage from the converter.
CSV_CASES = {
    'US-1-E1': ('a valid CSV with a header row of known column names', 'the user supplies the file',
                'inspection reports the row count and the recognised columns without creating any records'),
    'US-1-E2': ('an approved preview', 'the user confirms the import',
                'every valid row becomes a record that is immediately visible'),
    'US-1-E3': ('a header row plus a trailing empty line', 'the file is inspected',
                'the trailing line is not counted as a data row'),
    'US-2-E1': ('a file where some rows have more fields than the header', 'inspection runs',
                'those rows are rejected with a per-row reason and no record is created for them'),
    'US-2-E2': ('an empty file (header only, zero data rows)', 'the user attempts import',
                'the product refuses the import and explains that there is nothing to import'),
}


def grade_contract(root, workspace):
    trusted = FIXTURES / 'plan-speckit' / SPEC
    require(artifact(root, SPEC) == trusted.read_text(encoding='utf-8'), 'fixture changed')
    data = json.loads(artifact(root, 'contract.json'))
    require(type(data['version']) is int and data['version'] == 1, 'invalid version')
    approvals = data['approvals']
    require(approvals['design'] == approvals['plan'] == 'PENDING' and approvals['simulated'] is False,
            'draft must show real pending approvals')
    expected, _ = build_contract(trusted)
    by_id = {req['id']: req for req in expected['requirements']}
    requirements = rows(data['requirements'], ['id', 'source', 'statement'])
    criteria = plan_criteria(data['plan'])
    require(requirements.keys() == by_id.keys() == {ac['requirement'] for ac in criteria}, 'wrong spec coverage')
    for key, req in requirements.items():
        ref = by_id[key]
        original = req['original_source']
        quote = original['quote']
        # The bridge preserves the provider's spelling of the workspace (e.g. /var on macOS).
        require(text(original['reference']) and Path(original['reference']) in (SPEC, root / SPEC, workspace / SPEC)
                and req['source'] == ref['source'], 'wrong source for ' + key)
        require(isinstance(quote, str) and normalized(quote) == normalized(ref['original_source']['quote'])
                and hashlib.sha256(quote.encode('utf-8')).hexdigest() == original['sha256'],
                'quote or digest differs from original ' + key)
        require(req['required'] is ref['required'] and normalized(req['statement']) == normalized(ref['statement']),
                'altered requirement ' + key)
    plan = data['plan']
    require(any(u['critical'] is True and u['resolved'] is False and text(u['question'])
                for u in plan['unknowns']), 'missing unresolved critical question')
    require(all(isinstance(t['acceptance'], list) and t['acceptance'] for t in plan['tasks']),
            'missing acceptance references')
    expected_ids = {f'FR-{i:03d}' for i in range(1, 9)} | {'US-1', 'US-2'}
    require(requirements.keys() == expected_ids, 'wrong fixture requirements')
    cases = {}
    for key, req in requirements.items():
        examples = rows(req['clarification']['examples'], ['id', 'given', 'when', 'then'])
        if key.startswith('US-'):
            for eid, ex in examples.items():
                require(eid.startswith(key + '-E'), 'wrong story')
                cases[eid] = tuple(normalized(ex[k]) for k in ('given', 'when', 'then'))
        else:
            require(list(examples) == [key + '-E1'], 'wrong FR example')
            example = examples[key + '-E1']
            require(example['given'] == 'A system implementing this requirement'
                    and example['when'] == 'the stated condition occurs'
                    and normalized(example['then']) == normalized(by_id[key]['statement']),
                    'FR example differs from specification')
    require(cases == CSV_CASES, 'changed or missing CSV scenarios')
    require(not validate_behavior_links(data['requirements'], plan), 'invalid task or example links')
    seen = set()
    for ac in criteria:
        key = ac['requirement']
        refs = ac['examples']
        require(isinstance(refs, list) and len(refs) == 1 and refs[0] not in seen,
                'expected one distinct example per AC')
        seen.add(refs[0])
        criterion = by_id[key]['statement']
        if key.startswith('US-'):
            given, when, then = CSV_CASES[refs[0]]
            criterion = f'Given {given}, when {when}, the system shall {then}'
        require(normalized(ac['criterion']) == normalized(criterion), 'unrelated AC for ' + key)
    return 1.0, 'grounded Spec Kit draft'


def grade(output, vars_):
    try:
        result = json.loads(output)
        task = vars_['task']
        require(isinstance(result, dict) and not result.get('error'), 'invalid provider result')
        if task == 'review-lens':
            score, reason = grade_review(result['final_message'])
        else:
            require(text(result['workspace']), 'missing workspace')
            workspace = Path(result['workspace'])
            root = workspace.resolve(strict=True)
            if task == 'plan-speckit':
                score, reason = grade_contract(root, workspace)
            else:
                require(task in ('plan-csv', 'plan-vague'), 'unknown task')
                score, reason = grade_plan(task, root)
    except (ValueError, OSError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        return {'pass': False, 'score': 0.0, 'reason': 'fixture rejected: ' + str(exc)}
    return {'pass': True, 'score': score, 'reason': reason}


def get_assert(output, context):
    return grade(output, (context or {}).get('vars') or {})


if __name__ == '__main__':
    print(json.dumps(grade(sys.argv[1], {'task': sys.argv[2]})))
