import unittest

from sanad.scheduler import (
    ScheduledTask,
    dispatchable_task_ids,
    tasks_ready_to_transition,
)
from sanad.state_machine import TaskStatus


class SchedulerDecisionTests(unittest.TestCase):
    def test_pending_tasks_ready_only_after_dependencies_succeed(self):
        tasks = [
            ScheduledTask("a", TaskStatus.SUCCEEDED),
            ScheduledTask("b", TaskStatus.PENDING, ("a",)),
            ScheduledTask("c", TaskStatus.PENDING, ("d",)),
            ScheduledTask("d", TaskStatus.RUNNING),
        ]
        self.assertEqual(tasks_ready_to_transition(tasks), ("b",))

    def test_dispatch_is_sorted_and_respects_capacity(self):
        tasks = [
            ScheduledTask("z", TaskStatus.READY),
            ScheduledTask("a", TaskStatus.READY),
            ScheduledTask("blocked", TaskStatus.BLOCKED),
            ScheduledTask("child", TaskStatus.READY, ("parent",)),
            ScheduledTask("parent", TaskStatus.RUNNING),
        ]
        self.assertEqual(
            dispatchable_task_ids(tasks, max_concurrency=2),
            ("a", "z"),
        )
        self.assertEqual(
            dispatchable_task_ids(tasks, max_concurrency=3, active_runs=2),
            ("a",),
        )

    def test_no_capacity_returns_empty(self):
        self.assertEqual(
            dispatchable_task_ids(
                [ScheduledTask("a", TaskStatus.READY)],
                max_concurrency=2,
                active_runs=2,
            ),
            (),
        )

    def test_invalid_limits_rejected(self):
        invalid = (
            {"max_concurrency": 0},
            {"max_concurrency": 2, "active_runs": -1},
            {"max_concurrency": 1.5},
            {"max_concurrency": 2, "active_runs": 0.5},
            {"max_concurrency": True},
        )
        for kwargs in invalid:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                dispatchable_task_ids([], **kwargs)

    def test_string_status_is_normalized_and_unknown_status_rejected(self):
        task = ScheduledTask("a", "ready")
        self.assertIs(task.status, TaskStatus.READY)
        with self.assertRaises(ValueError):
            ScheduledTask("b", "not-a-status")


if __name__ == "__main__":
    unittest.main()
