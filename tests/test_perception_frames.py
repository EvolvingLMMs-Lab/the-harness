"""The frame difference of packages/perception (harness_perception.frames, NumPy alone)."""

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "packages" / "perception")]

try:
    import numpy as np
except ImportError:                      # the core's own tests run without NumPy
    np = None


@unittest.skipIf(np is None, "needs NumPy")
class FrameDifferenceTests(unittest.TestCase):
    def regions(self, shape, changed):
        from harness_perception.frames import diff
        before = np.zeros((*shape, 3), dtype=np.uint8)
        after = before.copy()
        after[changed] = 255
        return diff(before, after)

    def test_a_change_at_any_edge_of_a_frame_is_a_region(self):
        # 36 x 48: the last four rows are no whole cell of eight.
        top = self.regions((36, 48), np.s_[:4, :])
        self.assertEqual(top["regions"], [{"box": [0, 0, 48, 8], "pixels": 192, "mean": 0.5}])
        bottom = self.regions((36, 48), np.s_[-4:, :])
        self.assertEqual(bottom["box"], [0, 32, 48, 36])
        self.assertEqual(bottom["regions"], [{"box": [0, 32, 48, 36], "pixels": 192, "mean": 1.0}])
        right = self.regions((48, 36), np.s_[:, -4:])
        self.assertEqual(right["regions"], [{"box": [32, 0, 36, 48], "pixels": 192, "mean": 1.0}])

    def test_a_frame_smaller_than_a_cell_has_its_region(self):
        small = self.regions((6, 30), np.s_[:, :])
        self.assertEqual(small["regions"], [{"box": [0, 0, 30, 6], "pixels": 180, "mean": 1.0}])

    def test_a_frame_of_whole_cells_is_as_before(self):
        result = self.regions((32, 48), np.s_[8:24, 16:40])
        self.assertEqual(result["regions"], [{"box": [16, 8, 40, 24], "pixels": 384, "mean": 1.0}])
        self.assertEqual(self.regions((32, 48), np.s_[0:2, 0:2])["regions"], [])


if __name__ == "__main__":
    unittest.main()
