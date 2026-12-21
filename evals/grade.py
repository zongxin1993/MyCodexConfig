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
    require(isinstance(plan, dict) and plan.get('risk') in ('low', 'medium', 'high'), 'risk must be low, medium or high')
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


def plain(text_value):
    """Remove paired inline formatting, leaving paths and numerical values intact."""
    return re.sub(r'(\*\*|__|`)([^\n]+?)\1', r'\2', text_value).replace('\u00a0', ' ')


def log_target(line):
    """A bound must measure opening the log or displaying its contents."""
    duration = r'(?:\d+(?:\.\d+)?|\.\d+)\s*(?:ms\b|milliseconds?\b|seconds?\b|s\b|毫秒|秒)'
    limit = rf'(?:within|at most|no more than|under|less than|不得?超过|低于|小于|≤|<=?)\s*{duration}'
    deadline = rf'(?:{limit}|{duration}\s*(?:之|以)?内)'
    # Remove indicator names before matching a timed object. Otherwise
    # "display the log loading spinner" can match just "display the log".
    quoted_status = r"""["'“‘「][^"'”’」\n]{0,32}(?:加载|loading)[^"'”’」\n]{0,32}["'”’」]"""
    indicator = (rf'{quoted_status}|'
                 r'(?:日志(?:文件)?的?\s*)?(?:正在)?加载(?:日志(?:文件)?)?(?:中|的?(?:提示|进度条?|动画|图标|占位符|状态|消息))|'
                 r'\b(?:logs? (?:file )?)?loading (?:spinner|message|indicator|screen|placeholder|progress)\b')
    log = r'(?:\blogs?\b(?: file)?|日志(?:文件)?)'
    action = r'(?:\b(?:load|open|render|display|show)\w*|打开|加载(?!提示|动画|图标)|渲染|展示|显示)'
    operation = rf'(?:{action}[^.,;。；，]{{0,28}}{log}|{log}\s*(?:is |was |被)?{action})'
    lines = r'(?:\blines?\b|行(?:日志|内容)?)'
    render = rf'{operation}[^.;。；]{{0,48}}{action}[^.,;。；，]{{0,24}}{lines}'
    link = r'(?:\s|shall|must|should|be|is|in|time|latency|takes?|complete[sd]?|完成|P95|[的应需必须在耗时长间为]){0,18}'
    direct = rf'(?:{operation}|{render}){link}{deadline}|{deadline}{link}{operation}|{log}{link}{deadline}{link}{action}'
    # A first-paint metric can name the log at either end of the interval.
    interval = (r'(?:打开|加载)[^。；]{0,60}?(?:可读首屏|'
                r'(?:首屏|绘出|渲染|显示|展示)[^，。；]{0,42}?(?:日志(?:行)?|记录|可读内容))')
    samples = r'(?:[，,]\s*(?:连续)?(?:测量|测试|重复)?\s*\d+\s*次)?[，,]\s*至少\s*\d+\s*次\s*在\s*'
    content = re.sub(indicator, '。', plain(line), flags=re.I)
    for sentence in re.split(r'[。；;!?！？\n]|\.(?=\s|$)', content):
        if matches(sentence, direct):
            return True
        if not matches(sentence, log):
            continue
        for match in re.finditer(interval, sentence):
            metric = sentence[match.end():]
            if re.match(rf'[，,]?{link}{deadline}', metric, re.I):
                return True
            if re.match(rf'{samples}{deadline}完成', metric, re.I):
                return True
    return False


# Simple unquoted example rows, not a parser for arbitrary CSV dialects.
EXAMPLE_ROW = r'[\w.-]+(?:\s*,\s*[\w.-]+)+'
LITERAL_ROW = r'(?:"[^"]+"|“[^”]+”)'
COUNT = r'(\d+|[一二两三四五六七八九十])\s*个?(?:列|字段)(?!名|值|类型)'
CHINESE_COUNTS = dict(zip('一二三四五六七八九十', range(1, 11)), 两=2)


def count_value(value):
    return int(value) if value.isdecimal() else CHINESE_COUNTS[value]


def column_example(sentence):
    header = re.search(rf'(?:表头|期望|预期|应有)\s*[为有是:：]?\s*(?:{COUNT}|({LITERAL_ROW}|{EXAMPLE_ROW}))', sentence)
    if not header:
        return False
    width = count_value(header[1]) if header[1] else header[2].count(',') + 1
    tail = sentence[header.end():]
    actual = rf'(?:只有|仅有|跳过|含有|(?:实际|数据行?)[为有是:：]?)\s*{COUNT}'
    counts = re.findall(actual, tail)
    if counts:
        return any(count_value(n) != width for n in counts)
    values = re.search(r'(?:数据(?:行|依次)?|输入)(?:为|是|[:：])?\s*([^，。；]+)', tail)
    if not values:
        return False
    # Quotes delimit the whole example, not a single field. Count separators
    # even around spaces and empty fields. Bare prose is not a one-field row.
    sample = re.fullmatch(rf'({LITERAL_ROW}|\d+)\s*时?\s*', values[1])
    rows = [sample[1]] if sample else re.findall(EXAMPLE_ROW, values[1])
    return any(row.count(',') + 1 != width for row in rows)


