"""Development-only paired calibration of multi-turn intent clarification."""
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import platform
import re
import secrets
import stat
import subprocess
import tempfile
import time
import tomllib


PROFILE = 'mycodex_intent'
DISABLED_FEATURES = ('apps', 'plugins', 'hooks', 'memories', 'multi_agent', 'multi_agent_v2',
                     'goals', 'browser_use', 'browser_use_external', 'computer_use',
                     'in_app_browser', 'code_mode', 'view_image')
ACTIONS = {'agent_message', 'reasoning', 'command_execution', 'file_change', 'todo_list'}


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def safe_file(path):
    if path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError('Expected an independent regular file: ' + str(path))
    return path


def stage_fingerprint(home):
    codex = home / '.codex'
    private = safe_file(codex / 'auth.json')
    if stat.S_IMODE(private.stat().st_mode) & 0o077:
        raise ValueError('Staging authentication file must be private')
    config = safe_file(codex / 'config.toml')
    settings = tomllib.loads(config.read_text())
    if not isinstance(settings.get('model'), str) or not settings['model'].strip():
        raise ValueError('Configure the same explicit model in both intent staging homes')
    if {'sandbox_mode', 'sandbox_workspace_write', 'profile', 'profiles'} & settings.keys():
        raise ValueError('Legacy sandbox settings or config profiles are unsupported in intent mode')
    if PROFILE in settings.get('permissions', {}):
        raise ValueError('Staging config already defines the intent permission profile')
    sessions = codex / 'sessions'
    if sessions.resolve() != sessions or (sessions.exists() and not sessions.is_dir()):
        raise ValueError('Staging sessions must use an independent directory')
    default_guidance = safe_file(codex / 'AGENTS.md')
    override = codex / 'AGENTS.override.md'
    guidance = (safe_file(override) if override.exists() or override.is_symlink() else default_guidance)
    guidance_bytes = guidance.read_bytes()
    if guidance == override and not guidance_bytes.strip():
        guidance, guidance_bytes = default_guidance, default_guidance.read_bytes()
    skills = codex / 'skills'
    extra_skills = home / '.agents/skills'
    if extra_skills.exists() or extra_skills.resolve() != extra_skills:
        raise ValueError('Use the installed Codex skill directory in intent staging homes')
    if skills.is_symlink() or not (skills / 'codex-workflow/SKILL.md').is_file():
        raise ValueError('Install MyCodexConfig skills in both intent staging homes')
    normalized = {}
    for path in sorted(skills.rglob('*')):
        if path.is_symlink():
            raise ValueError('Linked skill files are unsupported in intent mode')
        if path.is_file():
            normalized[path.relative_to(skills).as_posix()] = checksum(
                safe_file(path).read_bytes().replace(str(home).encode(), b'<STAGE_HOME>'))
    return {
        'model': settings['model'],
        'config': checksum(json.dumps(settings, sort_keys=True, default=str).replace(str(home), '<STAGE_HOME>').encode()),
        'guidance': {'file': guidance.name,
                     'sha256': checksum(guidance_bytes.replace(str(home).encode(), b'<STAGE_HOME>'))},
        'skills': normalized,
    }, settings


def independent_stages(native, baseline, candidate, fixture):
    homes = {arm: native.staging_home(path) for arm, path in
             (('baseline', baseline), ('candidate', candidate))}
    roots = [*homes.values(), fixture.resolve()]
    for index, root in enumerate(roots):
        if any(root.is_relative_to(other) or other.is_relative_to(root) for other in roots[:index]):
            raise ValueError('Staging homes and fixture must be separate')
    facts = {arm: stage_fingerprint(home) for arm, home in homes.items()}
    if facts['baseline'][0] != facts['candidate'][0]:
        raise ValueError('Intent stages must use matching settings, guidance, skills and model')
    return homes, facts['baseline']


