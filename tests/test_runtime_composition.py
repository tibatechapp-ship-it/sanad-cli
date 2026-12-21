"""Fail-closed construction tests for the durable runtime composition."""
import unittest

from sanad.runtime_composition import RuntimeComposition, RuntimeCompositionError


class RuntimeCompositionTests(unittest.TestCase):
    def test_rejects_task_run_identity_mismatch_before_composition(self):
        with self.assertRaisesRegex(RuntimeCompositionError, "task_id must equal run_id"):
            RuntimeComposition.build(
                backend=object(),
                execution_backend=object(),
                store=object(),
                audited_tools=None,
                task_id="task-a",
                run_id="run-b",
            )

    def test_rejects_missing_audited_broker(self):
        with self.assertRaisesRegex(RuntimeCompositionError, "AuditedToolBroker is mandatory"):
            RuntimeComposition.build(
                backend=object(),
                execution_backend=object(),
                store=object(),
                audited_tools=None,
                task_id="same-id",
                run_id="same-id",
            )


if __name__ == "__main__":
    unittest.main()
