import tempfile
import unittest
from pathlib import Path

from sanad.workspace import WorkspaceError, WorkspaceManager


class WorkspaceManagerTests(unittest.TestCase):
    def test_resolves_relative_and_absolute_paths_inside_root(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "src").mkdir()
            manager = WorkspaceManager(root)
            self.assertEqual(manager.resolve("src"), root / "src")
            self.assertEqual(manager.resolve(root / "src"), root / "src")

    def test_rejects_parent_traversal(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "workspace"
            root.mkdir()
            manager = WorkspaceManager(root)
            with self.assertRaises(WorkspaceError):
                manager.resolve("../outside")

    def test_rejects_symlink_escape(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root = base / "workspace"
            outside = base / "outside"
            root.mkdir()
            outside.mkdir()
            link = root / "escape"
            try:
                link.symlink_to(outside, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks are unavailable on this platform")
            manager = WorkspaceManager(root)
            with self.assertRaises(WorkspaceError):
                manager.resolve("escape/secret.txt")
            self.assertFalse(manager.contains("escape"))

    def test_listing_is_bounded_and_sorted(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ("zeta", "Alpha", "beta"):
                (root / name).touch()
            manager = WorkspaceManager(root)
            self.assertEqual([p.name for p in manager.list_entries(limit=2)], ["Alpha", "beta"])

    def test_rejects_invalid_listing_limit(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = WorkspaceManager(Path(temp))
            with self.assertRaises(ValueError):
                manager.list_entries(limit=0)


if __name__ == "__main__":
    unittest.main()
