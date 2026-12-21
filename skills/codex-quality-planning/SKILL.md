---
name: codex-quality-planning
description: "Use when planning a Codex development change: explicit requirements, acceptance criteria, architecture boundaries, independent plan review and repository-native quality rules."
---
Managed-By: MyCodexConfig

# Planning and acceptance

Require completed bundled GrillMe analysis before planning each MCC development task. Follow codex-workflow/references/grillme.md, including the clear-case explanation. Resolve all outstanding decisions before recording a plan.

Use the quality MCP tools actually exposed by this host: quality_onboard(project=<actual absolute project directory>), then quality_info. Onboarding writes only the separate Codex registry/backup; it neither grants access nor approves work. Read the selected project's authorities before creating files. Never use OpenCode's settings or runtime CLI. If quality tools are absent, explicitly report that registration is unavailable; inspect repository rules with authorized native reads, keep planning in task context and do not invent a registry/gate response.

Repository-native mode: keep the repository's own plan/evidence locations and verification commands. Do not generate portable contracts, `.quality` artifacts, synthetic snapshot IDs or generic PASS. Use requirements IDs, acceptance examples and reviewer findings in the authorized task context. quality_prepare/quality_gate returning REPOSITORY_NATIVE_REQUIRED means use native gates, not retry with a fabricated contract.

Portable mode: read quality_resource(schema/contract), schema/policy and schema/review plus example/contract. The registered policy owns commands; never weaken it. The canonical JSON contract lives at docs/superpowers/specs/ or plans/. Each requirement maps to a task and observable AC with input, expected outcome and the source of that expectation. Address negative, boundary, recovery and concurrency cases relevant to the task. State module ownership, dependency direction, error semantics, migration, non-goals and real verification lanes. quality_prepare validates the current contract and snapshot; record actual user approvals before executing.

Before planning a new dependency, configuration option, or abstraction, check the repository for an existing implementation. Prefer reusing it when it satisfies the confirmed acceptance criteria and verification requirements. Otherwise, consider standard-library and platform capabilities and choose the simplest option that meets those requirements. If new capabilities are needed, identify the acceptance criteria that existing options leave unmet.

If the plan needs a new external dependency or third-party MCP after that reuse check, read `quality_resource(name="ecc/search-first.md")`. Record sources, versions, adoption and exit costs, and the reason for the choice in the existing plan. If the native resource tool is absent, read the same fixed guide at `@RUNTIME@/resources/ecc/search-first.md` if accessible and report the actual reading method. Routine fixes and plans satisfied through reuse need only the existing reuse check.

Use writing-plans/brainstorming if available and proportionate. Before implementation, an independent plan reviewer checks requirement completeness, feasibility and meaningful tests. Preserve exact approval scope; user-authorized execution of a concrete adaptation is not a reason to invent another mandatory approval. Unknown business requirements still require clarification.

When meaning or expected outcomes are ambiguous, read [requirements clarification](references/requirements.md): use source-backed EARS-inspired conditions/trigger/response, positive and counterexamples, boundary cases and small decision tables where useful. Before requesting plan approval, classify every `plan.acceptance[].criterion` with [acceptance clauses](references/acceptance-clauses.md) (five EARS shapes; vague predicates need a measurable bound) and run `scripts/check_acceptance_clauses.py <contract> --strict` in a loop until clean; the advisory report never replaces validate_contract, approvals or real evidence. Keep these in the repository's native format; optional portable `clarification` fields do not mandate JSON for native projects. Record assumptions with provenance and distinguish proposed from confirmed facts. Critical proposed assumptions block portable validation even before approval checks; resolve them from evidence without repeating decisions already authorized. Structured text validation does not establish behavioral correctness or prove a claimed source/confirmation.
