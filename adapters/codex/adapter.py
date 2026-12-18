"""Translate Codex App Server JSON events into MCC events and state changes.

The adapter deliberately accepts raw JSON mappings instead of importing a
specific SDK version. App Server protocol changes stay isolated here.
"""
from __future__ import annotations
from pathlib import Path
from typing import Any, Mapping
from workflow.events import AgentEvent
from workflow.ledger import EvidenceLedger
from workflow.state import State, WorkflowState
from workflow.snapshot import snapshot
from workflow.policy import Decision, PolicyDecision, decide_approval

_TYPE_MAP = {
    'thread.started': 'session_started', 'thread.started.v2': 'session_started',
    'turn.started': 'turn_started', 'turn.completed': 'turn_completed',
    'turn.failed': 'session_aborted', 'turn.cancelled': 'session_aborted',
    'item.agentMessage': 'agent_message', 'agent_message': 'agent_message',
    'item.started': 'tool_call_started', 'item.completed': 'tool_call_finished',
    'approval.requested': 'approval_requested', 'approval.resolved': 'approval_resolved',
}

def _tool_type(raw: str, item: Mapping[str, Any]) -> str:
    if raw in ('item.started', 'item.completed'):
        kind = str(item.get('type', item.get('item_type', ''))).lower()
        if 'command' in kind: return 'command_started' if raw.endswith('started') else 'command_finished'
        if 'file' in kind or 'patch' in kind: return 'file_changed' if raw.endswith('completed') else 'tool_call_started'
    return _TYPE_MAP.get(raw, 'agent_message')

def map_codex_event(raw: Mapping[str, Any], task_id: str) -> AgentEvent:
    if 'id' in raw and ('result' in raw or 'error' in raw):
        return AgentEvent('rpc_response', task_id, session_id=None, payload=dict(raw))
    if 'method' in raw and 'type' not in raw and 'event' not in raw:
        return AgentEvent('server_notification', task_id, session_id=None, payload=dict(raw))
    raw_type = str(raw.get('type', raw.get('event', 'agent_message')))
    item = raw.get('item', raw.get('data', {}))
    if not isinstance(item, dict): item = {}
    event_type = _tool_type(raw_type, item)
    session_id = raw.get('thread_id', raw.get('session_id'))
    payload = dict(item)
    payload.update({k: v for k, v in raw.items() if k not in {'item', 'data'}})
    payload['provider_event_type'] = raw_type
    return AgentEvent(event_type, task_id, session_id=str(session_id) if session_id else None, payload=payload)

class CodexAdapter:
    def __init__(self, task_id: str, ledger: EvidenceLedger, state: WorkflowState | None = None, root: Path | None = None) -> None:
        self.task_id, self.ledger, self.root = task_id, ledger, root
        self.state = state or WorkflowState(task_id)

    def ingest(self, raw: Mapping[str, Any]) -> AgentEvent:
        event = map_codex_event(raw, self.task_id)
        if event.type == 'command_finished' and self.root is not None:
            try:
                event.payload['source_snapshot_id'] = snapshot(self.root)['id']
            except (OSError, ValueError):
                event.payload['source_snapshot_id'] = None
            event.payload['evidence_kind'] = 'command_result'
            event.payload['exit_code'] = event.payload.get('exit_code', event.payload.get('status_code'))
        self.ledger.append(event)
        self._advance(event)
        return event

    def ingest_jsonl(self, text: str) -> list[AgentEvent]:
        import json
        result=[]
        for line in text.splitlines():
            if line.strip(): result.append(self.ingest(json.loads(line)))
        return result

    def approval_decision(self, approved: bool) -> PolicyDecision:
        return decide_approval(self.state.state, approved)

    def decision_for_tool(self, tool: str, **kwargs: Any) -> PolicyDecision:
        from workflow.policy import decide
        return decide(self.state.state, tool, **kwargs)

    def record_decision(self, decision: PolicyDecision) -> AgentEvent:
        event = AgentEvent('approval_resolved', self.task_id, session_id=None,
                           payload={'decision': decision.decision.value, 'reason': decision.reason,
                                    'tool': decision.tool, 'state': decision.state.value, 'mcc_decision': True})
        self.ledger.append(event)
        return event

    def _advance(self, event: AgentEvent) -> None:
        transitions = {
            'session_started': (State.DRAFT, State.CLARIFIED),
            'turn_started': (State.APPROVED, State.IMPLEMENTING),
            'command_started': (State.IMPLEMENTING, State.CHECKING),
            'review_started': (State.CHECKING, State.REVIEWING),
            'review_finished': (State.REVIEWING, State.VERIFIED),
        }
        if event.type == 'approval_resolved':
            approved = bool(event.payload.get('approved', event.payload.get('decision') == 'approved'))
            decision = self.approval_decision(approved)
            if decision.decision == Decision.ALLOW:
                self.state.transition(State.APPROVED, 'Codex approval resolved')
            return
        pair = transitions.get(event.type)
        if pair and self.state.state == pair[0]:
            self.state.transition(pair[1], 'Codex event: ' + event.type)
        elif event.type == 'file_changed':
            self.state.invalidate('Codex file change invalidated verification evidence')

    @classmethod
    def replay(cls, task_id: str, ledger: EvidenceLedger, state: WorkflowState | None = None) -> 'CodexAdapter':
        adapter = cls(task_id, ledger, state or WorkflowState(task_id))
        events = ledger.read(task_id)
        for event in events:
            if not event.payload.get('mcc_decision'):
                adapter._advance(event)
        return adapter

    def complete_turn(self, result: Mapping[str, Any] | None = None) -> AgentEvent:
        all_events = self.ledger.read(self.task_id)
        last_turn = max((i for i, e in enumerate(all_events) if e.type == 'turn_completed'), default=-1)
        commands = [e.to_dict() for e in all_events[last_turn + 1:] if e.type == 'command_finished']
        payload: dict[str, Any] = {'summary': dict(result or {}), 'command_evidence': commands, 'event_count': len(self.ledger.read(self.task_id))}
        if self.root is not None:
            try: payload['source_snapshot_id'] = snapshot(self.root)['id']
            except (OSError, ValueError): payload['source_snapshot_id'] = None
        event = AgentEvent('turn_completed', self.task_id, payload=payload)
        self.ledger.append(event)
        return event

    def finalize(self, contract: Any, policy: Any, evidence: Any, reviews: Any) -> dict[str, Any]:
        from workflow.gate import evaluate_gate
        result = evaluate_gate(self.root, contract, policy, evidence, reviews, ledger=self.ledger)
        self.complete_turn({'gate_status': result.get('status'), 'reasons': result.get('reasons', [])})
        return result

    def status(self) -> dict[str, Any]:
        return {'task_id': self.task_id, 'state': self.state.state.value, 'revision': self.state.revision, 'events': len(self.ledger.read(self.task_id))}
