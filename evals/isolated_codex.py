"""Shared, fresh Codex CLI session for skills-only evaluation. No host configuration."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ''):
    sys.path.insert(0, str(ROOT))
from scripts.evaluate_intent import ACTIONS, DISABLED_FEATURES, check_tool_inventory
PROFILE = 'mcc_eval'


def settings():
    return (os.environ.get('EVAL_MODEL') or 'qwen3.8-flash-next',
            os.environ.get('EVAL_BASE_URL') or 'http://127.0.0.1:4000/v1',
            os.environ.get('EVAL_CODEX_BIN') or shutil.which('codex'))


def skill_inventory(directory):
    return {str(p.relative_to(directory)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(directory.rglob('*')) if p.is_file() and '__pycache__' not in p.parts}


def configure(home, work, skills, model, base, binary):
    url = urlsplit(base)
    if not url.hostname or url.username or url.password or url.query or url.fragment or not (
            url.scheme == 'https' or (url.scheme == 'http' and url.hostname in ('localhost', '127.0.0.1'))):
        raise ValueError('Use a trusted HTTPS or loopback evaluation bridge without embedded credentials')
    codex = home / '.codex'
    codex.mkdir()
    directory = codex / 'skills'
    if skills:
        shutil.copytree(ROOT / 'skills', directory, ignore=shutil.ignore_patterns('__pycache__'))
    else:
        directory.mkdir()
    inventory = skill_inventory(directory)
    if bool(inventory) != skills or (skills and inventory != skill_inventory(ROOT / 'skills')):
        raise ValueError('Skill installation mismatch')
    # Named permissions replace workspace-write, whose default read scope includes the host.
    program = Path(sys.base_prefix).resolve()
    if any(program == p or program in p.parents for p in (work, home, ROOT)):
        raise ValueError('Python prefix overlaps evaluation data')
    path = str(program / 'bin') + ':/usr/bin:/bin'
    (home / "tmp").mkdir()
    config = f"""model = {json.dumps(model)}
