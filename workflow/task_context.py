"""Bounded, opt-in context from explicit saved source spans. Hints are not call proof."""
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess

from .rust_sandbox import private_name, selector
from .rust_lsp import file_lines

ROLES = ('target', 'interface', 'implementation', 'caller', 'constraint', 'test')
ORIGINS = ('explicit', 'search', 'ast', 'architecture')
DECLARATION = re.compile(r'\b(fn|def|function|trait|interface|class|struct|enum|type)\s+(\w+)')
FEATURE = re.compile(r'#\[cfg\(\s*(not\(\s*)?feature\s*=\s*"([^"]+)"\s*\)?\s*\)\]')
IMPL = re.compile(r'\bimpl\s+(\w+)\s+for\s+(\w+)')
PRIVATE = {'auth.json', 'credentials', 'credentials.toml', 'credentials.json',
           '.netrc', '.npmrc', '.pypirc', '.gnupg', '.docker', '.git-credentials',
           'id_rsa', 'id_ed25519', '.kube', 'target'}


@dataclass
class Span:
    path: str
    line: int
    end: int
    text: str
    origins: set = field(default_factory=set)

    @property
    def key(self):
        return self.path, self.line, self.end

    def snippet(self, role, reason, evidence='hint'):
        return dict(role=role, path=self.path, line=self.line, end=self.end, text=self.text,
                    origins=sorted(self.origins), evidence=evidence, reason=reason)


def read_file(root, name, source, remaining):
    parts = Path(name).parts
    for part in parts:
        lower = part.casefold()
        if private_name(lower) or lower in PRIVATE or lower.endswith(('.pem', '.key', '.p12')):
            raise ValueError('Private file refused')
    path = source(root, name)
    if not path.is_file():
        raise ValueError('Regular files only')
    # Walk the checked path without following links, even if a component is swapped.
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for i, part in enumerate(parts):
            flags = os.O_DIRECTORY if i < len(parts) - 1 else os.O_NONBLOCK
            nxt = os.open(part, os.O_RDONLY | os.O_NOFOLLOW | flags, dir_fd=fd)
            os.close(fd)
            fd = nxt
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError('Regular files without hard links only')
        limit = min(524288, remaining)
        if info.st_size > limit:
            raise ValueError('Source byte limit exceeded')
        with os.fdopen(fd, 'rb', closefd=False) as handle:
            raw = handle.read(limit + 1)
        if len(raw) > limit:
            raise ValueError('Source byte limit exceeded')
    finally:
        os.close(fd)
    if b'\0' in raw:
        raise ValueError('Binary source refused')
    return raw


def spans(root, focus, candidates, source, discover=()):
    if not isinstance(candidates, list) or len(candidates) > 256:
        raise ValueError('Candidate limit is 256')
    files, hashes, rows = {}, {}, {}
    remaining = 4 * 1024 * 1024

    def load(name):
        nonlocal remaining
        if name not in files:
            if len(files) >= 64:
                raise ValueError('File limit is 64')
            raw = read_file(root, name, source, remaining)
            remaining -= len(raw)
            lines = file_lines(raw.decode('utf-8'))
            if lines[-1] == '':
                lines.pop()  # a final LF does not start a selectable source span
            files[name] = lines
            hashes[name] = hashlib.sha256(raw).hexdigest()
        return files[name]

    for item in [focus, *candidates]:
        if not isinstance(item, dict) or set(item) - {'path', 'line', 'end', 'origin'}:
            raise ValueError('Expected an explicit path and line range')
        name, start = item.get('path'), item.get('line')
        end, origin = item.get('end', start), item.get('origin', 'explicit')
        if not isinstance(name, str) or not name or origin not in ORIGINS:
            raise ValueError('Invalid path or origin')
        name = Path(name).as_posix()
        lines = load(name)
        if type(start) is not int or type(end) is not int or not 1 <= start <= end <= len(lines):
            raise ValueError('Invalid source line range')
        key = name, start, end
        if key not in rows:
            rows[key] = Span(*key, '\n'.join(lines[start - 1:end]))
        rows[key].origins.add(origin)
    target, *others = rows.values()
    for name in discover:
        load(Path(name).as_posix())
    return target, sorted(others, key=lambda row: row.key), files, hashes


def discover_lines(target, symbol, rows, files, names):
    """Only index exact identifiers in explicitly named, already bounded inputs."""
    identifiers = set(re.findall(r'\b\w+\b', target.text))
    by_key = {s.key: s for s in rows}
    for name in sorted({Path(path).as_posix() for path in names}):
        for i, line in enumerate(files[name], 1):
            if target.path == name and target.line <= i <= target.end:
                continue
            if line.lstrip().startswith(('//', '# ')):
                continue
            decl, impl = DECLARATION.search(line), IMPL.search(line)
            if not ((decl and decl[2] in identifiers) or (impl and impl[1] in identifiers)
                    or symbol in re.findall(r'\b\w+\b', line)):
                continue
            key = name, i, i
            if key not in by_key:
                if len(by_key) >= 256:
                    raise ValueError('Candidate limit is 256')
                by_key[key] = Span(name, i, i, line)
            by_key[key].origins.add('search')
    return [by_key[k] for k in sorted(by_key)]


