"""All tests of the Agent (test_world_agent_*.py) with other ways to compute the strengths of signals (`other_strengths`).

There is one test for each file, as `test_growth`. Together they take about an hour, so they are the group `slow` of `tools/dev_check.py`, which
.github/workflows/nightly.yml executes. One of them:

    python -m unittest test_other_strengths_agent.OtherStrengthsTests.test_growth
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

import other_strengths


class OtherStrengthsTests(other_strengths.OtherWaysCase):
    pass


for _file in sorted((REPO / "tests").glob("test_world_agent_*.py")):
    setattr(OtherStrengthsTests, f"test_{_file.stem.removeprefix('test_world_agent_')}", lambda self, name=_file.stem: self.holds_with_another_way((name,)))


if __name__ == "__main__":
    unittest.main()
