import tempfile
import unittest
from pathlib import Path

from sanad.runtime import RuntimeComposition
from sanad.task_runner import Execution, Plan, Task, Verification
from sanad.tool_broker import ToolPolicy


class Backend:
    def plan(self, task, previous_failures):
        return Plan(("inspect",), ("verified",))

    def execute(self, task, plan, attempt):
        return Execution(False, "inspected", ("inspection:evidence",))

    def verify(self, task, plan, execution):
        return Verification(True, ("verification:passed",))

    def repair_plan(self, task, failures, attempt):
        return Plan(("retry",), ("verified",))


class RuntimeCompositionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.db = root / "runtime.sqlite3"
        self.workspace = root / "workspace"
        self.workspace.mkdir()
        self.runtime = RuntimeComposition(
            self.db, self.workspace, policy_for_task=lambda task: ToolPolicy(),
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_composition_uses_one_database_and_injects_audited_tools(self):
        self.assertEqual(self.runtime.registry._store.database,
                         self.runtime.checkpoints.database)
        runner = self.runtime.task_runner(Backend())
        self.assertIs(runner.audited_tools, self.runtime.audited_tools)
        self.assertIs(runner.store, self.runtime.checkpoints)

    def test_execution_backend_requires_matching_persisted_task_run_binding(self):
        task = self.runtime.registry.create_task(
            task_id="task-15", goal="inspect workspace",
            acceptance_criteria=("inspection evidence exists",),
        )
        task = self.runtime.registry.transition_task(
            task.task_id, "ready", expected_version=task.version,
        )
        task = self.runtime.registry.transition_task(
            task.task_id, "running", expected_version=task.version,
        )
        self.runtime.checkpoints.create(
            run_id="run-15", task_id=task.task_id, state={"phase": "executing"},
        )
        backend = self.runtime.execution_backend(task_id="task-15", run_id="run-15")
        self.assertEqual(backend.task_id, "task-15")
        self.assertEqual(backend.run_id, "run-15")
        with self.assertRaises(ValueError):
            self.runtime.execution_backend(task_id="other-task", run_id="run-15")

    def test_runner_from_composition_injects_audit_gate(self):
        runner = self.runtime.task_runner(Backend())
        self.assertIs(runner.audited_tools, self.runtime.audited_tools)


if __name__ == "__main__":
    unittest.main()
