from __future__ import annotations

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ContractSchemaTests(unittest.TestCase):
    def load_schema(self, name: str) -> dict:
        return json.loads((ROOT / "specs" / name).read_text(encoding="utf-8"))

    def test_task_schema_declares_required_identity_and_acceptance(self) -> None:
        schema = self.load_schema("task.schema.json")
        self.assertEqual(schema["properties"]["schema_version"]["const"], "1.0")
        self.assertIn("task_id", schema["required"])
        self.assertIn("acceptance_criteria", schema["required"])
        self.assertEqual(schema["additionalProperties"], False)

    def test_task_statuses_are_explicit(self) -> None:
        schema = self.load_schema("task.schema.json")
        self.assertEqual(
            schema["properties"]["status"]["enum"],
            ["pending", "ready", "running", "blocked", "succeeded", "failed", "cancelled", "needs_approval"],
        )

    def test_event_schema_has_audit_correlation_fields(self) -> None:
        schema = self.load_schema("event.schema.json")
        for field in ("event_id", "occurred_at", "task_id", "run_id", "source"):
            self.assertIn(field, schema["required"])
        self.assertEqual(schema["additionalProperties"], False)

    def test_event_source_is_constrained(self) -> None:
        schema = self.load_schema("event.schema.json")
        source = schema["properties"]["source"]
        self.assertEqual(source["additionalProperties"], False)
        self.assertEqual(source["required"], ["kind", "id"])


if __name__ == "__main__":
    unittest.main()
