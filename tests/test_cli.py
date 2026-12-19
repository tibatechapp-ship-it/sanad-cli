import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sanad.cli import doctor_report, inspect_workspace, main


class InspectWorkspaceTests(unittest.TestCase):
    def test_inspect_is_read_only_and_detects_project_markers(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "pyproject.toml").write_text("[project]\\n", encoding="utf-8")
            result = inspect_workspace(root)
            self.assertTrue(result["project_markers"]["python"])
            self.assertEqual(result["mode"], "read-only")
            self.assertEqual(sorted(p.name for p in root.iterdir()), ["pyproject.toml"])

    def test_missing_workspace_raises(self):
        with tempfile.TemporaryDirectory() as temp:
            missing = Path(temp) / "missing"
            with self.assertRaises(FileNotFoundError):
                inspect_workspace(missing)

    def test_cli_json_output(self):
        with tempfile.TemporaryDirectory() as temp:
            output = []
            with patch("builtins.print", side_effect=output.append):
                code = main(["--json", "inspect", temp])
            self.assertEqual(code, 0)
            parsed = json.loads(output[0])
            self.assertEqual(parsed["mode"], "read-only")

    def test_doctor_disables_execution_and_network(self):
        result = doctor_report()
        self.assertFalse(result["execution_enabled"])
        self.assertFalse(result["network_enabled"])


if __name__ == "__main__":
    unittest.main()
