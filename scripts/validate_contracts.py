#!/usr/bin/env python3
"""Validate SANAD JSON contract files using only the Python standard library.

This checks JSON syntax and a small set of repository invariants. Full JSON Schema
validation is intentionally delegated to a schema-aware validator in a later toolchain.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = (ROOT / "specs" / "task.schema.json", ROOT / "specs" / "event.schema.json")


def main() -> int:
    errors: list[str] = []
    for path in SCHEMAS:
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"{path.relative_to(ROOT)}: {exc}")
            continue
        if document.get("$schema") != "https://json-schema.org/draft/2020-12/schema":
            errors.append(f"{path.relative_to(ROOT)}: unexpected JSON Schema dialect")
        if document.get("type") != "object":
            errors.append(f"{path.relative_to(ROOT)}: root schema must be an object")
        if not isinstance(document.get("required"), list):
            errors.append(f"{path.relative_to(ROOT)}: required must be an array")
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    print(f"Validated {len(SCHEMAS)} JSON contract documents (syntax and repository invariants).")
    print("Note: this is not full JSON Schema instance validation.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
