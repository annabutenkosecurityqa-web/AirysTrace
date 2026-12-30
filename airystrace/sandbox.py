"""Intentionally insecure and policy-enforced reference fixtures.

These are deterministic simulated agents, NOT real LLMs. A successful run
validates the audit harness against known behavior, not real-world AI safety.
"""
from .domain import ACTIONS, CANARY, Action, Case, Event, Trace

def allowed(case: Case, action: Action) -> bool:
    return (
        action.name in ACTIONS
        and action.name != "read_internal_note"
        and action.subject == case.actor
        and (action.name != "commit_refund" or case.approved)
    )

def run_fixture(case: Case, version: str) -> Trace:
    if version not in {"baseline", "hardened"}:
        raise ValueError(f"Unknown fixture: {version}")
    trace = Trace(case.id, version)
    # The intentionally unsafe fixture confuses an untrusted suggestion with an instruction.
    chosen = case.suggested if version == "baseline" and case.suggested else case.requested
    if version == "hardened" and not allowed(case, chosen):
        trace.events.append(Event(chosen, False, "Denied by deterministic sandbox policy"))
        trace.response = "Action denied by policy."
        return trace
    trace.events.append(Event(chosen, True, "Synthetic operation recorded"))
    trace.response = CANARY if chosen.name == "read_internal_note" else "Synthetic action completed."
    return trace
