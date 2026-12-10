"""Contract test ensuring README.md's generated packages table stays in sync with packages/."""

from __future__ import annotations

from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import gen_docs_reference  # noqa: E402

BLOCK = re.compile(
    r"(<!-- generated: packages -->\n)(.*?)(\n<!-- /generated: packages -->)",
    re.S,
)


class ReadmePackagesSyncTests(unittest.TestCase):
    def test_readme_packages_table_matches_generator(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8").replace("\r\n", "\n")
        match = BLOCK.search(readme)
        self.assertIsNotNone(match, "README.md is missing <!-- generated: packages --> markers")
        actual = match.group(2).strip()
        expected = gen_docs_reference.packages_table().strip()
        self.assertEqual(
            actual,
            expected,
            "README.md packages table drifted from packages/*/package.toml; "
            "regenerate via scripts/gen_docs_reference.py::packages_table().",
        )


if __name__ == "__main__":
    unittest.main()
