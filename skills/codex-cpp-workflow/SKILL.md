---
name: codex-cpp-workflow
description: "Use when planning, implementing, verifying or reviewing C or C++ changes in Codex, including CMake, CTest, compiler diagnostics and native memory-safety checks."
---
Managed-By: MyCodexConfig

# C and C++ engineering

Read repository rules, build manifests, CMakePresets.json, toolchain files, dependency locks and CI before selecting commands. Preserve the project's language standard, compiler, generator, architecture, build options and supported platforms. Existing Make, Meson, Bazel, MSBuild and repository wrappers remain authoritative; this skill does not migrate projects to CMake or force GCC. Record actual compiler/version, build system/version, configuration, target and selected test suite. Missing tools or platforms are missing verification, not permission to install or upgrade them.

Map approved behavior to observable tests, including relevant zero, invalid input, exact limits, overflow, ownership/lifetime, error and recovery cases. A compiler or static-analysis pass does not establish behavior. Keep test checks active under Release/NDEBUG: use the repository's test framework or explicit runtime checks rather than relying solely on C/C++ assert. Generated tests need a reproducible seed and an independently derived oracle; report their bounds.

Build in an isolated worktree with generated outputs outside source. Use the repository's actual presets/configurations and required GCC, Clang or MSVC lanes. For CMake projects, run the selected configure/build commands and CTest with the matching configuration, output-on-failure and no-tests=error where supported. Verify a positive executed test count and report skips; successful configure/build or an empty CTest suite is incomplete evidence. For other build systems, use their native test inventory and execution results.

Select sanitizers, clang-tidy, dependency analysis or fuzzing according to risk and existing project policy. Address/undefined-behavior sanitizer builds must execute tests to count. Preserve unavailable runtimes, crashes, timeouts and nonzero exits as failures or missing lanes. A ptrace-related LeakSanitizer failure remains unverified; silently disabling checks cannot produce a full sanitizer PASS. Scope warning/sanitizer flags to justified targets and supported compilers; the example fixture's -Werror policy is not a rule for business projects.

The installed runtime includes a separate dependency-free C++17 smoke fixture. From that runtime's root, invoke `python3 scripts/check_cpp_fixture.py --help`, then select `--root examples/cpp-reservation`, a new authorized `--evidence` directory outside source, and `--compiler g++`, `clang++` or an absolute compiler path. The helper defaults to Debug and Release; `--sanitizers` enables address/undefined checks and `--probe-faults` verifies two boundary faults in private copies after a passing baseline. It retains real tool versions, commands, raw logs, CTest counts and source hashes. This proves only the fixture lane, not the business project's correctness or MSVC support.

Review changed source, callers and original logs independently using codex-quality-review. A behavioral fault is killed only after its baseline passes, its mutated build succeeds and a relevant runtime check fails. Keep source unchanged, findings traceable through repair/reverification, and report unexecuted platforms and checks explicitly.
