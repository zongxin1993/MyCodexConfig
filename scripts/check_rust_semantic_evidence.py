#!/usr/bin/env python3
"""Run one bounded Rust navigation or evidence acceptance lane."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import signal
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import tools
from workflow.rust_evidence import (
    RustEvidenceError,
    cargo_evidence,
    cargo_project_evidence,
    nextest_integration,
    nextest_evidence,
    parse_cargo_messages,
    _effective_nextest_config,
    _load_nextest_plan,
    _nextest_argv,
    parse_junit,
    validate_rust_lane,
    _write_nextest_config,
)
import tomllib
from workflow.rust_navigation import command as sandboxed_command
from workflow.rust_navigation import navigate
from workflow.rust_lsp import Analyzer, AnalyzerError, process_group_alive
from workflow.rust_sandbox import (
    IsolationError,
    isolated_env,
    sandbox_prefix,
    source_layout,
)
from workflow.traceability import build_report


BUDGET_SECONDS = 105
ROUND_COUNT = 3
LANES = (
    "navigation",
    "cargo-evidence",
    "nextest-evidence",
    "evidence-negative",
    "comparison-cold",
    "comparison-warm",
)


class LaneError(RuntimeError):
    pass


def _deadline():
    return time.monotonic() + BUDGET_SECONDS


def _write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.write_text(
        json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    path.chmod(0o600)


def _lane_evidence(name):
    configured = os.environ.get("MYCODEX_EVIDENCE_DIR")
    if configured:
        evidence = Path(configured).resolve() / name
        evidence.mkdir(parents=True, exist_ok=False, mode=0o700)
    else:
        evidence = Path(tempfile.mkdtemp(prefix="mycodex-rust-" + name + "-"))
    evidence.chmod(0o700)
    return evidence


def _toolchain():
    configured = os.environ.get("MYCODEX_RUST_TOOLCHAIN")
    candidates = [Path(configured)] if configured else []
    rustc = shutil.which("rustc")
    if rustc:
        candidates.append(Path(rustc).resolve().parent)
    candidates.extend(Path("/private/tmp").glob(
        "mycodex-rust-evidence.*/rustup/toolchains/stable-*"
    ))
    home = Path(os.environ.get("HOME", ""))
    candidates.extend((home / ".rustup/toolchains").glob("stable-*"))
    candidates.extend((home / ".cargo/bin").glob("*"))
    for candidate in candidates:
        try:
            resolved = candidate.resolve(strict=True)
        except OSError:
            continue
        executables = {
            name: resolved / "bin" / name
            for name in ("cargo", "rustc", "rust-analyzer")
        }
        if all(path.is_file() and os.access(path, os.X_OK)
               for path in executables.values()):
            return resolved
    raise LaneError("A complete Cargo, rustc and rust-analyzer toolchain is unavailable")


def _nextest():
    configured = os.environ.get("MYCODEX_NEXTEST")
    if configured and Path(configured).is_file():
        return Path(configured).resolve(strict=True)
    found = shutil.which("cargo-nextest")
    if found:
        return Path(found).resolve(strict=True)
    candidates = sorted(Path("/private/tmp").glob(
        "mycodex-rust-evidence.*/nextest/cargo-nextest"
    ))
    for candidate in reversed(candidates):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate.resolve(strict=True)
    raise LaneError("cargo-nextest is unavailable")


def _prepare_tools():
    toolchain = _toolchain()
    nextest = _nextest()
    path_parts = [
        str(toolchain / "bin"),
        str(nextest.parent),
        os.environ.get("PATH", ""),
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
    ]
    os.environ["PATH"] = ":".join(dict.fromkeys(part for part in path_parts if part))
    os.environ["RUSTUP_HOME"] = str(toolchain.parents[1])
    return toolchain, nextest


def _expected(root):
    path = root / "expected.json"
    value = json.loads(path.read_text(encoding="utf-8"))
    if value.get("version") != 1:
        raise LaneError("Unsupported expected-data version")
    return value


def _query_path(workspace_name, relative):
    return (Path(workspace_name) / relative).as_posix()


def _normalize_navigation(answer, root):
    workspace = Path(answer["workspace"]).resolve(strict=True)
    rows = []
    for query in answer["queries"]:
        locations = []
        for location in query["locations"]:
            absolute = (root / location["path"]).resolve(strict=True)
            relative = absolute.relative_to(workspace).as_posix()
            locations.append([relative, location["line"], location["character"]])
        rows.append({
            "locations": sorted(locations),
            "outside_workspace": query["outside_workspace"],
        })
    return rows


def _navigate(root, workspace_name, toolchain, features, queries, deadline):
    prepared = []
    for query in queries:
        prepared.append({
            "method": query["method"],
            "path": _query_path(workspace_name, query["path"]),
            "line": query["line"],
            "character": query["character"],
        })
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise LaneError("navigation lane deadline expired")
    answer = navigate(
        root,
        workspace_name,
        toolchain,
        features,
        None,
        prepared,
        min(60.0, remaining),
        tools.source,
    )
    normalized = _normalize_navigation(answer, root)
    return answer, normalized


def _compare_navigation(actual, expected, features):
    failures = []
    rows = expected["navigation"]["queries"]
    if features:
        expected_rows = expected["navigation"]["alternate"]
    else:
        expected_rows = expected["navigation"]["default"]
    for query, answer in zip(rows, actual, strict=True):
        if answer["locations"] != expected_rows[query["id"]]:
            failures.append(query["id"] + " locations differ")
        if answer["outside_workspace"]:
            failures.append(query["id"] + " returned out-of-workspace locations")
    return failures


def _http_probe_server():
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(8)
    listener.settimeout(0.2)
    stopped = threading.Event()

    def serve():
        while not stopped.is_set():
            try:
                connection, _ = listener.accept()
            except (TimeoutError, OSError):
                continue
            with connection:
                connection.recv(4096)
                connection.sendall(
                    b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nOK"
                )

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return listener, stopped, thread, listener.getsockname()[1]


def _stop_http_probe(listener, stopped, thread):
    stopped.set()
    listener.close()
    thread.join(timeout=2)


def _isolation_negative(root, toolchain, evidence, deadline):
    workspace = evidence / "isolation-source"
    shutil.copytree(
        root,
        workspace,
        symlinks=True,
        ignore=shutil.ignore_patterns(
            "target", ".git", ".quality", "__pycache__", "._*"
        ),
    )
    scratch = evidence / "sandbox"
    scratch.mkdir(mode=0o700)
    bins = {
        name: toolchain / "bin" / name
        for name in ("cargo", "rustc", "rust-analyzer")
    }
    curl = Path(shutil.which("curl") or "/usr/bin/curl").resolve(strict=True)
    env = isolated_env(scratch, bins)
    protected = source_layout(workspace)
    prefix = sandbox_prefix(
        workspace,
        scratch,
        toolchain,
        [*bins.values(), curl],
        protected,
    )
    failures = []

    output = workspace / "sandbox-write-probe"
    source = scratch / "probe.rs"
    source.write_text("pub fn probe() {}\n", encoding="utf-8")
    code, _, _ = sandboxed_command(
        [*prefix, str(bins["rustc"]), str(source), "--crate-type=lib",
         "-o", str(output)],
        workspace,
        env,
        deadline,
    )
    if code == 0 or output.exists():
        failures.append("sandbox allowed a workspace write")

    listener, stopped, thread, port = _http_probe_server()
    try:
        probe_url = f"http://127.0.0.1:{port}/"
        direct = subprocess.run(
            [str(curl), "--fail", "--silent", "--max-time", "2", probe_url],
            capture_output=True,
            timeout=5,
        )
        if direct.returncode:
            failures.append("network probe endpoint was not reachable before isolation")
        code, _, _ = sandboxed_command(
            [*prefix, str(curl), "--fail", "--silent", "--max-time", "2", probe_url],
            workspace,
            env,
            deadline,
        )
        if code == 0:
            failures.append("sandbox allowed a loopback connection")
    finally:
        _stop_http_probe(listener, stopped, thread)

    configured = evidence / "configured-parent"
    configured.mkdir()
    shutil.copytree(
        root,
        configured / "source",
        symlinks=True,
        ignore=shutil.ignore_patterns(
            "target", ".git", ".quality", "__pycache__", "._*"
        ),
    )
    (configured / ".cargo").mkdir()
    (configured / ".cargo/config.toml").write_text(
        "[build]\njobs = 1\n", encoding="utf-8"
    )
    try:
        _navigate(
            configured / "source",
            ".",
            toolchain,
            [],
            [expected_query for expected_query in
             _expected(root)["navigation"]["queries"][:1]],
            deadline,
        )
    except IsolationError:
        pass
    else:
        failures.append("ancestor Cargo configuration was accepted")
    return failures


def _analyzer_lifecycle(source, toolchain, positive, evidence, deadline):
    """Exercise failure paths after the genuine sandboxed analyzer is launched."""
    bins = {key: toolchain / "bin" / key for key in ("cargo", "rustc", "rust-analyzer")}
    results = {}
    for kind, sig, error in (
        ("analyzer-timeout", signal.SIGSTOP, TimeoutError),
        ("analyzer-exit", signal.SIGTERM, EOFError),
    ):
        with tempfile.TemporaryDirectory(prefix="rust-analyzer-control-") as directory:
            scratch = Path(directory).resolve()
            env = isolated_env(scratch, bins)
            prefix = sandbox_prefix(source, scratch, toolchain, list(bins.values()), source_layout(source))
            argv = [*prefix, str(bins["rust-analyzer"])]
            configuration = dict(positive["configuration"])
            configuration["cargo"] = dict(configuration["cargo"], targetDir=str(scratch / "target"))
            stderr_path = evidence / (kind + ".stderr")
            with stderr_path.open("wb") as stderr:
                analyzer = Analyzer(argv, source, env, stderr, deadline, configuration)
                observed = None
                initialized = False
                try:
                    analyzer.initialize(source)
                    initialized = True
                    os.killpg(analyzer.process.pid, sig)
                    if kind == "analyzer-timeout":
                        analyzer.deadline = min(deadline, time.monotonic() + 0.15)
                    analyzer.request("workspace/symbol", {"query": "Render"})
                except (AnalyzerError, EOFError, TimeoutError, OSError) as exc:
                    observed = exc
                finally:
                    analyzer.close()
            reaped = not process_group_alive(analyzer.process.pid)
            results[kind] = {
                "argv": argv, "stderr": str(stderr_path), "initialized": initialized,
                "sandbox_configuration": (scratch / "sandbox.sb").read_text()
                if (scratch / "sandbox.sb").is_file() else json.dumps(prefix),
                "rust_analyzer_pid": analyzer.process.pid, "process_group_reaped": reaped,
                "exit_code": analyzer.process.returncode,
                "exception": type(observed).__name__, "reason": str(observed),
                "passed": initialized and isinstance(observed, error) and reaped,
            }
    return results


def _navigation_lane(root, evidence):
    toolchain, _ = _prepare_tools()
    deadline = _deadline()
    expected = _expected(root)
    baseline = _copy_variant(root, evidence / "fixture-repo")
    source = evidence / "source"
    shifted = evidence / "shifted-source"
    setup = []
    for name, args in (
        ("init", ["init", "--template="]),
        ("add", ["add", "--all"]),
        ("commit", ["-c", "user.name=Rust Acceptance", "-c", "user.email=fixture@example.invalid",
                    "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null",
                    "commit", "-m", "Navigation fixture"]),
        ("first-worktree", ["worktree", "add", "--detach", str(source), "HEAD"]),
        ("second-worktree", ["worktree", "add", "--detach", str(shifted), "HEAD"]),
    ):
        row = _run_logged("navigation-" + name, ["git", "-c", "core.hooksPath=/dev/null", *args], baseline,
                          os.environ.copy(), deadline, evidence)
        setup.append(row)
        if row["exit_code"] != 0:
            raise LaneError("Git fixture setup failed: " + name + " (" + row["stderr"] + ")")
    if not all((checkout / ".git").is_file() for checkout in (source, shifted)):
        raise LaneError("Navigation requires two linked Git worktrees")
    wrapper_marker = evidence / "wrapper-ran"
    wrapper = evidence / "rustc-wrapper"
    wrapper.write_text(
        "#!/bin/sh\n: > '" + str(wrapper_marker) + "'\nexec \"$@\"\n",
        encoding="utf-8",
    )
    wrapper.chmod(0o700)
    previous = os.environ.get("RUSTC_WRAPPER")
    os.environ["RUSTC_WRAPPER"] = str(wrapper)
    try:
        default_answer, default_rows = _navigate(
            source, ".", toolchain, [], expected["navigation"]["queries"], deadline
        )
        alternate_answer, alternate_rows = _navigate(
            source, ".", toolchain, ["nav-adapter/alternate"],
            expected["navigation"]["queries"], deadline,
        )
        references_answer, reference_rows = _navigate(
            source, ".", toolchain, [],
            [expected["navigation"]["references"]["query"]], deadline,
        )
        adapter = shifted / "nav-adapter/src/lib.rs"
        adapter.write_text("// Different saved workspace.\n" + adapter.read_text(encoding="utf-8"),
                           encoding="utf-8")
        (shifted / "nav-app/build.rs").write_text(
            'fn main() { std::fs::write(std::path::Path::new(&std::env::var("TMPDIR").unwrap())'
            '.join("navigation-probe-build.ran"), "").unwrap(); }\n',
            encoding="utf-8",
        )
        macro = shifted / "nav-probe"
        (macro / "src").mkdir(parents=True)
        (macro / "Cargo.toml").write_text(
            '[package]\nname = "nav-probe"\nversion = "0.1.0"\nedition = "2021"\n'
            '[lib]\nproc-macro = true\n', encoding="utf-8")
        (macro / "src/lib.rs").write_text(
            '#[proc_macro]\npub fn mark(_: proc_macro::TokenStream) -> proc_macro::TokenStream {\n'
            '    std::fs::write(std::path::Path::new(&std::env::var("TMPDIR").unwrap())'
            '.join("navigation-probe-macro.ran"), "").unwrap();\n'
            '    proc_macro::TokenStream::new()\n}\n', encoding="utf-8")
        _replace_once(shifted / "Cargo.toml", '"nav-app"]', '"nav-app", "nav-probe"]')
        with (shifted / "nav-app/Cargo.toml").open("a", encoding="utf-8") as stream:
            stream.write('nav-probe = { path = "../nav-probe" }\n')
        with (shifted / "nav-app/src/lib.rs").open("a", encoding="utf-8") as stream:
            stream.write('\nnav_probe::mark!();\n')
        lock = _run_logged("navigation-lockfile", [str(toolchain / "bin/cargo"),
                           "generate-lockfile", "--offline"], shifted, os.environ.copy(),
                           deadline, evidence)
        setup.append(lock)
        if lock["exit_code"] != 0:
            raise LaneError("Could not generate linked fixture lockfile: " + lock["stderr"])
        queries = [*expected["navigation"]["queries"], {
            "method": "definition", "path": "nav-app/src/lib.rs", "line": 2, "character": 0,
        }]
        shifted_answer, shifted_rows = _navigate(
            shifted, ".", toolchain, [], queries, deadline
        )
    finally:
        if previous is None:
            os.environ.pop("RUSTC_WRAPPER", None)
        else:
            os.environ["RUSTC_WRAPPER"] = previous

    failures = _compare_navigation(default_rows, expected, False)
    failures.extend(_compare_navigation(alternate_rows, expected, True))
    if reference_rows[0]["locations"] != expected["navigation"]["references"]["locations"]:
        failures.append("references-render locations differ")
    if reference_rows[0]["outside_workspace"]:
        failures.append("references returned out-of-workspace locations")
    if wrapper_marker.exists():
        failures.append("inherited rustc wrapper executed")
    failures.extend(_isolation_negative(root, toolchain, evidence, deadline))
    if default_answer["snapshot"] != alternate_answer["snapshot"]:
        failures.append("navigation observed different source snapshots")
    if shifted_rows[-1] != {"locations": [], "outside_workspace": 0}:
        failures.append("loaded empty navigation result differed")
    for original, shifted_row in zip(default_rows, shifted_rows[:-1], strict=True):
        positions = [[name, line + int(name == "nav-adapter/src/lib.rs"), column]
                     for name, line, column in original["locations"]]
        if shifted_row["locations"] != positions or shifted_row["outside_workspace"]:
            failures.append("navigation used locations from a different saved workspace")
    if shifted_answer["snapshot"] == default_answer["snapshot"]:
        failures.append("changed workspace has the same navigation snapshot")
    for answer in (default_answer, alternate_answer, references_answer, shifted_answer):
        if not answer["analyzer_process_reaped"]:
            failures.append("analyzer process group still exists")
        if answer["execution_markers"] or answer["build_target_entries"]:
            failures.append("navigation executed project code or built a target")
    result = {
        "status": "PASS" if not failures else "BLOCKED",
        "reason": "; ".join(dict.fromkeys(failures)),
        "toolchain": {
            name: default_answer["toolchain"][name]
            for name in ("cargo", "rustc", "rust-analyzer")
        },
        "default": default_answer,
        "alternate": alternate_answer,
        "references": references_answer,
        "shifted_workspace": shifted_answer,
        "linked_worktree_setup": setup,
        "checks": 10,
    }
    query = expected["navigation"]["queries"][:1]
    negatives = {}
    for key, workspace, selected_toolchain, limit, exception in (
        ("tool-unavailable", source, evidence / "missing-toolchain", deadline, FileNotFoundError),
        ("deadline", source, toolchain, min(deadline, time.monotonic() + 0.04), TimeoutError),
    ):
        try:
            _navigate(workspace, ".", selected_toolchain, [], query, limit)
        except exception as exc:
            negatives[key] = {"exception": type(exc).__name__, "reason": str(exc)}
            if key == "deadline":
                reaped = getattr(exc, "process_group_reaped",
                                 getattr(exc, "analyzer_process_reaped", False))
                negatives[key]["process_group_reaped"] = reaped
                if not reaped:
                    failures.append("timeout did not demonstrate native process cleanup")
        else:
            failures.append("navigation accepted the " + key + " control")
    broken_manifest = shifted / "Cargo.toml"
    original = broken_manifest.read_bytes()
    try:
        broken_manifest.write_bytes(original + b"\n[broken\n")
        try:
            _navigate(shifted, ".", toolchain, [], query, deadline)
        except AnalyzerError as exc:
            negatives["load-error"] = {"exception": type(exc).__name__, "reason": str(exc)}
            if "Cargo workspace load failed" not in str(exc):
                failures.append("navigation failed before the Cargo load control")
        else:
            failures.append("navigation accepted an invalid Cargo manifest")
    finally:
        broken_manifest.write_bytes(original)
    lifecycle = _analyzer_lifecycle(source, toolchain, default_answer, evidence, deadline)
    failures.extend(kind + " did not prove analyzer failure and cleanup"
                    for kind, observation in lifecycle.items() if not observation["passed"])
    result.update(status="BLOCKED" if failures else "PASS", reason="; ".join(dict.fromkeys(failures)),
                  negative_controls={**negatives, **lifecycle}, checks=15)
    _write_json(evidence / "navigation.json", result)
    return result


def _cargo_lane(root, evidence):
    toolchain, _ = _prepare_tools()
    deadline = _deadline()
    source = evidence / "source"
    shutil.copytree(
        root,
        source,
        symlinks=True,
        ignore=shutil.ignore_patterns(
            "target", ".git", ".quality", "__pycache__", "._*"
        ),
    )
    result = cargo_evidence(source, evidence / "artifacts", deadline)
    expected = _expected(root)["cargo"]["diagnostic_codes"]
    observed = sorted({
        diagnostic["code"]
        for command in result.get("commands", [])
        for diagnostic in command.get("diagnostics", [])
        if diagnostic.get("code")
    })
    failures = []
    if result.get("status") != "PASS":
        failures.append(result.get("reason") or "Cargo evidence did not pass")
    source_id = result["source_snapshot"]
    lane = {
        "before": source_id, "after": source_id,
        "log": str(evidence / "artifacts/cargo-evidence.json"),
    }
    failures.extend(validate_rust_lane(source, lane, result))
    tampered = json.loads(json.dumps(result))
    alternate_fault = next(row for row in tampered["commands"] if row["stage"] == "fault-alternate")
    alternate_fault["feature_set"] = []
    if "Rust Cargo fixture feature selection changed: fault-alternate" not in validate_rust_lane(
        source, lane, tampered
    ):
        failures.append("fixture accepted a changed Cargo feature binding")
    for code in expected:
        if code not in observed:
            failures.append("Cargo diagnostic code missing: " + code)
    project = _copy_variant(root, evidence / "project-source")
    approved = _expected(root)["cargo"]["commands"]
    _write_json(project / "cargo-evidence.json", {
        "commands": {**{key: approved[key] for key in ("check-default", "test")},
                     "features": [*approved["check-default"], "--features=nav-adapter/alternate",
                                  "-F", "nav-adapter/alternate", "--no-default-features"]}
    })
    project_evidence = evidence / "project-artifacts"
    native = cargo_project_evidence(project, project_evidence, deadline)
    _write_json(project_evidence / "cargo-evidence.json", native)
    if native["status"] != "PASS":
        failures.append(native["reason"])
    if "clippy" in native["toolchain_records"]:
        failures.append("Cargo checked Clippy outside the approved project commands")
    if native["commands"][-1]["feature_set"] != ["nav-adapter/alternate"]:
        failures.append("Cargo feature selection evidence was incomplete")
    summary = {
        "status": "PASS" if not failures else "BLOCKED",
        "reason": "; ".join(failures),
        "toolchain": result.get("toolchain"),
        "diagnostic_codes": observed,
        "commands": len(result.get("commands", [])),
        "source_snapshot": result.get("source_snapshot"),
        "artifacts": len(result.get("artifacts", [])),
        "project_commands": len(native["commands"]),
        "checks": 4,
    }
    _write_json(evidence / "cargo-lane.json", summary)
    return summary


def _nextest_lane(root, evidence):
    _prepare_tools()
    deadline = _deadline()
    integration = evidence / "integration"
    result = nextest_integration(root, integration, deadline)
    expected = _expected(root)["nextest"]["tests"]
    failures = []
    if result.get("status") != "PASS":
        failures.append("nextest integration did not pass")
    if result.get("coverage") != "TEST_PASS":
        failures.append("traceability did not map the nextest cases to acceptance")
    if result.get("test_count") != len(expected):
        failures.append("nextest test identity count differs from the frozen answer")
    if result["status"] == "PASS":
        _, record = _latest_record(integration, result["run_id"])
        binding = record["binding"]
        if len(binding["default_profile_selected"]) <= len(binding["selected"]):
            failures.append("fixture nextest profiles did not select different cases")
        if ET.parse(binding["junit_path"]).getroot().get("name") != "nav-project-evidence":
            failures.append("project-specific JUnit configuration was lost")
        fixture = integration / "source"
        exported = evidence / "standard-manifest.json"
        manifest_cli = _run_logged(
            "manifest-cli", [
                sys.executable, str(ROOT / "workflow/rust_evidence.py"), "--mode", "nextest-manifest",
                "--root", str(fixture), "--contract", str(integration / "contract.json"),
                "--policy", str(integration / "policy.json"), "--receipt",
                str(fixture / ".quality/runs" / (result["run_id"] + ".json")),
                "--lane", "nextest-evidence", "--evidence", str(exported),
            ], fixture, os.environ.copy(), deadline, evidence)
        if (manifest_cli["exit_code"] != 0
                or exported.read_bytes() != (integration / "test-manifest.json").read_bytes()):
            failures.append("standard nextest manifest export failed")
    feature_source = _copy_variant(root, evidence / "feature-source")
    _set_nextest_plan(feature_source / "nextest-evidence.json",
                      cargo_args=["--workspace", "--locked", "--offline", "-F",
                                  "nav-adapter/alternate", "--no-default-features"])
    feature_output = evidence / "feature-integration"
    feature_result = nextest_integration(feature_source, feature_output, deadline)
    if feature_result["status"] != "PASS":
        failures.append("native nextest feature integration failed")
    else:
        lane, record = _latest_record(feature_output, feature_result["run_id"])
        binding = record["binding"]
        if binding["features"] != ["nav-adapter/alternate"] or binding["default_features"] is not False:
            failures.append("nextest feature flags were missing from the native receipt")
        binding["features"] = []
        if "Rust lane feature binding changed" not in validate_rust_lane(
            feature_output / "source", lane, record
        ):
            failures.append("nextest accepted a changed feature binding")
    summary = {
        "status": "PASS" if not failures else "BLOCKED",
        "reason": "; ".join(failures),
        "integration": result,
        "expected": expected,
        "feature_integration": feature_result,
        "checks": len(expected) + 3,
    }
    _write_json(evidence / "nextest-lane.json", summary)
    return summary


def _junit_fixture(path, body):
    path.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<testsuites><testsuite name="suite">' + body + "</testsuite></testsuites>\n",
        encoding="utf-8",
    )


def _parser_negatives(evidence):
    failures = []
    report = evidence / "junit.xml"
    cases = (
        ('<testcase classname="suite" name="pass"/>', "PASS"),
        ('<testcase classname="suite" name="skip"><skipped/></testcase>', "SKIP"),
        ('<testcase classname="suite" name="fail"><failure/></testcase>', "FAIL"),
        ('<testcase classname="suite" name="flaky"><flakyFailure/></testcase>', "FAIL"),
    )
    for body, expected in cases:
        _junit_fixture(report, body)
        parsed = parse_junit(report)
        if len(parsed) != 1 or parsed[0]["status"] != expected:
            failures.append("JUnit status parsing failed for " + expected)
    _junit_fixture(report, "")
    if parse_junit(report):
        failures.append("empty JUnit report produced test identities")
    _junit_fixture(
        report,
        '<testcase classname="suite" name="same"/>'
        '<testcase classname="suite" name="same"/>',
    )
    try:
        parse_junit(report)
    except Exception as exc:
        if "Duplicate" not in str(exc):
            failures.append("duplicate JUnit report raised the wrong error")
    else:
        failures.append("duplicate JUnit identities were accepted")
    return failures


def _latest_record(integration_evidence, run_id):
    source = integration_evidence / "source"
    receipt = source / ".quality/runs" / (run_id + ".json")
    evidence = json.loads(receipt.read_text(encoding="utf-8"))
    lane = evidence["lanes"][0]
    record = json.loads(Path(lane["log"]).read_text(encoding="utf-8"))
    return lane, record


def _copy_variant(root, destination):
    shutil.copytree(
        root,
        destination,
        symlinks=True,
        ignore=shutil.ignore_patterns(
            "target", ".git", ".quality", "__pycache__", "._*"
        ),
    )
    return destination


def _replace_once(path, old, new):
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise LaneError("Variant source text was not found")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def _set_nextest_plan(path, **changes):
    value = json.loads(path.read_text(encoding="utf-8"))
    value.update(changes)
    _write_json(path, value)
    config_path = path.parent / ".config/nextest.toml"
    config = tomllib.loads(config_path.read_text(encoding="utf-8"))
    for key, setting in (("filterset", "default-filter"), ("retries", "retries")):
        if key in changes:
            config["profile"][value["profile"]][setting] = changes[key]
    _write_nextest_config(config_path, config)


def _nextest_variants(root, evidence, deadline):
    variants = evidence / "nextest-variants"
    variants.mkdir(mode=0o700)
    failures = []
    results = {}

    required_skip = _copy_variant(root, variants / "required-skip")
    _replace_once(
        required_skip / "nav-adapter/tests/contract.rs",
        "#[test]\nfn dispatch_contract()",
        "#[test]\n#[ignore]\nfn dispatch_contract()",
    )

    assertion_failure = _copy_variant(root, variants / "assertion-failure")
    _replace_once(
        assertion_failure / "nav-adapter/tests/contract.rs",
        'assert_eq!(Basic.render(), "basic");',
        'assert_eq!(Basic.render(), "broken");',
    )

    retry = _copy_variant(root, variants / "retry")
    _set_nextest_plan(retry / "nextest-evidence.json", retries=1, flaky_policy="blocked")
    retry_test = retry / "nav-adapter/tests/contract.rs"
    _replace_once(
        retry_test,
        '    assert_eq!(Basic.render(), "basic");',
        """
    let marker = std::path::PathBuf::from(env!("CARGO_TARGET_DIR"))
        .join("retry-contract-marker");
    if !marker.exists() {
        std::fs::File::create(&marker).unwrap();
        panic!("first attempt fails");
    }
    assert_eq!(Basic.render(), "basic");""",
    )

    zero = _copy_variant(root, variants / "zero-cases")
    _set_nextest_plan(
        zero / "nextest-evidence.json",
        filterset="test(=case_that_does_not_exist)",
    )

    compile_error = _copy_variant(root, variants / "compile-error")
    (compile_error / "nav-adapter/tests/contract.rs").write_text(
        'compile_error!("nextest evidence build-failure control");\n', encoding="utf-8"
    )
    timeout = _copy_variant(root, variants / "timeout")
    timeout_config = timeout / ".config/nextest.toml"
    config = tomllib.loads(timeout_config.read_text(encoding="utf-8"))
    config["profile"]["evidence"]["slow-timeout"] = {"period": "250ms", "terminate-after": 1}
    _write_nextest_config(timeout_config, config)
    _replace_once(timeout / "nav-adapter/tests/contract.rs", "fn dispatch_contract() {",
                  "fn dispatch_contract() {\n    std::thread::sleep(std::time::Duration::from_secs(30));")
    for name, source in (
        ("required-skip", required_skip),
        ("assertion-failure", assertion_failure),
        ("retry", retry),
        ("zero-cases", zero),
        ("compile-error", compile_error),
        ("timeout", timeout),
    ):
        output = variants / (name + "-result")
        result = nextest_integration(source, output, deadline)
        results[name] = result
        if result.get("status") != "BLOCKED":
            failures.append("real nextest negative was accepted: " + name)
        _, record = _latest_record(output, result["run_id"])
        if name in {"compile-error", "timeout"}:
            expected_outcome = "BUILD_FAILED" if name == "compile-error" else "TIMEOUT"
            if record["outcomes"]["run"] != expected_outcome:
                failures.append("nextest did not report " + expected_outcome)
            continue
        cases = parse_junit(record["binding"]["junit_path"])
        adapter = next(case for case in cases if case["suite"] == "nav-adapter::contract"
                       and case["test"] == "dispatch_contract")
        expected_status = "SKIP" if name in {"required-skip", "zero-cases"} else "FAIL"
        if (adapter["status"] != expected_status or adapter["flaky"] != (name == "retry")
                or (record["processes"]["run"]["exit_code"] == 0)
                != (name in {"required-skip", "retry"})):
            failures.append("nextest did not produce the expected fault: " + name)
    return failures, results


def _evidence_negative_lane(root, evidence):
    _prepare_tools()
    deadline = _deadline()
    other_evidence = evidence / "concurrent-integration"
    with ThreadPoolExecutor(max_workers=2) as executor:
        future = executor.submit(nextest_integration, root, other_evidence, deadline)
        integration = nextest_integration(root, evidence / "real-integration", deadline)
        other = future.result()
    lane, record = _latest_record(
        evidence / "real-integration", integration["run_id"]
    )
    failures = _parser_negatives(evidence)
    source = evidence / "real-integration/source"
    _, other_record = _latest_record(other_evidence, other["run_id"])
    if other["status"] != "PASS" or integration["run_id"] == other["run_id"]:
        failures.append("concurrent nextest runs were not isolated")
    junit = Path(record["binding"]["junit_path"])
    old_bytes = junit.read_bytes()
    replacement = Path(other_record["binding"]["junit_path"]).read_bytes()
    try:
        junit.write_bytes(replacement)
        changed = json.loads(json.dumps(record))
        new_hash = hashlib.sha256(replacement).hexdigest()
        changed["binding"]["junit_sha256"] = new_hash
        next(item for item in changed["artifacts"] if item["path"] == str(junit)).update(
            sha256=new_hash, size=len(replacement)
        )
        if "Rust nextest JUnit run identity changed" not in validate_rust_lane(source, lane, changed):
            failures.append("different run's JUnit accepted")
    finally:
        junit.write_bytes(old_bytes)
    if validate_rust_lane(source, lane, record):
        failures.append("valid nextest artifact was rejected")
    stale = dict(lane, before="stale", after="stale")
    if not validate_rust_lane(source, stale, record):
        failures.append("stale source snapshot was accepted")
    changed_profile = json.loads(json.dumps(record))
    changed_profile["binding"]["profile"] = "default"
    if not validate_rust_lane(source, lane, changed_profile):
        failures.append("mismatched nextest profile was accepted")
    changed_identity = json.loads(json.dumps(record))
    changed_identity["binding"]["selected"] = ["nextest.invented.case"]
    if not validate_rust_lane(source, lane, changed_identity):
        failures.append("mismatched nextest identity was accepted")
    artifact = Path(record["artifacts"][0]["path"])
    original = artifact.read_bytes()
    try:
        artifact.write_bytes(original + b"\ntampered\n")
        if not validate_rust_lane(source, lane, record):
            failures.append("tampered Rust artifact was accepted")
    finally:
        artifact.write_bytes(original)
    if validate_rust_lane(source, lane, record):
        failures.append("restored Rust artifact was not accepted")
    integration_dir = evidence / "real-integration"
    contract = json.loads((integration_dir / "contract.json").read_text(encoding="utf-8"))
    policy = json.loads((integration_dir / "policy.json").read_text(encoding="utf-8"))
    manifest = json.loads((integration_dir / "test-manifest.json").read_text(encoding="utf-8"))
    receipt_path = source / ".quality/runs" / (integration["run_id"] + ".json")
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))

    def assert_rejected(test_manifest, message):
        try:
            build_report(contract, contract, policy, root=source,
                         evidence=receipt, test_manifest=test_manifest)
        except ValueError:
            pass
        else:
            failures.append(message)

    changed_manifest = dict(manifest, tests=[{**manifest["tests"][0], "status": "FAIL"},
                                             *manifest["tests"][1:]])
    assert_rejected(changed_manifest, "changed manifest was accepted by traceability")
    missing = junit.with_suffix(".held")
    junit.rename(missing)
    try:
        assert_rejected(manifest, "missing JUnit was accepted by traceability")
    finally:
        missing.rename(junit)
    for path, suffix, problem in (
        (source / "Cargo.toml", b"\n# Snapshot change\n", "changed source"),
        (junit.with_name("nextest-evidence.toml"), b"\n# Configuration change\n", "changed configuration"),
        (junit, b"\n", "changed report digest"),
    ):
        payload = path.read_bytes()
        try:
            path.write_bytes(payload + suffix)
            assert_rejected(manifest, problem + " was accepted by traceability")
        finally:
            path.write_bytes(payload)
    restored = build_report(contract, contract, policy, root=source,
                            evidence=receipt, test_manifest=manifest)
    if not all(criterion["coverage"] == "TEST_PASS"
               for requirement in restored["requirements"]
               for criterion in requirement["acceptance"]):
        failures.append("restored evidence lost its traceability")
    variant_failures, variants = _nextest_variants(root, evidence, deadline)
    failures.extend(variant_failures)
    summary = {
        "status": "PASS" if not failures else "BLOCKED",
        "reason": "; ".join(dict.fromkeys(failures)),
        "integration": integration,
        "variants": variants,
        "checks": 22,
    }
    _write_json(evidence / "evidence-negative.json", summary)
    return summary


def _run_logged(name, argv, cwd, env, deadline, log_dir):
    started = time.monotonic()
    remaining = deadline - started
    if remaining <= 0:
        raise LaneError("comparison deadline expired before " + name)
    stdout = log_dir / (name + ".stdout")
    stderr = log_dir / (name + ".stderr")
    with stdout.open("wb") as out, stderr.open("wb") as err:
        process = subprocess.Popen(
            argv,
            cwd=cwd,
            env=env,
            stdout=out,
            stderr=err,
            start_new_session=True,
        )
        try:
            code = process.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait(timeout=2)
            code = None
    return {
        "argv": argv,
        "cwd": str(cwd),
        "exit_code": code,
        "duration": time.monotonic() - started,
        "stdout": str(stdout),
        "stderr": str(stderr),
        "stdout_sha256": hashlib.sha256(stdout.read_bytes()).hexdigest(),
        "stderr_sha256": hashlib.sha256(stderr.read_bytes()).hexdigest(),
    }


def _lexical_navigation(source, queries, deadline, logs, name):
    """Follow simple saved Rust imports/reexports before the bounded lexical lookup."""
    rg = shutil.which("rg")
    if rg is None:
        raise LaneError("rg is required for the lexical baseline")
    started = time.monotonic()
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    answers, commands = [], []
    first = None
    for index, query in enumerate(queries):
        text = (source / query["path"]).read_text(encoding="utf-8")
        line = text.splitlines()[query["line"]]
        symbol = next(match.group() for match in re.finditer(r"\w+", line)
                      if match.start() <= query["character"] < match.end())
        paths = ["."]
        if query["method"] == "definition":
            for package, imported, alias in re.findall(
                r"(?m)^use (\w+)::(\w+)(?: as (\w+))?;", text
            ):
                if (alias or imported) == symbol:
                    imported_file = Path(package.replace("_", "-")) / "src/lib.rs"
                    paths = [str(imported_file)]
                    symbol = imported
                    for declaration in (source / imported_file).read_text().splitlines():
                        export = re.fullmatch(r"pub use (\w+) as (\w+);", declaration)
                        if export and export[2] == symbol:
                            symbol = export[1]
                            break
                    break
            pattern = rf"pub (?:fn|struct) \K{re.escape(symbol)}\b"
        else:
            pattern = rf"^\s*impl {re.escape(symbol)} for \K\w+"
        argv = [rg, "--pcre2", "--with-filename", "--column", "--only-matching",
                "--glob", "lib.rs", pattern, *paths]
        row = _run_logged(f"{name}-rg-{index}", argv, source, os.environ.copy(), deadline, logs)
        commands.append(row)
        if row["exit_code"] not in (0, 1):
            raise LaneError("lexical lookup failed: " + row["stderr"])
        locations = []
        for match in re.finditer(r"(?m)^(.+?):(\d+):(\d+):.*$", Path(row["stdout"]).read_text()):
            path = Path(match[1]).as_posix()
            if query["method"] == "implementation":
                previous = (source / path).read_text().splitlines()[max(0, int(match[2]) - 2)]
                if previous.startswith("#[cfg(feature"):
                    continue
            locations.append([path, int(match[2]) - 1, int(match[3]) - 1])
        if locations and first is None:
            first = time.monotonic() - started
        answers.append({"locations": sorted(locations), "outside_workspace": 0})
    end = resource.getrusage(resource.RUSAGE_CHILDREN)
    return answers, {"duration": time.monotonic() - started, "first_result_seconds": first,
                     "commands": commands, "index_state": "no index",
                     "child_cpu_seconds": {"user": end.ru_utime - usage.ru_utime,
                                           "system": end.ru_stime - usage.ru_stime}}


def _navigation_score(queries, answers, oracle):
    rows = {}
    for query, answer in zip(queries, answers, strict=True):
        want = {tuple(location) for location in oracle[query["id"]]}
        got = {tuple(location) for location in answer["locations"]}
        rows[query["id"]] = {"missing": sorted(want - got), "extra": sorted(got - want),
                             "outside": answer["outside_workspace"]}
    return rows


def _comparison_lane(root, evidence, warm):
    toolchain, nextest = _prepare_tools()
    expected = _expected(root)
    source = evidence / "source"
    shutil.copytree(
        root,
        source,
        symlinks=True,
        ignore=shutil.ignore_patterns(
            "target", ".git", ".quality", "__pycache__", "._*"
        ),
    )
    deadline = _deadline()
    logs = evidence / "logs"
    logs.mkdir(mode=0o700)
    rounds = []
    failures = []
    prewarm = {}
    plan = _load_nextest_plan(source)
    cargo_test = [str(toolchain / "bin/cargo"), "test", "--workspace", "--locked", "--offline"]
    cargo_check = [str(toolchain / "bin/cargo"), "check", "--workspace", "--locked", "--offline",
                   "--message-format=json"]
    if warm:
        for group in ("A", "B"):
            env = dict(os.environ, CARGO_TARGET_DIR=str(evidence / f"target-{group}"),
                       CARGO_NET_OFFLINE="true")
            row = _run_logged(group + "-prewarm", [*cargo_test, "--no-run"], source, env, deadline, logs)
            prewarm[group] = row
            if row["exit_code"] != 0:
                raise LaneError("Cargo cache prewarm failed: " + row["stderr"])
    for index in range(ROUND_COUNT):
        round_rows = {"round": index + 1}
        for group in ("A", "B"):
            target = evidence / (
                f"target-{group}" if warm else f"target-{group}-{index + 1}"
            )
            target.mkdir(exist_ok=True)
            env = os.environ.copy()
            env["CARGO_TARGET_DIR"] = str(target)
            env["CARGO_NET_OFFLINE"] = "true"
            env["PATH"] = (
                str(toolchain / "bin") + ":" + str(nextest.parent) + ":"
                + env.get("PATH", "")
            )

            name = f"{group}-{index + 1}"
            queries = expected["navigation"]["queries"]
            if group == "A":
                # The lexical baseline only models definition/implementation;
                # call-hierarchy queries have no regex-level equivalent.
                queries = [query for query in queries
                           if query["method"] in ("definition", "implementation")]
                rows, measurement = _lexical_navigation(source, queries, deadline, logs, name)
            else:
                answer, rows = _navigate(source, ".", toolchain, [], queries, deadline)
                measurement = {key: answer[key] for key in (
                    "duration", "first_result_seconds", "analyzer_argv", "child_cpu_seconds",
                    "analyzer_status", "snapshot",
                )}
                measurement["index_state"] = "fresh analyzer process, quiescent before queries"
            score = _navigation_score(queries, rows, expected["navigation"]["default"])
            if any(any(row.values()) for row in score.values()):
                failures.append(group + " navigation differed from frozen answers")
            round_rows[group + "_navigation"] = {
                **measurement, "answers": rows, "score": score,
                "cargo_cache": "prewarmed" if warm else "fresh",
            }

            cargo = _run_logged(name + "-cargo-test", cargo_test, source, env, deadline, logs)
            checked = _run_logged(name + "-cargo-check", cargo_check, source, env, deadline, logs)
            _, diagnostics = parse_cargo_messages(Path(checked["stdout"]).read_text())
            positions = sorted({(span["file"], span["line_start"], span["column_start"])
                                for diag in diagnostics for span in diag["spans"]
                                if span["is_primary"] and span["file"]})
            artifacts = evidence / (name + "-nextest")
            if group == "A":
                artifacts.mkdir(mode=0o700)
                config, junit = artifacts / "nextest-evidence.toml", artifacts / "junit.xml"
                _write_nextest_config(config, _effective_nextest_config(source, plan, junit))
                argv = _nextest_argv(plan, "run", plan["profile"], config)
                ran = _run_logged(name + "-nextest", argv, source, env, deadline, logs)
                native_status = ran["exit_code"] == 0
                raw = Path(ran["stderr"]).read_text()
                observed = set(re.findall(
                    r"(?m)^\s*PASS\s+\[[^\]]+\]\s+(?:\(\d+/\d+\)\s+)?(\S+)\s+(\S+)", raw
                ))
                traced = sum((row["package"] + "::" + row["target"], row["test"]) in observed
                             for row in plan["required"])
                run_id = re.search(r"Nextest run ID ([\da-f-]+)", raw)

                def accepted(report):
                    if not native_status or run_id is None or report is None:
                        return False
                    return ET.fromstring(report).get("uuid") == run_id[1]

                report = junit.read_bytes()
                if not accepted(report):
                    failures.append("native baseline could not pair the actual run and JUnit")
                evidence_result = {"native": ran, "traceable_required_cases": traced,
                                   "false_accepts": {
                                       "missing_report": int(accepted(None)),
                                       "stale_report": int(accepted(report.replace(b'uuid="', b'uuid="stale-', 1))),
                                   },
                                   "rust_traceability_claimed": False}
            else:
                record = nextest_evidence(source, artifacts, deadline, cargo_target=target)
                receipt = artifacts / "comparison-record.json"
                _write_json(receipt, record)
                native_status = record["status"] == "PASS"
                lane = {"before": record["source_snapshot"], "after": record["source_snapshot"],
                        "log": str(receipt)}
                validation = validate_rust_lane(source, lane, record)
                if validation:
                    failures.extend(validation)
                junit = Path(record["binding"]["junit_path"])
                original = junit.read_bytes()
                junit.unlink()
                try:
                    missing_accepted = not validate_rust_lane(source, lane, record)
                finally:
                    junit.write_bytes(original)
                stale = original.replace(b'uuid="', b'uuid="stale-', 1)
                try:
                    junit.write_bytes(stale)
                    stale_accepted = not validate_rust_lane(source, lane, record)
                finally:
                    junit.write_bytes(original)
                evidence_result = {
                    "native": record["processes"]["run"], "receipt": str(receipt),
                    "traceable_required_cases": sum(row["status"] == "PASS" for row in record["tests"]),
                    "false_accepts": {"missing_report": int(missing_accepted),
                                      "stale_report": int(stale_accepted)},
                    "rust_traceability_claimed": True,
                }
            round_rows[group + "_native"] = {
                "cargo": cargo, "cargo_check": checked, "valid_diagnostic_positions": positions,
                "nextest": evidence_result,
            }
            if cargo["exit_code"] != 0 or checked["exit_code"] != 0 or not native_status:
                failures.append(group + " native commands failed")
        rounds.append(round_rows)
    medians = {
        variant: statistics.median(
            row[variant + "_navigation"]["duration"] for row in rounds
        )
        for variant in ("A", "B")
    }
    if medians["A"] <= 0 or medians["B"] <= 0:
        failures.append("comparison timing is missing")
    summary = {
        "status": "PASS" if not failures else "BLOCKED",
        "reason": "; ".join(dict.fromkeys(failures)),
        "mode": "warm" if warm else "cold",
        "rounds": rounds,
        "cargo_prewarm": prewarm,
        "first_result_medians": {variant: statistics.median(
            row[variant + "_navigation"]["first_result_seconds"] for row in rounds
            if row[variant + "_navigation"]["first_result_seconds"] is not None
        ) if any(row[variant + "_navigation"]["first_result_seconds"] is not None
                 for row in rounds) else None for variant in ("A", "B")},
        "medians": medians,
        "checks": ROUND_COUNT * 2,
    }
    _write_json(evidence / ("comparison-warm.json" if warm
                             else "comparison-cold.json"), summary)
    return summary


def run_lane(root, lane):
    root = Path(root).resolve(strict=True)
    evidence = _lane_evidence(lane)
    if lane == "navigation":
        result = _navigation_lane(root, evidence)
    elif lane == "cargo-evidence":
        result = _cargo_lane(root, evidence)
    elif lane == "nextest-evidence":
        result = _nextest_lane(root, evidence)
    elif lane == "evidence-negative":
        result = _evidence_negative_lane(root, evidence)
    elif lane in ("comparison-cold", "comparison-warm"):
        result = _comparison_lane(root, evidence, lane == "comparison-warm")
    else:
        raise LaneError("Unknown lane: " + lane)
    result["lane"] = lane
    result["evidence"] = str(evidence)
    _write_json(evidence / "lane-result.json", result)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--lane", choices=LANES, required=True)
    args = parser.parse_args(argv)
    try:
        result = run_lane(args.root, args.lane)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return 0 if result["status"] == "PASS" else 1
    except (
        LaneError,
        RustEvidenceError,
        IsolationError,
        OSError,
        ValueError,
        subprocess.SubprocessError,
        TimeoutError,
    ) as exc:
        print(json.dumps({
            "lane": args.lane,
            "status": "BLOCKED",
            "reason": type(exc).__name__ + ": " + str(exc),
        }, ensure_ascii=False, allow_nan=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