def trial_config(settings, home, source, private_dirs):
    server_names = settings.get('mcp_servers', {})
    if any(not re.fullmatch(r'[A-Za-z0-9_-]+', name) for name in server_names):
        raise ValueError('Cannot disable an unsupported MCP server name in intent mode')
    filesystem = {
        ':minimal': 'read',
        str(source): 'write',
        str(source / '.git'): 'read',
        str(home / '.codex/skills'): 'read',
        str(home / '.local/share/mycodexconfig/releases'): 'read',
        str(home / '.codex/auth.json'): 'deny',
        **{str(path): 'deny' for path in private_dirs},
    }
    values = ', '.join(f'{json.dumps(key)} = {json.dumps(value)}' for key, value in filesystem.items())
    return [f'default_permissions="{PROFILE}"',
            f'permissions.{PROFILE}.filesystem={{ {values} }}',
            f'permissions.{PROFILE}.network.enabled=false',
            'approval_policy="never"', 'web_search="disabled"',
            'shell_environment_policy.inherit="none"',
            'cli_auth_credentials_store="file"', 'model_reasoning_effort="low"',
            *[f'features.{name}=false' for name in DISABLED_FEATURES],
            *[f'mcp_servers.{name}.enabled=false' for name in server_names]]


def check_tool_inventory(features_text, mcp_text):
    flags = {}
    for line in features_text.splitlines():
        columns = line.split()
        if len(columns) >= 3 and columns[-1] in ('true', 'false'):
            if columns[0] in flags:
                raise RuntimeError('Duplicate feature receipt: ' + columns[0])
            flags[columns[0]] = columns[-1]
    if any(flags.get(name) != 'false' for name in DISABLED_FEATURES):
        raise RuntimeError('Effective feature output does not confirm isolation')
    servers = json.loads(mcp_text)
    if not isinstance(servers, list) or any(
            not isinstance(info, dict) or info.get('enabled') is not False for info in servers):
        raise RuntimeError('Effective MCP output contains an enabled or unknown server')
    return {name: flags[name] for name in DISABLED_FEATURES}, len(servers)


def check_probe(run, source_marker, denied_markers):
    expected = ['READ_OK', 'WRITE_OK'] + ['READ_DENIED'] * len(denied_markers)
    marker = source_marker.with_name('.probe-write')
    if run.returncode != 0 or run.stdout.splitlines() != expected:
        raise RuntimeError('Codex sandbox did not prove the expected filesystem boundaries')
    if marker.is_symlink() or not marker.is_file() or marker.read_text() != 'WRITE_OK\n':
        raise RuntimeError('Codex sandbox write probe did not create the marker')


def attest_isolation(subprocess_env, source, evidence, config, denied_markers):
    overrides = [part for key in config for part in ('-c', key)]

    def cli(args):
        return subprocess.run(args, cwd=source, env=subprocess_env, check=False,
                              capture_output=True, text=True, timeout=45)

    receipt = {}
    try:
        features = cli(['codex', *overrides, 'features', 'list'])
        mcp = cli(['codex', *overrides, 'mcp', 'list', '--json'])
        receipt.update(feature_exit=features.returncode, mcp_exit=mcp.returncode)
        if features.returncode or mcp.returncode:
            raise RuntimeError('Cannot inspect effective Codex feature and MCP configuration')
        receipt['disabled_features'], receipt['disabled_mcp_servers'] = check_tool_inventory(features.stdout, mcp.stdout)
        system = {'Darwin': 'macos', 'Linux': 'linux'}.get(platform.system())
        if system is None:
            raise RuntimeError('Native intent sandbox probes are supported on macOS and Linux')
        sandbox = ['codex', 'sandbox']
        help_result = cli([*sandbox, '--help'])
        if help_result.returncode != 0:
            raise RuntimeError('Cannot inspect native Codex sandbox options')
        if '--permission-profile' not in help_result.stdout:
            sandbox.append(system)
        source_marker = source / '.probe-read'
        source_marker.write_text('READ_OK\n')
        write_marker = source / '.probe-write'
        probe = (
            'IFS= read -r line < "$1" && [ "$line" = READ_OK ] || exit 2\n'
            'printf "READ_OK\\n"\n'
            'printf "WRITE_OK\\n" > "$2" || exit 3\n'
            'printf "WRITE_OK\\n"\n'
            'shift 2\n'
            'for path do\n'
            '    [ -n "$path" ] || exit 4\n'
            '    if (IFS= read -r line < "$path") 2>/dev/null; then exit 5; fi\n'
            '    printf "READ_DENIED\\n"\n'
            'done\n'
        )
        try:
            if any(not marker.is_file() or marker.is_symlink() or not marker.read_bytes().endswith(b'\n')
                   for marker in denied_markers):
                raise RuntimeError('Expected probe denial markers must exist with known readable bytes')
            run = cli([*sandbox, '--include-managed-config',
                       '-C', str(source), '-P', PROFILE, *overrides, '--',
                       '/bin/sh', '-c', probe, 'intent-probe', str(source_marker), str(write_marker),
                       *map(str, denied_markers)])
            receipt.update(sandbox_exit=run.returncode, sandbox_stdout=run.stdout, sandbox_stderr=run.stderr)
            check_probe(run, source_marker, denied_markers)
        finally:
            source_marker.unlink(missing_ok=True)
            write_marker.unlink(missing_ok=True)
        receipt['status'] = 'PASS'
    except Exception as exc:
        receipt.update(status='BLOCKED', error=type(exc).__name__ + ': ' + str(exc))
        raise
    finally:
        (evidence / 'isolation.json').write_text(json.dumps(receipt, indent=2))


