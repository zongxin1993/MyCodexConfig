# vNext incremental engineering plan

> **For agentic workers:** Use superpowers:subagent-driven-development or executing-plans. Preserve original test logs and independent review findings.

**Goal:** Implement the three improvements authorized by the user's “按照计划执行”: requirement provenance/change traceability, multilingual architecture checks, and real coding-task evaluation.

**Architecture:** Extend the existing standard-library runtime and installed helpers. Repository-native projects retain their own governance; optional portable schema extensions remain backwards compatible. Reuse native build/test tools instead of adding an orchestration service or a generic rule language.

**Tech Stack:** Python 3.11+ stdlib, existing Codex CLI, Cargo metadata, CMake File API, unittest, native C++/Rust fixtures.

**Spec:** User-approved audit recommendation in this conversation (2026-12-01). This plan records implementation choices, not a new approval request.

## Global constraints

- Baseline: 657285649477a07d1fdc8630fd310e8830b35485; existing linked worktree `work/linux-path-compat`; primary checkout read-only.
- No provider/model changes, new services, automatic third-party installations, global hooks, active-client restarts, or remote publication.
- Existing contracts and receipts remain valid. New optional fields must affect semantic identity when they change requirements.
- Missing tools, stale evidence, empty discovery, timeouts, build failures and malformed input cannot become PASS.
- A source quote/hash records provenance and integrity, not authenticity or approval. IDs and test links alone do not establish semantic correctness.
- Only synthetic private fixtures may be modified by live model evaluations. Previous explicit authorization covers protected independent credential copies for real evaluations; never commit credentials/transcripts, remove the copy after use.
- Existing native project formats remain authoritative; portable additions are not imposed on business repositories.

## Review focus

- Legacy contract acceptance versus new-field validation and semantic identity invalidation.
- Changed/removed requirements, unknown references, duplicate mappings, skipped tests and aggregate lane PASS falsely presented as individual AC coverage.
- Rust feature/target-dependent graphs and CMake target graphs do not prove module calls or runtime architecture.
- Real CLI failure, missing tools, mutated evaluator tests, empty test execution, and model self-reported success must fail evaluation.
- Fixture-only scripted approvals are not real user approval or host trust; a successful fixture is not a production project certification.

## Task 1 — requirement source and delta traceability

Owner: fresh implementation worker; files `workflow/traceability.py`, requirements/contract schemas, `tests/test_traceability.py` and requirements-specific tests. Do not edit other workers' files.

- [x] Add failing tests for optional structured original-source quote/integrity and distinct interpreted intent/non-goals/forbidden changes; legacy remains accepted.
- [x] Implement minimal backwards-compatible fields in both duplicated requirement schemas, with semantic validation in the existing contract path where required.
- [x] Implement a read-only JSON report/CLI comparing baseline and current requirements by stable ID (added/modified/removed), and showing existing REQ→TASK→AC→lane links.
- [x] Accept optional explicit per-test result mapping only with strict IDs/counts/status/source/run binding. Show aggregate-only/unknown coverage honestly; do not manufacture per-AC PASS from a passing lane.
- [x] Test stale/malformed/unknown/duplicate mappings, confirmed-source claims versus approval, and changes invalidating IDs. Preserve red/green logs.

## Task 2 — native multilingual architecture checks

Owner: fresh implementation worker; files `workflow/architecture.py`, `scripts/check_architecture.py`, `tests/test_architecture.py`, small architecture fixtures if necessary.

- [x] Write failing tests for forbidden dependencies, positive controls, malformed graph/rules, empty inputs and bounded baseline differences.
- [x] Reuse existing Python import checker. Add Rust Cargo workspace dependency extraction and CMake File API target dependency extraction; use actual selected native graph data, not regex pretending to be semantic analysis.
- [x] Support a small explicit JSON forbidden-edge policy and graph baseline comparison. Report new versus pre-existing violations without automatically waiving debt.
- [x] Record actual graph scope/configuration/provenance and retain original tool logs. Missing commands, malformed/no graph, unknown configured targets, nonzero and timeout fail closed.
- [x] Run actual offline Rust and CMake graph checks on positive and intentionally forbidden dependency fixtures; C++ build and Rust compilation confirm fixture validity. Preserve language/configuration limitations.

## Task 3 — real Python/C++/Rust coding-task evaluations

Owner: fresh implementation worker; files `scripts/evaluate_engineering.py`, `tests/test_engineering_evals.py`, benchmark fixture assets under `examples/engineering-evals/` as needed. Reuse `scripts/validate_native.py` call/session/staging guards.

- [x] Write failing tests for scenario selection, actual-session identity, external test result classification and protected-oracle/source changes.
- [x] Implement isolated scenarios for each language in this exact order: approved synthetic requirement/plan → real model implementation → evaluator oracle PASS → deliberately injected behavioral fault → successful build and relevant oracle assertion FAIL → independent read-only review of the mutated bytes returning BLOCKED → same-worker repair → evaluator oracle PASS → independent re-review of the repaired bytes returning PASS. A compile error/timeout cannot stand in for fault detection; record real worker/reviewer identities and bind each review to the checked bytes.
- [x] Check a real nonempty oracle suite after implementation and repair; never trust model prose or model-authored tests alone. Detect changes to evaluator-owned inputs and snapshots between acceptance/review. Keep session IDs, raw logs and tool versions private.
- [x] Add unprompted ambiguity/conflict scenarios or separate explicit semantic-review output; no keyword-based semantic PASS and no misleading comparison/percentage claims.
- [x] Run at least one actual complete scenario per Python/C++/Rust using isolated approved credentials; preserve failures and report actual limits. No A/B improvement claims without controlled repeated experiments.

## Task 4 — integration, native verification, independent review and local delivery

Owner: root coordinator. Files installer helper allowlist, skill references, README, CI and validation report.

- [x] Independent plan review before implementation; record actual agent identities and review findings here.
- [x] Ship helpers self-contained, update current skills rather than creating overlapping new skills. Add focused CI checks with original outputs.
- [x] Run stdlib suite on available supported Python versions, new language-native architecture and behavioral checks, existing generated/mutation lanes affected by integration, isolated installation/idempotency and installed CLI smoke checks.
- [x] Independent source and evidence review; repair confirmed findings, rerun affected checks and independently re-review.
- [x] Produce a truthful validation report and reviewable patch; deploy locally using the existing backup-first installer only after checks pass. Preserve model/provider/hooks/auth/registry and don't restart clients.

## Execution record

- Planning/execution coordinator: `/root`.
- Plan reviewer: `/root/vnext_plan_review`; PLAN-1 (earlier coordinator label VP-1) requires explicit assertion-kill and BLOCKED-before-repair sequence, incorporated above.
- Implementation choices are scoped to the approved three priorities; Serena, dashboards, formal verification and a new generic policy engine are deferred candidates, not part of this change.

- Final deterministic verification: Python 3.12/3.13 each 196 tests; native architecture executed on 3.12 (zero skips).
- Fresh real CLI coding/review/repair evaluation: Python/C++/Rust all passed; private credentials removed.
- Source/evidence reviews: traceability, architecture, evaluator and whole-change reviewers; PLAN-1, VA-1/VA-2, EE-1/EE-2/EE-3 closed.
