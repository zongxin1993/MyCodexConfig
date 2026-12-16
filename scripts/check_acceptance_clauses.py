#!/usr/bin/env python3
"""Entry point; works from source or the self-contained installed runtime."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from workflow.ears import check_acceptance


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    strict = '--strict' in argv
    positional = [a for a in argv if not a.startswith('--')]
    if len(positional) != 1:
        print('usage: check_acceptance_clauses.py <contract.json|plan.json> [--strict]',
              file=sys.stderr)
        return 2
    payload = json.loads(Path(positional[0]).read_text(encoding='utf-8'))
    if 'plan' in payload:
        acceptance = payload['plan']['acceptance']
    elif 'acceptance' in payload:
        acceptance = payload['acceptance']
    else:
        acceptance = payload
    findings = check_acceptance(acceptance)
    dirty = [f for f in findings if f['issues']]
    print(json.dumps({'checked': len(findings), 'findings': findings},
                     ensure_ascii=False, indent=2))
    return 1 if (strict and dirty) else 0


if __name__ == '__main__':
    raise SystemExit(main())
