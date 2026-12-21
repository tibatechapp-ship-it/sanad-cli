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

from .command_execution import COMMAND_IDS, RestrictedCommandRunner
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
    allowed_commands: tuple[str, ...] = ()
    command_timeout_seconds: int = 120
    max_command_output_bytes: int = 1_048_576

    def __post_init__(self) -> None:
        for name in ("allow_list", "allow_read", "allow_create"):
            if type(getattr(self, name)) is not bool:
                raise TypeError(f"{name} must be bool")
        for name in ("max_read_bytes", "max_write_bytes"):
            value = getattr(self, name)
            if type(value) is not int or not 1 <= value <= 16_777_216:
                raise ValueError(f"{name} must be between 1 and 16777216")
        if not isinstance(self.allowed_commands, tuple):
            raise TypeError("allowed_commands must be a tuple of command IDs")
        if any(not isinstance(item, str) or item not in COMMAND_IDS
               for item in self.allowed_commands):
            raise ValueError("allowed_commands contains an unknown command ID")
        if len(set(self.allowed_commands)) != len(self.allowed_commands):
            raise ValueError("allowed_commands contains duplicate command IDs")
        if type(self.command_timeout_seconds) is not int or not 1 <= self.command_timeout_seconds <= 600:
            raise ValueError("command_timeout_seconds must be between 1 and 600")
        if type(self.max_command_output_bytes) is not int or not 1024 <= self.max_command_output_bytes <= 10_485_760:
            raise ValueError("max_command_output_bytes must be between 1024 and 10485760")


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
        self.command_runner = RestrictedCommandRunner(
            workspace,
            allowed_commands=self.policy.allowed_commands,
            timeout_seconds=self.policy.command_timeout_seconds,
            max_output_bytes=self.policy.max_command_output_bytes,
        )

    def invoke(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        if not isinstance(name, str) or not isinstance(arguments, dict):
            raise ToolRequestError("tool name and arguments object are required")
        dispatch = {
            "workspace.list": self._list,
            "workspace.read": self._read,
            "workspace.create": self._create,
            "process.run": self._run_command,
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

    def _run_command(self, arguments: dict[str, Any]) -> ToolResult:
        self._require_keys(arguments, {"command_id"})
        command_id = arguments["command_id"]
        if not isinstance(command_id, str):
            raise ToolRequestError("command_id must be a string")
        if command_id not in self.policy.allowed_commands:
            raise ToolDenied("process command capability is not granted")
        try:
            outcome = self.command_runner.run(command_id)
        except PermissionError:
            raise
        except (OSError, RuntimeError, ValueError) as exc:
            raise ToolRequestError(str(exc)) from exc
        output_hash = hashlib.sha256(outcome.stdout.encode("utf-8")).hexdigest()
        data = {
            "command_id": outcome.command_id,
            "argv": list(outcome.argv),
            "cwd": outcome.cwd,
            "exit_code": outcome.exit_code,
            "stdout": outcome.stdout,
            "timed_out": outcome.timed_out,
            "output_limited": outcome.output_limited,
            "duration_ms": outcome.duration_ms,
            "stdout_sha256": output_hash,
        }
        evidence = (
            f"command:{command_id}:exit:{outcome.exit_code}",
            f"sha256:{output_hash}",
        )
        return ToolResult("process.run", data, evidence)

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
