"""Bind real Cargo and nextest output to the workflow evidence model."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time
import tomllib
import uuid
import xml.etree.ElementTree as ET

try:
    from .contract import digest
    from .snapshot import snapshot
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from workflow.contract import digest
    from workflow.snapshot import snapshot

NEXTEST_PLAN = "nextest-evidence.json"
TEST_ID = re.compile(r"[A-Za-z][A-Za-z0-9_.-]*")
RUN_ID = re.compile(r"[A-Za-z0-9_.-]+")


class RustEvidenceError(RuntimeError):
    pass


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _private_file(path, mode="wb"):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    stream = path.open(mode)
    os.fchmod(stream.fileno(), 0o600)
    return stream


def _evidence_dir(root, evidence):
    root = Path(root).resolve(strict=True)
    evidence = Path(evidence).resolve()
    if evidence == root:
        raise ValueError("Rust evidence must be a dedicated directory")
    if root in evidence.parents:
        relative = evidence.relative_to(root)
        reserved = (
            relative.parts[0] == ".quality"
            or relative.parts[:3] == (
                "docs", "superpowers", "evidence"
            )
        )
        if not reserved:
            raise ValueError(
                "Rust evidence inside the source tree must use a reserved evidence directory"
            )
    if evidence.is_symlink():
        raise ValueError("Rust evidence directory must not be a symlink")
    if evidence.exists():
        if not evidence.is_dir() or any(evidence.iterdir()):
            raise ValueError("Rust evidence directory must be new and empty")
    else:
        evidence.mkdir(parents=True, mode=0o700)
    evidence.chmod(0o700)
    return root, evidence


def _environment(target, extra=None):
    env = os.environ.copy()
    env.update({
        "CARGO_NET_OFFLINE": "true",
        "CARGO_TERM_COLOR": "never",
        "CARGO_TARGET_DIR": str(target),
        "NEXTEST_USER_CONFIG_FILE": "none",
    })
    if extra:
        env.update(extra)
    return env


def _run(argv, cwd, stdout_path, stderr_path, deadline, env, stage):
    started = time.monotonic()
    row = {
        "stage": stage,
        "argv": list(argv),
        "cwd": str(cwd),
        "stdout": str(stdout_path),
        "stderr": str(stderr_path),
        "started": started,
        "exit_code": None,
        "timed_out": False,
        "duration": None,
    }
    remaining = deadline - started
    if remaining <= 0:
        with _private_file(stdout_path), _private_file(stderr_path) as stderr:
            stderr.write(b"deadline expired before command start\n")
        row.update(timed_out=True, exit_code=None, duration=0.0)
    else:
        with _private_file(stdout_path) as stdout, _private_file(stderr_path) as stderr:
            try:
                process = subprocess.Popen(argv, cwd=cwd, env=env, stdout=stdout, stderr=stderr,
                                           start_new_session=True)
            except OSError as exc:
                stderr.write((type(exc).__name__ + ": " + str(exc) + "\n").encode())
                row["exit_code"] = None
            else:
                try:
                    row["exit_code"] = process.wait(timeout=remaining)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.wait(timeout=2)
                    row.update(exit_code=None, timed_out=True)
    row["duration"] = max(0.0, time.monotonic() - started)
    for key in ("stdout", "stderr"):
        path = Path(row[key])
        row[key + "_sha256"] = file_sha256(path)
        row[key + "_size"] = path.stat().st_size
    return row


def _read(record, key):
    return Path(record[key]).read_text(encoding="utf-8", errors="replace")


def versions(root, evidence, deadline, *, include_nextest=True, include_clippy=True):
    target = evidence / "target"
    env = _environment(target)
    result = {}
    for name, argv in (
        ("rustc", ["rustc", "-Vv"]),
        ("cargo", ["cargo", "-V"]),
        ("clippy", ["cargo", "clippy", "-V"]),
        ("nextest", ["cargo", "nextest", "--version"]),
    ):
        if name == "nextest" and not include_nextest:
            continue
        if name == "clippy" and not include_clippy:
            continue
        record = _run(argv, root, evidence / "versions" / (name + ".stdout"),
                      evidence / "versions" / (name + ".stderr"), deadline, env,
                      "version:" + name)
        result[name] = {"record": record, "value": _read(record, "stdout").strip()
                        if record["exit_code"] == 0 else None}
    return result


def parse_cargo_messages(text):
    """Extract compiler diagnostics without discarding the original JSON stream."""
    diagnostics = []
    messages = []
    for line in text.splitlines():
        if not line.startswith("{"):
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if not isinstance(message, dict):
            continue
        messages.append(message)
        if message.get("reason") != "compiler-message":
            continue
        body = message.get("message")
        if not isinstance(body, dict):
            continue
        spans = []
        for span in body.get("spans", []):
            if not isinstance(span, dict):
                continue
            spans.append({
                "file": span.get("file_name"),
                "line_start": span.get("line_start"),
                "line_end": span.get("line_end"),
                "column_start": span.get("column_start"),
                "column_end": span.get("column_end"),
                "byte_start": span.get("byte_start"),
                "byte_end": span.get("byte_end"),
                "is_primary": span.get("is_primary") is True,
            })
        code = body.get("code")
        diagnostics.append({
            "level": body.get("level"),
            "message": body.get("message"),
            "code": code.get("code") if isinstance(code, dict) else None,
            "package_id": message.get("package_id"),
            "target": message.get("target", {}),
            "spans": spans,
        })
    return messages, diagnostics


def _artifact(path, root):
    path = Path(path).resolve(strict=True)
    root = Path(root).resolve(strict=True)
    if root not in path.parents or path.is_symlink() or not path.is_file():
        raise ValueError("Rust artifact escaped evidence directory")
    return {"path": str(path), "sha256": file_sha256(path), "size": path.stat().st_size}


def _bind_artifacts(evidence, *records):
    paths = []
    for record in records:
        if not isinstance(record, dict):
            continue
        for key in ("stdout", "stderr"):
            value = record.get(key)
            if isinstance(value, str):
                paths.append(Path(value))
        nested = record.get("record")
        if isinstance(nested, dict):
            paths.extend(_record_paths(nested))
        for key in ("processes", "commands"):
            values = record.get(key)
            if isinstance(values, list):
                for value in values:
                    paths.extend(_record_paths(value))
            elif isinstance(values, dict):
                for value in values.values():
                    paths.extend(_record_paths(value))
    for path in [*records, *paths]:
        if isinstance(path, (str, Path)):
            candidate = Path(path)
            if candidate.is_file() and not candidate.is_symlink():
                paths.append(candidate)
    unique = {}
    for path in paths:
        resolved = path.resolve(strict=True)
        unique[str(resolved)] = resolved
    return [_artifact(path, evidence) for path in sorted(unique.values())]


def _record_paths(record):
    if not isinstance(record, dict):
        return []
    return [Path(record[key]) for key in ("stdout", "stderr")
            if isinstance(record.get(key), str)]


def _run_id():
    value = os.environ.get("MYCODEX_EVIDENCE_RUN_ID")
    if value is not None and (not isinstance(value, str) or not RUN_ID.fullmatch(value)):
        raise ValueError("Invalid MYCODEX_EVIDENCE_RUN_ID")
    return value


def cargo_features(argv):
    """Capture explicit selectors and implicit feature switches from Cargo argv."""
    features = set()
    args = argv[:argv.index("--")] if "--" in argv else argv
    arguments = iter(args[2:])
    for arg in arguments:
        if arg in ("--features", "-F"):
            value = next(arguments, "")
        elif arg.startswith("--features="):
            value = arg.partition("=")[2]
        elif arg.startswith("-F"):
            value = arg[2:].removeprefix("=")
        else:
            continue
        features.update(value.replace(",", " ").split())
    return {"feature_set": sorted(features), "all_features": "--all-features" in args,
            "default_features": "--no-default-features" not in args}


def _cargo_record(root, evidence, deadline, name, argv, target,
                  inject=None):
    stdout = evidence / "cargo" / (name + ".stdout")
    stderr = evidence / "cargo" / (name + ".stderr")
    env = _environment(target)
    record = _run(argv, root, stdout, stderr, deadline, env, name)
    messages, diagnostics = parse_cargo_messages(_read(record, "stdout"))
    record["diagnostics"] = diagnostics
    record["cargo_messages"] = len(messages)
    record.update(cargo_features(argv))
    if inject:
        record["injected_fault"] = inject
    return record


def _test_summary(text):
    matches = re.findall(r"test result: (ok|FAILED)\. (\d+) passed; (\d+) failed; (\d+) ignored;",
                         text)
    return {
        "suites": len(matches),
        "passed": sum(int(row[1]) for row in matches),
        "failed": sum(int(row[2]) for row in matches),
        "ignored": sum(int(row[3]) for row in matches),
        "ok": bool(matches) and all(row[0] == "ok" for row in matches),
    }


def _copy_workspace(source, destination):
    source = Path(source).resolve(strict=True)
    destination = Path(destination).resolve()

    def ignore(directory, names):
        base = Path(directory)
        excluded = set()
        for name in names:
            path = (base / name).resolve()
            relative = path.relative_to(source) if path != source and source in path.parents else None
            if name in {".git", ".quality", "__pycache__", "target"}:
                excluded.add(name)
            elif relative is not None and (
                relative == Path("docs/superpowers/evidence")
                or Path("docs/superpowers/evidence") in relative.parents
            ):
                excluded.add(name)
            elif path == destination or destination in path.parents:
                excluded.add(name)
        return excluded

    shutil.copytree(source, destination, symlinks=True, ignore=ignore)
    for path in destination.rglob("*"):
        if path.is_symlink():
            raise ValueError("Fixture copy contains a symlink")
    return destination


def _project_cargo_commands(root):
    plan = json.loads((Path(root) / "cargo-evidence.json").read_text(encoding="utf-8"))
    if not isinstance(plan, dict) or set(plan) != {"commands"}:
        raise RustEvidenceError("Invalid Cargo evidence plan")
    commands = plan["commands"]
    if not isinstance(commands, dict) or not commands:
        raise RustEvidenceError("Cargo evidence plan has no approved commands")
    for stage, argv in commands.items():
        if (not TEST_ID.fullmatch(stage) or not isinstance(argv, list)
                or len(argv) < 2 or argv[0] != "cargo"
                or argv[1] not in {"check", "build", "clippy", "test", "fmt"}
                or any(not isinstance(arg, str) or not arg for arg in argv)):
            raise RustEvidenceError("Invalid Cargo evidence command: " + stage)
        if argv[1] in {"check", "build", "clippy"} and "--message-format=json" not in argv:
            raise RustEvidenceError("Cargo compiler evidence requires JSON: " + stage)
    return commands


def _requests_clippy(commands):
    return any(argv[1] == "clippy" for argv in commands.values())


def cargo_project_evidence(root, evidence, deadline=None):
    """Capture approved Cargo commands for a project without fixture mutations."""
    root, evidence = _evidence_dir(root, evidence)
    deadline = deadline or time.monotonic() + 105
    before = snapshot(root)["id"]
    commands = _project_cargo_commands(root)
    toolchain = versions(root, evidence, deadline, include_nextest=False,
                         include_clippy=_requests_clippy(commands))
    records = [
        _cargo_record(root, evidence, deadline, stage, argv, evidence / "target" / stage)
        for stage, argv in commands.items()
    ]
    unchanged = before == snapshot(root)["id"]
    record = {
        "format": "rust-cargo-project", "source_snapshot": before, "source_unchanged": unchanged,
        "run_id": _run_id(), "commands": records, "checks": len(records), "skipped": 0,
        "toolchain_records": {name: value["record"] for name, value in toolchain.items()},
    }
    record["artifacts"] = _bind_artifacts(evidence, *records, *record["toolchain_records"].values())
    errors = []
    _validate_project_cargo(root, record, {item["path"]: item for item in record["artifacts"]}, errors)
    record.update(status="BLOCKED" if errors else "PASS", failures=len(errors), reason="; ".join(errors))
    return record


def cargo_evidence(root, evidence, deadline=None):
    """Run positive and faulted Cargo gates and return source-bound evidence."""
    root, evidence = _evidence_dir(root, evidence)
    deadline = deadline or time.monotonic() + 100
    before = snapshot(root)["id"]
    expected = json.loads((root / "expected.json").read_text(encoding="utf-8"))
    commands = expected["cargo"]["commands"]
    toolchain = versions(root, evidence, deadline)
    records = [
        _cargo_record(root, evidence, deadline, stage, commands[stage], evidence / ("target-" + stage))
        for stage in ("fmt", "check-default", "check-alternate", "clippy", "test", "doctest")
    ]
    summaries = {}
    for record in records:
        if record["stage"] in ("test", "doctest"):
            summaries[record["stage"]] = _test_summary(_read(record, "stdout")
                                                       + _read(record, "stderr"))

    copies = evidence / "faults"
    copies.mkdir(mode=0o700)
    alternate_copy = _copy_workspace(root, copies / "alternate")
    alternate_source = alternate_copy / "nav-adapter/src/lib.rs"
    alternate_source.write_text(
        alternate_source.read_text(encoding="utf-8")
        + "\n#[cfg(feature = \"alternate\")]\n"
        + "pub fn alternate_type_error() -> i32 {\n"
        + "    \"wrong type\"\n"
        + "}\n",
        encoding="utf-8",
    )
    default_control = _cargo_record(
        alternate_copy, copies / "alternate-default", deadline, "fault-default",
        commands["fault-default"], copies / "target-default-control",
    )
    alternate_fault = _cargo_record(
        alternate_copy, copies / "alternate-fault", deadline, "fault-alternate",
        commands["fault-alternate"], copies / "target-alternate-fault",
        inject="alternate-only E0308",
    )

    clippy_copy = _copy_workspace(root, copies / "clippy")
    clippy_source = clippy_copy / "nav-app/src/lib.rs"
    clippy_source.write_text(
        clippy_source.read_text(encoding="utf-8")
        + "\n#[warn(clippy::needless_return)]\n"
        + "pub fn clippy_warning() -> i32 {\n"
        + "    return 1;\n"
        + "}\n",
        encoding="utf-8",
    )
    clippy_fault = _cargo_record(
        clippy_copy, copies / "clippy-evidence", deadline, "fault-clippy",
        commands["fault-clippy"], copies / "target-clippy-fault",
        inject="clippy::needless_return",
    )
    records.extend((default_control, alternate_fault, clippy_fault))

    after = snapshot(root)["id"]
    version_ok = all(toolchain[name]["record"]["exit_code"] == 0 and toolchain[name]["value"]
                     for name in toolchain)
    positive = all(record["exit_code"] == 0 and not record["timed_out"]
                   for record in records[:6])
    test_ok = all(item["ok"] and item["passed"] > 0 and item["failed"] == 0
                  and item["ignored"] == 0 for item in summaries.values())
    default_passed = default_control["exit_code"] == 0
    alternate_error = next(
        (diag for diag in alternate_fault["diagnostics"]
         if diag["code"] == "E0308" and any(span["is_primary"] and
                                            str(span["file"]).endswith("nav-adapter/src/lib.rs")
                                            for span in diag["spans"])),
        None,
    )
    clippy_error = next(
        (diag for diag in clippy_fault["diagnostics"]
         if diag["code"] == "clippy::needless_return"
         and any(span["is_primary"] and str(span["file"]).endswith("nav-app/src/lib.rs")
                 for span in diag["spans"])),
        None,
    )
    failures = []
    if not version_ok: failures.append("tool versions unavailable")
    if not positive: failures.append("positive Cargo gate failed")
    if not test_ok: failures.append("missing, skipped, failed or empty Rust tests")
    if not default_passed: failures.append("default feature control failed")
    if alternate_fault["exit_code"] == 0 or alternate_error is None:
        failures.append("alternate feature did not expose E0308")
    if clippy_fault["exit_code"] == 0 or clippy_error is None:
        failures.append("Clippy did not expose needless_return")
    if before != after: failures.append("source changed during Cargo evidence")
    artifact_records = list(records)
    artifact_records.extend(value["record"] for value in toolchain.values())
    full = {
        "format": "rust-cargo",
        "status": "BLOCKED" if failures else "PASS",
        "reason": "; ".join(failures),
        "source_snapshot": before,
        "source_unchanged": before == after,
        "run_id": _run_id(),
        "toolchain": {name: value["value"] for name, value in toolchain.items()},
        "toolchain_records": {
            name: value["record"] for name, value in toolchain.items()
        },
        "commands": records,
        "test_summary": summaries,
        "fault_checks": {
            "default_control_exit": default_control["exit_code"],
            "alternate_error": alternate_error,
            "clippy_error": clippy_error,
        },
    }
    full["artifacts"] = _bind_artifacts(evidence, *artifact_records)
    receipt = evidence / "cargo-evidence.json"
    receipt.write_text(json.dumps(full, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    receipt.chmod(0o600)
    return full


def _nextest_id(package, binary_id, test):
    target = binary_id.split("::", 1)[1] if "::" in binary_id else binary_id
    raw = f"nextest.{package}.{target}.{test}"
    result = re.sub(r"[^A-Za-z0-9_.-]+", "-", raw)
    if not TEST_ID.fullmatch(result):
        raise RustEvidenceError("Cannot construct a stable nextest identity")
    return result


def nextest_list_cases(document):
    if not isinstance(document, dict) or not isinstance(document.get("rust-suites"), dict):
        raise RustEvidenceError("Invalid nextest list JSON")
    selected = []
    filtered = []
    seen = set()
    for suite_name, suite in document["rust-suites"].items():
        if not isinstance(suite, dict) or not isinstance(suite.get("testcases"), dict):
            continue
        for test_name, detail in suite["testcases"].items():
            if not isinstance(detail, dict):
                raise RustEvidenceError("Invalid nextest testcase detail")
            status = detail.get("filter-match", {}).get("status")
            identity = _nextest_id(suite.get("package-name", "unknown"),
                                   suite.get("binary-id", suite_name), test_name)
            row = {
                "id": identity,
                "package": suite.get("package-name"),
                "binary_id": suite.get("binary-id"),
                "test": test_name,
                "ignored": detail.get("ignored") is True,
            }
            if status == "matches":
                if identity in seen:
                    raise RustEvidenceError("Duplicate nextest identity in list")
                seen.add(identity)
                selected.append(row)
            elif status == "mismatch":
                row["filter_reason"] = detail["filter-match"].get("reason")
                filtered.append(row)
    return selected, filtered


def parse_junit(path, *, allow_flaky=False):
    try:
        tree = ET.parse(path)
    except (OSError, ET.ParseError) as exc:
        raise RustEvidenceError("Invalid or missing JUnit report") from exc
    cases = []
    seen = set()
    for suite in tree.getroot().iter("testsuite"):
        suite_name = suite.attrib.get("name")
        if not suite_name:
            raise RustEvidenceError("JUnit suite lacks a name")
        for case in suite.findall("testcase"):
            name = case.attrib.get("name")
            classname = case.attrib.get("classname")
            if not name or not classname:
                raise RustEvidenceError("JUnit case lacks name or classname")
            key = (classname, name)
            if key in seen:
                raise RustEvidenceError("Duplicate JUnit testcase identity")
            seen.add(key)
            flaky = case.find("flakyFailure") is not None or case.find("flakyError") is not None
            failure_elements = [element for element in case if element.tag in {"failure", "error"}]
            if case.find("failure") is not None or case.find("error") is not None:
                status = "FAIL"
            elif flaky and not allow_flaky:
                status = "FAIL"
            elif case.find("skipped") is not None:
                status = "SKIP"
            else:
                status = "PASS"
            row = {"suite": classname, "test": name, "status": status, "flaky": flaky}
            if any("timeout" in element.get("type", "").lower() for element in failure_elements):
                row["timed_out"] = True
            cases.append(row)
    return cases


def _junit_match(cases, listed):
    by_key = {(row["binary_id"], row["test"]): row for row in listed}
    matched = {}
    extras = []
    for case in cases:
        row = by_key.get((case["suite"], case["test"]))
        if row is None:
            extras.append(case)
            continue
        matched[row["id"]] = case
    return matched, extras


def _nextest_outcomes(cases, run, retries):
    categories = []
    for case in cases:
        outcome = "TIMEOUT" if case.get("timed_out") else "FLAKY" if case["flaky"] else case["status"]
        retry = "observed" if case["flaky"] else "unknown" if retries else "disabled"
        categories.append({**case, "outcome": outcome, "retry_observation": retry})
    categories.sort(key=lambda case: (case["suite"], case["test"]))
    if run["timed_out"] or any(case.get("timed_out") for case in cases):
        outcome = "TIMEOUT"
    elif run["exit_code"] == 0:
        outcome = "COMPLETED"
    elif run["exit_code"] == 101:
        outcome = "BUILD_FAILED"
    elif run["exit_code"] == 4:
        outcome = "NO_TESTS"
    elif any(case["outcome"] == "FAIL" for case in categories):
        outcome = "TEST_FAILED"
    elif cases and all(case["outcome"] == "SKIP" for case in categories):
        outcome = "NO_TESTS"
    else:
        outcome = "PROCESS_FAILED"
    return {"run": outcome, "cases": categories}


def _toml_value(value):
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{json.dumps(key)} = {_toml_value(item)}"
                                 for key, item in value.items()) + " }"
    if isinstance(value, list):
        return "[" + ", ".join(map(_toml_value, value)) + "]"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (int, float)):
        return repr(value)
    return value.isoformat()


def _write_nextest_config(path, config):
    with _private_file(path, "w") as stream:
        for key, value in config.items():
            stream.write(f"{json.dumps(key, ensure_ascii=False)} = {_toml_value(value)}\n")


def _effective_nextest_config(root, plan, junit):
    source = Path(root) / ".config/nextest.toml"
    config = tomllib.loads(source.read_text(encoding="utf-8"))
    profiles = config.get("profile", {})
    profile = profiles.get(plan["profile"])
    if not isinstance(profile, dict):
        raise RustEvidenceError("Approved nextest profile is missing from project configuration")
    effective = {}
    name = plan["profile"]
    visited = set()
    while name in profiles:
        if name in visited:
            raise RustEvidenceError("Cyclic nextest profile inheritance")
        visited.add(name)
        current = profiles[name]
        for key in ("retries", "default-filter"):
            if key in current:
                effective.setdefault(key, current[key])
        name = current.get("inherits", "default" if name != "default" else None)
    if (effective.get("retries", 0) != plan["retries"]
            or effective.get("default-filter", "all()") != plan["filterset"]):
        raise RustEvidenceError("Project nextest retry or filter does not match approved plan")
    config.setdefault("store", {})["dir"] = str(junit.parent / "nextest-store")
    profile.setdefault("junit", {}).update(path=str(junit), **{"report-skipped": "all"})
    return config


def _load_nextest_plan(root):
    path = Path(root) / NEXTEST_PLAN
    try:
        plan = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RustEvidenceError("Missing or invalid nextest evidence plan") from exc
    required_keys = {
        "version", "argv", "profile", "default_profile", "cargo_profile",
        "filterset", "features", "retries", "flaky_policy", "required",
    }
    if (not isinstance(plan, dict) or not required_keys <= set(plan)
            or set(plan) - required_keys - {"cargo_args", "lane"} or plan["version"] != 1):
        raise RustEvidenceError("Invalid nextest evidence plan")
    argv = plan["argv"]
    if (not isinstance(argv, list) or len(argv) != 2
            or argv[0] not in {"cargo", "cargo-nextest"}
            or not all(isinstance(item, str) and item for item in argv)):
        raise RustEvidenceError("Nextest plan has an invalid approved argv")
    for key in ("profile", "default_profile", "filterset", "flaky_policy"):
        if not isinstance(plan[key], str) or not plan[key]:
            raise RustEvidenceError("Nextest plan lacks " + key)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", plan["profile"]):
        raise RustEvidenceError("Nextest plan has an invalid profile")
    for key in ("profile", "default_profile", "cargo_profile", "lane"):
        if key == "lane":
            plan.setdefault(key, "nextest-evidence")
        if not isinstance(plan[key], str) or not TEST_ID.fullmatch(plan[key]):
            raise RustEvidenceError("Nextest plan has an invalid " + key)
    args = plan.setdefault("cargo_args", ["--workspace", "--locked", "--offline"])
    if not isinstance(args, list) or any(not isinstance(arg, str) or not arg for arg in args):
        raise RustEvidenceError("Nextest plan has invalid Cargo arguments")
    reserved = {"--profile", "--cargo-profile", "--config-file", "--user-config-file", "--target-dir",
                "--features", "--message-format", "--no-tests", "--"}
    if any(arg.partition("=")[0] in reserved for arg in args):
        raise RustEvidenceError("Nextest Cargo arguments conflict with evidence configuration")
    if (type(plan["retries"]) is not int or plan["retries"] < 0
            or plan["flaky_policy"] not in {"blocked", "allowed"}):
        raise RustEvidenceError("Nextest plan has an invalid retry policy")
    if (not isinstance(plan["features"], list)
            or len(plan["features"]) != len(set(plan["features"]))
            or any(not isinstance(item, str)
                   or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./+-]{0,127}", item)
                   for item in plan["features"])):
        raise RustEvidenceError("Nextest plan has invalid features")
    if not isinstance(plan["required"], list) or not plan["required"]:
        raise RustEvidenceError("Nextest plan has no required cases")
    ids = set()
    for row in plan["required"]:
        if (not isinstance(row, dict)
                or set(row) != {"id", "package", "target", "test", "acceptance"}):
            raise RustEvidenceError("Nextest plan has a malformed required case")
        if not isinstance(row["id"], str) or not TEST_ID.fullmatch(row["id"]) or row["id"] in ids:
            raise RustEvidenceError("Nextest plan has an invalid or duplicate identity")
        ids.add(row["id"])
        if any(not isinstance(row[key], str) or not row[key]
               for key in ("package", "target", "test")):
            raise RustEvidenceError("Nextest plan has incomplete case identity")
        if (not isinstance(row["acceptance"], list) or not row["acceptance"]
                or len(row["acceptance"]) != len(set(row["acceptance"]))
                or any(not isinstance(item, str) or not TEST_ID.fullmatch(item)
                       for item in row["acceptance"])):
            raise RustEvidenceError("Nextest plan has an invalid acceptance mapping")
    return plan


def _required_nextest_rows(plan, selected):
    by_id = {row["id"]: row for row in selected}
    required = []
    for expected in plan["required"]:
        row = by_id.get(expected["id"])
        if row is None or row.get("ignored"):
            raise RustEvidenceError("Required nextest case is not selected: " + expected["id"])
        target = row["binary_id"].split("::", 1)[1] if "::" in row["binary_id"] else row["binary_id"]
        if (row["package"], target, row["test"]) != (
                expected["package"], expected["target"], expected["test"]):
            raise RustEvidenceError("Required nextest case identity differs")
        required.append((expected, row))
    if len(by_id) != len(required):
        raise RustEvidenceError("Nextest selection contains unapproved executed cases")
    return required


def _nextest_argv(plan, action, profile, config):
    features = ["--features", ",".join(plan["features"])] if plan["features"] else []
    cargo_profile = ["--cargo-profile", plan["cargo_profile"]] if plan["cargo_profile"] != "test" else []
    tail = ["--no-tests", "fail"] if action == "run" else ["--message-format", "json"]
    return [*plan["argv"], action, *plan["cargo_args"], "--profile", profile, *cargo_profile,
            *features, "--config-file", str(config), "--user-config-file", "none", *tail]


def _nextest_features(argv):
    settings = cargo_features(argv)
    settings["features"] = settings.pop("feature_set")
    return settings


def nextest_evidence(root, evidence, deadline=None, *, cargo_target=None):
    """Run list and JUnit-backed nextest execution, returning runner JSON fields."""
    root, evidence = _evidence_dir(root, evidence)
    deadline = deadline or time.monotonic() + 100
    plan = _load_nextest_plan(root)
    before = snapshot(root)["id"]
    toolchain = versions(root, evidence, deadline, include_clippy=False)
    if not toolchain["nextest"]["value"]:
        raise RustEvidenceError("cargo-nextest is unavailable")
    config = evidence / "nextest-evidence.toml"
    plan_copy = evidence / NEXTEST_PLAN
    with _private_file(plan_copy) as stream:
        stream.write(
            (root / NEXTEST_PLAN).read_bytes()
        )
    junit = evidence / "junit.xml"
    _write_nextest_config(config, _effective_nextest_config(root, plan, junit))
    target = cargo_target if cargo_target is not None else evidence / "target"
    env = _environment(target)
    list_default = _run(
        _nextest_argv(plan, "list", plan["default_profile"], config),
        root, evidence / "list-default.stdout", evidence / "list-default.stderr",
        deadline, env, "nextest-list-default",
    )
    list_evidence = _run(
        _nextest_argv(plan, "list", plan["profile"], config),
        root, evidence / "list-evidence.stdout", evidence / "list-evidence.stderr",
        deadline, env, "nextest-list-evidence",
    )
    run = _run(
        _nextest_argv(plan, "run", plan["profile"], config),
        root, evidence / "run.stdout", evidence / "run.stderr", deadline, env, "nextest-run",
    )
    failures = []
    selected = []
    filtered = []
    default_selected = []
    try:
        selected, filtered = nextest_list_cases(json.loads(_read(list_evidence, "stdout")))
        default_selected, _ = nextest_list_cases(json.loads(_read(list_default, "stdout")))
        required = _required_nextest_rows(plan, selected)
    except (ValueError, RustEvidenceError) as exc:
        required = []
        failures.append(str(exc))
    expected = [row["id"] for row in plan["required"]]
    actual = sorted(row["id"] for row in selected if not row["ignored"])
    if actual != sorted(expected):
        failures.append("nextest selected identities differ from the approved plan")
    try:
        junit_cases = parse_junit(junit, allow_flaky=plan["flaky_policy"] == "allowed")
    except RustEvidenceError as exc:
        junit_cases = []
        failures.append(str(exc))
    matched, extras = _junit_match(junit_cases, selected)
    tests = []
    for expected_row, _ in required:
        expected_id = expected_row["id"]
        case = matched.get(expected_id)
        if case is None:
            tests.append({"id": expected_id, "lane": plan["lane"],
                          "acceptance": list(expected_row["acceptance"]), "status": "FAIL"})
            failures.append("required nextest case is missing: " + expected_id)
        else:
            tests.append({"id": expected_id, "lane": plan["lane"],
                          "acceptance": list(expected_row["acceptance"]), "status": case["status"]})
            if case["flaky"] and plan["flaky_policy"] != "allowed":
                failures.append("flaky nextest case requires approved policy: " + expected_id)
            if case["status"] != "PASS":
                failures.append("required nextest case did not pass: " + expected_id)
    for case in extras:
        if case["status"] != "SKIP":
            failures.append("JUnit contains an unlisted executed case")
    if run["exit_code"] != 0 or run["timed_out"]:
        failures.append("nextest process did not exit successfully")
    if before != snapshot(root)["id"]:
        failures.append("source changed during nextest evidence")
    artifacts = _bind_artifacts(
        evidence, plan_copy, config, junit, list_default, list_evidence, run,
        *[value["record"] for value in toolchain.values()],
    )
    skipped = sum(row["status"] == "SKIP" for row in tests)
    failed = sum(row["status"] == "FAIL" for row in tests)
    result = {
        "format": "rust-nextest",
        "checks": len(tests),
        "skipped": skipped,
        "failures": failed,
        "tests": tests,
        "outcomes": _nextest_outcomes(junit_cases, run, plan["retries"]),
        "status": "BLOCKED" if failures else "PASS",
        "reason": "; ".join(dict.fromkeys(failures)),
        "artifacts": artifacts,
        "source_snapshot": before,
        "run_id": _run_id(),
        "toolchain_records": {
            name: value["record"] for name, value in toolchain.items()
        },
        "binding": {
            "source_snapshot": before,
            "profile": plan["profile"],
            "cargo_profile": plan["cargo_profile"],
            "packages": sorted({row["package"] for row in selected if row["package"]}),
            "targets": sorted({row["binary_id"] for row in selected if row["binary_id"]}),
            **_nextest_features(run["argv"]),
            "filterset": "profile." + plan["profile"] + ".default-filter",
            "selected": actual,
            "filtered": [row["id"] for row in filtered],
            "default_profile_selected": sorted(row["id"] for row in default_selected),
            "nextest_version": toolchain["nextest"]["value"],
            "cargo_version": toolchain["cargo"]["value"],
            "config_sha256": file_sha256(config),
            "junit_sha256": file_sha256(junit) if junit.is_file() else None,
            "manifest_path": str(plan_copy),
            "manifest_sha256": file_sha256(plan_copy),
            "manifest_digest": digest(plan),
            "junit_path": str(junit),
        },
        "processes": {
            "default_list": list_default,
            "evidence_list": list_evidence,
            "run": run,
        },
    }
    return result


def _artifact_path(record, path_value, artifact_by_path, errors, label):
    if not isinstance(path_value, str):
        errors.append(label + " path missing")
        return None
    try:
        resolved = Path(path_value).resolve(strict=True)
    except OSError:
        errors.append(label + " is missing")
        return None
    artifact = artifact_by_path.get(str(resolved))
    if artifact is None:
        errors.append(label + " is not bound")
        return None
    try:
        data = resolved.read_bytes()
    except OSError:
        errors.append(label + " is missing")
        return None
    if (file_sha256(resolved) != artifact.get("sha256")
            or resolved.stat().st_size != artifact.get("size")):
        errors.append(label + " changed")
        return None
    return resolved, data


def _validate_process(process, artifact_by_path, errors, label, expected_exit=0):
    if not isinstance(process, dict):
        errors.append(label + " process record is malformed")
        return None
    stage = process.get("stage")
    argv = process.get("argv")
    cwd = process.get("cwd")
    if (not isinstance(stage, str) or not stage
            or not isinstance(argv, list) or not argv
            or any(not isinstance(item, str) or not item for item in argv)
            or not isinstance(cwd, str) or not cwd):
        errors.append(label + " process metadata is malformed")
    if process.get("timed_out") is not False:
        errors.append(label + " timed out")
    if expected_exit == 0 and process.get("exit_code") != 0:
        errors.append(label + " exit status changed")
    elif expected_exit == "nonzero" and (
            type(process.get("exit_code")) is not int or process["exit_code"] == 0):
        errors.append(label + " did not expose the injected failure")
    stdout = _artifact_path(process, process.get("stdout"), artifact_by_path, errors,
                            label + " stdout")
    stderr = _artifact_path(process, process.get("stderr"), artifact_by_path, errors,
                            label + " stderr")
    if stdout is None or stderr is None:
        return None
    return stdout[1].decode("utf-8", errors="replace"), stderr[1].decode("utf-8", errors="replace")


def _validate_project_cargo(root, record, artifacts, errors):
    commands = _project_cargo_commands(root)
    rows = record["commands"]
    if (not isinstance(rows, list) or [row.get("stage") for row in rows] != list(commands)
            or record["checks"] != len(commands) or record["source_unchanged"] is not True):
        errors.append("Rust Cargo record differs from the approved project plan")
        return
    for row in rows:
        stage = row["stage"]
        argv = commands[stage]
        if row["argv"] != argv or row["cwd"] != str(Path(root).resolve()):
            errors.append("Rust Cargo command or cwd changed: " + stage)
        if any(row.get(key) != value for key, value in cargo_features(argv).items()):
            errors.append("Rust Cargo feature selection changed: " + stage)
        output = _validate_process(row, artifacts, errors, stage)
        if output is None:
            continue
        messages, diagnostics = parse_cargo_messages(output[0])
        if row["diagnostics"] != diagnostics or row["cargo_messages"] != len(messages):
            errors.append("Rust Cargo diagnostics changed: " + stage)
        if "--message-format=json" in argv and [
            item.get("success") for item in messages if item["reason"] == "build-finished"
        ] != [True]:
            errors.append("Rust Cargo build completion missing: " + stage)
        if argv[1] == "test":
            summary = _test_summary(output[0] + output[1])
            if not summary["ok"] or not summary["passed"] or summary["failed"] or summary["ignored"]:
                errors.append("Rust Cargo required tests did not pass: " + stage)
    tools = ("rustc", "cargo", "clippy") if _requests_clippy(commands) else ("rustc", "cargo")
    if set(record["toolchain_records"]) != set(tools):
        errors.append("Rust Cargo toolchain records differ from approved commands")
    for name in tools:
        output = _validate_process(record["toolchain_records"].get(name), artifacts, errors, name)
        if output is not None and not output[0].strip():
            errors.append("Rust Cargo version evidence is missing: " + name)


def _validate_cargo_evidence(root, record, artifact_by_path, errors):
    commands = record.get("commands")
    stages = ["fmt", "check-default", "check-alternate", "clippy", "test",
              "doctest", "fault-default", "fault-alternate", "fault-clippy"]
    if (not isinstance(commands, list)
            or [row.get("stage") for row in commands if isinstance(row, dict)] != stages
            or len(commands) != len(stages)):
        errors.append("Rust Cargo commands are missing")
        return
    approved = json.loads((Path(root) / "expected.json").read_text())["cargo"]["commands"]
    recomputed_summaries = {}
    for command in commands:
        if not isinstance(command, dict):
            errors.append("Rust Cargo command is malformed")
            continue
        stage = command.get("stage")
        if command.get("argv") != approved.get(stage):
            errors.append("Rust Cargo command differs from the approved argv")
        if any(command.get(key) != value for key, value in cargo_features(approved[stage]).items()):
            errors.append("Rust Cargo fixture feature selection changed: " + stage)
        expected_exit = "nonzero" if stage in {"fault-alternate", "fault-clippy"} else 0
        output = _validate_process(command, artifact_by_path, errors,
                                   "Rust Cargo " + str(stage), expected_exit)
        if output is None:
            continue
        stdout, stderr = output
        messages, diagnostics = parse_cargo_messages(stdout)
        if command.get("diagnostics") != diagnostics:
            errors.append("Rust Cargo diagnostics changed")
        if command.get("cargo_messages") != len(messages):
            errors.append("Rust Cargo message count changed")
        if stage in ("test", "doctest"):
            recomputed_summaries[stage] = _test_summary(stdout + stderr)
        if "--message-format=json" in command["argv"]:
            finished = [row.get("success") for row in messages if row.get("reason") == "build-finished"]
            if finished != [expected_exit == 0]:
                errors.append("Rust Cargo build completion does not match exit status")
    if record.get("test_summary") != recomputed_summaries:
        errors.append("Rust Cargo test summary changed")
    if set(recomputed_summaries) != {"test", "doctest"} or any(
        not summary["ok"] or not summary["passed"] or summary["failed"] or summary["ignored"]
        for summary in recomputed_summaries.values()
    ):
        errors.append("Rust Cargo required tests did not pass")
    faults = record.get("fault_checks")
    if not isinstance(faults, dict):
        errors.append("Rust Cargo fault checks are missing")
    else:
        alternate = next(
            (command for command in commands
             if isinstance(command, dict) and command.get("stage") == "fault-alternate"),
            None,
        )
        clippy = next(
            (command for command in commands
             if isinstance(command, dict) and command.get("stage") == "fault-clippy"),
            None,
        )
        alternate_error = next(
            (diag for diag in (alternate or {}).get("diagnostics", [])
             if diag.get("code") == "E0308"
             and any(span.get("is_primary")
                     and str(span.get("file")).endswith("nav-adapter/src/lib.rs")
                     for span in diag.get("spans", []))),
            None,
        )
        clippy_error = next(
            (diag for diag in (clippy or {}).get("diagnostics", [])
             if diag.get("code") == "clippy::needless_return"
             and any(span.get("is_primary")
                     and str(span.get("file")).endswith("nav-app/src/lib.rs")
                     for span in diag.get("spans", []))),
            None,
        )
        if (alternate_error is None or clippy_error is None
                or faults.get("default_control_exit") != 0
                or faults.get("alternate_error") != alternate_error
                or faults.get("clippy_error") != clippy_error):
            errors.append("Rust Cargo fault diagnostics changed")
    toolchain = record.get("toolchain_records")
    if not isinstance(toolchain, dict) or set(toolchain) != {
            "rustc", "cargo", "clippy", "nextest"}:
        errors.append("Rust toolchain records are missing")
    else:
        for name, process in toolchain.items():
            output = _validate_process(process, artifact_by_path, errors,
                                       "Rust toolchain " + name)
            if output is not None and not output[0].strip():
                errors.append("Rust toolchain version output is empty")
    if record.get("status") != "PASS" or record.get("source_unchanged") is not True:
        errors.append("Rust Cargo evidence did not pass")


def _nextest_manifest_from_record(record, binding, artifact_by_path, errors):
    found = _artifact_path(record, binding.get("manifest_path"), artifact_by_path, errors,
                           "Rust nextest approved plan")
    if found is None:
        return None, None
    path, _ = found
    try:
        normalized = _load_nextest_plan(path.parent)
    except (UnicodeError, ValueError, RustEvidenceError):
        errors.append("Rust nextest approved plan is invalid")
        return None, None
    if path.name != NEXTEST_PLAN or file_sha256(path) != binding.get("manifest_sha256"):
        errors.append("Rust nextest approved plan changed")
        return None, None
    if digest(normalized) != binding.get("manifest_digest"):
        errors.append("Rust nextest approved plan digest changed")
        return None, None
    return path, normalized


def _validate_nextest_evidence(root, record, lane, binding, artifact_by_path, errors):
    tests = record.get("tests")
    if not isinstance(tests, list) or not tests:
        errors.append("Rust lane has no test identities")
        return
    ids = [row.get("id") for row in tests if isinstance(row, dict)]
    if len(ids) != len(tests) or len(ids) != len(set(ids)):
        errors.append("Rust lane has malformed or duplicate test identities")
    if any(not isinstance(value, str) or not TEST_ID.fullmatch(value) for value in ids):
        errors.append("Rust lane has an invalid test identity")
    if ids and sorted(binding.get("selected", [])) != sorted(ids):
        errors.append("Rust lane selected identity binding changed")
    counts = {
        "checks": len(tests),
        "skipped": sum(row.get("status") == "SKIP" for row in tests
                       if isinstance(row, dict)),
        "failures": sum(row.get("status") == "FAIL" for row in tests
                        if isinstance(row, dict)),
    }
    if any(record.get(key) != value for key, value in counts.items()):
        errors.append("Rust lane test counts changed")

    manifest, plan = _nextest_manifest_from_record(record, binding, artifact_by_path, errors)
    if plan is None:
        return
    if plan != _load_nextest_plan(root):
        errors.append("Rust nextest approved plan differs from source")
    if binding.get("profile") != plan["profile"]:
        errors.append("Rust lane nextest profile changed")
    if binding.get("cargo_profile") != plan["cargo_profile"]:
        errors.append("Rust lane Cargo profile changed")
    expected_filterset = "profile." + plan["profile"] + ".default-filter"
    if binding.get("filterset") != expected_filterset:
        errors.append("Rust lane filterset binding changed")

    processes = record.get("processes")
    if not isinstance(processes, dict) or set(processes) != {
            "default_list", "evidence_list", "run"}:
        errors.append("Rust nextest processes are missing")
        return
    toolchain = record.get("toolchain_records", {})
    if set(toolchain) != {"rustc", "cargo", "nextest"}:
        errors.append("Rust nextest toolchain records differ from approved commands")
    for name in ("rustc", "cargo", "nextest"):
        output = _validate_process(toolchain.get(name), artifact_by_path, errors,
                                   "Rust toolchain " + name)
        if output is not None and (not output[0].strip()
                or (name in {"cargo", "nextest"}
                    and output[0].strip() != binding.get(name + "_version"))):
            errors.append("Rust toolchain version changed: " + name)
    process_output = {}
    config = manifest.with_name("nextest-evidence.toml")
    junit = manifest.with_name("junit.xml")
    for path, label in ((config, "config"), (junit, "junit")):
        found = _artifact_path(record, str(path), artifact_by_path, errors,
                               "Rust nextest " + label)
        if found is None:
            return
        if hashlib.sha256(found[1]).hexdigest() != binding.get(label + "_sha256"):
            errors.append("Rust nextest " + label + " digest changed")
    if binding.get("junit_path") != str(junit):
        errors.append("Rust nextest JUnit path changed")
    if tomllib.loads(config.read_text(encoding="utf-8")) != _effective_nextest_config(root, plan, junit):
        errors.append("Rust nextest config differs from the approved plan")
    for name, process in processes.items():
        process_output[name] = _validate_process(
            process, artifact_by_path, errors, "Rust nextest " + name
        )
        action = "run" if name == "run" else "list"
        profile_name = plan["default_profile"] if name == "default_list" else plan["profile"]
        expected_argv = _nextest_argv(plan, action, profile_name, config)
        if process.get("argv") != expected_argv or process.get("cwd") != str(Path(root).resolve()):
            errors.append("Rust nextest process command or cwd changed")
        if any(binding.get(key) != value for key, value in _nextest_features(expected_argv).items()):
            errors.append("Rust lane feature binding changed")
    if any(value is None for value in process_output.values()):
        return
    try:
        selected, filtered = nextest_list_cases(
            json.loads(process_output["evidence_list"][0])
        )
        default_selected, _ = nextest_list_cases(
            json.loads(process_output["default_list"][0])
        )
        required = _required_nextest_rows(plan, selected)
        junit_cases = parse_junit(junit, allow_flaky=plan["flaky_policy"] == "allowed")
        run_ids = re.findall(r"Nextest run ID ([\da-f-]+) with nextest profile: ([\w.-]+)",
                             process_output["run"][1])
        junit_id = ET.parse(junit).getroot().get("uuid")
        if not junit_id or run_ids != [(junit_id, plan["profile"])]:
            errors.append("Rust nextest JUnit run identity changed")
    except (OSError, TypeError, ValueError, RustEvidenceError) as exc:
        errors.append("Rust nextest raw evidence cannot be reconstructed: " + str(exc))
        return
    actual = sorted(row["id"] for row in selected if not row["ignored"])
    if binding.get("selected") != actual:
        errors.append("Rust lane selected identity binding changed")
    for key, field in (("packages", "package"), ("targets", "binary_id")):
        if binding.get(key) != sorted({row[field] for row in selected}):
            errors.append("Rust nextest " + key + " changed")
    if binding.get("filtered") != [row["id"] for row in filtered]:
        errors.append("Rust lane filtered identity binding changed")
    if binding.get("default_profile_selected") != sorted(
            row["id"] for row in default_selected):
        errors.append("Rust lane default profile selection changed")
    matched, extras = _junit_match(junit_cases, selected)
    reconstructed = []
    for expected, _ in required:
        case = matched.get(expected["id"])
        status = case["status"] if case is not None else "FAIL"
        if case is None:
            errors.append("required nextest case is missing: " + expected["id"])
        if case is not None and case["flaky"] and plan["flaky_policy"] != "allowed":
            errors.append("flaky nextest case requires approved policy: " + expected["id"])
        if status != "PASS":
            errors.append("required nextest case did not pass: " + expected["id"])
        reconstructed.append({
            "id": expected["id"],
            "lane": plan["lane"],
            "acceptance": list(expected["acceptance"]),
            "status": status,
        })
    if tests != reconstructed:
        errors.append("Rust lane tests differ from raw nextest evidence")
    if record.get("outcomes") != _nextest_outcomes(
        junit_cases, processes["run"], plan["retries"]
    ):
        errors.append("Rust nextest outcomes differ from raw evidence")
    if any(case["status"] != "SKIP" for case in extras):
        errors.append("JUnit contains an unlisted executed case")



def validate_rust_lane(root, lane, record):
    """Reconstruct Rust evidence from the raw files bound in its run directory."""
    if not isinstance(record, dict) or record.get("format") not in (
            "rust-cargo", "rust-cargo-project", "rust-nextest"):
        return ["Rust lane has an unsupported evidence format"]
    if not isinstance(record.get("artifacts"), list) or not record["artifacts"]:
        return ["Rust lane lacks artifact binding"]
    errors = []
    raw_binding = record.get("binding")
    binding = raw_binding if isinstance(raw_binding, dict) else {}
    if record["format"] == "rust-nextest" and not raw_binding:
        errors.append("Rust lane lacks binding metadata")
    if (record.get("source_snapshot") != lane["before"]
            or lane["before"] != lane["after"]):
        errors.append("Rust lane source snapshot changed")
    elif raw_binding and binding.get("source_snapshot") != lane["before"]:
        errors.append("Rust lane binding source snapshot changed")
    if (lane.get("evidence_run_id") is not None
            and record.get("run_id") != lane["evidence_run_id"]):
        errors.append("Rust lane run id changed")
    if record.get("run_id") is not None and (
            not isinstance(record["run_id"], str)
            or not RUN_ID.fullmatch(record["run_id"])):
        errors.append("Rust lane run id is invalid")

    artifact_by_path = {}
    parent = Path(lane["log"]).resolve().parent
    if "evidence_dir" in lane:
        declared = Path(lane["evidence_dir"])
        resolved = declared.resolve()
        if declared != resolved or parent not in resolved.parents:
            return ["Rust evidence directory escaped the lane log directory"]
        parent = resolved
    for artifact in record["artifacts"]:
        if (not isinstance(artifact, dict)
                or set(artifact) != {"path", "sha256", "size"}):
            errors.append("Rust artifact binding is malformed")
            continue
        try:
            path = Path(artifact["path"])
            resolved = path.resolve(strict=True)
        except (KeyError, OSError, TypeError):
            errors.append("Rust artifact is missing")
            continue
        if str(resolved) in artifact_by_path:
            errors.append("Rust artifact binding is duplicated")
        artifact_by_path[str(resolved)] = artifact
        if path.is_symlink() or parent not in resolved.parents or not resolved.is_file():
            errors.append("Rust artifact escaped the run directory")
        elif file_sha256(resolved) != artifact.get("sha256"):
            errors.append("Rust artifact changed")
        elif resolved.stat().st_size != artifact.get("size"):
            errors.append("Rust artifact size changed")
    try:
        if record["format"] == "rust-cargo":
            _validate_cargo_evidence(root, record, artifact_by_path, errors)
        elif record["format"] == "rust-cargo-project":
            _validate_project_cargo(root, record, artifact_by_path, errors)
            if record.get("status") != "PASS" or record.get("failures") != 0 or record.get("skipped") != 0:
                errors.append("Rust Cargo project evidence did not pass")
        else:
            _validate_nextest_evidence(root, record, lane, binding, artifact_by_path, errors)
    except (KeyError, TypeError, AttributeError, ValueError, OSError, RustEvidenceError) as exc:
        errors.append("Invalid Rust evidence: " + str(exc))
    return list(dict.fromkeys(errors))


def _contract(plan):
    acceptance = sorted({
        item for row in plan["required"] for item in row["acceptance"]
    })
    return {
        "version": 1,
        "requirements": [{
            "id": "REQ-RUST",
            "source": "approved Rust evidence fixture",
            "statement": "Bind real nextest cases to acceptance",
            "required": True,
        }],
        "plan": {
            "risk": "low",
            "tasks": [{"id": "TASK-RUST", "requirements": ["REQ-RUST"]}],
            "acceptance": [{
                "id": identifier,
                "requirement": "REQ-RUST",
                "criterion": "selected nextest identities pass",
                "lane": plan["lane"],
            } for identifier in acceptance],
            "architecture": [{
                "id": "ARCH-RUST",
                "statement": "Evidence remains source and run bound",
                "lane": plan["lane"],
            }],
            "unknowns": [],
        },
        "approvals": {
            "design": "fixture",
            "plan": "fixture",
            "simulated": True,
        },
    }


def nextest_test_manifest(evidence, lane_id):
    """Create a traceability manifest from an existing nextest lane receipt."""
    lane, = [row for row in evidence["lanes"] if row["id"] == lane_id]
    record = json.loads(Path(lane["log"]).read_text(encoding="utf-8"))
    if lane["status"] != "PASS" or record.get("format") != "rust-nextest":
        raise RustEvidenceError("Nextest lane did not pass")
    manifest = {key: evidence[key] for key in
                ("contract_id", "policy_id", "snapshot_id", "run_id")}
    manifest.update(evidence_id=digest(evidence), tests=record["tests"])
    return manifest


def write_nextest_manifest(root, contract, policy, receipt, lane_id, path):
    try:
        from .traceability import build_report
    except ImportError:
        from workflow.traceability import build_report
    manifest = nextest_test_manifest(receipt, lane_id)
    report = build_report(contract, contract, policy, root=root, evidence=receipt,
                          test_manifest=manifest)
    with _private_file(path, "x") as stream:
        json.dump(manifest, stream, indent=2)
        stream.write("\n")
    return manifest, report


def nextest_integration(fixture, evidence, deadline=None):
    """Exercise nextest through runner, evidence receipt and traceability."""
    try:
        from .evidence import collect_evidence
    except ImportError:
        from workflow.evidence import collect_evidence

    fixture = Path(fixture).resolve(strict=True)
    plan = _load_nextest_plan(fixture)
    evidence = Path(evidence).resolve()
    if evidence.exists() or evidence.is_symlink():
        raise ValueError("Integration evidence directory must not already exist")
    evidence.mkdir(parents=True, mode=0o700)
    copy = _copy_workspace(fixture, evidence / "source")
    # Mirror the runtime's reserved in-project evidence location.
    output = copy / ".quality" / "logs"
    contract = _contract(plan)
    deadline = deadline if deadline is not None else time.monotonic() + 105
    policy = {
        "version": 1,
        "lanes": [{
            "id": plan["lane"],
            "argv": [
                sys.executable, str(Path(__file__).resolve()),
                "--mode", "nextest-json",
                "--root", str(copy),
                "--deadline", str(deadline - 4),
            ],
            "parser": "json",
            "timeout": max(0.01, deadline - time.monotonic()),
            "min_checks": 1,
            "environment": "Real cargo-nextest with JUnit evidence profile",
            "required": True,
        }],
    }
    for name, value in (("contract", contract), ("policy", policy)):
        with _private_file(evidence / (name + ".json"), "w") as stream:
            json.dump(value, stream, indent=2)
            stream.write("\n")
    collected = collect_evidence(copy, contract, policy, output)
    lane = collected["lanes"][0]
    record = json.loads(Path(lane["log"]).read_text(encoding="utf-8"))
    if lane["status"] != "PASS":
        result = {
            "status": "BLOCKED",
            "lane_status": lane["status"],
            "reason": lane.get("reason"),
            "coverage": "UNVERIFIED",
            "test_count": len(record.get("tests", [])),
            "run_id": collected["run_id"],
            "manifest_sha256": None,
        }
        path = evidence / "integration.json"
        path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        path.chmod(0o600)
        return result
    manifest, report = write_nextest_manifest(
        copy, contract, policy, collected, lane["id"], evidence / "test-manifest.json"
    )
    coverages = [
        criterion["coverage"]
        for requirement in report["requirements"]
        for criterion in requirement["acceptance"]
    ]
    coverage = ("TEST_PASS" if coverages and all(value == "TEST_PASS" for value in coverages)
                else "UNVERIFIED")
    result = {
        "status": "PASS" if lane["status"] == "PASS" and coverage == "TEST_PASS" else "BLOCKED",
        "lane_status": lane["status"],
        "coverage": coverage,
        "test_count": len(manifest["tests"]),
        "run_id": collected["run_id"],
        "manifest_sha256": digest(manifest),
    }
    path = evidence / "integration.json"
    path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    path.chmod(0o600)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("cargo", "nextest-json", "nextest-integration",
                                           "nextest-manifest"),
                        required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--deadline", type=float, help=argparse.SUPPRESS)
    for name in ("contract", "policy", "receipt"):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument("--lane")
    args = parser.parse_args(argv)
    try:
        if args.mode == "nextest-manifest":
            if not all((args.contract, args.policy, args.receipt, args.lane, args.evidence)):
                parser.error("nextest-manifest requires --contract, --policy, --receipt, --lane and --evidence")
            contract, policy, receipt = [
                json.loads(path.read_text(encoding="utf-8"))
                for path in (args.contract, args.policy, args.receipt)
            ]
            manifest, _ = write_nextest_manifest(
                args.root, contract, policy, receipt, args.lane, args.evidence
            )
            print(json.dumps(manifest, ensure_ascii=False))
            return 0
        evidence = args.evidence
        if evidence is None:
            value = os.environ.get("MYCODEX_EVIDENCE_DIR")
            if not value:
                raise ValueError("--evidence or MYCODEX_EVIDENCE_DIR is required")
            evidence = Path(value)
        if args.mode == "cargo":
            result = cargo_project_evidence(args.root, evidence, args.deadline)
            code = 0 if result["status"] == "PASS" else 1
        elif args.mode == "nextest-json":
            result = nextest_evidence(args.root, evidence, args.deadline)
            code = 0 if result["status"] == "PASS" else 1
            # The JSON lane must retain the structured result even when it fails.
            result.pop("reason", None)
            result.pop("status", None)
        else:
            result = nextest_integration(args.root, evidence)
            code = 0 if result["status"] == "PASS" else 1
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    except (OSError, ValueError, RustEvidenceError) as exc:
        print(json.dumps({"mode": args.mode, "status": "BLOCKED", "reason": str(exc)}))
        return 2
    return code


if __name__ == "__main__":
    raise SystemExit(main())