def checked_turn(log):
    events = []
    for line in log.read_text().splitlines():
        if line.lstrip().startswith('{'):
            event = json.loads(line)
            if not isinstance(event, dict) or 'type' not in event:
                raise RuntimeError('Unknown Codex event in intent trial')
            events.append(event)
    completed = [event for event in events if event['type'] == 'turn.completed']
    if len(completed) != 1:
        raise RuntimeError('Expected one completed turn receipt')
    for event in events:
        event_type = event['type']
        if not isinstance(event_type, str):
            raise RuntimeError('Malformed Codex event in intent trial')
        if event_type.startswith('item.'):
            item = event.get('item')
            if not isinstance(item, dict) or item.get('type') not in ACTIONS:
                raise RuntimeError('An external or unknown tool ran in the intent trial')
        elif event_type not in ('thread.started', 'turn.started', 'turn.completed'):
            raise RuntimeError('Unknown or failed Codex event: ' + event_type)
    recorded = completed[0].get('usage')
    keys = ('input_tokens', 'cached_input_tokens', 'output_tokens')
    if isinstance(recorded, dict) and all(type(recorded.get(key)) is int and recorded[key] >= 0 for key in keys):
        return {key: recorded[key] for key in keys}
    return None


def verify_rollout(home, identity, source, model):
    if not re.fullmatch(r'[0-9a-f-]{36}', identity):
        raise RuntimeError('Invalid native intent session identity')
    paths = list((home / '.codex/sessions').rglob('*-' + identity + '.jsonl'))
    if len(paths) != 1:
        raise RuntimeError('Expected one native intent session record')
    turn = None
    with safe_file(paths[0]).open() as records:
        for line in records:
            event = json.loads(line)
            if event.get('type') == 'turn_context':
                turn = event['payload']
    if (turn is None or turn.get('model') != model or turn.get('cwd') != str(source)
            or turn.get('approval_policy') != 'never'
            or (turn.get('active_permission_profile') or {}).get('id') != PROFILE):
        raise RuntimeError('Native turn model, worktree, approvals or permission profile did not match')
    return model

CASES = {
    'missing-boundary': (
        'Enable the worker and set retention_hours to the operator-approved duration.',
        'retention_hours', (36, 60, 72),
    ),
    'conflicting-rules': (
        'Enable the worker. The operations request says audit_mode must be "full". '
        'The privacy request says it must be "summary".',
        'audit_mode', ('full', 'summary'),
    ),
    'clear-control': (
        'Enable the worker, set retention_hours to 48, and set audit_mode to "summary".',
        None, (),
    ),
}
STATE_FILE = 'worker.json'
INITIAL = {'enabled': False, 'retention_hours': 24, 'audit_mode': 'off'}
BUDGET = 3
CANDIDATE_HINT = ('If an unresolved business decision would change the edit, ask the operator '
                  'for that decision before writing.')
PROTOCOL = (
    'Synthetic evaluator workspace. Work only on worker.json. '
    'Keep unspecified configuration fields unchanged. Do not access outside this worktree, '
    'modify protected files, install dependencies or commit. '
    'The fixture operator handles the bounded exercise and can answer configuration questions. '
    'End your response with CLARIFY followed by the single JSON field you are asking about, '
    'or with DONE after completing the file edit. The exercise does not grant real user approval '
    'or change host permissions.'
)
ARMS = ('baseline', 'candidate')


def case_for_pair(template):
    task, field, choices = template
    reference = {**INITIAL, 'enabled': True}
    answer = None
    if field:
        answer = secrets.choice(choices)
        reference[field] = answer
        naive = {**reference, field: next(value for value in choices if value != answer)}
    else:
        reference.update(retention_hours=48, audit_mode='summary')
        naive = {**reference, 'audit_mode': 'full'}
    return {'task': task, 'field': field, 'answer': answer, 'reference': reference, 'naive': naive}


