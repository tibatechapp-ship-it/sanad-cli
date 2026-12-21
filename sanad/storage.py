"""SQLite-backed task registry and append-only, hash-chained event store.

This module persists coordinator metadata only. It never executes commands,
agents, tools, or model requests.
"""
from __future__ import annotations

import hashlib
from contextlib import closing
import json
import re
import sqlite3
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, TypeVar

from .dag import DependencyGraphError, TaskNode, build_execution_order
from .state_machine import TaskStatus, transition

T = TypeVar("T")
_GENESIS_HASH = "0" * 64


class RegistryError(RuntimeError):
    """Base class for registry errors."""


class TaskNotFound(RegistryError):
    """A referenced task does not exist."""


class VersionConflict(RegistryError):
    """The task version differs from the caller's expected version."""


class IdempotencyConflict(RegistryError):
    """An idempotency key was reused with a different request."""


class DependencyNotReady(RegistryError):
    """A task cannot be made ready until all dependencies have succeeded."""


@dataclass(frozen=True, slots=True)
class TaskRecord:
    task_id: str
    goal: str
    status: TaskStatus
    depends_on: tuple[str, ...]
    acceptance_criteria: tuple[str, ...]
    version: int
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class EventRecord:
    sequence: int
    event_id: str
    event_type: str
    occurred_at: str
    task_id: str
    run_id: str | None
    source_kind: str
    source_id: str
    payload: dict[str, Any]
    previous_hash: str
    event_hash: str


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _request_hash(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _task_from_row(row: sqlite3.Row) -> TaskRecord:
    return TaskRecord(
        task_id=row["task_id"],
        goal=row["goal"],
        status=TaskStatus(row["status"]),
        depends_on=tuple(json.loads(row["depends_on_json"])),
        acceptance_criteria=tuple(json.loads(row["acceptance_json"])),
        version=row["version"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class SQLiteStore:
    """Connection-per-operation SQLite store with explicit write transactions."""

    def __init__(self, database: str | Path, *, busy_timeout_ms: int = 5000) -> None:
        if type(busy_timeout_ms) is not int or busy_timeout_ms < 1:
            raise ValueError("busy_timeout_ms must be a positive integer")
        raw_database = str(database)
        if raw_database == ":memory:":
            raise ValueError("use a file-backed SQLite database; :memory: is not supported")
        # Resolve ~ and relative paths once so directory creation and SQLite connect
        # always target the same file (sqlite3 does not expand shell-style ~ paths).
        resolved_database = Path(raw_database).expanduser().resolve()
        resolved_database.parent.mkdir(parents=True, exist_ok=True)
        self.database = str(resolved_database)
        self.busy_timeout_ms = busy_timeout_ms
        self.initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database,
            timeout=self.busy_timeout_ms / 1000,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(f"PRAGMA busy_timeout = {self.busy_timeout_ms}")
        connection.execute("PRAGMA synchronous = FULL")
        return connection

    def initialize(self) -> None:
        with closing(self._connect()) as connection:
            if self.database != ":memory:":
                connection.execute("PRAGMA journal_mode = WAL")
                connection.execute("PRAGMA synchronous = FULL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    goal TEXT NOT NULL,
                    status TEXT NOT NULL,
                    depends_on_json TEXT NOT NULL,
                    acceptance_json TEXT NOT NULL,
                    version INTEGER NOT NULL CHECK(version >= 1),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT NOT NULL UNIQUE,
                    event_type TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    task_id TEXT NOT NULL REFERENCES tasks(task_id),
                    run_id TEXT,
                    source_kind TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    previous_hash TEXT NOT NULL,
                    event_hash TEXT NOT NULL UNIQUE,
                    idempotency_key TEXT UNIQUE
                );
                CREATE INDEX IF NOT EXISTS idx_events_task_sequence
                    ON events(task_id, sequence);
                CREATE TABLE IF NOT EXISTS idempotency_receipts (
                    idempotency_key TEXT PRIMARY KEY,
                    request_hash TEXT NOT NULL,
                    response_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def transaction(self, operation: Callable[[sqlite3.Connection], T]) -> T:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            result = operation(connection)
            connection.commit()
            return result
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()


class EventStore:
    """Read and verify the append-only event history."""

    def __init__(self, database: str | Path) -> None:
        self._store = SQLiteStore(database)

    def list_events(self, *, task_id: str | None = None,
                    limit: int | None = 1000) -> tuple[EventRecord, ...]:
        """List events in sequence order; limit=None reads the complete history."""
        if limit is not None and (type(limit) is not int or not 1 <= limit <= 10000):
            raise ValueError("limit must be None or an integer between 1 and 10000")
        with closing(self._store._connect()) as connection:
            if task_id is None and limit is None:
                rows = connection.execute(
                    "SELECT * FROM events ORDER BY sequence"
                ).fetchall()
            elif task_id is None:
                rows = connection.execute(
                    "SELECT * FROM events ORDER BY sequence LIMIT ?", (limit,)
                ).fetchall()
            elif limit is None:
                rows = connection.execute(
                    "SELECT * FROM events WHERE task_id = ? ORDER BY sequence", (task_id,)
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM events WHERE task_id = ? ORDER BY sequence LIMIT ?",
                    (task_id, limit),
                ).fetchall()
        return tuple(self._event_from_row(row) for row in rows)

    @staticmethod
    def _event_from_row(row: sqlite3.Row) -> EventRecord:
        return EventRecord(
            sequence=row["sequence"],
            event_id=row["event_id"],
            event_type=row["event_type"],
            occurred_at=row["occurred_at"],
            task_id=row["task_id"],
            run_id=row["run_id"],
            source_kind=row["source_kind"],
            source_id=row["source_id"],
            payload=json.loads(row["payload_json"]),
            previous_hash=row["previous_hash"],
            event_hash=row["event_hash"],
        )

    def verify_chain(self) -> bool:
        """Verify event ordering and hash links; this detects edits, not deletion by a privileged actor."""
        with closing(self._store._connect()) as connection:
            rows = connection.execute("SELECT * FROM events ORDER BY sequence").fetchall()
        previous_hash = _GENESIS_HASH
        expected_sequence = 1
        for row in rows:
            if row["sequence"] != expected_sequence or row["previous_hash"] != previous_hash:
                return False
            body = {
                "sequence": row["sequence"],
                "event_id": row["event_id"],
                "event_type": row["event_type"],
                "occurred_at": row["occurred_at"],
                "task_id": row["task_id"],
                "run_id": row["run_id"],
                "source_kind": row["source_kind"],
                "source_id": row["source_id"],
                "payload": json.loads(row["payload_json"]),
                "previous_hash": previous_hash,
            }
            calculated = hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()
            if calculated != row["event_hash"]:
                return False
            previous_hash = calculated
            expected_sequence += 1
        return True


class TaskRegistry:
    """Transactional task metadata registry with optimistic versions and idempotency."""

    def __init__(self, database: str | Path) -> None:
        self._store = SQLiteStore(database)
        self.events = EventStore(database)

    @staticmethod
    def _record_response(task: TaskRecord) -> str:
        data = asdict(task)
        data["status"] = task.status.value
        data["depends_on"] = list(task.depends_on)
        data["acceptance_criteria"] = list(task.acceptance_criteria)
        return _canonical(data)

    @staticmethod
    def _record_from_json(value: str) -> TaskRecord:
        data = json.loads(value)
        data["status"] = TaskStatus(data["status"])
        data["depends_on"] = tuple(data["depends_on"])
        data["acceptance_criteria"] = tuple(data["acceptance_criteria"])
        return TaskRecord(**data)

    def _idempotent(
        self,
        connection: sqlite3.Connection,
        key: str | None,
        request: dict[str, Any],
        operation: Callable[[], TaskRecord],
    ) -> TaskRecord:
        if key is not None:
            if not isinstance(key, str) or not key.strip() or len(key) > 128:
                raise ValueError("idempotency_key must contain 1..128 non-whitespace characters")
            fingerprint = _request_hash(request)
            receipt = connection.execute(
                "SELECT request_hash, response_json FROM idempotency_receipts WHERE idempotency_key = ?",
                (key,),
            ).fetchone()
            if receipt is not None:
                if receipt["request_hash"] != fingerprint:
                    raise IdempotencyConflict("idempotency key was already used for a different request")
                return self._record_from_json(receipt["response_json"])
        result = operation()
        if key is not None:
            connection.execute(
                "INSERT INTO idempotency_receipts VALUES (?, ?, ?, ?)",
                (key, _request_hash(request), self._record_response(result), _utc_now()),
            )
        return result

    def create_task(
        self,
        *,
        task_id: str,
        goal: str,
        acceptance_criteria: tuple[str, ...] | list[str],
        depends_on: tuple[str, ...] | list[str] = (),
        idempotency_key: str | None = None,
        source_id: str = "local-user",
    ) -> TaskRecord:
        if not isinstance(task_id, str) or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", task_id) is None:
            raise ValueError("task_id must match the SANAD task ID contract")
        if not isinstance(goal, str) or not goal.strip() or len(goal) > 12000:
            raise ValueError("goal must contain 1..12000 characters")
        criteria = tuple(acceptance_criteria)
        dependencies = tuple(depends_on)
        if not criteria or len(criteria) > 100 or any(not isinstance(x, str) or not x.strip() or len(x) > 2000 for x in criteria):
            raise ValueError("acceptance_criteria must contain 1..100 non-empty strings (max 2000 chars)")
        if len(dependencies) > 256 or any(
            not isinstance(x, str) or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", x) is None
            for x in dependencies
        ):
            raise ValueError("depends_on must contain at most 256 valid SANAD task IDs")
        if not isinstance(source_id, str) or not source_id.strip() or len(source_id) > 128:
            raise ValueError("source_id must contain 1..128 characters")
        request = {
            "op": "create_task", "task_id": task_id, "goal": goal,
            "acceptance_criteria": list(criteria), "depends_on": list(dependencies),
            "source_id": source_id,
        }

        def operation(connection: sqlite3.Connection) -> TaskRecord:
            def create() -> TaskRecord:
                existing = connection.execute(
                    "SELECT task_id FROM tasks WHERE task_id = ?", (task_id,)
                ).fetchone()
                if existing is not None:
                    raise RegistryError(f"task already exists: {task_id}")
                rows = connection.execute("SELECT task_id, depends_on_json FROM tasks").fetchall()
                known = {row["task_id"] for row in rows}
                missing = sorted(set(dependencies) - known)
                if missing:
                    raise DependencyGraphError(f"unknown dependencies: {', '.join(missing)}")
                graph = [TaskNode(row["task_id"], tuple(json.loads(row["depends_on_json"]))) for row in rows]
                graph.append(TaskNode(task_id, dependencies))
                build_execution_order(graph)
                now = _utc_now()
                connection.execute(
                    "INSERT INTO tasks VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
                    (task_id, goal, TaskStatus.PENDING.value, _canonical(list(dependencies)),
                     _canonical(list(criteria)), now, now),
                )
                self._append_event(
                    connection, event_type="task.created", task_id=task_id,
                    source_kind="user", source_id=source_id,
                    payload={"status": TaskStatus.PENDING.value, "version": 1,
                             "depends_on": list(dependencies)},
                    idempotency_key=idempotency_key,
                )
                return self._get_task(connection, task_id)
            return self._idempotent(connection, idempotency_key, request, create)

        return self._store.transaction(operation)

    def get_task(self, task_id: str) -> TaskRecord:
        with closing(self._store._connect()) as connection:
            return self._get_task(connection, task_id)

    @staticmethod
    def _get_task(connection: sqlite3.Connection, task_id: str) -> TaskRecord:
        row = connection.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            raise TaskNotFound(task_id)
        return _task_from_row(row)

    def list_tasks(self) -> tuple[TaskRecord, ...]:
        with closing(self._store._connect()) as connection:
            rows = connection.execute("SELECT * FROM tasks ORDER BY task_id").fetchall()
        return tuple(_task_from_row(row) for row in rows)

    def transition_task(
        self,
        task_id: str,
        target: TaskStatus | str,
        *,
        expected_version: int,
        idempotency_key: str | None = None,
        source_kind: str = "system",
        source_id: str = "coordinator",
        run_id: str | None = None,
    ) -> TaskRecord:
        if type(expected_version) is not int or expected_version < 1:
            raise ValueError("expected_version must be a positive integer")
        target_status = TaskStatus(target)
        if source_kind not in {"user", "planner", "scheduler", "agent", "tool", "system"}:
            raise ValueError("invalid source_kind")
        if not isinstance(source_id, str) or not source_id.strip() or len(source_id) > 128:
            raise ValueError("source_id must contain 1..128 characters")
        if run_id is not None and (not isinstance(run_id, str) or not run_id.strip() or len(run_id) > 128):
            raise ValueError("run_id must be null or contain 1..128 characters")
        request = {
            "op": "transition_task", "task_id": task_id,
            "target": target_status.value, "expected_version": expected_version,
            "source_kind": source_kind, "source_id": source_id, "run_id": run_id,
        }

        def operation(connection: sqlite3.Connection) -> TaskRecord:
            def update() -> TaskRecord:
                current = self._get_task(connection, task_id)
                if current.version != expected_version:
                    raise VersionConflict(
                        f"task {task_id} version is {current.version}; expected {expected_version}"
                    )
                next_status = transition(current.status, target_status)
                if next_status is TaskStatus.READY:
                    for dependency in current.depends_on:
                        dependency_record = self._get_task(connection, dependency)
                        if dependency_record.status is not TaskStatus.SUCCEEDED:
                            raise DependencyNotReady(
                                f"dependency '{dependency}' is {dependency_record.status.value}"
                            )
                now = _utc_now()
                cursor = connection.execute(
                    """UPDATE tasks SET status = ?, version = version + 1, updated_at = ?
                       WHERE task_id = ? AND version = ?""",
                    (next_status.value, now, task_id, expected_version),
                )
                if cursor.rowcount != 1:
                    raise VersionConflict(f"concurrent update detected for task {task_id}")
                event_type = {
                    TaskStatus.READY: "task.ready",
                    TaskStatus.RUNNING: "task.started",
                    TaskStatus.BLOCKED: "task.blocked",
                    TaskStatus.SUCCEEDED: "task.succeeded",
                    TaskStatus.FAILED: "task.failed",
                    TaskStatus.CANCELLED: "task.cancelled",
                    TaskStatus.NEEDS_APPROVAL: "approval.requested",
                }.get(next_status, "task.blocked")
                self._append_event(
                    connection, event_type=event_type, task_id=task_id,
                    source_kind=source_kind, source_id=source_id,
                    run_id=run_id,
                    payload={"from": current.status.value, "to": next_status.value,
                             "version": expected_version + 1},
                    idempotency_key=idempotency_key,
                )
                return self._get_task(connection, task_id)
            return self._idempotent(connection, idempotency_key, request, update)

        return self._store.transaction(operation)

    @staticmethod
    def _append_event(
        connection: sqlite3.Connection,
        *,
        event_type: str,
        task_id: str,
        source_kind: str,
        source_id: str,
        payload: dict[str, Any],
        run_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> EventRecord:
        previous = connection.execute(
            "SELECT event_hash FROM events ORDER BY sequence DESC LIMIT 1"
        ).fetchone()
        previous_hash = previous["event_hash"] if previous else _GENESIS_HASH
        occurred_at = _utc_now()
        event_id = str(uuid.uuid4())
        body = {
            "event_id": event_id, "event_type": event_type,
            "occurred_at": occurred_at, "task_id": task_id,
            "run_id": run_id, "source_kind": source_kind,
            "source_id": source_id, "payload": payload,
            "previous_hash": previous_hash,
        }
        # Sequence is included in the hash; reserve it under BEGIN IMMEDIATE.
        sequence = connection.execute(
            "SELECT COALESCE(MAX(sequence), 0) + 1 AS next_sequence FROM events"
        ).fetchone()["next_sequence"]
        body["sequence"] = sequence
        event_hash = hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()
        connection.execute(
            """INSERT INTO events
               (sequence, event_id, event_type, occurred_at, task_id, run_id,
                source_kind, source_id, payload_json, previous_hash, event_hash, idempotency_key)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (sequence, event_id, event_type, occurred_at, task_id, run_id,
             source_kind, source_id, _canonical(payload), previous_hash, event_hash,
             idempotency_key),
        )
        return EventRecord(
            sequence, event_id, event_type, occurred_at, task_id, run_id,
            source_kind, source_id, payload, previous_hash, event_hash,
        )
