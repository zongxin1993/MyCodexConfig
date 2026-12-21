---
name: codex-quality-review
description: "Independently review Codex plans, implementation, tests and source-bound evidence. Assess severity, impact, fix value and regression risk."
---
Managed-By: MyCodexConfig

# Independent review and repair

Work read-only. Establish exact base and current source, then inspect project rules, approved requirements, plan, actual changes, tests and original logs using native tools. Gather your own evidence in each review. Never write another reviewer's acceptance.

## Select the review

Call quality_info if exposed for project mode. Use quality_resource for fixed public BMAD steps. Start with `bmad/quick/workflow.md` for bounded changes or `bmad/thorough/workflow.md` for high-risk or cross-boundary work. Follow linked resources by logical name. If unavailable report the gap and read the same bundled files under resources/bmad using authorized tools. Preserve project archival rules. Never install external files or hooks, change permissions or invent receipts.

- For plans compare the actual GrillMe record to the request, direct decisions and repository evidence. Block omitted material questions, unsupported claims and unjustified clear cases. Check feasibility and verification. Plan review cannot establish implementation acceptance.
- For every code review including repairs follow [OCR delegate](references/ocr-delegate.md). Read the current Guard OCR record if available, otherwise try the delegate in the authorized tree. Decide findings independently.
- For authentication, credentials, network boundaries, external serialization, external paths or command arguments, and model text reaching tools, run the trust-boundary passes in `quality_resource(name="review/threat-modeling")` before the checks below. Identify boundary and failing scenario per security issue.
- For Rust use codex-rust-workflow and its review reference for Cargo and semantic checks. For C/C++ use codex-cpp-workflow native verification. Check compiler, standard, ABI, configuration, test discovery and optimized assertions. Require actual sanitizer execution for runtime claims.

## Examine the evidence

1. Trace a distinguishing example from source through requirement, task and acceptance. Check both ends of changed links and criteria, including portable traceability changes. Compare counterexamples, assumptions and decision tables to actual intent. Route scope changes through approval.
2. Check ownership, dependencies and errors. Consult Context7 only for relevant third-party API questions without exposing private code or secrets.
3. Challenge a plausible wrong implementation. Inspect negative cases, removed assertions, tolerance changes and new skips. Require evidence of equivalent coverage. For generated tests inspect the independent oracle and counterexample. Distinguish mutation assertion kills from baseline failures, errors and timeouts.
4. Bind evidence to current bytes. Verify original defect and regression, feature outcome, refactoring equivalence and shared consumers. For external analyzers verify failing exits and counts. For environment-sensitive tests check toolchain, platform and lockfiles and report limitations.

## Verdict

For each actionable finding give stable ID, P0..P3 priority, exact file and line, trigger, observed and expected results, affected users or data, evidence, confidence, urgency, deferral impact, fix benefit, cost and regression risk. Explain the project rubric. When absent use local estimates of risk = impact (1–5) × likelihood (1–5) and fix value = risk × confidence (0–1) / effort (1–5). Use official security scores only with sufficient evidence.

P0/P1, unmet requirements, failed checks and unsupported coverage loss block acceptance. Track P2/P3 to repair or explicitly authorized deferral with reasons. Keep style preferences separate. Report scope and missing checks even on clean reviews.

For repairs inspect current bytes, rerun relevant tests and independently verify closure against original IDs and evidence. Portable projects use quality_prepare/quality_gate for the canonical contract, evidence and reviews. Native projects retain their gates.
