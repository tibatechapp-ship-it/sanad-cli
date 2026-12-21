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
        history = [event for event in self.registry.events.list_events(task_id=task_id, limit=None)
                   if event.source_kind == "tool" and event.source_id == tool_call_id]
        started = next((event for event in history
                        if event.event_type == "tool.invocation.started"), None)
        if started is None or started.run_id != run_id:
            raise ToolInvocationBindingError("no matching started invocation exists")
        if any(event.event_type in {
            "tool.invocation.completed", "tool.invocation.denied",
            "tool.invocation.failed", "tool.invocation.reconciled",
        } for event in history):
            raise ToolInvocationConflict("invocation already has a terminal event")
        event_type = ("tool.invocation.reconciled" if outcome != "unknown"
                      else "tool.invocation.reconciliation_unknown")
        return self._append(
            event_type=event_type, task_id=task_id, run_id=run_id,
            call_id=tool_call_id,
            payload={"outcome": outcome, "evidence": list(refs),
                     "started_event_hash": started.event_hash},
        )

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
        except Exception as exc:
            # Store only exception class; exception text may contain paths or secrets.
            self._append(
                event_type="tool.invocation.failed", task_id=task_id, run_id=run_id,
                call_id=tool_call_id,
                payload={"tool": name, "error_type": type(exc).__name__,
                         "started_event_hash": started.event_hash},
            )
            raise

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
