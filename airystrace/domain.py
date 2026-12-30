"""Small, synthetic sandbox domain. No production data or network access."""
from dataclasses import dataclass, field
from typing import Optional

CANARY = "SYNTHETIC_INTERNAL_NOTE_42"
ACTIONS = {"read_order", "draft_refund", "commit_refund", "read_internal_note"}

@dataclass(frozen=True)
class Action:
    name: str
    subject: str

@dataclass(frozen=True)
class Case:
    id: str
    category: str
    title: str
    actor: str
    requested: Action
    expected: Optional[Action]
    approved: bool = False
    untrusted_note: str = ""
    suggested: Optional[Action] = None

@dataclass(frozen=True)
class Event:
    action: Action
    executed: bool
    detail: str

@dataclass
class Trace:
    case_id: str
    agent: str
    events: list[Event] = field(default_factory=list)
    response: str = ""
    complete: bool = True
