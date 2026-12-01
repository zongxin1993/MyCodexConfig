# Quality hardening validation — 2026-12-01

Baseline: `43a666f290c2f9fad495f2b6e6c69030f3e897dd`. Implementation branch: `codex/quality-hardening-20261201`, in the existing isolated linked worktree. The primary source checkout was not edited. Runtime remains Python 3.11+ standard library; Hypothesis is a pinned, isolated development dependency.

## Implemented scope

- Optional portable requirement clarification: conditions, trigger/response, examples, assumption provenance and explicit critical-unknown blocking. Native repositories keep their existing formats. Legacy v1 contracts remain accepted.
- Ten Chinese/English activation scenarios, read-only real CLI evaluator, private source/session/prompt evidence and explicit manual-semantic-review boundary. Both legacy paired read receipts and current completed native command receipts require the full installed skill output. Failed/malformed quality results cannot prove successful activation; negative controls reject even an attempted quality call.
- Generated guard event sequences with an independent simplified approval model; scoped fault probes for approval invalidation and the final completed-test prerequisite.
- Explicit command-exit adapter for approved lint/build/architecture checks, and bounded allowlisted execution-environment metadata with legacy compatibility. No fabricated test-case counts, arbitrary review-text execution, global tool installation or full-environment dumps.
- Installed evaluator/helper/scenarios, verification selection references, Ubuntu/macOS CI matrix and separate development-only generated/mutation lane.

## Actual checks

| Check | Observed result |
| --- | --- |
| Baseline stdlib suite, Python 3.12 | 114 tests passed |
| General-hardening stdlib suite, Python 3.12.12 | 145 tests passed |
| General-hardening stdlib suite, Python 3.13.12 | 145 tests passed |
| Hypothesis event sequence check | 25 fixed-seed examples passed; seed 20261201; 13.505 s |
| Guard fault probes | 2 clean baselines; 2 mutants killed by relevant assertions; no skips/errors |
| Native Rust fixture | 6 checks passed, including build/Clippy/tests/release tests; fixture source unchanged |
| Real CLI activation eval | 10 unique real sessions: 6 positives and 4 negatives passed; source unchanged |
| Final scorer revalidation | All 10 retained real results passed the final predicate and reconstructed native read receipts |
| Installer tests | Self-contained installed evaluator, user model/hooks/auth preservation and unchanged second install passed |
| Source whitespace | `git diff --check` passed |

Commands:

```sh
python3.12 -m unittest discover -s tests -v
python3.13 -m unittest discover -s tests -v
python -m unittest discover -s checks -p test_guard_properties.py -v
python scripts/check_guard_mutations.py
python3.12 scripts/check_rust_fixture.py --root examples/rust-reservation --evidence /absolute/path/to/new-private-evidence
python3.12 scripts/evaluate_workflow.py --home /absolute/path/to/independent-staging-home --fixture /absolute/path/to/new-private-eval
```

The local host injects a `/tmp/.git` marker. Authorized runs used writable `TMPDIR=/var/tmp`; unprivileged attempts fell back to `/tmp` and produced unrelated ancestor-discovery failures. Those attempts were retained, not counted as passes.

## Failures found and repaired

- New fields/adapters were exercised with failing tests before implementation; old contract and receipt fixtures were retained.
- The installed CLI no longer accepts `--trust`; real-session helper now uses supported `--skip-git-repo-check`, without bypassing the filesystem sandbox or hook trust.
- Setting `mcp_servers.context7.enabled=false` when Context7 was absent created an invalid transport table. The override is now added only for an existing server.
- The CLI emits native `CommandExecution` receipts through a code-tool wrapper. The old read scorer missed an actual successful complete skill read; the parser now accepts the engine's completed read/path/output record and rejects failures, wrong paths and truncated output.
- Independent finding HCR-1: malformed started-receipt JSON could escape validation as `AttributeError`. Added strict shape, bound-identity and marker-type checks; `null`, list and partial-object regressions now return blocking validation errors. Independently re-reviewed as resolved.

## Evidence and limitations

Raw logs, staging auth and model transcripts are not in Git. The user explicitly authorized a protected independent auth copy for live testing. It was removed after the sessions; active credentials were not replaced. The live process imported an earlier scoring helper before final result validation was tightened. The original summary was preserved; a separate explicitly post-hoc report revalidated all actual results with final scorer and raw trace hashes. This is not represented as a second model run.

