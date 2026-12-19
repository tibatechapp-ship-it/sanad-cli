import unittest

from sanad.task_runner import (
    AutonomousTaskRunner, Execution, Plan, Task, TaskStatus, Verification,
)


class FakeBackend:
    def __init__(self, verify_results):
        self.verify_results = list(verify_results)
        self.executions = 0
        self.repairs = 0

    def plan(self, task, previous_failures):
        return Plan(("inspect", "implement", "test"), ("tests pass", "diff reviewed"))

    def execute(self, task, plan, attempt):
        self.executions += 1
        return Execution(True, f"attempt {attempt}", ("commit:abc123",))

    def verify(self, task, plan, execution):
        return self.verify_results.pop(0)

    def repair_plan(self, task, failures, attempt):
        self.repairs += 1
        return Plan(("repair", "retest"), ("tests pass",))


class AutonomousTaskRunnerTests(unittest.TestCase):
    def test_runs_repair_loop_until_verified_completion(self):
        backend = FakeBackend([
            Verification(False, ("pytest:failed",), ("one test failed",)),
            Verification(True, ("pytest:passed", "diff:clean")),
        ])
        runner = AutonomousTaskRunner(backend)
        result = runner.run(Task("fix failing tests", "/repo", max_attempts=3))
        self.assertEqual(result.status, TaskStatus.COMPLETED)
        self.assertEqual(result.attempts, 2)
        self.assertEqual(backend.repairs, 1)
        self.assertIn("pytest:passed", result.evidence)

    def test_never_accepts_success_without_verifier_evidence(self):
        backend = FakeBackend([Verification(True, ())])
        result = AutonomousTaskRunner(backend).run(Task("do work", "/repo"))
        self.assertEqual(result.status, TaskStatus.FAILED)
        self.assertIn("without evidence", result.summary)

    def test_stops_only_when_policy_reports_permission_boundary(self):
        class BlockedBackend(FakeBackend):
            def execute(self, task, plan, attempt):
                raise PermissionError("network publishing requires approval")
        result = AutonomousTaskRunner(BlockedBackend([])).run(Task("publish release", "/repo"))
        self.assertEqual(result.status, TaskStatus.BLOCKED)
        self.assertIn("requires approval", result.summary)

    def test_rejects_unbounded_attempt_count(self):
        with self.assertRaises(ValueError):
            Task("fix", "/repo", max_attempts=1000)

    def test_emits_lifecycle_events(self):
        backend = FakeBackend([Verification(True, ("tests:passed",))])
        runner = AutonomousTaskRunner(backend)
        runner.run(Task("inspect project", "/repo"))
        names = [event["event"] for event in runner.events]
        self.assertEqual(names[0], "task_started")
        self.assertEqual(names[-1], "task_completed")


if __name__ == "__main__":
    unittest.main()
