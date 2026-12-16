# Promptfoo-based Workflow Evals — 2026-12-16

Third-party eval harness (Promptfoo) comparing plain Codex CLI against Codex
with MyCodexConfig skills, plus a hermetic CI lane. Advisory: evals never
change repository gate semantics.

## Why Promptfoo

- Custom JS/Python/exec providers wrap a real coding harness (`codex exec`)
  under test; deterministic assertions first, model-graded only if needed.
- Ships coding-agent red-team plugins (`coding-agent:*`) aligning with the
  threat-modeling review lens; future lane, not enabled here.
- Alternatives considered: Inspect AI (strongest agent-trajectory tool, but
  its Docker sandbox is unavailable on this host), DeepEval (LLM-output
  centric, weak agent-trajectory support). Both remain viable later.

## Layout

- `evals/fixtures/<task>/` — tiny stdlib fixtures: `plan-csv`, `plan-vague`
  (planning lane), `review-lens` (review lane: planted path traversal).
- `evals/prompts.txt` — identical neutral prompts for every arm; the skill
  effect must come from the installed workflow, not prompt leakage.
- `evals/provider_codex.mjs` — promptfoo custom provider: fresh fixture
  workspace + fresh `CODEX_HOME` per run; `variant: mcc` installs repo skills,
  `baseline` leaves the skills home empty; `mock: true` routes to
  `mock_agent.py`.
- `evals/mock_agent.py` — deterministic good/bad artifacts for CI (no model).
- `evals/grade.py` — deterministic Python grader implementing promptfoo's
  `get_assert`: plan shape (0.3) + EARS clause cleanliness via
  `workflow.ears` (0.4) + pattern coverage / measurability (0.2) + format
  (0.1); review lane scores traversal/severity/boundary/location findings.
  Pass threshold 0.7.
- `evals/promptfooconfig.mock.yaml` — offline separation lane (CI push).
- `evals/promptfooconfig.yaml` — real A/B lane (dispatch).
- `evals/check_separation.py` / `evals/check_ab.py` — CI gates.
- `.github/workflows/evals.yml` — `mock-separation` on every push (no
  secrets); `real-ab` on dispatch with `EVAL_BASE_URL` / `EVAL_BRIDGE_KEY`
  secrets; regression gate `mcc >= baseline` (optional `--strict-delta`).

## Endpoint notes

Codex >= 0.128 removed `wire_api = "chat"`; chat-only OpenAI-compatible
endpoints need a Responses->Chat bridge (LiteLLM locally). GitHub-hosted
runners allow unprivileged user namespaces, so the Codex sandbox works there
without `--sandbox danger-full-access` adjustments on this host.

## Validation

- Mock lane: mock-good 3/3 pass, mock-bad 0/3 pass; `check_separation.py` exit 0.
- Real A/B (local, strata model via LiteLLM bridge): see table appended below.

### Real A/B results (2026-12-16, n=1 per cell, strata qwen3.8 model, serial)

| task | baseline | mcc | note |
| --- | --- | --- | --- |
| plan-csv | 0.136 (fail) | 0.80 (pass) | plain Codex emitted an invalid plan shape; MCC satisfied schema + clause cleanliness |
| plan-vague | 0.99 | 1.00 | both arms quantified the vague request on this model |
| review-lens | 0.80 | 0.80 | both found traversal/severity/location; neither used explicit trust-boundary wording |
| mean | 0.642 | 0.867 | `check_ab.py` gate `mcc >= baseline` passes |
| mean latency | 366 s | 539 s | MCC skills add turns; the workflow trades wall-clock for plan validity |

Known follow-ups: `workflow.ears.classify` matches English connectives only, so
Chinese clauses collapse to `ubiquitous` and the pattern-coverage component
under-scores MCC (visible in plan-csv); add Chinese EARS keywords (当…时 /
若…则 / 在…状态下). Single-run cells carry n=1 noise; use repeated dispatches
for promotion decisions.
