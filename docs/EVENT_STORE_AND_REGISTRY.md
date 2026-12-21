# SQLite Event Store and Task Registry

## Scope
This implementation persists task metadata and coordinator events locally. It does not execute agents, tools, subprocesses, or model calls.

## Transaction model
- One SQLite transaction with `BEGIN IMMEDIATE` per write operation.
- Task row mutation, event append, and idempotency receipt commit or roll back together.
- Task IDs are checked against the published Task schema pattern before insertion.
- Optimistic concurrency uses the task `version` in the UPDATE predicate.
- SQLite WAL and `synchronous=FULL` are requested for file-backed databases; busy timeout is bounded.
- Dependencies must already exist and must be SUCCEEDED before a task can transition to READY.

## Event integrity
Events are append-oriented and form a SHA-256 hash chain over sequence, event data, and previous hash. `verify_chain()` detects altered rows and broken links. This is tamper-evident, not tamper-proof: an actor able to rewrite the entire database can recompute the chain. Backups and external anchoring are not implemented.

## Idempotency
Optional idempotency keys bind to a canonical request hash and stored response. Replaying the same key and request returns the original response; reusing a key for different input raises `IdempotencyConflict`.

## Recovery and limits
SQLite transactions provide atomic recovery after process interruption. This stage does not yet include automated crash-kill tests, backup/restore tooling, schema migration framework, distributed locking, multi-host coordination, retention, encryption-at-rest, or external audit anchoring. Do not place secrets or raw prompts in event payloads.

## API sketch
```python
from sanad.storage import TaskRegistry

registry = TaskRegistry(".sanad/sanad.sqlite3")
task = registry.create_task(
    task_id="task-001",
    goal="Inspect the requested change",
    acceptance_criteria=["A reproducible report is stored"],
    idempotency_key="create-task-001",
)
ready = registry.transition_task(
    task.task_id, "ready", expected_version=task.version
)
assert registry.events.verify_chain()
```


## Tool invocation audit lifecycle

`AuditedToolBroker` binds each workspace call to an existing RUNNING task and a durable runtime checkpoint whose `task_id` matches the request. A task-specific policy resolver supplies the capabilities used for that invocation.

Before dispatch, one SQLite transaction appends `tool.invocation.accepted` and `tool.invocation.started`. After dispatch it appends `tool.invocation.completed` or `tool.invocation.denied`. An unexpected exception leaves the `started` event unresolved because the operation may have produced a side effect before failing. Events carry the task ID, run ID, call ID, tool name, argument digest, result digest, and evidence references; raw arguments, contents, and exception messages are excluded.

A repeated call ID is rejected. `list_pending()` exposes surviving `started` events without a terminal event. `reconcile_interrupted()` records an externally supported `completed` or `not_started` outcome; both require evidence references. An `unknown` outcome remains pending. Reconciliation never replays the tool; a proven `not_started` operation must use a fresh call ID for any later attempt. This is an at-most-once replay guard, not an exactly-once guarantee for external side effects.

The runtime checkpoint and task event store must use the same SQLite file for audited runtime integration. Event append failure before dispatch prevents execution. Failure to append the terminal event after a tool side effect leaves the durable `started` event as an unresolved invocation requiring reconciliation.


## Runtime gate for audited tool calls

When a durable runner is configured with an `AuditedToolBroker`, it checks pending calls for the checkpoint's exact task/run before resuming and again before marking a verified run complete. An unresolved or `unknown` call moves the checkpoint to `tool_reconciliation_required` and keeps the run blocked. Once all calls are reconciled, a previously saved verification phase can resume without replaying the backend execution. If the saved phase was `executing`, the enclosing backend call remains separately subject to backend interruption reconciliation.

The runtime gate is opt-in at construction time for compatibility: production wiring must pass the same `AuditedToolBroker` instance to `DurableTaskRunner`. Event history scans used by pending-call detection are unbounded (`list_events(limit=None)`) so old pending calls are not silently omitted by a fixed 10,000-event window.

The audited runtime integration requires one shared SQLite database. Invocation start and verified completion serialize through `BEGIN IMMEDIATE`: either the invocation is durably started first and completion sees it as pending, or completion closes the run gate first and later invocations are rejected. Checkpoint completion and gate closure are committed in the same transaction. Unexpected tool exceptions remain pending because the side effect may have occurred before the exception. This closes the local SQLite check-then-complete race; it is not a distributed transaction or an exactly-once guarantee for external systems. Evidence references supplied during reconciliation are recorded but are not independently authenticated by this layer.

## Restricted command execution

`ToolBroker` exposes `process.run` only through fixed command IDs, never caller-supplied argv or shell strings. The initial IDs are read-only Git inspection (`git.status`, `git.diff_check`, `git.diff_stat`, `git.diff`, `git.rev_parse`) and test runners (`tests.unittest`, `tests.pytest`). Each task must explicitly list the IDs in `ToolPolicy.allowed_commands`; the default is empty (deny all command execution).

The runner pins cwd to the workspace root, uses `shell=False`, disables Git fsmonitor/hooks/external diff/textconv, filters inherited environment variables, kills the process group on timeout or output overflow, and bounds runtime (1..600 seconds) and captured output (1 KiB..10 MiB). Results include exit status, timeout/output-limit flags, duration, output, and SHA-256 evidence. A non-zero exit is a completed command invocation with a non-zero result; it is not task success. The `ExecutionBackend` adapter accepts only a command ID and routes every run through `AuditedToolBroker`.

This is an application-level capability boundary, not an OS sandbox. Test commands execute project-controlled Python code, which can still access resources available to the SANAD process; network and filesystem isolation are not claimed. The backend does not run automatically and no real command is executed by the code changes or their unit tests. Git write operations, arbitrary shell, arbitrary argv, network commands, and package installation are not in the initial allowlist.
