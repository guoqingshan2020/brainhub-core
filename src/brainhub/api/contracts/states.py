"""V3.0 state-machine definitions used by tests and future services."""

from __future__ import annotations

from collections.abc import Iterable

BOOK_PARSE_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"queued", "cancelled"}),
    "queued": frozenset({"processing", "cancelled", "failed"}),
    "processing": frozenset({"completed", "failed", "cancelled"}),
    "completed": frozenset(),
    "failed": frozenset({"queued"}),
    "cancelled": frozenset(),
}

TASK_TRANSITIONS: dict[str, frozenset[str]] = {
    "created": frozenset({"queued", "cancelled"}),
    "queued": frozenset({"preparing", "cancel_requested", "failed"}),
    "preparing": frozenset({"parsing", "cancel_requested", "failed"}),
    "parsing": frozenset({"chunking", "cancel_requested", "failed"}),
    "chunking": frozenset({"distilling", "cancel_requested", "failed"}),
    "distilling": frozenset({"aligning_evidence", "cancel_requested", "failed"}),
    "aligning_evidence": frozenset({"generating_cards", "cancel_requested", "failed"}),
    "generating_cards": frozenset({"completed", "cancel_requested", "failed"}),
    "cancel_requested": frozenset({"cancelled", "failed"}),
    "cancelled": frozenset(),
    "completed": frozenset(),
    "failed": frozenset({"queued"}),
}

SUBMISSION_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending_auto_check": frozenset({"pending_review", "rejected", "withdrawn"}),
    "pending_review": frozenset({"in_review", "withdrawn"}),
    "in_review": frozenset({"approved", "returned", "rejected"}),
    "approved": frozenset(),
    "returned": frozenset({"pending_auto_check", "withdrawn"}),
    "rejected": frozenset(),
    "withdrawn": frozenset(),
}


def can_transition(transitions: dict[str, frozenset[str]], current: str, target: str) -> bool:
    return target in transitions.get(current, frozenset())


def assert_transition_sequence(
    transitions: dict[str, frozenset[str]], states: Iterable[str]
) -> None:
    sequence = list(states)
    for current, target in zip(sequence, sequence[1:]):
        if not can_transition(transitions, current, target):
            raise ValueError(f"invalid state transition: {current} -> {target}")
