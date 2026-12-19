#!/usr/bin/env python3
"""Validate all SANAD JSON schemas and their checked-in example instances."""
from __future__ import annotations

import json
import sys
from pathlib import Path

try:
    from jsonschema import Draft202012Validator, FormatChecker
except ImportError:
    print("ERROR: install test dependencies with: python -m pip install 'jsonschema>=4.23,<5'")
    raise SystemExit(2)

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT / "specs"
EXAMPLE_DIR = ROOT / "examples"


def load_json(path: Path):
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def main() -> int:
    errors: list[str] = []
    schemas = {}
    for path in sorted(SCHEMA_DIR.glob("*.schema.json")):
        try:
            schema = load_json(path)
            Draft202012Validator.check_schema(schema)
            schemas[path.stem.removesuffix(".schema")] = schema
        except Exception as exc:
            errors.append(f"{path.relative_to(ROOT)}: invalid schema: {exc}")

    for path in sorted(EXAMPLE_DIR.glob("*.json")):
        key = path.name.split(".", 1)[0]
        schema = schemas.get(key)
        if schema is None:
            errors.append(f"{path.relative_to(ROOT)}: no matching schema '{key}'")
            continue
        try:
            instance = load_json(path)
            validator = Draft202012Validator(schema, format_checker=FormatChecker())
            for issue in validator.iter_errors(instance):
                location = "/".join(str(part) for part in issue.absolute_path)
                errors.append(f"{path.relative_to(ROOT)}:{location}: {issue.message}")
        except Exception as exc:
            errors.append(f"{path.relative_to(ROOT)}: {exc}")

    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1

    print(f"Validated {len(schemas)} JSON Schemas and {len(list(EXAMPLE_DIR.glob('*.json')))} example instances.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
