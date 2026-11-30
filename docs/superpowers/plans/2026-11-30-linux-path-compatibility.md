# Linux Path Compatibility Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans for inline execution and codex-quality-review for independent review.

**Goal:** Make path validation and its regressions work on Linux machines with or without an existing Codex configuration directory.

**Architecture:** Create a real, unrelated Git repository in the test fixture instead of assuming `/private/tmp` exists. Reject the active home before requiring a staging `.codex` directory to exist. Preserve guard identity checks and repository discovery.

**Tech Stack:** Python 3.11+, standard-library unittest, Git.

**Spec:** User request: fix Linux path compatibility, then submit to the remote default branch (`master`).

## Requirements and acceptance

- R1: Binding an unrelated existing Git repository raises the repository-mismatch error and leaves guard state unchanged.
- R2: Binding a nonexistent path through the CLI exits 2 with `BLOCKED` and leaves guard state unchanged.
- R3: Preserve the guard's existing fail-closed behavior and all repository discovery rules.
- R4: Reject the active home with `ValueError` even when its `.codex` directory does not exist; continue requiring an existing `.codex` directory for isolated staging.

## Task: Portable guard path regression

- [x] Reproduce the old `/private/tmp` failure on Linux.
- [x] In `tests/test_guard.py`, replace the hardcoded directory with an initialized fixture repository and assert R1.
- [x] Add a real subprocess CLI regression for R2.
- [x] Run targeted guard tests and the full unittest suite on available stable Python 3.12 and 3.13.
- [x] Independently review the guard diff and original test logs, then publish to `master` with a checked expected parent SHA.
- [x] Reproduce clean-runner CI failure; add regressions and fix `scripts/validate_native.py:staging_home` to check active-home identity before strict existence.
- [ ] Revalidate and independently review the follow-up, then publish and inspect CI.

## Review focus and environment

- A foreign repository must be rejected for repository identity, not merely because it is missing or lacks Git metadata.
- Missing paths must remain blocked without persisting a worktree or other state change.
- Test temporary directories must have no enclosing Git repository; this host injects `/tmp/.git`, so validation uses `TMPDIR=/var/tmp`.
- Linux is available locally; macOS execution and Python 3.11 stable are not available locally. Existing Ubuntu CI covers Python 3.11–3.13.
- No dependencies, user configuration, hooks, credentials, or installed runtime changes are part of this patch.

## Validation record

- Baseline `c9c19d97af37c0d2227835f3c69fa421cfa0db67`: 111 tests, one Linux error from the hardcoded `/private/tmp` path with `TMPDIR=/var/tmp`.
- `TMPDIR=/var/tmp python3.12 -m unittest discover -s tests -v`: 112 tests passed (Python 3.12.12).
- `TMPDIR=/var/tmp python3.13 -m unittest discover -s tests -v`: 112 tests passed (Python 3.13.12).
- Mutation check: bypassing `valid_root`'s common-repository check causes the strengthened foreign-repository regression to fail on the wrong rejection reason.
- Independent plan reviewer: `/root/linux_plan_review`, no blocking findings. Final implementation review and remote publication are recorded in the delivery chat.
- Initial commit `ac8101577bf41475474fb829f29399bb77a5feb2` fixed the foreign-repository test. GitHub CI then exposed a previously masked assumption in `test_active_home_refused`: the clean runner has no `/home/runner/.codex`.
- The follow-up adds a controlled missing-directory active-home regression (observed failing before the fix), plus missing/existing isolated staging checks. Python and Rust validation share this helper; strict staging existence and credential isolation remain required.
- Follow-up: `TMPDIR=/var/tmp python3.12 -m unittest discover -s tests -v` and the same command with `python3.13` each passed all 114 tests.
