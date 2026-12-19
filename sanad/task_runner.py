"""Bounded autonomous task loop for SANAD.

The loop keeps working through plan, execute, verify and repair cycles.
It never treats a model's claim as proof: completion requires verifier evidence.
External/destructive actions must be rejected by the supplied executor policy.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Protocol


class TaskStatus(str, Enum):
    COMPLETED = "completed"
    BLOCKED = "blocked"
    FAILED = "failed"
    NEEDS_INPUT = "needs_input"


@dataclass(frozen=True, slots=True)
class Task:
    goal: str
    workspace: str
    max_attempts: int = 5

    def __post_init__(self) -> None:
        if not self.goal.strip():
            raise ValueError("goal must not be empty")
        if not self.workspace.strip():
            raise ValueError("workspace must not be empty")
        if type(self.max_attempts) is not int or not 1 <= self.max_attempts <= 20:
            raise ValueError("max_attempts must be between 1 and 20")


@dataclass(frozen=True, slots=True)
class Plan:
    steps: tuple[str, ...]
    acceptance_criteria: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.steps:
            raise ValueError("plan must contain at least one step")
        if not self.acceptance_criteria:
            raise ValueError("plan must contain acceptance criteria")


@dataclass(frozen=True, slots=True)
class Execution:
    changed: bool
    summary: str
    evidence: tuple[str, ...] = ()
    blocked_reason: str | None = None


@dataclass(frozen=True, slots=True)
class Verification:
    passed: bool
    evidence: tuple[str, ...]
    failures: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TaskResult:
    status: TaskStatus
    attempts: int
    summary: str
    evidence: tuple[str, ...] = ()
    failures: tuple[str, ...] = ()


class AgentBackend(Protocol):
    def plan(self, task: Task, previous_failures: tuple[str, ...]) -> Plan: ...
    def execute(self, task: Task, plan: Plan, attempt: int) -> Execution: ...
    def verify(self, task: Task, plan: Plan, execution: Execution) -> Verification: ...
    def repair_plan(self, task: Task, failures: tuple[str, ...], attempt: int) -> Plan: ...


@dataclass(slots=True)
class AutonomousTaskRunner:
    """Run a task to verified completion or a precise, policy-driven stop."""

    backend: AgentBackend
    on_event: Callable[[str, dict[str, Any]], None] | None = None
    _events: list[dict[str, Any]] = field(default_factory=list, init=False)

    @property
    def events(self) -> tuple[dict[str, Any], ...]:
        return tuple(self._events)

    def _emit(self, name: str, **data: Any) -> None:
        event = {"event": name, **data}
        self._events.append(event)
        if self.on_event is not None:
            self.on_event(name, data)

    def run(self, task: Task) -> TaskResult:
        self._events.clear()
        self._emit("task_started", goal=task.goal, workspace=task.workspace)
        failures: tuple[str, ...] = ()
        plan = self.backend.plan(task, failures)

        for attempt in range(1, task.max_attempts + 1):
            self._emit("attempt_started", attempt=attempt, steps=len(plan.steps))
            try:
                execution = self.backend.execute(task, plan, attempt)
            except PermissionError as exc:
                reason = str(exc) or "execution requires an unavailable permission"
                self._emit("task_blocked", reason=reason, attempt=attempt)
                return TaskResult(TaskStatus.BLOCKED, attempt, reason, failures=(reason,))

            if execution.blocked_reason:
                self._emit("task_blocked", reason=execution.blocked_reason, attempt=attempt)
                return TaskResult(TaskStatus.BLOCKED, attempt, execution.summary,
                                  execution.evidence, (execution.blocked_reason,))

            verification = self.backend.verify(task, plan, execution)
            combined_evidence = tuple(dict.fromkeys(execution.evidence + verification.evidence))
            if verification.passed:
                if not verification.evidence:
                    reason = "verifier passed without evidence; completion is not accepted"
                    self._emit("verification_rejected", reason=reason, attempt=attempt)
                    return TaskResult(TaskStatus.FAILED, attempt, reason,
                                      combined_evidence, (reason,))
                self._emit("task_completed", attempt=attempt, evidence_count=len(combined_evidence))
                return TaskResult(TaskStatus.COMPLETED, attempt, execution.summary, combined_evidence)

            failures = verification.failures or ("verification did not pass",)
            self._emit("verification_failed", attempt=attempt, failures=list(failures))
            if attempt < task.max_attempts:
                plan = self.backend.repair_plan(task, failures, attempt + 1)

        self._emit("task_failed", attempts=task.max_attempts, failures=list(failures))
        return TaskResult(TaskStatus.FAILED, task.max_attempts,
                          "maximum repair attempts reached", failures=failures)
