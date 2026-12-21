---
name: codex-quality-planning
description: "Plan Codex changes with explicit requirements, observable acceptance, architecture boundaries, independent review and native quality rules."
---
Managed-By: MyCodexConfig

# Planning and acceptance

Complete bundled GrillMe before every MCC development plan. Use the current analysis and direct decisions from codex-workflow/references/grillme.md. Explain clear cases. Resolve outstanding business decisions before recording the plan.

## Project rules

Use `quality_onboard(project=<absolute project directory>)` then `quality_info` when exposed. Reuse a completed pair only for this task, tree and stage while inputs and registration remain unchanged. Read the selected authorities before writing. Registration only updates the Codex registry and backup. Without native tools, report missing registration evidence, inspect rules using authorized reads and plan in task context. Never use OpenCode settings or CLI.

- Native projects keep their own plans, evidence and commands. Track requirement IDs, examples and findings there. Honor `REPOSITORY_NATIVE_REQUIRED` from quality_prepare or quality_gate. Never manufacture portable contracts, .quality artifacts, snapshots or PASS.
- Portable projects read schema/contract, schema/policy, schema/review and example/contract via quality_resource. Keep the canonical JSON in docs/superpowers/specs/ or plans/. Follow registered commands. Use quality_prepare to validate contract and snapshot. Resolve critical proposals before validation.

## Plan by behavior

For each requirement identify source, example, current and expected behavior, forbidden outcome, invariant, task, affected modules, prerequisites and checks. Cover relevant boundaries, errors, recovery, concurrency, migration, dependencies and non-goals. Verify shared prerequisites through consumers where sufficient. Record assumption sources and confirmation status. For ambiguity or portable mappings use [requirements](references/requirements.md).

Check existing implementations before adding dependencies, options or abstractions. Prefer reuse and standard tools. For a necessary new external dependency or third-party MCP, identify the missing capability and read `quality_resource(name="ecc/search-first.md")` or `@RUNTIME@/resources/ecc/search-first.md` if unavailable. Record actual method, sources, versions, selection and adoption and exit costs.

## Before approval

Classify each criterion using [acceptance clauses](references/acceptance-clauses.md). State trigger, obligation and measurable outcome. Run the checker with Python and `<plan.json> --strict` until clean. Recheck after edits.

- For installed MCC use `@RUNTIME@/scripts/check_acceptance_clauses.py`.
- If that path contains a literal placeholder, use `scripts/check_acceptance_clauses.py` from the authorized MCC source when available. In a skills-only copy with neither script, report the check unavailable and inspect clauses manually. Never claim a missing check passed.

Keep native plan formats. Advisory checks cannot establish user intent, validation, approval or implementation. Use brainstorming or writing-plans when useful. Record real approvals within their exact scope and require independent review of coverage, feasibility and tests before implementation.
