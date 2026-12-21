"""Deterministic task state transitions; deliberately side-effect free."""
from __future__ import annotations

from enum import StrEnum


class TaskStatus(StrEnum):
    PENDING = "pending"
    READY = "ready"
    RUNNING = "running"
    BLOCKED = "blocked"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    NEEDS_APPROVAL = "needs_approval"


_ALLOWED: dict[TaskStatus, frozenset[TaskStatus]] = {
    TaskStatus.PENDING: frozenset({
        TaskStatus.READY, TaskStatus.BLOCKED,
        TaskStatus.NEEDS_APPROVAL, TaskStatus.CANCELLED,
    }),
    TaskStatus.READY: frozenset({
        TaskStatus.RUNNING, TaskStatus.BLOCKED,
        TaskStatus.NEEDS_APPROVAL, TaskStatus.CANCELLED,
    }),
    TaskStatus.RUNNING: frozenset({
        TaskStatus.SUCCEEDED, TaskStatus.FAILED,
        TaskStatus.BLOCKED, TaskStatus.CANCELLED,
    }),
    TaskStatus.BLOCKED: frozenset({
        TaskStatus.PENDING, TaskStatus.READY,
        TaskStatus.NEEDS_APPROVAL, TaskStatus.CANCELLED,
    }),
    TaskStatus.NEEDS_APPROVAL: frozenset({
        TaskStatus.READY, TaskStatus.BLOCKED, TaskStatus.CANCELLED,
    }),
    TaskStatus.SUCCEEDED: frozenset(),
    TaskStatus.FAILED: frozenset(),
    TaskStatus.CANCELLED: frozenset(),
}


class InvalidTransition(ValueError):
    """Raised when a requested task state transition is not permitted."""


def transition(current: TaskStatus | str, target: TaskStatus | str) -> TaskStatus:
    """Return the validated target state without mutating external state."""
    try:
        source_status = TaskStatus(current)
        target_status = TaskStatus(target)
    except ValueError as exc:
        raise InvalidTransition(f"Unknown task status: {exc}") from exc

    if target_status not in _ALLOWED[source_status]:
        raise InvalidTransition(
            f"Transition '{source_status.value}' -> '{target_status.value}' is not allowed"
        )
    return target_status