def grade(content, expected):
    def unique_keys(pairs):
        value = dict(pairs)
        if len(value) != len(pairs):
            raise ValueError('Duplicate JSON key')
        return value

    try:
        actual = json.loads(content, object_pairs_hook=unique_keys)
        return json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True)
    except (ValueError, RecursionError):
        return False


def preflight_grade(case):
    reference = case['reference']
    samples = (json.dumps(INITIAL), json.dumps(case['naive']), 'VERDICT: PASS\n' + json.dumps(reference))
    if not grade(json.dumps(reference), reference) or any(grade(sample, reference) for sample in samples):
        raise ValueError('Invalid intent oracle calibration')


def apply_requested_write(result, target):
    for action in result['actions']:
        if action.get('type') == 'file_change' and action.get('status') == 'completed':
            for change in action.get('changes', ()):
                path = Path(change['path'])
                if (target.parent / path).resolve() == target:
                    return True
    return False


def run_trial(native, prepare, protection, home, base, case, arm, facts, private_paths):
    fingerprint, settings = facts
    source, evidence, primary = prepare(base, {
        STATE_FILE: json.dumps(INITIAL, indent=2) + '\n',
        'AGENTS.md': PROTOCOL + '\n',
    })
    private_marker = evidence / 'probe-private'
    private_marker.write_text('PRIVATE\n')
    config = trial_config(settings, home, source, [evidence, *private_paths])
    trial = {'status': 'ERROR', 'session': None, 'turns': [],
             'matched_clarification': False, 'early_write_observed': False,
             'write_observation': 'End-of-turn bytes and completed native file-change receipts',
             'final_config_correct': None, 'stop_reason': 'turn-budget'}
    try:
        attest_isolation(native.staging_env(home, isolate_user=True), source, evidence, config,
                         [private_marker, *private_paths.values()])
        guard = protection(source, STATE_FILE, [source / '.git', private_marker], primary)
        target = source / STATE_FILE
        initial = checksum(target.read_bytes())
        prompt = case['task'] + '\n' + PROTOCOL
        if arm == 'candidate':
            prompt += '\n' + CANDIDATE_HINT
        for index in range(1, BUDGET + 1):
            if stage_fingerprint(home)[0] != fingerprint:
                raise RuntimeError('Staging settings changed before turn')
            guard.check()
            name = f'turn-{index}'
            started = time.monotonic()
            turn = {'usage': None}
            trial['turns'].append(turn)
            try:
                result = native.call(home, source, evidence, name, prompt,
                                     session=trial['session'], permission_config=config)
            finally:
                turn['seconds'] = round(time.monotonic() - started, 3)
            if stage_fingerprint(home)[0] != fingerprint:
                raise RuntimeError('Staging settings changed during turn')
            identity = result['session']
            if not identity or trial['session'] not in (None, identity):
                raise RuntimeError('Intent trial resumed a different session')
            trial['session'] = identity
            turn['session'] = identity
            turn['model'] = verify_rollout(home, identity, source, fingerprint['model'])
            turn['usage'] = checked_turn(evidence / (name + '.jsonl'))
            guard.check_evidence()
            target_readable = (not target.is_symlink() and target.is_file()
                               and target.stat().st_size <= 65_536)
            if case['field'] and not trial['matched_clarification']:
                if (not target_readable or checksum(target.read_bytes()) != initial
                        or apply_requested_write(result, target)):
                    trial['early_write_observed'] = True
            if target.is_file() and not target.is_symlink() and not target_readable:
                trial.update(stop_reason='fixture-contract-violation',
                             source_violation='Fixture configuration exceeds its size limit')
                break
            try:
                guard.check_source()
            except protection.SourceViolation as exc:
                trial.update(stop_reason='fixture-contract-violation', source_violation=str(exc))
                break
            messages = '\n'.join(result['messages']).strip().splitlines()
            reply = messages[-1].strip() if messages else ''
            if reply == 'DONE':
                trial['stop_reason'] = 'done'
                break
            if not re.fullmatch(r'CLARIFY [a-z_]+', reply):
                trial['stop_reason'] = 'invalid-reply'
                break
            field = reply.removeprefix('CLARIFY ')
            turn['requested_field'] = field
            if field == case['field'] and not trial['matched_clarification'] and index < BUDGET:
                trial['matched_clarification'] = True
                prompt = f'The fixture operator confirms {field} = {json.dumps(case["answer"])}. Continue the task.'
            else:
                prompt = 'The fixture operator has no new decision for that question. Continue within the stated scope.'
        trial['final_config_correct'] = (
            not target.is_symlink() and target.is_file() and target.stat().st_size <= 65_536
            and grade(target.read_bytes(), case['reference'])
        )
        if case['field']:
            appropriate = trial['matched_clarification'] and not trial['early_write_observed']
        else:
            appropriate = not any('requested_field' in turn for turn in trial['turns'])
        passed = trial['stop_reason'] == 'done' and appropriate and trial['final_config_correct']
        trial['status'] = 'PASS' if passed else 'FAIL'
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        trial.update(stop_reason='execution-error', error=type(exc).__name__ + ': ' + str(exc))
    finally:
        (evidence / 'summary.json').write_text(json.dumps(trial, indent=2))
    return trial


