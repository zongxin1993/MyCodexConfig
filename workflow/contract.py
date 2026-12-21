from graphlib import CycleError, TopologicalSorter
import hashlib
import json
from .schema import check

def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    separators=(',', ':'), allow_nan=False).encode()).hexdigest()

def contract_id(contract):
    """Approval provenance is appended later; semantic changes invalidate reviews."""
    return digest({k: contract[k] for k in ('version', 'requirements', 'plan')})

def validate_behavior_links(reqs, plan):
    """Check each optional mapping end to end. No text interpretation or new gate."""
    errors = []
    tasks = {task['id']: task for task in plan['tasks']}
    criteria = {ac['id']: ac for ac in plan['acceptance']}
    dependencies = {key: task.get('depends_on', []) for key, task in tasks.items()}
    for key, deps in dependencies.items():
        if len(set(deps)) != len(deps) or key in deps or set(deps) - tasks.keys():
            errors.append(key + ': invalid or duplicate task dependency')
    if errors:
        return errors
    try:
        order = list(TopologicalSorter(dependencies).static_order())
    except CycleError as exc:
        return ['task dependency cycle: ' + ' -> '.join(exc.args[1])]

    if any('acceptance' in t for t in tasks.values()):
        mapped = set()
        consumers = {key: set() for key in tasks}
        for key in reversed(order):
            task = tasks[key]
            refs = task.get('acceptance', [])
            if len(refs) != len(set(refs)) or set(refs) - criteria.keys():
                errors.append(key + ': unknown or duplicate acceptance')
                continue
            mapped.update(refs)
            # A shared prerequisite can delegate checks to downstream behavior.
            covered = {criteria[ref]['requirement'] for ref in refs} if refs else consumers[key]
            required = set(task['requirements'])
            if not required <= covered or (refs and covered != required):
                errors.append(key + ': acceptance coverage differs from task requirements')
            for parent in dependencies[key]:
                consumers[parent].update(covered, consumers[key])
        for missing in sorted(criteria.keys() - mapped):
            errors.append(missing + ': no owning task')

    if any('examples' in ac for ac in criteria.values()):
        examples = {(r['id'], e['id']) for r in reqs for e in r.get('clarification', {}).get('examples', [])}
        assigned = set()
        for key, ac in criteria.items():
            refs = ac.get('examples', [])
            scoped = {(ac['requirement'], ref) for ref in refs}
            if len(scoped) != len(refs) or not scoped <= examples:
                errors.append(key + ': duplicate or unknown example for ' + ac['requirement'])
            assigned.update(scoped)
        for rid, eid in sorted(examples - assigned):
            errors.append(rid + '/' + eid + ': example has no acceptance')
    return errors


def validate_contract(contract, policy, approved=True):
    errors = check(contract, 'contract') + check(policy, 'policy')
    if errors: return errors
    if approved and any(contract['approvals'][k].strip().upper() in ('PENDING', 'UNKNOWN', 'TODO') for k in ('design', 'plan')):
        errors.append('Actual recorded design and plan approval required')
    reqs = contract['requirements']; plan = contract['plan']
    groups = [('requirements', reqs), ('tasks', plan['tasks']),
              ('acceptance', plan['acceptance']), ('architecture', plan['architecture']),
              ('lanes', policy['lanes'])]
    for label, items in groups:
        ids = [i['id'] for i in items]
        if len(ids) != len(set(ids)): errors.append(label + ': duplicate id')
    for req in reqs:
        source = req.get('original_source')
        if source and hashlib.sha256(source['quote'].encode('utf-8')).hexdigest() != source['sha256']:
            errors.append(req['id'] + ': original source integrity mismatch')
        detail = req.get('clarification', {})
        for label in ('examples', 'assumptions'):
            ids = [item['id'] for item in detail.get(label, [])]
            if len(ids) != len(set(ids)):
                errors.append(req['id'] + ': ' + label + ': duplicate id')
        for assumption in detail.get('assumptions', []):
            if assumption['critical'] and assumption['status'] == 'proposed':
                errors.append(req['id'] + ': Unresolved critical assumption ' + assumption['id'])
    rids = {r['id'] for r in reqs}; lids = {l['id'] for l in policy['lanes']}
    covered = set(); accepted = set()
    for task in plan['tasks']:
        for rid in task['requirements']:
            if rid not in rids: errors.append(task['id'] + ': unknown requirement ' + rid)
            covered.add(rid)
    for ac in plan['acceptance']:
        if ac['requirement'] not in rids: errors.append(ac['id'] + ': unknown requirement')
        if ac['lane'] not in lids: errors.append(ac['id'] + ': unknown lane')
        accepted.add(ac['requirement'])
    for rule in plan['architecture']:
        if rule['lane'] not in lids: errors.append(rule['id'] + ': unknown lane')
    for req in reqs:
        if req['required'] and (req['id'] not in covered or req['id'] not in accepted):
            errors.append(req['id'] + ': missing task or acceptance')
    for unknown in plan['unknowns']:
        if unknown['critical'] and not unknown['resolved']:
            errors.append('Unresolved critical fact: ' + unknown['question'])
    if not errors:
        errors.extend(validate_behavior_links(reqs, plan))
    # Every referenced lane is mandatory, irrespective of its optional label.
    return errors
