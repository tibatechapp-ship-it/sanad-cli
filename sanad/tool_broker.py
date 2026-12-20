"""Capability-gated workspace tools for SANAD.

The broker is the sole dispatch surface for workspace operations. It provides
bounded file listing/reading and opt-in create-only writes. It is an application
boundary, not an operating-system sandbox; filesystem TOCTOU hardening remains
platform-specific work.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .workspace import WorkspaceManager


class ToolDenied(PermissionError):
    """A requested tool is not granted by the active task policy."""


class ToolRequestError(ValueError):
    """A tool request is malformed or exceeds configured limits."""


@dataclass(frozen=True, slots=True)
class ToolPolicy:
    """Capabilities granted to one task; write access is off by default."""

    allow_list: bool = True
    allow_read: bool = True
    allow_create: bool = False
    max_read_bytes: int = 1_048_576
    max_write_bytes: int = 1_048_576

    def __post_init__(self) -> None:
        for name in ("allow_list", "allow_read", "allow_create"):
            if type(getattr(self, name)) is not bool:
                raise TypeError(f"{name} must be bool")
        for name in ("max_read_bytes", "max_write_bytes"):
            value = getattr(self, name)
            if type(value) is not int or not 1 <= value <= 16_777_216:
                raise ValueError(f"{name} must be between 1 and 16777216")


@dataclass(frozen=True, slots=True)
class ToolResult:
    tool: str
    data: dict[str, Any]
    evidence: tuple[str, ...]


class ToolBroker:
    """Validate every tool call against a fixed workspace and task policy."""

    def __init__(self, workspace: WorkspaceManager, policy: ToolPolicy | None = None) -> None:
        self.workspace = workspace
        self.policy = policy or ToolPolicy()

    def invoke(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        if not isinstance(name, str) or not isinstance(arguments, dict):
            raise ToolRequestError("tool name and arguments object are required")
        dispatch = {
            "workspace.list": self._list,
            "workspace.read": self._read,
            "workspace.create": self._create,
        }
        handler = dispatch.get(name)
        if handler is None:
            raise ToolRequestError(f"unknown tool: {name}")
        return handler(arguments)

    @staticmethod
    def _require_keys(arguments: dict[str, Any], required: set[str], optional: set[str] | None = None) -> None:
        keys = set(arguments)
        optional_keys = optional or set()
        if not required.issubset(keys) or not keys.issubset(required | optional_keys):
            raise ToolRequestError("tool arguments do not match the declared schema")

    def _list(self, arguments: dict[str, Any]) -> ToolResult:
        if not self.policy.allow_list:
            raise ToolDenied("workspace.list capability is not granted")
        self._require_keys(arguments, set(), {"path", "limit"})
        path = arguments.get("path", ".")
        limit = arguments.get("limit", 200)
        if not isinstance(path, str) or type(limit) is not int or not 1 <= limit <= 1000:
            raise ToolRequestError("path must be text and limit must be between 1 and 1000")
        entries = self.workspace.list_entries(path, limit=limit)
        names = tuple(item.relative_to(self.workspace.root).as_posix() for item in entries)
        return ToolResult("workspace.list", {"entries": names},
                          (f"workspace.list:{path}:{len(names)}",))

    def _read(self, arguments: dict[str, Any]) -> ToolResult:
        if not self.policy.allow_read:
            raise ToolDenied("workspace.read capability is not granted")
        self._require_keys(arguments, {"path"})
        path = arguments["path"]
        if not isinstance(path, str) or not path:
            raise ToolRequestError("path must be a non-empty string")
        target = self.workspace.resolve(path)
        if not target.is_file():
            raise ToolRequestError("read target must be a regular file")
        size = target.stat().st_size
        if size > self.policy.max_read_bytes:
            raise ToolRequestError("file exceeds the configured read limit")
        content = target.read_bytes()
        if len(content) > self.policy.max_read_bytes:
            raise ToolRequestError("file grew beyond the configured read limit")
        try:
            decoded = content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ToolRequestError("only UTF-8 text files are supported") from exc
        digest = hashlib.sha256(content).hexdigest()
        relative = target.relative_to(self.workspace.root).as_posix()
        return ToolResult("workspace.read", {"path": relative, "content": decoded},
                          (f"sha256:{digest}", f"workspace.read:{relative}"))

    def _create(self, arguments: dict[str, Any]) -> ToolResult:
        if not self.policy.allow_create:
            raise ToolDenied("workspace.create capability is not granted")
        self._require_keys(arguments, {"path", "content"})
        path, content = arguments["path"], arguments["content"]
        if not isinstance(path, str) or not path or not isinstance(content, str):
            raise ToolRequestError("path and content must be strings")
        encoded = content.encode("utf-8")
        if len(encoded) > self.policy.max_write_bytes:
            raise ToolRequestError("content exceeds the configured write limit")
        target = self.workspace.resolve(path)
        if not target.parent.is_dir():
            raise ToolRequestError("parent directory must already exist")
        try:
            with target.open("x", encoding="utf-8", newline="") as stream:
                stream.write(content)
        except FileExistsError:
            raise ToolRequestError("create-only operation refuses to overwrite an existing path")
        digest = hashlib.sha256(encoded).hexdigest()
        relative = target.relative_to(self.workspace.root).as_posix()
        return ToolResult("workspace.create", {"path": relative, "bytes_written": len(encoded)},
                          (f"sha256:{digest}", f"workspace.create:{relative}"))
