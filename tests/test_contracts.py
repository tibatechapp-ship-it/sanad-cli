from __future__ import annotations

import json
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parents[1]
SPECS = ROOT / "specs"
EXAMPLES = ROOT / "examples"


class ContractSchemaTests(unittest.TestCase):
    def test_all_schemas_are_valid_draft_2020_12(self) -> None:
        paths = sorted(SPECS.glob("*.schema.json"))
        self.assertGreaterEqual(len(paths), 8)
        for path in paths:
            with self.subTest(schema=path.name):
                Draft202012Validator.check_schema(json.loads(path.read_text(encoding="utf-8")))

    def test_checked_in_examples_validate(self) -> None:
        for example in sorted(EXAMPLES.glob("*.json")):
            key = example.name.split(".", 1)[0]
            schema_path = SPECS / f"{key}.schema.json"
            with self.subTest(example=example.name):
                schema = json.loads(schema_path.read_text(encoding="utf-8"))
                instance = json.loads(example.read_text(encoding="utf-8"))
                Draft202012Validator(schema, format_checker=FormatChecker()).validate(instance)

    def test_task_rejects_unknown_fields(self) -> None:
        schema = json.loads((SPECS / "task.schema.json").read_text(encoding="utf-8"))
        instance = json.loads((EXAMPLES / "task.valid.json").read_text(encoding="utf-8"))
        instance["unexpected"] = True
        self.assertFalse(Draft202012Validator(schema).is_valid(instance))

    def test_policy_is_deny_by_default(self) -> None:
        schema = json.loads((SPECS / "policy.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["properties"]["default_effect"]["const"], "deny")


if __name__ == "__main__":
    unittest.main()