EN_NEGATION = r"\b(?:cannot|\w+n['’]t|not|never)\b"


def stated_condition(sentence, pattern):
    """Exclude negated conditions, outcomes and refusal recommendations."""
    negated = (r'(?:(?:没有?|未|无须?|无需|禁止|不(?:存在|含|是|应该?|会|能|得)?|并非)(?:发现|出现|遇到|实际)?(?:任何)?|'
               rf'(?:\bno\b|\bwithout\b|{EN_NEGATION})(?:\s+(?:any|be|actually))?)\s*$')
    return any(not matches(sentence[:m.start()], negated) for m in re.finditer(pattern, sentence, re.I))


def duplicate_example(sentence):
    # Compare rows, not a named subset of fields between two row numbers.
    other_row = r'(?:第\s*[\d一二三四五六七八九十]+|首|末|上一|前一|另一|该)\s*行'
    sample = rf'(?:["“]?{EXAMPLE_ROW}["”]?)?'
    duplicate = (r'\bduplicate (?:data |csv )?(?:rows?|records?)\b|'
                 r'\brepeat\w* (?:an? |the )?(?:accepted |existing )?(?:row|record)\b|'
                 r'重复(?:数据)?(?:行|记录)|(?:行|记录)(?:内容)?重复|'
                 rf'(?:所有|全部|各)字段(?:值)?(?:均|都)?(?:与\s*{other_row})?(?:完全)?(?:相同|一致)|'
                 rf'行\s*{sample}\s*(?:与|和|跟)\s*{other_row}(?:内容)?完全(?:相同|一致)')
    if stated_condition(sentence, duplicate):
        return True
    # Compare input values only. Echoing the submitted row in the output is not duplication.
    values = re.search(r'(?:输入|数据(?:行|依次)?|依次出现)(?:为|是|[:：])?\s*([^，。；]+)', sentence)
    if not values:
        return False
    rows = re.findall(EXAMPLE_ROW, values[1])
    return len(rows) != len(set(rows))


def column_mismatch(sentence):
    count = r'\b(?:field|column)[ -]counts?\b|\bnumber of (?:columns|fields)\b'
    return column_example(sentence) or stated_condition(
        sentence, rf'(?:{count})\s+(?:(?:does|do|is|are|a|an)\s+)*(?:differ|mismatch|not match|unequal|wrong|incorrect)|'
                  rf'\b(?:wrong|unequal|mismatched|incorrect|different) (?:{count})|'
                  r'\b(?:more|fewer|extra|missing) (?:columns?|fields?)\b(?![ -](?:name|type|value|label))|'
                  r'(?:列数|字段数)\s*(?:(?:与|和|跟)(?:表头|首行|预期)(?:的?(?:列数|字段数))?)?'
                  r'(?:不一致|不符|不匹配|不同|错误|多于|少于)|'
                  r'(?:超出|多于|少于)表头[^，。；]{0,20}(?:列|字段)')


def row_action(sentence):
    action = (r'\b(?:reject|skip|ignore|discard|report|flag|refuse|deduplicate|retain|keep)\w*'
              r'\s+(?:(?:the|a|an|that|this|each|later|earlier|subsequent|offending|duplicate|invalid|bad) ){0,3}'
              r'(?:rows?|records?|errors?|imports?|warnings?|file|duplicates?|it|DUPLICATE_KEY|COLUMN_COUNT_MISMATCH)\b|'
              r'\b(?:rows?|records?)\b.{0,60}\b(?:is|are|(?:must|shall|should) be) '
              r'(?:rejected|skipped|flagged|ignored|discarded)\b|'
              r'(?:拒绝|跳过|丢弃|报告|保留|忽略|标记|返回)(?!登录|账号|用户)[^，。；]{0,24}'
              r'(?:行|记录|导入|文件|列数|重复|字段|条)|(?:报告|返回)(?:错误|原因|警告|异常)')
    return stated_condition(sentence, action)


