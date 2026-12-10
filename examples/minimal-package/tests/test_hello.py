"""Offline tests for examples/minimal-package."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from skills.hello import HelloSkill  # noqa: E402


class MinimalPackageTests(unittest.TestCase):
    def test_greet_formats_name_and_defaults_safely(self):
        skill = HelloSkill()
        self.assertEqual(skill.greet("Ghost Bot"), "Hello, Ghost Bot!")
        self.assertEqual(skill.greet("   "), "Hello, world!")
        self.assertEqual(skill.greet(), "Hello, world!")


if __name__ == "__main__":
    unittest.main()
