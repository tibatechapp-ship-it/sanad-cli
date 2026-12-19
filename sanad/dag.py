"""Dependency graph validation and stable topological ordering."""
from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Iterable


@dataclass(frozen=True, slots=True)
class TaskNode:
    task_id: str
    depends_on: tuple[str, ...] = ()


class DependencyGraphError(ValueError):
    """Raised when a task dependency graph is malformed."""


def build_execution_order(tasks: Iterable[TaskNode]) -> tuple[str, ...]:
    """Validate a task DAG and return a deterministic topological ordering."""
    nodes: dict[str, TaskNode] = {}
    for node in tasks:
        if not node.task_id or not node.task_id.strip():
            raise DependencyGraphError("task_id must be a non-empty string")
        if node.task_id in nodes:
            raise DependencyGraphError(f"duplicate task_id: {node.task_id}")
        if len(node.depends_on) != len(set(node.depends_on)):
            raise DependencyGraphError(f"duplicate dependency in task: {node.task_id}")
        if node.task_id in node.depends_on:
            raise DependencyGraphError(f"task cannot depend on itself: {node.task_id}")
        nodes[node.task_id] = node

    for node in nodes.values():
        for dependency in node.depends_on:
            if dependency not in nodes:
                raise DependencyGraphError(
                    f"task '{node.task_id}' references unknown dependency '{dependency}'"
                )

    indegree = {task_id: len(node.depends_on) for task_id, node in nodes.items()}
    dependents: dict[str, list[str]] = {task_id: [] for task_id in nodes}
    for node in nodes.values():
        for dependency in node.depends_on:
            dependents[dependency].append(node.task_id)

    ready = sorted(task_id for task_id, degree in indegree.items() if degree == 0)
    ordered: list[str] = []
    while ready:
        current = ready.pop(0)
        ordered.append(current)
        for dependent in sorted(dependents[current]):
            indegree[dependent] -= 1
            if indegree[dependent] == 0:
                ready.append(dependent)
                ready.sort()

    if len(ordered) != len(nodes):
        cyclic = sorted(task_id for task_id, degree in indegree.items() if degree > 0)
        raise DependencyGraphError(f"dependency cycle detected among: {', '.join(cyclic)}")
    return tuple(ordered)
