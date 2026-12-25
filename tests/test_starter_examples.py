"""Offline checks for installable starter packages and skills."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import check as package_check  # noqa: E402

EXAMPLES = (
    ROOT / "examples/minimal-package",
    ROOT / "examples/minimal-channel",
)
FOLDER_TRIAGE = ROOT / "examples/folder-triage-skill"


class StarterExamplesTests(unittest.TestCase):
    def test_examples_pass_package_boundary_checker(self):
        everything = package_check.packages_in(ROOT / "packages")
        for folder in EXAMPLES:
            with self.subTest(example=folder.name):
                self.assertTrue((folder / "package.toml").is_file())
                self.assertTrue((folder / "README.md").is_file())
                problems = package_check.check(folder, everything)
                self.assertEqual(problems, [], f"{folder.name} failed tools/check.py: {problems}")

    def test_examples_offline_unit_tests_pass(self):
        for folder in (*EXAMPLES, FOLDER_TRIAGE):
            with self.subTest(example=folder.name):
                tests_dir = folder / "tests"
                self.assertTrue(tests_dir.is_dir())
                proc = subprocess.run(
                    [sys.executable, "-m", "unittest", "discover", "-s", str(tests_dir)],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(proc.returncode, 0, f"{folder.name} tests failed:\n{proc.stdout}\n{proc.stderr}")

if __name__ == "__main__":
    unittest.main()
