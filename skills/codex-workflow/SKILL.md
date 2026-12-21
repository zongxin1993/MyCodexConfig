---
name: codex-workflow
description: "Use for Codex development, clarification, approval, isolated execution, independent review, repair and explicit read-only retrospectives including Chinese requests."
---
Managed-By: MyCodexConfig

# Codex engineering workflow

Default on. With trusted Guard, standalone 不使用 MCC or 关闭 MCC disables mandatory MCC steps for this session. 启用 MCC or 启动 MCC restores them. MCC 状态 reports mode. Honor current mode over earlier guidance. While disabled, keep project rules and native permissions, with optional skills and MCP. Exempt simple questions, translations and bounded read-only investigations.

## Development

At entry, check actual session tools once. Report skills, shell, file, search and quality MCP availability. Call `quality_info` if exposed to confirm connectivity. Configuration and subprocess probes show readiness only. Report absent tools and degraded operation. Use authorized native reads of source and fixed bundled public resources when quality is absent. Leave unavailable registration and gates unverified unless an authorized equivalent ran. Never restart active clients, change provider, authentication or hooks, or force a model or reasoning setting.

With a native Guard receipt, follow the [protocol](references/guard.md) using its helper, state and session. Keep enforcement unverified without a receipt. Load each skill at its stage. Reuse unchanged facts only within the same task, worktree and stage. Recheck on change or uncertainty. Always collect required receipts and independent evidence.

1. [需求澄清｜进行中] Before planning every substantive task, run [GrillMe](references/grillme.md). Read the full guide via the standalone cat in the receipt. Check project rules and source first. Group independent decisions with reasons and recommendations. Explain clear cases. Follow registration and direct-answer rules.
2. [计划｜待确认] Use `codex-quality-planning`. Map requirements to tasks and checks. Show owners, dependencies, risks and verification environment. Separate design and plan approvals where required. Honor existing approval scope. Fixture approvals have no authority. Get independent plan review before implementing approved behavior.
3. [实施｜进行中] Use `codex-execution`. Report actual directory, status and executor. Reuse only the native Codex worktree owned by this session. Otherwise request native creation or Handoff using the configured Worktree root. Stop on unavailability, cancellation or denial. Never substitute a manual or temporary checkout. Keep the primary read-only. Obtain an authorized read-only snapshot of required tracked edits.
4. [审查｜进行中] After relevant tests, dispatch fresh independent review with `codex-quality-review`, source, diff and original logs. Record worktree and actual worker and reviewer IDs in task context before handoff. No nested reviews.
5. [修复复验｜进行中] Return each finding to the implementer, reproduce, repair, rerun affected checks and independently re-review current bytes. Prefer the same worker. If unavailable, explicitly hand off plan, baseline, IDs and evidence to a replacement. Never invent continuity.
6. [交付｜通过/阻塞] Report coverage, tests, environments, open and closed findings, missing evidence and publication state. Require actual verification beyond startup, registration and mocks. Publish only with authorization.

## Read-only retrospective

For explicit requests or a recurring failure after delivery, start a fresh Guard request with `只读复盘` or `read-only retrospective`. Read `quality_resource(name="ecc/brownfield-retrospective.md")` or the same public file under the installed release's resources directory and report the method. Trace behavior and evidence to a narrow regression test, acceptance update or decision record. Remain read-only until development is requested.
