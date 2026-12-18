import json
import tempfile
import unittest
from pathlib import Path
from workflow.events import AgentEvent
from workflow.ledger import EvidenceLedger
from workflow.policy import Decision, decide
from workflow.state import State, WorkflowState

class AgentCoreTests(unittest.TestCase):
    def test_event_round_trip(self):
        event=AgentEvent('file_changed','T-1',payload={'path':'src/a.py'})
        self.assertEqual(AgentEvent.from_mapping(json.loads(event.to_json())).to_dict(), event.to_dict())

    def test_event_rejects_unknown_type(self):
        with self.assertRaises(ValueError): AgentEvent('unknown','T-1')

    def test_state_machine_and_invalidation(self):
        flow=WorkflowState('T-1')
        for state in [State.CLARIFIED,State.PLANNED,State.APPROVAL_PENDING,State.APPROVED,State.IMPLEMENTING,State.CHECKING,State.REVIEWING,State.VERIFIED,State.DELIVERED]: flow.transition(state)
        self.assertEqual(flow.state, State.DELIVERED)
        with self.assertRaises(ValueError): flow.transition(State.IMPLEMENTING)

    def test_policy_blocks_unapproved_edit_and_delivery(self):
        self.assertEqual(decide(State.PLANNED,'apply_patch').decision, Decision.BLOCK)
        self.assertEqual(decide(State.IMPLEMENTING,'apply_patch').decision, Decision.ALLOW)
        self.assertEqual(decide(State.REVIEWING,'deliver').decision, Decision.BLOCK)
        self.assertEqual(decide(State.IMPLEMENTING,'shell',high_risk=True).decision, Decision.ASK)

    def test_ledger_is_append_only_and_filterable(self):
        with tempfile.TemporaryDirectory() as td:
            ledger=EvidenceLedger(Path(td)/'events.jsonl')
            ledger.append(AgentEvent('session_started','T-1')); ledger.append(AgentEvent('turn_started','T-2'))
            self.assertEqual([e.task_id for e in ledger.read('T-1')], ['T-1'])
            self.assertEqual(len(ledger.read()), 2)
