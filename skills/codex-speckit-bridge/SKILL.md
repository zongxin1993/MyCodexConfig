---
name: codex-speckit-bridge
description: "Use when a GitHub Spec Kit feature spec (specs/<feature>/spec.md) exists and its requirements and acceptance scenarios must become a MyCodexConfig contract draft."
---
Managed-By: MyCodexConfig

# Spec Kit bridge

Run `python3 @RUNTIME@/scripts/speckit_bridge.py <spec.md> --out <contract-draft.json> [--lane LANE]` against the actual Spec Kit artifact (`specs/<feature>/spec.md` produced by `/speckit.specify`). When `@RUNTIME@` is still a literal placeholder (the runtime was not installed), use `$MCC_REPO/scripts/speckit_bridge.py` if `MCC_REPO` points at a MyCodexConfig checkout and report which path you used. The converter is deterministic and stdlib-only: it extracts FR-nnn requirements, User Stories with Independent Test lines, and numbered Given/When/Then scenarios into requirements with source-bound provenance (verbatim quote plus sha256 of the original line) and one task per requirement or story. Each FR and each scenario has a separate acceptance item linked through task.acceptance and acceptance.examples.

The output is a draft, never an approval: `approvals` stay PENDING, a critical unknown demands remapping the placeholder lane (default `spec-kit`, override with `--lane`) onto the policy lanes, risk defaults to `medium`, and review each story scenario against the original Given, When and Then. Feed the draft to the normal planning loop: `quality_prepare`/`validate_contract` semantics, EARS clause checks and real approvals are unchanged; the bridge never grants any of them.

When the spec is missing FR lines the converter refuses rather than inventing requirements — go back to `/speckit.clarify` or write the requirements section instead of hand-fabricating a contract. Stories without scenarios get an explicit fallback example; review those rows because the acceptance text is derived from the Independent Test statement, not from a scenario.
