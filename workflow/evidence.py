import hashlib
import json
import uuid
import fcntl
from pathlib import Path
from .contract import digest, contract_id
from .runner import run_lane
from .snapshot import snapshot
from .files import safe_quality_dir, atomic_json
from .environment import execution_environment

def collect_evidence(root, contract, policy, output):
    lock_path = safe_quality_dir(root) / 'run.lock'
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    if lock_path.is_symlink(): raise ValueError('Symlink run lock refused')
    with lock_path.open('a') as lock:
        try: fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError: raise ValueError('A verification attempt is already running') from None
        return _collect(root, contract, policy, output)

def _collect(root, contract, policy, output):
    run_id = uuid.uuid4().hex
    runs = safe_quality_dir(root, 'runs'); runs.mkdir(parents=True, exist_ok=True)
    key = digest([contract_id(contract), digest(policy)])
    latest = safe_quality_dir(root) / 'latest.json'
    index = json.loads(latest.read_text()) if latest.exists() else {}
    index[key] = run_id
    # Publish the latest attempt BEFORE execution: interrupted attempts invalidate old PASS.
    atomic_json(runs / (run_id + '-started.json'), {'run_id': run_id, 'contract_id': contract_id(contract),
        'policy_id': digest(policy), 'environment_recorded': True})
    atomic_json(latest, index)
    lane_root = Path(output).resolve() / run_id
    lanes = [
        run_lane(root, lane, lane_root / lane['id'], run_id=run_id,
                 evidence_dir=lane_root / lane['id'] / 'rust-evidence')
        for lane in policy['lanes']
    ]
    result = {'version': 1, 'run_id': run_id, 'contract_id': contract_id(contract), 'policy_id': digest(policy),
              'snapshot_id': snapshot(root)['id'], 'lanes': lanes}
    atomic_json(runs / (run_id + '.json'), result)
    return result

def validate_evidence(root, contract, policy, evidence):
    from .schema import check
    errors = check(evidence, 'evidence')
    if errors: return errors
    current = snapshot(root)['id']
    if evidence['contract_id'] != contract_id(contract): errors.append('Contract changed')
    if evidence['policy_id'] != digest(policy): errors.append('Policy changed')
    if evidence['snapshot_id'] != current: errors.append('Stale source snapshot')
    try:
        folder = safe_quality_dir(root, 'runs')
        latest = json.loads((safe_quality_dir(root) / 'latest.json').read_text())
        key = digest([contract_id(contract), digest(policy)])
        if latest.get(key) != evidence['run_id']: errors.append('Evidence is not the latest verification attempt')
        receipt = folder / (evidence['run_id'] + '.json')
        if receipt.is_symlink() or json.loads(receipt.read_text()) != evidence: errors.append('Run receipt mismatch')
        started = folder / (evidence['run_id'] + '-started.json')
        if started.is_symlink(): raise ValueError('Symlink attempt receipt')
        attempt = json.loads(started.read_text())
        if (not isinstance(attempt, dict) or
                any(attempt.get(k) != expected for k, expected in (
                    ('run_id', evidence['run_id']), ('contract_id', evidence['contract_id']),
                    ('policy_id', evidence['policy_id']))) or
                ('environment_recorded' in attempt and type(attempt['environment_recorded']) is not bool)):
            raise ValueError('Malformed verification attempt receipt')
        if attempt.get('environment_recorded') and any('environment' not in lane for lane in evidence['lanes']):
            errors.append('Missing execution environment in new run receipt')
    except (OSError, ValueError, KeyError): errors.append('Missing/invalid verification attempt receipt')
    ids = [l['id'] for l in evidence['lanes']]
    if len(ids) != len(set(ids)): errors.append('Duplicate lane evidence')
    configured = {l['id']: l for l in policy['lanes']}
    referenced = {a['lane'] for a in contract['plan']['acceptance']} | {a['lane'] for a in contract['plan']['architecture']}
    required = referenced | {l['id'] for l in policy['lanes'] if l['required']}
    for lid in required - set(ids): errors.append('Missing lane: ' + lid)
    for lane in evidence['lanes']:
        config = configured.get(lane['id'])
        if not config:
            errors.append('Unknown lane'); continue
        if lane['id'] in required:
            if lane['status'] != 'PASS' or lane['exit_code'] != 0 or lane['checks'] < config['min_checks'] or lane['skipped'] or lane['failures']:
                errors.append('Lane did not pass: ' + lane['id'])
        if lane['command'] != config['argv'] or lane['cwd'] != str(Path(root).resolve()): errors.append('Command/cwd mismatch')
        if 'environment' in lane:
            try:
                if lane['environment'] != execution_environment(root, config):
                    errors.append('Execution environment changed: ' + lane['id'])
            except (OSError, ValueError): errors.append('Execution environment unavailable: ' + lane['id'])
        if lane['before'] != current or lane['after'] != current: errors.append('Lane tested different bytes')
        try:
            p = Path(lane['log'])
            raw = p.read_bytes() if not p.is_symlink() else b''
            if p.is_symlink() or hashlib.sha256(raw).hexdigest() != lane['log_sha256']:
                errors.append('Log changed')
            elif config['parser'] == 'json':
                try:
                    record = json.loads(raw)
                except (ValueError, UnicodeError):
                    record = None
                if (isinstance(record, dict) and isinstance(record.get('format'), str)
                        and record['format'].startswith('rust-')):
                    from .rust_evidence import validate_rust_lane
                    errors.extend(validate_rust_lane(root, lane, record))
        except OSError: errors.append('Missing log')
    return errors


def validate_ledger_commands(root, ledger):
    """Validate Adapter command evidence against the current source snapshot."""
    from .snapshot import snapshot as make_snapshot
    errors = []
    try:
        current = make_snapshot(root)['id']
    except (OSError, ValueError):
        return ['Unreadable source snapshot']
    events = ledger.read()
    summaries = [e for e in events if e.type == 'turn_completed' and e.task_id]
    active_summary = summaries[-1] if summaries else None
    active_ids = {item.get('event_id') for item in (active_summary.payload.get('command_evidence', []) if active_summary else []) if isinstance(item, dict)}
    commands = [e for e in events if e.type == 'command_finished' and (not active_summary or e.event_id in active_ids)]
    for event in commands:
        payload = event.payload
        if payload.get('evidence_kind') != 'command_result':
            errors.append('Command evidence missing evidence_kind: ' + event.event_id)
        if type(payload.get('exit_code')) is not int:
            errors.append('Command evidence missing integer exit_code: ' + event.event_id)
        if payload.get('source_snapshot_id') != current:
            errors.append('Command evidence has stale source snapshot: ' + event.event_id)
    for event in events:
        if event is not active_summary:
            continue
        listed = {item.get('event_id') for item in event.payload.get('command_evidence', []) if isinstance(item, dict)}
        actual = {command.event_id for command in commands if command.task_id == event.task_id}
        if listed != actual:
            errors.append('Turn summary command evidence mismatch: ' + event.event_id)
        if event.payload.get('source_snapshot_id') != current:
            errors.append('Turn summary has stale source snapshot: ' + event.event_id)
    return errors
