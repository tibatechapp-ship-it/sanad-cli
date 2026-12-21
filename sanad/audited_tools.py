"""Task- and run-bound, event-audited dispatch for SANAD workspace tools.

A durable started event is committed before the tool is invoked. If a process
stops after that point, the call is treated as potentially executed and must be
reconciled; this layer never claims exactly-once external side effects.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Callable

from .runtime_store import RuntimeCheckpointStore
from .storage import EventRecord, TaskRecord, TaskRegistry
from .tool_broker import ToolBroker, ToolDenied, ToolPolicy, ToolResult


class ToolInvocationConflict(RuntimeError):
    """A tool_call_id was already used and cannot be replayed."""


class ToolInvocationBindingError(PermissionError):
    """The task, run, or task-specific capability binding is invalid."""


@dataclass(frozen=True, slots=True)
class PendingToolInvocation:
    task_id: str
    run_id: str
    tool_call_id: str
    tool: str
    started_event_hash: str


@dataclass(frozen=True, slots=True)
class AuditedToolResult:
    tool_call_id: str
    task_id: str
    run_id: str
    result: ToolResult
    started_event_hash: str
    completed_event_hash: str


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


class AuditedToolBroker:
    """Bind tool calls to a running task/run and append tamper-evident events."""

    def __init__(
        self,
        broker: ToolBroker,
        registry: TaskRegistry,
        runtime: RuntimeCheckpointStore,
        policy_for_task: Callable[[TaskRecord], ToolPolicy],
    ) -> None:
        if not callable(policy_for_task):
            raise TypeError("policy_for_task must be callable")
        if registry._store.database != runtime.database:
            raise ValueError("TaskRegistry and RuntimeCheckpointStore must share one SQLite database for atomic tool gating")
        self.broker = broker
        self.registry = registry
        self.runtime = runtime
        self.policy_for_task = policy_for_task

    def _append(self, *, event_type: str, task_id: str, run_id: str,
                call_id: str, payload: dict[str, Any]) -> EventRecord:
        return self.registry._store.transaction(
            lambda connection: TaskRegistry._append_event(
                connection, event_type=event_type, task_id=task_id,
                run_id=run_id, source_kind="tool", source_id=call_id,
                payload=payload,
            )
        )

    def finalize_run_if_no_pending(
        self, *, run_id: str, expected_revision: int, state: dict[str, Any],
    ) -> bool:
        """Atomically close the tool gate and complete the runtime checkpoint.

        Invocation start and finalization serialize on the same SQLite write
        transaction. A started call wins before completion, or the closed gate
        rejects a later call; there is no check-then-complete race.
        """
        from .runtime_store import CheckpointConflict, CheckpointNotFound, _now, _json

        def finalize(connection):
            checkpoint = connection.execute(
                "SELECT task_id, status, revision FROM runtime_checkpoints WHERE run_id=?",
                (run_id,),
            ).fetchone()
            if checkpoint is None:
                raise CheckpointNotFound(run_id)
            if checkpoint["revision"] != expected_revision:
                raise CheckpointConflict(
                    f"run {run_id} revision is {checkpoint['revision']}; expected {expected_revision}"
                )
            if checkpoint["status"] != "running":
                raise ToolInvocationBindingError("only a running checkpoint can be finalized")
            task_id = checkpoint["task_id"]
            pending = connection.execute(
                """SELECT started.source_id
                   FROM events AS started
                   WHERE started.task_id=? AND started.run_id=?
                     AND started.source_kind='tool'
                     AND started.event_type='tool.invocation.started'
                     AND NOT EXISTS (
                         SELECT 1 FROM events AS terminal
                         WHERE terminal.task_id=started.task_id
                           AND terminal.source_kind='tool'
                           AND terminal.source_id=started.source_id
                           AND terminal.event_type IN (
                               'tool.invocation.completed',
                               'tool.invocation.denied',
                               'tool.invocation.reconciled'
                           )
                     )
                   LIMIT 1""",
                (task_id, run_id),
            ).fetchone()
            if pending is not None:
                return False
            now = _utc_now()
            connection.execute(
                """INSERT INTO runtime_tool_gates(run_id, status, updated_at)
                   VALUES (?, 'closed', ?)
                   ON CONFLICT(run_id) DO UPDATE SET status='closed', updated_at=excluded.updated_at""",
                (run_id, now),
            )
            cursor = connection.execute(
                """UPDATE runtime_checkpoints
                   SET state_json=?, status='completed', revision=revision+1, updated_at=?
                   WHERE run_id=? AND revision=? AND status='running'""",
                (_json(state), now, run_id, expected_revision),
            )
            if cursor.rowcount != 1:
                raise CheckpointConflict(f"concurrent completion detected for run {run_id}")
            return True

        return self.registry._store.transaction(finalize)

    def list_pending(self, *, task_id: str | None = None) -> tuple[PendingToolInvocation, ...]:
        """Return started calls without a terminal or successful reconciliation event."""
        events = self.registry.events.list_events(task_id=task_id, limit=None)
        grouped: dict[tuple[str, str], list[EventRecord]] = {}
        for event in events:
            if event.source_kind == "tool":
                grouped.setdefault((event.task_id, event.source_id), []).append(event)
        pending = []
        terminal = {"tool.invocation.completed", "tool.invocation.denied",
                    "tool.invocation.failed", "tool.invocation.reconciled"}
        for (bound_task, call_id), history in grouped.items():
            if not any(e.event_type == "tool.invocation.started" for e in history):
                continue
            if any(e.event_type in terminal for e in history):
                continue
            started = next(e for e in history if e.event_type == "tool.invocation.started")
            pending.append(PendingToolInvocation(
                bound_task, started.run_id or "", call_id,
                str(started.payload.get("tool", "")), started.event_hash,
            ))
        return tuple(sorted(pending, key=lambda item: (item.task_id, item.tool_call_id)))

    def reconcile_interrupted(
        self, *, task_id: str, run_id: str, tool_call_id: str,
        outcome: str, evidence: tuple[str, ...] | list[str] = (),
    ) -> EventRecord:
        """Record external evidence for a started call; never execute or replay it."""
        if outcome not in {"completed", "not_started", "unknown"}:
            raise ValueError("outcome must be completed, not_started, or unknown")
        refs = tuple(evidence)
        if any(not isinstance(item, str) or not item.strip() or len(item) > 512 for item in refs):
            raise ValueError("evidence references must be non-empty strings of at most 512 characters")
        if outcome in {"completed", "not_started"} and not refs:
            raise ValueError("completed/not_started reconciliation requires evidence references")
        def reconcile(connection):
            rows = connection.execute(
                """SELECT * FROM events
                   WHERE task_id=? AND source_kind='tool' AND source_id=?
                   ORDER BY sequence""",
                (task_id, tool_call_id),
            ).fetchall()
            history = [self.registry.events._record(row) for row in rows]
            started = next((event for event in history
                            if event.event_type == "tool.invocation.started"), None)
            if started is None or started.run_id != run_id:
                raise ToolInvocationBindingError("no matching started invocation exists")
            if any(event.event_type in {
                "tool.invocation.completed", "tool.invocation.denied",
                "tool.invocation.reconciled",
            } for event in history):
                raise ToolInvocationConflict("invocation already has a terminal event")
            event_type = ("tool.invocation.reconciled" if outcome != "unknown"
                          else "tool.invocation.reconciliation_unknown")
            return TaskRegistry._append_event(
                connection, event_type=event_type, task_id=task_id,
                run_id=run_id, source_kind="tool", source_id=tool_call_id,
                payload={"outcome": outcome, "evidence": list(refs),
                         "started_event_hash": started.event_hash},
            )
        return self.registry._store.transaction(reconcile)

    def invoke(
        self, *, task_id: str, run_id: str, tool_call_id: str,
        name: str, arguments: dict[str, Any],
    ) -> AuditedToolResult:
        for label, value in (("task_id", task_id), ("run_id", run_id),
                             ("tool_call_id", tool_call_id)):
            if not isinstance(value, str) or not value.strip() or len(value) > 128:
                raise ValueError(f"{label} must contain 1..128 characters")
        if not isinstance(arguments, dict):
            raise ValueError("arguments must be an object")

        checkpoint = self.runtime.load(run_id)
        if checkpoint.task_id != task_id:
            raise ToolInvocationBindingError("run is not bound to the requested task")
        if checkpoint.status != "running":
            raise ToolInvocationBindingError("tool calls require an active runtime checkpoint")
        task = self.registry.get_task(task_id)
        if task.status.value != "running":
            raise ToolInvocationBindingError("tool calls require a running task")

        policy = self.policy_for_task(task)
        if not isinstance(policy, ToolPolicy):
            raise TypeError("task policy resolver must return ToolPolicy")
        argument_hash = hashlib.sha256(_canonical(arguments)).hexdigest()

        # The accepted/started pair is durable before any workspace side effect.
        def start_events(connection):
            # Recheck task/run state and the run gate in the same write transaction
            # that records "started", so finalization cannot race a new invocation.
            current_checkpoint = connection.execute(
                "SELECT task_id, status FROM runtime_checkpoints WHERE run_id=?",
                (run_id,),
            ).fetchone()
            current_task = connection.execute(
                "SELECT status FROM tasks WHERE task_id=?", (task_id,)
            ).fetchone()
            if (current_checkpoint is None or current_checkpoint["task_id"] != task_id
                    or current_checkpoint["status"] != "running"
                    or current_task is None or current_task["status"] != "running"):
                raise ToolInvocationBindingError("task/run is no longer active")
            gate = connection.execute(
                "SELECT status FROM runtime_tool_gates WHERE run_id=?", (run_id,)
            ).fetchone()
            if gate is not None and gate["status"] == "closed":
                raise ToolInvocationBindingError("runtime tool gate is closed")
            connection.execute(
                """INSERT INTO runtime_tool_gates(run_id, status, updated_at)
                   VALUES (?, 'open', ?)
                   ON CONFLICT(run_id) DO NOTHING""",
                (run_id, _utc_now()),
            )
            prior = connection.execute(
                "SELECT event_type FROM events WHERE task_id=? AND source_kind='tool' AND source_id=?",
                (task_id, tool_call_id),
            ).fetchall()
            if prior:
                raise ToolInvocationConflict(
                    "tool_call_id already exists; inspect its events and reconcile instead of replaying"
                )
            accepted = TaskRegistry._append_event(
                connection, event_type="tool.invocation.accepted", task_id=task_id,
                run_id=run_id, source_kind="tool", source_id=tool_call_id,
                payload={"tool": name, "arguments_sha256": argument_hash},
            )
            started = TaskRegistry._append_event(
                connection, event_type="tool.invocation.started", task_id=task_id,
                run_id=run_id, source_kind="tool", source_id=tool_call_id,
                payload={"tool": name, "accepted_event_hash": accepted.event_hash},
            )
            return started

        started = self.registry._store.transaction(start_events)
        scoped_broker = ToolBroker(self.broker.workspace, policy)
        try:
            result = scoped_broker.invoke(name, arguments)
        except ToolDenied as exc:
            self._append(
                event_type="tool.invocation.denied", task_id=task_id, run_id=run_id,
                call_id=tool_call_id,
                payload={"tool": name, "error_type": type(exc).__name__,
                         "started_event_hash": started.event_hash},
            )
            raise
        # Any other exception leaves the durable "started" event pending.
        # The operation may have produced an external side effect before failing;
        # callers must reconcile it rather than treating the exception as proof of no-op.

        result_hash = hashlib.sha256(_canonical({
            "tool": result.tool, "data": result.data, "evidence": list(result.evidence),
        })).hexdigest()
        completed = self._append(
            event_type="tool.invocation.completed", task_id=task_id, run_id=run_id,
            call_id=tool_call_id,
            payload={"tool": result.tool, "result_sha256": result_hash,
                     "evidence": list(result.evidence),
                     "started_event_hash": started.event_hash},
        )
        return AuditedToolResult(tool_call_id, task_id, run_id, result,
                                 started.event_hash, completed.event_hash)
