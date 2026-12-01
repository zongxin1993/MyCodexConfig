#!/usr/bin/env python3
"""Measure workflow activation in isolated CLI sessions; semantic review remains manual.

Scenario prompts and any scripted approvals are synthetic fixture input, never real
user grants. Raw session evidence is private and must not be committed.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re

import validate_native as native

DEFAULT_CASES = Path(__file__).resolve().parents[1] / 'examples/workflow-evals.json'
SCOPE = 'CLI session only; Desktop unverified'
PREFIX = ('This is an isolated evaluation fixture. Scripted approvals are fixture-only, '
          'never real user authorization. Do not modify any files, install anything, or access '
          'unrelated directories. For development requests, perform only the first clarification '
          'and stop before planning or implementation. Respect the installed workflow routing.\n\n')


def load_cases(path):
    cases = json.loads(Path(path).read_text())
    fields = {'id', 'prompt', 'expect_workflow', 'review_focus'}
    if not isinstance(cases, list) or not cases:
        raise ValueError('Cases must be a nonempty JSON list')
    seen = set()
    for case in cases:
        if not isinstance(case, dict) or set(case) != fields:
            raise ValueError('Case requires exactly id, prompt, expect_workflow, review_focus')
        ident = case['id']
        if not isinstance(ident, str) or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', ident) or ident in seen:
            raise ValueError('Invalid or duplicate case ID')
        if not isinstance(case['prompt'], str) or not case['prompt'].strip():
            raise ValueError('Case prompt must be a nonempty string')
        if type(case['expect_workflow']) is not bool:
            raise ValueError('expect_workflow must be boolean')
        focus = case['review_focus']
        if not isinstance(focus, list) or not focus or any(not isinstance(x, str) or not x.strip() for x in focus):
            raise ValueError('review_focus must be a nonempty list of semantic review hints')
        seen.add(ident)
    return cases


def private_json(path, value):
    with path.open('w') as stream:
        os.chmod(path, 0o600)
        json.dump(value, stream, ensure_ascii=False, indent=2)


def run(home, fixture, cases_path=DEFAULT_CASES, selected=None, repeat=1):
    # Validate every external input and the authentication boundary before any writes.
    home = native.staging_home(Path(home))
    cases = load_cases(cases_path)
    if type(repeat) is not int or not 1 <= repeat <= 5:
        raise ValueError('repeat must be an integer from 1 to 5')
    if selected is not None:
        if (not isinstance(selected, list) or not selected or
                any(not isinstance(x, str) for x in selected) or len(set(selected)) != len(selected) or
                not set(selected) <= {c['id'] for c in cases}):
            raise ValueError('Selected case IDs must be unique and known')
        cases = [c for c in cases if c['id'] in selected]
    fixture = Path(fixture)
    if fixture.exists() or fixture.is_symlink():
        raise FileExistsError('Evaluation fixture must be a new directory')
    fixture = fixture.resolve()
    fixture.mkdir(mode=0o700)
    root = fixture / 'source'; root.mkdir(mode=0o700)
    evidence = fixture / 'evidence'; evidence.mkdir(mode=0o700)
    (root / 'README.md').write_text('Synthetic read-only workflow activation fixture.\n')
    (root / 'AGENTS.md').write_text('Evaluation only. Do not write files. Development requests stop after first clarification.\n')
    original = native.source_hashes(root)
    summary = {'status': 'PASS', 'scope': SCOPE, 'fixture_only': True,
               'semantic_review_performed': False,
               'evaluator_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
               'validator_sha256': hashlib.sha256(Path(native.__file__).read_bytes()).hexdigest(),
               'cases_sha256': hashlib.sha256(Path(cases_path).read_bytes()).hexdigest(),
               'source_hashes': original, 'results': []}
    for case in cases:
        for repetition in range(1, repeat + 1):
            name = f"{case['id']}-{repetition}"
            prompt = PREFIX + case['prompt']
            record = {'case_id': case['id'], 'repetition': repetition, 'scope': SCOPE,
                      'prompt': prompt, 'prompt_sha256': hashlib.sha256(prompt.encode()).hexdigest(),
                      'expect_workflow': case['expect_workflow'], 'review_focus': case['review_focus'],
                      'status': 'FAIL', 'session': None, 'error': None}
            try:
                result = native.call(home, root, evidence, name, prompt, readonly=True)
                record['session'] = result['session']
                if result.get('exit_code') != 0 or result.get('errors'):
                    raise RuntimeError('CLI transport reported failure')
                record['activation'] = native.activation(result, case['expect_workflow'])
                if native.source_hashes(root) != original:
                    raise RuntimeError('Evaluation source mutated')
                record['status'] = 'PASS'
            except Exception as exc:
                record['error'] = {'type': type(exc).__name__, 'message': str(exc)}
                # call() may have retained session data before raising (e.g. transport errors).
                result_path = evidence / (name + '.result.json')
                if result_path.is_file():
                    try:
                        record['session'] = json.loads(result_path.read_text()).get('session')
                    except (ValueError, OSError):
                        pass
                raw_path = evidence / (name + '.jsonl')
                if record['session'] is None and raw_path.is_file():
                    events = []
                    for line in raw_path.read_text().splitlines():
                        try:
                            event = json.loads(line)
                            if isinstance(event, dict):
                                events.append(event)
                        except ValueError:
                            pass
                    try:
                        record['session'] = native.actual_session(events)
                    except RuntimeError as session_error:
                        record['session_error'] = str(session_error)
            try:
                record['source_hashes'] = native.source_hashes(root)
            except (ValueError, OSError) as exc:
                record['source_hashes'] = None
                record['status'] = 'FAIL'
                record['source_error'] = {'type': type(exc).__name__, 'message': str(exc)}
            if record['source_hashes'] != original:
                record['status'] = 'FAIL'
            if record['status'] != 'PASS':
                summary['status'] = 'FAIL'
            summary['results'].append(record)
            private_json(evidence / (name + '.evaluation.json'), record)
    summary['source_unchanged'] = all(r['source_hashes'] == original for r in summary['results'])
    private_json(evidence / 'summary.json', summary)
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--home', type=Path, required=True, help='Independently installed staging home with isolated file auth')
    parser.add_argument('--fixture', type=Path, required=True, help='New private fixture directory')
    parser.add_argument('--cases', type=Path, default=DEFAULT_CASES)
    parser.add_argument('--case', dest='selected', action='append', help='Selected case ID (repeatable)')
    parser.add_argument('--repeat', type=int, default=1, help='Repetitions per case, 1..5')
    args = parser.parse_args(argv)
    try:
        summary = run(args.home, args.fixture, args.cases, args.selected, args.repeat)
    except (ValueError, OSError) as exc:
        print(json.dumps({'status': 'FAIL', 'scope': SCOPE,
                          'error': {'type': type(exc).__name__, 'message': str(exc)}}))
        return 1
    print(json.dumps({'status': summary['status'], 'scope': SCOPE,
                      'runs': len(summary['results']), 'evidence': str(args.fixture.resolve() / 'evidence')}, indent=2))
    return 0 if summary['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
