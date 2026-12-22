"""Turn-scoped publication of an already reviewed Git tree."""
import hashlib
import os
from pathlib import Path
import re
import subprocess

from .shellreads import commands


# Match the whole instruction. Never infer permission from a substring or quoted example.
OID = r'[0-9a-fA-F]{7,64}'
QUALIFIER = r'(?:本次|这次|当前|刚才的?|已验收的?|已修复的?)'
SUBJECT = rf' *(?:{QUALIFIER}?(?:(?:修复)?(?:提交|代码|改动|修改|变更)|修复)(?: *{OID})?|{OID}) *'
BRANCH = r'(?:main|master|主线)'
PREFIX = r'(?:请|麻烦)?(?:帮我)?(?:不要修改[，,] *)?(?:只|直接)?'
COMMIT = re.compile(rf'{PREFIX}(?:提交(?:{SUBJECT})?|(?:将|把){SUBJECT}提交)(?:到本地)?|'
                    r'(?:please )?commit(?: (?:the )?(?:verified |reviewed )?(?:changes|fix|code))?', re.I)
PUSH = re.compile(rf'{PREFIX}(?:(?:将|把){SUBJECT})?(?:推送(?:{SUBJECT})?(?:到|至)?|提交到|提交至)'
                  rf' *(?:远端|远程|origin/)? *(?P<target>{BRANCH})?|'
                  rf'(?:please )?(?:git )?push(?: (?:the )?(?:verified |reviewed )?(?:changes|fix|commit|code))?'
                  rf'(?: to (?:origin/)?(?P<branch>main|master))?', re.I)
MERGE = re.compile(rf'{PREFIX}(?:(?:将|把){SUBJECT})?(?:快进)?合并(?:{SUBJECT})?(?:到|至)(?:本地)? *(?P<target>{BRANCH})'
                   r'(?:[，,] *先(?:检查|核对)(?:主库)?(?:基线(?:和|、)工作树状态|基线|工作树状态)'
                   r'[，,] *确认(?:可以|能)?快进(?:合并)?后执行)?(?:[，,] *不推送(?:远端)?)?|'
                   rf'(?:please )?merge(?: {OID})? into (?P<branch>main|master)', re.I)


def request(prompt):
    if len(prompt) > 512:
        return None
    text = prompt.strip().removesuffix('。').removesuffix('.')
    text = re.sub(r'[，,] *(?:不要|不再|无需)修改(?:代码)?$', '', text)
    parts = re.split(r'(?:[，,] *(?:并且?|然后|再)?|(?<!合)并且?|然后|再| +and +(?:then +)?)', text, flags=re.I)
    if len(parts) > 1 and all(any(pattern.fullmatch(part.strip()) for pattern in (COMMIT, PUSH, MERGE))
                              for part in parts):
        return {'operation': 'unspecified'}
    for operation, pattern in [('commit', COMMIT), ('push', PUSH), ('merge', MERGE)]:
        match = pattern.fullmatch(text)
        if match:
            fields = match.groupdict()
            ids = re.findall(OID, text)
            target = fields.get('target') or fields.get('branch')
            if operation == 'push' and not re.search(r'推送|远端|远程|origin/|\bpush\b', text, re.I):
                return {'operation': 'unspecified'}
            if len(ids) > 1 or (operation == 'push' and not target and not text.endswith(('远端', '远程'))):
                return {'operation': 'unspecified'}
            return dict(operation=operation, target=target, oid=ids[0].lower() if ids else '')
    return None


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def git(root, *args):
    return subprocess.check_output(['git', '--no-replace-objects', '--no-optional-locks',
                                    '-C', str(root), *args], timeout=10, stderr=subprocess.DEVNULL,
                                   env=dict(os.environ, GIT_TERMINAL_PROMPT='0'))


def query(root, *args):
    return git(root, *args).decode().rstrip('\n')


def head(root):
    return query(root, 'rev-parse', '--verify', 'HEAD')


def checkout(root):
    return query(root, 'rev-parse', '--symbolic-full-name', 'HEAD')


def unambiguous(root, name):
    refs = ['refs/' + prefix + name for prefix in ('', 'heads/', 'tags/', 'remotes/')]
    require(not query(root, 'for-each-ref', '--format=%(refname)', *refs), 'Ambiguous Git source')


def origin(root):
    urls = git(root, 'remote', 'get-url', '--push', '--all', 'origin')
    require(len(urls.splitlines()) == 1 and urls == git(root, 'remote', 'get-url', '--all', 'origin'),
            'Require a single matching origin fetch and push URL')
    return hashlib.sha256(urls).hexdigest()


def bind(root, spec, turn):
    require(turn and spec['operation'] != 'unspecified', 'Specify operation and target branch')
    grant = dict(spec, turn=turn, head=head(root), checkout=checkout(root))
    if spec['operation'] == 'push':
        grant['origin'] = origin(root)
        if spec['target'] in ('主线', None):
            ref = query(root, 'symbolic-ref', 'refs/remotes/origin/HEAD')
            require(ref.startswith('refs/remotes/origin/'), 'Unknown origin default branch')
            grant['target'] = ref.removeprefix('refs/remotes/origin/')
            grant['default'] = True
        branch = grant['target']
        require(re.fullmatch(r'[\w][\w./-]*', branch), 'Unknown branch')
        grant['base'] = query(root, 'rev-parse', '--verify', 'refs/remotes/origin/' + branch)
    return grant


def entries(root, rev=None):
    raw = git(root, 'ls-tree', '-rz', rev) if rev else git(root, 'ls-files', '-sz')
    result = {}
    for entry in raw.split(b'\0')[:-1]:
        meta, name = entry.split(b'\t', 1)
        mode, second, third = meta.decode().split()
        require(rev or third == '0', 'Unmerged index')
        result[os.fsdecode(name)] = (mode, third if rev else second)
    return result


