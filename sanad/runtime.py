"""Production composition root for task-bound SANAD execution.

All durable stores share one file-backed SQLite database. The composition
root is the supported production path: it always injects the audited broker
into DurableTaskRunner and exposes command execution only through the
task/run-bound ExecutionBackend.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from .audited_tools import AuditedToolBroker
from .durable_runner import DurableTaskRunner
from .execution_backend import ExecutionBackend
from .runtime_store import RuntimeCheckpointStore
from .storage import TaskRecord, TaskRegistry
from .task_runner import AgentBackend
from .tool_broker import ToolBroker, ToolPolicy
from .workspace import WorkspaceManager


class RuntimeComposition:
    """Construct and bind SANAD's durable, audited runtime components."""

    def __init__(
        self,
        database: str | Path,
        workspace: str | Path,
        *,
        policy_for_task: Callable[[TaskRecord], ToolPolicy],
    ) -> None:
        if not callable(policy_for_task):
            raise TypeError("policy_for_task must be callable")
        self.registry = TaskRegistry(database)
        self.checkpoints = RuntimeCheckpointStore(database)
        if self.registry._store.database != self.checkpoints.database:
            raise RuntimeError("runtime stores must share one SQLite database")
        self.workspace = WorkspaceManager(Path(workspace))
        self.broker = ToolBroker(self.workspace)
        self.audited_tools = AuditedToolBroker(
            self.broker, self.registry, self.checkpoints, policy_for_task,
        )

    def task_runner(self, backend: AgentBackend) -> DurableTaskRunner:
        """Return a runner with audited tool gating injected unconditionally."""
        return DurableTaskRunner(
            backend=backend,
            store=self.checkpoints,
            audited_tools=self.audited_tools,
        )

    def execution_backend(self, *, task_id: str, run_id: str) -> ExecutionBackend:
        """Return an execution adapter permanently bound to one task and run."""
        checkpoint = self.checkpoints.load(run_id)
        if checkpoint.task_id != task_id:
            raise ValueError("run_id is not bound to task_id")
        return ExecutionBackend(
            self.audited_tools, task_id=task_id, run_id=run_id,
        )