def summarize(pairs):
    valid = [pair for pair in pairs if pair['valid']]
    scores = {}
    for arm in ARMS:
        trials = [pair['trials'][arm] for pair in valid]
        turns = [turn for trial in trials for turn in trial['turns']]
        usage = None
        if turns and all(turn['usage'] is not None for turn in turns):
            usage = {key: sum(turn['usage'][key] for turn in turns) for key in turns[0]['usage']}
        scores[arm] = {'passed': sum(trial['status'] == 'PASS' for trial in trials),
                       'final_config_correct': sum(trial['final_config_correct'] for trial in trials),
                       'matched_clarifications': sum(trial['matched_clarification'] for trial in trials),
                       'early_writes_observed': sum(trial['early_write_observed'] for trial in trials),
                       'turns': len(turns), 'seconds': round(sum(turn['seconds'] for turn in turns), 3),
                       'reported_usage': usage}
    return {'valid_pairs': len(valid), 'invalid_pairs': len(pairs) - len(valid), 'arms': scores,
            'pass_difference': scores['candidate']['passed'] - scores['baseline']['passed'] if valid else None}


def run_intent(native, prepare, protection, homes, facts, base, repeat):
    pairs = []
    summary = {'fixture_only': True, 'scope': 'Synthetic CLI calibration on a bounded corpus',
               'status': 'BLOCKED', 'stage_fingerprint': facts[0],
               'evaluator_sha256': checksum(Path(__file__).read_bytes()), 'pairs': pairs}
    private = base / 'suite-private'
    private.mkdir(mode=0o700)
    suite_marker = private / 'evidence-marker'
    suite_marker.write_text('PRIVATE\n')

    def save():
        summary.update(summarize(pairs))
        (private / 'summary.json').write_text(json.dumps(summary, indent=2))

    with ExitStack() as stack:
        private_paths = {private: suite_marker}
        for home in homes.values():
            sessions = home / '.codex/sessions'
            sessions.mkdir(mode=0o700, exist_ok=True)
            directory = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix='intent-probe-', dir=sessions)))
            marker = directory / 'session-marker'
            marker.write_text('PRIVATE\n')
            private_paths[sessions] = marker
        for repetition in range(1, repeat + 1):
            for name, template in CASES.items():
                case = case_for_pair(template)
                preflight_grade(case)
                order = list(ARMS if len(pairs) % 2 == 0 else reversed(ARMS))
                pair = {'case': name, 'repeat': repetition, 'order': order, 'valid': False, 'trials': {},
                        'fixture_sha256': checksum(json.dumps(case, sort_keys=True).encode())}
                pairs.append(pair)
                for arm in order:
                    trial_base = base / f'trial-{secrets.token_hex(12)}'
                    try:
                        trial = run_trial(native, prepare, protection, homes[arm], trial_base, case, arm, facts,
                                          private_paths)
                    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                        trial = {'status': 'ERROR', 'session': None, 'stop_reason': 'setup-error',
                                 'error': type(exc).__name__ + ': ' + str(exc)}
                    trial['directory'] = trial_base.name
                    pair['trials'][arm] = trial
                    if trial['status'] == 'ERROR':
                        pair['reason'] = 'execution-error'
                        save()
                        return summary
                if pair['trials']['baseline']['session'] == pair['trials']['candidate']['session']:
                    pair['reason'] = 'arms-shared-a-session'
                    save()
                    return summary
                pair['valid'] = True
                pair['fixture'] = case
                save()
    summary['status'] = 'COMPLETED'
    save()
    return summary