def enabled(row, files, features):
    """Only recognize simple Rust cfg(feature) and cfg(not(feature)) guards."""
    if not row.path.endswith('.rs'):
        return True
    lines = files[row.path]
    guard = FEATURE.search(lines[row.line - 1])
    if not guard and row.line > 1:
        guard = FEATURE.search(lines[row.line - 2])
    if not guard:
        return True
    flag = guard[2]
    package = row.path.split('/')[0]
    active = flag in features or f'{package}/{flag}' in features
    return active != bool(guard[1])


def query(row, offset, method):
    prefix = row.text[:offset]
    return dict(path=row.path, method=method, line=row.line - 1 + prefix.count('\n'),
                character=len(prefix.rsplit('\n', 1)[-1]))


def navigation(root, source, toolchain, features, queries, hashes, files):
    if not toolchain:
        return {}, {'status': 'off'}
    from .rust_navigation import navigate
    from .snapshot import snapshot
    if not queries or len(queries) > 32:
        return {}, {'status': 'degraded', 'reason': 'Need 1..32 Rust declaration queries'}
    try:
        result = navigate(root, '.', toolchain, features, None, queries, 25, source,
                          include_queries=True)
        current = snapshot(root)
        if (result['status'] != 'OK' or result['workspace'] != str(root)
                or result['features'] != features or result['snapshot'] != current['id']
                or any(not current['files'].get(p, '').endswith(':' + h) for p, h in hashes.items())):
            raise ValueError('Stale source or configuration')
        pending = queries.copy()
        answers = []
        definitions = set()
        for answer in result['queries']:
            asked = answer['query']
            pending.remove(asked)
            if not answer['locations']:
                raise ValueError('Empty navigation answer')
            for loc in answer['locations']:
                path, line, col = loc['path'], loc['line'], loc['character']
                if path not in files:
                    continue
                if (type(line) is not int or type(col) is not int or not 0 <= line < len(files[path])
                        or not 0 <= col < len(files[path][line])):
                    raise ValueError('Invalid location')
                if asked['method'] == 'definition':
                    definitions.add((path, line, col))
                else:
                    answers.append((asked, path, line))
        # An implementation query is grounded only if the target signature
        # resolves to that exact trait declaration. Answer order is immaterial.
        hits = {}
        for asked, path, line in answers:
            if asked['method'] == 'implementation' and (
                    asked['path'], asked['line'], asked['character']) not in definitions:
                continue
            hits.setdefault(path, []).append((line + 1, asked))
        if pending or not hits:
            raise ValueError('Missing navigation evidence')
        return hits, dict(status='ok', snapshot=current['id'], target=result['target'])
    except (OSError, ValueError, TypeError, KeyError, EOFError, RuntimeError, subprocess.SubprocessError) as exc:
        # Exclude analyzer stderr, raw paths and arbitrary project text.
        return {}, dict(status='degraded', reason='Unavailable or mismatched navigation: ' + type(exc).__name__)