def verify_tree(root, files, base, candidate):
    previous = entries(root, base)
    # A linked checkout has a .git pointer. Local plans are evidence, not source.
    missing = files.keys() - candidate.keys() - {'.git'}
    require(all(name.startswith('docs/superpowers/plans/') and name.endswith(('.md', '.json'))
                for name in missing), 'Reviewed source missing from Git tree')
    for name in previous.keys() | candidate.keys():
        path = root / name
        changed = previous.get(name) != candidate.get(name)
        require(name in candidate, 'Deletion needs separate review evidence')
        if name not in files:
            require(not changed and path.is_file(), 'Unreviewed Git path')
            continue
        mode, oid = candidate[name]
        require(mode == ('100755' if path.stat().st_mode & 0o100 else '100644'), 'File mode mismatch')
        data = path.read_bytes()
        require(files[name].endswith(':' + hashlib.sha256(data).hexdigest()), 'Reviewed bytes changed')
        blob = b'blob %d\0' % len(data) + data
        require(hashlib.new('sha1' if len(oid) == 40 else 'sha256', blob).hexdigest() == oid,
                'Git object differs from reviewed files')
    return previous != candidate


def single_step(root, base, tip):
    require(query(root, 'rev-list', '--parents', '-1', tip).split() == [tip, base],
            'Require one reviewed fast-forward commit')


def check(root, files, grant, command, accepted):
    parts = commands(command, compound=False)
    require(parts and len(parts) == 1, 'Run one delivery command at a time')
    args = parts[0]
    if args[:2] == ['rtk', 'bypass']:
        args = args[2:]
    if args[:2] == ['rtk', 'git']:
        args = args[1:]
    require(args[:1] == ['git'] and len(args) >= 2, 'Require a direct Git command')
    tip = head(root)
    unambiguous(root, 'HEAD')
    require(tip == grant['head'] and checkout(root) == grant['checkout'], 'Checkout changed since authorization')
    op = grant['operation']
    target = grant['target']
    git_dir = Path(query(root, 'rev-parse', '--absolute-git-dir'))
    require(not any((git_dir / marker).exists() for marker in
                    ('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'rebase-merge', 'rebase-apply', 'sequencer')),
            'Finish the existing Git operation first')
    index = entries(root)
    if op == 'commit':
        require(tip == accepted and not grant['oid'], 'Commit requires the original reviewed base')
        if args[:3] == ['git', 'add', '--'] and len(args) > 3:
            require(all(p != '.git' and p in files and re.fullmatch(r'[\w.-]+(?:/[\w.-]+)*', p)
                        and '..' not in Path(p).parts for p in args[3:]), 'Stage explicit reviewed files only')
            previous = entries(root, tip)
            require(all(index.get(p) == previous.get(p) for p in args[3:]), 'Preserve existing staged edits')
            return
        require(args[:3] == ['git', 'commit', '-m'] and len(args) == 4 and args[3].strip(),
                'Use git commit -m with one message')
        require(verify_tree(root, files, tip, index), 'No reviewed changes staged')
        return
    if op == 'merge':
        require(tip == accepted and query(root, 'symbolic-ref', 'HEAD') == 'refs/heads/' + target,
                'Merge target must be checked out in the bound worktree')
        require(args[:3] == ['git', 'merge', '--ff-only'] and len(args) == 4 and grant['oid']
                and re.fullmatch(OID, args[3]) and args[3].startswith(grant['oid']),
                'Specify the reviewed commit in the merge instruction')
        candidate = query(root, 'rev-parse', '--verify', args[3] + '^{commit}')
        require(args[3] == candidate, 'Use the full commit ID')
        unambiguous(root, candidate)
        single_step(root, tip, candidate)
        tree = entries(root, candidate)
        require(index in (entries(root, tip), tree), 'Unexpected staged changes')
        verify_tree(root, files, tip, tree)
        return
    ref = 'refs/heads/' + target
    require(op == 'push' and args[:3] == ['git', 'push', 'origin'] and len(args) == 4
            and args[3] in ('HEAD:' + ref, tip + ':' + ref) and tip.startswith(grant['oid']),
            'Push only the authorized HEAD to the explicit origin branch')
    unambiguous(root, tip)
    require(origin(root) == grant['origin'], 'Origin changed')
    for key in ('push.followTags', 'remote.origin.mirror', 'push.recurseSubmodules'):
        value = query(root, 'config', '--default', 'false', '--get', key)
        require(value.lower() in ('false', 'no', 'off', '0'), 'Disable extra Git push targets')
    base = grant['base']
    require(accepted in (base, tip), 'Unrelated verified base')
    single_step(root, base, tip)
    require(index == entries(root, tip), 'Unexpected staged changes')
    verify_tree(root, files, base, index)
    refs = query(root, 'ls-remote', '--symref', 'origin', 'HEAD', ref).splitlines()
    require(base + '\t' + ref in refs and (not grant.get('default') or 'ref: ' + ref + '\tHEAD' in refs),
            'Remote branch or default changed')


def non_action(prompt):
    text = prompt.strip().rstrip('。.')
    for left, right in [('「', '」'), ('“', '”'), ('"', '"'), ("'", "'"), ('`', '`')]:
        if text.startswith(left) and text.endswith(right):
            return bool(request(text[1:-1]))
    note = re.sub(r'^(?:请问|请)?(?:勿|不要|别|能否|是否可以|can we |do not )', '', text, flags=re.I)
    note = note.rstrip('吗?？')
    return note != text and bool(request(note))
