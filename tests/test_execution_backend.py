import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sanad.audited_tools import AuditedToolBroker
from sanad.command_execution import CommandOutcome
from sanad.execution_backend import ExecutionBackend
from sanad.runtime_store import RuntimeCheckpointStore
from sanad.storage import TaskRegistry
from sanad.tool_broker import ToolBroker, ToolDenied, ToolPolicy
from sanad.workspace import WorkspaceManager


class ExecutionBackendTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.db = root / "sanad.sqlite3"
        self.workspace = root / "workspace"
        self.workspace.mkdir()
        self.registry = TaskRegistry(self.db)
        task = self.registry.create_task(
            task_id="task-exec", goal="inspect repo",
            acceptance_criteria=["command output is audited"],
        )
        task = self.registry.transition_task("task-exec", "ready", expected_version=task.version)
        self.registry.transition_task("task-exec", "running", expected_version=task.version)
        self.runtime = RuntimeCheckpointStore(self.db)
        self.runtime.create(
            run_id="run-exec", task_id="task-exec", state={"phase": "running"},
        )
        self.policy = ToolPolicy(allowed_commands=("git.status",))
        self.audited = AuditedToolBroker(
            ToolBroker(WorkspaceManager(self.workspace)), self.registry, self.runtime,
            lambda task: self.policy,
        )
        self.backend = ExecutionBackend(
            self.audited, task_id="task-exec", run_id="run-exec",
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_command_runs_only_through_audited_tool_broker(self):
        outcome = CommandOutcome(
            "git.status", ("git", "status", "--short"), str(self.workspace),
            0, "## main\\n", False, False, 4,
        )
        with patch("sanad.tool_broker.RestrictedCommandRunner.run", return_value=outcome):
            result = self.backend.run("git.status", tool_call_id="command-1")
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.stdout, "## main\\n")
        events = self.registry.events.list_events(task_id="task-exec")
        tool_events = [event.event_type for event in events if event.source_kind == "tool"]
        self.assertEqual(
            tool_events,
            ["tool.invocation.accepted", "tool.invocation.started",
             "tool.invocation.completed"],
        )

    def test_ungranted_command_is_denied_and_audited(self):
        with self.assertRaises(ToolDenied):
            self.backend.run("tests.unittest", tool_call_id="command-2")
        events = [
            event for event in self.registry.events.list_events(task_id="task-exec")
            if event.source_id == "command-2"
        ]
        self.assertEqual(events[-1].event_type, "tool.invocation.denied")


if __name__ == "__main__":
    unittest.main()
