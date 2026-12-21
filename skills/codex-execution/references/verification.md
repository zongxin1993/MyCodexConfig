# Choose verification by behavior and risk

Use the repository's existing wrappers, toolchain pins, test commands and CI first. The following tools are candidates, not automatic installations or mandatory dependencies. Do not change a business repository's governance or install global tools on its behalf.

| Concern | Python | JS / TS | Rust | C / C++ | JVM / Go |
| --- | --- | --- | --- | --- | --- |
| Native correctness | repository unittest/pytest, type checker | repository test runner, tsc | Cargo tests, Clippy | CTest, compiler warnings, clang-tidy | repository test/build commands |
| Generated inputs / states | Hypothesis | fast-check | proptest | approved fuzz harness | repository property/fuzz harness |
| Test strength | scoped mutation tool or explicit fault probe | Stryker | cargo-mutants | project-selected mutation tool | project-selected mutation tool |
| Architecture | Import Linter | dependency-cruiser | module/public API constraints | target/include boundaries | ArchUnit or native package boundaries |
| Security | CodeQL / Semgrep where supported and licensed | same | same | same, sanitizers | same |

For APIs with an existing schema, consider Schemathesis for stateful requests and oasdiff for schema compatibility. Schema agreement does not prove business correctness. For large multi-file changes, optional LSP / Serena reference discovery supplements rg / ast-grep; only claim capabilities actually available for that language. For bounded high-risk Rust logic, consider Kani; for concurrent code consider Loom. Record modeling assumptions and bounds; neither is a whole-program correctness certificate. Do not install a second workflow orchestrator to obtain one of these checks.

## Task context

Use normal source reads during clarification. After plan review, reuse candidate ranges from search, AST or architecture work if there are too many to read together. Example from the runtime directory:

```sh
python3 tools.py context --root examples/rust-navigation-evidence \
  --focus '{"path":"nav-core/src/lib.rs","line":15,"end":17}' \
  --candidates '[{"path":"nav-app/src/lib.rs","line":4,"end":6,"origin":"search"}]' \
  --budget 2048
```

When only filenames are known, repeat `--discover FILE` to find individual matching lines in those files. These are search hints. Combine with explicit spans if useful. Use a separate explicit-span request for workspace navigation with `--toolchain`.

Use an authorized project root and relative UTF-8 text files. Line numbers are one-based and inclusive. Omit `end` for a single line. Specify `--symbol` for an ambiguous focus, otherwise the first recognized declaration or first word is used. Candidate origins are `explicit` (default), `search`, `ast` and `architecture`. No role labels are required. Use one declaration or test per span, including its relevant guard. Limit input to 256 candidates, 64 files including the focus, 512 KiB per file and 4 MiB total. Never submit private material. Invalid sources fail the request.

The helper orders target, interface, implementation, caller, constraint and test snippets, prioritizing direct navigation over textual hints. It merges identical ranges. Check `missing`, `trimmed` and `navigation` before relying on coverage. The output budget includes UTF-8 JSON metadata and newline (default 8192 bytes, maximum 24000). Reduce the focus or increase the budget if the target cannot fit. Follow only consequential gaps with native reads.

Plain mode reads just the listed files. Matching is heuristic, including simple declarations, call-shaped text and adjacent Rust feature guards. It cannot resolve arbitrary aliases, nested cfg, default feature sets or a complete call graph. An architecture edge or text match alone cannot prove a call. For Rust, set the Cargo workspace as root and optionally pass `--toolchain /absolute/toolchain` to use existing isolated offline navigation. Repeat `--feature` to select features. Navigation uses the host target and zero-based code-point positions internally. It also inspects the workspace under the existing navigation limits. Results must match the current queries, snapshot and features. On degradation, use source and report unresolved relationships. Do not count fixture replay as a live analyzer run.

## Meaningful oracles

Start from approved examples, counterexamples and observable invariants. A generated reference model must be simpler than, and derived independently of, the implementation. Save a failing seed, minimized event sequence or corpus input, and turn the real defect into a regression. More generated inputs are not proof of complete state-space exploration.

Mutation checks must first pass on the unmodified source. A killed mutant needs a relevant assertion failure; import errors, missing tools, timeouts, skipped tests and a broken baseline are not kills. Begin with changed high-risk logic and explicitly report survivors, equivalent mutants and untested areas. Never mutate the actual implementation checkout to run a fault probe.

### Applying this to a risky rule

