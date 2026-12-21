import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from sanad.audited_tools import (
    AuditedToolBroker, ToolInvocationBindingError, ToolInvocationConflict,
)
from sanad.runtime_store import RuntimeCheckpointStore
from sanad.storage import TaskRegistry
from sanad.tool_broker import ToolBroker, ToolPolicy
from sanad.workspace import WorkspaceManager


class AuditedToolBrokerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.db = root / "sanad.sqlite3"
        self.workspace = root / "workspace"
        self.workspace.mkdir()
        (self.workspace / "input.txt").write_text("safe input", encoding="utf-8")
        self.registry = TaskRegistry(self.db)
        task = self.registry.create_task(
            task_id="task-1", goal="inspect workspace",
            acceptance_criteria=["tool evidence is recorded"],
        )
        task = self.registry.transition_task("task-1", "ready", expected_version=task.version)
        self.registry.transition_task("task-1", "running", expected_version=task.version)
        self.runtime = RuntimeCheckpointStore(self.db)
        self.runtime.create(run_id="run-1", task_id="task-1", state={"phase": "running"})
        base = ToolBroker(WorkspaceManager(self.workspace))
        self.broker = AuditedToolBroker(
            base, self.registry, self.runtime, lambda task: ToolPolicy()
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_records_bound_call_before_and_after_execution(self):
        outcome = self.broker.invoke(
            task_id="task-1", run_id="run-1", tool_call_id="call-1",
            name="workspace.read", arguments={"path": "input.txt"},
        )
        self.assertEqual(outcome.result.data["content"], "safe input")
        events = self.registry.events.list_events(task_id="task-1")
        tool_events = [e for e in events if e.source_kind == "tool"]
        self.assertEqual(
            [e.event_type for e in tool_events],
            ["tool.invocation.accepted", "tool.invocation.started",
             "tool.invocation.completed"],
        )
        self.assertTrue(all(e.run_id == "run-1" for e in tool_events))
        self.assertTrue(self.registry.events.verify_chain())

    def test_duplicate_call_id_is_never_replayed(self):
        args = dict(task_id="task-1", run_id="run-1", tool_call_id="call-2",
                    name="workspace.read", arguments={"path": "input.txt"})
        self.broker.invoke(**args)
        with self.assertRaises(ToolInvocationConflict):
            self.broker.invoke(**args)

    def test_run_must_match_task(self):
        self.runtime.create(run_id="run-other", task_id="different-task", state={})
        with self.assertRaises(ToolInvocationBindingError):
            self.broker.invoke(
                task_id="task-1", run_id="run-other", tool_call_id="call-3",
                name="workspace.read", arguments={"path": "input.txt"},
            )

    def test_task_policy_denial_is_recorded(self):
        denied = AuditedToolBroker(
            ToolBroker(WorkspaceManager(self.workspace)), self.registry, self.runtime,
            lambda task: ToolPolicy(allow_read=False),
        )
        with self.assertRaises(PermissionError):
            denied.invoke(
                task_id="task-1", run_id="run-1", tool_call_id="call-4",
                name="workspace.read", arguments={"path": "input.txt"},
            )
        events = [e for e in self.registry.events.list_events(task_id="task-1")
                  if e.source_id == "call-4"]
        self.assertEqual(events[-1].event_type, "tool.invocation.denied")
        self.assertEqual(events[-1].payload["error_type"], "ToolDenied")

    def test_interrupted_call_id_is_not_replayed(self):
        with patch("sanad.audited_tools.ToolBroker.invoke", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.broker.invoke(
                    task_id="task-1", run_id="run-1", tool_call_id="call-interrupted",
                    name="workspace.read", arguments={"path": "input.txt"},
                )
        events = [e for e in self.registry.events.list_events(task_id="task-1")
                  if e.source_id == "call-interrupted"]
        self.assertEqual(
            [e.event_type for e in events],
            ["tool.invocation.accepted", "tool.invocation.started"],
        )
        with self.assertRaises(ToolInvocationConflict):
            self.broker.invoke(
                task_id="task-1", run_id="run-1", tool_call_id="call-interrupted",
                name="workspace.read", arguments={"path": "input.txt"},
            )

    def test_unexpected_tool_exception_remains_pending_for_reconciliation(self):
        with patch("sanad.audited_tools.ToolBroker.invoke", side_effect=RuntimeError("uncertain side effect")):
            with self.assertRaises(RuntimeError):
                self.broker.invoke(
                    task_id="task-1", run_id="run-1", tool_call_id="call-uncertain",
                    name="workspace.read", arguments={"path": "input.txt"},
                )
        pending = self.broker.list_pending(task_id="task-1")
        self.assertEqual([item.tool_call_id for item in pending], ["call-uncertain"])

    def test_atomic_finalization_closes_gate_against_later_calls(self):
        self.broker.invoke(
            task_id="task-1", run_id="run-1", tool_call_id="call-finalize",
            name="workspace.read", arguments={"path": "input.txt"},
        )
        checkpoint = self.runtime.load("run-1")
        self.assertTrue(self.broker.finalize_run_if_no_pending(
            run_id="run-1", expected_revision=checkpoint.revision,
            state={"phase": "terminal"},
        ))
        completed_checkpoint = self.runtime.load("run-1")
        self.assertEqual(completed_checkpoint.status, "completed")
        # Simulate a stale orchestration attempt: the persistent gate must still
        # reject dispatch even if a caller incorrectly reopens the checkpoint.
        self.runtime.save(
            "run-1", expected_revision=completed_checkpoint.revision,
            state={"phase": "running"}, status="running",
        )
        with self.assertRaises(ToolInvocationBindingError):
            self.broker.invoke(
                task_id="task-1", run_id="run-1", tool_call_id="call-after-close",
                name="workspace.read", arguments={"path": "input.txt"},
            )

    def test_pending_invocation_prevents_atomic_finalization(self):
        with patch("sanad.audited_tools.ToolBroker.invoke", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.broker.invoke(
                    task_id="task-1", run_id="run-1", tool_call_id="call-pending",
                    name="workspace.read", arguments={"path": "input.txt"},
                )
        checkpoint = self.runtime.load("run-1")
        self.assertFalse(self.broker.finalize_run_if_no_pending(
            run_id="run-1", expected_revision=checkpoint.revision,
            state={"phase": "terminal"},
        ))
        self.assertEqual(self.runtime.load("run-1").status, "running")

    def test_registry_and_runtime_must_share_database(self):
        other = RuntimeCheckpointStore(Path(self.temp.name) / "other.sqlite3")
        with self.assertRaisesRegex(ValueError, "share one SQLite database"):
            AuditedToolBroker(
                ToolBroker(WorkspaceManager(self.workspace)), self.registry, other,
                lambda task: ToolPolicy(),
            )

    def test_raw_arguments_and_result_content_are_not_persisted(self):
        secret = "never-store-this-content"
        self.broker.invoke(
            task_id="task-1", run_id="run-1", tool_call_id="call-5",
            name="workspace.read", arguments={"path": "input.txt"},
        )
        serialized = repr(self.registry.events.list_events(task_id="task-1"))
        self.assertNotIn(secret, serialized)
        self.assertNotIn("safe input", serialized)


if __name__ == "__main__":
    unittest.main()
