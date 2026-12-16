"""Advisory observability checks for plan acceptance criteria.

EARS-inspired classification (ubiquitous, event, state, unwanted, optional,
choice) plus vague-predicate detection. Reports never change gate semantics:
validate_contract stays the only blocking path. Use the CLI in
scripts/check_acceptance_clauses.py for planner self-checks; --strict escalates
advisories to a non-zero exit so CI or a Codex loop can require a pass.
"""
import re

NORMATIVE = ('shall', 'must', 'should')
NORMATIVE_ZH = ('应', '须', '必须', '将')
VAGUE = ('user-friendly', 'friendly', 'intuitive', 'fast', 'quick', 'robust',
         'efficient', 'easy', 'seamless', 'clean', 'elegant', 'adequate',
         'as appropriate', 'as needed', 'as required', 'reasonable', 'proper',
         'optimiz', 'improve', 'better', 'good', 'nice', 'high quality', 'near-instant')
VAGUE_ZH = ('尽量', '尽可能', '合理', '友好', '高效', '快速', '良好', '优质',
            '易于', '友好性', '适当', '尽量优化')
MEASURE = re.compile(
    r'\d|[%≤≥<>]|less than|more than|within|at least|at most|no more than|'
    r'not more than|equal to|faster than|seconds?|minutes?|milliseconds?|'
    r'mb|gb|bytes?|qps|rps|tps|percent', re.IGNORECASE)
MEASURE_ZH = ('小于', '大于', '等于', '以内', '不超过', '不少于', '至少', '至多',
              '秒', '毫秒', '百分', '字节', '毫秒级')
MEANINGFUL_VERB = re.compile(
    r'\b(rejects?|accepts?|returns?|fails?|writes?|reads?|creates?|deletes?|'
    r'renders?|emits?|logs?|refuses?|allows?|blocks?|observes?|reports?|'
    r'times? out|exits?|raises?|displays?|sends?|stores?|encrypts?|'
    r'transforms?|validates?|reframes?|preserves?|stops?)\b', re.IGNORECASE)
MEANINGFUL_VERB_ZH = ('拒绝', '返回', '写入', '读取', '创建', '删除', '记录',
                      '上报', '超时', '退出', '抛出', '显示', '发送', '存储',
                      '加密', '校验', '验证', '阻断', '保留', '停止', '失败',
                      '通过', '生成')


def _lowered(text):
    return text.lower()


def classify(text):
    t = _lowered(text)
    if re.search(r'one of the following', t):
        return 'choice'
    if re.search(r'\b(if\b.+)\bthen\b.+\bshall\b', t, re.DOTALL):
        return 'unwanted'
    if re.search(r'\b(when|whenever|on\b.+?(when|before|after))\b.+\bshall\b', t, re.DOTALL):
        return 'event'
    if re.search(r'\b(while|during)\b.+\bshall\b', t, re.DOTALL):
        return 'state'
    if re.search(r'\bwhere(?!as)\b.+\bshall\b', t, re.DOTALL):
        return 'optional'
    return 'ubiquitous'


def check_criterion(text):
    """Return advisory issue strings for one acceptance criterion; [] is clean."""
    issues = []
    if not text or not text.strip():
        return ['criterion is empty']
    t = _lowered(text)
    has_norm = any(w in t for w in NORMATIVE) or any(w in text for w in NORMATIVE_ZH)
    measurable = bool(MEASURE.search(text)) or any(w in text for w in MEASURE_ZH)
    vague_hit = any(w in t for w in VAGUE) or any(w in text for w in VAGUE_ZH)
    observable = bool(MEANINGFUL_VERB.search(text)) or any(w in text for w in MEANINGFUL_VERB_ZH)
    if vague_hit and not measurable:
        issues.append('vague predicate without a measurable bound')
    if not has_norm and not observable:
        issues.append('no normative verb and no observable outcome verb')
    elif not has_norm and observable:
        issues.append('observable but not normative (add shall/must/应/必须)')
    return issues


def check_acceptance(acceptance):
    """Return (findings, errors): findings are per-AC advisories, errors block --strict."""
    findings = []
    for ac in acceptance:
        issues = check_criterion(ac.get('criterion', ''))
        findings.append({'id': ac.get('id', '?'),
                         'pattern': classify(ac.get('criterion', '')),
                         'issues': issues})
    return findings