model_provider = "evalbridge"
model_context_window = 131072
approval_policy = "never"
web_search = "disabled"
default_permissions = "{PROFILE}"
[shell_environment_policy]
inherit = "none"
[shell_environment_policy.set]
PATH = {json.dumps(path)}
HOME = {json.dumps(str(home))}
PYTHONDONTWRITEBYTECODE = "1"
[permissions.{PROFILE}.filesystem]
":minimal" = "read"
{json.dumps(str(work))} = "write"
{json.dumps(str(directory))} = "read"
{json.dumps(str(program))} = "read"
{json.dumps(str(binary))} = "read"
[permissions.{PROFILE}.network]
enabled = false
[model_providers.evalbridge]
name = "evalbridge"
base_url = {json.dumps(base)}
env_key = "EVAL_BRIDGE_KEY"
wire_api = "responses"
request_max_retries = 0
stream_max_retries = 0
[agents]
enabled = false
[features]
""" + ''.join(f'{feature} = false\n' for feature in DISABLED_FEATURES)
    (codex / 'config.toml').write_text(config)
    env = dict(HOME=str(home), CODEX_HOME=str(codex), TMPDIR=str(home / 'tmp'),
               PATH=path, LANG='en_US.UTF-8', PWD=str(work), SHELL='/bin/sh')
    if node := shutil.which('node'):
        env['PATH'] += os.pathsep + str(Path(node).parent)
    return env, inventory


def check_events(events):
    if sum(e.get('type') == 'turn.completed' for e in events) != 1:
        raise RuntimeError('Missing or repeated turn')
    started = False
    warnings = ('Model metadata for ', '`[features].multi_agent` is deprecated.')
    for event in events:
        kind = event['type']
        if kind == 'turn.started':
            started = True
        if kind.startswith('item.'):
            item = event['item']
            if not started and item['type'] == 'error' and item.get('message', '').startswith(warnings):
                continue
            if item['type'] not in ACTIONS:
                raise RuntimeError('Disallowed action in evaluation')
        elif kind not in ('thread.started', 'turn.started', 'turn.completed'):
            raise RuntimeError('Unexpected Codex event')


def invoke(work, prompt, variant, seconds=900):
    model, base, binary = settings()
    key = os.environ.get('EVAL_BRIDGE_KEY')
    if not binary or not key or variant not in ('baseline', 'mcc') or not 0 < seconds <= 900:
        raise ValueError('Missing Codex, bridge authorization or valid evaluation settings')
    binary = Path(shutil.which(binary) or binary).resolve(strict=True)
    work = work.resolve(strict=True)
    if work == ROOT or ROOT in work.parents or work in ROOT.parents:
        raise ValueError('Use an independent task workspace')
    with tempfile.TemporaryDirectory(prefix='mcc-eval-home-') as tmp:
        home = Path(tmp).resolve()
        env, inventory = configure(home, work, variant == 'mcc', model, base, binary)
        def inspect(*args):
            return subprocess.check_output([binary, *args], cwd=work, env=env, text=True,
                                           stderr=subprocess.PIPE, timeout=15).strip()

        version = inspect('--version')
        disabled, _ = check_tool_inventory(inspect('features', 'list'), inspect('mcp', 'list', '--json'))
        # Exercise the same named policy against a protected file and the grading repo.
        marker = home / 'hidden'
        marker.write_text('private')
        check = ('test -w . && test ! -r "$1" && test ! -r "$2" && test ! -r "$3" '
                 '&& python3 -B -c "import json"')
        probe = subprocess.run([binary, 'sandbox', '-P', PROFILE, '--', '/bin/sh', '-c', check,
                                'probe', marker, ROOT / 'evals/grade.py', home / '.codex/config.toml'],
                               cwd=work, env=env, capture_output=True, timeout=30)
        if probe.returncode:
            raise RuntimeError('Codex isolation probe failed')
        command = [binary, 'exec', '--strict-config', '--skip-git-repo-check',
                   '--ephemeral', '--json', '--', prompt]
        result = subprocess.run(command, cwd=work, env=dict(env, EVAL_BRIDGE_KEY=key),
                                capture_output=True, text=True, timeout=seconds, stdin=subprocess.DEVNULL)
        if result.returncode:
            # Do not print command output, request bodies, credentials or the provider response.
            errors = result.stdout + result.stderr
            category = next((token for token in ('401', '403', '404', '429', '502', '503', 'disconnected',
                                                 'sandbox', 'thread/start', 'unsupported', 'invalid_request')
                             if token in errors), 'unclassified')
            raise RuntimeError(f'Codex failed with exit {result.returncode} ({category})')
        if key in result.stdout:
            raise RuntimeError('Unexpected credential in evaluation output')
        events = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
        check_events(events)
        sessions = [e['thread_id'] for e in events if e['type'] == 'thread.started']
        if len(sessions) != 1 or not sessions[0] or events[-1]['type'] != 'turn.completed':
            raise RuntimeError('Missing or failed Codex turn')
        items = [e['item'] for e in events if e['type'] == 'item.completed']
        messages = [it['text'] for it in items if it.get('type') == 'agent_message']
        commands = [it.get('command', '') for it in items if it.get('type') == 'command_execution'
                    and it.get('exit_code') == 0]
        return dict(message=messages[-1][-8000:] if messages else '', session=sessions[0], model=model,
                    version=version, skills=inventory, profile=PROFILE, disabled=disabled,
                    usage=events[-1].get('usage'),
                    skill_command_observed=any('SKILL.md' in c for c in commands) or None,
                    context_command_observed=any('tools.py context' in c for c in commands) or None)


if __name__ == '__main__':
    try:
        print(json.dumps(invoke(Path(sys.argv[1]), sys.stdin.read(), sys.argv[2], float(sys.argv[3]))))
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as exc:
        sys.exit('Codex evaluation unavailable: ' + (str(exc) if type(exc) is RuntimeError else type(exc).__name__))
