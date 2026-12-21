"""Audited adapter for restricted command execution.

This adapter never accepts raw argv. It routes fixed command IDs through the
task-bound AuditedToolBroker so policy checks and invocation events are applied.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .audited_tools import AuditedToolBroker


@dataclass(frozen=True, slots=True)
class CommandExecutionResult:
    command_id: str
    exit_code: int
    stdout: str
    timed_out: bool
    output_limited: bool
    duration_ms: int
    evidence: tuple[str, ...]


class ExecutionBackend:
    """Run a granted command under one durable task/run identity."""

    def __init__(
        self,
        audited_tools: AuditedToolBroker,
        *,
        task_id: str,
        run_id: str,
    ) -> None:
        if not isinstance(audited_tools, AuditedToolBroker):
            raise TypeError("audited_tools must be an AuditedToolBroker")
        if not isinstance(task_id, str) or not task_id.strip():
            raise ValueError("task_id must be non-empty")
        if not isinstance(run_id, str) or not run_id.strip():
            raise ValueError("run_id must be non-empty")
        self.audited_tools = audited_tools
        self.task_id = task_id
        self.run_id = run_id

    def run(self, command_id: str, *, tool_call_id: str) -> CommandExecutionResult:
        result = self.audited_tools.invoke(
            task_id=self.task_id,
            run_id=self.run_id,
            tool_call_id=tool_call_id,
            name="process.run",
            arguments={"command_id": command_id},
        )
        data: dict[str, Any] = result.result.data
        return CommandExecutionResult(
            command_id=str(data["command_id"]),
            exit_code=int(data["exit_code"]),
            stdout=str(data["stdout"]),
            timed_out=bool(data["timed_out"]),
            output_limited=bool(data["output_limited"]),
            duration_ms=int(data["duration_ms"]),
            evidence=tuple(result.result.evidence),
        )
