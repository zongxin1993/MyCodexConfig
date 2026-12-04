---
name: codex-rust-workflow
description: "Use for Rust planning, Cargo implementation/verification, and code review in Codex; choose the repository toolchain, features, native gates and semantic acceptance cases."
---
Managed-By: MyCodexConfig

# Rust engineering

Read Cargo.toml (workspace and affected packages), rust-toolchain.toml/rust-toolchain, Cargo.lock, CI and repository rules before choosing checks. Record the actual toolchain, edition, rust-version/MSRV, affected packages, features and targets. Do not upgrade dependencies/toolchains, regenerate a lockfile or enable every feature just to obtain a green check. Missing tools/components are a missing lane; obtain authorized provisioning or report the limitation.

For planning/implementation read references/cargo-gates.md. Map each approved requirement to a behavior test, including relevant invalid input, boundary, error and recovery cases. Keep verification in the isolated worktree; use the repository's wrapper/container when required. The command examples are a fallback for a small dependency-free fixture, not a replacement for project policy.

For definitions, references and trait implementations in saved Rust files, use
`python3.11 @RUNTIME@/tools.py rust-navigation --root <worktree> --workspace <relative-workspace> --toolchain <absolute-toolchain> --queries <json-array>`.
Each query supplies `method` (`definition`, `references` or `implementation`),
`path` relative to the worktree, and zero-based `line` and `character` in Unicode
code points. Match the task's `--feature` and `--target` settings. If isolation
or loading fails, report the returned status and fall back to source inspection.

For project Cargo evidence, use `python3.11 @RUNTIME@/workflow/rust_evidence.py --mode cargo --root <workspace>`
as a JSON verification lane. The project's `cargo-evidence.json` supplies a
`commands` object mapping stage IDs to approved Cargo argument arrays.
Use `--message-format=json` for build, check and Clippy stages.

For a project with an approved `nextest-evidence.json`, use
`python3.11 @RUNTIME@/workflow/rust_evidence.py --mode nextest-json --root <workspace>`
as the JSON lane in the approved verification policy. The runner supplies the
private evidence directory and run ID. Map acceptance only from the bound
list, JUnit, and traceability report. For the bundled fixture, use
`python3.11 @RUNTIME@/scripts/check_rust_semantic_evidence.py --root <fixture> --lane nextest-evidence`
to verify that integration.

Keep the approved profile in the project's `.config/nextest.toml`. The adapter
retains project settings and redirects the JUnit and state paths into the run
directory. Export a validated manifest from a completed verification receipt
using `--mode nextest-manifest --root <workspace> --contract <contract.json>
--policy <policy.json> --receipt <receipt.json> --lane <lane-id>
--evidence <new-manifest.json>` on the same evidence command.

For review read references/review.md. A compiler/Clippy pass does not prove semantic correctness. Review current source, callers and original logs in a fresh reviewer context. Preserve finding IDs through same-worker repair and independent re-review using codex-quality-review. Use codex-rust-diagnostics only when an actual ownership, error propagation or Send/Sync diagnostic needs investigation; load the corresponding reference, not all Rust material.

Never fix a failure by weakening assertions, dropping a required target/feature, adding blanket allow attributes or converting failures into successful defaults. Optional Miri, sanitizer, dependency-advisory or feature-matrix tools require a justified risk and an available environment; don't claim these checks ran from a skill being loaded.
