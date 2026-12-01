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