Example: two unanswered questions block a plan. A reply resolving Q1 leaves Q2 open. A second, current reply resolving Q2 permits registration. Generate short sequences with missing, stale and reordered answers. Track the expected open IDs separately. For a scoped example, keep both correct links and add a foreign ID to one criterion so missing coverage cannot mask an ownership bug. Inject only the corresponding faulty condition in a disposable copy. Require the intended test and its designated assertion. Preserve the original exit code even when a skipped test exits zero. An unrelated failure, broken build or timeout is inconclusive.

For MCC maintainers, use a development environment with the pinned requirements-dev.txt. Run the existing generated-guard commands from the source checkout:

```sh
python3 -m unittest discover -s checks -p test_guard_properties.py -v
python3 scripts/check_guard_mutations.py
```

The property suite uses fixed seeds and prints replay information on failure. Keep Hypothesis storage outside the reviewed source snapshot. In other repositories use their equivalent tools only where the rule warrants it. Keep existing required checks.

## Portable command adapters

Already-approved portable policies may use `parser: "unittest"`, `"json"` or `"exitcode"`:

- `unittest` parses real test count, skips, failures and process exit.
- `json` requires the command to emit one JSON object with integer nonnegative `checks`, `skipped` and `failures`, in addition to a successful process exit. Derive counts from the tool's actual results, not a fabricated constant.
- `exitcode` is for build, lint, architecture and other command-level checks whose success contract is their exit status. It counts exactly **one executed command**, not test cases or covered requirements. Use `min_checks: 1`. Missing executables, nonzero exits and timeouts cannot pass. Do not use this adapter to bypass meaningful test counts. Configure analyzers to fail on blocking findings: a tool that only prints warnings needs an explicit project-approved result adapter.

No command is accepted from review prose. The policy's exact argv, timeout and working directory remain authoritative. Unknown result parsers are rejected. Tools are discovered through the actual environment; a missing tool is missing evidence, not permission to install it silently.

## Native graph and coding-evaluation helpers

From the runtime root, `python3 scripts/check_architecture.py --help` exposes explicit forbidden-edge checks for Python static imports, resolved Rust crate dependencies and an existing CMake File API target graph. Select the actual project configuration. Rust/CMake policy sources must be inside the checked target scope. Both new and pre-existing violations block; a baseline does not waive debt. CMake needs preconfigured `codemodel-v2` and `cmakeFiles-v1` queries. These graphs do not prove source-module calls, include boundaries, ABI compatibility or other configurations; native projects keep their own gates.

`python3 scripts/evaluate_engineering.py --help` describes private real-CLI Python/C++/Rust synthetic coding/review/repair evaluations. This is a configuration-maintainer test, not a mandatory business-project gate. Use only an authorized independent staging home and new private fixture. Keep original evaluator-owned native tests and session/source evidence, report missing semantic-ambiguity and Desktop coverage, and never infer general quality improvement from one passing run. Raw sessions and credentials stay outside Git.

## Environment evidence

New portable runs record an explicit allowlist: OS/release/architecture, helper Python version and executable, resolved command executable, declared environment and hashes of bounded known lock/toolchain files. Capture before and after execution; changed facts fail the lane. Gate validation compares recorded facts to the current environment. Original v1 receipts remain readable; new attempt receipts require the environment field.

This is a partial fingerprint, not an attestation of all dependencies or compiler versions. For example, a `cmake` executable path alone does not identify the compiler it selects. Record compiler/interpreter versions, target, features, image digest and tool results in repository-native logs or an authorized structured adapter when relevant. Never dump the full environment, auth files or secrets. Test clean configuration directories, missing tools and supported platforms. Do not add Windows to a platform matrix until POSIX-only dependencies such as `fcntl` have a real port.

Legacy compatibility is not tamper-proof provenance: an actor able to rewrite both attempt markers and receipts can disguise missing metadata as an old-format run. These local checks detect stale/inconsistent artifacts; they do not authenticate arbitrary local file writers or replace host permissions and independent evidence review.

Sources: [Hypothesis](https://hypothesis.readthedocs.io/en/latest/stateful.html), [fast-check](https://github.com/dubzzz/fast-check), [Stryker](https://stryker-mutator.io/docs/), [cargo-mutants](https://mutants.rs/), [Import Linter](https://import-linter.readthedocs.io/), [dependency-cruiser](https://github.com/sverweij/dependency-cruiser), [CodeQL](https://docs.github.com/en/code-security/code-scanning/introduction-to-code-scanning/about-code-scanning-with-codeql), [Semgrep](https://docs.semgrep.dev/cli-reference), [Kani](https://model-checking.github.io/kani/soundness.html), [Loom](https://docs.rs/loom/latest/loom/).
