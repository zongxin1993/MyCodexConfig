---
name: codex-architecture-review
description: "Use when reviewing repository structure or change impact: dependency direction, cycles, module and interface boundaries, and the blast radius of a diff, from deterministic report evidence."
---
Managed-By: MyCodexConfig

# Architecture review from evidence

Run `python3 @RUNTIME@/scripts/architecture_report.py --language rust|cmake --root <project> --policy <forbidden-edges.json> --log-dir <outside-root> [--baseline <ratchet.json>] [--diff-base <rev>] [--out report.json] [--mermaid-out graph.mmd]` (when `@RUNTIME@` is a literal placeholder, use `$MCC_REPO/scripts/architecture_report.py` and report which path you used). The report is deterministic and advisory: the blocking gate stays `check_architecture`, and this skill never turns a report row into a gate or relaxes one. It never edits the graph: the mermaid file is rendered from the report JSON, so quote node and edge ids from the JSON instead of drawing or redrawing relationships yourself.

Walk the layers in this order and record per layer: findings, the evidence pointer backing each one, or explicitly `not covered`:

1. Workspace: ratchet status, `new_violations` vs `preexisting_violations`, `cycles`.
2. Change impact (`--diff-base` required): `changed_nodes` plus `affected_nodes` is the declared blast radius; review beyond it only with an evidence-based reason.
3. Symbol impact: `changed_symbols` lists changed top-level `pub` symbols with navigation-ready positions (0-based `line`, code-point `character` at the name). For symbols the review hinges on, run `python3 @RUNTIME@/tools.py rust-navigation --root <worktree> --workspace <relative-workspace> --toolchain <absolute-toolchain> --queries '[{"method":"incoming","path":"<file>","line":<line>,"character":<character>}]'` (`outgoing` for what a changed symbol now depends on); results are the adjacent symbols' definition positions — cite them as `file:line`.
4. Crate boundaries: compare each changed or affected crate's public surface (`public_surface.crates`) against its documented responsibility; new public items without a caller inside the blast radius are abstraction smell, report them, do not silently accept them.
5. Module/type layers: bounded reads of the affected crates; trait/enum definitions that name consumer-domain concepts inside a general kernel are boundary findings.
6. Interface and state: signature/error-semantics and state-ownership judgments belong to the reviewer, but each judgment must cite a `file:line` from the inventory or a direct read.

A finding without a citation (report id, node/edge, or file:line) is not reportable. Missing tools or missing metadata are reported as missing verification, never replaced by inference. For OnlyAlpha-style rule sets, dependency direction and layer rules come from the repository policy file, not from taste; where a mechanical clause exists (forbidden edges, README sections, directory whitelist), defer to its result and cite it.

Deliver: per-layer findings with citations, blast radius, a ranked list of boundary violations and smells, and the rendered diagram path. Keep machine-checkable discoveries (new edge classes, new cycle shapes) as proposed repository policy changes instead of absorbing them into narrative.
