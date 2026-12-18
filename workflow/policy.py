"""Deterministic operation policy, separate from model instructions."""
from dataclasses import dataclass
from enum import StrEnum
from .state import State

class Decision(StrEnum): ALLOW='ALLOW'; ASK='ASK'; BLOCK='BLOCK'
@dataclass(frozen=True)
class PolicyDecision:
 decision: Decision
 reason: str
 tool: str
 state: State

def decide(state: State, tool: str, *, path_allowed: bool = True, high_risk: bool = False) -> PolicyDecision:
    if not path_allowed: return PolicyDecision(Decision.BLOCK, 'Path is outside the approved scope', tool, state)
    if tool in {'apply_patch','write_file','delete_file'} and state not in {State.APPROVED,State.IMPLEMENTING,State.REPAIRING}:
        return PolicyDecision(Decision.BLOCK, 'Plan is not approved for source modification', tool, state)
    if tool in {'deliver','complete'} and state != State.VERIFIED:
        return PolicyDecision(Decision.BLOCK, 'Current workflow is not verified', tool, state)
    if high_risk: return PolicyDecision(Decision.ASK, 'High-risk operation requires approval', tool, state)
    return PolicyDecision(Decision.ALLOW, 'Operation is allowed in current state', tool, state)

def decide_approval(state: State, approved: bool) -> PolicyDecision:
    """Resolve an App Server approval without trusting model text."""
    if state != State.APPROVAL_PENDING:
        return PolicyDecision(Decision.BLOCK, 'No approval is pending', 'approval', state)
    if not approved:
        return PolicyDecision(Decision.BLOCK, 'Human approval was denied', 'approval', state)
    return PolicyDecision(Decision.ALLOW, 'Human approval accepted', 'approval', state)
