"""Crash-aware durable execution for SANAD task runs.

A checkpoint is written before and after each backend execution call. If the
process dies while a tool call is in flight, resume refuses to replay it:
the caller must reconcile possible side effects first.
"""
from __future__ import annotations

from typing import Any

from .runtime_store import CheckpointConflict, RuntimeCheckpointStore
from .task_runner import (
    AgentBackend, Execution, Plan, Task, TaskResult, TaskStatus, Verification,
)


class DurableTaskRunner:
    def __init__(self, backend: AgentBackend, store: RuntimeCheckpointStore,
                 audited_tools: Any | None = None) -> None:
        self.backend = backend
        self.store = store
        self.audited_tools = audited_tools

    def _pending_tools(self, task_id: str, run_id: str) -> tuple[Any, ...]:
        if self.audited_tools is None:
            return ()
        pending = self.audited_tools.list_pending(task_id=task_id)
        return tuple(item for item in pending if item.run_id == run_id)

    def _block_for_pending_tools(self, run_id: str, checkpoint: Any) -> TaskResult | None:
        pending = self._pending_tools(checkpoint.task_id, run_id)
        state = checkpoint.state
        if pending:
            reason = ("runtime is blocked: unresolved audited tool invocation(s): "
                      + ", ".join(item.tool_call_id for item in pending))
            if state.get("phase") != "tool_reconciliation_required":
                state["phase_before_tool_reconciliation"] = state.get("phase")
            state.update(phase="tool_reconciliation_required", summary=reason,
                         failures=[reason],
                         pending_tool_call_ids=[item.tool_call_id for item in pending])
            self._save(run_id, checkpoint, state, "blocked")
            return TaskResult(TaskStatus.BLOCKED, state.get("attempt", 0), reason,
                              failures=(reason,))
        if state.get("phase") == "tool_reconciliation_required":
            previous = state.pop("phase_before_tool_reconciliation", None)
            state.pop("pending_tool_call_ids", None)
            if previous == "executing":
                reason = ("tool invocation is reconciled, but the enclosing backend call "
                          "was interrupted; backend reconciliation is still required")
                state.update(phase="reconciliation_required", summary=reason, failures=[reason])
                self._save(run_id, checkpoint, state, "blocked")
                return TaskResult(TaskStatus.BLOCKED, state.get("attempt", 0), reason,
                                  failures=(reason,))
            if previous not in {"ready_to_execute", "verification_pending"}:
                previous = "ready_to_execute"
            state["phase"] = previous
            state.pop("summary", None)
            state["failures"] = []
            checkpoint = self._save(run_id, checkpoint, state, "running")
        return None

    @staticmethod
    def _plan_dict(plan: Plan) -> dict[str, Any]:
        return {"steps": list(plan.steps), "acceptance_criteria": list(plan.acceptance_criteria)}

    @staticmethod
    def _plan(value: dict[str, Any]) -> Plan:
        return Plan(tuple(value["steps"]), tuple(value["acceptance_criteria"]))

    @staticmethod
    def _execution_dict(value: Execution) -> dict[str, Any]:
        return {"changed": value.changed, "summary": value.summary,
                "evidence": list(value.evidence), "blocked_reason": value.blocked_reason}

    @staticmethod
    def _execution(value: dict[str, Any]) -> Execution:
        return Execution(bool(value["changed"]), str(value["summary"]),
                         tuple(value.get("evidence", ())), value.get("blocked_reason"))

    @staticmethod
    def _task_dict(task: Task) -> dict[str, Any]:
        return {"goal": task.goal, "workspace": task.workspace, "max_attempts": task.max_attempts}

    @staticmethod
    def _task(value: dict[str, Any]) -> Task:
        return Task(value["goal"], value["workspace"], value["max_attempts"])

    def start(self, run_id: str, task: Task) -> TaskResult:
        plan = self.backend.plan(task, ())
        self.store.create(
            run_id=run_id, task_id=run_id,
            state={"task": self._task_dict(task), "plan": self._plan_dict(plan),
                   "attempt": 1, "failures": [], "phase": "ready_to_execute"},
            status="running",
        )
        return self._advance(run_id)

    def resume(self, run_id: str) -> TaskResult:
        checkpoint = self.store.load(run_id)
        state = checkpoint.state
        tool_block = self._block_for_pending_tools(run_id, checkpoint)
        if tool_block is not None:
            return tool_block
        checkpoint = self.store.load(run_id)
        state = checkpoint.state
        if checkpoint.status in {"completed", "blocked", "failed"}:
            status = TaskStatus(checkpoint.status)
            return TaskResult(status, state.get("attempt", 0),
                              state.get("summary", "run is already terminal"),
                              tuple(state.get("evidence", ())),
                              tuple(state.get("failures", ())))
        if state.get("phase") == "executing":
            reason = ("execution was interrupted while a backend call may have been in flight; "
                      "reconcile side effects before resuming")
            state.update(phase="reconciliation_required", summary=reason,
                         failures=[reason])
            self._save(run_id, checkpoint, state, "blocked")
            return TaskResult(TaskStatus.BLOCKED, state.get("attempt", 0), reason,
                              failures=(reason,))
        if state.get("phase") == "reconciliation_required":
            reason = state.get("summary", "execution requires reconciliation")
            return TaskResult(TaskStatus.BLOCKED, state.get("attempt", 0), reason,
                              failures=tuple(state.get("failures", (reason,))))
        return self._advance(run_id)

    def reconcile_interrupted(
        self, run_id: str, *, outcome: str, execution: Execution | None = None
    ) -> TaskResult:
        """Resolve an interrupted backend call only after external evidence review.

        outcome='completed' supplies the observed result for verification;
        outcome='not_started' explicitly authorizes a fresh execution attempt;
        outcome='unknown' keeps the run blocked and records the uncertainty.
        """
        if outcome not in {"completed", "not_started", "unknown"}:
            raise ValueError("outcome must be completed, not_started, or unknown")
        checkpoint = self.store.load(run_id)
        state = checkpoint.state
        if state.get("phase") != "reconciliation_required":
            raise ValueError("run is not awaiting interruption reconciliation")
        if outcome == "completed":
            if execution is None:
                raise ValueError("completed outcome requires observed execution details")
            state["execution"] = self._execution_dict(execution)
            state["phase"] = "verification_pending"
            state.pop("summary", None)
            state["failures"] = []
            checkpoint = self._save(run_id, checkpoint, state, "running")
            return self._advance(run_id)
        if outcome == "not_started":
            if execution is not None:
                raise ValueError("execution details are not valid for not_started")
            state["phase"] = "ready_to_execute"
            state.pop("summary", None)
            state["failures"] = []
            checkpoint = self._save(run_id, checkpoint, state, "running")
            return self._advance(run_id)
        reason = "execution outcome remains unknown; manual investigation is required"
        state.update(phase="reconciliation_required", summary=reason, failures=[reason])
        self._save(run_id, checkpoint, state, "blocked")
        return TaskResult(TaskStatus.BLOCKED, state.get("attempt", 0), reason,
                          failures=(reason,))

    def _save(self, run_id: str, checkpoint: Any, state: dict[str, Any],
              status: str = "running") -> Any:
        return self.store.save(run_id, expected_revision=checkpoint.revision,
                               state=state, status=status)

    def _advance(self, run_id: str) -> TaskResult:
        checkpoint = self.store.load(run_id)
        state = checkpoint.state
        task = self._task(state["task"])
        while True:
            phase = state["phase"]
            attempt = state["attempt"]
            plan = self._plan(state["plan"])

            if phase == "ready_to_execute":
                state["phase"] = "executing"
                checkpoint = self._save(run_id, checkpoint, state)
                try:
                    execution = self.backend.execute(task, plan, attempt)
                except PermissionError as exc:
                    reason = str(exc) or "execution requires an unavailable permission"
                    state.update(phase="terminal", summary=reason, failures=[reason])
                    self._save(run_id, checkpoint, state, "blocked")
                    return TaskResult(TaskStatus.BLOCKED, attempt, reason, failures=(reason,))
                state["execution"] = self._execution_dict(execution)
                state["phase"] = "verification_pending"
                checkpoint = self._save(run_id, checkpoint, state)

            if state["phase"] == "verification_pending":
                execution = self._execution(state["execution"])
                if execution.blocked_reason:
                    reason = execution.blocked_reason
                    state.update(phase="terminal", summary=execution.summary,
                                 failures=[reason], evidence=list(execution.evidence))
                    self._save(run_id, checkpoint, state, "blocked")
                    return TaskResult(TaskStatus.BLOCKED, attempt, execution.summary,
                                      execution.evidence, (reason,))
                verification = self.backend.verify(task, plan, execution)
                evidence = tuple(dict.fromkeys(execution.evidence + verification.evidence))
                if verification.passed and verification.evidence:
                    # A task cannot become complete while any audited call remains unresolved.
                    pending = self._pending_tools(checkpoint.task_id, run_id)
                    if pending:
                        reason = ("verification passed but audited tool invocations remain unresolved: "
                                  + ", ".join(item.tool_call_id for item in pending))
                        state.update(phase="tool_reconciliation_required", summary=reason,
                                     failures=[reason],
                                     phase_before_tool_reconciliation="verification_pending",
                                     pending_tool_call_ids=[item.tool_call_id for item in pending])
                        self._save(run_id, checkpoint, state, "blocked")
                        return TaskResult(TaskStatus.BLOCKED, attempt, reason,
                                          evidence, (reason,))
                    state.update(phase="terminal", summary=execution.summary,
                                 evidence=list(evidence), failures=[])
                    if self.audited_tools is not None:
                        completed = self.audited_tools.finalize_run_if_no_pending(
                            run_id=run_id, expected_revision=checkpoint.revision, state=state,
                        )
                        if not completed:
                            reason = "verification passed but audited tool invocations remain unresolved"
                            state.update(
                                phase="tool_reconciliation_required", summary=reason,
                                failures=[reason],
                                phase_before_tool_reconciliation="verification_pending",
                            )
                            self._save(run_id, checkpoint, state, "blocked")
                            return TaskResult(TaskStatus.BLOCKED, attempt, reason,
                                              evidence, (reason,))
                    else:
                        self._save(run_id, checkpoint, state, "completed")
                    return TaskResult(TaskStatus.COMPLETED, attempt, execution.summary, evidence)
                failures = verification.failures or (
                    ("verifier passed without evidence",) if verification.passed
                    else ("verification did not pass",)
                )
                state["failures"] = list(failures)
                state["evidence"] = list(evidence)
                if attempt >= task.max_attempts:
                    summary = "maximum repair attempts reached"
                    state.update(phase="terminal", summary=summary)
                    self._save(run_id, checkpoint, state, "failed")
                    return TaskResult(TaskStatus.FAILED, attempt, summary, evidence, failures)
                next_plan = self.backend.repair_plan(task, failures, attempt + 1)
                state.update(plan=self._plan_dict(next_plan), attempt=attempt + 1,
                             phase="ready_to_execute")
                checkpoint = self._save(run_id, checkpoint, state)
                continue

            raise RuntimeError(f"unsupported durable run phase: {phase}")
