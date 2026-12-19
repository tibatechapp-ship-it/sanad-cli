import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from sanad.dag import DependencyGraphError
from sanad.storage import (
    DependencyNotReady,
    EventStore,
    IdempotencyConflict,
    RegistryError,
    TaskNotFound,
    TaskRegistry,
    VersionConflict,
)
from sanad.state_machine import TaskStatus


class SQLiteRegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "sanad.db"
        self.registry = TaskRegistry(self.db)

    def tearDown(self):
        self.temp.cleanup()

    def create(self, task_id="task-a", depends_on=()):
        return self.registry.create_task(
            task_id=task_id, goal="Do bounded work",
            acceptance_criteria=["A verifiable result exists"],
            depends_on=depends_on,
        )

    def test_create_persists_and_reopens(self):
        task = self.create()
        reopened = TaskRegistry(self.db).get_task("task-a")
        self.assertEqual(task, reopened)
        self.assertEqual(reopened.status, TaskStatus.PENDING)
        self.assertEqual(reopened.version, 1)

    def test_duplicate_task_rejected(self):
        self.create()
        with self.assertRaises(RegistryError):
            self.create()

    def test_missing_dependency_rejected(self):
        with self.assertRaises(DependencyGraphError):
            self.create(depends_on=("missing",))

    def test_duplicate_dependency_rejected(self):
        self.create("parent")
        with self.assertRaises(DependencyGraphError):
            self.create("child", ("parent", "parent"))

    def test_dependencies_must_succeed_before_ready(self):
        self.create("parent")
        self.create("child", ("parent",))
        with self.assertRaises(DependencyNotReady):
            self.registry.transition_task("child", "ready", expected_version=1)
        self.registry.transition_task("parent", "ready", expected_version=1)
        self.registry.transition_task("parent", "running", expected_version=2)
        self.registry.transition_task("parent", "succeeded", expected_version=3)
        child = self.registry.transition_task("child", "ready", expected_version=1)
        self.assertEqual(child.status, TaskStatus.READY)

    def test_optimistic_version_conflict(self):
        self.create()
        self.registry.transition_task("task-a", "ready", expected_version=1)
        with self.assertRaises(VersionConflict):
            self.registry.transition_task("task-a", "running", expected_version=1)

    def test_idempotent_replay_and_key_payload_conflict(self):
        first = self.registry.create_task(
            task_id="idem", goal="Work", acceptance_criteria=["Done"],
            idempotency_key="create-1",
        )
        replay = self.registry.create_task(
            task_id="idem", goal="Work", acceptance_criteria=["Done"],
            idempotency_key="create-1",
        )
        self.assertEqual(first, replay)
        with self.assertRaises(IdempotencyConflict):
            self.registry.create_task(
                task_id="other", goal="Different", acceptance_criteria=["Done"],
                idempotency_key="create-1",
            )

    def test_transition_idempotency_replay(self):
        self.create()
        first = self.registry.transition_task(
            "task-a", "ready", expected_version=1, idempotency_key="ready-1"
        )
        replay = self.registry.transition_task(
            "task-a", "ready", expected_version=1, idempotency_key="ready-1"
        )
        self.assertEqual(first, replay)
        self.assertEqual(len(self.registry.events.list_events()), 2)

    def test_event_chain_survives_reopen_and_verifies(self):
        self.create()
        self.registry.transition_task("task-a", "ready", expected_version=1)
        events = EventStore(self.db)
        self.assertEqual([event.sequence for event in events.list_events()], [1, 2])
        self.assertTrue(events.verify_chain())

    def test_event_hash_tampering_is_detected(self):
        self.create()
        connection = sqlite3.connect(self.db)
        try:
            connection.execute("UPDATE events SET payload_json = '{}' WHERE sequence = 1")
            connection.commit()
        finally:
            connection.close()
        self.assertFalse(self.registry.events.verify_chain())

    def test_event_filter_and_limit(self):
        self.create("a")
        self.create("b")
        self.assertEqual(len(self.registry.events.list_events(task_id="a")), 1)
        with self.assertRaises(ValueError):
            self.registry.events.list_events(limit=0)

    def test_concurrent_transition_only_one_wins(self):
        self.create()
        barrier = threading.Barrier(2)
        outcomes = []
        outcome_lock = threading.Lock()

        def worker():
            barrier.wait()
            try:
                outcome = self.registry.transition_task(
                    "task-a", "ready", expected_version=1
                ).status
            except VersionConflict:
                outcome = "conflict"
            with outcome_lock:
                outcomes.append(outcome)

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(outcomes.count(TaskStatus.READY), 1)
        self.assertEqual(outcomes.count("conflict"), 1)
        self.assertEqual(len(self.registry.events.list_events()), 2)

    def test_event_append_failure_rolls_back_task_creation(self):
        with patch.object(TaskRegistry, "_append_event", side_effect=RuntimeError("disk fault")):
            with self.assertRaises(RuntimeError):
                self.create()
        with self.assertRaises(TaskNotFound):
            self.registry.get_task("task-a")
        self.assertEqual(self.registry.events.list_events(), ())

    def test_unknown_task(self):
        with self.assertRaises(TaskNotFound):
            self.registry.get_task("missing")

    def test_memory_database_is_rejected_explicitly(self):
        with self.assertRaises(ValueError):
            TaskRegistry(":memory:")

    def test_tilde_database_path_is_expanded_before_connect(self):
        home = Path(self.temp.name) / "home"
        home.mkdir()
        with patch.dict(os.environ, {"HOME": str(home)}):
            registry = TaskRegistry("~/state/sanad.db")
            registry.create_task(
                task_id="tilde-path", goal="Persist under expanded home",
                acceptance_criteria=["Database file exists"],
            )
        expected = home / "state" / "sanad.db"
        self.assertTrue(expected.is_file())
        self.assertEqual(registry.get_task("tilde-path").task_id, "tilde-path")


if __name__ == "__main__":
    unittest.main()
