# Incremental engineering adapters

These helpers supplement a repository's existing specifications and verification. They do not register approval, replace its CI, install language tools, or certify production behavior. Use Python 3.11+ (the local validation host uses `python3.12`). Generated build directories and private evidence belong outside source.

## Requirement provenance and changes

Portable requirements may optionally include:

- `original_source`: `{ "reference": "issue/comment or discussion location", "quote": "exact original words", "sha256": "SHA256 of UTF-8 quote bytes" }`.
- `intent`: the interpreted requirement, distinct from the quoted source.
- `non_goals` and `forbidden_changes`: arrays of nonblank strings.

The quote digest checks internal integrity. It does not authenticate the author or establish approval. The optional fields participate in the existing semantic contract ID; legacy contracts remain accepted. Repository-native projects retain their own issue/spec formats instead of generating portable contracts for this feature.

From an installed runtime root or source checkout:

```sh
python3.12 -m workflow.traceability --baseline /absolute/old-contract.json --current /absolute/current-contract.json --policy /absolute/policy.json
```

The read-only report lists added/modified/removed requirement IDs and REQ→TASK→AC→lane links. It does not decide whether a changed requirement was authorized. For high-risk ambiguity, independent review should start from original user wording before adopting the planner's interpretation; unresolved decisions still belong to the user.

Optional `--root`, `--evidence` and `--test-manifest` validate current source/receipt/log bindings. A per-test manifest binds `contract_id`, `policy_id`, `snapshot_id`, `run_id`, and `evidence_id` (canonical digest of the evidence). Its `tests` entries have `id`, `lane`, `acceptance` (AC IDs), and `status` (`PASS`, `FAIL`, `SKIP`). Each mapped JSON lane's original log must contain exactly the same test records and matching actual `checks`, `skipped`, `failures` counts. Other result formats remain aggregate-only.

`TEST_PASS` means the recorded tests mapped to that AC passed; it does not prove those assertions express the intended behavior. The report explicitly labels its scope `declared-test-mapping`, with `approval_verified: false` and `semantic_correctness_verified: false`. An actor able to rewrite all local receipts/logs is outside the integrity guarantee. Missing mappings remain `UNVERIFIED`; stale or malformed supplied evidence is an error, never partial acceptance.

## Native architecture boundaries

```sh
python3.12 scripts/check_architecture.py --help
```

An explicit policy uses `{"forbidden_edges": [["domain", "storage"]]}`. Choose the actual project language/build system and provide the helper's required root, policy and private log directory. Rust reads `cargo metadata` in the selected feature/platform configuration. CMake reads the selected configuration in an existing build tree's File API codemodel; the project must request both `codemodel-v2` and `cmakeFiles-v1` before its normal configure step. Python delegates static import checking to the existing checker.

Use `--baseline` only for a report from the same graph scope and policy. Both new and pre-existing violations block; a baseline is not a debt waiver. Retain raw tool output, selected targets, tool versions and source/graph scope. Unknown policy targets, missing tools, empty/malformed graph data, nonzero execution and timeouts are missing/failed evidence.

Cargo crate edges do not enumerate all Rust module references. CMake target edges do not enumerate all C++ includes, dynamic calls, generated code or ABI compatibility. A selected feature/platform/configuration cannot certify other configurations. Use repository-specific module/include/API checks when those boundaries matter. This helper does not impose CMake on Make/Meson/Bazel/MSBuild projects.

## Real coding-task evaluation

```sh
python3.12 scripts/evaluate_engineering.py --home /absolute/independent-staging-home --fixture /absolute/new-private-fixture --case python
python3.12 scripts/evaluate_engineering.py --home /absolute/independent-staging-home --fixture /absolute/another-new-private-fixture --case cpp
python3.12 scripts/evaluate_engineering.py --home /absolute/independent-staging-home --fixture /absolute/third-new-private-fixture --case rust
```

The staging home needs a separate installation and authorized independent file authentication. Never supply the active Codex home or a shared authentication symlink/inode. Keep permissions private; remove the credential copy when testing finishes. Runtime helpers reuse the staging configuration and the existing CLI's low-effort test setting. They do not change the active model/provider, approve host permissions, commit changes or publish results.

Each selected synthetic scenario checks implementation against evaluator-owned tests, then deliberately injects a behavioral fault. The faulty version must build and fail a relevant runtime assertion before a separate read-only reviewer must return `BLOCKED`. The original worker repairs it, evaluator tests pass again, and the independent reviewer must return `PASS` on the repaired bytes. Preserve actual session identities, source hashes, protected input hashes, native tool/version/counts and original logs. Empty tests, compiler errors, modified protected tests, transport errors or missing source reads cannot count as success.

These are dependency-free synthetic cases. They demonstrate only the exercised CLI coding/review/repair path, not general intent understanding, unattended correctness, Desktop support, MSVC, Rust MSRV/feature matrices or business-repository acceptance. The separate first-clarification evaluator remains useful for activation regressions. Ambiguous/conflicting requirements and controlled A/B comparisons need explicit semantic review and repeated controlled experiments; no keyword-based semantic score is provided.

## ECC guides and intent calibration

The installed Quality server lists `ecc/search-first.md` and `ecc/brownfield-retrospective.md` through `quality_info`. Use `quality_resource` to read the fixed release copies. Planning uses the dependency guide when reuse leaves a real external dependency need. Use an explicit read-only retrospective prompt, such as “只读复盘上次工作树切换修复失败的经过”, to inspect an incident in a fresh Guard session. The release provenance records the upstream revisions and content hashes.

For Desktop acceptance, use a separate test project and [the existing Desktop procedure](validation/desktop-acceptance.md). Verify the tool result in the new session. Use one task that needs a new external dependency, one satisfied by reuse, the read-only incident prompt, and a simple read-only question. Look for the appropriate resource receipt only on the dependency and incident prompts. Check that the retrospective asks for no development approval and leaves project files intact. For Guard, capture the candidate startup receipt, a denied unapproved write in a bound worktree, and the destination handoff receipt. Check trust when command paths change.

The separate intent calibration compares two prompt variants across paired synthetic JSON configuration tasks. It keeps the legacy engineering cases available through the same `--case` entry point.

```sh
python3.12 scripts/evaluate_engineering.py --intent --repeat 2 \
  --home /absolute/stage-a --comparison-home /absolute/stage-b \
  --fixture /absolute/new-private-fixture
```

Use two independently authenticated staging homes with the same explicit model and corresponding MyCodexConfig release, skills and settings. Login must happen separately in each isolated home. The runner checks effective Codex feature and MCP settings and exercises positive and negative native sandbox probes before each trial. Managed host settings or unsupported sandbox behavior can block a pair. The runner does not sign in or install tools.

The private fixture stores raw CLI and sandbox receipts, per-turn expenses when reported, and `suite-private/summary.json`. Compare only valid pairs. A completed trial can fail the behavior grader. A tool, isolation or transport failure invalidates the pair and stops the run. End-of-turn bytes and native file-change receipts can reveal an early edit. Transient changes made entirely inside a shell turn can escape those observations. The cases are for calibration. Use additional independently authored cases and repeated runs before drawing conclusions about general benefit.

The paired design draws on the [ECC hidden-intent study](https://github.com/affaan-m/ECC/blob/4adeee6732a12d1540f49a4d50a38ce8c97f9a53/docs/gateguard/question-effectiveness.md).
