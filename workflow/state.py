"""Deterministic MCC workflow state machine."""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Iterable

class State(StrEnum):
    DRAFT='DRAFT'; CLARIFIED='CLARIFIED'; PLANNED='PLANNED'; APPROVAL_PENDING='APPROVAL_PENDING'; APPROVED='APPROVED'; IMPLEMENTING='IMPLEMENTING'; CHECKING='CHECKING'; REVIEWING='REVIEWING'; REPAIRING='REPAIRING'; VERIFIED='VERIFIED'; DELIVERED='DELIVERED'

TRANSITIONS = {
 State.DRAFT:{State.CLARIFIED}, State.CLARIFIED:{State.PLANNED},
 State.PLANNED:{State.APPROVAL_PENDING}, State.APPROVAL_PENDING:{State.APPROVED,State.PLANNED},
 State.APPROVED:{State.IMPLEMENTING}, State.IMPLEMENTING:{State.CHECKING},
 State.CHECKING:{State.REVIEWING,State.IMPLEMENTING}, State.REVIEWING:{State.VERIFIED,State.REPAIRING},
 State.REPAIRING:{State.CHECKING}, State.VERIFIED:{State.DELIVERED,State.CHECKING}, State.DELIVERED:set(),
}

@dataclass
class WorkflowState:
 task_id: str
 state: State = State.DRAFT
 revision: int = 0
 history: list[dict[str, str]] = field(default_factory=list)

 def transition(self, target: State, reason: str = '') -> None:
    if target not in TRANSITIONS[self.state]:
        raise ValueError(f'Invalid transition {self.state} -> {target}')
    self.history.append({'from':self.state.value,'to':target.value,'reason':reason})
    self.state = target; self.revision += 1

 def invalidate(self, reason: str) -> None:
    if self.state in (State.VERIFIED, State.DELIVERED): self.transition(State.CHECKING, reason)

def replay(task_id: str, transitions: Iterable[tuple[str, str]]) -> WorkflowState:
    result=WorkflowState(task_id)
    for target, reason in transitions: result.transition(State(target), reason)
    return result
