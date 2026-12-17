# Architecture review P0: deterministic report layer + orchestration skill

## Goal

Implement P0 of the architecture-review plan (survey:
`2026-12-17-architecture-review-survey.md`): consolidate existing gates
(ratchet, navigation, ast-grep) behind one deterministic report and one
advisory review skill, adding the two genuinely missing layers — cycle
detection and change-impact closure.

## Delivered

- `workflow/architecture_report.py` + `scripts/architecture_report.py`
  (whitelisted in `install.py`):
  - `workspace_graph` — workspace-member-only Cargo graph. Required because
    `cargo_graph` keys all resolved packages by name and rejects duplicates;
    real large workspaces legitimately contain multi-version same-name
    third-party packages (found on the real OnlyAlpha workspace). External
    packages are reduced to per-member counts (they cannot change blast
      radius). Gate semantics of `check_architecture` are untouched.
  - `cycles` — iterative Tarjan SCC (self-loops included), no recursion limit.
  - `change_impact` — `git diff --name-only base...HEAD` → longest-prefix
    file→member mapping → reverse-dependency closure = declared blast radius.
  - `public_surface` — deterministic stdlib regex inventory of top-level
    `pub` items per member (`pub(crate)` etc. excluded); method recorded as
    `regex-stdlib`; ast-grep grading deferred until CI-side behavior can be
    verified rather than assumed.
  - `render_mermaid` — flowchart rendered from the graph JSON only, with
    changed/affected/cycle classes; the report author cannot draw edges that
    do not exist.
  - Reuses `workflow.architecture.evaluate` unchanged: same forbidden_edges
    policy, same baseline ratchet (new/preexisting/resolved), advisory exit
    code 0 always (errors exit 2), BLOCKED status only inside the JSON.
- `skills/codex-architecture-review/SKILL.md` — five-layer walk (workspace →
  impact → crate boundaries → module/type → interface/state), every finding
  must cite a report id / node-edge / file:line; missing tools are missing
  verification; mechanical results always outrank reviewer taste.
- `tests/test_architecture_report.py` — 14 tests: SCC + self-loop + 5000-node
  chain, prefix mapping incl. `''` root-package rule, pub inventory
  positives/negatives (incl. `pub(crate)`, `pub use` paths, `pub async fn`),
  mermaid structure and quote-injection safety, workspace-graph external
  filtering, ratchet BLOCKED-but-advisory, CLI replay end-to-end, exit codes,
  install payload membership.

## Validation (this server, 2026-12-17)

`TMPDIR=/tmp`, venv `/opt/data/venvs/mcc`, `RUSTUP_TOOLCHAIN=1.99.1`.

- `python -m unittest discover -s tests` → see run note below.
- Real workspace smoke (`/opt/data/audit/onlyalpha`, HEAD~5 diff base,
  forbidden_edges crates→root): exit 0; status PASS; 46 member nodes /
  166 edges; cycles `[]`; zero violations; 146 changed files → 14 changed
  members, 39-member blast radius, 0 unmapped files; public surface 3700
  items across 46 crates (largest: runtime 336); mermaid 217 lines.
- macOS follow-up: the first CI push failed only on macos-latest because
  `main()` resolved `--root` while member dirs from Cargo manifests kept the
  unresolved `/var -> /private/var` symlink namespace, silently emptying
  impact/public-surface. Member dirs are now resolved; regression test
  `test_cli_replay_under_symlinked_root` verified to fail before the fix and
  pass after.

## Follow-ups (2026-12-17, post-P0)

- Gate scope fix: `check_architecture --scope workspace` (rust) keys the graph
  on workspace members only, tolerating multi-version same-name external
  packages that made the legacy global-name graph crash on real workspaces
  (OnlyAlpha: 46 members / 166 edges PASS where the all-package scope raised
  `Duplicate names`). Legacy default behavior unchanged.
- P1 shipped: `incoming`/`outgoing` call-hierarchy methods in the rust
  navigation client (prepareCallHierarchy + rust-analyzer `from`/`to` item
  payloads, selectionRange-normalized) with frozen expected rows
  `incoming-dispatch`/`outgoing-dispatch` in the navigation evidence lane
  (verified against rust-analyzer 1.99.1 under the lane's exact analyzer
  configuration, default and `nav-adapter/alternate` feature sets). The
  lexical baseline skips call-hierarchy queries (no regex equivalent).
- Symbol bridge: reports with impact now carry `changed_symbols` (crate, kind,
  name, file plus 0-based line and code-point character at the name) for
  changed files, so per-symbol `incoming` queries run straight from report
  evidence without re-deriving positions. `pub use` items are excluded (path
  segments, not resolvable anchors). OnlyAlpha smoke: 685 symbols across 12
  changed crates, all anchors verified to point at the exact identifier.

## Findings while validating

- Pre-existing limitation, NOT introduced here: `check_architecture
  --language rust` against a real large workspace aborts with
  `Duplicate names` because `cargo_graph` requires globally unique package
  names. Its CI lanes use small fixtures, so this was latent. The report
  avoids it via `workspace_graph`; fixing the gate itself (e.g. member-only
  mode or id-keyed nodes) changes gate semantics and needs its own approved
  change — tracked as a follow-up for the owner.

## Limitations

- Root-package mapping counts any repo-root file (docs, CI) as changed for
  the root member; expected, disclosed via changed_files.
- pub regex inventory misses macro-generated and re-exported-through-alias
  names; it is an inventory, not a resolved API.
- Blast radius from the report is crate-level; per-symbol call impact now
  exists via navigation `incoming`/`outgoing` queries (see Follow-ups) but is
  not yet folded into the report JSON (P2 integration candidate).
