"""Protocol fixtures are not native Codex event/approval proof."""
import argparse
import builtins
from contextlib import ExitStack, redirect_stdout
import fcntl
import io
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from workflow import guard as g

OVERNESTED_JSON = b'[' * 10_000 + b']' * 10_000


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name).resolve()
        self.root = self.base / 'primary'; self.root.mkdir()
        self.states = self.base / '.local/state/mycodexconfig/guard'
        self.session = 'fixture-session'
        self.git(self.root, 'init', '-q')
        self.git(self.root, 'config', 'user.email', 'fixture@example.invalid')
        self.git(self.root, 'config', 'user.name', 'Fixture')
        (self.root / 'code.py').write_text('VALUE = 1\n')
        (self.root / 'tests').mkdir()
        (self.root / 'tests/test_value.py').write_text('import unittest\nclass Test(unittest.TestCase):\n def test_value(self): self.assertTrue(True)\n')
        self.git(self.root, 'add', '.')
        self.git(self.root, 'commit', '-qm', 'fixture')
        self.wt = self.base / 'worktree'
        self.git(self.root, 'worktree', 'add', '--detach', str(self.wt), 'HEAD')
        self.mark_native(self.wt)
        self.event('SessionStart', source='startup')
        self.event('UserPromptSubmit', prompt='Implement a new feature')

    def mark_native(self, tree):
        # Only disposable Git fixtures model Desktop metadata.
        self.assertTrue(tree.is_relative_to(self.base))
        (tree.parent / '.codex-worktree-name').touch()
        owner = Path(self.git(tree, 'rev-parse', '--absolute-git-dir').strip()) / 'codex-thread.json'
        owner.write_text(json.dumps({'version': 1, 'ownerThreadId': self.session}))
        return owner

    def test_native_tree_binding_and_planning(self):
        owner = self.mark_native(self.wt)
        marker = self.wt.parent / '.codex-worktree-name'
        plan = '*** Add File: .quality/test.md'
        for invalid in (None, 'invalid', '{}', '{"version":1,"ownerThreadId":"other"}'):
            with self.subTest(invalid=invalid):
                if invalid is None:
                    owner.unlink()
                else:
                    owner.write_text(invalid)
                with self.assertRaisesRegex(ValueError, 'Codex'):
                    self.action('bind')
                self.file_denial(self.file_patch(plan, '+plan', workdir=self.wt))
        self.mark_native(self.wt)
        marker.unlink()
        with self.assertRaisesRegex(ValueError, 'Codex'):
            self.action('bind')
        self.mark_native(self.wt)
        self.action('bind')
        self.assertEqual(self.file_patch(plan, '+plan', workdir=self.wt), {})

    def test_native_tree_custom_root(self):
        other = self.base / 'Configured location' / 'abcd' / 'project'
        self.git(self.root, 'worktree', 'add', '--detach', str(other), 'HEAD')
        def bind():
            return g.cli(argparse.Namespace(action='bind', session=self.session,
                                            state_dir=self.states, root=other))
        with self.assertRaisesRegex(ValueError, 'Codex'):
            bind()
        owner = self.mark_native(other)
        owner.rename(owner.with_suffix('.saved'))
        owner.symlink_to(owner.with_suffix('.saved'))
        with self.assertRaisesRegex(ValueError, 'Codex'):
            bind()
        owner.unlink()
        self.mark_native(other)
        bind()
        self.assertEqual(self.state()['worktree'], str(other))
        self.event('UserPromptSubmit', prompt='新任务：整理')
        self.assertEqual(self.state()['worktree'], str(other))
        self.assertNotIn('approved', self.state())

    def test_native_tree_recheck_and_preserve(self):
        self.prepare()
        old = self.state()
        owner = self.mark_native(self.wt)
        owner.write_text('{"version":1,"ownerThreadId":"other"}')
        self.file_denial(self.patch())
        self.file_denial(self.file_patch('*** Add File: .quality/x', '+test', workdir=self.wt))
        with self.assertRaisesRegex(ValueError, 'Codex'):
            self.action('check')
        self.assertEqual(self.state(), old)

    def test_native_tree_manual_creation(self):
        def shell(command):
            return self.event('PreToolUse', tool_name='Bash',
                              tool_input={'command': command, 'workdir': str(self.wt)})
        for approved in (False, True):
            if approved:
                self.prepare()
            self.assertEqual(shell('git worktree list'), {})
            self.assertEqual(shell('git log -- worktree add'), {})
            self.assertFalse(g.manual_worktree_command(
                "git worktree list && rg 'git worktree add' README.md 2>/dev/null"))
            for cmd in ('git worktree add --detach /tmp/task', 'rtk git worktree add /private/tmp/task',
                        'git -C . worktree add sibling', 'pwd && git worktree add sibling',
                        'rtk bypass git worktree add sibling', '/usr/bin/git worktree add sibling',
                        'git worktree add sibling > log', "zsh -lc 'git worktree add sibling'",
                        'git -C . worktree \\\n  add sibling', "git -C $repo worktree 'add' sibling",
                        'git -c color.ui=auto worktree add "$target"',
                        'git -C $(pwd) worktree add sibling', 'git 2>/dev/null worktree add sibling',
                        'git worktree >/dev/null add sibling'):
                with self.subTest(approved=approved, cmd=cmd):
                    self.assertIn('Codex', self.file_denial(shell(cmd)))

        with self.assertRaisesRegex(ValueError, 'Codex'):
            self.set_checks(['git', 'worktree', 'add', 'sibling'])
        with self.assertRaisesRegex(ValueError, 'Codex'):
            self.set_checks(['sh', '-c', 'git worktree add sibling'])

    def test_native_tree_old_task_only(self):
        self.prepare()
        with g.Store(self.states, self.session).locked() as state:
            state.pop('native_git_dir', None)
        self.mark_native(self.wt).unlink()
        dirty = self.wt / 'notes'
        dirty.write_text('preserve me')
        self.assertEqual(self.patch(), {})
        self.event('UserPromptSubmit', prompt='新任务：修复测试')
        self.assertNotIn('worktree', self.state())
        self.file_denial(self.patch())
        with self.assertRaisesRegex(ValueError, 'Codex'):
            self.action('bind')
        self.assertEqual(dirty.read_text(), 'preserve me')

    def tearDown(self): self.tmp.cleanup()

    def git(self, root, *argv):
        return subprocess.check_output(['git', '-C', str(root), *argv], stderr=subprocess.DEVNULL, text=True)

    def event(self, name, **kw):
        return g.hook({'hook_event_name': name, 'session_id': self.session, 'cwd': str(self.root),
                       'turn_id': 'fixture-turn', **kw}, self.states)

    def state(self): return g.load(g.Store(self.states, self.session).path)

    def action(self, action, **kw):
        return g.cli(argparse.Namespace(action=action, state_dir=str(self.states), session=self.session,
                   root=str(self.wt), file='.quality/plan.md', checks='.quality/checks.json', kind=None, **kw))

    def test_control_requires_direct_input(self):
        self.prepare()
        (self.wt / '.quality/plan.md').write_text('Changed plan')
        h = self.action('plan')['plan_hash']
        for source in (dict(agent_id='sub'), dict(parent_tool_use_id='tool'), dict(is_recovery=True)):
            for prompt in ('approve plan ' + h, '关闭 MCC', 'pause', '新任务：开发功能'):
                with self.subTest(source=source, prompt=prompt):
                    before = self.state()
                    self.event('UserPromptSubmit', prompt=prompt, **source)
                    self.assertEqual(self.state(), before)
        self.event('UserPromptSubmit', prompt='关闭 MCC')
        self.event('UserPromptSubmit', prompt='启用 MCC', is_recovery=True)
        self.assertFalse(self.action('status')['mcc_enabled'])

    READ_QUESTIONS = ('审计当前还有哪些需求和功能没有实现', '检查上次修改是否正确',
        '分析这个问题应该如何修复', '当前开发进度怎么样', '请评估如何重构',
        'Review the last fix', 'Explain how to fix it', ' 只读复盘修复记录',
        '只读复盘：如何定位并修复这个问题', '分析如何定位并修复问题',
        'Explain how to reproduce and fix the bug', 'How should I fix this?',
        '审计当前状态，修改是否生效？', '请问当前的开发进度怎么样？', '检查是否需要修复',
        'Could you tell me how to fix this?', '这个项目的开发进度怎么样？',
        'Can you show me how to reproduce and fix the issue?', '能不能告诉我如何定位并修复？',
        '审计当前实现，分析怎么复现并修复问题。', '解释如何定位、重现并修复问题。',
        '请问当前开发进度怎么样？', '请问，检查上次修改是否正确。', '分析如何定位并修复问题。',
        '请帮我分析如何定位并修复问题！', 'Can you explain how to fix this?',
        'Could you please review the latest fix?', 'How can I reproduce and fix this issue?',
        '请问如何实现这个功能？', '请问当前开发进度怎么样', 'What is the status of the fix?',
        '请问开发工作进度怎么样？', '开发任务的进度怎么样？',
        'Does the last fix work?', 'Do we still need to fix this?', '上次修改对不对？',
        'What did we implement and fix?', '该不该修改这里', '请问上次修复正常不正常',
        'Could you explain what we implemented and fixed?', 'Does this implement and fix both?',
        '我们需要修复或重构么？', '还有待修复的问题？', '上次修改 OK？',
        '如何先定位再修复这个问题？', '分析如何先定位再修复这个问题',
        'How should I reproduce and then fix this bug?', 'What did we implement and then fix?',
        'Explain what we implemented and then fixed', '解释先分析后修复的原因',
        'How can I reproduce, then fix this?', '如何分析，然后修复这个问题？',
    )

    def test_development_intent_progress_and_commands(self):
        for prefix in ('', '请问', '麻烦帮我看一下'):
            for subject in ('开发工作', '开发任务的', '修复问题的', '实现功能的', '重构的',
                            '开发后台的', '修复并发问题的'):
                for topic in ('进度', '进展'):
                    for ending in ('怎么样？', '如何', '呢？', '到哪了', '顺利吗？', '还有多少？', '是什么情况', ''):
                        text = prefix + subject + topic + ending
                        with self.subTest(text=text):
                            self.assertEqual(g.prompt_intent(text), 'read')
                            self.assertEqual(g.prompt_intent(text + '，然后修复问题'), 'develop')
        for text in ('What is the progress of the fix?', 'Could you check the implementation status?',
                     '开发任务完成了吗？', '修改这个问题是否有效？', '修复这个问题怎么验证？',
                     '实现功能之后是否正确？', '修复问题后怎么验证？'):
            with self.subTest(text=text):
                self.assertEqual(g.prompt_intent(text), 'read')
                self.assertEqual(g.prompt_intent(text + ' Then fix the problem.'), 'develop')
        for text in ('Implement the status command', 'Fix progress bar', '开发进度条功能',
                     '修复进度显示', '检查进展，然后修改进度条', 'Fix the issue and explain how to verify'):
            with self.subTest(text=text):
                self.assertEqual(g.prompt_intent(text), 'develop')

    def test_development_intent_questions_and_separate_instructions(self):
        questions = ['上次修改对不对', '上次修复好不好', '修复有没有生效', '实现准不准确',
                     '能不能告诉我该不该修改这里', '上次修改到底行不行', '能否解释如何实现并修复']
        questions.extend(f'{aux} we need to implement and fix this'
                         for aux in ('Do', 'Did', 'Should', 'Must', 'Could', 'Can', 'Will', 'Would'))
        questions.extend(f'{word} did we implement and fix'
                         for word in ('Who', 'What', 'When', 'Where', 'Why', 'How', 'Which'))
        for q in questions:
            for mark in ('', '?', '？'):
                with self.subTest(q=q, mark=mark):
                    self.assertEqual(g.prompt_intent(q + mark), 'read')
                    self.assertEqual(g.prompt_intent(q + mark + '，请修复问题'), 'develop')
                    self.assertEqual(g.prompt_intent(q + mark + '. Then fix the issue.'), 'develop')
        for q in ('Could you fix this?', 'Can you please implement this?', 'Can you review and fix this?',
                  '请帮我修复问题', '审计并修复', '检查是否有问题并修复', '审计后请修改实现',
                  'Check for defects and fix them', 'Find out what failed, then fix it.',
                  '检查有没有问题并修复', 'Check whether issues exist and fix them',
                  'Fix the crash when the list is empty', 'Implement what we agreed'):
            with self.subTest(q=q):
                self.assertEqual(g.prompt_intent(q), 'develop')

    def test_development_intent_question_scope(self):
        for prefix, connectors, tail in (
            ('分析如何先定位', ('并', '并且', '然后', '接着', '再', '后', '之后', '随后'), '修复问题'),
            ('How do I diagnose', (' and ', ' then ', ' and then '), 'fix it'),
            ('Explain how to diagnose', (' and ', ' then ', ' and then '), 'fix it'),
            ('What did we implement', (' and ', ' then ', ' and then '), 'fix'),
        ):
            for connector in connectors:
                q = prefix + connector + tail
                with self.subTest(q=q):
                    self.assertEqual(g.prompt_intent(q), 'read')
                    self.assertEqual(g.prompt_intent(q + '? Then fix the issue.'), 'develop')
                    self.assertEqual(g.prompt_intent(q + '? Could you fix it?'), 'develop')
                    self.assertEqual(g.prompt_intent(q + '，然后请修复问题'), 'develop')

    def idle_probe(self, cmd, **options):
        return self.event('PreToolUse', cwd=str(self.wt), tool_name='exec_command',
                          tool_input={'cmd': cmd, **options})

    def test_idle_probe_native_checkout(self):
        self.session = 'idle-native'
        owner = self.mark_native(self.wt)
        self.event('SessionStart', source='startup', cwd=str(self.wt))
        before = self.state()
        self.assertEqual(before['phase'], 'idle')
        for cmd in ('git --no-optional-locks status --short', 'rtk git --no-optional-locks status --short',
                    'rtk git status -sb', 'git --no-optional-locks status --porcelain=v1 -z',
                    'test -e ../.codex-worktree-name', f'test -e "{owner}"',
                    f'test -f "{os.path.relpath(owner, self.wt)}"',
                    f'test -f "{self.wt.parent / ".codex-worktree-name"}"',
                    'rtk bypass test -e ../.codex-worktree-name'):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.idle_probe(cmd), {})
                self.assertEqual(self.state(), before)
        self.assertEqual(self.event('Stop'), {})
        self.file_denial(self.patch())
        self.event('UserPromptSubmit', prompt='新任务：修复代码', cwd=str(self.wt))
        self.action('bind')
        self.assertFalse(self.action('status')['grill']['complete'])
        with self.assertRaisesRegex(ValueError, 'GrillMe'):
            self.action('plan')
        self.assertIn('GrillMe', self.file_denial(self.patch()))

    def test_idle_probe_rejects_other_commands(self):
        self.session = 'idle-deny'
        self.event('SessionStart', source='startup', cwd=str(self.wt))
        marker = 'test -e ../.codex-worktree-name'
        query = 'git --no-optional-locks status --short'
        for cmd in ('test -e .git', 'test -e /private/tmp/codex-thread.json', 'rtk ' + marker,
                    'test -e ../other/.codex-worktree-name', 'test -d ../.codex-worktree-name',
                    'test -e $(pwd)/../.codex-worktree-name', marker + ' -o -e other',
                    marker + ' && touch file', marker + ' > file', marker + '; pwd',
                    'git --no-optional-locks worktree add ../other', 'rtk git reset --hard',
                    'git --no-optional-locks -c core.pager=other status', query + ' --output=file',
                    query + ' | touch file', query + '\nrm file', query + ' && pwd',
                    'rtk git status --short > file', './git --no-optional-locks status --short'):
            with self.subTest(cmd=cmd):
                self.file_denial(self.idle_probe(cmd))
        self.file_denial(self.idle_probe(marker, environment_id='remote'))
        self.file_denial(self.event('PreToolUse', cwd=str(self.wt), tool_name='exec_command',
                                    tool_target_is_remote=True, tool_input={'cmd': marker}))
        self.file_denial(self.idle_probe(marker, workdir=str(self.root)))
        self.file_denial(self.idle_probe(marker, cwd=str(self.root), workdir=str(self.wt)))
        self.assertEqual(self.state()['phase'], 'idle')
        self.assertNotIn('grill', self.state())
        self.event('Interrupt')
        self.file_denial(self.idle_probe(marker))
        self.file_denial(self.idle_probe(query))

    def test_idle_probe_primary(self):
        self.session = 'idle-primary'
        self.event('SessionStart', source='startup')
        def probe(cmd):
            return self.event('PreToolUse', tool_name='exec_command', tool_input={'cmd': cmd})
        self.assertEqual(probe('rtk git --no-optional-locks status --short'), {})
        self.file_denial(probe('test -e ../.codex-worktree-name'))
        self.file_denial(probe('rtk git status -sb'))

    def test_idle_probe_verified_unchanged(self):
        self.prepare()
        self.action('check')
        self.review('code')
        self.event('Stop')
        before = self.state()
        self.assertEqual(before['phase'], 'verified')
        self.file_denial(self.idle_probe('test -e ../.codex-worktree-name'))
        self.file_denial(self.idle_probe('git --no-optional-locks status --short'))
        self.assertEqual(self.state(), before)

    def test_idle_read_questions_keep_writes_blocked(self):
        self.session = 'audit-idle'
        self.event('SessionStart', source='startup')
        for text in self.READ_QUESTIONS:
            with self.subTest(text=text):
                self.event('UserPromptSubmit', prompt=text)
                self.assertFalse(self.state()['active'])
                self.assertEqual(self.event('Stop'), {})
                self.assertIn('deny', str(self.patch()))

    def delivery_verified(self):
        self.prepare()
        self.action('check')
        self.review('code')
        self.assertIn('VERIFIED', str(self.event('Stop')))
        return self.state()

    def delivery_shell(self, cmd, **kw):
        return self.event('PreToolUse', tool_name='Bash', tool_input={
            'command': cmd, 'workdir': str(self.wt)}, **kw)

    def test_delivery_intent(self):
        for prompt in ('提交本次修复，推送到远端主线', '提交到 master', '提交到主线',
                       '合并本次修复到本地 master，然后推送到远端主线',
                       '提交并推送到远端主线'):
            with self.subTest(prompt=prompt):
                self.assertEqual(g.prompt_intent(prompt), 'delivery')
                self.assertEqual(g.delivery.request(prompt)['operation'], 'unspecified')
        for prompt in ('将本次修复提交合并到本地 master', '不要修改，只推送已验收的提交',
                       '提交到远端主线', '请推送已修复的提交', '请将当前提交推送到远端 master',
                       '请提交本次修复', '把刚才的修复推送到远端主线', '请把本次修复合并到本地 master',
                       '把本次修复提交到远端主线', '只推送已修复的提交，不要修改代码',
                       '请提交并推送本次修复', '提交并推送已验收的修改', '推送本次修复到远端主线',
                       '提交已验收的修改并推送到远端主线', '把本次修复提交 c1925c2f 推送到远端主线',
                       'push the verified fix to origin/main', 'commit the verified changes',
                       '将本次修复提交 c1925c2f 合并到本地 master，先核对主库基线和工作树状态，确认可以快进合并后执行，不推送远端。'):
            with self.subTest(prompt=prompt):
                self.assertEqual(g.prompt_intent(prompt), 'delivery')
        for prompt in ('先修复问题再推送', '新任务：提交到远端主线', 'fix then push',
                       '提交后修改代码', '推送前修改代码', '修改代码并提交', '推送后修复问题',
                       '不要修改，只推送已验收的提交，然后修复问题'):
            self.assertEqual(g.prompt_intent(prompt), 'develop', prompt)
        for prompt in ('请不要推送修复提交', '请问能否推送修复提交？', '“将本次修复提交到远端主线”',
                       'do not push the fix to origin/main', '不要提交本次修复'):
            self.assertEqual(g.prompt_intent(prompt), 'read', prompt)

    def test_delivery_idle_and_historical(self):
        self.session = 'idle-delivery'
        self.mark_native(self.wt)
        self.event('SessionStart', source='startup')
        self.event('UserPromptSubmit', prompt='推送已修复的提交到远端主线')
        self.assertEqual(self.state()['phase'], 'idle')
        self.file_denial(self.delivery_shell('git push origin HEAD:refs/heads/main'))
        self.event('UserPromptSubmit', prompt='新任务：开发')
        self.legacy_verified()
        self.event('UserPromptSubmit', prompt='提交本次修复')
        self.file_denial(self.delivery_shell('git add -- code.py'))
        self.assertTrue(self.action('status')['historical'])

    def test_delivery_lifecycle(self):
        before = self.delivery_verified()
        self.file_denial(self.delivery_shell('git push origin HEAD:refs/heads/master'))
        for prompt in ('将本次修复提交合并到本地 master', '不要修改，只推送已验收的提交',
                       '合并本次修复到本地 master，然后推送到远端主线',
                       '提交到远端主线', '能否推送修复提交？', '「推送修复提交」', '不要推送修复提交'):
            self.event('UserPromptSubmit', prompt=prompt)
            self.file_denial(self.patch())
            self.event('Stop')
            for key in ('phase', 'grill', 'plan', 'approved', 'test', 'reviews'):
                self.assertEqual(self.state()[key], before[key], prompt)
        self.event('UserPromptSubmit', prompt='先修复问题再推送')
        self.assertNotIn('approved', self.state())
        self.assertIn('GrillMe', self.file_denial(self.patch()))

    def test_delivery_cannot_replace_workflow_evidence(self):
        for verified in (False, True):
            if verified:
                self.event('UserPromptSubmit', prompt='新任务：开发')
                self.delivery_verified()
            self.event('UserPromptSubmit', prompt='提交代码')
            before = self.state()
            for action in ('check', 'plan', 'bind', 'grill', 'review-request', 'mcp-missing', 'status'):
                with self.subTest(verified=verified, action=action):
                    cmd = g.shlex.join([sys.executable, str(g.__file__), action, '--state-dir',
                                        str(self.states), '--session', self.session])
                    result = self.delivery_shell(cmd)
                    if action == 'status':
                        self.assertEqual(result, {})
                    else:
                        self.file_denial(result)
            self.assertEqual(self.state(), before)

    def test_delivery_missing_new_file(self):
        (self.wt / 'module.py').write_text('VALUE = 2')
        (self.wt / 'code.py').write_text('from module import VALUE')
        plans = self.wt / 'docs/superpowers/plans'
        plans.mkdir(parents=True)
        (plans / 'local.md').write_text('local plan')
        self.delivery_verified()
        self.event('UserPromptSubmit', prompt='提交代码')
        self.git(self.wt, 'add', '--', 'code.py')
        self.file_denial(self.delivery_shell('git commit -m incomplete'))
        self.git(self.wt, 'add', '--', 'module.py')
        self.assertEqual(self.delivery_shell('git commit -m complete'), {})

    def test_delivery_missing_verified_head(self):
        self.delivery_verified()
        with g.Store(self.states, self.session).locked() as state:
            state.pop('verified_head')
        self.event('UserPromptSubmit', prompt='提交代码')
        self.file_denial(self.delivery_shell('git add -- code.py'))
        self.assertEqual(self.state()['phase'], 'verified')

    def test_delivery_real_commit_and_push(self):
        remote = self.base / 'origin.git'
        self.git(self.root, 'init', '--bare', '-b', 'main', str(remote))
        self.git(self.wt, 'remote', 'add', 'origin', str(remote))
        self.git(self.wt, 'push', 'origin', 'HEAD:refs/heads/main')
        self.git(self.wt, 'remote', 'set-head', 'origin', 'main')
        path = self.wt / 'code.py'
        path.write_text('VALUE = 2\n')
        before = self.delivery_verified()
        self.event('UserPromptSubmit', prompt='提交已验收的代码')
        commit = 'git commit -m reviewed'
        self.file_denial(self.delivery_shell('git add -- .quality/plan.md'))
        self.file_denial(self.delivery_shell('git add -- .'))
        self.assertEqual(self.delivery_shell('git add -- code.py'), {})
        path.write_text('VALUE = 3\n')
        self.git(self.wt, 'add', '--', 'code.py')
        path.write_text('VALUE = 2\n')
        self.file_denial(self.delivery_shell(commit))
        with self.subTest('preserve partial staging'):
            self.file_denial(self.delivery_shell('git add -- code.py'))
        self.git(self.wt, 'add', '--', 'code.py')
        self.git(self.wt, 'switch', '-c', 'different-branch')
        with self.subTest('same head different branch'):
            self.file_denial(self.delivery_shell(commit))
        self.git(self.wt, 'switch', '--detach')
        self.file_denial(self.delivery_shell(commit, turn_id='other'))
        self.file_denial(self.delivery_shell(commit, agent_id='delegate'))
        self.file_denial(self.event('PreToolUse', tool_name='Bash', tool_input={'command': commit}))
        self.assertEqual(self.delivery_shell(commit), {})
        self.git(self.wt, *commit.split()[1:])
        push = 'git push origin HEAD:refs/heads/main'
        self.file_denial(self.delivery_shell(push))
        self.event('Stop')
        self.event('UserPromptSubmit', prompt='提交到远端主线')
        for bad in (push + ' --force', push.replace('main', 'master'), push + ' && touch code.py',
                    push.replace('HEAD', '+HEAD'), 'git push', 'git add -- code.py', commit):
            self.file_denial(self.delivery_shell(bad))
        self.git(self.wt, 'config', 'push.followTags', 'true')
        self.file_denial(self.delivery_shell(push))
        self.git(self.wt, 'config', 'push.followTags', 'false')
        self.git(self.wt, 'remote', 'set-url', 'origin', str(self.root))
        self.file_denial(self.delivery_shell(push))
        self.git(self.wt, 'remote', 'set-url', 'origin', str(remote))
        self.event('UserPromptSubmit', prompt='推送到远端主线？')
        self.file_denial(self.delivery_shell(push))
        self.event('UserPromptSubmit', prompt='推送到远端主线')
        self.git(self.wt, 'update-ref', 'refs/tags/HEAD', 'HEAD^')
        with self.subTest('ambiguous source'):
            self.file_denial(self.delivery_shell(push))
        self.git(self.wt, 'update-ref', '-d', 'refs/tags/HEAD')
        self.git(remote, 'branch', 'master', 'main')
        self.git(remote, 'symbolic-ref', 'HEAD', 'refs/heads/master')
        self.file_denial(self.delivery_shell(push))
        self.git(remote, 'symbolic-ref', 'HEAD', 'refs/heads/main')
        self.assertEqual(self.delivery_shell(push), {})
        self.git(self.wt, *push.split()[1:])
        self.assertEqual(self.git(remote, 'rev-parse', 'HEAD'), self.git(self.wt, 'rev-parse', 'HEAD'))
        self.file_denial(self.delivery_shell(push))
        self.event('Stop')
        self.assertEqual(self.state()['phase'], 'verified')
        self.assertEqual(self.state()['test'], before['test'])
        self.assertEqual(self.action('status')['missing'], [])

    def test_delivery_real_merge(self):
        self.git(self.wt, 'switch', '-c', 'main' if self.git(self.root, 'branch', '--show-current').strip() != 'main' else 'master')
        branch = self.git(self.wt, 'branch', '--show-current').strip()
        (self.wt / 'code.py').write_text('VALUE = 42\n')
        self.git(self.wt, 'add', 'code.py')
        tree = self.git(self.wt, 'write-tree').strip()
        oid = self.git(self.wt, 'commit-tree', tree, '-p', 'HEAD', '-m', 'verified').strip()
        self.delivery_verified()
        cmd = 'git merge --ff-only ' + oid
        self.event('UserPromptSubmit', prompt=f'将本次修复提交 {oid[:9]} 合并到本地 {branch}，不推送远端')
        self.file_denial(self.delivery_shell(cmd.replace('--ff-only', '--no-ff')))
        self.file_denial(self.delivery_shell('git push origin HEAD:refs/heads/' + branch))
        self.assertEqual(self.delivery_shell(cmd), {})
        self.git(self.wt, *cmd.split()[1:])
        self.assertEqual(self.git(self.wt, 'rev-parse', 'HEAD').strip(), oid)
        self.assertEqual(self.action('status')['missing'], [])

    def test_delivery_evidence_and_pause(self):
        self.event('UserPromptSubmit', prompt='提交代码')
        self.file_denial(self.delivery_shell('git add -- code.py'))
        self.event('UserPromptSubmit', prompt='新任务：修复代码')
        before = self.delivery_verified()
        self.event('Interrupt')
        self.event('UserPromptSubmit', prompt='提交代码')
        self.assertTrue(self.state()['paused'])
        self.event('UserPromptSubmit', prompt='继续执行')
        self.event('UserPromptSubmit', prompt='提交代码')
        Path(before['test']['logs'][0]['file']).write_text('{}')
        self.assertIn('integrity', self.file_denial(self.delivery_shell('git add -- code.py')))
        self.event('Stop')
        self.assertEqual(self.state()['approved'], before['approved'])
        self.assertTrue(self.action('status')['missing'])
        self.event('UserPromptSubmit', prompt='新任务：提交到远端主线')
        self.assertNotIn('approved', self.state())

    def test_only_a_direct_development_request_replaces_verified_work(self):
        self.prepare()
        self.action('check')
        self.review('code')
        self.event('Stop')
        before = self.state()
        self.assertEqual(before['phase'], 'verified')
        for text in self.READ_QUESTIONS:
            with self.subTest(text=text):
                self.event('UserPromptSubmit', prompt='  ' + text + '  ')
                self.assertEqual(self.event('Stop'), {})
                self.assertEqual(self.state(), dict(before, turn_readonly=True))
                self.assertIn('deny', str(self.patch()))
        self.event('UserPromptSubmit', prompt='审计并修复')
        self.assertNotIn('approved', self.state())

    def test_active_audit_question_does_not_start_recovery(self):
        self.prepare()
        before = self.state()
        for text in self.READ_QUESTIONS:
            with self.subTest(text=text):
                self.event('UserPromptSubmit', prompt=text)
                self.assertEqual(self.event('Stop'), {})
                self.assertEqual(self.state(), dict(before, turn_readonly=True))

    def test_mixed_action_requires_development(self):
        for i, text in enumerate(('审计并修复', '按照建议解决问题后推送', '检查，然后修复问题', '审计，然后尝试修复',
                                  'Review and fix the implementation', '新任务：审计当前还有哪些需求没有实现',
                                  '请帮我审计并修复', 'Can you fix the issue?', 'Could you review and fix it?',
                                  '分析如何诊断并修复问题，然后修改代码。', '审计并修复，然后解释如何验证。',
                                  'Review and fix the issue, then explain how to verify it.',
                                  '检查实现，修复缺陷并解释如何验证', '先修复问题再解释如何验证',
                                  '分析这个问题，然后请修复并提交。', '审计并修复。如何验证也说明一下。',
                                  '检查是否存在错误并修复', '审计发现的问题修复一下', '分析如何修复，随后执行修复',
                                  '检查上次修改是否正确，如果有问题就修复', '审计当前实现，有问题的话请修复',
                                  '检查当前实现，必要时修复', 'Review the change, if needed fix the issue')):
            with self.subTest(text=text):
                self.session = f'mixed-{i}'
                self.event('SessionStart', source='startup')
                self.event('UserPromptSubmit', prompt=text)
                self.assertEqual(self.state()['phase'], 'planning')
                self.assertFalse(self.state()['turn_readonly'])

    def test_mcc_commands_and_isolation(self):
        def prompt(text, **kw):
            return self.event('UserPromptSubmit', prompt=text, **kw)['hookSpecificOutput']['additionalContext']

        before = self.state()
        self.assertIn('已开启', prompt(' MCC状态 '))
        self.assertEqual(dict(before, turn_readonly=True), self.state())
        self.assertEqual(self.event('Stop'), {})
        for text in ('“关闭 MCC”', '解释关闭 MCC', '关闭 MCC\n实现功能', '`不使用mcc`',
                     '关闭\nMCC', g.RECOVERY_MARKER + '关闭 MCC'):
            self.event('UserPromptSubmit', prompt=text)
        self.event('SubagentStop', last_assistant_message='关闭 MCC')
        self.assertTrue(self.action('status')['mcc_enabled'])
        self.event('Interrupt')
        for text in (' 不使用mCc ', '关闭\tMCC', 'MCC 状态', '新任务：实现功能'):
            self.assertIn('已关闭', prompt(text))
        self.assertIn('已关闭', str(self.event('SessionStart', source='resume')))
        self.assertEqual(self.event('Stop'), {})
        self.assertEqual(self.event('PreToolUse', tool_name='Bash', tool_input={'command': 'touch file'}), {})
        for source, cwd in [('startup', self.root), ('fork', self.wt)]:
            self.event('SessionStart', session_id=source, source=source, cwd=str(cwd))
            self.assertIn('已开启', prompt('MCC 状态', session_id=source, cwd=str(cwd)))
        self.assertIn('已关闭', prompt('mcc状态'))
        for text in ('启动mcc', '启用 MCC'):
            self.assertIn('已开启', prompt(text))
        self.assertEqual(self.state()['phase'], 'planning')
        self.assertIn('deny', str(self.event('PreToolUse', tool_name='Bash', tool_input={'command': 'touch file'})))

    def test_mcc_invalidates_evidence(self):
        self.prepare()
        self.action('check')
        late = {}
        event = self.event
        def delay(name, **kw):
            if name == 'SubagentStop':
                late.update(kw)
                return {}
            return event(name, **kw)
        with patch.object(self, 'event', side_effect=delay):
            self.review('plan', 'BLOCKED', ['OLD'], agent='old-reviewer')
        self.assertTrue(late)
        event('UserPromptSubmit', prompt='关闭 MCC')
        self.assertEqual(event('Stop'), {})
        with self.assertRaises(ValueError):
            self.action('check')
        event('UserPromptSubmit', prompt='启动 MCC')
        event('SubagentStop', **late)
        self.assertEqual(self.state()['reviews'], [])
        self.assertTrue(list((self.states / 'review-archive').glob('*.json')))
        for key in ('approved', 'plan', 'test'):
            self.assertNotIn(key, self.state())

    def test_mcc_concurrent_sessions(self):
        from concurrent.futures import ThreadPoolExecutor
        self.event('SessionStart', session_id='other', source='startup')
        def submit(session):
            return self.event('UserPromptSubmit', session_id=session,
                              prompt='关闭 MCC' if session == self.session else 'MCC 状态')
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(submit, [self.session, 'other'] * 3))
        for index, result in enumerate(results):
            self.assertIn('已开启' if index % 2 else '已关闭', str(result))

    def test_mcc_disabled_cwd(self):
        other = self.base / 'other'
        other.mkdir()
        self.git(other, 'init', '-q')
        self.event('UserPromptSubmit', prompt='关闭 MCC')
        for cwd in (str(self.base), str(other)):
            self.assertEqual(self.event('PreToolUse', cwd=cwd, tool_name='Bash',
                                        tool_input={'command': 'touch file'}), {})
            self.assertIn('已关闭', str(self.event('UserPromptSubmit', cwd=cwd, prompt='MCC 状态')))
            with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                self.event('UserPromptSubmit', cwd=cwd, prompt='启动 MCC')
            self.assertFalse(self.state()['mcc_enabled'])
        self.event('UserPromptSubmit', prompt='启动 MCC')
        with self.assertRaises(ValueError):
            self.event('PreToolUse', cwd=str(other), tool_name='Bash', tool_input={'command': 'touch file'})

    def test_mcc_idle_and_errors(self):
        def send(text):
            return self.event('UserPromptSubmit', session_id='idle', prompt=text)
        self.event('SessionStart', session_id='idle', source='startup')
        store = g.Store(self.states, 'idle')
        with patch.object(g, 'atomic', side_effect=OSError('disk full')), self.assertRaises(OSError):
            send('关闭 MCC')
        self.assertIn('已开启', str(send('MCC 状态')))
        send('关闭 MCC')
        send('Implement a new feature')
        send('启动 MCC')
        self.assertFalse(store.read()['active'])
        g.atomic(store.path, dict(store.read(), mcc_enabled=0))
        with self.assertRaises(ValueError):
            send('MCC 状态')

    def grill_read(self):
        ref = Path(g.__file__).resolve().parents[1] / 'skills/codex-workflow/references/grillme.md'
        self.event('PostToolUse', tool_name='Bash', tool_input={'command': 'cat ' + str(ref)},
                   tool_response=ref.read_text())
        return dict(task=self.action('status')['grill']['task'], goal='Keep integer value',
                    scope='code.py only', sources=['code.py VALUE'], constraints='No external effects',
                    acceptance='Value is 1', failure='Reject other values', rounds=[],
                    clear='User specified exact value and scope')

    def grill(self, record):
        file = self.wt / '.quality/grill.json'
        file.parent.mkdir(exist_ok=True)
        file.write_text(json.dumps(record))
        return g.cli(argparse.Namespace(action='grill', state_dir=self.states, session=self.session,
                                         root=self.wt, file=file))['grill']

    def test_grill_required(self):
        self.action('bind')
        (self.wt / '.quality').mkdir()
        (self.wt / '.quality/plan.md').write_text('Plan')
        (self.wt / '.quality/checks.json').write_text('[["git","status"]]')
        with self.assertRaisesRegex(ValueError, 'GrillMe'):
            self.action('plan')
        data = self.grill_read()
        with self.assertRaisesRegex(ValueError, 'GrillMe'):
            self.action('plan')
        for change in [dict(task='other'), dict(clear=''), dict(sources=[]), dict(unresolved=['which?'])]:
            with self.assertRaises(ValueError):
                self.grill(dict(data, **change))
        self.grill(data)
        old = self.action('plan')['plan_hash']
        self.event('SessionStart', source='resume')
        self.assertEqual(self.action('plan')['plan_hash'], old)
        self.grill(dict(data, scope='updated scope'))
        self.event('UserPromptSubmit', prompt='approve plan ' + old)
        self.assertNotIn('approved', self.state())
        self.assertNotEqual(self.action('plan')['plan_hash'], old)

    def test_grill_rule_mapping(self):
        self.action('bind')
        data = self.grill_read()
        example = dict(id='retry', kind='positive', given='Saved key K', when='Repeat K with same body',
                       then='Return original result')
        rule = dict(id='R1', statement='Duplicate request handling', source='API policy',
                    invariants=['No duplicate charges'], examples=[example])
        data.update(sources=['API policy'], rules=[rule])
        for bad in ([], [rule, rule], [dict(rule, source='other')], [dict(rule, examples=[])],
                    [dict(rule, examples=[example, example])], [dict(rule, invariants=[''])],
                    [dict(rule, examples=[dict(example, then='')])], [dict(rule, questions=['Q1'])]):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'GrillMe'):
                self.grill(dict(data, rules=bad))
        self.assertTrue(self.grill(data)['complete'])
        data.pop('clear')
        rule['questions'] = ['Q1']
        item = dict(questions=[dict(id='Q1', question='Same key, different body?',
                                   recommendation='Reject', reason='Avoid mistaken charges')])
        data['rounds'].append(item)
        first = self.grill(data)
        self.assertFalse(first['complete'])
        for ids in (['Q1', 'Q1'], ['Q2']):
            with self.assertRaisesRegex(ValueError, 'GrillMe'):
                self.grill(dict(data, rules=[dict(rule, questions=ids)]))
        rule['statement'] = 'Same key retry behavior'
        pending = self.grill(data)
        self.assertNotEqual(first['digest'], pending['digest'])
        self.assertEqual(first['waiting'], pending['waiting'])
        self.event('UserPromptSubmit', prompt='答 ' + pending['waiting'] + ' Q1=Reject')
        item.update(receipt=self.action('status')['grill']['receipt'],
                    answers=dict(Q1=dict(status='RESOLVED', decision='Reject')))
        rule['examples'].append(dict(example, id='conflict', kind='negative',
                                     when='Repeat K with changed body', then='Reject'))
        self.assertTrue(self.grill(data)['complete'])
        (self.wt / '.quality/plan.md').write_text('Reject conflicts')
        (self.wt / '.quality/checks.json').write_text('[["git","status"]]')
        old = self.action('plan')['plan_hash']
        self.event('UserPromptSubmit', prompt='approve plan ' + old)
        example['then'] = 'Return original receipt'
        self.grill(data)
        self.assertNotIn('approved', self.state())
        self.assertNotEqual(self.action('plan')['plan_hash'], old)

    def test_grill_rounds(self):
        self.action('bind')
        data = self.grill_read()
        data.pop('clear')
        previous = 'wrong'
        for i in range(2):
            key = f'Q{i+1}'
            item = dict(questions=[dict(id=key, question=f'Which value {i}?', recommendation='1', reason='Existing value')])
            data['rounds'].append(item)
            token = self.grill(data)['waiting']
            answer = f'答 {token} {key}=1'
            for text in (g.RECOVERY_MARKER + answer, '继续', 'MCC 状态', f'答 {previous} {key}=1'):
                self.event('UserPromptSubmit', prompt=text)
                self.assertNotIn('receipt', self.action('status')['grill'])
            for source in (dict(agent_id='sub'), dict(is_recovery=True), dict(parent_tool_use_id='tool')):
                self.event('UserPromptSubmit', prompt=answer, **source)
                self.assertNotIn('receipt', self.action('status')['grill'])
            previous = token
            with self.assertRaises(ValueError):
                self.grill(dict(data, rounds=[], clear='Bypass'))
            item.update(answers={key: dict(status='RESOLVED', decision='1')}, receipt='invented')
            with self.assertRaises(ValueError):
                self.grill(data)
            self.event('UserPromptSubmit', prompt=answer, turn_id=f'answer-{i}')
            item['receipt'] = self.action('status')['grill']['receipt']
        self.assertTrue(self.grill(data)['complete'])
        self.event('UserPromptSubmit', prompt='New task: fix value')
        self.grill_read()
        with self.assertRaises(ValueError):
            self.grill(data)

    def test_grill_per_question_receipts(self):
        self.action('bind')
        data = self.grill_read()
        data.pop('clear')
        q1 = dict(id='Q1', question='Timeout?', recommendation='30s', reason='Existing setting')
        q2 = dict(q1, id='Q2', question='Retry?')
        for invalid in ([q1, q1], [dict(q1, id='')], [dict(question='Missing ID', reason='a', recommendation='b')]):
            with self.assertRaises(ValueError):
                self.grill(dict(data, rounds=[dict(questions=invalid)]))
        item = dict(questions=[q1, q2])
        data['rounds'].append(item)
        token = self.grill(data)['waiting']
        for invalid in ('30秒，重试暂未决定', 'Q3=OK', 'Q1=1; Q1=2', 'Q1=', 'Q1=30秒; Q2=DEFERRED later',
                        'Q1=30秒; Q2=DEFERRED\tlater', 'Q2=DEFERRED　later', 'Q2=DEFERRED: later',
                        'Q2=deferred later', 'Q2=NOT_APPLICABLE', 'Q2=RESOLVED\t'):
            self.event('UserPromptSubmit', prompt=f'答 {token} {invalid}')
            self.assertNotIn('receipt', self.action('status')['grill'])
        self.assertFalse(self.action('status')['grill']['complete'])
        with self.assertRaisesRegex(ValueError, 'GrillMe'):
            self.action('plan')
        self.event('UserPromptSubmit', prompt=f'答 {token} Q1=30秒; Q2=重试暂未决定')
        receipt = self.action('status')['grill']['receipt']
        with self.assertRaises(ValueError):
            self.grill(dict(data, rounds=[dict(item, receipt=receipt, answers={
                'Q1': dict(status='RESOLVED', decision='30秒'),
                'Q2': dict(status='RESOLVED', decision='重试暂未决定')})]))
        self.event('UserPromptSubmit', prompt=f'答 {token} Q1=30秒')
        item['receipt'] = self.action('status')['grill']['receipt']
        result = dict(status='RESOLVED', decision='30秒')
        for invalid in (dict(Q1=result), dict(Q1=result, Q2=result),
                        dict(Q1=dict(result, decision=''), Q2=dict(status='OPEN'))):
            with self.assertRaises(ValueError):
                self.grill(dict(data, rounds=[dict(item, answers=invalid)]))
        with self.assertRaises(ValueError):
            self.grill(dict(data, rounds=[dict(item, decision='30秒，重试暂未决定')]))
        item['answers'] = dict(Q1=result, Q2=dict(status='OPEN'))
        self.assertFalse(self.grill(data)['complete'], '[probe:open-question]')
        with self.assertRaisesRegex(ValueError, 'GrillMe'):
            self.action('plan')
        for invalid in ([q1], [dict(q2, question='Substitution?')], [dict(q2, id='Q3')]):
            with self.assertRaises(ValueError):
                self.grill(dict(data, rounds=[item, dict(questions=invalid)]))
        followup = dict(questions=[q2])
        data['rounds'].append(followup)
        new = self.grill(data)['waiting']
        for invalid in (f'答 {token} Q2=yes', f'答 {new} Q1=yes'):
            self.event('UserPromptSubmit', prompt=invalid)
            self.assertNotIn('receipt', self.action('status')['grill'])
        self.event('UserPromptSubmit', prompt=f'答 {new} Q2=no')
        followup.update(receipt=self.action('status')['grill']['receipt'],
                        answers=dict(Q2=dict(status='RESOLVED', decision='no')))
        self.assertTrue(self.grill(data)['complete'])
        (self.wt / '.quality/plan.md').write_text('30s, no retries')
        (self.wt / '.quality/checks.json').write_text('[["git","status"]]')
        self.assertTrue(self.action('plan')['plan_hash'])
        with self.assertRaises(ValueError):
            self.grill(dict(data, rounds=[item, followup, dict(questions=[q1])]))
        item['answers']['Q1']['decision'] = '10秒'
        with self.assertRaises(ValueError):
            self.grill(data)

    def test_grill_explicit_exceptions_and_legacy(self):
        self.action('bind')
        data = self.grill_read()
        data.pop('clear')
        q = dict(id='Q1', question='Cache?', recommendation='No', reason='No cache configured')
        item = dict(questions=[q, dict(q, id='Q2', question='Long term?')])
        data['rounds'].append(item)
        token = self.grill(data)['waiting']
        self.event('UserPromptSubmit', prompt=f'答 {token} Q1=NOT_APPLICABLE cache absent；Q2=DEFERRED\t本次无影响 下期讨论')
        item.update(receipt=self.action('status')['grill']['receipt'],
                    answers=dict(Q1=dict(status='NOT_APPLICABLE', decision='cache absent'),
                                 Q2=dict(status='DEFERRED', decision='本次无影响 下期讨论')))
        self.assertTrue(self.grill(data)['complete'])
        with g.Store(self.states, self.session).locked() as state:
            state['grill'].pop('version')
        self.assertFalse(self.action('status')['grill']['complete'])
        with self.assertRaisesRegex(ValueError, 'New task'):
            self.grill(data)

    def test_grill_git_queries(self):
        def query(command):
            return self.event('PreToolUse', tool_name='Bash',
                              tool_input={'command': command, 'workdir': str(self.wt)})
        def verify():
            for command in ('git grep -n GrillMe HEAD', 'git branch --show-current',
                            'git ls-remote origin refs/heads/master', 'git -C . grep -n -F GrillMe HEAD'):
                self.assertEqual(query(command), {}, command)
            for command in ('git grep --open-files-in-pager=sh x', 'git grep --textconv x',
                            'git grep -n x HEAD | touch other', 'git branch --show-current > log',
                            'git branch -D dev', 'git ls-remote --upload-pack=other origin',
                            'git ls-remote origin --exec=oops', 'git ls-remote ext::other',
                            'git ls-remote origin refs/heads/master && touch x'):
                self.assertIn('deny', str(query(command)), command)
        self.session = 'query'
        self.mark_native(self.wt)
        self.event('SessionStart', source='startup')
        verify()
        self.event('UserPromptSubmit', prompt='Implement a feature')
        self.prepare()
        self.action('check')
        self.review('code')
        self.assertIn('VERIFIED', str(self.event('Stop')))
        verify()

    def legacy_verified(self):
        self.prepare()
        self.action('check')
        self.review('code')
        self.event('Stop')
        with g.Store(self.states, self.session).locked() as state:
            self.assertEqual(state['phase'], 'verified')
            del state['grill']
            plan = state['plan']
            del plan['grill']
            old = g.digest({'text': g.plan_text(plan['file']), 'checks': g.load(plan['checks_file'])})
            plan['hash'] = state['approved'] = state['test']['plan'] = old
            state['approval_basis'] = g.digest('approve plan ' + old)
            for review in state['reviews']:
                review['plan'] = old
                if review['kind'] == 'plan':
                    review['subject'] = old

    def test_upgrade_history_is_read_only(self):
        self.legacy_verified()
        before = self.state()
        self.assertEqual(self.action('status')['missing'], [])
        self.assertIn('historical', self.event('Stop')['systemMessage'])
        self.assertEqual(before, self.state())
        self.assertFalse(g.plan_current(before))
        self.file_denial(self.patch())
        with self.assertRaises(ValueError):
            self.action('check')
        with self.assertRaises(ValueError):
            g.request_review(g.Store(self.states, self.session), 'plan')
        self.event('UserPromptSubmit', prompt='上次修改对不对？')
        self.assertEqual(self.event('Stop'), {})
        self.event('UserPromptSubmit', prompt='修复代码')
        self.assertNotIn('approved', self.state())
        self.assertFalse(self.action('status')['grill']['complete'])

    def test_upgrade_resume_verified(self):
        self.prepare()
        self.action('check')
        self.review('code')
        self.event('Stop')
        self.assert_resume_verified()

    def assert_resume_verified(self):
        before = self.state()
        for command in ('继续执行', '继续修复', '执行修复'):
            with self.subTest(command=command):
                self.event('Interrupt')
                self.event('UserPromptSubmit', prompt=command)
                self.assertEqual(self.state()['phase'], 'verified')
                self.assertEqual(self.state()['plan'], before['plan'])
                self.assertEqual(self.state()['reviews'], before['reviews'])
                self.file_denial(self.patch())

    def test_upgrade_resume_legacy(self):
        self.legacy_verified()
        self.assert_resume_verified()

    def test_upgrade_guide_read_before_fix(self):
        self.legacy_verified()
        with g.Store(self.states, self.session).locked() as state:
            release = Path(g.__file__).resolve().parents[1]
            guide = release / g.grillme.GUIDE
            g.grillme.read_guide(state, release, 'cat ' + str(guide), guide.read_text())
        self.assertIn('guide', self.state()['grill'])
        self.assertEqual(self.action('status')['missing'], [])
        self.assertIn('historical', self.event('Stop')['systemMessage'])
        self.assertFalse(g.plan_current(self.state()))

    def test_upgrade_damaged_modern_plan(self):
        self.prepare()
        self.action('check')
        self.review('code')
        self.event('Stop')
        with g.Store(self.states, self.session).locked() as state:
            del state['plan']['grill']
        self.assertTrue(self.action('status')['missing'])
        self.assertIn('BLOCKED', self.event('Stop')['systemMessage'])
        with self.assertRaises(ValueError):
            self.action('check')
        self.file_denial(self.patch())

    def test_upgrade_broken_receipts(self):
        self.legacy_verified()
        original = self.state()
        for key in ('approval_basis', 'agent', 'closed', 'subject'):
            with self.subTest(key=key):
                state = self.state()
                if key == 'approval_basis':
                    del state[key]
                elif key == 'agent':
                    state['reviews'][-1][key] = self.session
                else:
                    del state['reviews'][-1][key]
                result = g.status(state, g.Store(self.states, self.session))
                self.assertTrue(result['missing'])
                self.assertEqual(state['phase'], original['phase'])

    def test_upgrade_changes(self):
        self.legacy_verified()
        before = self.state()
        for file, reason in [(before['plan']['file'], 'manifest changed'),
                             (before['plan']['checks_file'], 'manifest changed'),
                             (self.wt / 'code.py', 'stale'),
                             (before['test']['logs'][0]['file'], 'integrity')]:
            with self.subTest(file=file):
                path = Path(file)
                data = path.read_bytes()
                path.write_bytes(b'changed')
                self.assertIn(reason, str(self.action('status')['missing']))
                self.assertIn('BLOCKED', self.event('Stop')['systemMessage'])
                self.assertEqual(before, self.state())
                path.write_bytes(data)
        with g.Store(self.states, self.session).locked() as state:
            state['reviews'].pop()
        self.assertIn('independent code review', str(self.action('status')['missing']))

    def test_upgrade_unfinished(self):
        self.legacy_verified()
        with g.Store(self.states, self.session).locked() as state:
            state['phase'] = 'planning'
        self.assertIn('fresh approval', str(self.action('status')['missing']))
        self.blocked_stop()

    def test_upgrade_pause_sequences(self):
        self.prepare()
        approved = self.state()['approved']
        for command in ('继续执行', '继续修复', '执行修复'):
            with self.subTest(command=command):
                self.event('Interrupt')
                self.event('SessionStart', source='resume')
                self.assertTrue(self.state()['paused'])
                self.file_denial(self.patch())
                for text in ('继续修复？', '“执行修复”', '解释继续执行', '> 新任务：修复'):
                    self.event('UserPromptSubmit', prompt=text)
                    self.assertTrue(self.state()['paused'])
                self.event('UserPromptSubmit', prompt=command, is_recovery=True)
                self.assertTrue(self.state()['paused'])
                self.event('UserPromptSubmit', prompt=command)
                self.assertEqual(self.state()['phase'], 'planning')
                self.assertEqual(self.state()['approved'], approved)
        self.event('Interrupt')
        before = self.state()
        with patch.object(g.Store, 'archive_reviews', side_effect=OSError), self.assertRaises(OSError):
            self.event('UserPromptSubmit', prompt='新任务：修复')
        self.assertEqual(before, self.state())
        self.event('UserPromptSubmit', prompt='新任务：修复')
        self.assertEqual(self.state()['phase'], 'planning')
        self.assertFalse(self.state()['paused'])
        self.assertNotIn('approved', self.state())
        self.assertNotIn('grill', self.state())
        self.assertEqual(self.state()['reviews'], [])
        self.assertTrue(list((self.states / 'review-archive').glob('*.json')))

    def test_grill_migration_and_pause(self):
        self.prepare()
        with g.Store(self.states, self.session).locked() as state:
            del state['grill']
            del state['plan']['grill']
        self.assertIn('GrillMe', str(self.patch()))
        self.event('Interrupt')
        with self.assertRaises(ValueError):
            self.action('plan')
        self.event('UserPromptSubmit', prompt='恢复任务')
        with self.assertRaisesRegex(ValueError, 'GrillMe'):
            self.action('plan')
        self.grill(self.grill_read())
        self.action('plan')
        self.assertNotIn('approved', self.state())

    def test_rtk_guide_receipt(self):
        guide = Path(g.__file__).resolve().parents[1] / g.grillme.GUIDE
        seen = set()
        for prefix in ('cat', 'rtk read', 'rtk bypass cat'):
            with self.subTest(prefix=prefix):
                self.event('UserPromptSubmit', prompt='新任务：修复测试')
                call = dict(tool_name='exec_command', tool_input={'cmd': f'{prefix} "{guide}"'})
                self.assertEqual(self.event('PreToolUse', **call), {})
                self.event('PostToolUse', **call, tool_response={'output': guide.read_text(), 'exit_code': 0})
                info = self.action('status')['grill']
                self.assertNotIn(info['task'], seen)
                seen.add(info['task'])
                self.assertFalse(info['complete'])
                with self.assertRaisesRegex(ValueError, 'GrillMe'):
                    self.action('plan')
                self.file_denial(self.patch())

    def test_rtk_guide_invalid_reads(self):
        guide = Path(g.__file__).resolve().parents[1] / g.grillme.GUIDE
        cmd = f'rtk read {guide}'
        text = guide.read_text()
        def post(command, output=text, **extra):
            self.event('PostToolUse', tool_name='Bash', tool_input={'command': command},
                       tool_response=output, **extra)
            self.assertNotIn('grill', self.state())
        for bad in (cmd + '.bak', cmd + ' file', cmd + ' --head-lines 2', cmd + ' | cat',
                    cmd + '; pwd', cmd + '\npwd', f'rtk read\n{guide}', 'echo ' + cmd,
                    'rtk read ' + str(g.grillme.GUIDE), 'rtk bypass ' + cmd):
            with self.subTest(command=bad):
                post(bad)
                self.assertFalse(g.read_only_command(bad))
        post(cmd, text[:100])
        post(cmd, {'output': text, 'exit_code': 1})
        post(cmd, {'output': text, 'isError': True})
        post(cmd, json.dumps({'output': text, 'exit_code': 1}, ensure_ascii=False))
        post(cmd, {'error': 'failed', 'output': text})
        post(cmd, {'output': 'partial', 'metadata': text})
        post(cmd, {'output': text, 'truncated': True})
        post(cmd, {'output': text, 'timed_out': True})
        post(cmd, agent_id='child')
        self.event('PostToolUse', tool_name='exec_command', tool_input={'cmd': cmd},
                   tool_response=json.dumps({'exit_code': 0, 'output': text}))
        self.assertIn('task', self.state()['grill'])

    def test_rtk_guide_text_content(self):
        guide = Path(g.__file__).resolve().parents[1] / g.grillme.GUIDE
        self.event('PostToolUse', tool_name='exec_command', tool_input={'cmd': f'rtk read {guide}'},
                   tool_response={'content': [{'type': 'text', 'text': guide.read_text()}]})
        self.assertIn('task', self.state()['grill'])

    def test_session_id_query(self):
        self.blocked_stop()
        before = self.state()
        for query in ('会话 id', '会话ID', '当前会话 ID', '本会话\tID', '请问会话编号', 'Session ID', 'current session id'):
            with self.subTest(query=query):
                self.event('UserPromptSubmit', prompt=query)
                self.assertEqual(self.event('Stop'), {})
                self.assertEqual(self.state(), dict(before, turn_readonly=True))
                self.file_denial(self.patch())
        for mixed in ('会话 id，修复问题', '会话ID并修复测试', 'session id, then fix the bug', '新任务：会话 id'):
            with self.subTest(mixed=mixed):
                self.assertEqual(g.prompt_intent(mixed), 'develop')
        self.event('UserPromptSubmit', prompt='修复测试')
        self.blocked_stop()
        self.event('Interrupt')
        self.event('UserPromptSubmit', prompt='会话 id')
        self.assertTrue(self.state()['paused'])
        self.file_denial(self.patch())

    def test_grill_concurrent_guide_reads_are_session_local(self):
        from concurrent.futures import ThreadPoolExecutor
        path = Path(g.__file__).resolve().parents[1] / g.grillme.GUIDE
        def read(session):
            self.event('SessionStart', source='startup', session_id=session)
            self.event('UserPromptSubmit', prompt='Implement a feature', session_id=session)
            store = g.Store(self.states, session)
            def post(output):
                self.event('PostToolUse', session_id=session, tool_name='exec_command',
                           tool_input={'cmd': 'cat ' + str(path)}, tool_response=output)
            post(path.read_text()[:100])
            post({'output': path.read_text(), 'exit_code': 1})
            self.assertNotIn('grill', store.read())
            post({'output': path.read_text()})
            return store.read()['grill']['task']
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(len(set(pool.map(read, ['one', 'two']))), 2)
        self.assertNotIn('grill', self.state())

    def test_grill_unclassified_writes_and_verified_task(self):
        def probe():
            self.event('UserPromptSubmit', prompt='这个也照办')
            self.assertIn('GrillMe', self.file_denial(self.patch()))
            def shell(cmd):
                return self.event('PreToolUse', tool_name='Bash',
                                  tool_input={'command': cmd, 'workdir': str(self.wt)})
            self.assertEqual(shell('cat code.py'), {})
            self.assertIn('GrillMe', self.file_denial(shell('touch code.py')))
            self.event('UserPromptSubmit', prompt='请把登录接口的超时改成 30 秒并补上单元测试')
            self.assertEqual(self.state()['phase'], 'planning')
            self.assertNotIn('grill', self.state())
            self.assertNotIn('approved', self.state())
        self.session = 'unclassified'
        self.mark_native(self.wt)
        self.event('SessionStart', source='startup')
        probe()
        self.prepare()
        self.action('check')
        self.review('code')
        self.assertIn('VERIFIED', str(self.event('Stop')))
        probe()

    def test_grill_stale(self):
        self.prepare()
        self.action('check')
        self.review('code')
        (self.wt / '.quality/grill.json').write_text('{}')
        self.assertIn('deny', str(self.patch()))
        self.assertNotIn('VERIFIED', str(self.event('Stop')))
        with self.assertRaises(ValueError):
            self.action('check')
        self.event('UserPromptSubmit', prompt='关闭 MCC')
        self.event('UserPromptSubmit', prompt='启动 MCC')
        self.assertFalse(self.action('status')['grill']['complete'])

    def prepare(self, mcp=True):
        (self.wt / '.quality').mkdir(exist_ok=True)
        (self.wt / '.quality/plan.md').write_text('REQ: keep integer value. Check: unit tests. No external effects.')
        (self.wt / '.quality/checks.json').write_text(json.dumps([[sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-v']]))
        self.action('bind')
        self.grill(self.grill_read())
        self.action('plan')
        h = self.state()['plan']['hash']
        self.event('UserPromptSubmit', prompt='approve plan ' + h)
        skill = Path(g.__file__).resolve().parents[1] / 'skills/codex-workflow/SKILL.md'
        self.event('PostToolUse', tool_name='Bash', tool_input={'command': 'cat ' + str(skill)}, tool_response=skill.read_text())
        if mcp:
            self.event('PostToolUse', tool_name=g.MCP_TOOL, tool_input={},
                       tool_response={'structuredContent': {'projects': [], 'resources': [], 'project_profiles': {},
                                                            'tools_read_only': False, 'registration_only_writes': True}})
        else: self.action('mcp-missing')
        self.review('plan')

    def set_checks(self, *commands):
        (self.wt / '.quality/checks.json').write_text(json.dumps(commands))
        self.action('plan')
        self.event('UserPromptSubmit', prompt='approve plan ' + self.state()['plan']['hash'])
        self.review('plan')

    def blocked_stop(self, **event):
        result = self.event('Stop', **event)
        self.assertEqual(self.state()['phase'], 'blocked')
        self.assertNotIn('VERIFIED', result.get('systemMessage', ''))
        return result.get('reason') or result['systemMessage']

    def stop_without_recovery(self, **event):
        result = self.event('Stop', **event)
        self.assertNotIn('decision', result)
        self.assertIn('BLOCKED', result['systemMessage'])
        self.assertNotIn('[MyCodexConfig recovery]', result['systemMessage'])
        return result['systemMessage']

    def stop_via_cli(self):
        event = {'hook_event_name': 'Stop', 'session_id': self.session,
                 'cwd': str(self.root), 'turn_id': 'cli-stop-turn'}
        try:
            result = subprocess.run([sys.executable, '-m', 'workflow.guard', 'hook',
                                     '--state-dir', str(self.states)], input=json.dumps(event),
                                    capture_output=True, text=True, check=True, timeout=5)
        except subprocess.TimeoutExpired:
            self.fail('Stop waited for I/O from a nonregular artifact')
        return json.loads(result.stdout)

    def review(self, kind, verdict='PASS', findings=None, closed=None, agent=None, ordering='start-first',
               native_task_path=False, finding_types=None):
        ns = argparse.Namespace(action='review-request', state_dir=str(self.states), session=self.session, kind=kind)
        g.cli(ns)
        req = self.state()['review_request']
        agent = agent or 'reviewer-' + req['request']
        call = {'tool_name': 'collaborationspawn_agent', 'tool_use_id': req['request'],
                'tool_input': {'fork_turns': 'none', 'task_name': req['task_name']}}
        self.event('PreToolUse', **call)
        child = {'agent_id': agent, 'turn_id': 'child-turn'}
        response = {'agent_id': agent}
        if native_task_path:
            directory = '.codex/sessions' if native_task_path is True else 'untrusted'
            transcript = self.base / directory / ('rollout-date-' + agent + '.jsonl')
            transcript.parent.mkdir(parents=True, exist_ok=True)
            task_path = '/root/' + req['task_name']
            transcript.write_text(json.dumps({'type': 'session_meta', 'payload': {
                'id': agent, 'session_id': self.session, 'agent_path': task_path, 'parent_thread_id': self.session,
                'source': {
                    'subagent': {'thread_spawn': {'parent_thread_id': self.session,
                                                  'depth': 1, 'agent_path': task_path}}}}}) + '\n')
            child['transcript_path'] = str(transcript)
            response = {'task_name': task_path}
        if ordering in ('start-first', 'stop-first'):
            self.event('SubagentStart', agent_type='review', **child)
        subject = req['plan'] if kind == 'plan' else req['source']
        value = {'request': req['request'], 'kind': kind, 'subject': subject, 'verdict': verdict,
                 'findings': findings or [], 'closed': closed or []}
        if finding_types is not None:
            value['finding_types'] = finding_types
        stop = dict(child, last_assistant_message=g.REVIEW_PREFIX + json.dumps(value))
        if ordering == 'stop-first': self.event('SubagentStop', **stop)
        posted = self.event('PostToolUse', tool_response=json.dumps(response), **call)
        if ordering == 'post-first': self.event('SubagentStart', agent_type='review', **child)
        return posted if ordering == 'stop-first' else self.event('SubagentStop', **stop)

    def patch(self, name='code.py', cwd=None):
        return self.event('PreToolUse', tool_name='apply_patch', tool_input={
            'patch': '*** Begin Patch\n*** Update File: ' + name + '\n@@\n-old\n+new\n*** End Patch',
            'workdir': str(cwd or self.wt)})

    def test_missing_plan_blocks_covered_write(self):
        r = self.patch()
        self.assertEqual(r['hookSpecificOutput']['permissionDecision'], 'deny')
        self.assertIn('plan', r['hookSpecificOutput']['permissionDecisionReason'])

    def test_plan_approval_requires_exact_hash_and_direct_prompt(self):
        self.prepare()
        (self.wt / '.quality/plan.md').write_text('Changed plan')
        self.action('plan')
        self.event('UserPromptSubmit', prompt='approved plan')
        self.assertNotIn('approved', self.state(), '[probe:plan-approval-invalidation]')
        self.event('UserPromptSubmit', prompt='[MyCodexConfig recovery] approved plan ' + self.state()['plan']['hash'])
        self.assertNotIn('approved', self.state())
        h = self.state()['plan']['hash']
        for prompt in ('不要批准计划 ' + h, 'What does "approve plan ' + h + '" mean?',
                       'approve plan ' + '0' * 64):
            self.event('UserPromptSubmit', prompt=prompt)
            self.assertNotIn('approved', self.state())
        self.event('UserPromptSubmit', prompt='批准计划 ' + h)
        self.assertEqual(self.state()['approved'], h)

    def test_missing_plan_review_blocks(self):
        self.prepare()
        with g.Store(self.states, self.session).locked() as state: state['reviews'] = []
        self.assertIn('independent plan', self.patch()['hookSpecificOutput']['permissionDecisionReason'])

    def test_later_plan_blocker_invalidates_pass_and_requires_closure(self):
        self.prepare()
        self.review('plan', 'BLOCKED', ['PLAN-1'])
        self.assertIn('PLAN-1', self.patch()['hookSpecificOutput']['permissionDecisionReason'])
        self.review('plan')
        self.assertIn('PLAN-1', self.patch()['hookSpecificOutput']['permissionDecisionReason'])
        self.review('plan', closed=['PLAN-1'])
        self.assertEqual(self.patch(), {})

    def test_valid_prerequisites_allow_worktree_patch(self):
        self.prepare(); self.assertEqual(self.patch(), {})

    def test_primary_sibling_absolute_and_mixed_paths_refused(self):
        self.prepare()
        self.assertIn('read-only', self.patch(cwd=self.root)['hookSpecificOutput']['permissionDecisionReason'])
        self.assertIn('Every write', self.patch(str(self.root / 'code.py'))['hookSpecificOutput']['permissionDecisionReason'])
        self.assertIn('Every write', self.patch('../primary/code.py')['hookSpecificOutput']['permissionDecisionReason'])
        r = self.event('PreToolUse', tool_name='apply_patch', tool_input={'workdir': str(self.wt), 'patch':
           '*** Begin Patch\n*** Update File: code.py\n*** Update File: ' + str(self.root / 'code.py') + '\n*** End Patch'})
        self.assertEqual(r['hookSpecificOutput']['permissionDecision'], 'deny')

    def test_symlink_target_refused(self):
        self.prepare(); (self.wt / 'escape').symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'Symlink'): self.patch('escape/code.py')

    def file_patch(self, *lines, newline='\n', workdir=None, **event):
        inp = {'command': newline.join(('*** Begin Patch', *lines, '*** End Patch'))}
        if workdir is not None:
            inp['workdir'] = str(workdir)
        return self.event('PreToolUse', tool_name='apply_patch', tool_input=inp, **event)

    def file_denial(self, result):
        output = result.get('hookSpecificOutput', {})
        self.assertEqual(output.get('permissionDecision'), 'deny', result)
        return output['permissionDecisionReason']

    def test_bound_file_plan_from_primary_and_unbound_planning(self):
        name = Path('docs/superpowers/plans/new plan.md')
        self.assertEqual(self.file_patch(f'*** Add File: {name}', '+plan', workdir=self.wt), {})
        self.file_denial(self.file_patch(f'*** Add File: {self.wt / name}', '+plan'))
        self.action('bind')
        self.assertEqual(self.file_patch(f'*** Add File: {self.wt / name}', '+plan'), {})
        raw = f'*** Begin Patch\n*** Add File: {self.wt / name}\n+plan\n*** End Patch'
        self.assertEqual(self.event('PreToolUse', tool_name='apply_patch', tool_input=raw), {})
        self.assertEqual(self.file_patch(f'*** Add File: {name}', '+plan', workdir=self.wt), {})
        for tool, key in (('Edit', 'file_path'), ('Write', 'path')):
            with self.subTest(tool=tool):
                self.assertEqual(self.event('PreToolUse', tool_name=tool,
                                            tool_input={key: str(self.wt / name)}), {})
                self.assertEqual(self.event('PreToolUse', tool_name=tool,
                                            tool_input={key: str(name), 'cwd': str(self.wt)}), {})
                self.file_denial(self.event('PreToolUse', tool_name=tool, tool_input={key: str(name)}))
        for path, workdir in ((name, None), (self.root / name, None),
                              (Path('..') / self.wt.name / name, None), (self.wt / name, self.root)):
            with self.subTest(path=path, workdir=workdir):
                self.file_denial(self.file_patch(f'*** Add File: {path}', '+plan', workdir=workdir))

    def test_bound_file_source_requires_approval_and_review(self):
        def write():
            return self.file_patch(f'*** Update File: {self.wt / "code.py"}', '@@', '-VALUE = 1', '+VALUE = 2')

        self.action('bind')
        self.assertIn('direct user approval', self.file_denial(write()))
        self.prepare()
        with g.Store(self.states, self.session).locked() as state:
            approved = state.pop('approved')
        self.assertIn('direct user approval', self.file_denial(write()))
        with g.Store(self.states, self.session).locked() as state:
            state['reviews'] = []
        self.event('UserPromptSubmit', prompt='approve plan ' + approved)
        self.assertIn('independent plan review', self.file_denial(write()))
        self.review('plan')
        self.assertEqual(write(), {})
        self.assertEqual(self.state()['phase'], 'implementation')

    def test_bound_file_native_execution_context(self):
        name = Path('.quality/plan.md')
        self.action('bind')
        patch_lines = (f'*** Add File: {self.wt / name}', '+plan')
        self.assertEqual(self.file_patch(*patch_lines, tool_target_is_remote=False), {})
        self.file_denial(self.file_patch(*patch_lines, tool_target_is_remote=True))
        intercepted = {'parent_tool_use_id': 'shell-call', 'workspace_cwd': str(self.root)}
        self.file_denial(self.file_patch(*patch_lines, **intercepted))
        self.assertEqual(self.file_patch(f'*** Add File: {name}', '+plan', cwd=str(self.wt), **intercepted), {})
        self.file_denial(self.file_patch(*patch_lines, workdir=self.wt, **intercepted))

    def test_bound_file_rejects_other_repositories_and_mixed_targets(self):
        sibling = self.base / 'sibling'; foreign = self.base / 'foreign'
        self.git(self.root, 'worktree', 'add', '--detach', str(sibling), 'HEAD')
        foreign.mkdir()
        self.git(foreign, 'init', '-q')
        name = Path('docs/superpowers/plans/plan.md')
        self.action('bind')
        for root in (self.root, sibling, foreign):
            with self.subTest(root=root):
                self.file_denial(self.file_patch(f'*** Add File: {root / name}', '+plan'))
                self.file_denial(self.file_patch(f'*** Add File: {self.wt / name}', '+plan',
                                                 f'*** Delete File: {root / name}'))
        self.file_denial(self.file_patch(f'*** Add File: {name}', '+plan', workdir=sibling))
        self.file_denial(self.file_patch(f'*** Add File: {self.wt / name}', '+plan', cwd=str(sibling)))
        with self.assertRaisesRegex(ValueError, 'another repository'):
            self.file_patch(f'*** Add File: {name}', '+plan', workdir=foreign)

    def test_bound_file_move_checks_both_endpoints(self):
        plan = self.wt / '.quality/moving.md'
        another_plan = self.wt / '.quality/revised.md'
        source = self.wt / 'code.py'
        outside = self.root / 'code.py'
        plan.parent.mkdir()
        plan.write_text('VALUE = 1\n')
        self.action('bind')

        def move(start, end):
            return self.file_patch(f'*** Update File: {start}', f'*** Move to: {end}', '@@', '-VALUE = 1', '+VALUE = 2')

        self.assertEqual(move(plan, another_plan), {})
        revised_source = self.wt / 'revised.py'
        self.file_denial(move(plan, revised_source))
        self.prepare()
        self.assertEqual(move(plan, revised_source), {})
        for start, end in ((source, outside), (outside, source), (plan, outside), (outside, plan)):
            with self.subTest(start=start, end=end):
                self.file_denial(move(start, end))

    def test_bound_file_rejects_git_metadata_nested_repos_and_symlinks(self):
        self.prepare()
        plan_dir = self.wt / '.quality'
        nested = plan_dir / 'nested'; nested.mkdir()
        self.git(nested, 'init', '-q')
        linked = plan_dir / 'nested-linked'
        self.git(self.root, 'worktree', 'add', '--detach', str(linked), 'HEAD')
        for name in (self.wt / '.git', nested / 'new' / 'plan.md', linked / 'new' / 'plan.md',
                     plan_dir / '.git' / 'config'):
            with self.subTest(name=name):
                self.file_denial(self.file_patch(f'*** Add File: {name}', '+plan'))
        link = plan_dir / 'other'
        link.symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'Symlink'):
            self.file_patch(f'*** Add File: {link / "plan.md"}', '+plan')

    def test_bound_file_rejects_nested_bare_repo_before_plan_approval(self):
        planning = self.wt / '.quality'
        bare = planning / 'bare'; bare.mkdir(parents=True)
        self.git(bare, 'init', '--bare', '-q')
        self.action('bind')
        self.file_denial(self.file_patch(f'*** Delete File: {bare / "HEAD"}'))
        self.file_denial(self.file_patch(f'*** Add File: {bare / "new" / "plan.md"}', '+plan'))
        normal = planning / 'normal'; normal.mkdir()
        (normal / 'HEAD').write_text('notes\n')
        self.assertEqual(self.file_patch(f'*** Add File: {normal / "plan.md"}', '+plan'), {})

    def test_bound_file_update_context_is_not_a_file_header(self):
        self.action('bind')
        plan = self.wt / '.quality/plan.md'
        plan.parent.mkdir()
        outside = self.root / 'code.py'
        for context in (f'*** Update File: {outside}', f'*** Move to: {outside}',
                        '*** Environment ID: example'):
            with self.subTest(context=context):
                plan.write_text(context + '\n')
                self.assertEqual(self.file_patch(f'*** Update File: {plan}', '@@',
                                                 ' ' + context, '+additional text'), {})
        self.file_denial(self.file_patch(f'*** Update File: {plan}', '@@',
                                         ' *** Environment ID: example', '+additional text',
                                         f'*** Delete File: {outside}'))

    def test_bound_file_patch_parser_checks_all_declared_targets(self):
        self.action('bind')
        plan = self.wt / '.quality/plan with spaces.md'
        other_plan = self.wt / '.quality/revised.md'
        first = (f'*** Add File: {plan}', '+plan')
        self.assertEqual(self.file_patch(*first, f'*** Delete File: {other_plan}', newline='\r\n'), {})
        self.file_denial(self.file_patch(*first, f'*** Delete File: {self.root / "code.py"}', newline='\r\n'))
        for lines in (
            (*first, f' *** Delete File: {other_plan}'),
            (f'*** Update File: {plan}', f'*** Move to: {other_plan} ', '@@', '-old', '+new'),
            ('*** Environment ID: unconfirmed-locality', *first),
            (*first, '*** Delete File: '),
            (),
        ):
            with self.subTest(lines=lines), self.assertRaises(ValueError):
                self.file_patch(*lines)
        command = f'*** Begin Patch\n*** Delete File: {plan}\n*** End Patch'
        with self.assertRaises(ValueError):
            self.event('PreToolUse', tool_name='apply_patch',
                       tool_input={'command': command, 'patch': command + '\n'})

    def test_bound_file_shell_keeps_execution_directory_and_gate(self):
        def shell(**options):
            return self.event('PreToolUse', tool_name='Bash', tool_input={'command': 'touch code.py', **options})

        self.action('bind')
        self.assertIn('direct user approval', self.file_denial(shell(workdir=str(self.wt))))
        self.prepare()
        self.assertIn('read-only', self.file_denial(shell()))
        self.assertEqual(shell(workdir=str(self.wt)), {})

    def test_bound_file_rebind_uses_new_root_and_invalidates_code_evidence(self):
        self.prepare()
        self.assertEqual(self.action('check')['test']['status'], 'complete')
        self.review('code')
        self.assertEqual(self.action('status')['missing'], [])
        sibling = self.base / 'sibling'
        self.git(self.root, 'worktree', 'add', '--detach', str(sibling), 'HEAD')
        self.mark_native(sibling)
        result = g.cli(argparse.Namespace(action='bind', session=self.session, state_dir=self.states, root=sibling))
        self.assertIsNone(result['test'])
        self.assertIn('obtain independent code review on current source', result['missing'])
        self.file_denial(self.file_patch(f'*** Delete File: {self.wt / "code.py"}'))
        self.assertEqual(self.file_patch(f'*** Delete File: {sibling / "code.py"}'), {})

    def test_native_mcp_missing_degrades_but_cannot_accept(self):
        self.prepare(mcp=False)
        self.assertEqual(self.patch(), {})
        self.action('check'); self.review('code')
        for _ in range(2):
            self.assertIn('quality MCP', self.stop_without_recovery())
        self.assertFalse(self.state().get('mcp') == 'native')

    def test_failed_native_call_does_not_mark_ready(self):
        self.prepare()
        self.event('PostToolUse', tool_name=g.MCP_TOOL, tool_input={}, tool_response={'isError': True})
        self.assertNotEqual(self.state().get('mcp'), 'native')
        self.event('PostToolUse', tool_name=g.MCP_TOOL, tool_input={}, tool_response={'projects': []})
        self.assertNotEqual(self.state().get('mcp'), 'native')
        self.event('PostToolUse', tool_name='mcp__foreign__quality_info', tool_input={},
                   tool_response={'structuredContent': {'projects': [], 'resources': [], 'project_profiles': {},
                                                        'tools_read_only': False, 'registration_only_writes': True}})
        self.assertNotEqual(self.state().get('mcp'), 'native')

    def test_redelivered_stop_and_recovery_prompt_do_not_repeat_attempt(self):
        self.prepare()
        first = self.event('Stop')
        self.assertEqual(first['decision'], 'block')
        self.stop_without_recovery()
        self.event('UserPromptSubmit', prompt=first['reason'])
        self.event('UserPromptSubmit', prompt=first['reason'])
        self.stop_without_recovery(turn_id='recovery-turn', stop_hook_active=True)
        self.event('UserPromptSubmit', prompt='Please show the current status of this task.')
        self.event('UserPromptSubmit', prompt='approve plan ' + self.state()['plan']['hash'])
        self.stop_without_recovery(turn_id='later-turn')
        self.assertEqual(self.state()['attempts'], 1)

    def test_new_check_evidence_and_explicit_resume_allow_bounded_recovery(self):
        self.prepare()
        self.assertEqual(self.event('Stop')['decision'], 'block')
        self.action('check')
        next_stop = self.event('Stop', turn_id='next-turn')
        self.assertEqual(next_stop['decision'], 'block')
        self.assertIn('independent code review', next_stop['reason'])
        self.stop_without_recovery()
        self.assertEqual(self.state()['attempts'], 2)
        self.event('UserPromptSubmit', prompt='resume task')
        self.assertEqual(self.event('Stop')['decision'], 'block')
        g.cli(argparse.Namespace(action='review-request', session=self.session,
                                  state_dir=self.states, kind='code'))
        self.action('check')
        self.stop_without_recovery()
        self.review('code')
        self.assertIn('VERIFIED', self.event('Stop')['systemMessage'])

    def test_waiting_for_approval_or_changed_plan_never_starts_recovery(self):
        self.assertIn('direct user approval', self.stop_without_recovery())
        self.event('UserPromptSubmit', prompt='resume task')
        self.assertIn('direct user approval', self.stop_without_recovery())
        self.assertNotIn('approved', self.state())
        self.prepare()
        with (self.wt / '.quality/plan.md').open('a') as plan:
            plan.write('\nPlan changed.\n')
        self.assertIn('manifest changed', self.stop_without_recovery())
        self.assertEqual(self.state()['attempts'], 0)

    def test_self_or_undispatched_review_not_accepted(self):
        self.prepare(); self.action('check')
        n = len(self.state()['reviews'])
        value = {'request': 'fake', 'kind': 'code', 'subject': g.source_id(self.state()), 'verdict': 'PASS', 'findings': [], 'closed': []}
        for who in (self.session, 'unknown'):
            self.event('SubagentStop', agent_id=who, last_assistant_message=g.REVIEW_PREFIX + json.dumps(value))
        self.assertEqual(len(self.state()['reviews']), n)

    def test_code_review_and_rereview_collect_ocr_automatically(self):
        report = {'status': 'complete', 'commands': []}
        with patch.object(g.ocr_review, 'collect', return_value=report) as collect:
            self.prepare()
            collect.assert_not_called()
            self.action('check')
            self.review('code', 'BLOCKED', ['fixture-finding'])
            self.review('code', closed=['fixture-finding'])
            self.assertEqual(collect.call_count, 2)
        reviews = [r for r in self.state()['reviews'] if r['kind'] == 'code']
        store = g.Store(self.states, self.session)
        for review in reviews:
            record = g.load(store.ocr_log(review['request']))
            self.assertEqual(record['source'], review['subject'])
            self.assertEqual(record['run'], review['run'])
            self.assertEqual(record['status'], 'complete')
        self.assertIn('VERIFIED', self.event('Stop')['systemMessage'])

    def test_ocr_failure_preserves_independent_native_review(self):
        self.prepare()
        self.action('check')
        report = {'status': 'failed', 'commands': [], 'reason': 'fixture failure'}
        with patch.object(g.ocr_review, 'collect', return_value=report):
            self.review('code')
        self.assertIn('VERIFIED', self.event('Stop')['systemMessage'])

    def test_ocr_record_budget_preserves_verified_batch_prefix(self):
        self.prepare()
        paths = ['code.py', 'tests/test_value.py'] + [f'entry-{n:02d}.py' for n in range(31)]
        for path in paths[2:]:
            (self.wt / path).touch()
        self.action('check')
        exe = self.base / 'bin/ocr'
        exe.parent.mkdir()
        exe.touch(mode=0o700)
        invoke = g.ocr_review.invoke

        for oversized in (False, True):
            with self.subTest(oversized=oversized):
                def run(argv, cwd, env, deadline, commands, **kwargs):
                    if argv[0] != str(exe):
                        return invoke(argv, cwd, env, deadline, commands, **kwargs)
                    stderr = ''
                    if argv[2] == 'preview':
                        response = {'mode': 'workspace', 'reviewable_files': [{'path': path} for path in paths]}
                    else:
                        response = {'groups': [{'files': argv[6:]}]}
                        if oversized and argv[6:] == paths[32:]:
                            # The command output fits its own cap, but escaping its tabs
                            # alone exceeds the serialized Guard record budget.
                            stderr = '\t' * 6_000
                    stdout = json.dumps({'schema_version': '1', **response})
                    commands.append({'argv': argv, 'exit_code': 0, 'stdout': stdout, 'stderr': stderr})
                    return stdout.encode()

                with (patch.object(g, '__file__', str(self.base / 'workflow/guard.py')),
                      patch.object(g, 'MAX_BYTES', 10_000),
                      patch.object(g.ocr_review, 'git_environment', return_value={**os.environ, 'GIT_OPTIONAL_LOCKS': '0'}),
                      patch.object(g.ocr_review, 'invoke', side_effect=run)):
                    req = g.request_review(g.Store(self.states, self.session), 'code')['review_request']

                summary = req['ocr']
                expected_count = 32 if oversized else 33
                self.assertEqual(summary['status'], 'partial' if oversized else 'complete', summary)
                self.assertEqual((summary.get('eligible_count'), summary.get('covered_count')), (33, expected_count))
                raw = Path(summary['file']).read_bytes()
                self.assertLessEqual(len(raw), 10_000)
                self.assertEqual(hashlib.sha256(raw).hexdigest(), summary['sha256'])
                record = g.load(summary['file'])
                for key in ('request', 'plan', 'source', 'worktree', 'run'):
                    self.assertEqual(record[key], req[key])
                self.assertEqual((record['eligible_count'], record['covered_count']), (33, expected_count))
                self.assertEqual([cmd['argv'][6:] for cmd in record['commands'][1:]],
                                 [paths[:32]] if oversized else [paths[:32], paths[32:]])
                if oversized:
                    self.assertEqual(record['failed_batch'], 2)
                    self.assertIn('record size limit', record['reason'])

    def test_ocr_artifact_directory_collision_preserves_native_review(self):
        self.prepare()
        self.action('check')
        (self.states / 'ocr-review').write_text('not a directory')
        report = {'status': 'complete', 'commands': []}
        with patch.object(g.ocr_review, 'collect', return_value=report):
            result = g.cli(argparse.Namespace(action='review-request', state_dir=self.states,
                                              session=self.session, kind='code'))
            record = result['review_request']['ocr']
            self.assertEqual(record['status'], 'failed')
            self.assertNotIn('file', record)
            self.review('code')
        self.assertIn('VERIFIED', self.event('Stop')['systemMessage'])

    def test_ocr_discards_output_if_source_changes_during_collection(self):
        self.prepare()
        self.action('check')

        def change_source(root, exe, *, record_fits):
            # This read would time out if the collector held the state lock.
            with g.Store(self.states, self.session).locked():
                (self.wt / 'code.py').write_text('VALUE = 2\n')
            return {'status': 'complete', 'commands': []}

        with patch.object(g.ocr_review, 'collect', side_effect=change_source):
            result = g.cli(argparse.Namespace(action='review-request', state_dir=self.states,
                                              session=self.session, kind='code'))
        record = result['review_request']['ocr']
        self.assertEqual(record['status'], 'stale')
        self.assertNotIn('file', record)

    def test_code_review_requested_during_check_cannot_supply_pass_after_completion(self):
        self.prepare()
        run = subprocess.run
        request = None
        child = {'agent_id': 'early-reviewer', 'turn_id': 'early-review-turn'}

        def dispatch_before_checks_complete(argv, **kwargs):
            nonlocal request
            if argv[0] == sys.executable:
                self.assertEqual(self.state()['test']['status'], 'running')
                g.cli(argparse.Namespace(action='review-request', session=self.session,
                                          state_dir=self.states, kind='code'))
                request = self.state()['review_request']
                call = {'tool_name': 'spawn_agent', 'tool_use_id': request['request'],
                        'tool_input': {'task_name': request['task_name'], 'fork_turns': 'none'}}
                self.event('PreToolUse', **call)
                self.event('SubagentStart', **child)
                self.event('PostToolUse', tool_response={'agent_id': child['agent_id']}, **call)
            return run(argv, **kwargs)

        with patch.object(g.subprocess, 'run', side_effect=dispatch_before_checks_complete):
            self.action('check')
        self.assertEqual(self.state()['test']['run'], request['run'])
        value = {'request': request['request'], 'kind': 'code', 'subject': request['source'],
                 'verdict': 'PASS', 'findings': [], 'closed': []}
        result = self.event('SubagentStop', last_assistant_message=g.REVIEW_PREFIX + json.dumps(value), **child)
        self.assertIn('check evidence at review request', result.get('systemMessage', ''))
        self.assertIn('independent code review', self.blocked_stop())
        self.review('code')
        self.assertIn('VERIFIED', self.event('Stop')['systemMessage'])

    def test_native_review_event_orders(self):
        self.prepare()
        self.action('check')
        for ordering in ('post-first', 'stop-first'):
            self.review('code', ordering=ordering, native_task_path=True)
            self.assertIn('VERIFIED', self.event('Stop')['systemMessage'])

    def test_unrelated_start_failed_post_and_nonce_replay_are_denied(self):
        self.prepare()
        g.cli(argparse.Namespace(action='review-request', session=self.session, state_dir=self.states, kind='plan'))
        req = self.state()['review_request']
        call = {'tool_name': 'spawn_agent', 'tool_use_id': 'requested',
                'tool_input': {'task_name': req['task_name'], 'fork_turns': 'none'}}
        self.event('PreToolUse', **call)
        self.event('SubagentStart', agent_id='unrelated')
        self.event('PostToolUse', tool_response={'error': 'failed'}, **call)
        self.event('PreToolUse', **call)
        self.event('PostToolUse', tool_response={'agent_id': 'unrelated'}, **call)
        value = {'request': req['request'], 'kind': 'plan', 'subject': req['plan'],
                 'verdict': 'BLOCKED', 'findings': ['UNRELATED'], 'closed': []}
        self.event('SubagentStop', agent_id='unrelated', last_assistant_message=g.REVIEW_PREFIX + json.dumps(value))
        self.assertNotIn('unrelated', self.state()['agents'])
        self.assertEqual(g.open_findings(self.state()['reviews'], 'plan'), set())

    def test_native_task_name_without_verified_transcript_cannot_verify_review(self):
        self.prepare()
        g.cli(argparse.Namespace(action='review-request', session=self.session, state_dir=self.states, kind='plan'))
        req = self.state()['review_request']
        call = {'tool_name': 'collaborationspawn_agent', 'tool_use_id': 'requested',
                'tool_input': {'task_name': req['task_name'], 'fork_turns': 'none'}}
        self.event('PreToolUse', **call)
        self.event('PostToolUse', tool_response=json.dumps({'task_name': '/root/' + req['task_name']}), **call)
        child = {'agent_id': 'actual-native-uuid', 'turn_id': 'child-turn'}
        self.event('SubagentStart', **child)
        value = {'request': req['request'], 'kind': 'plan', 'subject': req['plan'],
                 'verdict': 'BLOCKED', 'findings': ['UNBOUND'], 'closed': []}
        self.event('SubagentStop', last_assistant_message=g.REVIEW_PREFIX + json.dumps(value), **child)
        self.assertNotIn(child['agent_id'], self.state()['agents'])
        self.assertEqual(g.open_findings(self.state()['reviews'], 'plan'), set())
        self.assertIn('lacks the actual agent ID', ';'.join(g.pending(self.state())))
        self.assertIn('lacks the actual agent ID', self.stop_without_recovery())
        self.review('plan', 'BLOCKED', ['FOREIGN-TRANSCRIPT'], native_task_path='untrusted')
        self.assertEqual(g.open_findings(self.state()['reviews'], 'plan'), set())

    def test_repair_retest_rereview_closes_historical_finding(self):
        self.prepare(); self.action('check'); self.review('code', 'BLOCKED', ['F-1'])
        self.assertIn('F-1', ';'.join(self.action('status')['missing']))
        (self.wt / 'code.py').write_text('VALUE = 2\n')
        self.assertIn('run approved checks', ';'.join(self.action('status')['missing']))
        self.action('check'); self.review('code', closed=['F-1'], agent='rereviewer')
        self.assertIn('VERIFIED', self.event('Stop')['systemMessage'])

    def test_new_pass_does_not_silently_erase_open_findings(self):
        self.prepare(); self.action('check'); self.review('code', 'BLOCKED', ['F-1']); self.review('code', agent='other')
        self.assertIn('F-1', ';'.join(self.action('status')['missing']))

    def test_revised_plan_preserves_open_findings_in_the_same_task(self):
        self.prepare()
        self.action('check')
        self.review('code', 'BLOCKED', ['CODE-OLD'])
        self.review('plan', 'BLOCKED', ['PLAN-OLD'])

        previous_hash = self.state()['plan']['hash']
        (self.wt / '.quality/plan.md').write_text('Revised requirements for the same task')
        self.action('plan')
        current_hash = self.state()['plan']['hash']
        self.assertNotEqual(current_hash, previous_hash)
        self.event('UserPromptSubmit', prompt='approve plan ' + current_hash)
        self.review('plan')
        with self.assertRaisesRegex(ValueError, 'PLAN-OLD'):
            self.action('check')

        self.review('plan', closed=['PLAN-OLD'])
        self.assertEqual(self.action('check')['test']['exit_code'], 0)
        self.review('code')
        self.assertIn('CODE-OLD', self.blocked_stop())
        self.review('code', closed=['CODE-OLD'])
        self.assertIn('VERIFIED', self.event('Stop')['systemMessage'])

    def test_explicit_new_task_archives_full_history_and_ignores_late_review(self):
        self.prepare()
        self.action('check')
        self.review('code', 'BLOCKED', ['CODE-OLD'])
        self.review('plan', 'BLOCKED', ['PLAN-OLD'])
        store = g.Store(self.states, self.session)
        with store.locked() as state:
            old_review = state['reviews'][-1]
            # Fill the remaining quota without running 97 redundant review dispatches.
            state['reviews'].extend(dict(old_review, request=f'{n:032x}') for n in range(97))
        previous = self.state()
        self.assertEqual(len(previous['reviews']), 100)

        late_receipt = {}
        event = self.event

        def hold_receipt(name, **kwargs):
            if name == 'SubagentStop':
                late_receipt.update(kwargs)
                return {}
            return event(name, **kwargs)

        with patch.object(self, 'event', side_effect=hold_receipt):
            self.review('plan', 'BLOCKED', ['LATE-PLAN'], agent='old-reviewer')
        self.assertIn('old-reviewer', self.state()['agents'])

        self.event('UserPromptSubmit', prompt='新任务：核对历史回放', turn_id='new-task-turn')
        pending = self.action('status')
        self.assertIsNone(pending['plan_hash'])
        self.assertIsNone(pending['test'])
        self.assertNotIn('OLD', ';'.join(pending['missing']))
        archive, = (self.states / 'review-archive').glob(store.key + '-*.json')
        self.assertEqual(json.loads(archive.read_text())['reviews'], previous['reviews'])

        self.grill(self.grill_read())
        self.action('plan')
        current_hash = self.state()['plan']['hash']
        self.assertNotEqual(current_hash, previous['plan']['hash'])
        self.assertIn('direct user approval', ';'.join(self.action('status')['missing']))
        self.event('UserPromptSubmit', prompt='approve plan ' + current_hash)
        self.event('SubagentStop', **late_receipt)
        self.assertEqual(self.review('plan'), {})
        self.assertEqual(self.action('check')['test']['exit_code'], 0)
        self.assertEqual(self.review('code'), {})
        self.assertIn('VERIFIED', self.event('Stop')['systemMessage'])

    def test_mentioning_new_task_does_not_reset_active_findings(self):
        self.prepare()
        self.action('check')
        self.review('code', 'BLOCKED', ['CODE-OLD'])
        self.event('UserPromptSubmit', prompt='Fix the review issue without starting a new task: keep this plan')
        pending = self.action('status')
        self.assertIsNotNone(pending['plan_hash'])
        self.assertIn('CODE-OLD', ';'.join(pending['missing']))

    def test_failed_task_archive_preserves_active_reviews(self):
        self.prepare()
        self.review('plan', 'BLOCKED', ['PLAN-OLD'])
        previous = self.state()
        archive = self.states / 'review-archive'
        archive.write_text('A file prevents creating the archive directory')

        with self.assertRaises(OSError):
            self.event('UserPromptSubmit', prompt='New task: implement the follow-up')
        self.assertEqual(self.state(), previous)
        archive.unlink()
        self.event('UserPromptSubmit', prompt='New task: implement the follow-up')
        self.assertIsNone(self.action('status')['plan_hash'])

    def test_blocked_rereview_records_partial_closure_and_stays_blocked(self):
        self.prepare()
        self.action('check')
        self.assertIn('obtain independent code review', ';'.join(self.action('status')['missing']))
        self.review('code', 'BLOCKED', ['FIXED', 'STILL-OPEN'])
        self.assertIn('review on current source is BLOCKED', ';'.join(self.action('status')['missing']))

        (self.wt / 'code.py').write_text('VALUE = 2\n')
        self.action('check')
        self.assertIn('obtain independent code review', ';'.join(self.action('status')['missing']))
        self.assertEqual(self.review('code', 'BLOCKED', ['STILL-OPEN'], closed=['FIXED']), {})
        current = self.state()
        self.assertEqual(g.open_findings(current['reviews'], 'code'), {'STILL-OPEN'})
        self.assertEqual(current['reviews'][-1]['check_logs'], g.digest(current['test']['logs']))
        reason = self.blocked_stop()
        self.assertIn('review on current source is BLOCKED', reason)
        self.assertIn('STILL-OPEN', reason)
        self.assertNotIn('FIXED', reason)

        (self.wt / 'code.py').write_text('VALUE = 3\n')
        self.action('check')
        self.review('code', closed=['STILL-OPEN'])
        self.assertIn('VERIFIED', self.event('Stop')['systemMessage'])

    def test_blocked_rereview_rejects_closure_without_successful_checks(self):
        self.prepare()
        self.set_checks([sys.executable, '-c', 'raise SystemExit(1)'])
        self.action('check')
        self.assertEqual(self.review('code', 'BLOCKED', ['OPEN']), {})
        previous = self.state()['reviews']
        result = self.review('code', 'BLOCKED', ['NEW'], closed=['OPEN'])
        self.assertIn('requires current successful checks', result['systemMessage'])
        self.assertEqual(self.state()['reviews'], previous)

    def test_blocked_rereview_rejects_closure_after_check_run_changes(self):
        self.prepare()
        self.action('check')
        self.review('code', 'BLOCKED', ['OPEN'])
        previous = self.state()
        event = self.event

        def rerun_before_receipt(name, **kwargs):
            if name == 'SubagentStop':
                self.action('check')
            return event(name, **kwargs)

        with patch.object(self, 'event', side_effect=rerun_before_receipt):
            result = self.review('code', 'BLOCKED', ['NEW'], closed=['OPEN'])
        self.assertIn('check run visible at dispatch', result['systemMessage'])
        current = self.state()
        self.assertNotEqual(current['test']['run'], previous['test']['run'])
        self.assertEqual(current['reviews'], previous['reviews'])

    def test_blocked_rereview_rejects_invalid_closures(self):
        self.prepare()
        self.action('check')
        self.review('code', 'BLOCKED', ['OPEN'])
        self.review('plan', 'BLOCKED', ['PLAN-OPEN'])
        previous = self.state()['reviews']
        for kind, findings, closed, diagnostic in (
            ('code', ['NEW'], ['UNKNOWN'], 'Closure must bind'),
            ('code', ['OPEN'], ['OPEN'], 'both open and closed'),
            ('code', [], ['OPEN'], 'requires open findings'),
            ('plan', ['PLAN-NEW'], ['PLAN-OPEN'], 'cannot close findings'),
        ):
            with self.subTest(kind=kind, findings=findings, closed=closed):
                result = self.review(kind, 'BLOCKED', findings, closed=closed)
                self.assertIn(diagnostic, result['systemMessage'])
                self.assertEqual(self.state()['reviews'], previous)

    def test_blocked_rereview_cannot_close_finding_reopened_after_dispatch(self):
        self.prepare()
        self.action('check')
        self.review('code', 'BLOCKED', ['OPEN'])
        previous = self.state()['reviews']
        event = self.event

        def reopen_before_receipt(name, **kwargs):
            if name == 'SubagentStop' and kwargs['agent_id'] == 'closer':
                self.assertEqual(self.review('code', 'BLOCKED', ['OPEN'], agent='reopener'), {})
            return event(name, **kwargs)

        with patch.object(self, 'event', side_effect=reopen_before_receipt):
            result = self.review('code', 'BLOCKED', ['NEW'], closed=['OPEN'], agent='closer')
        self.assertIn('Closure must bind', result['systemMessage'])
        current = self.state()['reviews']
        self.assertEqual(len(current), len(previous) + 1)
        self.assertEqual(g.finding_openers(current, 'code'), {'OPEN': current[-1]['request']})

    def test_unrecognized_code_verdict_cannot_verify_or_close_findings(self):
        self.prepare()
        self.action('check')
        self.review('code', 'BLOCKED', ['OPEN'])
        self.review('code', closed=['OPEN'])
        self.assertEqual(self.action('status')['missing'], [])
        store = g.Store(self.states, self.session)
        with store.locked() as state:
            state['reviews'][-1]['verdict'] = 'UNRECOGNIZED'
        reason = self.blocked_stop()
        self.assertIn('obtain independent code review', reason)
        self.assertIn('close findings: OPEN', reason)

    def test_reopened_finding_survives_retest_and_worktree_rebind(self):
        self.prepare(); self.action('check'); self.review('code', 'BLOCKED', ['F-1'])
        self.review('code', closed=['F-1'])
        self.review('code', 'BLOCKED', ['F-1'])
        self.action('check')
        self.review('code')
        self.assertIn('F-1', ';'.join(self.action('status')['missing']))
        other = self.base / 'other'
        self.git(self.root, 'worktree', 'add', '--detach', str(other), 'HEAD')
        self.mark_native(other)
        g.cli(argparse.Namespace(action='bind', session=self.session, state_dir=self.states, root=other))
        self.assertIn('F-1', ';'.join(self.action('status')['missing']))

    def test_changed_source_or_plan_invalidates_old_evidence(self):
        self.prepare(); self.action('check'); self.review('code')
        (self.wt / 'code.py').write_text('VALUE = 3\n')
        self.assertIn('current source', ';'.join(self.action('status')['missing']))
        (self.wt / '.quality/checks.json').write_text('[]')
        self.assertIn('manifest changed', ';'.join(self.action('status')['missing']))

    def test_test_failure_and_tampered_log_block_acceptance(self):
        self.prepare()
        (self.wt / 'tests/test_value.py').write_text('import unittest\nclass Test(unittest.TestCase):\n def test_x(self): self.fail("deliberate")\n')
        self.action('check')
        self.assertNotEqual(self.state()['test']['exit_code'], 0)
        r = self.review('code'); self.assertIn('rejected', r['systemMessage'])
        (self.wt / 'tests/test_value.py').write_text('import unittest\nclass Test(unittest.TestCase):\n def test_x(self): pass\n')
        self.action('check'); self.review('code')
        Path(self.state()['test']['logs'][0]['file']).write_text('{}')
        self.assertIn('integrity', ';'.join(self.action('status')['missing']))

    def test_stop_identifies_absent_running_and_stale_evidence(self):
        self.prepare()
        self.assertIn('not run', self.blocked_stop())
        self.action('check')
        self.review('code')
        with g.Store(self.states, self.session).locked() as state:
            state['test']['status'] = 'running'
        self.assertIn('still running', self.blocked_stop())
        with g.Store(self.states, self.session).locked() as state:
            state['test']['status'] = 'complete'
        (self.wt / 'code.py').write_text('VALUE = 4\n')
        message = self.blocked_stop()
        self.assertIn('stale', message)
        self.assertNotIn('integrity', message)

    def test_real_timeout_reports_exit_124_and_preserves_output(self):
        self.prepare()
        command = [sys.executable, '-c', 'import time; print("check started", flush=True); time.sleep(30)']
        self.set_checks(command)
        run = subprocess.run

        def shorten_timeout(argv, **kwargs):
            if argv == command:
                kwargs['timeout'] = 1
            return run(argv, **kwargs)

        with patch.object(g.subprocess, 'run', side_effect=shorten_timeout):
            self.action('check')
        test = self.state()['test']
        self.assertEqual(test['exit_code'], 124)
        log = json.loads(Path(test['logs'][0]['file']).read_bytes())
        self.assertEqual(log['source'], test['source'])
        self.assertIn('check started', log['output'])
        message = self.blocked_stop()
        self.assertIn('timed out', message)
        self.assertIn('124', message)
        self.assertNotIn('integrity', message)
        self.assertIn('timed out', self.review('code').get('systemMessage', ''))
        self.assertIn('timed out', self.stop_without_recovery())

    def test_mixed_manifest_runs_each_approved_command_with_its_timeout(self):
        self.prepare()
        commands = [[sys.executable, '-c', f'print({number})'] for number in range(3)]
        self.set_checks({'argv': commands[0], 'timeout_seconds': 600}, commands[1],
                        {'argv': commands[2], 'timeout_seconds': 2147483})
        calls = []
        run = subprocess.run

        def observe_timeout(argv, **kwargs):
            if argv in commands:
                calls.append((argv, kwargs['timeout']))
            return run(argv, **kwargs)

        with patch.object(g.subprocess, 'run', side_effect=observe_timeout):
            result = self.action('check')
        self.assertEqual(calls, list(zip(commands, [600, 120, 2147483])))
        self.assertEqual(result['test']['exit_code'], 0)
        logs = [g.load(entry['file']) for entry in result['test']['logs']]
        self.assertEqual([log['argv'] for log in logs], commands)
        self.assertEqual([log['output'] for log in logs], ['0\n', '1\n', '2\n'])
        self.assertTrue(all(log['timed_out'] is False for log in logs))
        self.review('code')
        self.assertIn('VERIFIED', self.event('Stop')['systemMessage'])

    def test_configured_timeout_preserves_partial_log_and_stops_later_checks(self):
        self.prepare()
        command = [sys.executable, '-c', 'import time; print("check started", flush=True); time.sleep(5)']
        later = [sys.executable, '-c', 'from pathlib import Path; Path("later-ran").touch()']
        self.set_checks({'argv': command, 'timeout_seconds': 1}, later)
        result = self.action('check')
        test = result['test']
        self.assertEqual(test['exit_code'], 124)
        self.assertEqual(len(test['logs']), 1)
        self.assertFalse((self.wt / 'later-ran').exists())
        log = g.load(test['logs'][0]['file'])
        self.assertIs(log['timed_out'], True)
        self.assertEqual(log['argv'], command)
        self.assertIn('check started', log['output'])
        self.assertIn('check 1 timed out (exit code 124)', self.blocked_stop())

    def test_invalid_timeouts_are_rejected_when_recording_the_plan(self):
        self.prepare()
        old_plan = self.state()['plan']
        checks_file = Path(old_plan['checks_file'])
        argv = [sys.executable, '-V']
        invalid_entries = [
            *({'argv': argv, 'timeout_seconds': value}
              for value in (0, -1, 1.5, 120.0, '600', True, False, None, 2147484)),
            {'argv': argv},
            {'timeout_seconds': 600},
            {'argv': argv, 'timeout_seconds': 600, 'extra': 1},
            {'argv': [], 'timeout_seconds': 600},
        ]
        for invalid in invalid_entries:
            with self.subTest(entry=invalid):
                checks_file.write_text(json.dumps([argv, invalid]))
                with self.assertRaisesRegex(ValueError, r'check 2\b'):
                    self.action('plan')
                self.assertEqual(self.state()['plan'], old_plan)

    def test_timeout_only_edit_invalidates_approval_and_review_evidence(self):
        self.prepare()
        command = [sys.executable, '-V']
        self.set_checks({'argv': command, 'timeout_seconds': 120})
        source = self.action('check')['source']
        self.review('code')
        self.assertIn('VERIFIED', self.event('Stop')['systemMessage'])
        old_plan = self.state()['plan']
        checks_file = Path(old_plan['checks_file'])
        checks_file.write_text(json.dumps([{'argv': command, 'timeout_seconds': 600}]))
        status = self.action('status')
        self.assertEqual(status['source'], source)
        self.assertTrue(any('manifest changed' in reason for reason in status['missing']))
        with self.assertRaisesRegex(ValueError, 'manifest changed'):
            self.action('check')

        new_hash = self.action('plan')['plan_hash']
        self.assertNotEqual(new_hash, old_plan['hash'])
        self.event('UserPromptSubmit', prompt='approve plan ' + old_plan['hash'])
        with self.assertRaisesRegex(ValueError, 'direct user approval'):
            self.action('check')
        self.event('UserPromptSubmit', prompt='approve plan ' + new_hash)
        with self.assertRaisesRegex(ValueError, 'independent plan review'):
            self.action('check')
        self.review('plan')
        result = self.action('check')
        self.assertEqual(result['test']['exit_code'], 0)
        self.assertIn('obtain independent code review on current source', result['missing'])
        self.review('code')
        self.assertIn('VERIFIED', self.event('Stop')['systemMessage'])

    def test_timeout_only_change_during_execution_cannot_pass(self):
        self.prepare()
        command = [sys.executable, '-V']
        self.set_checks({'argv': command, 'timeout_seconds': 120})
        checks_file = Path(self.state()['plan']['checks_file'])
        run = subprocess.run

        def edit_timeout_during_check(argv, **kwargs):
            result = run(argv, **kwargs)
            if argv == command:
                checks_file.write_text(json.dumps([{'argv': command, 'timeout_seconds': 600}]))
            return result

        with patch.object(g.subprocess, 'run', side_effect=edit_timeout_during_check):
            with self.assertRaisesRegex(ValueError, 'Plan or source changed'):
                self.action('check')
        self.assertEqual(self.state()['test']['status'], 'error')
        self.assertIn('manifest changed', self.stop_without_recovery())

    def test_legacy_check_manifest_with_grill_digest_and_valid_evidence(self):
        self.prepare()
        plan = self.state()['plan']
        plan_body = Path(plan['file']).read_text()
        checks = json.loads(Path(plan['checks_file']).read_text())
        old_format_bytes = json.dumps({'checks': checks, 'text': plan_body, 'grill': plan['grill']},
                                      sort_keys=True, ensure_ascii=False).encode('utf-8')
        self.assertEqual(plan['hash'], hashlib.sha256(old_format_bytes).hexdigest())

        result = self.action('check')
        self.assertEqual(result['test']['exit_code'], 0)
        self.review('code')
        self.assertIn('VERIFIED', self.event('Stop')['systemMessage'])

        # Re-create a receipt written before the versioned run fields existed.
        with g.Store(self.states, self.session).locked() as state:
            test = state['test']
            test.pop('log_version')
            test.pop('command_count')
            descriptor = test['logs'][0]
            path = Path(descriptor['file'])
            log = json.loads(path.read_bytes())
            for field in ('run', 'index', 'timed_out'):
                log.pop(field)
            raw = json.dumps(log).encode('utf-8')
            path.write_bytes(raw)
            descriptor['hash'] = hashlib.sha256(raw).hexdigest()
        self.assertIn('obtain independent code review on current source', self.action('status')['missing'])
        self.review('code')
        self.assertIn('VERIFIED', self.event('Stop')['systemMessage'])

    def test_nonzero_exit_and_legacy_124_have_accurate_status(self):
        self.prepare()
        for code in (7, 124):
            with self.subTest(code=code):
                self.set_checks([sys.executable, '-c', f'raise SystemExit({code})'])
                self.action('check')
                message = self.blocked_stop()
                self.assertIn(f'failed (exit code {code})', message)
                self.assertNotIn('timed out', message)
                self.assertNotIn('integrity', message)
        with g.Store(self.states, self.session).locked() as state:
            test = state['test']
            test.pop('log_version', None)
            test.pop('command_count', None)
            descriptor = test['logs'][0]
            path = Path(descriptor['file'])
            old_log = json.loads(path.read_bytes())
            for field in ('run', 'index', 'timed_out'):
                old_log.pop(field, None)
            path.write_text(json.dumps(old_log))
            descriptor['hash'] = hashlib.sha256(path.read_bytes()).hexdigest()
        message = self.blocked_stop()
        self.assertIn('exit code 124', message)
        self.assertIn('timeout unconfirmed', message)
        self.assertNotIn('integrity', message)

    def test_recovery_environment_and_untyped_finding(self):
        self.prepare()
        output = 'Error response from daemon: network private-name not found'
        failure = [sys.executable, '-c', f'print({output!r}); raise SystemExit(1)']
        ok = [sys.executable, '-c', 'pass']
        self.set_checks(*([ok] * 8 + [failure, ok]))
        self.action('check')
        self.review('code', 'BLOCKED', ['W33-CANCEL-JOIN'])
        state = self.state()
        old = ['check 9 failed (exit code 1); run approved checks on current source using guard check',
               'latest independent code review on current source is BLOCKED; a passing review is required',
               'repair, retest and independently close findings: W33-CANCEL-JOIN']
        key = g.digest([state['approved'], state['worktree'], state['test']['source'], old])
        status = '; '.join(self.action('status')['missing'])
        for message in (status, self.blocked_stop(), self.stop_without_recovery()):
            self.assertIn('check 9 failed (exit code 1)', message)
            self.assertIn('Environment blocker', message)
            self.assertIn('Docker network', message)
            self.assertIn('Insufficient evidence', message)
            self.assertIn('Unclassified findings [W33-CANCEL-JOIN]: inspect the independent review', message)
            self.assertNotIn('private-name', message)
            self.assertNotIn('repair', message)
        self.assertEqual(self.state()['recovery_attempted'], [key])
        (self.wt / 'code.py').write_text('VALUE = 3\n')
        self.assertNotIn('Docker network', str(self.action('status')['missing']))
        Path(state['test']['logs'][-1]['file']).write_text('{}')
        damaged = str(self.action('status')['missing'])
        self.assertIn('integrity failure', damaged)
        self.assertNotIn('Docker network', damaged)

    def test_recovery_mixed_finding_types_and_closure(self):
        self.prepare()
        self.action('check')
        types = {'A': 'code', 'B': 'environment', 'C': 'evidence'}
        self.assertEqual(self.review('code', 'BLOCKED', list(types), finding_types=types), {})
        message = self.blocked_stop()
        for label in ('Code defect [A]', 'Environment blocker [B]', 'Insufficient evidence [C]'):
            self.assertIn(label, message)
        self.review('code', 'BLOCKED', ['A'], closed=['B'], finding_types={'A': 'evidence'})
        message = self.blocked_stop()
        self.assertIn('Insufficient evidence [A, C]', message)
        self.assertNotIn('Environment blocker', message)
        self.assertNotIn('Code defect', message)
        self.review('code')
        self.assertIn('Insufficient evidence [A, C]', self.blocked_stop())
        self.review('code', closed=['A', 'C'])
        self.assertIn('VERIFIED', self.event('Stop')['systemMessage'])

    def test_recovery_rejects_invalid_finding_types(self):
        self.prepare()
        self.action('check')
        before = self.state()['reviews']
        for kind, verdict, fields in [('code', 'PASS', {}), ('plan', 'BLOCKED', {'A': 'code'}),
                                      ('code', 'BLOCKED', ['A']), ('code', 'BLOCKED', {'A': 'other'}),
                                      ('code', 'BLOCKED', {'B': 'code'})]:
            with self.subTest(fields=fields):
                result = self.review(kind, verdict, ['A'] if verdict == 'BLOCKED' else [], finding_types=fields)
                self.assertIn('rejected', str(result))
                self.assertEqual(self.state()['reviews'], before)

    def test_recovery_damaged_classification_preserves_block(self):
        self.prepare()
        self.action('check')
        self.review('code', 'BLOCKED', ['A'])
        for damaged in (None, [], {'A': []}, {'A': 'unexpected'}):
            with self.subTest(damaged=damaged):
                with g.Store(self.states, self.session).locked() as state:
                    state['reviews'][-1]['finding_types'] = damaged
                self.assertIn('Unclassified findings [A]', str(self.action('status')['missing']))
                self.assertIn('Unclassified findings [A]', self.blocked_stop())

    def test_same_failure_after_retry_does_not_rearm_automatic_recovery(self):
        self.prepare()
        self.set_checks([sys.executable, '-c', 'raise SystemExit(7)'])
        self.action('check')
        first_run = self.state()['test']['run']
        self.assertEqual(self.event('Stop')['decision'], 'block')
        self.action('check')
        self.assertNotEqual(self.state()['test']['run'], first_run)
        message = self.stop_without_recovery()
        self.assertIn('failed (exit code 7)', message)
        self.assertNotIn('Code defect', message)
        self.assertNotIn('Environment blocker', message)
        self.assertEqual(self.state()['attempts'], 1)

    def test_incomplete_damaged_and_cross_run_logs_block_review_and_stop(self):
        self.prepare()
        self.set_checks([sys.executable, '-c', 'print("first")'],
                        [sys.executable, '-c', 'print("second")'])
        self.action('check')
        prior = self.state()['test']['logs'][0]
        prior_bytes = Path(prior['file']).read_bytes()
        for fault in ('missing file', 'modified bytes', 'missing entry', 'prior descriptor',
                      'prior contents at expected path', 'missing format fields', 'recursive JSON'):
            with self.subTest(fault=fault):
                self.action('check')
                self.review('code')
                self.assertIn('VERIFIED', self.event('Stop')['systemMessage'])
                with g.Store(self.states, self.session).locked() as state:
                    logs = state['test']['logs']
                    path = Path(logs[0]['file'])
                    if fault == 'missing file':
                        path.unlink()
                    elif fault == 'modified bytes':
                        path.write_text('{}')
                    elif fault == 'missing entry':
                        logs.pop()
                    elif fault == 'prior descriptor':
                        logs[0] = prior
                    elif fault == 'prior contents at expected path':
                        path.write_bytes(prior_bytes)
                        logs[0]['hash'] = prior['hash']
                    elif fault == 'missing format fields':
                        payload = json.loads(path.read_bytes())
                        payload.pop('run', None)
                        raw = json.dumps(payload).encode()
                        path.write_bytes(raw)
                        logs[0]['hash'] = hashlib.sha256(raw).hexdigest()
                    else:
                        path.write_bytes(OVERNESTED_JSON)
                        logs[0]['hash'] = hashlib.sha256(OVERNESTED_JSON).hexdigest()
                self.assertIn('integrity', self.blocked_stop())
                self.assertIn('integrity', self.review('code').get('systemMessage', ''))
        self.action('check')
        self.assertIn('independent code review', self.blocked_stop())
        self.review('code')
        self.assertIn('VERIFIED', self.event('Stop')['systemMessage'])

    def test_missing_log_entry_is_detected_with_stale_manifest(self):
        self.prepare()
        self.set_checks([sys.executable, '-c', 'pass'], [sys.executable, '-c', 'pass'])
        self.action('check')
        (self.wt / '.quality/checks.json').write_text('[]')
        with g.Store(self.states, self.session).locked() as state:
            state['test']['logs'].pop()
        message = self.stop_without_recovery()
        self.assertIn('stale', message)
        self.assertIn('integrity', message)

    def test_nonregular_log_reports_integrity_without_waiting_for_io(self):
        self.prepare()
        self.action('check')
        self.review('code')
        path = Path(self.state()['test']['logs'][0]['file'])
        path.unlink()
        os.mkfifo(path)
        response = self.stop_via_cli()
        self.assertIn('integrity', response.get('reason', response.get('systemMessage', '')))

    def test_nonregular_approval_artifact_fails_closed_without_waiting_for_io(self):
        self.prepare()
        self.action('check')
        self.review('code')
        self.assertIn('VERIFIED', self.event('Stop')['systemMessage'])
        for name in ('plan.md', 'checks.json'):
            with self.subTest(name=name):
                path = self.wt / '.quality' / name
                original = path.read_bytes()
                path.unlink()
                os.mkfifo(path)
                try:
                    response = self.stop_via_cli()
                    self.assertNotIn('decision', response)
                    message = response['systemMessage']
                    self.assertIn('BLOCKED', message)
                    self.assertIn('manifest changed', message)
                finally:
                    path.unlink()
                    path.write_bytes(original)

    def test_code_review_pass_requires_same_log_evidence_at_stop(self):
        self.prepare()
        self.action('check')
        self.review('code')
        with g.Store(self.states, self.session).locked() as state:
            record = state['test']['logs'][0]
            path = Path(record['file'])
            payload = json.loads(path.read_bytes())
            payload['output'] += '\nDifferent check output\n'
            raw = json.dumps(payload).encode()
            path.write_bytes(raw)
            record['hash'] = hashlib.sha256(raw).hexdigest()
        self.assertIn('independent code review', self.blocked_stop())

    def test_check_spawn_error_reports_missing_registered_partial_log(self):
        self.prepare()
        missing_command = [str(self.wt / '.quality/absent-check-command')]
        self.set_checks([sys.executable, '-c', 'print("first check")'], missing_command)
        with self.assertRaises(FileNotFoundError):
            self.action('check')
        test = self.state()['test']
        self.assertEqual(len(test['logs']), 1)
        message = self.blocked_stop()
        self.assertIn('did not complete', message)
        self.assertNotIn('integrity', message)
        Path(test['logs'][0]['file']).unlink()
        message = self.blocked_stop()
        self.assertIn('did not complete', message)
        self.assertIn('integrity', message)

    def test_pause_survives_resume_no_automatic_recovery(self):
        self.prepare(); self.event('Interrupt'); self.event('SessionStart', source='resume')
        self.assertEqual(self.event('Stop'), {})
        self.assertTrue(self.state()['paused'])
        self.event('UserPromptSubmit', prompt='Explain why checks need review')
        self.assertTrue(self.state()['paused'])
        self.event('UserPromptSubmit', prompt='resume task')
        self.assertFalse(self.state()['paused'])

    def test_read_only_retrospective_does_not_activate_development(self):
        self.session = 'fresh-retrospective-session'
        self.event('SessionStart', source='startup')
        self.event('UserPromptSubmit', prompt='只读复盘上次工作树切换修复失败的经过')
        self.assertFalse(self.state()['active'])
        self.assertEqual(self.event('Stop'), {})

        self.event('UserPromptSubmit', prompt='修复工作树切换的问题')
        self.assertTrue(self.state()['active'])
        self.assertEqual(self.state()['phase'], 'planning')

    def test_hook_guidance_names_configured_state_dir(self):
        result = self.event('SessionStart', source='resume')
        text = result['hookSpecificOutput']['additionalContext']
        self.assertIn('--state-dir ' + str(self.states), text)
        self.assertIn('--session ' + self.session, text)
        self.assertIn(str(Path(g.__file__).resolve().parents[1] / 'skills/codex-workflow/SKILL.md'), text)

    def test_failed_check_rerun_discards_old_pass(self):
        self.prepare(); self.action('check'); self.review('code')
        real_run = g.subprocess.run
        def failed_run(argv, *args, **kwargs):
            if argv[0] != sys.executable: return real_run(argv, *args, **kwargs)
            raise OSError('fixture spawn failure')
        with patch.object(g.subprocess, 'run', side_effect=failed_run):
            with self.assertRaisesRegex(OSError, 'spawn failure'): self.action('check')
        self.assertNotEqual(self.state()['test']['exit_code'], 0)
        message = ';'.join(self.action('status')['missing'])
        self.assertIn('run approved checks', message)
        self.assertIn('check execution did not complete', message)
        self.assertNotIn('integrity', message)

    def test_check_releases_lock_and_interrupt_cannot_publish_pass(self):
        self.prepare(); self.action('check'); self.review('code')
        real_run = g.subprocess.run
        def interrupted_run(argv, *args, **kwargs):
            if argv[0] == sys.executable:
                self.assertEqual(self.state()['test']['status'], 'running')
                self.assertIsNone(self.state()['test']['exit_code'])
                self.event('Interrupt')
            return real_run(argv, *args, **kwargs)
        with patch.object(g.subprocess, 'run', side_effect=interrupted_run):
            with self.assertRaisesRegex(ValueError, 'paused or superseded'): self.action('check')
        self.assertTrue(self.state()['paused'])
        self.assertNotEqual(self.state()['test']['exit_code'], 0)

    def test_foreground_check_interrupt_clears_running_state_without_hook(self):
        self.prepare()
        run = subprocess.run

        def interrupt_check(argv, **kwargs):
            if argv[0] == sys.executable:
                raise KeyboardInterrupt
            return run(argv, **kwargs)

        with patch.object(g.subprocess, 'run', side_effect=interrupt_check):
            with self.assertRaises(KeyboardInterrupt):
                self.action('check')
        self.assertFalse(self.state().get('paused', False))
        self.assertEqual(self.state()['test']['status'], 'error')
        self.assertIn('did not complete', self.blocked_stop())
        self.action('check')
        self.review('code')
        self.assertIn('VERIFIED', self.event('Stop')['systemMessage'])

    def test_interrupt_after_publishing_running_state_cleans_up_batch(self):
        self.prepare()
        store = g.Store(self.states, self.session)
        atomic = g.atomic
        interrupted = False

        def persist_then_interrupt(path, value):
            nonlocal interrupted
            result = atomic(path, value)
            if not interrupted and path == store.path and value.get('test', {}).get('status') == 'running':
                interrupted = True
                self.assertEqual(self.state()['test']['status'], 'running')
                raise KeyboardInterrupt
            return result

        with patch.object(g, 'atomic', side_effect=persist_then_interrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.action('check')
        stopped = self.state()['test']
        self.assertEqual(stopped['status'], 'error')
        self.assertIn('did not complete', self.blocked_stop())
        self.action('check')
        self.assertNotEqual(self.state()['test']['run'], stopped['run'])
        self.review('code')
        self.assertIn('VERIFIED', self.event('Stop')['systemMessage'])

    def test_interrupt_during_state_temp_creation_cleans_up_published_batch(self):
        self.prepare()
        store = g.Store(self.states, self.session)
        open_file = os.open
        interrupted = False
        temp_prefix = '.' + store.path.name + '.'

        def create_then_interrupt(path, flags, *args, **kwargs):
            nonlocal interrupted
            fd = open_file(path, flags, *args, **kwargs)
            if (not interrupted and Path(path).name.startswith(temp_prefix)
                    and self.state().get('test', {}).get('status') == 'running'):
                interrupted = True
                os.close(fd)
                raise KeyboardInterrupt
            return fd

        with patch.object(g.os, 'open', side_effect=create_then_interrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.action('check')
        self.assertTrue(interrupted)
        self.assertEqual(self.state()['test']['status'], 'error')
        self.assertFalse(list(self.states.glob(temp_prefix + '*')))

    def test_interrupt_cleanup_waits_for_concurrent_state_reader(self):
        self.prepare()
        store = g.Store(self.states, self.session)
        held = threading.Event()
        release = threading.Event()

        def hold_state_lock():
            with store.locked():
                held.set()
                release.wait(10)

        holder = threading.Thread(target=hold_state_lock)
        release_timer = threading.Timer(3.5, release.set)
        run = subprocess.run

        def interrupt_while_locked(argv, **kwargs):
            if argv[0] == sys.executable:
                holder.start()
                self.assertTrue(held.wait(5))
                release_timer.start()
                raise KeyboardInterrupt
            return run(argv, **kwargs)

        try:
            with patch.object(g.subprocess, 'run', side_effect=interrupt_while_locked):
                with self.assertRaises(KeyboardInterrupt):
                    self.action('check')
        finally:
            release.set()
            release_timer.cancel()
            if holder.ident is not None:
                holder.join(10)
            if release_timer.ident is not None:
                release_timer.join(10)
        self.assertEqual(self.state()['test']['status'], 'error')
        self.assertIn('did not complete', self.blocked_stop())

    def test_pause_then_resume_before_child_exits_invalidates_running_batch(self):
        self.prepare()
        script = ('from pathlib import Path; import sys, time\n'
                  'print("ready", flush=True)\n'
                  'for _ in range(500):\n'
                  ' if Path(".quality/release-child").exists(): sys.exit(0)\n'
                  ' time.sleep(0.01)\n'
                  'sys.exit(1)\n')
        command = [sys.executable, '-c', script]
        self.set_checks(command)
        run = subprocess.run

        def pause_while_running(argv, **kwargs):
            if argv != command:
                return run(argv, **kwargs)
            with subprocess.Popen(argv, cwd=kwargs['cwd'], stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT) as child:
                try:
                    self.assertEqual(child.stdout.readline(), b'ready\n')
                    self.event('Interrupt')
                    self.event('UserPromptSubmit', prompt='resume task')
                    self.assertIsNone(child.poll())
                finally:
                    (self.wt / '.quality/release-child').touch()
                output, _ = child.communicate(timeout=5)
                self.assertEqual(child.returncode, 0)
            return subprocess.CompletedProcess(argv, child.returncode, output)

        with patch.object(g.subprocess, 'run', side_effect=pause_while_running):
            with self.assertRaisesRegex(ValueError, 'paused or superseded'):
                self.action('check')
        self.assertFalse(self.state()['paused'])
        self.assertNotEqual(self.state()['test']['exit_code'], 0)
        self.action('check')
        self.review('code')
        self.assertIn('VERIFIED', self.event('Stop')['systemMessage'])

    def test_check_manifest_changed_after_prerequisites_does_not_execute(self):
        self.prepare(); self.action('check'); self.review('code')
        real_load = g.load
        checks_file = self.wt / '.quality/checks.json'
        def changed_manifest(path):
            if Path(path) == checks_file and real_load(g.Store(self.states, self.session).path)['test']['status'] == 'running':
                return [['must-not-execute']]
            return real_load(path)
        with patch.object(g, 'load', side_effect=changed_manifest):
            with self.assertRaisesRegex(ValueError, 'manifest changed'): self.action('check')
        self.assertNotEqual(self.state()['test']['exit_code'], 0)

    def test_recursive_manifest_drift_does_not_strand_running_check(self):
        self.prepare()
        checks_file = self.wt / '.quality/checks.json'
        original = checks_file.read_bytes()
        run = subprocess.run

        def change_manifest_during_subprocess(argv, **kwargs):
            result = run(argv, **kwargs)
            if argv[0] == sys.executable:
                checks_file.write_bytes(OVERNESTED_JSON)
            return result

        with patch.object(g.subprocess, 'run', side_effect=change_manifest_during_subprocess):
            with self.assertRaisesRegex(ValueError, 'Plan or source changed'):
                self.action('check')
        self.assertEqual(self.state()['test']['status'], 'error')
        self.assertIn('manifest changed', self.stop_without_recovery())
        checks_file.write_bytes(original)
        self.assertIn('did not complete', self.blocked_stop())
        self.action('check')
        self.review('code')
        self.assertIn('VERIFIED', self.event('Stop')['systemMessage'])

    def test_existing_unknown_resume_and_other_session_unaffected(self):
        self.session = 'old-session'
        self.assertEqual(self.event('SessionStart', source='resume'), {})
        self.assertEqual(self.patch(), {})
        self.assertFalse(g.Store(self.states, self.session).path.exists())

    def handoff_transcript(self, target='handoff-target', **overrides):
        folder = self.base / '.codex/sessions'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f'rollout-fixture-{target}.jsonl'
        meta = {'id': target, 'session_id': target, 'cwd': str(self.wt),
                'forked_from_id': self.session, **overrides}
        path.write_text(json.dumps({'type': 'session_meta', 'payload': meta}) + '\n')
        return path

    def handoff_start(self, transcript, *, source='fork', session='handoff-target', cwd=None):
        return self.event('SessionStart', session_id=session, cwd=str(cwd or self.wt),
                          source=source, transcript_path=str(transcript) if transcript else None)

    def test_handoff_fork_starts_fresh_gate_without_copying_source_evidence(self):
        self.prepare()
        self.action('check')
        self.review('code')
        self.assertEqual(self.action('status')['missing'], [])
        parent = g.Store(self.states, self.session)
        original = parent.path.read_bytes()
        plan_hash = self.state()['plan']['hash']
        transcript = self.handoff_transcript()
        hook_event = {'hook_event_name': 'SessionStart', 'session_id': 'handoff-target',
                      'cwd': str(self.wt), 'source': 'fork', 'transcript_path': str(transcript)}
        result = subprocess.run([sys.executable, '-B', '-m', 'workflow.guard', 'hook',
                                 '--state-dir', str(self.states)], input=json.dumps(hook_event),
                                capture_output=True, text=True, check=True, timeout=5)
        receipt = json.loads(result.stdout)['hookSpecificOutput']['additionalContext']
        self.assertIn('--session handoff-target', receipt)
        self.assertIn('phase: planning', receipt)
        self.session = 'handoff-target'
        self.mark_native(self.wt)
        state = self.state()
        self.assertEqual(state['origin'], str(self.wt))
        self.assertEqual(state['common'], str(self.root / '.git'))
        self.assertTrue(state['active'])
        self.assertEqual(state['reviews'], [])
        self.assertEqual(state['agents'], {})
        self.assertEqual(state['attempts'], 0)
        for key in ('worktree', 'plan', 'approved', 'approval_basis', 'test', 'review_request', 'mcp', 'skill_read', 'grill'):
            self.assertNotIn(key, state)
        self.event('UserPromptSubmit', prompt='approve plan ' + plan_hash, cwd=str(self.wt))
        self.assertNotIn('approved', self.state())
        self.assertIn('direct user approval', self.file_denial(self.patch()))
        self.action('bind')
        self.assertEqual(self.file_patch('*** Add File: .quality/probe.md', '+plan', cwd=str(self.wt)), {})
        self.assertEqual(parent.path.read_bytes(), original)

    def test_handoff_fork_from_idle_stays_idle_and_redelivery_preserves_target(self):
        self.session = 'idle-source'
        self.event('SessionStart', source='startup')
        transcript = self.handoff_transcript()
        self.handoff_start(transcript)
        self.session = 'handoff-target'
        self.mark_native(self.wt)
        self.assertEqual(self.state()['phase'], 'idle')
        self.assertFalse(self.state()['active'])
        self.event('UserPromptSubmit', prompt='Fix a fixture', cwd=str(self.wt))
        self.action('bind')
        for source in ('resume', 'fork'):
            self.handoff_start(transcript, source=source)
        self.assertEqual(self.state()['phase'], 'planning')
        self.assertEqual(self.state()['worktree'], str(self.wt))

    def test_handoff_fork_inherits_pause_and_blocks_writes_until_direct_resume(self):
        self.event('Interrupt')
        self.file_denial(self.patch())
        transcript = self.handoff_transcript()
        self.handoff_start(transcript)
        self.session = 'handoff-target'
        self.mark_native(self.wt)
        self.assertEqual(self.state()['phase'], 'paused')
        self.file_denial(self.patch())
        self.file_denial(self.file_patch('*** Add File: .quality/probe.md', '+plan', cwd=str(self.wt)))
        executable = str(Path(g.__file__).resolve())
        helper = f'{sys.executable} {executable} --state-dir {self.states} --session {self.session}'
        commands = ('touch file', 'git worktree add --detach fixture', helper + ' bind')
        for command in commands:
            with self.subTest(command=command):
                self.file_denial(self.event('PreToolUse', tool_name='Bash', tool_input={'command': command}))
        for command in ('cat code.py', 'git worktree list', helper + ' status'):
            with self.subTest(command=command):
                self.assertEqual(self.event('PreToolUse', tool_name='Bash', tool_input={'command': command}), {})
        self.event('UserPromptSubmit', prompt='Please continue when ready')
        self.assertEqual(self.state()['phase'], 'paused')
        self.event('UserPromptSubmit', prompt='resume task')
        self.assertIn('direct user approval', self.file_denial(self.patch()))
        self.file_denial(self.event('PreToolUse', tool_name='Bash',
                                    tool_input={'command': 'git worktree add --detach fixture'}))

    def test_handoff_resume_recovers_only_proven_linked_fork(self):
        transcript = self.handoff_transcript()
        self.assertEqual(self.handoff_start(transcript, source='resume', cwd=self.root), {})
        self.assertEqual(self.handoff_start(None, source='resume'), {})
        self.assertEqual(self.handoff_start(transcript, source='compact'), {})
        self.assertIn('phase: planning',
                      self.handoff_start(transcript, source='resume')['hookSpecificOutput']['additionalContext'])
        self.session = 'handoff-target'
        self.mark_native(self.wt)
        self.assertTrue(self.state()['active'])
        self.file_denial(self.patch())

    def test_handoff_unverified_lineage_never_imports_idle_or_paused(self):
        self.session = 'idle-source'
        self.event('SessionStart', source='startup')
        foreign = self.base / 'foreign'; foreign.mkdir()
        self.git(foreign, 'init', '-q')
        self.event('SessionStart', source='startup', session_id='foreign-source', cwd=str(foreign))
        cases = (
            ('wrong-id', {'id': 'wrong'}),
            ('wrong-session-id', {'session_id': 'wrong'}),
            ('wrong-cwd', {'cwd': str(self.root)}),
            ('self-parent', {'forked_from_id': 'self-parent'}),
            ('other-repo', {'forked_from_id': 'foreign-source'}),
            ('unknown-parent', {'forked_from_id': 'missing-source'}),
            ('invalid-parent', {'forked_from_id': []}),
            ('oversized', {'unused': 'x' * 66000}),
            ('symlink', {}),
            ('fifo', {}),
            ('outside', {}),
            ('missing', {}),
        )
        for target, metadata in cases:
            with self.subTest(target=target):
                transcript = self.handoff_transcript(target, **metadata)
                if target in ('symlink', 'fifo', 'outside', 'missing'):
                    header = transcript.read_bytes()
                    transcript.unlink()
                    if target == 'symlink':
                        real = transcript.parent / 'real' / transcript.name
                        real.parent.mkdir()
                        real.write_bytes(header)
                        transcript.symlink_to(real)
                    if target == 'fifo':
                        os.mkfifo(transcript)
                    if target == 'outside':
                        transcript = self.base / f'rollout-{target}.jsonl'
                        transcript.write_bytes(header)
                self.assertEqual(self.handoff_start(transcript, source='resume', session=target), {})
                self.handoff_start(transcript, session=target)
                state = g.Store(self.states, target).read()
                self.assertTrue(state['active'])
                self.assertEqual(state['phase'], 'planning')
                self.assertFalse(state.get('paused'))
        self.assertEqual(self.handoff_start(None, cwd=self.root), {})
        self.assertEqual(self.handoff_start(None, cwd=self.base), {})

    def test_readonly_prompt_does_not_activate_and_state_isolated(self):
        self.session = 'readonly-session'; self.event('SessionStart', source='startup')
        self.event('UserPromptSubmit', prompt='Explain how to fix this function, read-only')
        self.assertFalse(self.state()['active'])
        self.assertEqual(self.event('Stop'), {})

    def test_development_intent_after_copied_guard_recovery(self):
        self.prepare()
        findings = ['FIX', 'INPUT-PREFIX-REVISIONS']
        self.review('plan', 'BLOCKED', findings)
        status = json.dumps(self.action('status'))
        reason = self.event('Stop')['reason']
        for finding in findings:
            self.assertIn(finding, status)
            self.assertIn(finding, reason)
        receipt = status + reason

        for index, (suffix, expected_phase) in enumerate((
                ('', 'idle'),
                (' 最新的配置还是有问题\\', 'idle'),
                ('\nPlease fix the configuration.', 'planning'),
                ('\nExplain how to fix the configuration.', 'idle'),
        )):
            with self.subTest(suffix=suffix):
                self.session = f'copied-recovery-{index}'
                self.event('SessionStart', source='startup')
                self.event('UserPromptSubmit', prompt=receipt + suffix)
                self.assertEqual(self.state()['phase'], expected_phase)
                if expected_phase == 'idle':
                    self.assertFalse(self.state()['active'])
                    self.assertEqual(self.event('Stop'), {})

    def test_development_intent_matches_english_words_and_chinese_requests(self):
        for index, (prompt, expected_phase) in enumerate((
                ('Status of INPUT-PREFIX-REVISIONS', 'idle'),
                ('Review the fixture and hotFIX_queue', 'idle'),
                ('Status of BUILD-FIX-OUTPUT', 'idle'),
                ('Add details about TEST-CASE', 'idle'),
                ('Add notes about feature-flag support', 'idle'),
                ('Add FEATURE-FLAG', 'idle'),
                ('Fix: guard intent', 'planning'),
                ('Please fix the guard', 'planning'),
                ('Implement another feature', 'planning'),
                ('Reimplement the Guard matcher', 'planning'),
                ('Please re-implement the Guard matcher', 'planning'),
                ('We are refactoring the guard', 'planning'),
                ('Add regression tests', 'planning'),
                ('Add automated testing for the Guard hook', 'planning'),
                ('Add unit-test coverage for the Guard hook', 'planning'),
                ('Add a test-case for the Guard hook', 'planning'),
                ('Add feature-flag support for the Guard hook', 'planning'),
                ('Add function-level coverage for the Guard hook', 'planning'),
                ('请修复 Guard 误判', 'planning'),
                ('新任务：核对历史回放', 'planning'),
        )):
            with self.subTest(prompt=prompt):
                self.session = f'development-intent-{index}'
                self.event('SessionStart', source='startup')
                self.event('UserPromptSubmit', prompt=prompt)
                self.assertEqual(self.state()['phase'], expected_phase)

    def test_new_task_after_verified_invalidates_old_authority(self):
        self.prepare(); self.action('check'); self.review('code'); self.event('Stop')
        self.event('UserPromptSubmit', prompt='Implement another feature')
        self.assertNotIn('plan', self.state())
        self.assertNotIn('approved', self.state())

    def test_shell_is_conservative_before_prerequisites(self):
        self.assertTrue(g.read_only_command('rg --files'))
        self.assertFalse(g.read_only_command('cat code.py > code.py'))
        self.assertFalse(g.read_only_command('python3 -c "print(1)"'))
        self.assertFalse(g.read_only_command('rg --pre malicious x .'))

    def test_literal_multiline_inspection(self):
        def pre(command):
            return self.event('PreToolUse', tool_name='functions.exec_command', tool_input={'cmd': command})

        reads = "git ls-tree --format='%(path)' HEAD\ngit remote -v\nsed -n '1,5p' 'path with `literal` and e.txt'"
        self.assertEqual(pre(reads), {})
        for command in ('rg -n TODO *.py', 'ls foo*', 'git status # inspect checkout',
                        'ls foo{1,2}.txt', 'cat ~/fixture.txt', 'sed -n 1p -- *.txt',
                        r'cat code.py\ ', r'cat code.py\ ; git remote -v',
                        r'sed -n 1p code.py\ ' + '\ngit remote -v'):
            with self.subTest(command=command):
                self.assertEqual(pre(command), {})
        for command in ('cat code.py\ntouch other.py', "sed -n '1,5w other.py' code.py",
                        'cat "$(pwd)"', 'git ls-tree HEAD > other.py', 'sed -n 1p *',
                        'git status # inspect checkout\ntouch other.py',
                        r'cat code.py\ #filename; touch other.py'):
            with self.subTest(command=command):
                self.assertEqual(pre(command)['hookSpecificOutput']['permissionDecision'], 'deny')

    def test_status_never_takes_state_lock(self):
        store = g.Store(self.states, self.session)
        interpreter = self.base / 'fixture Python'
        interpreter.symlink_to(sys.executable)
        before = (store.path.read_bytes(), store.path.stat().st_ino, set(self.states.iterdir()))
        open_file = os.open

        def in_state(path):
            return isinstance(path, (str, os.PathLike)) and Path(path).absolute().is_relative_to(self.states)

        def reject_write_flags(path, flags, *args, **kwargs):
            if in_state(path):
                self.assertFalse(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC), path)
            return open_file(path, flags, *args, **kwargs)

        def observe_open(operation):
            def checked(path, mode='r', *args, **kwargs):
                if in_state(path):
                    self.assertFalse(any(flag in mode for flag in 'wax+'), (path, mode))
                return operation(path, mode, *args, **kwargs)
            return checked

        def observe_mutation(name, count):
            operation = getattr(os, name)

            def checked(*args, **kwargs):
                self.assertFalse(any(in_state(path) for path in args[:count]), (name, args))
                return operation(*args, **kwargs)
            return checked

        with ExitStack() as stack:
            stack.enter_context(patch.object(sys, 'executable', str(interpreter)))
            receipt = g.base_context(self.state(), self.states)
            python, helper = receipt.split('Interpreter: ', 1)[1].split('; Helper: ', 1)
            helper, options = helper.split('; arguments: ', 1)
            prefix = g.shlex.split(f'{python} {helper}')
            state_option, state_value, session_option, session_value = g.shlex.split(options.split('; phase: ', 1)[0])
            flag_layouts = (
                ['status', state_option, state_value, session_option, session_value],
                [state_option, state_value, 'status', session_option, session_value],
                [state_option, state_value, session_option, session_value, 'status'],
                [f'{session_option}={session_value}', 'status', f'{state_option}={state_value}'],
            )
            stack.enter_context(patch.object(os, 'open', side_effect=reject_write_flags))
            stack.enter_context(patch.object(fcntl, 'flock', side_effect=AssertionError('status requested a lock')))
            for module in (builtins, io):
                stack.enter_context(patch.object(module, 'open', side_effect=observe_open(module.open)))
            for name in ('mkdir', 'unlink', 'remove', 'rmdir', 'replace', 'rename'):
                stack.enter_context(patch.object(os, name, side_effect=observe_mutation(
                    name, 2 if name in ('replace', 'rename') else 1)))
            for flags in flag_layouts:
                with self.subTest(flags=flags):
                    command = g.shlex.join(prefix + flags)
                    self.assertEqual(self.event('PreToolUse', tool_name='Bash', tool_input={'command': command}), {})
                    output = io.StringIO()
                    with patch.object(sys, 'argv', prefix[1:] + flags), redirect_stdout(output):
                        self.assertEqual(g.main(), 0)
                    self.assertEqual(json.loads(output.getvalue())['phase'], 'planning')
                    self.assertEqual(self.event('PostToolUse', tool_name='Bash', tool_input={'command': command}), {})
        self.assertEqual((store.path.read_bytes(), store.path.stat().st_ino, set(self.states.iterdir())), before)

    def test_status_selects_one_complete_snapshot_while_writer_publishes(self):
        store = g.Store(self.states, self.session)
        old = self.state()
        new = dict(old, phase='blocked', attempts=2)
        choices = {(old['phase'], old['attempts']), (new['phase'], new['attempts'])}
        start = threading.Barrier(2)
        errors = []

        def publish():
            try:
                start.wait(timeout=3)
                for index in range(24):
                    g.atomic(store.path, new if index % 2 == 0 else old)
            except BaseException as exc:
                errors.append(exc)

        writer = threading.Thread(target=publish)
        writer.start()
        try:
            start.wait(timeout=3)
            for _ in range(24):
                result = self.action('status')
                self.assertIn((result['phase'], result['attempts']), choices)
        finally:
            writer.join(timeout=5)
        self.assertFalse(writer.is_alive())
        self.assertEqual(errors, [])

    def test_status_subprocess_can_read_while_writer_holds_exclusive_lock(self):
        store = g.Store(self.states, self.session)
        lock_path = store.path.with_suffix('.lock')
        status = [sys.executable, str(Path(g.__file__)), 'status', '--state-dir', str(self.states),
                  '--session', self.session]
        hook = [sys.executable, str(Path(g.__file__)), 'hook', '--state-dir', str(self.states)]
        with store.locked() as state:
            state['phase'] = 'blocked'
        with lock_path.open('r+') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            for event in ('PreToolUse', 'PostToolUse'):
                payload = {'session_id': self.session, 'cwd': str(self.wt), 'hook_event_name': event,
                           'tool_name': 'Bash', 'tool_input': {'command': g.shlex.join(status)}}
                result = subprocess.run(hook, input=json.dumps(payload), capture_output=True, text=True, timeout=15)
                self.assertEqual((result.returncode, json.loads(result.stdout)), (0, {}))
            result = subprocess.run(status, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            response = json.loads(result.stdout)
            self.assertEqual(response['phase'], 'blocked')
            self.assertIn('direct user approval', ';'.join(response['missing']))
        lock_path.unlink()
        store.path.write_text('{')
        result = subprocess.run(status, capture_output=True, text=True, timeout=2)
        self.assertEqual((result.returncode, json.loads(result.stdout)['error']), (2, 'state_invalid'))
        store.path.unlink()
        result = subprocess.run(status, capture_output=True, text=True, timeout=2)
        self.assertEqual((result.returncode, json.loads(result.stdout)['error']), (2, 'state_missing'))
        self.assertFalse(lock_path.exists())

    def test_unreadable_status_reaches_cli_and_reports_stable_error(self):
        argv = [str(Path(g.__file__)), 'status', '--state-dir', str(self.states), '--session', self.session]
        output = io.StringIO()
        with (patch.object(sys, 'argv', argv), redirect_stdout(output),
              patch.object(g, 'load', side_effect=PermissionError('fixture denies state read'))):
            self.assertEqual(g.main(), 2)
        self.assertEqual(json.loads(output.getvalue())['error'], 'state_unreadable')

    def test_only_matching_standalone_status_bypasses_hook_write_lock(self):
        argv = [sys.executable, str(Path(g.__file__)), 'status', '--session', self.session,
                '--state-dir', str(self.states)]
        exact = g.shlex.join(argv)
        examples = (exact + '; pwd', exact + '\npwd', exact + ' status',
                    exact + ' --session ' + self.session, exact + ' --kind code',
                    g.shlex.join(argv[:4] + ['another-session'] + argv[5:]),
                    g.shlex.join(argv[:-1] + [str(self.base / 'other-state')]))
        with patch.object(g.Store, 'locked', side_effect=ValueError('normal writer path')):
            for name in ('PreToolUse', 'PostToolUse'):
                with self.subTest(name=name):
                    self.assertEqual(self.event(name, tool_name='functions.exec_command', tool_input={'cmd': exact}), {})
                    self.assertEqual(self.event(name, tool_name='Bash', tool_input={'command': exact}), {})
                    self.assertEqual(self.event(name, tool_name='exec_command', tool_input={'cmd': exact, 'command': exact}), {})
                    for command in examples:
                        with self.subTest(command=command), self.assertRaisesRegex(ValueError, 'normal writer path'):
                            self.event(name, tool_name='functions.exec_command', tool_input={'cmd': command})
                    for payload in ({'cmd': 'touch output', 'command': exact}, {'command': 'touch output', 'cmd': exact}):
                        with self.assertRaisesRegex(ValueError, 'normal writer path'):
                            self.event(name, tool_name='functions.exec_command', tool_input=payload)
        result = self.event('PreToolUse', tool_name='functions.exec_command',
                            tool_input={'command': 'git status', 'cmd': 'touch output'})
        self.assertEqual(result['hookSpecificOutput']['permissionDecision'], 'deny')

    def test_primary_git_reads_allow_plain_diff_and_show_but_deny_output_options(self):
        for command in ('git diff', 'git show HEAD', 'git diff --no-ext-diff --no-textconv'):
            with self.subTest(command=command):
                self.assertEqual(self.event('PreToolUse', tool_name='Bash',
                                            tool_input={'command': command}), {})
        for command in ('git diff --output=code.py', 'git show --output code.py HEAD',
                        'git diff --ext-diff', 'git show --textconv HEAD:code.py'):
            with self.subTest(command=command):
                result = self.event('PreToolUse', tool_name='Bash', tool_input={'command': command})
                self.assertEqual(result['hookSpecificOutput']['permissionDecision'], 'deny')
                self.assertIn('plan', result['hookSpecificOutput']['permissionDecisionReason'])

    def test_foreign_repository_binding_refused(self):
        foreign = self.base / 'foreign'; foreign.mkdir()
        self.git(foreign, 'init', '-q')
        before = self.state()
        with self.assertRaisesRegex(ValueError, '^Task cannot move to another repository$'):
            g.cli(argparse.Namespace(action='bind', state_dir=str(self.states), session=self.session, root=str(foreign)))
        self.assertEqual(self.state(), before)

    def test_missing_bind_path_is_blocked_by_cli(self):
        before = self.state()
        result = subprocess.run([sys.executable, '-m', 'workflow.guard', 'bind',
            '--state-dir', str(self.states), '--session', self.session,
            '--root', str(self.base / 'missing')], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(json.loads(result.stdout)['status'], 'BLOCKED')
        self.assertEqual(self.state(), before)


if __name__ == '__main__': unittest.main()
