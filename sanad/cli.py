"""Read-only SANAD terminal interface foundation.

No shell, network, file writes, model calls, or agent execution are performed.
"""
from __future__ import annotations

import argparse
import json
import platform
import shutil
import sys
from pathlib import Path


def inspect_workspace(root: Path) -> dict[str, object]:
    root = root.expanduser().resolve()
    if not root.exists():
        raise FileNotFoundError(f"workspace does not exist: {root}")
    if not root.is_dir():
        raise NotADirectoryError(f"workspace is not a directory: {root}")
    entries = sorted(root.iterdir(), key=lambda item: item.name.casefold())
    names = [entry.name for entry in entries[:200]]
    markers = {
        "python": any((root / name).exists() for name in ("pyproject.toml", "setup.py", "requirements.txt")),
        "node": any((root / name).exists() for name in ("package.json", "pnpm-lock.yaml", "yarn.lock")),
        "rust": (root / "Cargo.toml").is_file(),
        "go": (root / "go.mod").is_file(),
        "git": (root / ".git").exists(),
    }
    return {
        "workspace": str(root),
        "entry_count": len(entries),
        "entries_truncated": len(entries) > 200,
        "entries": names,
        "project_markers": markers,
        "mode": "read-only",
    }


def doctor_report() -> dict[str, object]:
    return {
        "sanad_cli": "foundation",
        "python": platform.python_version(),
        "platform": platform.platform(),
        "git_available": shutil.which("git") is not None,
        "sqlite_version": __import__("sqlite3").sqlite_version,
        "execution_enabled": False,
        "network_enabled": False,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sanad", description="SANAD read-only terminal engineering agent foundation")
    parser.add_argument("--json", action="store_true", dest="as_json", help="emit machine-readable JSON")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="inspect local runtime prerequisites without modifying the system")
    inspect_parser = sub.add_parser("inspect", help="inspect a workspace without modifying files")
    inspect_parser.add_argument("path", nargs="?", default=".", help="workspace path (default: current directory)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = doctor_report() if args.command == "doctor" else inspect_workspace(Path(args.path))
    except (OSError, ValueError) as exc:
        print(f"sanad: error: {exc}", file=sys.stderr)
        return 2
    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
    else:
        for key, value in result.items():
            print(f"{key}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
