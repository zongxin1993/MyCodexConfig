# Spec Kit bridge: spec.md → contract draft

## Goal

Turn a GitHub Spec Kit feature specification (`specs/<feature>/spec.md` from
`/speckit.specify`) into a MyCodexConfig contract draft, so Spec Kit becomes an
upstream authoring surface for the quality workflow instead of a parallel one.

## Delivered

- `scripts/speckit_bridge.py` — deterministic stdlib-only converter:
  FR-nnn requirements (required/optional from MUST/SHALL vs MAY wording),
  User Stories with Independent Test and numbered Given/When/Then scenarios
  (scenario kinds classified positive/negative/boundary), one task and one
  acceptance item per item, source-bound provenance (verbatim quote + sha256),
  placeholder lane (`spec-kit`, overridable via `--lane`), approvals PENDING,
  one critical unknown forcing lane remapping, and three review warnings.
  Refuses specs without FR lines; stories without scenarios get an explicit
  fallback example that the warnings tell the planner to review.
- Registered in the `install.py` script whitelist so it ships in the runtime.
- `skills/codex-speckit-bridge/SKILL.md` — when/how to run it; explicit that
  the draft never stands in for validate_contract, clause checks or approvals.
- `tests/test_speckit_bridge.py` — 8 tests: multiline story heading regression
  (`STORY` needed `re.MULTILINE`; without it `$` never asserted inside the
  block and all stories were silently dropped), duplicate-acceptance-id
  regression (stories returned inside the requirements list made
  `build_contract` emit every story twice), optional-vs-required wording,
  provenance hash round-trip, schema shape via `workflow.schema.check`,
  `--lane` propagation, CLI behavior, install payload membership.

## Validation (this server, 2026-12-17)

`TMPDIR=/tmp`, venv `/opt/data/venvs/mcc`.

- Real fixture: Spec Kit v1.5.1 scaffold at `/tmp/sk-run`,
  `specs/001-csv-import/spec.md` (5 stories, 29 FRs) → 34 requirements, 34
  tasks, 34 acceptance items, zero duplicate ids.
- `workflow.contract.validate_contract(draft, examples policy)` reports only
  the two by-design draft blockers (PENDING approvals placeholder text and
  unresolved lane-remapping unknown), confirming the shape validates.
- `python -m unittest discover -s tests` → all OK (incl. 8 new bridge tests).

## Limitations

- Acceptance criteria for stories are composed from the first GWT scenario or
  the Independent Test sentence; they are starting points, not approved ACs.
- Key Entities / Success Criteria / Edge Cases sections are not mapped yet.
- Evals arm for the bridge (promptfoo A/B with a `plan-speckit` task) is
  follow-up work; mock lane must be validated first.
