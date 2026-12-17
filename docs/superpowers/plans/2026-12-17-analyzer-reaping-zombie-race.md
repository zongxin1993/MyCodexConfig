# Fix process-group reaping false leak in rust semantic-evidence negative controls

## Problem

CI run 49940732127 (`tests` @ `751f12b`) failed only in
`rust-semantic-evidence (navigation)`:

```json
{"status": "BLOCKED", "reason": "timeout did not demonstrate native process
 cleanup; analyzer-timeout did not prove analyzer failure and cleanup;
 analyzer-exit did not prove analyzer failure and cleanup"}
```

The negative-control rows showed `process_group_reaped: false` even though the
analyzer was provably killed (`exit_code: -9` / `-15`). All three reap checks
funnel into `workflow.rust_lsp.process_group_alive`, which used
`os.killpg(pid, 0)`.

## Root cause

`kill(pgid, 0)` succeeds for zombie group members. The negative controls
SIGKILL the whole process group of a `bwrap --unshare-pid` sandbox. Killing the
sandbox leader destroys its PID namespace; the inner `rust-analyzer`/`rustc`
then lingers as an unreaped zombie (its parent died; reparenting to a runner
subreaper that is not waiting takes time) while still holding the leader's
pgid. During that window `kill(pgid, 0)` succeeds and the lane falsely reports
a native process leak. The positive paths never hit this because there bwrap
exits normally and reaps its child before dying.

## Fix

`workflow/rust_lsp.py`:

- `process_group_members(pid)` — on Linux scans `/proc/*/stat` for members of
  the group and ignores state `Z` (a zombie cannot execute code; cleanup is
  already proven); falls back to `kill(pgid, 0)` where `/proc` is absent.
- `process_group_alive(pid, grace_seconds=0.5)` — re-scans every 20 ms within
  a short grace window so an in-flight SIGKILL finishes delivering before a
  group is declared leaked. Genuine leaks (live members) still fail.

All call sites (`workflow/rust_navigation.py` timeout/readiness paths and
`scripts/check_rust_semantic_evidence.py` lifecycle controls) import this
function, so the CI gate semantics are unchanged — strictly less flaky, not
weaker.

## Regression tests

`tests/test_rust_navigation.py` → `ProcessGroupReapingTests` (Linux-only,
`/proc` scan required): reaped group not alive; **unreaped zombie member not
alive** (the exact CI race); live member alive and detected.

## Validation (this server, 2026-12-17)

Environment: `/opt/data/mcc-work`, venv `/opt/data/venvs/mcc`,
`TMPDIR=/tmp`, `RUSTUP_TOOLCHAIN=1.99.1`.

- `python -m unittest discover -s tests` → 328 tests, OK (skipped=2)
- `python -m unittest discover -s checks -p test_guard_properties.py` → OK
- `python scripts/check_guard_mutations.py` → exit 0
- `python -m unittest tests.test_engineering_evals` with `RUSTUP_TOOLCHAIN`
  set → OK (without it the rust oracle tests fail with `INVALID`; pre-existing
  env constraint of this server, not related to this change)

## Limitations

- The full `navigation` lane cannot be executed on this server (kernel
  forbids unprivileged user namespaces → bwrap), so end-to-end proof happens
  on the GitHub runner via this push.
- macOS keeps the `kill(pgid, 0)` fallback (`/proc` absent); a reparented
  zombie would still read alive there until the grace window expires.
