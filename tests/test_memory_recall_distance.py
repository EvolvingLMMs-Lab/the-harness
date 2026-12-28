"""recall(near=, radius=): the radius and the order take the exact distance, not the one shown."""

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src")]

from harness.runtime.task.context import WorkingMemory  # noqa: E402


class RecallDistanceTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.memory = WorkingMemory(clock=lambda: self.now)
        self.memory.remember("tree", where=(10.01, 0, 0))
        self.now = 1.0
        self.memory.remember("tree", where=(-10.04, 0, 0))   # farther, and seen later

    def where(self, **given):
        return [item["where"] for item in self.memory.recall(kind="tree", near=(0, 0, 0), **given)]

    def test_a_radius_leaves_out_what_is_just_past_it(self):
        self.assertEqual(self.where(radius=10), [])
        self.assertEqual(self.where(radius=10.02), [[10.01, 0.0, 0.0]])
        self.assertEqual(self.where(radius=10.04), [[10.01, 0.0, 0.0], [-10.04, 0.0, 0.0]])

    def test_the_nearer_comes_first_where_both_show_the_same_distance(self):
        found = self.memory.recall(kind="tree", near=(0, 0, 0))
        self.assertEqual([item["distance"] for item in found], [10.0, 10.0])
        self.assertEqual([item["where"] for item in found], [[10.01, 0.0, 0.0], [-10.04, 0.0, 0.0]])
        self.assertEqual(self.where(k=1), [[10.01, 0.0, 0.0]])


if __name__ == "__main__":
    unittest.main()
