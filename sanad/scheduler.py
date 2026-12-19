"""Pure scheduling decisions; this module never starts processes or agents."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from .dag import TaskNode, build_execution_order
from .state_machine import TaskStatus


@dataclass(frozen=True, slots=True)
class ScheduledTask:
    task_id: str
    status: TaskStatus
    depends_on: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "status", TaskStatus(self.status))
        except ValueError as exc:
            raise ValueError(f"unknown task status: {self.status}") from exc


def tasks_ready_to_transition(tasks: Iterable[ScheduledTask]) -> tuple[str, ...]:
    """Return pending tasks whose dependencies have all succeeded.

    The caller must persist the READY transition separately. BLOCKED tasks are
    intentionally excluded because their blocking reason may not be dependency-based.
    """
    task_list = tuple(tasks)
    build_execution_order(TaskNode(task.task_id, task.depends_on) for task in task_list)
    by_id = {task.task_id: task for task in task_list}
    succeeded = {
        task_id for task_id, task in by_id.items()
        if task.status is TaskStatus.SUCCEEDED
    }
    return tuple(sorted(
        task.task_id for task in task_list
        if task.status is TaskStatus.PENDING
        and all(dependency in succeeded for dependency in task.depends_on)
    ))


def dispatchable_task_ids(
    tasks: Iterable[ScheduledTask],
    *,
    max_concurrency: int,
    active_runs: int = 0,
) -> tuple[str, ...]:
    """Select READY tasks under a concurrency cap; no execution is performed."""
    if type(max_concurrency) is not int or max_concurrency < 1:
        raise ValueError("max_concurrency must be a positive integer")
    if type(active_runs) is not int or active_runs < 0:
        raise ValueError("active_runs must be a non-negative integer")

    task_list = tuple(tasks)
    build_execution_order(TaskNode(task.task_id, task.depends_on) for task in task_list)
    by_id: Mapping[str, ScheduledTask] = {task.task_id: task for task in task_list}
    succeeded = {
        task_id for task_id, task in by_id.items()
        if task.status is TaskStatus.SUCCEEDED
    }
    capacity = max(0, max_concurrency - active_runs)
    return tuple(sorted(
        task.task_id for task in task_list
        if task.status is TaskStatus.READY
        and all(dependency in succeeded for dependency in task.depends_on)
    )[:capacity])
