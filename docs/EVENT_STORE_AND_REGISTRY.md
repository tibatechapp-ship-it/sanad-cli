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
