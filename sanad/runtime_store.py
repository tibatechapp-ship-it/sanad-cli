"""Durable, versioned runtime checkpoints for resumable SANAD runs.

This module persists orchestration state only. It does not execute tools or
restore executable objects; callers must revalidate policy before resuming.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class CheckpointError(RuntimeError):
    """Base error for durable run checkpoint operations."""


class CheckpointNotFound(CheckpointError):
    """The requested run checkpoint does not exist."""


class CheckpointConflict(CheckpointError):
    """The expected checkpoint revision is stale."""


@dataclass(frozen=True, slots=True)
class RunCheckpoint:
    run_id: str
    task_id: str
    status: str
    revision: int
    state: dict[str, Any]
    updated_at: str


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class RuntimeCheckpointStore:
    """SQLite-backed checkpoint store with atomic compare-and-swap updates."""

    def __init__(self, database: str | Path, *, busy_timeout_ms: int = 5000) -> None:
        if type(busy_timeout_ms) is not int or busy_timeout_ms < 1:
            raise ValueError("busy_timeout_ms must be a positive integer")
        raw = str(database)
        if raw == ":memory:":
            raise ValueError("file-backed storage is required for restart recovery")
        path = Path(raw).expanduser().resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.database = str(path)
        self.busy_timeout_ms = busy_timeout_ms
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("""
                CREATE TABLE IF NOT EXISTS runtime_checkpoints (
                    run_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    revision INTEGER NOT NULL CHECK(revision >= 1),
                    state_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS idx_runtime_task ON runtime_checkpoints(task_id)")
            db.execute("""
                CREATE TABLE IF NOT EXISTS runtime_tool_gates (
                    run_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL CHECK(status IN ('open', 'closed')),
                    updated_at TEXT NOT NULL
                )
            """)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.database, timeout=self.busy_timeout_ms / 1000,
                             isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
        db.execute("PRAGMA synchronous=FULL")
        return db

    @staticmethod
    def _record(row: sqlite3.Row) -> RunCheckpoint:
        return RunCheckpoint(row["run_id"], row["task_id"], row["status"],
                             row["revision"], json.loads(row["state_json"]), row["updated_at"])

    def create(self, *, run_id: str, task_id: str, state: dict[str, Any],
               status: str = "running") -> RunCheckpoint:
        if not run_id.strip() or len(run_id) > 128 or not task_id.strip() or len(task_id) > 128:
            raise ValueError("run_id and task_id must contain 1..128 characters")
        if not isinstance(state, dict):
            raise TypeError("state must be a JSON object")
        encoded = _json(state)
        now = _now()
        try:
            with self._connect() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    "INSERT INTO runtime_checkpoints VALUES (?, ?, ?, 1, ?, ?)",
                    (run_id, task_id, status, encoded, now),
                )
                db.commit()
        except sqlite3.IntegrityError as exc:
            raise CheckpointConflict(f"run already exists: {run_id}") from exc
        return RunCheckpoint(run_id, task_id, status, 1, json.loads(encoded), now)

    def load(self, run_id: str) -> RunCheckpoint:
        with self._connect() as db:
            row = db.execute("SELECT * FROM runtime_checkpoints WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            raise CheckpointNotFound(run_id)
        return self._record(row)

    def save(self, run_id: str, *, expected_revision: int, state: dict[str, Any],
             status: str | None = None) -> RunCheckpoint:
        if type(expected_revision) is not int or expected_revision < 1:
            raise ValueError("expected_revision must be a positive integer")
        if not isinstance(state, dict):
            raise TypeError("state must be a JSON object")
        encoded, now = _json(state), _now()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(
                "SELECT * FROM runtime_checkpoints WHERE run_id=?", (run_id,)
            ).fetchone()
            if current is None:
                db.rollback()
                raise CheckpointNotFound(run_id)
            if current["revision"] != expected_revision:
                db.rollback()
                raise CheckpointConflict(
                    f"run {run_id} revision is {current['revision']}; expected {expected_revision}"
                )
            next_status = status if status is not None else current["status"]
            db.execute(
                """UPDATE runtime_checkpoints
                   SET state_json=?, status=?, revision=revision+1, updated_at=?
                   WHERE run_id=? AND revision=?""",
                (encoded, next_status, now, run_id, expected_revision),
            )
            db.commit()
        return RunCheckpoint(run_id, current["task_id"], next_status,
                             expected_revision + 1, json.loads(encoded), now)

    def list_for_task(self, task_id: str) -> tuple[RunCheckpoint, ...]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM runtime_checkpoints WHERE task_id=? ORDER BY updated_at, run_id",
                (task_id,),
            ).fetchall()
        return tuple(self._record(row) for row in rows)
