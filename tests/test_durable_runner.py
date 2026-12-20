import tempfile
import unittest
from pathlib import Path

from sanad.durable_runner import DurableTaskRunner
from sanad.runtime_store import RuntimeCheckpointStore
from sanad.task_runner import Execution, Plan, Task, TaskStatus, Verification


class Backend:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.execute_calls = 0
        self.verify_calls = 0

    def plan(self, task, previous_failures):
        return Plan(("inspect", "change", "test"), ("tests pass",))

    def execute(self, task, plan, attempt):
        self.execute_calls += 1
        item = self.outcomes.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def verify(self, task, plan, execution):
        self.verify_calls += 1
        return Verification(True, ("tests:passed",))

    def repair_plan(self, task, failures, attempt):
        return Plan(("repair", "retest"), ("tests pass",))


class DurableRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "runs.sqlite3"

    def tearDown(self):
        self.temp.cleanup()

    def test_start_completes_and_persists_terminal_result(self):
        backend = Backend([Execution(True, "implemented", ("diff:clean",))])
        store = RuntimeCheckpointStore(self.db)
        result = DurableTaskRunner(backend, store).start(
            "run-1", Task("implement feature", "/workspace")
        )
        self.assertEqual(result.status, TaskStatus.COMPLETED)
        self.assertEqual(store.load("run-1").status, "completed")
        self.assertEqual(backend.execute_calls, 1)

    def test_resume_verifies_saved_execution_without_reexecuting(self):
        backend = Backend([Execution(True, "implemented", ("diff:clean",))])
        store = RuntimeCheckpointStore(self.db)
        store.create(run_id="run-2", task_id="run-2", state={
            "task": {"goal": "implement", "workspace": "/workspace", "max_attempts": 3},
            "plan": {"steps": ["implement"], "acceptance_criteria": ["tests pass"]},
            "attempt": 1, "failures": [], "phase": "verification_pending",
            "execution": {"changed": True, "summary": "implemented",
                          "evidence": ["diff:clean"], "blocked_reason": None},
        })
        result = DurableTaskRunner(backend, RuntimeCheckpointStore(self.db)).resume("run-2")
        self.assertEqual(result.status, TaskStatus.COMPLETED)
        self.assertEqual(backend.execute_calls, 0)
        self.assertEqual(backend.verify_calls, 1)

    def test_interrupted_execution_is_not_replayed(self):
        backend = Backend([])
        store = RuntimeCheckpointStore(self.db)
        store.create(run_id="run-3", task_id="run-3", state={
            "task": {"goal": "deploy", "workspace": "/workspace", "max_attempts": 2},
            "plan": {"steps": ["deploy"], "acceptance_criteria": ["deployed"]},
            "attempt": 1, "failures": [], "phase": "executing",
        })
        result = DurableTaskRunner(backend, store).resume("run-3")
        self.assertEqual(result.status, TaskStatus.BLOCKED)
        self.assertIn("reconcile", result.summary)
        self.assertEqual(backend.execute_calls, 0)
        saved = store.load("run-3")
        self.assertEqual(saved.status, "blocked")
        self.assertEqual(saved.state["phase"], "reconciliation_required")

    def test_reconcile_completed_result_resumes_verification_without_replay(self):
        backend = Backend([])
        store = RuntimeCheckpointStore(self.db)
        store.create(run_id="run-5", task_id="run-5", state={
            "task": {"goal": "deploy", "workspace": "/workspace", "max_attempts": 2},
            "plan": {"steps": ["deploy"], "acceptance_criteria": ["deployed"]},
            "attempt": 1, "failures": [], "phase": "reconciliation_required",
        }, status="blocked")
        result = DurableTaskRunner(backend, store).reconcile_interrupted(
            "run-5", outcome="completed",
            execution=Execution(True, "deployment observed", ("deployment:id-123",)),
        )
        self.assertEqual(result.status, TaskStatus.COMPLETED)
        self.assertEqual(backend.execute_calls, 0)
        self.assertEqual(backend.verify_calls, 1)

    def test_reconcile_unknown_remains_persistently_blocked(self):
        backend = Backend([])
        store = RuntimeCheckpointStore(self.db)
        store.create(run_id="run-6", task_id="run-6", state={
            "task": {"goal": "deploy", "workspace": "/workspace", "max_attempts": 2},
            "plan": {"steps": ["deploy"], "acceptance_criteria": ["deployed"]},
            "attempt": 1, "failures": [], "phase": "reconciliation_required",
        }, status="blocked")
        result = DurableTaskRunner(backend, store).reconcile_interrupted(
            "run-6", outcome="unknown"
        )
        self.assertEqual(result.status, TaskStatus.BLOCKED)
        self.assertEqual(store.load("run-6").status, "blocked")
        self.assertEqual(backend.execute_calls, 0)

    def test_permission_boundary_is_persisted_as_blocked(self):
        backend = Backend([PermissionError("external write needs approval")])
        store = RuntimeCheckpointStore(self.db)
        result = DurableTaskRunner(backend, store).start(
            "run-4", Task("publish", "/workspace")
        )
        self.assertEqual(result.status, TaskStatus.BLOCKED)
        self.assertEqual(store.load("run-4").status, "blocked")


if __name__ == "__main__":
    unittest.main()
