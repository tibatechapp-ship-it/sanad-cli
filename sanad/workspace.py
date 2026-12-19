"""Read-only workspace boundary checks for SANAD.

This module prevents ordinary path traversal and resolved symlink escapes.
It is not an OS sandbox and does not eliminate filesystem TOCTOU races.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


class WorkspaceError(ValueError):
    """A workspace path violates the configured workspace boundary."""


@dataclass(frozen=True, slots=True)
class WorkspaceManager:
    """Resolve and enumerate paths beneath one fixed workspace root."""

    root: Path

    def __post_init__(self) -> None:
        resolved = Path(self.root).expanduser().resolve(strict=True)
        if not resolved.is_dir():
            raise WorkspaceError(f"workspace root is not a directory: {resolved}")
        object.__setattr__(self, "root", resolved)

    def resolve(self, path: str | Path = ".") -> Path:
        """Resolve a path and reject traversal or symlink targets outside root."""
        candidate = Path(path).expanduser()
        if not candidate.is_absolute():
            candidate = self.root / candidate
        try:
            resolved = candidate.resolve(strict=False)
            resolved.relative_to(self.root)
        except (OSError, RuntimeError, ValueError) as exc:
            raise WorkspaceError("path escapes the workspace or cannot be resolved") from exc
        return resolved

    def list_entries(self, path: str | Path = ".", *, limit: int = 200) -> tuple[Path, ...]:
        """Return a stable, bounded listing; never follow entries recursively."""
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("limit must be an integer between 1 and 1000")
        directory = self.resolve(path)
        if not directory.exists():
            raise FileNotFoundError(directory)
        if not directory.is_dir():
            raise NotADirectoryError(directory)
        entries = sorted(directory.iterdir(), key=lambda item: item.name.casefold())
        return tuple(entries[:limit])

    def contains(self, path: str | Path) -> bool:
        """Return whether a path resolves inside this workspace."""
        try:
            self.resolve(path)
        except (WorkspaceError, OSError, RuntimeError, ValueError):
            return False
        return True
