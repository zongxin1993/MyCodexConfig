# Quality Hardening Implementation Plan

> **For agentic workers:** Use codex-execution, test-driven-development and independent codex-quality-review. Keep primary checkout read-only; reuse the clean linked worktree.

**Goal:** Implement the approved research recommendations as small, measurable extensions to the existing workflow.

**Architecture:** Preserve repository-native governance, the existing portable contract format, independent review and fail-closed evidence. Add optional structured clarification, reuse real-session validation helpers for evals, and route external quality tools through explicitly approved commands. No global tool installation, new workflow orchestrator, forced model or duplicate approval.

**Tech stack:** Python 3.11+, stdlib unittest and subprocess; optional Hypothesis as a development-only dependency for generated state sequences.

**Authorization:** User requested: “开始按照你的推荐进行优化补齐，并且完成测试”. This authorizes implementation and testing, including an installer-backed local upgrade after verification. Remote publication is not part of this request.

## Requirements and tasks

- R1 / T1: Enrich requirements with optional examples, boundaries, explicit assumptions and provenance. Block unresolved critical assumptions; keep old v1 contracts accepted. Update planning guidance with EARS / example mapping, preserving native project formats. Files: requirements/contract schemas, contract validator, planning skill/reference, focused tests.
- R2 / T2: Add a small scenario-based workflow eval runner using `validate_native.call` and its paired-read/native-tool evidence. Positive and negative prompts, prompt provenance and repeatable results; do not confuse synthetic test fixtures with real model measurements. Refuse active home, shared credentials, existing fixtures and source writes. Files: eval script, scenario data, focused tests.
- R3 / T3: Add generated guard state-sequence checks and a real fault-injection probe proving approval invalidation / blocked acceptance assertions detect removed checks. Retain reproducible seeds or counterexample sequences. Optional Hypothesis must be explicit in development dependencies and CI, never installed by the user installer.
- R4 / T4: Extend verification evidence with allowlisted environment facts and lockfile hashes; detect environment changes when recorded without rejecting legacy receipts solely for missing new metadata. Add an explicit external-check adapter with meaningful counts, timeout/nonzero/missing-tool handling and no arbitrary review-text execution. Existing JSON/unittest lanes remain valid.
- R5 / T5: Document language-native static/architecture/API/model-checking integration by risk, add clean-home regression coverage to CI, and verify installed payload/skills/backup/idempotency. Heavy third-party tools remain opt-in; no claims of unexecuted lanes.
- R6 / T6 (user steering): Add explicit C/C++ workflow skill and dependency-free C++ CMake/CTest acceptance fixture with compiler/toolchain evidence, real GCC/Clang Debug/Release builds, relevant sanitizer execution when available, nonzero/missing/empty-test failure handling, and source-bound original logs. Existing business projects retain their own standards/presets/targets; do not force the fixture's flags on user code.
- R7 / T7 (user steering): Strengthen the existing Rust fixture with reproducible generated/boundary behavior tests and real isolated fault probes. Keep native fmt/build/Clippy/unit/integration/doc/release gates. Never count compiler errors or a failing baseline as a behavioral mutation kill. Expand native-language CI and installation checks; disclose cross-platform and model-driven workflow limits.

## Acceptance and review focus

- Write and observe focused failures before production changes. Test backward compatibility, malformed inputs, false-positive triggers, missing evidence, timeouts, unresolved assumptions, source/environment drift and unknown tools.
- Run all unittest tests on Python 3.12 and 3.13 with `TMPDIR=/var/tmp` (the host injects `/tmp/.git`); run generated tests with an isolated development environment; run the native Rust fixture if tools are available.
- Independently review plan and final implementation with actual baseline, changed files and original logs. Record reviewer/worker identities in chat.
- Real model evals require an independently installed staging home with isolated authorized file authentication. Run available scenarios and clearly report any model/network/auth blockers; never fabricate model-quality success from unit tests.
- Upgrade local installation only after independent acceptance; preserve current models, providers, RTK, hooks, OAuth state and existing registry. Keep raw session logs/credentials outside Git and out of deliverables.
