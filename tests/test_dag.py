import unittest

from sanad.dag import DependencyGraphError, TaskNode, build_execution_order


class DependencyGraphTests(unittest.TestCase):
    def test_stable_topological_order(self):
        tasks = [
            TaskNode("deploy", ("test", "build")),
            TaskNode("test", ("build",)),
            TaskNode("build"),
            TaskNode("docs"),
        ]
        self.assertEqual(
            build_execution_order(tasks),
            ("build", "docs", "test", "deploy"),
        )

    def test_unknown_dependency_rejected(self):
        with self.assertRaises(DependencyGraphError):
            build_execution_order([TaskNode("a", ("missing",))])

    def test_cycle_rejected(self):
        with self.assertRaises(DependencyGraphError):
            build_execution_order([TaskNode("a", ("b",)), TaskNode("b", ("a",))])

    def test_self_dependency_rejected(self):
        with self.assertRaises(DependencyGraphError):
            build_execution_order([TaskNode("a", ("a",))])

    def test_duplicate_ids_and_dependencies_rejected(self):
        with self.assertRaises(DependencyGraphError):
            build_execution_order([TaskNode("a"), TaskNode("a")])
        with self.assertRaises(DependencyGraphError):
            build_execution_order([TaskNode("a"), TaskNode("b", ("a", "a"))])


if __name__ == "__main__":
    unittest.main()
