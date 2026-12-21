"""Bounded, allowlisted subprocess execution for SANAD.

Only fixed command IDs are accepted. No shell is used, the working directory
is pinned to the workspace root, and process output/time are bounded.
"""
from __future__ import annotations

import os
import selectors
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Sequence

from .workspace import WorkspaceManager


COMMAND_IDS = frozenset({
    "git.status",
    "git.diff_check",
    "git.diff_stat",
    "git.diff",
    "git.rev_parse",
    "tests.unittest",
    "tests.pytest",
})


class CommandExecutionError(RuntimeError):
    """A restricted command could not be started or safely supervised."""


@dataclass(frozen=True, slots=True)
class CommandOutcome:
    command_id: str
    argv: tuple[str, ...]
    cwd: str
    exit_code: int
    stdout: str
    timed_out: bool
    output_limited: bool
    duration_ms: int


def _command_argv(command_id: str) -> tuple[str, ...]:
    if command_id.startswith("git."):
        executable = shutil.which("git")
        if executable is None:
            raise CommandExecutionError("git executable is unavailable")
        safe_git = (executable, "-c", "core.fsmonitor=false",
                    "-c", "core.hooksPath=/dev/null")
        commands = {
            "git.status": safe_git + ("status", "--short", "--branch"),
            "git.diff_check": safe_git + ("diff", "--check", "--no-ext-diff", "--no-textconv"),
            "git.diff_stat": safe_git + ("diff", "--stat", "--no-ext-diff", "--no-textconv", "--no-color"),
            "git.diff": safe_git + ("diff", "--no-ext-diff", "--no-textconv", "--no-color"),
            "git.rev_parse": safe_git + ("rev-parse", "--show-toplevel"),
        }
    else:
        python = sys.executable
        commands = {
            "tests.unittest": (python, "-m", "unittest", "discover", "-s", "tests", "-v"),
            "tests.pytest": (python, "-m", "pytest", "-q"),
        }
    try:
        return commands[command_id]
    except KeyError as exc:
        raise ValueError(f"unsupported command id: {command_id}") from exc


class RestrictedCommandRunner:
    """Execute only policy-granted command IDs inside one fixed workspace."""

    def __init__(
        self,
        workspace: WorkspaceManager,
        *,
        allowed_commands: Sequence[str] = (),
        timeout_seconds: int = 120,
        max_output_bytes: int = 1_048_576,
    ) -> None:
        if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 600:
            raise ValueError("timeout_seconds must be between 1 and 600")
        if type(max_output_bytes) is not int or not 1024 <= max_output_bytes <= 10_485_760:
            raise ValueError("max_output_bytes must be between 1024 and 10485760")
        if isinstance(allowed_commands, (str, bytes)):
            raise TypeError("allowed_commands must be a sequence of command IDs")
        commands = tuple(allowed_commands)
        if any(not isinstance(item, str) or item not in COMMAND_IDS for item in commands):
            raise ValueError("allowed_commands contains an unknown command ID")
        if len(set(commands)) != len(commands):
            raise ValueError("allowed_commands contains duplicate command IDs")
        self.workspace = workspace
        self.allowed_commands = frozenset(commands)
        self.timeout_seconds = timeout_seconds
        self.max_output_bytes = max_output_bytes

    @staticmethod
    def _environment() -> dict[str, str]:
        permitted = ("PATH", "HOME", "TMPDIR", "TEMP", "TMP", "LANG", "LC_ALL")
        env = {key: os.environ[key] for key in permitted if key in os.environ}
        env.update({
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_OPTIONAL_LOCKS": "0",
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        return env

    @staticmethod
    def _kill_process_group(process: subprocess.Popen[bytes]) -> None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, AttributeError):
            try:
                process.kill()
            except ProcessLookupError:
                pass

    def run(self, command_id: str) -> CommandOutcome:
        if not isinstance(command_id, str) or command_id not in self.allowed_commands:
            raise PermissionError("command capability is not granted for this task")
        if os.name != "posix":
            raise CommandExecutionError("restricted process supervision currently requires POSIX")
        argv = _command_argv(command_id)
        cwd = self.workspace.resolve(".")
        started = time.monotonic()
        selector = selectors.DefaultSelector()
        try:
            process = subprocess.Popen(
                argv,
                cwd=str(cwd),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                shell=False,
                close_fds=True,
                start_new_session=True,
                env=self._environment(),
            )
        except OSError as exc:
            selector.close()
            raise CommandExecutionError(f"could not start {command_id}: {type(exc).__name__}") from exc

        output = bytearray()
        timed_out = False
        output_limited = False
        try:
            if process.stdout is None:
                raise CommandExecutionError("subprocess stdout pipe was not created")
            descriptor = process.stdout.fileno()
            os.set_blocking(descriptor, False)
            selector.register(process.stdout, selectors.EVENT_READ)
            deadline = started + self.timeout_seconds
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    self._kill_process_group(process)
                    break
                ready = selector.select(min(remaining, 0.2))
                if not ready and process.poll() is not None:
                    # A final select drains EOF after the process exits.
                    continue
                for key, _ in ready:
                    chunk = os.read(key.fd, 65_536)
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    room = self.max_output_bytes - len(output)
                    if len(chunk) > room:
                        if room > 0:
                            output.extend(chunk[:room])
                        output_limited = True
                        self._kill_process_group(process)
                        break
                    output.extend(chunk)
                if timed_out or output_limited:
                    break
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._kill_process_group(process)
                process.wait(timeout=2)
        except BaseException:
            # Cancellation or a supervisor error must not orphan a process tree.
            self._kill_process_group(process)
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            raise
        finally:
            selector.close()
            if process.stdout is not None:
                process.stdout.close()

        duration_ms = int((time.monotonic() - started) * 1000)
        return CommandOutcome(
            command_id=command_id,
            argv=argv,
            cwd=str(cwd),
            exit_code=process.returncode if process.returncode is not None else -1,
            stdout=output.decode("utf-8", errors="replace"),
            timed_out=timed_out,
            output_limited=output_limited,
            duration_ms=duration_ms,
        )
