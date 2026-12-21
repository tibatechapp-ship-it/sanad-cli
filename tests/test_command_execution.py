import os
import tempfile
import unittest
import subprocess
from pathlib import Path
from unittest.mock import patch

from sanad.command_execution import CommandOutcome, RestrictedCommandRunner
from sanad.tool_broker import ToolBroker, ToolDenied, ToolPolicy, ToolRequestError
from sanad.workspace import WorkspaceManager


class FakeProcess:
    def __init__(self, payload: bytes):
        read_fd, write_fd = os.pipe()
        if payload:
            os.write(write_fd, payload)
        os.close(write_fd)
        self.stdout = os.fdopen(read_fd, "rb", buffering=0)
        self.pid = 2_000_000_000
        self.returncode = 0
        self.killed = False

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9


class HangingFakeProcess(FakeProcess):
    def __init__(self):
        read_fd, self.write_fd = os.pipe()
        self.stdout = os.fdopen(read_fd, "rb", buffering=0)
        self.pid = 2_000_000_000
        self.returncode = None
        self.killed = False

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9
        os.close(self.write_fd)


class RestrictedCommandRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.manager = WorkspaceManager(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def test_command_execution_is_denied_by_default(self):
        runner = RestrictedCommandRunner(self.manager)
        with patch("sanad.command_execution.subprocess.Popen") as popen:
            with self.assertRaises(PermissionError):
                runner.run("git.status")
            popen.assert_not_called()

    def test_only_fixed_command_ids_are_accepted(self):
        with self.assertRaises(ValueError):
            RestrictedCommandRunner(self.manager, allowed_commands=("git.push",))
        runner = RestrictedCommandRunner(self.manager, allowed_commands=("git.status",))
        with self.assertRaises(PermissionError):
            runner.run("tests.unittest")

    def test_process_is_started_without_shell_and_with_bounded_output(self):
        runner = RestrictedCommandRunner(
            self.manager, allowed_commands=("git.status",), max_output_bytes=1024,
        )
        fake = FakeProcess(b"hello from fake git")
        with (
            patch("sanad.command_execution._command_argv", return_value=("git", "status")),
            patch("sanad.command_execution.subprocess.Popen", return_value=fake) as popen,
        ):
            outcome = runner.run("git.status")
        self.assertEqual(outcome.stdout, "hello from fake git")
        self.assertEqual(outcome.exit_code, 0)
        kwargs = popen.call_args.kwargs
        self.assertIs(kwargs["shell"], False)
        self.assertIs(kwargs["stdin"], subprocess.DEVNULL)
        self.assertIs(kwargs["stderr"], subprocess.STDOUT)
        self.assertEqual(kwargs["cwd"], str(self.root))
        self.assertTrue(kwargs["start_new_session"])

    def test_output_limit_kills_process_and_truncates_capture(self):
        runner = RestrictedCommandRunner(
            self.manager, allowed_commands=("git.status",), max_output_bytes=1024,
        )
        fake = FakeProcess(b"x" * 4096)
        with (
            patch("sanad.command_execution._command_argv", return_value=("git", "status")),
            patch("sanad.command_execution.subprocess.Popen", return_value=fake),
        ):
            outcome = runner.run("git.status")
        self.assertTrue(outcome.output_limited)
        self.assertEqual(len(outcome.stdout.encode("utf-8")), 1024)
        self.assertTrue(fake.killed)

    def test_timeout_kills_process_group(self):
        runner = RestrictedCommandRunner(
            self.manager, allowed_commands=("git.status",),
            timeout_seconds=1, max_output_bytes=1024,
        )
        fake = HangingFakeProcess()
        with (
            patch("sanad.command_execution._command_argv", return_value=("git", "status")),
            patch("sanad.command_execution.subprocess.Popen", return_value=fake),
        ):
            outcome = runner.run("git.status")
        self.assertTrue(outcome.timed_out)
        self.assertTrue(fake.killed)
        self.assertEqual(outcome.exit_code, -9)

    def test_tool_broker_requires_task_capability_and_rejects_raw_argv(self):
        broker = ToolBroker(self.manager)
        with self.assertRaises(ToolDenied):
            broker.invoke("process.run", {"command_id": "git.status"})
        granted = ToolBroker(
            self.manager, ToolPolicy(allowed_commands=("git.status",)),
        )
        with self.assertRaises(ToolRequestError):
            granted.invoke("process.run", {"argv": ["git", "status"]})

    def test_tool_broker_returns_hash_evidence_without_raw_command_input(self):
        broker = ToolBroker(
            self.manager, ToolPolicy(allowed_commands=("git.status",)),
        )
        fake = CommandOutcome(
            "git.status", ("git", "status"), str(self.root), 0,
            "## main\\n", False, False, 7,
        )
        with patch.object(broker.command_runner, "run", return_value=fake):
            result = broker.invoke("process.run", {"command_id": "git.status"})
        self.assertEqual(result.data["stdout"], "## main\\n")
        self.assertEqual(result.data["exit_code"], 0)
        self.assertTrue(result.evidence[1].startswith("sha256:"))


if __name__ == "__main__":
    unittest.main()
