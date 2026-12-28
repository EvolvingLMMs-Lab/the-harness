"""A suite's inspection: the time of its evidence is that of the newest file it read."""

import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import helpers

if str(helpers.ROOT / "packages" / "eval") not in sys.path:
    sys.path.insert(0, str(helpers.ROOT / "packages" / "eval"))

from harness_eval import runs  # noqa: E402

DAY = 86400


def suite(root: Path, name: str, written: float, outcome: float | None) -> Path:
    directory = root / name
    directory.mkdir()
    (directory / "suite.json").write_text(json.dumps({"schema_version": 2, "episodes": [{"task": "demo", "seed": 1}]}))
    os.utime(directory / "suite.json", (written, written))
    if outcome is not None:
        (directory / "outcome.json").write_text(json.dumps({"result": "interrupted", "exit_code": 130}))
        os.utime(directory / "outcome.json", (outcome, outcome))
    return directory


class EvidenceTimeTests(unittest.TestCase):
    def test_the_outcome_that_is_read_counts_as_evidence(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = suite(root, "Suite A", 1 * DAY, 3 * DAY)
            second = suite(root, "Suite B", 2 * DAY, 2.5 * DAY)
            third = suite(root, "Suite C", 2.25 * DAY, None)
            self.assertEqual(runs.inspect_suite(first)["evidence_updated"], runs._utc(3 * DAY))
            self.assertEqual(runs.inspect_suite(second)["evidence_updated"], runs._utc(2.5 * DAY))
            self.assertEqual(runs.inspect_suite(third)["evidence_updated"], runs._utc(2.25 * DAY))
            self.assertEqual([Path(row["output"]).name for row in runs.list_suites(root)], ["Suite A", "Suite B", "Suite C"])


if __name__ == "__main__":
    unittest.main()
