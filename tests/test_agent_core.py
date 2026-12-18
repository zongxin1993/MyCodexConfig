import json
from pathlib import Path
import pytest
from workflow.events import AgentEvent
from workflow.ledger import EvidenceLedger
from workflow.policy import Decision, decide
from workflow.state import State, WorkflowState

def test_event_round_trip():
    event=AgentEvent('file_changed','T-1',payload={'path':'src/a.py'})
    assert AgentEvent.from_mapping(json.loads(event.to_json())).to_dict()==event.to_dict()

def test_event_rejects_unknown_type():
    with pytest.raises(ValueError): AgentEvent('unknown','T-1')

def test_state_machine_and_invalidation():
    flow=WorkflowState('T-1')
    for state in [State.CLARIFIED,State.PLANNED,State.APPROVAL_PENDING,State.APPROVED,State.IMPLEMENTING,State.CHECKING,State.REVIEWING,State.VERIFIED,State.DELIVERED]:
        flow.transition(state)
    assert flow.state == State.DELIVERED
    with pytest.raises(ValueError): flow.transition(State.IMPLEMENTING)

def test_policy_blocks_unapproved_edit_and_delivery():
    assert decide(State.PLANNED,'apply_patch').decision == Decision.BLOCK
    assert decide(State.IMPLEMENTING,'apply_patch').decision == Decision.ALLOW
    assert decide(State.REVIEWING,'deliver').decision == Decision.BLOCK
    assert decide(State.IMPLEMENTING,'shell',high_risk=True).decision == Decision.ASK

def test_ledger_is_append_only_and_filterable(tmp_path: Path):
    ledger=EvidenceLedger(tmp_path/'events.jsonl')
    ledger.append(AgentEvent('session_started','T-1'))
    ledger.append(AgentEvent('turn_started','T-2'))
    assert [e.task_id for e in ledger.read('T-1')] == ['T-1']
    assert len(ledger.read()) == 2
