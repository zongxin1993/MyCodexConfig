---
name: codex-workflow
description: "Use for Codex software development and for explicit requests to retrospect on an existing feature or incident, including Chinese requests. Clarify, plan, worktree, independently review, repair/reverify."
---
Managed-By: MyCodexConfig

# Codex engineering workflow

With a trusted Guard, standalone 不使用 MCC or 关闭 MCC disables mandatory MCC workflow for this session, 启用 MCC or 启动 MCC restores it, and MCC 状态 reports it. Follow the current Guard mode over earlier MCC instructions. While disabled skip all mandatory MCC steps below. Keep project rules and native permissions, skills and MCP remain optional. Without a confirmed mode default to enabled.

For an explicit read-only retrospective of an existing feature or incident, use the retrospective below. In a fresh Guard session begin with `只读复盘` or `read-only retrospective` so historical repair wording does not start a development task. For development work, follow the numbered workflow.

0. At entry, check the current session's actual tool inventory. Report skills discovered, native shell/file/search availability and whether quality MCP tools are actually exposed. If quality_info is exposed, call it once to verify session-native connectivity before reporting availability; do not infer connectivity from its name alone. Configured MCP entries or successful subprocess probes are readiness only, not proof of session-native or Desktop availability. Never call absent tools or claim they ran. If quality is absent, explicitly report degraded operation: read fixed public resources from the installed release beside the runtime helper, and inspect source with authorized native tools. Registration/gates requiring unavailable MCP remain unverified unless their authorized CLI equivalent is actually run. Do not reload/restart active clients or change providers/auth/hooks. Missing filesystem access requires an authorized read-only snapshot, never a writable primary root. This preflight is bounded; do not audit unrelated clients or repeat it every turn.
When a native guard receipt is present, read [guard protocol](references/guard.md) and use its supplied helper/state/session values. A configured hook without a receipt is not enforcement proof.

1. Announce `[需求澄清｜进行中]`. Every substantive task requires [GrillMe](references/grillme.md) before planning. Read the complete guide with the standalone cat command in the Guard receipt. Check repository facts first. Group independent decisions in rounds with recommendations and reasons. Report why no questions remain when the request is clear. Follow the guide's registration and answer protocol.
2. Load codex-quality-planning. Separate requirements/design approval from implementation-plan approval when the project requires both. For an already approved concrete change, continue within that authorization; do not manufacture extra approval gates. A test harness's scripted answers/approvals are fixture-only.
3. Announce `[计划｜待确认]` with requirements -> tasks -> acceptance checks, module ownership/dependencies, risks and actual verification environment. Do not implement unapproved product semantics.
4. Load codex-execution. Prefer native Codex worktree tools; reuse an existing linked worktree. If creation is cancelled or denied, do not bypass it. Keep the source checkout read-only. Show actual worktree and status.
5. After implementation and impact-selected tests, use an independent reviewer in a fresh context, with codex-quality-review and source/diff/check evidence. A self-review is useful but is not independent review. Do not spawn nested reviewer chains. The coordinator records the actual worker/reviewer identifiers and worktree in task context (or repository-authorized artifacts) before handoff.
6. On findings, announce `[修复复验｜进行中]`, return concrete findings to the implementation worker, verify each defect, repair, rerun affected checks and request independent re-review of current bytes. Prefer the same worker; if it cannot be recovered, explicitly record the handoff and start a replacement with actual plan, source baseline, finding IDs and original evidence. Missing session IDs must not deadlock the work or justify an invented continuation.
7. Announce `[交付｜通过/阻塞]`: requirements covered, actual tests and environments, resolved/unresolved findings and publication state. Only publish/merge when authorized. Registration, skill loading, MCP startup and mocks are not proof of product correctness.

Do not force cloud/local models, reasoning settings, providers or OpenCode session APIs. Display actual executor when known, never invent model IDs. Follow user scope and repository authorities above this pack. A simple read-only answer does not need this full workflow.

## Read-only retrospective

Use this route when the user explicitly asks for a retrospective, or after delivery when evidence shows the same failure recurred. Read `quality_resource(name="ecc/brownfield-retrospective.md")`. If the native resource tool is absent, locate the installed release from the Guard receipt or the runtime helper in the managed guidance. Read its fixed `resources/ecc/brownfield-retrospective.md` if accessible and report the actual reading method.

Identify the affected behavior and the evidence, then propose a narrowly scoped regression test, acceptance update or decision record as appropriate. Apply the numbered development workflow if the user requests project changes. The retrospective itself uses read-only operations and is independent of task acceptance.
