import tempfile
import unittest
from pathlib import Path

from sanad.tool_broker import ToolBroker, ToolDenied, ToolPolicy, ToolRequestError
from sanad.workspace import WorkspaceManager


class ToolBrokerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "src").mkdir()
        (self.root / "src" / "hello.py").write_text("print('hello')\n", encoding="utf-8")
        self.manager = WorkspaceManager(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def test_lists_only_workspace_relative_entries(self):
        result = ToolBroker(self.manager).invoke("workspace.list", {"path": "src"})
        self.assertEqual(result.data["entries"], ("src/hello.py",))
        self.assertTrue(result.evidence[0].startswith("workspace.list:"))

    def test_reads_utf8_file_with_content_hash_evidence(self):
        result = ToolBroker(self.manager).invoke("workspace.read", {"path": "src/hello.py"})
        self.assertEqual(result.data["content"], "print('hello')\n")
        self.assertTrue(result.evidence[0].startswith("sha256:"))

    def test_write_capability_is_denied_by_default(self):
        broker = ToolBroker(self.manager)
        with self.assertRaises(ToolDenied):
            broker.invoke("workspace.create", {"path": "src/new.py", "content": "pass\n"})

    def test_create_capability_creates_new_file(self):
        broker = ToolBroker(self.manager, ToolPolicy(allow_create=True))
        result = broker.invoke("workspace.create", {"path": "src/new.py", "content": "pass\n"})
        self.assertEqual((self.root / "src" / "new.py").read_text(), "pass\n")
        self.assertEqual(result.data["bytes_written"], 5)

    def test_create_refuses_to_overwrite(self):
        broker = ToolBroker(self.manager, ToolPolicy(allow_create=True))
        with self.assertRaises(ToolRequestError):
            broker.invoke("workspace.create", {"path": "src/hello.py", "content": "changed"})
        self.assertEqual((self.root / "src" / "hello.py").read_text(), "print('hello')\n")

    def test_rejects_path_traversal(self):
        with self.assertRaises(ValueError):
            ToolBroker(self.manager).invoke("workspace.read", {"path": "../outside"})

    def test_rejects_unknown_tool_and_extra_arguments(self):
        broker = ToolBroker(self.manager)
        with self.assertRaises(ToolRequestError):
            broker.invoke("shell.exec", {"command": "echo unsafe"})
        with self.assertRaises(ToolRequestError):
            broker.invoke("workspace.read", {"path": "src/hello.py", "encoding": "utf-8"})

    def test_rejects_symlink_escape_for_reads_and_creates(self):
        outside = self.root.parent / "outside-sanad"
        outside.mkdir()
        (outside / "secret.txt").write_text("secret", encoding="utf-8")
        link = self.root / "escape"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are unavailable on this platform")
        broker = ToolBroker(self.manager, ToolPolicy(allow_create=True))
        with self.assertRaises(ValueError):
            broker.invoke("workspace.read", {"path": "escape/secret.txt"})
        with self.assertRaises(ValueError):
            broker.invoke("workspace.create", {"path": "escape/new.txt", "content": "blocked"})
        self.assertFalse((outside / "new.txt").exists())

    def test_list_capability_can_be_revoked(self):
        broker = ToolBroker(self.manager, ToolPolicy(allow_list=False))
        with self.assertRaises(ToolDenied):
            broker.invoke("workspace.list", {})

    def test_enforces_read_and_write_size_limits(self):
        (self.root / "large.txt").write_text("123456", encoding="utf-8")
        broker = ToolBroker(self.manager, ToolPolicy(max_read_bytes=5, allow_create=True, max_write_bytes=4))
        with self.assertRaises(ToolRequestError):
            broker.invoke("workspace.read", {"path": "large.txt"})
        with self.assertRaises(ToolRequestError):
            broker.invoke("workspace.create", {"path": "new.txt", "content": "12345"})


if __name__ == "__main__":
    unittest.main()
