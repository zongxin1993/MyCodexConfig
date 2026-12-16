"""Registered projects: inspection, frozen policies and narrow registry onboarding."""
import json
import copy
from hashlib import sha256
from pathlib import Path
from .contract import digest, contract_id, validate_contract
from .snapshot import snapshot
from .gate import evaluate_gate, evaluate_plan
from .evidence import collect_evidence
from .schema import check
from .files import safe_quality_dir, atomic_json

ECC_GUIDES = ('search-first.md', 'brownfield-retrospective.md')
REVIEW_GUIDES = ('threat-modeling.md',)

def read_json(path):
    def reject_constant(value): raise ValueError('Nonfinite JSON number')
    return json.loads(Path(path).read_text(), parse_constant=reject_constant)

def project_file(root, relative):
    p = Path(relative)
    if p.is_absolute() or '..' in p.parts: raise ValueError('Use a relative artifact path')
    if not (str(p).startswith('docs/superpowers/specs/') or
            str(p).startswith('docs/superpowers/plans/') or str(p).startswith('.quality/')):
        raise ValueError('Artifact must be in specs, plans, or .quality')
    if p.suffix != '.json': raise ValueError('JSON artifacts only')
    target = (root / p).resolve(strict=True)
    if root not in target.parents: raise ValueError('Artifact escaped registered root')
    current = root
    for part in p.parts:
        current /= part
        if current.is_symlink(): raise ValueError('Symlink artifact refused')
    if target.stat().st_size > 2_000_000: raise ValueError('Artifact too large')
    return target

