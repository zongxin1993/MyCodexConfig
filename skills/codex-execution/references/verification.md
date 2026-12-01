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

## Meaningful oracles

Start from approved examples, counterexamples and observable invariants. A generated reference model must be simpler than, and derived independently of, the implementation. Save a failing seed, minimized event sequence or corpus input, and turn the real defect into a regression. More generated inputs are not proof of complete state-space exploration.

Mutation checks must first pass on the unmodified source. A killed mutant needs a relevant assertion failure; import errors, missing tools, timeouts, skipped tests and a broken baseline are not kills. Begin with changed high-risk logic and explicitly report survivors, equivalent mutants and untested areas. Never mutate the actual implementation checkout to run a fault probe.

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
