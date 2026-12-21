---
name: codex-execution
description: "Use to implement an approved Codex task in an isolated worktree, with bounded search, native tests, original evidence and repair/reverification."
---
Managed-By: MyCodexConfig

# Isolated implementation

Follow the approved example through each slice. For a defect record the same failing assertion before and after repair and keep a previously passing regression green. For a new capability check the observable missing behavior and its delivery. For a pure refactor compare before and after on identical inputs. Verify a shared dependency through its consumers. Record the command, source, actual exercised checks, skip count and outcome. A missing tool, timeout, skipped case or empty run gives no reproduction evidence. Explain any changed assertion, tolerance or exclusion and preserve the approved behavior.

- Read the approved plan and repository rules. Show `[实施｜进行中]` and actual directory. Detect isolation with native Git facts or `python3 @RUNTIME@/tools.py worktree --root <cwd>`. Prefer native worktree tools if creation is needed. Never silently implement in the primary checkout after a cancellation/denial.
- Source checkout access is read-only. Use Codex's native file tools and sandbox; do not add the source as a writable root to read it. A Git worktree shares Git metadata, not arbitrary source write permission.
- Locate files with `rg --files`, then narrow literal `rg -n -F -- <query> <paths>`. Avoid recursive grep/find shell pipelines and repeated rediscovery. Preserve limits/partial results; zero matches do not prove absence. These are native shell commands, not unavailable OpenCode execution_search tools.
- After plan review, if related spans compete for space, use [task context](references/verification.md#task-context) with existing search hits before editing. Verify hints against source. Skip the extra command when the location and callers are already clear.
- Syntax questions use codex-ast-grep over 1..64 explicit current-worktree files. Rust tasks use codex-rust-workflow for toolchain/Cargo/behavior gates; concrete Rust compiler diagnostics use codex-rust-diagnostics. Read original declarations/call sites and repair the responsible boundary.
- C/C++ tasks use codex-cpp-workflow for the repository's build system, compiler/standard/ABI constraints, native test discovery and risk-selected diagnostics. Do not substitute Python harness tests for actual C/C++ builds or behavior tests.
- Apply test-driven-development/systematic-debugging when available. Run the repository's impact-selected checks using native shell. Do not replace gates, hide exit codes or weaken assertions. Retain original logs plus command, cwd, source revision and exit result in the authorized evidence location.
- For generated/property/stateful tests, mutation probes, static/architecture checks or environment-sensitive changes, read [verification selection](references/verification.md). Select the smallest justified language-native checks; record unsupported/missing tools instead of installing everything or inventing pass counts.
- RTK: preserve the existing trusted Codex hook when present; otherwise use RTK explicitly only for supported display commands. Full test logs and exit status remain authoritative. Do not claim reduced tokens prove faster execution. Never install a second competing hook.
- Return changed files, actual successful checks and missing lanes. A fresh reviewer audits source/diff and test validity. Findings return for scoped repair and affected checks, then independent re-review. Persist actual handoff identifiers; if unavailable, explain and create an explicit replacement handoff without claiming same-session continuation.
- compress/acp_status are optional host tools. Never call absent tools, guess message IDs or churn summaries instead of doing work.
