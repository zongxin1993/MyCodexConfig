#!/usr/bin/env python3
"""Local workflow guard. Engineering evidence, not a security/permission boundary."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import stat
import subprocess
import sys
import time

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from workflow import delivery, grillme, ocr_review
from workflow.shellreads import commands, sed_print
from workflow.snapshot import snapshot

VERSION = 1
CHECK_LOG_VERSION = 2
MAX_BYTES = 2_000_000
MAX_CHECKS = 12
DEFAULT_CHECK_TIMEOUT_SECONDS = 120
# POSIX subprocess may use poll(), whose signed 32-bit timeout is in milliseconds.
MAX_CHECK_TIMEOUT_SECONDS = 2_147_483
REVIEW_PREFIX = 'MYCODEX_REVIEW '
RECOVERY_MARKER = grillme.RECOVERY_MARKER
RECOVERY_HEADER = RECOVERY_MARKER + ' Missing: '
RECOVERY_FOOTER = '. Complete available steps; do not invent evidence.'
ADD_TARGET = r'(?:functions?|functionality|features?|tests?|testing)'
DEV = re.compile(
    r'(?<![a-z0-9_-])(?:'
    r'(?:re-?)?(?:implement|refactor|develop)(?:s|ed|ing)?|fix(?:es|ed|ing)?'
    r'|add[ \t]+(?:'
    rf'.*(?<![a-z0-9_-]){ADD_TARGET}'
    # Accept compounds as the thing to add, such as "add a feature-flag".
    # A lowercase letter distinguishes these terms from IDs such as TEST-CASE.
    r'|(?:(?:an?|the|some|new|more|automated)[ \t]+)*'
    rf'(?=[a-z0-9-]*(?-i:[a-z]))(?:[a-z0-9]+-)*{ADD_TARGET}(?:-[a-z0-9]+)*'
    r')'
    r')(?![a-z0-9_-])'
    r'|实现|开发|修复|重构|修改|改成|改为|调整|新增|(?:增加|添加|补上).*(?:功能|测试)|按.*方案.*实施'
    r'|^(?:please\s+)?(?:modify|edit|change|update)\s+',
    re.I,
)
# Normalize only for development intent. Approvals and controls match the original prompt.
REQUEST_PREFIX = re.compile(
    r'^(?:(?:请问|请|麻烦|能否|能不能|可以)?(?:帮我|帮忙)|请问|请|麻烦|能否|能不能|可以|'
    r'(?:(?:can|could|would|will)\s+you\s+)?please\b|(?:can|could|would|will)\s+you\b)'
    r'[\s，,:：]*', re.I)
READ_ONLY_SCOPE = re.compile(r'^(?:只读|先只|翻译|translate\b|read[-_ ]only\b|review only\b)', re.I)
READONLY = re.compile(
    r'^(?:(?:先|再|然后)?(?:评估|调研|解释|审计|检查|分析|查看|说明|查询|告诉我|看一下)|'
    r'(?:explain|review|audit|analy[sz]e|check|status of|tell me|show me|describe)\b)', re.I)
# Request prefixes such as "Could you" are stripped before testing auxiliaries.
INTERROGATIVE = re.compile(
    r'^(?:am|is|are|was|were|do|does|did|have|has|had|can|could|will|would|should|must|may|might)\b|'
    r'^(?:(?:explain|describe|tell me|show me)\s+)?(?:what|why|who|whose|when|where|which|whether)\b|'
    r'\bhow\b|如何|怎么|怎样|为什么', re.I)
QUESTION = re.compile(
    INTERROGATIVE.pattern + r'|是否|有哪些|能否|到哪|什么|多少|[吗呢么]$|'
    r'([\u3400-\u9fff]{1,2})[不没]\1|(?:进度|进展)\s*(?:了|情况)?$', re.I)
SESSION_ID_QUERY = re.compile(
    r'(?:(?:当前|本|这个)?会话[ \t]*(?:id|编号)|(?:current[ \t]+)?session[ \t]+id)[。.]?', re.I)
STATUS_TOPIC = re.compile(r'进度|进展|\b(?:progress|status)\b', re.I)
CONDITION = re.compile(
    r'^(?:(?:如果|若|如)?(?:发现|存在|有|出现).+?(?:就|则|的话|(?=请))|必要时|'
    r'(?:如果|若|如)?有(?:问题|错误|缺陷)|if (?:needed|necessary|required)\b)\s*', re.I)
ACTION = re.compile(
    r'^(?:请|直接|进行|执行|帮我|尝试|再|先|马上|立即|please\s+)*'
    r'(?:(?:修复|修改|解决|实施|实现|重构|开发|提交|推送|新增|添加|更新|调整)'
    r'(?!\s*(?:是否|有没有|了吗|过的|后的|前的|了|过|的|结果|记录|情况|得怎么样|时间))'
    r'|(?:fix|modify|implement|edit|update|push|commit|refactor|add)\b)', re.I)
REQUEST_END = re.compile(r'(?<!不要)(?<!不)(?<!别)(?:修复|修改|调整|解决|重构)一下$')
SEQUENCE = re.compile(r'(?:并且?|然后|之后|随后|接着|再|后|\band\b|\bthen\b)\s*', re.I)
EXPLANATION = re.compile(SEQUENCE.pattern + r'(?:解释|说明|告诉我|explain\b|describe\b)', re.I)
SENTENCE = re.compile(r'[。！!；;\n]+|(?<=[?？])|\.(?=\s|$)')
COMMA = re.compile(r'[，,]+')
RESOLVE = re.compile(r'^(?:按(?:照)?.{0,30}(?:建议|计划|方案)[，, ]*)?(?:先)?解决')
NEW_TASK = re.compile(r'^\s*(?:新任务|新需求|另一个任务|new task)\s*[:：]\s*\S', re.I)
PAUSE = re.compile(r'^(?:停止|暂停|取消|stop|pause|cancel)(?:\b|任务|开发|执行|一下|工作|$)', re.I)
APPROVE = re.compile(r'(?:批准计划|approve plan) ([0-9a-f]{64})')
RESUME = re.compile(r'^(?:继续修复|执行修复|恢复(?:任务|开发|执行|工作)?|继续(?:任务|开发|执行|工作)?|resume(?: task| development| work)?)[。.!]?$')
SPAWN_TOOLS = ('spawn_agent', 'Agent', 'functions.spawn_agent', 'collaborationspawn_agent')
SHELL_TOOLS = ('Bash', 'exec_command', 'functions.exec_command')
FILE_WRITE_TOOLS = ('apply_patch', 'Edit', 'Write')
MCP_TOOL = 'mcp__quality__quality_info'
WORKFLOW_SKILL = Path('skills/codex-workflow/SKILL.md')
RECEIPT_KEYS = {'kind', 'subject', 'verdict', 'findings', 'closed', 'request'}


def json_bytes(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False).encode()


def digest(value):
    try:
        data = json_bytes(value)
    except RecursionError as exc:
        raise ValueError('JSON nesting limit exceeded') from exc
    return hashlib.sha256(data).hexdigest()


def decode_json(data):
    try:
        return json.loads(data)
    except RecursionError as exc:
        raise ValueError('JSON nesting limit exceeded') from exc


def safe(path):
    path = Path(path).absolute()
    for part in (path, *path.parents):
        if part.is_symlink():
            raise ValueError('Symlink state/artifact refused')
    return path


def codex_home(directory):
    directory = Path(directory).absolute()
    if directory.parts[-4:] == ('.local', 'state', 'mycodexconfig', 'guard'):
        return directory.parents[3] / '.codex'
    return None


@contextmanager
def open_regular_artifact(path):
    fd = os.open(safe(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError('State/artifact is not a regular file')
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            yield stream, info
    finally:
        os.close(fd)


def read_artifact(path):
    with open_regular_artifact(path) as (stream, info):
        if info.st_size > MAX_BYTES:
            raise ValueError('State/artifact too large')
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError('State/artifact too large')
    return raw


def load(path):
    return decode_json(read_artifact(path).decode('utf-8'))


def atomic(path, value):
    path = safe(path)
    data = json_bytes(value)
    if len(data) > MAX_BYTES:
        raise ValueError('State size limit')
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.{secrets.token_hex(8)}')
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'wb') as out:
            out.write(data); out.flush(); os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return data


def git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args], stderr=subprocess.DEVNULL,
                                   text=True, timeout=5).strip()


def identity(root):
    root = safe(root).resolve(strict=True)
    checkout = Path(git(root, 'rev-parse', '--show-toplevel')).resolve()
    gd = Path(git(root, 'rev-parse', '--absolute-git-dir')).resolve()
    common = Path(git(root, 'rev-parse', '--path-format=absolute', '--git-common-dir')).resolve()
    linked = gd != common and common / 'worktrees' in gd.parents
    return {'root': str(checkout), 'common': str(common), 'isolated': linked, 'git_dir': str(gd)}


class Store:
    def __init__(self, directory, session):
        if not isinstance(session, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,160}', session):
            raise ValueError('Invalid actual session ID')
        self.directory = safe(directory)
        self.session = session
        self.key = hashlib.sha256(session.encode()).hexdigest()
        self.path = self.directory / (self.key + '.json')

    def read(self):
        state = load(self.path)
        if (not isinstance(state, dict) or state.get('version') != VERSION
                or state.get('session') != self.session or type(state.get('active')) is not bool
                or not isinstance(state.get('phase'), str) or type(state.get('attempts')) is not int
                or type(state.get('mcc_enabled', True)) is not bool
                or not isinstance(state.get('reviews'), list)):
            raise ValueError('Invalid guard state snapshot')
        return state

    def check_log(self, run, index):
        if not isinstance(run, str) or not re.fullmatch(r'[0-9a-f]{32}', run):
            raise ValueError('Invalid check run ID')
        return self.directory / 'logs' / f'{self.key}-{run}-{index}.json'

    def ocr_log(self, request):
        return self.directory / 'ocr-review' / f'{self.key}-{request}.json'

    def archive_reviews(self, reviews):
        if not reviews:
            return
        archive = {'session': self.session, 'reviews': reviews}
        path = self.directory / 'review-archive' / f'{self.key}-{digest(archive)}.json'
        atomic(path, archive)

    @contextmanager
    def locked(self, *, wait_for_release=False):
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock = safe(self.directory / (self.key + '.lock'))
        fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'a') as stream:
            if wait_for_release:
                fcntl.flock(stream, fcntl.LOCK_EX)
            else:
                deadline = time.monotonic() + 3
                while True:
                    try:
                        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if time.monotonic() > deadline:
                            raise ValueError('Guard state busy')
                        time.sleep(.02)
            state = self.read() if self.path.exists() else None
            yield state
            if state is not None: atomic(self.path, state)


def context(event, text):
    return {'hookSpecificOutput': {'hookEventName': event, 'additionalContext': text}}


def deny(reason):
    return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
                                   'permissionDecisionReason': reason}}


def valid_root(state, path):
    fact = identity(path)
    if fact['common'] != state['common']:
        raise ValueError('Task cannot move to another repository')
    return fact


NATIVE_REQUIRED = ('Use this session’s native Codex worktree. Request Worktree or Handoff in Codex; '
                   'if unavailable or cancelled, stop. Never create a manual or temporary fallback.')


def native_owner(root, git_dir, session):
    # Desktop chooses the worktree root. Verify its per-checkout metadata, not a hardcoded prefix.
    try:
        root, gd = Path(root), Path(git_dir)
        marker = safe(root.parent / '.codex-worktree-name')
        if not marker.is_file() or gd.parent.name != 'worktrees':
            return False
        if read_artifact(root / '.git').decode().rstrip() != 'gitdir: ' + str(gd):
            return False
        if read_artifact(gd / 'gitdir').decode().rstrip() != str(root / '.git'):
            return False
        info = load(gd / 'codex-thread.json')
        return (isinstance(info, dict) and type(info.get('version')) is int and info['version'] == 1
                and info.get('ownerThreadId') == session)
    except (OSError, ValueError):
        return False


def binding_valid(state):
    # Pre-upgrade bindings last only until reset_task. Every new bind records the Git directory.
    return ('native_git_dir' not in state or
            native_owner(state['worktree'], state['native_git_dir'], state['session']))


def manual_add(argv, depth=0):
    # Match the Git subcommand, not paths passed to git log or quoted search terms.
    for i, arg in enumerate(argv):
        name = Path(arg).name
        if name == 'git':
            pos = i + 1
            while pos < len(argv) and argv[pos].startswith('-'):
                option = argv[pos]
                pos += 2 if option in ('-C', '-c', '--git-dir', '--work-tree', '--namespace',
                                       '--config-env', '--super-prefix') else 1
            return argv[pos:pos + 2] == ['worktree', 'add']
        if (name in ('sh', 'bash', 'zsh', 'dash') and i + 2 < len(argv)
                and argv[i + 1].startswith('-') and 'c' in argv[i + 1]):
            return manual_worktree_command(argv[i + 2], depth + 1)
    return False


def ambiguous_add(part, depth):
    # Expansions and redirects can obscure Git options or split the arguments.
    # Keep the veto local to a command with both static subcommand words.
    if manual_add(part, depth):
        return True
    for i, arg in enumerate(part):
        if Path(arg.lstrip('$(')).name != 'git':
            continue
        if part[i + 1:i + 2] in (['log'], ['show'], ['diff'], ['grep']):
            continue
        if 'worktree' in part[i + 1:] and 'add' in part[part.index('worktree', i + 1) + 1:]:
            return True
    return False


def manual_worktree_command(command, depth=0):
    if not isinstance(command, str):
        return False
    command = command.replace('\\\n', '')
    if 'worktree' not in command:
        return False
    if depth >= 4:
        return True
    parts = commands(command)
    if parts is not None:
        return any(manual_add(part, depth) for part in parts)
    # Variables and redirections are outside the read-only grammar. Tokenize
    # static words without expanding anything or granting read permission.
    lexer = shlex.shlex(command, posix=True, punctuation_chars=';&|<>\n')
    lexer.whitespace_split = True
    lexer.whitespace = ' \t\r'
    lexer.commenters = ''
    part = []
    try:
        for token in lexer:
            if token and all(c in ';&|\n' for c in token):
                if ambiguous_add(part, depth):
                    return True
                part = []
            else:
                part.append(token)
    except ValueError:
        return True
    return ambiguous_add(part, depth)


def parse_checks(manifest):
    if not isinstance(manifest, list) or not 1 <= len(manifest) <= MAX_CHECKS:
        raise ValueError(f'Declare 1..{MAX_CHECKS} approved checks')
    checks = []
    for index, entry in enumerate(manifest, start=1):
        argv = entry
        timeout = DEFAULT_CHECK_TIMEOUT_SECONDS
        if isinstance(entry, dict):
            if entry.keys() != {'argv', 'timeout_seconds'}:
                raise ValueError(f'Invalid check {index}: expected argv and timeout_seconds fields')
            argv = entry['argv']
            timeout = entry['timeout_seconds']
            if type(timeout) is not int or not 1 <= timeout <= MAX_CHECK_TIMEOUT_SECONDS:
                raise ValueError(f'Invalid check {index}: timeout_seconds must be an integer '
                                 f'from 1 to {MAX_CHECK_TIMEOUT_SECONDS}')
        if (not isinstance(argv, list) or not argv
                or any(not isinstance(arg, str) or not arg or len(arg) > 4000 for arg in argv)):
            raise ValueError(f'Invalid check {index}: invalid argv')
        checks.append((argv, timeout))
    return checks


def current_checks(state):
    plan = state.get('plan')
    if not plan or not plan.get('grill') or grillme.current(state, load) != plan['grill']:
        return None
    try:
        manifest = load(plan['checks_file'])
        if plan_digest(plan, manifest) == plan['hash']:
            return parse_checks(manifest)
    except (OSError, ValueError):
        pass
    return None


def plan_current(state):
    return current_checks(state) is not None


def plan_text(path):
    return read_artifact(path).decode('utf-8').replace('\r\n', '\n').replace('\r', '\n')


def plan_digest(plan, checks):
    return digest({'text': plan_text(plan['file']), 'checks': checks, 'grill': plan['grill']})


def source_id(state):
    if not state.get('worktree'): raise ValueError('No isolated worktree bound')
    fact = valid_root(state, state['worktree'])
    if not binding_valid(state): raise ValueError(NATIVE_REQUIRED)
    if not fact['isolated']: raise ValueError('Worktree no longer isolated')
    return snapshot(state['worktree'])['id']


def current_source(state):
    try:
        return source_id(state)
    except (ValueError, OSError, subprocess.SubprocessError):
        return None


def finding_openers(reviews, kind):
    opened = {}
    for review in reviews:
        if review['kind'] == kind:
            if review['verdict'] == 'PASS' or (kind == 'code' and review['verdict'] == 'BLOCKED'):
                for finding in review['closed']:
                    opened.pop(finding, None)
            for finding in review['findings']:
                opened[finding] = review['request']
    return opened


def open_findings(reviews, kind):
    return set(finding_openers(reviews, kind))


def legacy_plan(state):
    return bool(state.get('plan')) and 'grill' not in state['plan']


def historical(state):
    return state['phase'] == 'verified' and legacy_plan(state)


def historical_checks(plan):
    # Only for diagnostics. Never accepted by plan_current or pending.
    try:
        manifest = load(plan['checks_file'])
        if digest({'text': plan_text(plan['file']), 'checks': manifest}) == plan['hash']:
            return parse_checks(manifest)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def pending(state):
    if legacy_plan(state):
        return ['GrillMe: pre-upgrade plan. Start 新任务：<request>, repeat analysis and obtain fresh approval.']
    reasons = []
    if not grillme.current(state, load):
        info = state.get('grill', {})
        if info and info.get('version') != grillme.VERSION:
            reasons.append(grillme.UPGRADE)
        elif info.get('open'):
            reasons.append('GrillMe: ask remaining questions ' + ', '.join(info['open']))
        else:
            reasons.append('GrillMe: read references/grillme.md, resolve pending rounds and record with guard grill')
    return reasons + plan_reasons(state, plan_current(state))


def plan_reasons(state, matches):
    reasons = []
    if not state.get('skill_read'): reasons.append('read codex-workflow SKILL.md completely')
    if not state.get('plan'): reasons.append('record requirements, plan and check commands with guard plan')
    elif not matches: reasons.append('plan/check manifest changed; re-record and obtain approval')
    if state.get('approved') != state.get('plan', {}).get('hash') or not state.get('approved'): reasons.append('wait for direct user approval naming the current plan hash')
    if state.get('mcp') != 'native':
        reasons.append('quality MCP missing/unverified; expose and invoke quality_info; report degradation')
    if not state.get('worktree'): reasons.append('bind a real isolated worktree via Codex')
    elif not binding_valid(state): reasons.append(NATIVE_REQUIRED)
    plan = state.get('plan', {})
    reviews = state.get('reviews', [])
    plan_reviews = [r for r in reviews if r['kind'] == 'plan' and r['subject'] == plan.get('hash')]
    if not plan_reviews or plan_reviews[-1]['verdict'] != 'PASS':
        reasons.append('obtain independent plan review bound to current plan hash')
    opened = open_findings(reviews, 'plan')
    if opened: reasons.append('independently close plan findings: ' + ','.join(sorted(opened)))
    if state.get('review_identity_unavailable'):
        reasons.append('native review dispatch result lacks the actual agent ID required to bind the receipt')
    return reasons


def check_log_outcome(test, store, worktree, checks, *, complete):
    logs = test['logs']
    code = test['exit_code']
    if not isinstance(logs, list) or (complete and type(code) is not int):
        raise ValueError('Invalid check result')
    count = len(checks) if checks is not None else None
    legacy = 'log_version' not in test
    if not legacy and test['log_version'] != CHECK_LOG_VERSION:
        raise ValueError('Invalid check log format')
    if not legacy and complete:
        recorded_count = test['command_count']
        if (type(recorded_count) is not int or not 1 <= recorded_count <= MAX_CHECKS
                or (count is not None and recorded_count != count)):
            raise ValueError('Invalid check command count')
        count = recorded_count
    if count is not None and len(logs) > count:
        raise ValueError('Unexpected check logs')

    log_exit = 0
    timed_out = None
    for index, log in enumerate(logs):
        path = store.check_log(test['run'], index)
        if log_exit or log['file'] != str(path):
            raise ValueError('Unexpected check log path or sequence')
        raw = read_artifact(path)
        if hashlib.sha256(raw).hexdigest() != log['hash']:
            raise ValueError('Changed check log')
        value = decode_json(raw)
        log_exit = value['exit_code']
        timed_out = value.get('timed_out')
        argv = value['argv']
        if legacy:
            if any(key in value for key in ('run', 'index', 'timed_out')):
                raise ValueError('Unexpected versioned log in legacy check run')
        elif (value['run'] != test['run'] or type(value['index']) is not int
              or value['index'] != index or type(timed_out) is not bool):
            raise ValueError('Check log does not bind the run and command')
        if (value['source'] != test['source'] or value['cwd'] != worktree or type(log_exit) is not int
                or not isinstance(value['output'], str) or not isinstance(argv, list) or not argv
                or any(not isinstance(arg, str) or not arg for arg in argv)
                or (checks is not None and argv != checks[index][0])
                or (timed_out and log_exit != 124)):
            raise ValueError('Invalid check log')

    if not complete:
        return None
    # Older guards recorded internal failures as 125, with only any completed prefix.
    if legacy and code == 125 and log_exit == 0:
        return None
    if not logs or log_exit != code or (code == 0 and count is not None and len(logs) != count):
        raise ValueError('Incomplete or inconsistent check logs')
    return code, timed_out, value['output']


def check_reasons(state, store, sid):
    return check_evidence(state, store, sid, current_checks(state))


def check_evidence(state, store, sid, checks, *, guidance=None):
    rerun = 'run approved checks on current source using guard check'
    test = state.get('test')
    if not test:
        return [rerun + ': checks were not run']
    complete = test.get('status') == 'complete'
    reasons = []
    if not complete:
        detail = {'running': 'checks are still running', 'cancelled': 'check run was paused',
                  'error': 'check execution did not complete'}.get(test.get('status'), 'incomplete check run')
        reasons.append(rerun + ': ' + detail)

    if test.get('plan') != state.get('plan', {}).get('hash'):
        checks = None
    if not sid or test.get('source') != sid or checks is None:
        reasons.append(rerun + ': check evidence is stale')
    try:
        outcome = check_log_outcome(test, store, state.get('worktree'), checks, complete=complete)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return reasons + ['test log integrity failure; ' + rerun]
    if reasons:
        return reasons
    if outcome is None:
        return [rerun + ': check execution did not complete']
    code, timed_out, output = outcome
    if not code:
        return []
    command = f'check {len(test["logs"])}'
    if timed_out:
        return [f'{command} timed out (exit code {code}); {rerun}']
    if code == 124 and timed_out is None:
        return [f'{command} failed (exit code 124, timeout unconfirmed in legacy log); {rerun}']
    # Only inspect the validated failing log. Never interpolate tool output into a prompt.
    if guidance is not None and re.search(
            r'(?m)^Error response from daemon: network [A-Za-z0-9_.-]+ not found\r?$', output):
        guidance.append('Environment blocker: check reported a missing Docker network. '
                        'Confirm the intended environment and request authorization before changing it')
    return [f'{command} failed (exit code {code}); {rerun}']


def historical_receipt_errors(state):
    basis = state.get('approval_basis')
    if not isinstance(basis, str) or not re.fullmatch('[0-9a-f]{64}', basis):
        return ['historical approval evidence missing or invalid']
    for review in state['reviews']:
        if (not isinstance(review, dict) or not RECEIPT_KEYS.issubset(review)
                or not isinstance(review.get('agent'), str) or not review['agent']
                or review['agent'] == state['session']):
            return ['invalid historical independent review receipt']
        try:
            validate_review(review)
        except ValueError as exc:
            return ['invalid historical review: ' + str(exc)]
    if not isinstance(state.get('test', {}), dict):
        return ['invalid historical check receipt']
    return []


FINDING_GUIDANCE = {
    'code': 'Code defect [{}]: repair and retest',
    'environment': 'Environment blocker [{}]: confirm prerequisites and rerun in the authorized environment',
    'evidence': 'Insufficient evidence [{}]: collect the missing verification results',
}


def finding_guidance(reviews, openers):
    groups = {}
    for review in reviews:
        if review['kind'] != 'code':
            continue
        types = review.get('finding_types')
        for finding in review['findings']:
            if openers.get(finding) == review['request']:
                category = types.get(finding) if isinstance(types, dict) else None
                if not isinstance(category, str) or category not in FINDING_GUIDANCE:
                    category = None
                groups.setdefault(category, set()).add(finding)
    neutral = 'Unclassified findings [{}]: inspect the independent review before deciding what to change'
    return [FINDING_GUIDANCE.get(category, neutral).format(', '.join(sorted(ids)))
            for category, ids in groups.items()]


def completion_reasons(state, store, sid, *, recovery_basis=None):
    guidance = []
    if historical(state):
        errors = historical_receipt_errors(state)
        if errors:
            return errors
        checks = historical_checks(state['plan'])
        reasons = plan_reasons(state, checks is not None)
        check_problems = check_evidence(state, store, sid, checks)
    elif legacy_plan(state):
        return pending(state)
    else:
        reasons = pending(state)
        check_problems = check_evidence(state, store, sid, current_checks(state), guidance=guidance)
    reasons.extend(check_problems)
    plan = state.get('plan', {}).get('hash')
    test = state.get('test', {})
    reviews = state['reviews']
    current = [r for r in reviews if r['kind'] == 'code' and r['subject'] == sid
               and r.get('plan') == plan and r.get('run') == test.get('run')
               and r.get('worktree') == state.get('worktree')]
    if current and current[-1]['verdict'] == 'BLOCKED':
        reasons.append('latest independent code review on current source is BLOCKED; a passing review is required')
    elif (check_problems or not current or current[-1]['verdict'] != 'PASS'
          or current[-1].get('check_logs') != digest(test.get('logs'))):
        reasons.append('obtain independent code review on current source')
    opened = finding_openers(reviews, 'code')
    if recovery_basis is not None:
        # Preserve pre-upgrade retry keys. A wording change is not new evidence.
        recovery_basis.extend(reasons)
        if opened:
            recovery_basis.append('repair, retest and independently close findings: ' + ','.join(sorted(opened)))
    if check_problems and state.get('test', {}).get('status') != 'running':
        guidance.append('Insufficient evidence: a complete successful run of the approved checks is required')
    if opened:
        guidance.extend(finding_guidance(reviews, opened))
        guidance.append('After successful checks, independently close findings: ' + ','.join(sorted(opened)))
    return reasons + guidance


def base_context(state, directory):
    helper = Path(__file__).resolve()
    skill = shlex.quote(str(helper.parents[1] / WORKFLOW_SKILL))
    return ('[MyCodexConfig guard] Read the complete codex-workflow skill at ' + skill + ' before substantive development. '
            'Mandatory GrillMe before planning: cat ' + shlex.quote(str(helper.parents[1] / grillme.GUIDE)) +
            ' then use guard.py bind/grill/status/plan/check in the installed release; record actual session ID from this hook. '
            'Do not invent approvals, native MCP calls, test results or independent review. '
            'Primary source is read-only. Use only this session’s native Codex worktree. No manual fallback. '
            'If paused or waiting for user approval, stop and state the missing decision. '
            'First call review-request --kind plan|code, then dispatch a fresh independent reviewer using '
            'the exact task_name returned and include the review nonce in the instructions. '
            'Independent reviewer final line protocol: MYCODEX_REVIEW followed by JSON with request=nonce, kind=plan|code, '
            'subject=current plan hash|source snapshot, verdict=PASS|BLOCKED, findings=[stable IDs], closed=[IDs]. '
            'Only BLOCKED code reviews may add finding_types mapping open IDs to code, environment or evidence. '
            'With current successful checks, a BLOCKED code review may close verified prior findings while reporting other open IDs. '
            'Reviewer must read actual plan/source/tests and codex-quality-review; never merely echo this protocol. '
            'Approval requires the direct user prompt: approve plan <current plan hash>. '
            'Interpreter: ' + shlex.quote(sys.executable) + '; Helper: '
            + shlex.quote(str(helper)) + '; arguments: --state-dir '
            + shlex.quote(str(directory)) + ' --session ' + state['session'] + '; phase: ' + state.get('phase', 'idle'))


def guard_python(executable):
    path = Path(executable)
    if not path.is_absolute() and not re.fullmatch(r'python(?:3(?:\.\d+)?)?', path.name):
        return False
    resolved = shutil.which(executable)
    return resolved is not None and Path(resolved).resolve() == Path(sys.executable).resolve()


def git_query(args):
    if args == ['branch', '--show-current']:
        return True
    if args[:1] == ['grep']:
        terms = args[1:]
        while terms and terms[0] in ('-n', '-F', '-i', '-l', '--line-number', '--fixed-strings'):
            terms = terms[1:]
        return bool(terms and all(re.fullmatch(r'[\w./][\w./ :+-]*', term) for term in terms))
    if args[:1] == ['ls-remote']:
        refs = args[1:]
        while refs and refs[0] in ('--symref', '--refs', '--heads', '--tags', '--exit-code'):
            refs = refs[1:]
        return bool(refs and re.fullmatch(r'[\w][\w.-]*', refs[0])
                    and all(re.fullmatch(r'HEAD|refs/[\w./-]+', ref) for ref in refs[1:]))
    return False


def read_only_command(command, *, allow_workflow_setup=True):
    # A conservative convenience classifier, not arbitrary shell semantic analysis.
    segments = commands(command)
    if segments is None: return False
    for part in segments:
        if not part: continue
        if part[:2] == ['rtk', 'read']:
            return grillme.guide_command(Path(__file__).resolve().parents[1], command)
        if part[:2] == ['rtk', 'bypass']: part = part[2:]
        if not part: return False
        cmd = Path(part[0]).name
        if cmd in ('pwd', 'cat', 'head', 'tail', 'ls', 'wc', 'stat', 'which'): continue
        if cmd == 'rg' and not any(t.startswith('--pre') for t in part): continue
        if cmd == 'sed' and sed_print(part[1:]): continue
        if cmd == 'git':
            args = part[1:]
            if args[:1] == ['-C']: args = args[2:]
            if any(arg.partition('=')[0] in ('--output', '--ext-diff', '--textconv') for arg in args[1:]):
                return False
            if args and args[0] in ('status', 'diff', 'log', 'show', 'rev-parse', 'rev-list', 'ls-files', 'ls-tree'): continue
            if args in (['remote', '-v'], ['remote', '--verbose']): continue
            if git_query(args): continue
            if args[:2] == ['worktree', 'list']: continue
        # Own helper performs its own validation; do not bless arbitrary Python.
        if (allow_workflow_setup and cmd.startswith('python') and len(part) >= 3
                and Path(part[1]).resolve() == Path(__file__).resolve()):
            if any(x in part[2:] for x in ('status', 'plan', 'grill', 'bind', 'check', 'mcp-missing', 'review-request')): continue
        return False
    return True


def shell_command(tool_input):
    if not isinstance(tool_input, dict):
        return None
    if 'command' in tool_input and 'cmd' in tool_input and tool_input['command'] != tool_input['cmd']:
        return None
    return tool_input.get('command', tool_input.get('cmd'))


IDLE_STATUS_FLAGS = frozenset((
    '--short', '-s', '--branch', '-b', '-sb', '-bs', '-z', '--porcelain',
    '--porcelain=v1', '--porcelain=v2', '--untracked-files=no', '--untracked-files=all',
))


def idle_checkout_probe(event, fact):
    """Recognize only standalone status and marker probes in the event checkout."""
    inp = event.get('tool_input')
    parts = commands(shell_command(inp), compound=False)
    if not parts or len(parts) != 1:
        return False
    if event.get('tool_target_is_remote') or inp.get('environment_id') is not None:
        return False
    cwd = event['cwd']
    if any(inp.get(key, cwd) != cwd for key in ('workdir', 'cwd')):
        return False
    argv = parts[0]
    if argv[:2] == ['rtk', 'git']:
        argv = argv[1:]
    elif argv[:2] == ['rtk', 'bypass']:
        argv = argv[2:]
    if argv[:1] == ['git']:
        args = argv[1:]
        if args[:1] == ['--no-optional-locks']:
            args = args[1:]
        elif not fact['isolated']:
            # Do not extend the primary checkout exception to index refreshes.
            return False
        return args[:1] == ['status'] and all(arg in IDLE_STATUS_FLAGS for arg in args[1:])
    if (not fact['isolated'] or len(argv) != 3 or argv[0] != 'test'
            or argv[1] not in ('-e', '-f')):
        return False
    markers = (Path(fact['root']).parent / '.codex-worktree-name',
               Path(fact['git_dir']) / 'codex-thread.json')
    return any(argv[2] in (str(path), os.path.relpath(path, cwd)) for path in markers)


def status_query(event, store):
    if event.get('tool_name') not in SHELL_TOOLS:
        return False
    parts = commands(shell_command(event.get('tool_input')), compound=False)
    if not parts or len(parts) != 1:
        return False
    argv = parts[0]
    if not 5 <= len(argv) <= 7 or not guard_python(argv[0]):
        return False
    helper = Path(argv[1])
    if not helper.is_absolute() or helper.resolve() != Path(__file__).resolve():
        return False
    remaining = {'--state-dir': str(store.directory), '--session': store.session}
    action_seen = False
    arguments = iter(argv[2:])
    for argument in arguments:
        if argument == 'status' and not action_seen:
            action_seen = True
            continue
        option, separator, value = argument.partition('=')
        expected = remaining.pop(option, None)
        if expected is None or (value if separator else next(arguments, None)) != expected:
            return False
    return action_seen and not remaining


PATCH_FILE_HEADER = re.compile(r'^\*\*\* (Add File|Update File|Delete File|Move to):')


def patch_paths(command):
    names = []
    has_file = False
    in_update = False
    for raw in command.split('\n'):
        line = raw.removesuffix('\r')
        if in_update and line.startswith(' '):
            # The native parser reads space-prefixed lines in updates as context.
            continue
        header = line.lstrip()
        if header.startswith('*** Environment ID:'):
            raise ValueError('Cannot confirm local patch environment')
        match = PATCH_FILE_HEADER.match(header)
        if not match:
            if header.rstrip() in ('*** Begin Patch', '*** End Patch'):
                in_update = False
            continue
        endpoint = header[match.end():]
        name = endpoint[1:]
        # A native parser may trim these headers differently. Refuse the whole
        # patch when the spelling of any endpoint is ambiguous.
        if (header != line or not endpoint.startswith(' ') or not name
                or name != name.strip() or '\r' in name):
            raise ValueError('Ambiguous patch file target')
        names.append(name)
        if match[1] != 'Move to':
            has_file = True
            in_update = match[1] == 'Update File'
    if not has_file:
        raise ValueError('Missing actual file target')
    return names


def file_input(inp, *keys):
    values = [inp[key] for key in keys if key in inp]
    if not values:
        return None
    first = values[0]
    if not isinstance(first, str) or not first or any(value != first for value in values[1:]):
        raise ValueError('Ambiguous file tool input')
    return first


def file_names(tool, inp):
    if tool == 'apply_patch':
        command = file_input(inp, 'patch', 'input', 'command', 'cmd')
        names = patch_paths(command) if command is not None else []
    else:
        name = file_input(inp, 'file_path', 'path')
        names = [name] if name is not None else []
    if not names or any('\0' in name for name in names):
        raise ValueError('Missing or invalid file target')
    return [Path(name) for name in names]


def file_worktree(state, fact, *, absolute_from_default):
    bound = state.get('worktree')
    if bound and not binding_valid(state):
        return None
    if not bound and not native_owner(fact['root'], fact['git_dir'], state['session']):
        return None
    if fact['isolated'] and (not bound or fact['root'] == bound):
        return Path(fact['root'])
    if bound and not fact['isolated'] and absolute_from_default:
        linked = valid_root(state, bound)
        if linked['isolated'] and linked['root'] == bound:
            return Path(bound)
    return None


def is_git_metadata_directory(path):
    head = path / 'HEAD'
    if not (head.is_file() or head.is_symlink()):
        return False
    # Ask Git about this directory itself. Repository discovery would see the
    # outer worktree for ordinary directories containing a file named HEAD.
    try:
        git(path, 'rev-parse', '--resolve-git-dir', '.')
    except subprocess.CalledProcessError:
        return False
    return True


def inside_file_worktree(root, path):
    if root not in path.parents:
        return False
    for parent in (path, *path.parents):
        if parent == root:
            return True
        marker = parent / '.git'
        if (parent.name.casefold() == '.git' or marker.exists() or marker.is_symlink()
                or is_git_metadata_directory(parent)):
            return False
    return False


def planning_paths(paths, root):
    root = Path(root)
    allowed = (root / '.quality', root / 'docs/superpowers/plans')
    return all(any(p != a and a in p.parents for a in allowed) for p in paths)


def validate_review(value):
    if value['kind'] not in ('plan', 'code') or value['verdict'] not in ('PASS', 'BLOCKED'): raise ValueError('Invalid verdict')
    for k in ('findings', 'closed'):
        if not isinstance(value[k], list) or len(value[k]) > 100 or any(not isinstance(x, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', x) for x in value[k]):
            raise ValueError('Invalid finding IDs')
    if value['verdict'] == 'PASS' and value['findings']: raise ValueError('PASS cannot contain open findings')
    if 'finding_types' in value:
        types = value['finding_types']
        if (value['kind'] != 'code' or value['verdict'] != 'BLOCKED' or not isinstance(types, dict)
                or not types.keys() <= set(value['findings'])
                or any(not isinstance(t, str) or t not in FINDING_GUIDANCE for t in types.values())):
            raise ValueError('Invalid finding types')
    if value['verdict'] == 'BLOCKED':
        if not value['findings']:
            raise ValueError('BLOCKED requires open findings')
        if value['kind'] == 'plan' and value['closed']:
            raise ValueError('BLOCKED plan review cannot close findings')
        if set(value['findings']).intersection(value['closed']):
            raise ValueError('A finding cannot be both open and closed in one review')


def receipt(state, event, store):
    agent = event.get('agent_id')
    if agent not in state.get('agents', {}) or agent == state['session']: return
    dispatched = state['agents'][agent]
    if event.get('turn_id') != dispatched['child_turn']: return
    text = event.get('last_assistant_message') or ''
    lines = text.strip().splitlines()
    if not lines or not lines[-1].startswith(REVIEW_PREFIX): return
    value = decode_json(lines[-1][len(REVIEW_PREFIX):])
    if not isinstance(value, dict) or set(value) - {'finding_types'} != RECEIPT_KEYS:
        raise ValueError('Invalid reviewer receipt')
    validate_review(value)
    expected = state.get('plan', {}).get('hash') if value['kind'] == 'plan' else source_id(state)
    if not plan_current(state) or value['subject'] != expected: raise ValueError('Review has stale subject')
    if value['request'] != dispatched['request'] or value['kind'] != dispatched['kind']: raise ValueError('Review request mismatch')
    if dispatched['plan'] != state['plan']['hash']: raise ValueError('Reviewer dispatched on stale plan')
    if value['kind'] == 'code' and dispatched['source'] != expected: raise ValueError('Source changed during review')
    if value['kind'] == 'code':
        test = state.get('test', {})
        if dispatched['worktree'] != state.get('worktree'):
            raise ValueError('Worktree changed during review')
        if value['verdict'] == 'PASS' or value['closed']:
            purpose = 'Code PASS' if value['verdict'] == 'PASS' else 'Closing code findings'
            if test.get('run') != dispatched['run']:
                raise ValueError(purpose + ' requires the check run visible at dispatch')
            reasons = check_reasons(state, store, expected)
            if reasons:
                raise ValueError(purpose + ' requires current successful checks: ' + '; '.join(reasons))
            if dispatched.get('check_logs') != digest(test['logs']):
                raise ValueError(purpose + ' requires the same successful check evidence at review request')
            value['check_logs'] = dispatched['check_logs']
    value.update(agent=agent, plan=dispatched['plan'], run=dispatched.get('run'),
                 worktree=dispatched.get('worktree'))
    if any(r['request'] == value['request'] for r in state.get('reviews', [])): return
    opened = finding_openers(state['reviews'], value['kind'])
    if any(finding not in opened or dispatched['openers'].get(finding) != opened[finding]
           for finding in value['closed']):
        raise ValueError('Closure must bind the open finding visible at dispatch')
    if len(state['reviews']) >= 100: raise ValueError('Review history limit')
    state.setdefault('reviews', []).append(value)


def response_object(response):
    if isinstance(response, str):
        try: response = decode_json(response)
        except ValueError: return {}
    return response if isinstance(response, dict) else {}


def native_session_metadata(directory, transcript, session):
    home = codex_home(directory)
    if not home or not isinstance(transcript, str):
        return None
    try:
        root = safe(home / 'sessions').resolve(strict=True)
        candidate = safe(transcript).resolve(strict=True)
        if root not in candidate.parents or not candidate.name.endswith('-' + session + '.jsonl'):
            return None
        limit = 65536
        with open_regular_artifact(candidate) as (stream, _):
            header = stream.readline(limit + 1)
        if len(header) > limit:
            return None
        item = decode_json(header)
        if (isinstance(item, dict) and item.get('type') == 'session_meta'
                and isinstance(meta := item.get('payload'), dict)
                and meta.get('id') == session):
            return meta
    except (OSError, ValueError, TypeError):
        pass
    return None


def child_task_path(state, event, directory):
    transcript = event.get('agent_transcript_path') or event.get('transcript_path')
    meta = native_session_metadata(directory, transcript, event['agent_id'])
    if meta is None:
        return None
    try:
        spawn = meta['source']['subagent']['thread_spawn']
        path = meta['agent_path']
        if (meta['parent_thread_id'] == spawn['parent_thread_id'] == state['session']
                and spawn['depth'] == 1 and spawn['agent_path'] == path
                and re.fullmatch(r'/root/mycodex_review_[0-9a-f]{32}', path)):
            return path
    except (KeyError, TypeError):
        pass
    return None


def correlate_review(state, agent, store):
    launches = state.setdefault('launches', {})
    started = state.setdefault('review_starts', {})
    completed = state.setdefault('review_stops', {})
    child = started.get(agent)
    if not child or agent in state['agents']: return
    pairs = [(tool, launch) for tool, launch in launches.items()
             if launch.get('agent') == agent or (child.get('task') and launch.get('task') == child['task'])]
    if len(pairs) != 1: return
    tool, launch = pairs[0]
    launches.pop(tool)
    state.pop('review_identity_unavailable', None)
    state['agents'][agent] = dict(launch['request'], child_turn=started.pop(agent)['turn'])
    if agent in completed:
        receipt(state, completed.pop(agent), store)


def observe_launch(state, event, store):
    tool = event.get('tool_use_id')
    launches = state.setdefault('launches', {})
    launch = launches.get(tool)
    if not launch or launch['turn'] != event.get('turn_id'): return
    payload = response_object(event.get('tool_response'))
    if payload.get('error') or payload.get('isError'):
        launches.pop(tool)
        return
    agent = payload.get('agent_id')
    task = payload.get('task_name')
    if isinstance(agent, str) and agent:
        launch['agent'] = agent
        correlate_review(state, agent, store)
    elif task == '/root/' + launch['request']['task_name']:
        launch['task'] = task
        state['review_identity_unavailable'] = True
        matches = [agent for agent, start in state.get('review_starts', {}).items() if start.get('task') == task]
        if len(matches) == 1: correlate_review(state, matches[0], store)
    else:
        launches.pop(tool)
        state['review_identity_unavailable'] = True


def quality_info_ok(response):
    payload = response_object(response)
    if payload.get('isError', False) is not False or payload.get('error'): return False
    info = payload.get('structuredContent')
    if not isinstance(info, dict): return False
    return (isinstance(info.get('projects'), list) and isinstance(info.get('resources'), list)
            and isinstance(info.get('project_profiles'), dict)
            and info.get('registration_only_writes') is True and info.get('tools_read_only') is False)


def guide_output(response):
    # Shell hooks can deliver either raw text or a serialized result object.
    if isinstance(response, str) and not response.lstrip().startswith(('{', '[')):
        return response[:MAX_BYTES]
    payload = response_object(response)
    if (payload.get('isError') or payload.get('error') or payload.get('exit_code', 0) != 0
            or payload.get('truncated') or payload.get('timed_out')):
        return ''
    for key in ('output', 'stdout', 'aggregated_output', 'text'):
        if key in payload:
            value = payload[key]
            return value[:MAX_BYTES] if isinstance(value, str) else ''
    content = payload.get('content')
    if isinstance(content, list) and len(content) == 1:
        block = content[0]
        if isinstance(block, dict) and block.get('type') == 'text' and isinstance(block.get('text'), str):
            return block['text'][:MAX_BYTES]
    return ''


def observe_tool(state, event, directory):
    name = event.get('tool_name', '')
    response = event.get('tool_response')
    text = response if isinstance(response, str) else json.dumps(response, ensure_ascii=False)
    if len(text) > MAX_BYTES: text = text[:MAX_BYTES]
    if name == MCP_TOOL:
        state['mcp'] = 'native' if quality_info_ok(response) else 'unverified'
    command = shell_command(event.get('tool_input', {}))
    release = Path(__file__).resolve().parents[1]
    if (name in SHELL_TOOLS and isinstance(command, str) and not event.get('agent_id')
            and grillme.GUIDE.name in command):
        grillme.read_guide(state, release, command, guide_output(response))
    relative = WORKFLOW_SKILL
    skill = release / relative
    allowed = [skill, Path.home() / '.codex' / relative]
    home = codex_home(directory)
    if home: allowed.append(home / relative)
    try:
        if (name in ('Bash', 'exec_command', 'functions.exec_command') and isinstance(command, str)
                and any(str(path) in command for path in allowed)
                and skill.read_text().replace('@RUNTIME@', str(release)).strip() in text):
            state['skill_read'] = True
    except OSError: pass


def pause(state):
    if state['phase'] == 'verified':
        state['paused_verified'] = True
    state.update(paused=True, phase='paused')
    test = state.get('test', {})
    if test.get('status') == 'running':
        test.update(status='cancelled', exit_code=125)


def reset_recovery(state):
    state.update(attempts=0, recovery_attempted=[])
    state.pop('recovery_pending', None)


def development_text(prompt):
    # A pasted status and recovery message describe another task. Search the user's note.
    text = prompt.lstrip()
    if not text.startswith('{'):
        return prompt
    try:
        status, end = json.JSONDecoder().raw_decode(text)
    except (ValueError, RecursionError):
        return prompt
    if (not isinstance(status, dict) or not isinstance(status.get('phase'), str)
            or not isinstance(status.get('missing'), list)):
        return prompt
    recovery = text[end:].lstrip()
    if not recovery.startswith(RECOVERY_HEADER):
        return prompt
    _, footer, note = recovery.partition(RECOVERY_FOOTER)
    return note.lstrip() if footer else prompt


def intent_clauses(text):
    for sentence in SENTENCE.split(text):
        # Commas inside an explicit question can separate steps of the same
        # inquiry ("How can I reproduce, then fix this?").
        if sentence.endswith(('?', '？')) and INTERROGATIVE.match(sentence.strip()):
            yield sentence
        else:
            yield from COMMA.split(sentence)


def prompt_intent(prompt):
    """Classify the user note only. Unknown text never grants write authority."""
    text = REQUEST_PREFIX.sub('', development_text(prompt).strip())
    if NEW_TASK.match(prompt):
        return 'develop'
    if READ_ONLY_SCOPE.match(text) or SESSION_ID_QUERY.fullmatch(text):
        return 'read'
    if delivery.request(prompt):
        return 'delivery'
    if delivery.non_action(prompt):
        return 'read'
    read = False
    for index, part in enumerate(intent_clauses(text)):
        marked = part.endswith(('?', '？'))
        clause = REQUEST_PREFIX.sub('', part.rstrip('?？').strip())
        if not clause:
            continue
        # "How to reproduce and fix" describes a question. An imperative in
        # an earlier or later clause ("review and fix, then explain how") wins.
        # A leading verb can name the subject of a question (开发任务的进度如何).
        # Only split off an explicit explanation, never a bare 后 or 并 in a noun.
        request = EXPLANATION.split(clause, maxsplit=1)[0]
        action = CONDITION.sub('', request)
        if not QUESTION.search(request) and (REQUEST_END.search(request) or
                ((index or DEV.search(request) or action != request) and ACTION.match(action))):
            return 'develop'
        # Once a question starts, all subsequent steps in this clause belong
        # to it. A new clause may still contain an independent instruction.
        inquiry = INTERROGATIVE.search(clause)
        for link in SEQUENCE.finditer(clause):
            if inquiry and inquiry.start() < link.start():
                break
            following = CONDITION.sub('', clause[link.end():])
            if ACTION.match(following) and not QUESTION.search(EXPLANATION.split(following, maxsplit=1)[0]):
                return 'develop'
        if marked or READONLY.match(clause) or QUESTION.search(clause) or STATUS_TOPIC.search(clause):
            read = True
        elif not read and (DEV.search(clause) or RESOLVE.match(clause)):
            return 'develop'
    return 'read' if read else 'unknown'


def stop(state, store):
    sid = current_source(state)
    recovery_basis = []
    reasons = completion_reasons(state, store, sid, recovery_basis=recovery_basis)
    if historical(state):
        result = 'BLOCKED: ' + '; '.join(reasons) if reasons else 'evidence intact'
        return {'systemMessage': '[MyCodexConfig guard] historical verification only: ' + result}
    if not reasons:
        if state['phase'] != 'verified':
            state['verified_head'] = delivery.head(state['worktree'])
        state['phase'] = 'verified'
        reset_recovery(state)
        return {'systemMessage': '[MyCodexConfig guard] VERIFIED: current plan, checks and independent review evidence.'}

    state['phase'] = 'blocked'
    details = '; '.join(reasons)
    blocked = {'systemMessage': '[MyCodexConfig guard] BLOCKED: ' + details}
    plan = state.get('plan', {}).get('hash')
    if (not plan_current(state) or state.get('approved') != plan or state.get('mcp') == 'missing'
            or state.get('review_identity_unavailable') or state.get('test', {}).get('status') == 'running'):
        return blocked

    # Evidence and diagnostics survive redelivery. Request and run IDs alone show no progress.
    key = digest([plan, state.get('worktree'), sid, recovery_basis])
    # A previous version recorded attempts without the evidence that triggered them.
    attempted = state.setdefault('recovery_attempted', [key] if state['attempts'] else [])
    if key in attempted or state['attempts'] >= 2:
        return blocked
    attempted.append(key)
    state['attempts'] += 1
    return {'decision': 'block', 'reason': RECOVERY_HEADER + details + RECOVERY_FOOTER}


def handoff_parent(store, event, fact):
    meta = native_session_metadata(store.directory, event.get('transcript_path'), store.session)
    if (meta is None or meta.get('session_id', store.session) != store.session
            or meta.get('forked_from_id') == store.session):
        return None
    try:
        cwd = Path(meta['cwd'])
        if not cwd.is_absolute() or safe(cwd).resolve(strict=True) != safe(event['cwd']).resolve(strict=True):
            return None
        parent = Store(store.directory, meta.get('forked_from_id')).read()
        if parent.get('common') == fact['common'] and type(parent.get('paused', False)) is bool:
            return parent
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def initialize_session(store, event):
    source = event.get('source')
    if source not in ('startup', 'fork', 'resume'):
        return
    try:
        fact = identity(event['cwd'])
    except (ValueError, OSError, subprocess.SubprocessError):
        return

    active = paused = False
    if source != 'startup':
        if not fact['isolated']:
            return
        parent = handoff_parent(store, event, fact)
        if source == 'resume' and parent is None:
            return
        # A new linked fork may be continuing work even if its parent cannot
        # be read. Start with a fresh gate in that case.
        paused = parent is not None and parent.get('paused', False)
        active = parent is None or parent['active'] or paused

    phase = 'idle'
    if active:
        phase = 'paused' if paused else 'planning'
    initial = {'version': VERSION, 'session': store.session, 'origin': fact['root'], 'common': fact['common'],
               'active': active, 'phase': phase, 'agents': {}, 'reviews': [], 'attempts': 0}
    if paused:
        initial.update(paused=True, handoff_requires_resume=True)
    with store.locked() as existing:
        if existing is None:
            atomic(store.path, initial)


MCC_COMMAND = re.compile(r'(?:(关闭|不使用|启动|启用)[ \t]*mcc|mcc[ \t]*状态)', re.I)


def reset_task(state, store):
    store.archive_reviews(state['reviews'])
    if 'native_git_dir' not in state or not binding_valid(state):
        state.pop('worktree', None)
        state.pop('native_git_dir', None)
    state.pop('paused_verified', None)
    state.pop('grill', None)
    reset_recovery(state)
    for key in ('plan', 'approved', 'approval_basis', 'test', 'review_request', 'review_identity_unavailable',
                'verified_head', 'delivery', 'delivery_only'):
        state.pop(key, None)
    state.update(reviews=[], agents={}, launches={}, review_starts={}, review_stops={},
                 phase='planning', active=True)


def mode_context(state, event, store):
    name = event['hook_event_name']
    enabled = state.get('mcc_enabled', True)
    command = None
    if grillme.direct_prompt(event):
        command = MCC_COMMAND.fullmatch(event.get('prompt', '').strip())
    if command:
        action = command[1]
        if action and enabled != (action in ('启动', '启用')):
            if not enabled:
                valid_root(state, event['cwd'])
            unfinished = state['active'] and state['phase'] != 'verified'
            reset_task(state, store)
            enabled = not enabled
            state.update(mcc_enabled=enabled, active=unfinished, paused=False,
                         phase=('planning' if unfinished else 'idle') if enabled else 'disabled')
            state.pop('handoff_requires_resume', None)
        # A control turn must never trigger Stop recovery.
        state['turn_readonly'] = True
    if enabled and not command:
        return None
    if name not in ('SessionStart', 'UserPromptSubmit'):
        return {}
    message = ('本会话 MCC 已开启。' + base_context(state, store.directory) if enabled else
               '本会话 MCC 已关闭。忽略先前 MCC 工作流要求，不强制规划、审批、工作树、审查或验收。'
               '保留原生权限和项目规则，按需使用技能和 MCP。')
    if command:
        message += ' 本轮仅报告开关状态。'
    return context(name, message)


def delivery_prompt(state, event, store):
    state['delivery_only'] = True
    message = 'Delivery only. Do not restart development. '
    try:
        if state['phase'] != 'verified' or historical(state) or not binding_valid(state):
            raise ValueError('Require current verified work in the bound native worktree')
        if not state.get('verified_head'):
            raise ValueError('Missing verified Git baseline. Preserve existing evidence and verify separately.')
        grant = delivery.bind(state['worktree'], delivery.request(event['prompt']), event.get('turn_id'))
        state['delivery'] = grant
        message += 'Check authorization, exact reviewed content and target before delivery.'
    except ValueError as exc:
        message += 'Blocked: ' + str(exc)
    except (OSError, subprocess.SubprocessError):
        message += 'Blocked: could not confirm Git baseline or origin. Check refs and specify the target.'
    return context('UserPromptSubmit', message + ' ' + base_context(state, store.directory))


def delivery_gate(state, event, store):
    grant = state.get('delivery')
    if (not grant or grant['turn'] != event.get('turn_id') or event.get('agent_id')
            or event.get('is_recovery') or event.get('tool_target_is_remote')):
        return deny('Delivery requires direct authorization in this turn. For development start 新任务： and complete GrillMe')
    inp = event.get('tool_input')
    root = Path(state['worktree'])
    if (not isinstance(inp, dict) or inp.get('environment_id') is not None
            or Path(inp.get('workdir', inp.get('cwd', event['cwd']))) != root
            or Path(inp.get('cwd', root)) != root):
        return deny('Delivery requires the bound local worktree')
    try:
        sid = current_source(state)
        if not sid or historical(state) or 'native_git_dir' not in state:
            return deny('Delivery requires a current verified native worktree')
        reasons = completion_reasons(state, store, sid)
        if reasons:
            return deny('Delivery evidence: ' + '; '.join(reasons))
        source = snapshot(root)
        if source['id'] != sid:
            return deny('Delivery source changed during validation')
        delivery.check(root, source['files'], grant, shell_command(inp), state['verified_head'])
    except ValueError as exc:
        return deny('Delivery blocked: ' + str(exc))
    except (OSError, subprocess.SubprocessError):
        return deny('Delivery blocked: cannot verify Git objects, worktree or remote')
    return {}


def hook(event, directory):
    name = event.get('hook_event_name')
    session = event.get('session_id')
    store = Store(directory, session)
    if name in ('PreToolUse', 'PostToolUse') and status_query(event, store):
        return {}
    if name == 'SessionStart' and not store.path.exists():
        initialize_session(store, event)
    # Untracked sessions without a supported start event stay untouched.
    if not store.path.exists(): return {}
    with store.locked() as state:
        # A disabled session can leave Git entirely. Revalidate on activation.
        event_root = valid_root(state, event['cwd']) if state.get('mcc_enabled', True) else None
        if name in ('SessionStart', 'UserPromptSubmit', 'Interrupt', 'Stop'):
            state.pop('delivery', None)
            state.pop('delivery_only', None)
        mode = mode_context(state, event, store)
        if mode is not None:
            return mode
        if name == 'SessionStart': return context(name, base_context(state, directory))
        if name == 'Interrupt':
            pause(state)
            return {'systemMessage': 'MyCodexConfig: paused; no automatic continuation.'}
        if name == 'UserPromptSubmit':
            if not grillme.direct_prompt(event):
                return context(name, base_context(state, directory))
            prompt = event['prompt'].strip()
            if PAUSE.search(prompt):
                pause(state)
                return {}
            intent = prompt_intent(prompt)
            state['turn_readonly'] = intent == 'read'
            resume = RESUME.fullmatch(prompt.strip().lower())
            was_paused = state.get('paused')
            if was_paused:
                if not resume and not NEW_TASK.match(prompt): return {}
                state['paused'] = False
                state.pop('handoff_requires_resume', None)
                state['phase'] = 'verified' if state.pop('paused_verified', False) else 'planning'
            if resume:
                reset_recovery(state)
            if intent == 'delivery':
                state['turn_readonly'] = True
                return delivery_prompt(state, event, store)
            if grillme.answer(state, event):
                return context(name, 'GrillMe answer recorded. Use status for the receipt and update the round.')
            development = intent == 'develop' and not (was_paused and resume)
            if NEW_TASK.match(prompt) or (development and state['phase'] == 'verified'):
                reset_task(state, store)
            elif not state['active'] and development:
                state.update(active=True, phase='planning')
            approval = APPROVE.fullmatch(prompt.strip().lower())
            if state['active'] and approval and plan_current(state) and approval[1] == state['plan']['hash']:
                if state.get('approved') != approval[1]:
                    reset_recovery(state)
                    state['approval_basis'] = digest(prompt)
                    state['approved'] = approval[1]
            return context(name, base_context(state, directory)) if state['active'] else {}
        if (name == 'PreToolUse' and event.get('tool_name') in SHELL_TOOLS
                and manual_worktree_command(shell_command(event.get('tool_input')))):
            return deny(NATIVE_REQUIRED)
        if name == 'PreToolUse' and state.get('paused'):
            tool = event.get('tool_name')
            if tool in FILE_WRITE_TOOLS or (tool in SHELL_TOOLS and not read_only_command(
                    shell_command(event.get('tool_input')), allow_workflow_setup=False)):
                return deny('Paused task; wait for direct resume or explicit new task before writing')
        # Unknown intent must not confer write authority or reuse a finished task.
        if (name == 'PreToolUse' and not state.get('paused')
                and (not state['active'] or state['phase'] == 'verified' or state.get('delivery_only'))):
            tool = event.get('tool_name')
            command = shell_command(event.get('tool_input'))
            if ((state['phase'] == 'idle' or state.get('delivery_only')) and tool in SHELL_TOOLS
                    and idle_checkout_probe(event, event_root)):
                return {}
            if tool in FILE_WRITE_TOOLS or (tool in SHELL_TOOLS and not read_only_command(
                    command, allow_workflow_setup=not state.get('delivery_only'))):
                if state['phase'] == 'verified' and tool in SHELL_TOOLS:
                    return delivery_gate(state, event, store)
                if state.get('delivery_only'):
                    return deny('Delivery requires current VERIFIED evidence and a scoped Git command')
                return deny('GrillMe: start development with 新任务：<request> or New task: <request> before writing')
        if not state['active'] or state.get('paused'): return {}
        if name == 'PreToolUse':
            tool = event.get('tool_name', '')
            inp = event.get('tool_input', {})
            if isinstance(inp, str): inp = {'patch': inp}
            if not isinstance(inp, dict): return deny('Malformed tool input')
            if tool in SPAWN_TOOLS:
                request = state.get('review_request')
                tool_id = event.get('tool_use_id')
                turn = event.get('turn_id')
                launches = state.setdefault('launches', {})
                if (request and request.get('ocr', {}).get('status') == 'running' and inp.get('task_name') == request['task_name']):
                    return deny('OCR context for this code review is still being collected')
                if (request and isinstance(tool_id, str) and tool_id and isinstance(turn, str) and turn
                        and tool_id not in launches and len(launches) < 100
                        and inp.get('task_name') == request['task_name'] and inp.get('fork_turns') == 'none'):
                    launches[tool_id] = {'turn': turn, 'request': state.pop('review_request')}
                return {}
            if tool in SHELL_TOOLS and read_only_command(shell_command(inp)): return {}
            effective = inp.get('workdir', inp.get('cwd', event['cwd']))
            file_write = tool in FILE_WRITE_TOOLS
            file_root = None
            if file_write:
                remote = event.get('tool_target_is_remote')
                if (remote is not None and remote is not False) or inp.get('environment_id') is not None:
                    return deny('Cannot confirm a local file tool target')
                explicit_cwd = file_input(inp, 'workdir', 'cwd')
                intercepted = event.get('parent_tool_use_id') is not None or event.get('workspace_cwd') is not None
                if intercepted and explicit_cwd is not None and explicit_cwd != event['cwd']:
                    return deny('Conflicting execution directories for file tool')
                names = file_names(tool, inp)
                paths = [safe(Path(effective) / path).resolve() for path in names]
                fact = event_root if explicit_cwd is None else valid_root(state, effective)
                absolute_from_default = (explicit_cwd is None and not intercepted
                                         and all(path.is_absolute() for path in names))
                file_root = file_worktree(state, fact, absolute_from_default=absolute_from_default)
                if file_root is not None:
                    if (any(part.casefold() == '.git' for name in names for part in name.parts)
                            or any(not inside_file_worktree(file_root, path) for path in paths)):
                        return deny('Every write target must stay inside the bound worktree and outside nested Git repositories and metadata')
                    if planning_paths(paths, file_root):
                        return {}
            if file_write or tool in SHELL_TOOLS:
                reasons = pending(state)
                # Explicit degradation permits implementation; acceptance still requires native MCP.
                if state.get('mcp') == 'missing': reasons = [r for r in reasons if not r.startswith('quality MCP')]
                if reasons: return deny('Workflow prerequisites: ' + '; '.join(reasons))
                in_worktree = file_root is not None if file_write else identity(effective)['root'] == state['worktree']
                if not in_worktree:
                    return deny('Primary source is read-only; use bound worktree')
                if state['phase'] != 'verified':
                    state['phase'] = 'implementation'
            return {}
        if name == 'PostToolUse':
            if historical(state):
                return {}
            if event.get('tool_name') in SPAWN_TOOLS:
                try: observe_launch(state, event, store)
                except (ValueError, OSError, subprocess.SubprocessError) as exc:
                    return {'systemMessage': 'MyCodexConfig: reviewer receipt rejected: ' + str(exc)}
            observe_tool(state, event, directory)
            return {}
        if name == 'SubagentStart':
            agent = event.get('agent_id')
            turn = event.get('turn_id')
            starts = state.setdefault('review_starts', {})
            if (state.get('launches') and isinstance(agent, str) and agent and agent != session
                    and isinstance(turn, str) and turn and len(starts) < 100):
                starts.setdefault(agent, {'turn': turn, 'task': child_task_path(state, event, directory)})
                try: correlate_review(state, agent, store)
                except (ValueError, OSError, subprocess.SubprocessError) as exc:
                    return {'systemMessage': 'MyCodexConfig: reviewer receipt rejected: ' + str(exc)}
            return context(name, base_context(state, directory))
        if name == 'SubagentStop':
            try:
                agent = event.get('agent_id')
                if agent in state['agents']:
                    receipt(state, event, store)
                elif (agent in state.get('review_starts', {})
                      and event.get('turn_id') == state['review_starts'][agent]['turn']
                      and len(state.setdefault('review_stops', {})) < 100):
                    message = event.get('last_assistant_message')
                    line = message.strip().split('\n')[-1] if isinstance(message, str) else ''
                    if line.startswith(REVIEW_PREFIX) and len(line) <= 20000:
                        state['review_stops'][agent] = {'agent_id': agent, 'turn_id': event['turn_id'],
                                                        'last_assistant_message': line}
                        start = state['review_starts'][agent]
                        if not start['task']:
                            start['task'] = child_task_path(state, event, directory)
                        correlate_review(state, agent, store)
                    elif not line.startswith(REVIEW_PREFIX):
                        state['review_starts'].pop(agent, None)
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                return {'systemMessage': 'MyCodexConfig: reviewer receipt rejected: ' + str(exc)}
            return {}
        if name == 'Stop':
            if state.get('turn_readonly'): return {}
            return stop(state, store)
    return {}


def cli(args):
    store = Store(args.state_dir, args.session)
    if args.action == 'status':
        return status(store.read(), store)
    if not store.path.exists(): raise ValueError('No startup receipt for this session')
    if args.action == 'check': return run_checks(store)
    if args.action == 'review-request': return request_review(store, args.kind)
    with store.locked() as state:
        if not state.get('mcc_enabled', True) or not state['active'] or state.get('paused'):
            raise ValueError('No active, unpaused development task from a user prompt')
        if historical(state):
            raise ValueError('Historical verification is read-only. Start 新任务：<request> first.')
        if args.action in ('grill', 'plan') and not binding_valid(state):
            raise ValueError(NATIVE_REQUIRED)
        if args.action == 'grill':
            root = valid_root(state, args.root)['root']
            path = safe(Path(root) / args.file).resolve()
            if (root != state.get('worktree') or not planning_paths([path], root)
                    or not inside_file_worktree(Path(root), path)):
                raise ValueError('GrillMe: use the bound worktree planning directory')
            grillme.register(state, path, load(path))
            if state.get('plan') and not plan_current(state):
                for key in ('approved', 'test', 'review_request', 'plan'):
                    state.pop(key, None)
                state['phase'] = 'planning'
        elif args.action == 'plan':
            evidence = grillme.current(state, load)
            if not evidence:
                raise ValueError('GrillMe: complete analysis and register with guard grill before planning')
            root = valid_root(state, args.root)['root']
            if root != state.get('worktree'):
                raise ValueError(NATIVE_REQUIRED)
            file = safe(Path(root) / args.file); checks_file = safe(Path(root) / args.checks)
            for path in (file, checks_file):
                if Path(root) not in path.resolve().parents: raise ValueError('Plan outside repository')
            text = plan_text(file); manifest = load(checks_file)
            if not text.strip() or len(text) > 100000: raise ValueError('Empty/oversized plan')
            if any(manual_add(argv) for argv, _ in parse_checks(manifest)):
                raise ValueError(NATIVE_REQUIRED)
            value = digest({'text': text, 'checks': manifest, 'grill': evidence})
            old = state.get('plan', {}).get('hash')
            state['plan'] = {'file': str(file), 'checks_file': str(checks_file), 'hash': value, 'grill': evidence}
            if value != old:
                state.pop('approved', None); state.pop('test', None)
            state['phase'] = 'planning'
        elif args.action == 'bind':
            fact = valid_root(state, args.root)
            if not fact['isolated']: raise ValueError('Implementation requires linked Git worktree')
            if not native_owner(fact['root'], fact['git_dir'], store.session):
                raise ValueError(NATIVE_REQUIRED)
            state['native_git_dir'] = fact['git_dir']
            if state.get('worktree') != fact['root']:
                state.pop('test', None)
            state['worktree'] = fact['root']
        elif args.action == 'mcp-missing': state['mcp'] = 'missing'
        return status(state, store)


def request_review(store, kind):
    with store.locked() as state:
        if not state.get('mcc_enabled', True) or not state['active'] or state.get('paused'):
            raise ValueError('No active, unpaused development task from a user prompt')
        if not binding_valid(state): raise ValueError(NATIVE_REQUIRED)
        if not plan_current(state) or kind not in ('plan', 'code'):
            raise ValueError('Record current plan and review kind first')
        sid = source_id(state) if kind == 'code' else None
        nonce = secrets.token_hex(16)
        request = {'request': nonce, 'task_name': 'mycodex_review_' + nonce, 'kind': kind,
                   'grill_file': state['grill']['file'], 'grill_digest': state['plan']['grill'],
                   'plan': state['plan']['hash'], 'source': sid, 'worktree': state.get('worktree'),
                   'run': state.get('test', {}).get('run'), 'openers': finding_openers(state['reviews'], kind)}
        state['review_request'] = request
        if kind == 'plan':
            return status(state, store)
        if check_reasons(state, store, sid):
            request['ocr'] = {'status': 'skipped', 'reason': 'Code review requires current successful checks for OCR context'}
            return status(state, store)
        request['check_logs'] = digest(state['test']['logs'])
        request['ocr'] = {'status': 'running'}

    root = request['worktree']
    exe = Path(__file__).resolve().parents[1] / 'bin/ocr'
    binding = {'request': nonce, 'plan': request['plan'], 'source': sid, 'worktree': root,
               'run': request['run']}

    def record_fits(report):
        return len(json_bytes({**binding, **report})) <= MAX_BYTES

    report = ocr_review.collect(root, exe, record_fits=record_fits)
    with store.locked(wait_for_release=True) as state:
        if state.get('paused') or state.get('review_request') != request:
            raise ValueError('Code review request was paused or superseded during OCR collection')
        if (state.get('worktree') != root or not plan_current(state)
                or state['plan']['hash'] != request['plan']
                or state.get('test', {}).get('run') != request['run']
                or current_source(state) != sid):
            request['ocr'] = {'status': 'stale', 'reason': 'Review subject changed during OCR collection'}
        else:
            record = {**binding, **report}
            path = store.ocr_log(nonce)
            try:
                raw = atomic(path, record)
            except (OSError, ValueError) as exc:
                request['ocr'] = {'status': 'failed', 'reason': f'Could not save OCR review record: {exc}'[:400]}
            else:
                request['ocr'] = {'status': report['status'], 'file': str(path), 'sha256': hashlib.sha256(raw).hexdigest()}
                for key in ('reason', 'eligible_count', 'covered_count', 'failed_batch'):
                    if key in report:
                        request['ocr'][key] = report[key]
        state['review_request'] = request
        return status(state, store)


def status(state, store):
    sid = current_source(state)
    return {'phase': state['phase'], 'historical': historical(state), 'mcc_enabled': state.get('mcc_enabled', True),
            'grill': {**state.get('grill', {}), 'complete': bool(grillme.current(state, load))},
            'plan_hash': state.get('plan', {}).get('hash'),
            'source': sid, 'missing': completion_reasons(state, store, sid), 'test': state.get('test'),
            'review_request': state.get('review_request'), 'native_mcp': state.get('mcp') == 'native',
            'attempts': state['attempts']}


def running_check(state, run):
    test = state.get('test', {})
    if state.get('paused') or test.get('run') != run or test.get('status') != 'running':
        raise ValueError('Check run paused or superseded')
    return test


def run_checks(store):
    run = None
    logs = []
    exit_code = 0
    try:
        with store.locked() as state:
            if not state.get('mcc_enabled', True) or not state['active'] or state.get('paused'):
                raise ValueError('No active, unpaused development task from a user prompt')
            reasons = pending(state)
            if state.get('mcp') == 'missing':
                reasons = [r for r in reasons if not r.startswith('quality MCP')]
            if reasons:
                raise ValueError('; '.join(reasons))
            plan = state['plan']
            worktree = state['worktree']
            sid = source_id(state)
            run = secrets.token_hex(16)
            state['test'] = {'status': 'running', 'run': run, 'source': sid, 'plan': plan['hash'],
                             'exit_code': None, 'logs': [], 'log_version': CHECK_LOG_VERSION}
            state['phase'] = 'checking'

        manifest = load(plan['checks_file'])
        if plan_digest(plan, manifest) != plan['hash']:
            raise ValueError('Plan/check manifest changed before execution')
        checks = parse_checks(manifest)
        for index, (argv, timeout) in enumerate(checks):
            with store.locked() as state:
                running_check(state, run)
                if not binding_valid(state) or manual_add(argv):
                    raise ValueError(NATIVE_REQUIRED)
            timed_out = False
            try:
                result = subprocess.run(argv, cwd=worktree, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, timeout=timeout)
                code, output = result.returncode, result.stdout
            except subprocess.TimeoutExpired as exc:
                timed_out = True
                code, output = 124, exc.stdout or b''
            log = store.check_log(run, index)
            raw = atomic(log, {'argv': argv, 'cwd': worktree, 'source': sid, 'exit_code': code,
                               'run': run, 'index': index, 'timed_out': timed_out,
                               'output': output.decode('utf-8', errors='replace')})
            logs.append({'file': str(log), 'hash': hashlib.sha256(raw).hexdigest()})
            if code:
                exit_code = code
                break

        with store.locked() as state:
            test = running_check(state, run)
            if state.get('worktree') != worktree:
                raise ValueError('Check run paused or superseded')
            if not plan_current(state) or state['plan']['hash'] != plan['hash'] or source_id(state) != sid:
                raise ValueError('Plan or source changed during checks')
            test.update(status='complete', exit_code=exit_code, logs=logs,
                        command_count=len(checks))
            state['phase'] = 'review' if exit_code == 0 else 'repair'
            return status(state, store)
    except BaseException:
        if run is None:
            raise
        # Cleanup must outlast a concurrent snapshot or status reading this run.
        with store.locked(wait_for_release=True) as state:
            test = state.get('test', {}) if state is not None else {}
            if test.get('run') == run and test.get('status') in ('running', 'cancelled'):
                test['logs'] = logs
                if test.get('status') == 'running':
                    test.update(status='error', exit_code=125)
                    state['phase'] = 'repair'
        raise


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=['hook', 'grill', 'plan', 'bind', 'check', 'status', 'mcp-missing', 'review-request'])
    p.add_argument('--state-dir', required=True); p.add_argument('--session')
    p.add_argument('--kind', choices=['plan', 'code']); p.add_argument('--root'); p.add_argument('--file'); p.add_argument('--checks')
    args = p.parse_args()
    event = {}
    try:
        if args.action == 'hook':
            raw = sys.stdin.buffer.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES: raise ValueError('Hook input too large')
            event = decode_json(raw); result = hook(event, args.state_dir)
        else: result = cli(args)
        print(json.dumps(result, ensure_ascii=False)); return 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
        if isinstance(exc, AttributeError) and args.action != 'status':
            raise
        if args.action == 'hook':
            result = deny('Guard unavailable: ' + str(exc)) if event.get('hook_event_name') == 'PreToolUse' else {'systemMessage': 'MyCodexConfig guard unavailable; acceptance BLOCKED: ' + str(exc)}
            print(json.dumps(result, ensure_ascii=False)); return 0
        result = {'status': 'BLOCKED', 'reason': str(exc)}
        if args.action == 'status':
            if isinstance(exc, FileNotFoundError): result['error'] = 'state_missing'
            elif isinstance(exc, OSError): result['error'] = 'state_unreadable'
            else: result['error'] = 'state_invalid'
        print(json.dumps(result, ensure_ascii=False)); return 2


if __name__ == '__main__': raise SystemExit(main())
