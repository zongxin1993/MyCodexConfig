"""Spec Kit spec.md → contract draft regressions for the bridge converter."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

import install
from workflow.schema import check

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import speckit_bridge

SPEC = """# Feature Specification: Widget Import

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Import works (Priority: P1)

An operator imports a file and the records appear.

**Independent Test**: Run an import and observe records.

1. **Given** a valid file, **When** the user confirms import, **Then**
   the records exist immediately.
2. **Given** an empty file, **When** inspection runs, **Then** the
   importer rejects the upload with a clear message.

### User Story 2 - Undo works (Priority: P2)

1. **Given** a finished import, **When** the user reverses it, **Then**
   only that import's records are removed.

## Requirements

- **FR-001**: The system MUST create records only after approval.
- **FR-002**: The system MAY expose an optional dry-run mode.
"""


def _spec_file(directory):
    path = Path(directory) / "spec.md"
    path.write_text(SPEC, encoding="utf-8")
    return path


class SpeckitBridgeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.spec = _spec_file(self._tmp.name)

    def test_multiline_story_headings_are_parsed(self):
        # Without re.MULTILINE the heading matched standalone but never
        # inside the block and every story was silently dropped.
        _, stories, order = speckit_bridge.parse_spec(self.spec)
        self.assertEqual(order, ["US-1", "US-2"])
        self.assertEqual(stories["US-1"]["clarification"]["examples"][1]["kind"], "negative")
        self.assertEqual(len(stories["US-1"]["clarification"]["examples"]), 2)

    def test_each_scenario_has_a_separate_link_and_fallback_stays_available(self):
        from workflow.contract import validate_behavior_links
        draft, _ = speckit_bridge.build_contract(self.spec)
        ac = {a['id']: a for a in draft['plan']['acceptance']}
        self.assertEqual(set(ac), {'AC-US-1', 'AC-US-1-E2', 'AC-US-2', 'AC-FR-001', 'AC-FR-002'})
        self.assertEqual(ac['AC-US-1-E2']['examples'], ['US-1-E2'])
        self.assertIn('an empty file', ac['AC-US-1-E2']['criterion'])
        self.assertEqual(validate_behavior_links(draft['requirements'], draft['plan']), [])
        self.spec.write_text(SPEC.split('1. **Given**')[0] + '\n## Requirements\n- FR-001: Must read.\n')
        draft, _ = speckit_bridge.build_contract(self.spec)
        self.assertEqual(draft['plan']['acceptance'][-1]['examples'], ['US-1-E1'])
        self.assertEqual(check(draft, 'contract'), [])

    def test_optional_requirements_are_not_required(self):
        _, _, order = speckit_bridge.parse_spec(self.spec)
        contract, _ = speckit_bridge.build_contract(self.spec)
        by_id = {item["id"]: item for item in contract["requirements"]}
        self.assertTrue(by_id["FR-001"]["required"])
        self.assertFalse(by_id["FR-002"]["required"])

    def test_acceptance_and_task_ids_are_unique_and_covered(self):
        contract, _ = speckit_bridge.build_contract(self.spec)
        acceptance = [item["id"] for item in contract["plan"]["acceptance"]]
        tasks = [item["id"] for item in contract["plan"]["tasks"]]
        self.assertEqual(len(acceptance), len(set(acceptance)))
        self.assertEqual(len(tasks), len(set(tasks)))
        by_id = {item["id"]: item for item in contract["requirements"]}
        covered = {rid for task in contract["plan"]["tasks"] for rid in task["requirements"]}
        accepted = {item["requirement"] for item in contract["plan"]["acceptance"]}
        for item in contract["requirements"]:
            self.assertIn(item["id"], covered, item["id"] + " missing task")
            self.assertIn(item["id"], accepted, item["id"] + " missing acceptance")

    def test_provenance_quotes_hash_back(self):
        contract, _ = speckit_bridge.build_contract(self.spec)
        for item in contract["requirements"]:
            source = item["original_source"]
            self.assertEqual(
                hashlib.sha256(source["quote"].encode("utf-8")).hexdigest(),
                source["sha256"], item["id"])

    def test_draft_is_schema_valid_and_pending(self):
        contract, warnings = speckit_bridge.build_contract(self.spec)
        self.assertEqual(check(contract, "contract"), [])
        self.assertEqual(contract["approvals"]["design"], "PENDING")
        self.assertTrue(any("PENDING" in warning for warning in warnings))

    def test_lane_option_replaces_placeholder(self):
        contract, warnings = speckit_bridge.build_contract(self.spec, lane="tests")
        self.assertTrue(all(item["lane"] == "tests"
                            for item in contract["plan"]["acceptance"]))
        self.assertTrue(all(item["lane"] == "tests"
                            for item in contract["plan"]["architecture"]))
        self.assertIn("tests", contract["plan"]["unknowns"][0]["question"])
        self.assertTrue(any("tests" in warning for warning in warnings))

    def test_cli_writes_output_and_usage_error(self):
        out = Path(self._tmp.name) / "draft.json"
        self.assertEqual(speckit_bridge.main([str(self.spec), "--out", str(out)]), 0)
        contract = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(contract["approvals"]["design"], "PENDING")
        self.assertIn("requirements", contract)
        self.assertEqual(speckit_bridge.main([]), 2)

    def test_install_payload_ships_the_bridge(self):
        self.assertIn("scripts/speckit_bridge.py", install.payload())


if __name__ == "__main__":
    unittest.main()
