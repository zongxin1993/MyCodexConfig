# Acceptance Clause Checker (EARS-inspired) — 2026-12-16

Additive, advisory enrichment to the planning lane plus a new review-lens
resource. No change to blocking gate semantics (`validate_contract` unchanged).

## Changes

- `workflow/ears.py` — classify acceptance criteria into the five EARS shapes
  (ubiquitous/event/state/unwanted/optional + choice fallback) and flag vague
  predicates without measurable bounds; English and Chinese clause support.
- `scripts/check_acceptance_clauses.py` — CLI report over `contract.json` or
  `plan.json`; default exit 0 (advisory), `--strict` fails on any dirty item
  so a planning loop can iterate to clean.
- `skills/codex-quality-planning/references/acceptance-clauses.md` — shape
  table, vague-predicate rule, self-check loop; wired from the skill.
- `resources/review/threat-modeling.md` — trust-boundary review lens
  (incl. prompt-injection-into-tools); registered as
  `quality_resource(name="review/threat-modeling")` via `REVIEW_GUIDES` in
  `workflow/runtime.py`; wired from `codex-quality-review`.
- `install.py` — ship the new checker script in the payload.
- `tests/test_ears.py`, extended `tests/test_quality_runtime.py`.

## Validation (Linux, Python 3.14, TMPDIR=/tmp, RUSTUP_TOOLCHAIN=1.99.1)

- `python -m unittest discover -s tests` → 325 tests OK (2 skipped).
- `checks/test_guard_properties.py` OK; `scripts/check_guard_mutations.py` OK.
- Payload contains `workflow/ears.py`, `scripts/check_acceptance_clauses.py`,
  `resources/review/threat-modeling.md`.
- Real Codex CLI 0.178 (`codex exec`, model routed via a local LiteLLM bridge
  to a self-hosted OpenAI-compatible endpoint) produced an 8-item EARS plan,
  ran `check_acceptance_clauses.py --strict` (first pass exit 1, one advisory:
  missing normative verb), revised, re-ran to exit 0; independently
  re-verified clean. Session rollout retained under
  `$CODEX_HOME/sessions/2026-12-16/`.

## Notes

- `TMPDIR` must not sit under a HOME that contains `AGENTS.md`: the
  repository-native onboarding test expects no authority files in parents.
- Advisory only: a green report never substitutes for `validate_contract`,
  approvals or real evidence.
