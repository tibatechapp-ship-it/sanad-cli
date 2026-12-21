"""Fail-closed composition for durable, audited command execution.

This factory is the supported construction path for a durable runner that can
invoke the restricted ExecutionBackend. It rejects missing or mismatched audit,
store, task, and run bindings before a task can start.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .audited_tools import AuditedToolBroker
from .durable_runner import DurableTaskRunner
from .execution_backend import ExecutionBackend
from .runtime_store import RuntimeCheckpointStore
from .task_runner import AgentBackend


class RuntimeCompositionError(ValueError):
    """The runtime components do not share one auditable execution boundary."""


@dataclass(frozen=True, slots=True)
class RuntimeComposition:
    """Validated set of components for one task/run identity."""

    runner: DurableTaskRunner
    execution_backend: ExecutionBackend
    audited_tools: AuditedToolBroker
    task_id: str
    run_id: str

    @classmethod
    def build(
        cls,
        *,
        backend: AgentBackend,
        execution_backend: ExecutionBackend,
        store: RuntimeCheckpointStore,
        audited_tools: AuditedToolBroker,
        task_id: str,
        run_id: str,
    ) -> "RuntimeComposition":
        # DurableTaskRunner.start currently persists task_id=run_id. Requiring
        # equality here avoids silently binding events to a different task.
        if not isinstance(task_id, str) or not task_id.strip():
            raise RuntimeCompositionError("task_id must be non-empty")
        if not isinstance(run_id, str) or not run_id.strip():
            raise RuntimeCompositionError("run_id must be non-empty")
        if task_id != run_id:
            raise RuntimeCompositionError(
                "task_id must equal run_id until the durable store supports an explicit task binding"
            )
        if not isinstance(execution_backend, ExecutionBackend):
            raise RuntimeCompositionError("a restricted ExecutionBackend is required")
        if not isinstance(audited_tools, AuditedToolBroker):
            raise RuntimeCompositionError("AuditedToolBroker is mandatory")
        if not isinstance(store, RuntimeCheckpointStore):
            raise RuntimeCompositionError("RuntimeCheckpointStore is required")
        if execution_backend.audited_tools is not audited_tools:
            raise RuntimeCompositionError("ExecutionBackend must use the composed AuditedToolBroker")
        if execution_backend.task_id != task_id or execution_backend.run_id != run_id:
            raise RuntimeCompositionError("ExecutionBackend task/run identity mismatch")
        if audited_tools.runtime is not store:
            raise RuntimeCompositionError("AuditedToolBroker must use the composed RuntimeCheckpointStore")
        if audited_tools.registry._store.database != store.database:
            raise RuntimeCompositionError("TaskRegistry and RuntimeCheckpointStore must share one database")

        # Requiring the backend to expose the exact injected adapter makes the
        # composition auditable. Backend implementations must delegate all
        # process execution to this adapter; no generic subprocess fallback.
        if getattr(backend, "execution_backend", None) is not execution_backend:
            raise RuntimeCompositionError(
                "AgentBackend must expose and use the composed ExecutionBackend"
            )

        runner = DurableTaskRunner(
            backend=backend,
            store=store,
            audited_tools=audited_tools,
        )
        return cls(
            runner=runner,
            execution_backend=execution_backend,
            audited_tools=audited_tools,
            task_id=task_id,
            run_id=run_id,
        )

    def start(self, task: Any):
        """Start the pre-bound run; the runner persists task_id=run_id."""
        return self.runner.start(self.run_id, task)

    def resume(self):
        """Resume only through the audited durable runner."""
        return self.runner.resume(self.run_id)
