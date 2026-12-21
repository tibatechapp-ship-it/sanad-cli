import unittest

from sanad.state_machine import InvalidTransition, TaskStatus, transition


class TaskStateMachineTests(unittest.TestCase):
    def test_valid_happy_path(self):
        self.assertEqual(transition("pending", "ready"), TaskStatus.READY)
        self.assertEqual(transition("ready", "running"), TaskStatus.RUNNING)
        self.assertEqual(transition("running", "succeeded"), TaskStatus.SUCCEEDED)

    def test_running_cannot_skip_ready(self):
        with self.assertRaises(InvalidTransition):
            transition("pending", "running")

    def test_terminal_states_cannot_transition(self):
        for terminal in ("succeeded", "failed", "cancelled"):
            with self.subTest(status=terminal), self.assertRaises(InvalidTransition):
                transition(terminal, "ready")

    def test_approval_gate(self):
        self.assertEqual(
            transition(TaskStatus.NEEDS_APPROVAL, TaskStatus.READY),
            TaskStatus.READY,
        )
        with self.assertRaises(InvalidTransition):
            transition(TaskStatus.PENDING, TaskStatus.RUNNING)

    def test_unknown_state_rejected(self):
        with self.assertRaises(InvalidTransition):
            transition("unknown", "ready")


if __name__ == "__main__":
    unittest.main()