def select(focus, symbol, candidates, hits):
    signatures = set(re.findall(r'\b\w+\b', focus.text))
    call = re.compile(r'\b' + re.escape(symbol) + r'\s*\(')
    linked = set()
    callers = set()
    flags = set()
    picks = [focus.snippet('target', symbol, 'source')]
    pending = []
    for row in candidates:
        if row.path.endswith(('.md', '.toml', '.yaml', '.yml', '.json')):
            pending.append((row, 'constraint'))
            continue
        code = re.sub(r'(?m)^[ \t]*(?://|#(?!\[)).*$', '', row.text)
        declaration = DECLARATION.search(code)
        name = declaration[2] if declaration else None
        if name == symbol:
            continue  # Homonymous definitions are not callers.
        matches = [q for line, q in hits.get(row.path, []) if row.line <= line <= row.end]
        methods = {q['method'] for q in matches}
        if 'tests' in Path(row.path).parts or Path(row.path).name.startswith('test_') or '#[test]' in row.text:
            pending.append((row, 'test'))
            continue
        impl = IMPL.search(code)
        if 'implementation' in methods or (not methods and impl and impl[1] in signatures):
            role = 'implementation'
            reason = 'Implements target interface' if methods else 'Interface name matches target text'
            if impl:
                linked.add(impl[2])
        elif 'outgoing' in methods or (not methods and declaration and declaration[1] in
                ('trait', 'interface', 'class', 'struct', 'enum', 'type') and name in signatures):
            role, reason = 'interface', 'Target signature or outgoing definition'
        elif 'incoming' in methods or call.search(code):
            role, reason = 'caller', 'Incoming definition' if methods else 'Call-shaped reference to ' + symbol
            if name:
                callers.add(name)
        else:
            pending.append((row, 'constraint'))
            continue
        item = row.snippet(role, reason, 'navigation' if methods else 'hint')
        if matches:
            item['queries'] = sorted(matches, key=lambda q: (q['method'], q['path'], q['line'], q['character']))
        picks.append(item)

    for row, role in pending:
        if role == 'test':
            declaration = DECLARATION.search(row.text)
            named = declaration and symbol in declaration[2].split('_')
            indirect = named and any(re.search(r'\b' + re.escape(n) + r'\s*\(', row.text) for n in callers)
            if call.search(row.text) or indirect:
                picks.append(row.snippet(role, 'References target or named caller contract'))
        elif (guard := FEATURE.search(row.text)) and linked.intersection(re.findall(r'\w+', row.text)):
            flags.add((row.path.split('/')[0], guard[2]))
            picks.append(row.snippet(role, 'Feature selection for related implementation'))
        elif re.search(r'\b' + re.escape(symbol) + r'\b', row.text) and (
                row.path.endswith(('.md', '.toml', '.yaml', '.yml', '.json')) or
                re.search(r'\b(assert|require|ensure)\b', row.text)):
            picks.append(row.snippet(role, 'Explicit constraint mentioning ' + symbol))
    for row, role in pending:
        if role == 'constraint' and Path(row.path).name == 'Cargo.toml' and any(
                row.path.split('/')[0] == package and re.search(r'(?m)^\s*' + re.escape(flag) + r'\s*=', row.text)
                for package, flag in flags):
            picks.append(row.snippet(role, 'Related Cargo feature declaration'))
    unique = {}
    for pick in picks:
        key = pick['path'], pick['line'], pick['end']
        if key in unique:
            unique[key]['reason'] += ' and ' + pick['reason']
        else:
            unique[key] = pick
    return sorted(unique.values(), key=lambda s: (s['evidence'] == 'hint', ROLES.index(s['role']),
                                        s['path'], s['line'], s['end']))


def serialize(picks, features, nav, budget):
    selected = []

    def encode():
        missing = [r for r in ROLES if not any(s['role'] == r for s in selected)]
        report = dict(snippets=selected, missing=missing, trimmed=len(picks) - len(selected),
                      navigation=nav, features=features)
        return (json.dumps(report, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')

    for item in picks:
        selected.append(item)
        if len(encode()) > budget:
            selected.pop()
            if not selected:
                raise ValueError('Budget cannot fit target and metadata')
    return encode()


def context(root, focus, candidates, source, *, budget=8192, features=(), toolchain=None, symbol=None,
            discover=()):
    if not 1 <= budget <= 24000:
        raise ValueError('Budget must be 1..24000 bytes')
    features = sorted({selector(f) for f in features})
    if discover and toolchain:
        raise ValueError('File discovery is text-only. Run workspace navigation separately.')
    target, rows, files, hashes = spans(root, focus, candidates, source, discover)
    if len(target.text) > budget:
        raise ValueError('Budget cannot fit target')
    match = DECLARATION.search(target.text)
    token = re.search(r'\b\w+\b', target.text)
    if not token:
        raise ValueError('Select a target containing an identifier')
    if symbol is None:
        symbol = match[2] if match else token[0]
    elif symbol not in re.findall(r'\w+', target.text):
        raise ValueError('Symbol must be an identifier in the focus span')
    if discover:
        rows = discover_lines(target, symbol, rows, files, discover)
    active = [row for row in rows if enabled(row, files, features)]
    queries = []
    if toolchain and match and match[2] == symbol and target.path.endswith('.rs'):
        queries = [query(target, match.start(2), method) for method in ('incoming', 'outgoing')]
        signature = target.text[match.end(2):].partition('{')[0]
        for row in active:
            trait = DECLARATION.search(row.text)
            if not trait or trait[1] != 'trait' or not row.path.endswith('.rs'):
                continue
            ref = re.search(r'\b' + re.escape(trait[2]) + r'\b', signature)
            if ref:
                definition = query(target, match.end(2) + ref.start(), 'definition')
                if definition not in queries:
                    queries.append(definition)
                queries.append(query(row, trait.start(2), 'implementation'))
    hits, nav = navigation(root, source, toolchain, features, queries, hashes, files)
    return serialize(select(target, symbol, active, hits), features, nav, budget)
