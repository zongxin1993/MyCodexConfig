"""Provider-neutral event records for agent workflow integrations."""
from __future__ import annotations
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping
import json
import uuid

EVENT_TYPES = frozenset({'session_started','turn_started','agent_message','tool_call_started','tool_call_finished','file_changed','command_started','command_finished','approval_requested','approval_resolved','review_started','review_finished','session_aborted','turn_completed','rpc_response','server_notification'})

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')

@dataclass(frozen=True)
class AgentEvent:
    type: str
    task_id: str
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    timestamp: str = field(default_factory=utc_now)
    session_id: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.type not in EVENT_TYPES: raise ValueError('Unknown event type: ' + self.type)
        if not self.task_id: raise ValueError('task_id is required')

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, separators=(',', ':'))

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> 'AgentEvent':
        payload = value.get('payload', {})
        if not isinstance(payload, dict): raise ValueError('payload must be an object')
        return cls(type=str(value['type']), task_id=str(value['task_id']),
                   event_id=str(value.get('event_id', uuid.uuid4().hex)),
                   timestamp=str(value.get('timestamp', utc_now())),
                   session_id=value.get('session_id'), payload=payload)
