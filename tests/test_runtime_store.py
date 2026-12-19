import tempfile
import unittest
from pathlib import Path

from sanad.runtime_store import (
    CheckpointConflict, CheckpointNotFound, RuntimeCheckpointStore,
)


class RuntimeCheckpointStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "runtime.sqlite3"
        self.store = RuntimeCheckpointStore(self.db)

    def tearDown(self):
        self.temp.cleanup()

    def test_checkpoint_survives_store_recreation(self):
        self.store.create(run_id="run-1", task_id="task-1",
                          state={"step": 2, "plan": ["inspect", "test"]})
        reopened = RuntimeCheckpointStore(self.db)
        saved = reopened.load("run-1")
        self.assertEqual(saved.revision, 1)
        self.assertEqual(saved.state["step"], 2)
        self.assertEqual(saved.state["plan"], ["inspect", "test"])

    def test_save_uses_compare_and_swap_revision(self):
        self.store.create(run_id="run-1", task_id="task-1", state={"step": 1})
        updated = self.store.save("run-1", expected_revision=1,
                                  state={"step": 2}, status="verifying")
        self.assertEqual(updated.revision, 2)
        self.assertEqual(updated.status, "verifying")
        with self.assertRaises(CheckpointConflict):
            self.store.save("run-1", expected_revision=1, state={"step": 3})

    def test_missing_run_is_explicit(self):
        with self.assertRaises(CheckpointNotFound):
            self.store.load("missing")

    def test_duplicate_run_id_is_rejected(self):
        self.store.create(run_id="run-1", task_id="task-1", state={})
        with self.assertRaises(CheckpointConflict):
            self.store.create(run_id="run-1", task_id="task-1", state={})

    def test_lists_runs_for_task(self):
        self.store.create(run_id="run-1", task_id="task-1", state={})
        self.store.create(run_id="run-2", task_id="task-1", state={"attempt": 2})
        self.store.create(run_id="run-3", task_id="task-2", state={})
        self.assertEqual([x.run_id for x in self.store.list_for_task("task-1")],
                         ["run-1", "run-2"])

    def test_rejects_in_memory_database(self):
        with self.assertRaises(ValueError):
            RuntimeCheckpointStore(":memory:")


if __name__ == "__main__":
    unittest.main()