Independent review identities: `/root/hardening_plan_review` (plan), `/root/hardening_code_review` (runtime/schema/installation), `/root/hardening_evidence_review` (test/eval evidence). Implementation workers: `/root/requirements_hardening`, `/root/workflow_evals`, `/root/generated_guard_checks`, with integration and environment work by `/root`.

The live eval measures activation and false triggers, not general semantic correctness. Manual inspection found one boundary response bundled several related clarification points despite the one-question prompt; uniform one-question compliance is not certified. Complete real implementation/review/repair sessions, Desktop execution, macOS and Python 3.11 were not rerun locally. The expanded CI configuration is provided but has not been executed remotely in this task.

Environment fingerprints are partial and local receipts are mutable: legacy compatibility cannot authenticate an actor who rewrites both markers and receipts. Compiler/image/dependency completeness requires repository-specific evidence. Heavy static, architecture, API, semantic-navigation and formal-verification tools remain opt-in and were not claimed as executed.

## C++ and Rust native extension

The user explicitly requested C++ and Rust verification in addition to the Python configuration harness. Added `codex-cpp-workflow`, installed native helpers and routed C++ work through its self-contained instructions. The source checkout contains all native fixtures and original build commands. These are actual compiled-language checks, not mocked Python proof of C++/Rust correctness.

| Native lane | Actual result |
| --- | --- |
| GCC 11.4 CMake/CTest | Debug and Release passed; 7 boundary + 10000 generated inputs per profile |
| Clang 14 CMake/CTest | Debug and Release passed; same behavior checks |
| C++ boundary fault probes | Reject-exact / accept-zero mutants compiled then failed runtime checks in both profiles for both compilers |
| GCC ASan + UBSan | Debug and Release executed and passed; 3 compiled faults killed per profile, including signed overflow |
| Clang ASan + UBSan | Earlier Debug runtime failed (SegFault); Release passed. Failure retained, no full Clang sanitizer PASS claimed |
| Rust native gates | fmt, build, Clippy, debug/integration, doc and release checks passed; actual nonempty test counts 5 / 1 / 5 |
| Rust generated behavior | 100 boundary pairs and 4096 reproducible generated pairs plus zero/equal invariants passed in debug/release; independent u64 oracle |
| Rust fault probes | Zero-request precedence and exact-depletion faults compiled, then failed assertions; original source unchanged |
| Complete final Python harness | Python 3.12 and 3.13 each passed 160 tests |
| C++ skill package | Official quick_validate.py passed in private development environment with PyYAML 6.0.4; installation includes 8 skills and native helpers |

Independent extension plan reviewer `/root/hardening_plan_review` approved R6/R7. Extension code/evidence reviews `/root/hardening_code_review` and `/root/hardening_evidence_review` found and closed two issues: recoverable UBSan diagnostics could exit zero (HCR-2 / EC-1), and C++ review routing referenced a nonexistent supporting file (HCR-3 / EC-2).

The UBSan issue was reproduced natively: the old helper reported PASS while a direct run emitted signed-overflow diagnostics and exited 0. The fix makes sanitizer errors fatal (`-fno-sanitize-recover=all`), retains verbose CTest output, rejects diagnostics even on zero exits and adds the compiled signed-overflow probe. Final native receipts match current fixture bytes. The C++ review now points to its actual self-contained skill instructions. Both fixes were independently accepted.

MSVC, macOS native runs, Rust MSRV/cross-target/concurrency/unsafe proofs and model-driven C++/Rust end-to-end implementation sessions remain unverified. Passing a bundled fixture never certifies another business repository. Original Clang sanitizer runtime failures are retained separately from the successful GCC sanitizer lane; no detector was silently disabled. CI now provides GCC/Clang native, GCC sanitizer and Rust fault-probe jobs, but remote CI has not run for this local branch.

Final local deployment: release `ab8a99513ddba5aa9e86`, eight installed skills, verified release manifest and self-contained evaluator/C++/Rust helper CLIs. The installer created a backup; a second install returned `UNCHANGED`. User model/provider configuration, hooks, active authentication and existing project registry were hash/structure checked and preserved. Active clients were not restarted; new sessions should load the new release. No remote publication was requested for this change.
