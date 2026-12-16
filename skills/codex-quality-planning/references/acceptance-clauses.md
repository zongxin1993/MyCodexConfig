# Acceptance Clause Shapes (EARS-inspired)

Use one of five shapes when writing `plan.acceptance[].criterion`. Each shape
names its trigger explicitly so a later reviewer can test exactly what is
claimed. Chinese clauses keep the same structure; keep the obligation word
(应/必须/须) and a concrete observable outcome.

| Shape | Skeleton | Example |
| --- | --- | --- |
| Ubiquitous | `<system> shall <outcome>` | The parser shall reject NUL bytes. |
| Event | `When <trigger>, <system> shall <outcome>` | When an upload exceeds 50 MB, the server shall return HTTP 413. |
| State | `While <state>, <system> shall <outcome>` | While the cache is warming, the gateway shall queue requests. |
| Unwanted | `If <condition>, then <system> shall <outcome>` | If the token is expired, then the client shall refuse the request. |
| Optional | `Where <feature>, <system> shall <outcome>` | Where the feature flag is on, the app shall emit audit logs. |

## Vague predicates

Words such as fast, robust, user-friendly, efficient, seamless, 尽量, 高效,
友好 are acceptable only next to a measurable bound (numbers, thresholds,
timeouts, exit codes, sizes). `The import shall be fast.` is an advisory
finding; `The import shall finish within 2 seconds on 10k rows.` is clean.

## Self-check before asking for plan approval

```sh
python3 scripts/check_acceptance_clauses.py <contract.json|plan.json> --strict
```

Default mode prints the report and always exits 0; `--strict` turns any
advisory into a failing exit so a planning loop can iterate until clean. The
report is advisory and never replaces `validate_contract`, approvals, or real
test evidence.
