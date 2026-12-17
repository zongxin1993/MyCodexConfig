"""Navigation entry points and source boundary regressions."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

import install
from workflow import rust_lsp, rust_navigation
from workflow.snapshot import snapshot
from workflow.rust_evidence import (
    RustEvidenceError,
    _evidence_dir,
    cargo_features,
    parse_cargo_messages,
    parse_junit,
    validate_rust_lane,
)


ROOT = Path(__file__).resolve().parents[1]


class CargoFeatureEvidenceTests(unittest.TestCase):
    def test_binds_repeated_selectors_and_feature_switches(self):
        self.assertEqual(cargo_features([
            "cargo", "clippy", "--features=one,two", "-F", "three one", "-Ffour",
            "--no-default-features", "--all-features", "--", "--features=ignored"
        ]), {"feature_set": ["four", "one", "three", "two"],
             "all_features": True, "default_features": False})


def _write_junit(path, body):
    path.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<testsuites><testsuite name="suite">'
        + body
        + "</testsuite></testsuites>\n",
        encoding="utf-8",
    )


def _rust_nextest_record(run_dir):
    artifact = run_dir / "junit.xml"
    artifact.write_text("<testsuites/>\n", encoding="utf-8")
    data = artifact.read_bytes()
    identity = "nextest.fixture.binary.case"
    snapshot = "source-snapshot"
    sha256 = hashlib.sha256(data).hexdigest()
    return {
        "format": "rust-nextest",
        "checks": 1,
        "skipped": 0,
        "failures": 0,
        "tests": [{
            "id": identity,
            "lane": "nextest-evidence",
            "acceptance": ["AC4"],
            "status": "PASS",
        }],
        "source_snapshot": snapshot,
        "run_id": "fixture-run",
        "binding": {
            "source_snapshot": snapshot,
            "profile": "evidence",
            "cargo_profile": "test",
            "features": [],
            "filterset": "profile.evidence.default-filter",
            "selected": [identity],
            "config_sha256": sha256,
            "junit_sha256": sha256,
        },
        "processes": {},
        "commands": [],
        "artifacts": [{
            "path": str(artifact),
            "sha256": sha256,
            "size": len(data),
        }],
    }


class RustNavigationTests(unittest.TestCase):
    def test_workspace_symlink_is_refused_before_toolchain_start(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory)
            workspace = fixture / "workspace"
            workspace.mkdir()
            (workspace / "escape").symlink_to(fixture, target_is_directory=True)
            argv = [
                sys.executable, str(ROOT / "tools.py"), "rust-navigation",
                "--root", str(workspace), "--workspace", "escape",
                "--toolchain", str(fixture / "missing-toolchain"),
                "--queries", json.dumps([{"method": "definition", "path": "src/lib.rs",
                                          "line": 0, "character": 0}]),
            ]
            result = subprocess.run(argv, capture_output=True, text=True, timeout=5)
            self.assertIn("Symlink source refused", result.stdout)
            self.assertEqual(result.returncode, 2)

    def test_cargo_json_diagnostics_keep_raw_messages_and_primary_spans(self):
        compiler_message = {
            "reason": "compiler-message",
            "package_id": "nav-app 0.1.0 (path+file:///fixture/nav-app)",
            "target": {"name": "nav-app", "kind": ["lib"]},
            "message": {
                "level": "error",
                "message": "mismatched types",
                "code": {"code": "E0308"},
                "spans": [{
                    "file_name": "nav-adapter/src/lib.rs",
                    "line_start": 12,
                    "line_end": 12,
                    "column_start": 5,
                    "column_end": 16,
                    "byte_start": 244,
                    "byte_end": 255,
                    "is_primary": True,
                }],
            },
        }
        finished = {"reason": "build-finished", "success": False}
        text = "\n".join((
            "not json",
            "{broken",
            json.dumps({"reason": "compiler-artifact"}),
            json.dumps(finished),
            json.dumps(compiler_message),
        ))
        messages, diagnostics = parse_cargo_messages(text)
        self.assertEqual(len(messages), 3)
        self.assertEqual(len(diagnostics), 1)
        diagnostic = diagnostics[0]
        self.assertEqual(diagnostic["code"], "E0308")
        self.assertEqual(diagnostic["level"], "error")
        self.assertEqual(diagnostic["package_id"], compiler_message["package_id"])
        self.assertEqual(diagnostic["target"], compiler_message["target"])
        self.assertTrue(diagnostic["spans"][0]["is_primary"])
        self.assertEqual(diagnostic["spans"][0]["file"],
                         "nav-adapter/src/lib.rs")

    def test_junit_distinguishes_pass_skip_fail_flaky_and_empty(self):
        cases = {
            "pass": ("<testcase classname=\"suite\" name=\"pass\"/>", "PASS"),
            "skip": (
                '<testcase classname="suite" name="skip"><skipped/></testcase>',
                "SKIP",
            ),
            "fail": (
                '<testcase classname="suite" name="fail"><failure/></testcase>',
                "FAIL",
            ),
            "flaky": (
                '<testcase classname="suite" name="flaky">'
                "<flakyFailure/></testcase>",
                "FAIL",
            ),
        }
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "junit.xml"
            for name, (body, expected) in cases.items():
                with self.subTest(name=name):
                    _write_junit(report, body)
                    parsed = parse_junit(report)
                    self.assertEqual(len(parsed), 1)
                    self.assertEqual(parsed[0]["status"], expected)
            _write_junit(report, "")
            self.assertEqual(parse_junit(report), [])

    def test_junit_duplicate_identity_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "junit.xml"
            _write_junit(
                report,
                '<testcase classname="suite" name="same"/>'
                '<testcase classname="suite" name="same"/>',
            )
            with self.assertRaisesRegex(RustEvidenceError, "Duplicate"):
                parse_junit(report)

    def test_rust_binding_rejects_stale_counts_identity_and_artifact_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            source = base / "source"
            source.mkdir()
            run_dir = base / "run"
            run_dir.mkdir()
            lane_log = run_dir / "lane.json"
            lane_log.write_text("{}", encoding="utf-8")
            lane = {
                "before": "source-snapshot",
                "after": "source-snapshot",
                "evidence_run_id": "fixture-run",
                "log": str(lane_log),
            }
            record = _rust_nextest_record(run_dir)

            self.assertIn("Rust nextest approved plan path missing",
                          validate_rust_lane(source, lane, record))

            stale = dict(lane, before="older-snapshot", after="older-snapshot")
            self.assertIn(
                "Rust lane source snapshot changed",
                validate_rust_lane(source, stale, record),
            )

            changed_identity = json.loads(json.dumps(record))
            changed_identity["binding"]["selected"] = [
                "nextest.invented.case"
            ]
            self.assertIn(
                "Rust lane selected identity binding changed",
                validate_rust_lane(source, lane, changed_identity),
            )

            changed_counts = json.loads(json.dumps(record))
            changed_counts["checks"] = 2
            self.assertIn(
                "Rust lane test counts changed",
                validate_rust_lane(source, lane, changed_counts),
            )

            artifact = Path(record["artifacts"][0]["path"])
            artifact.write_bytes(artifact.read_bytes() + b"tampered")
            self.assertIn(
                "Rust artifact changed",
                validate_rust_lane(source, lane, record),
            )

    def test_rust_binding_rejects_artifacts_outside_the_run_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            source = base / "source"
            source.mkdir()
            run_dir = base / "run"
            run_dir.mkdir()
            lane_log = run_dir / "lane.json"
            lane_log.write_text("{}", encoding="utf-8")
            lane = {
                "before": "source-snapshot",
                "after": "source-snapshot",
                "evidence_run_id": "fixture-run",
                "log": str(lane_log),
            }
            record = _rust_nextest_record(run_dir)
            outside = base / "outside.xml"
            outside.write_text("<testsuites/>\n", encoding="utf-8")
            data = outside.read_bytes()
            record["artifacts"][0] = {
                "path": str(outside),
                "sha256": hashlib.sha256(data).hexdigest(),
                "size": len(data),
            }
            self.assertIn(
                "Rust artifact escaped the run directory",
                validate_rust_lane(source, lane, record),
            )

    def test_rust_evidence_directory_matches_runner_reserved_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "source"
            root.mkdir()
            for relative in (
                ".quality/logs/run/lane/rust-evidence",
                "docs/superpowers/evidence/run/lane/rust-evidence",
            ):
                with self.subTest(relative=relative):
                    resolved_root, resolved_evidence = _evidence_dir(
                        root, root / relative
                    )
                    self.assertEqual(resolved_root, root.resolve())
                    self.assertEqual(
                        resolved_evidence,
                        (root / relative).resolve(),
                    )
            outside = Path(directory) / "outside-evidence"
            _evidence_dir(root, outside)
            with self.assertRaisesRegex(ValueError, "reserved evidence"):
                _evidence_dir(root, root / "src/evidence")

    def test_install_payload_contains_semantic_evidence_entrypoint(self):
        payload = install.payload()
        self.assertIn(
            "scripts/check_rust_semantic_evidence.py",
            payload,
        )
        self.assertFalse(any(Path(name).name.startswith("._") for name in payload))

    def test_snapshot_ignores_macos_appledouble_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.py"
            source.write_text("value = 1\n", encoding="utf-8")
            before = snapshot(root)
            (root / "._source.py").write_bytes(b"\x00\x05\x16\x07metadata")
            (root / ".___pycache__").write_bytes(b"\x00\x05\x16\x07metadata")
            after = snapshot(root)
            self.assertEqual(before["id"], after["id"])
            self.assertNotIn("._source.py", after["files"])
            self.assertNotIn(".___pycache__", after["files"])
            (root / "._valid").write_text("source", encoding="utf-8")
            self.assertIn("._valid", snapshot(root)["files"])
            (root / "._link").symlink_to(source)
            with self.assertRaisesRegex(ValueError, "Symlink refused"):
                snapshot(root)


class ProcessGroupReapingTests(unittest.TestCase):
    """Negative-control reaping must not race reparented zombies."""

    @unittest.skipUnless(sys.platform.startswith("linux"), "/proc scan required")
    def test_reaped_group_with_no_members_is_not_alive(self):
        from workflow.rust_lsp import process_group_alive, process_group_members
        proc = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
        pid = proc.pid
        proc.wait()
        self.assertEqual(process_group_members(pid), [])
        self.assertFalse(process_group_alive(pid, grace_seconds=0.0))

    @unittest.skipUnless(sys.platform.startswith("linux"), "/proc scan required")
    def test_unreaped_zombie_member_is_not_alive(self):
        # kill(pgid, 0) also succeeds for zombies, which is how the CI runner
        # reported false leaks after SIGKILLing a bwrap sandbox leader.
        from workflow.rust_lsp import process_group_alive
        proc = subprocess.Popen([sys.executable, "-c", "import os; os._exit(0)"],
                                start_new_session=True)
        pid = proc.pid
        deadline = time.monotonic() + 5
        state = ""
        while time.monotonic() < deadline:
            try:
                stat = Path("/proc/%d/stat" % pid).read_text(errors="replace")
            except OSError:
                break
            state = stat[stat.rfind(")") + 2]
            if state == "Z":
                break
            time.sleep(0.02)
        self.assertEqual(state, "Z")
        self.assertFalse(process_group_alive(pid, grace_seconds=0.1))
        proc.wait()

    @unittest.skipUnless(sys.platform.startswith("linux"), "/proc scan required")
    def test_live_group_member_is_alive(self):
        from workflow.rust_lsp import process_group_alive
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"],
                                start_new_session=True)
        try:
            self.assertTrue(process_group_alive(proc.pid, grace_seconds=0.1))
        finally:
            proc.kill()
            proc.wait()
        self.assertFalse(process_group_alive(proc.pid, grace_seconds=0.0))


class CallHierarchyTests(unittest.TestCase):
    class FakeAnalyzer:
        def __init__(self, prepared, calls):
            self.prepared = prepared
            self.calls = calls
            self.requested = []

        def request(self, method, params):
            self.requested.append((method, params))
            return self.prepared if method == "textDocument/prepareCallHierarchy" else self.calls

    def item(self, name, line):
        return {"name": name, "kind": 12,
                "uri": "file:///w/nav-core/src/lib.rs",
                "range": {"start": {"line": line, "character": 0},
                          "end": {"line": line + 2, "character": 1}},
                "selectionRange": {"start": {"line": line, "character": 7},
                                   "end": {"line": line, "character": 7 + len(name)}}}

    def test_incoming_uses_from_item_selection_range(self):
        item = self.item("output", 3)
        analyzer = self.FakeAnalyzer([item], [{"from": item, "fromRanges": []}])
        result = rust_lsp.call_hierarchy(analyzer, "incoming", "file:///w/a.rs",
                                         {"line": 14, "character": 7})
        self.assertEqual(result, [{"uri": item["uri"], "range": item["selectionRange"]}])
        self.assertEqual([name for name, _ in analyzer.requested],
                         ["textDocument/prepareCallHierarchy", "callHierarchy/incomingCalls"])
        self.assertEqual(analyzer.requested[1][1], {"item": item})

    def test_outgoing_uses_to_item_and_data_fallback(self):
        item = self.item("render", 1)
        analyzer = self.FakeAnalyzer([item], [{"to": item}])
        self.assertEqual(rust_lsp.call_hierarchy(analyzer, "outgoing", "file:///w/a.rs",
                                                 {"line": 14, "character": 7}),
                         [{"uri": item["uri"], "range": item["selectionRange"]}])
        legacy = self.FakeAnalyzer([item], [{"data": item}])
        self.assertEqual(len(rust_lsp.call_hierarchy(legacy, "outgoing", "file:///w/a.rs",
                                                     {"line": 14, "character": 7})), 1)

    def test_empty_prepare_and_missing_ranges_yield_empty(self):
        position = {"line": 0, "character": 0}
        self.assertEqual(rust_lsp.call_hierarchy(self.FakeAnalyzer([], []), "incoming",
                                                 "file:///w/a.rs", position), [])
        self.assertEqual(rust_lsp.call_hierarchy(self.FakeAnalyzer(None, None), "incoming",
                                                 "file:///w/a.rs", position), [])
        item = self.item("dispatch", 14)
        self.assertEqual(rust_lsp.call_hierarchy(self.FakeAnalyzer([item], [{}]), "outgoing",
                                                 "file:///w/a.rs", position), [])

    def test_unknown_direction_is_rejected(self):
        with self.assertRaises(ValueError):
            rust_lsp.call_hierarchy(self.FakeAnalyzer([], []), "sideways", "file:///w/a.rs",
                                    {"line": 0, "character": 0})

    def test_call_hierarchy_methods_pass_batch_query_validation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            workspace = root / "ws"
            (workspace / "src").mkdir(parents=True)
            (workspace / "src" / "lib.rs").write_text("pub fn one() {}\n", encoding="utf-8")
            queries, files = rust_navigation.batch_queries(
                root, workspace,
                [{"method": "incoming", "path": "ws/src/lib.rs", "line": 0, "character": 8},
                 {"method": "outgoing", "path": "ws/src/lib.rs", "line": 0, "character": 8}],
                lambda base, name: Path(base) / name)
            self.assertEqual([row["method"] for row, _, _ in queries], ["incoming", "outgoing"])
            self.assertEqual(len(files), 1)