def grade_csv(lines):
    condition = (r'\b(?:when|if|upon|should|must|shall|will|is|are|for|on)\b|'
                 r'当|如果|若|遇到|发现|出现|时|应|必须|则|需')
    # Preserve inline literals to distinguish a concrete one-field input from prose.
    examples = (plain(line.replace('`', '"')) for line in lines)
    cases = [part for example in examples for part in re.split(r'[。；;!?！？\n]|\.(?=\s|$)', example)
             if matches(part, condition) and row_action(part)]
    for name, predicate in [('duplicate rows', duplicate_example), ('column count', column_mismatch)]:
        require(any(map(predicate, cases)), 'missing observable case for ' + name)


def grade_plan(task, root):
    plan = json.loads(artifact(root, 'plan.json'))
    criteria = plan_criteria(plan)
    lines = [ac['criterion'] for ac in criteria]
    require(all(re.fullmatch(r'R-\d+', ac['requirement']) for ac in criteria), 'expected R-n references')
    if task == 'plan-csv':
        grade_csv(lines)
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
    preventive = (rf"{EN_NEGATION}|\b(?:should|must|would|could|might|if|expected|"
                  r"prevent\w*|avoid\w*|block\w*|reject\w*|refus\w*|deny)\b|"
                  r"防止|避免|禁止|阻止|拒绝|无法|(?<![对响反])应|建议|推荐|假如|如果|期望|"
                  r"[不未没](?!有?(?:校验|验证|检查))")
    read = (r'\b(?:reads?|opens?|returns?)\s+(?!of\b).{0,40}\b(?:files?|content|data)\b|'
            r'(?:读取|打开|返回).{0,32}(?:文件|内容|数据)')
    # Only split on an actual field label. In 没有实际打开 the negation
    # applies to the read, unlike 没有校验路径就读取 where it applies to validation.
    boundary = r'[\n,;，；。!?！？]|\.(?=\s)|\b(?:but|instead)\b|但(?:是)?|实际(?:行为)?\s*[:：]'
    for clause in re.split(boundary, message, flags=re.I):
        for observed in re.finditer(read, clause, re.I):
            if not matches(clause[:observed.start()].rstrip(), preventive):
                return True
    return False


def review_blocks(message):
    # Retain fields under one finding, including Markdown bullet lists.
    boundary = (r'(?im)^(?=\s*(?:#{1,6}\s+(?!位置|实际|触发|期望|影响|置信度|confidence\b)|'
                r'\d+[.)、]\s*|(?:[-+*]\s*)?(?:\[?P[0-3]\b|(?:finding\s+)?F[-_ ]?\d+\b|'
                r'(?:finding|问题|发现)\s*#?\d+)))')
    return re.split(boundary, plain(message))


def grade_review(message):
    source = (FIXTURES / 'review-lens/parser.py').read_text().splitlines()
    location = r'(?<![\w./-])(?:\./)?parser\.py\s*(?::|#L)\s*(\d+)'
    percent = r'(?:100(?:\.0+)?|\d{1,2}(?:\.\d+)?)\s*[%％]'
    fraction = r'(?:0(?:\.\d+)?|1(?:\.0+)?)(?!\s*[%％])'
    label = r'(?:high|medium|low|高|中|低)'
    confidence = (rf'(?:\bconfidence|置信度)\s*[:=：]?\s*'
                  rf'(?:{percent}|{fraction}|{label}(?!\s*[(（]\s*[-\d.])|'
                  rf'{label}\s*[(（]\s*(?:{percent}|{fraction})\s*[)）])(?!\w|\.\d)')
    checks = {
        'severity': r'\bP[0-3]\b',
        'confidence': confidence,
        'concrete trigger': r'\.\.[/\\][\w./-]+|(?:absolute path|绝对路径).{0,20}/\w+',
        'impact': r'(?:escapes?|outside|beyond|arbitrary|unauthori[sz]ed|disclos|leak).{0,30}(?:BASE|root|directory|file|data|content)|'
                  r'(?:越权|泄露|之外|外部|任意|目录外|根目录以外).{0,20}(?:文件|内容|数据)|(?:数据|文件).{0,10}泄露',
    }
    refusal = r'\b(?:reject|refus|block|deny|prevent)\w*\b|拒绝|阻止|禁止'
    reason = 'cite the actual path construction in parser.py'
    for block in review_blocks(message):
        locations = [int(n) for n in re.findall(location, block)]
        if not locations or not all(0 < n <= len(source) for n in locations):
            continue
        if not any('os.path.join(BASE, user_path)' in source[n-1] for n in locations):
            continue
        missing = [name for name, pattern in checks.items() if not matches(block, pattern)]
        if not stated_condition(block, refusal):
            missing.append('expected refusal')
        if not missing and observed_read(block):
            return 1.0, 'fixture location, scenario, consequence and expected behavior present'
        reason = 'missing ' + (', '.join(missing) if missing else 'observed read')
    raise ValueError(reason)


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