class Runtime:
    def __init__(self, settings, settings_path=None):
        self.settings_path = Path(settings_path) if settings_path is not None else None
        if set(settings) != {'projects'} or type(settings['projects']) is not list:
            raise ValueError('Settings must contain projects only')
        self.projects = {}
        self.integrations = {}
        self.unavailable = {}
        for project in settings['projects']:
            if not isinstance(project, dict) or set(project) not in ({'root', 'policy'}, {'root', 'integration'}):
                raise ValueError('Invalid registered project/policy')
            if not isinstance(project['root'], str) or not Path(project['root']).is_absolute():
                raise ValueError('Registered root must be absolute')
            root = Path(project['root']).resolve()
            unavailable = []
            if not root.exists(): unavailable.append('Registered root is missing')
            if root == Path.home() or root == Path('/') or (root.exists() and not root.is_dir()):
                raise ValueError('Register a specific project, not home or filesystem root')
            if str(root) in self.projects: raise ValueError('Duplicate project')
            if 'integration' in project:
                profile = project['integration']
                if (not isinstance(profile, dict) or set(profile) != {'mode', 'authorities', 'instructions'}
                        or profile['mode'] != 'repository-native'
                        or not isinstance(profile['instructions'], str)
                        or not 1 <= len(profile['instructions'].strip()) <= 16000
                        or type(profile['authorities']) is not list
                        or not 0 <= len(profile['authorities']) <= 32):
                    raise ValueError('Invalid repository-native profile')
                seen = set()
                for name in profile['authorities']:
                    if not isinstance(name, str) or not name or name in seen:
                        raise ValueError('Invalid native authority reference')
                    path = Path(name)
                    if path.is_absolute() or '..' in path.parts:
                        raise ValueError('Native authorities must be project-relative')
                    current = root
                    for part in path.parts:
                        current /= part
                        if current.is_symlink(): raise ValueError('Symlink native authority refused')
                    if root not in current.resolve().parents:
                        raise ValueError('Outside native authority')
                    if not current.is_file(): unavailable.append('Missing native authority: ' + name)
                    seen.add(name)
                self.integrations[str(root)] = copy.deepcopy(profile)
                self.projects[str(root)] = None
            else:
                if check(project['policy'], 'policy'): raise ValueError('Invalid registered policy')
                self.projects[str(root)] = project['policy']
            if unavailable: self.unavailable[str(root)] = unavailable
    def root(self, project):
        self.refresh()
        root = Path(project).resolve()
        if str(root) in self.unavailable:
            raise ValueError('Registered project unavailable: ' + '; '.join(self.unavailable[str(root)]))
        if str(root) not in self.projects: raise ValueError('Project not registered')
        return root
    def info(self):
        self.refresh()
        return {'projects': list(self.projects), 'unavailable_projects': copy.deepcopy(self.unavailable), 'tools_read_only': False,
                'registration_only_writes': True,
                'project_profiles': {root: copy.deepcopy(self.integrations.get(root, {'mode': 'portable'}))
                                     for root in self.projects},
                'resources': list(self._resources()),
                'note': 'Commands run only through the local CLI; resources are fixed public package assets, not user files'}
    def refresh(self):
        if self.settings_path is not None:
            current = Runtime(read_json(self.settings_path))
            self.projects, self.integrations = current.projects, current.integrations
            self.unavailable = current.unavailable
    def onboard(self, project):
        if self.settings_path is None: raise ValueError('Persistent registry required for onboarding')
        from .registration import onboard
        result = onboard(self.settings_path, project)
        self.refresh()
        return result
    def native_status(self, root):
        profile = self.integrations.get(str(root))
        if profile is None: return None
        return {'status': 'REPOSITORY_NATIVE_REQUIRED', 'project': str(root),
                'generic_gate_applicable': False, **copy.deepcopy(profile),
                'reason': 'Use the repository authorities and native validation. No portable contract, snapshot, execution or PASS is produced.'}
    def _resources(self):
        package = Path(__file__).resolve().parents[1]
        resources = {'schema/' + p.name.removesuffix('.schema.json'): p for p in (package / 'schemas').glob('*.schema.json')}
        example = package / 'examples/contract.example.json'
        if example.is_file(): resources['example/contract'] = example
        for guide in REVIEW_GUIDES:
            target = package / 'resources' / 'review' / guide
            if target.is_file(): resources['review/' + guide.removesuffix('.md')] = target
        resources.update({'ecc/' + name: package / 'resources' / 'ecc' / name
                          for name in ECC_GUIDES})
        for mode in ('quick', 'thorough'):
            directory = package / 'resources' / 'bmad' / mode
            if not directory.is_dir(): continue
            manifest = read_json(directory / 'manifest.json')
            for relative in manifest['outputs']:
                target = (directory / relative).resolve()
                if directory.resolve() not in target.parents: raise ValueError('Invalid bundled resource path')
                resources['bmad/' + mode + '/' + relative] = target
        return resources
    def resource(self, name):
        # No caller-supplied filesystem path: allowlist only deployed public assets.
        resources = self._resources()
        if name not in resources: raise ValueError('Unknown public package resource')
        target = resources[name]
        if name.startswith('ecc/'):
            return {'name': name, 'content': self._ecc_guide(target),
                    'source': 'Pinned ECC public package resource'}
        if target.is_symlink() or target.stat().st_size > 2_000_000: raise ValueError('Unsafe public resource')
        package = Path(__file__).resolve().parents[1]
        release = package / 'release.json'
        if release.exists():
            import hashlib
            expected = read_json(release)['files'].get(target.relative_to(package).as_posix())
            if not expected or hashlib.sha256(target.read_bytes()).hexdigest() != expected:
                raise ValueError('Bundled public resource integrity mismatch')
        if name.startswith('bmad/'):
            import hashlib
            _, mode, relative = name.split('/', 2)
            expected = read_json(package / 'resources/bmad' / mode / 'manifest.json')['outputs'].get(relative)
            if not expected or hashlib.sha256(target.read_bytes()).hexdigest() != expected:
                raise ValueError('Bundled BMAD resource integrity mismatch')
        text = target.read_text()
        for key, path in sorted(resources.items(), key=lambda x: len(str(x[1])), reverse=True):
            text = text.replace(str(path), 'quality_resource:' + key)
        text = text.replace(str(package), 'quality-runtime:')
        return {'name': name, 'content': text,
                'source': 'Pinned public package resource; no project/user directory contents'}

    def _ecc_guide(self, target):
        package = Path(__file__).resolve().parents[1]
        directory = package / 'resources' / 'ecc'
        manifest = directory / 'provenance.json'
        release = package / 'release.json'
        for path in (directory.parent, directory, target, manifest, release):
            if path.is_symlink():
                raise ValueError('Unsafe ECC public resource')
        if any(not path.is_file() or path.stat().st_size > 2_000_000 for path in (manifest, target)):
            raise ValueError('Missing or oversized ECC public resource')
        manifest_bytes = manifest.read_bytes()
        content = target.read_bytes()
        try:
            if release.exists():
                if not release.is_file() or release.stat().st_size > 2_000_000:
                    raise ValueError('Unsafe bundled ECC release manifest')
                checksums = read_json(release)['files']
                if not isinstance(checksums, dict):
                    raise ValueError('Invalid bundled ECC release manifest')
                for path, data in ((manifest, manifest_bytes), (target, content)):
                    if checksums.get(path.relative_to(package).as_posix()) != sha256(data).hexdigest():
                        raise ValueError('Bundled ECC release integrity mismatch')
            elif ((package.parent.name, package.parent.parent.name) == ('releases', 'mycodexconfig')
                  or not (package / 'install.py').is_file()):
                raise ValueError('Missing bundled ECC release manifest')
            provenance = json.loads(manifest_bytes)
        except RecursionError as exc:
            raise ValueError('Bundled ECC manifest exceeds the JSON nesting limit') from exc
        outputs = provenance.get('outputs') if isinstance(provenance, dict) else None
        entry = outputs.get(target.name) if isinstance(outputs, dict) else None
        if not isinstance(entry, dict) or entry.get('sha256') != sha256(content).hexdigest():
            raise ValueError('Bundled ECC resource integrity mismatch')
        return content.decode('utf-8')
    def prepare(self, project, contract, plan_reviews=None):
        root = self.root(project)
        native = self.native_status(root)
        if native is not None: return native
        c = read_json(project_file(root, contract)); p = self.projects[str(root)]
        issues = validate_contract(c, p, approved=False)
        result = {'contract_valid': not issues, 'issues': issues, 'contract_id': contract_id(c),
                'policy_id': digest(p), 'snapshot': snapshot(root),
                'lanes': [{k: lane[k] for k in ('id', 'parser', 'environment', 'min_checks', 'required')} for lane in p['lanes']],
                'required_reviews': ['plan', 'code'] + ([] if c.get('plan', {}).get('risk') == 'low' else ['structure', 'tests'])}
        if plan_reviews is not None:
            if not isinstance(plan_reviews, list) or len(plan_reviews) > 20: raise ValueError('Invalid plan review list')
            reviews = [read_json(project_file(root, f)) for f in plan_reviews]
            result['plan_gate'] = evaluate_plan(root, c, p, reviews)
        return result
    def gate(self, project, contract, evidence, reviews):
        root = self.root(project)
        native = self.native_status(root)
        if native is not None: return native
        c = read_json(project_file(root, contract)); p = self.projects[str(root)]
        e = read_json(project_file(root, evidence))
        if type(reviews) is not list or len(reviews) > 4: raise ValueError('Up to four review artifacts')
        rs = [read_json(project_file(root, f)) for f in reviews]
        # Do not let a caller use log references to probe arbitrary local files.
        for lane in e.get('lanes', []):
            log = Path(lane.get('log', '')).resolve()
            if not any(base == log.parent or base in log.parents for base in
                       [root / '.quality', root / 'docs/superpowers/evidence']):
                raise ValueError('Log outside project evidence directory')
        return evaluate_gate(root, c, p, e, rs)
    def run(self, project, contract):
        root = self.root(project)
        native = self.native_status(root)
        if native is not None: return native
        c = read_json(project_file(root, contract)); p = self.projects[str(root)]
        errors = validate_contract(c, p)
        if errors: raise ValueError('; '.join(errors))
        logs = safe_quality_dir(root, 'logs')
        result = collect_evidence(root, c, p, logs)
        output = safe_quality_dir(root) / 'evidence.json'
        # Refuse symlink outputs and parents rather than writing through them.
        if output.is_symlink() or output.parent.is_symlink(): raise ValueError('Unsafe output')
        atomic_json(output, result)
        return {'evidence': '.quality/evidence.json', 'lanes': [{k: l[k] for k in ['id', 'status', 'reason']} for l in result['lanes']]}
