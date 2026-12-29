"""Write the names that the frontends share (src/harness/words.py) as the module that the desktop app reads.

    python tools/words.py            write packages/app/ui/static/js/words.js
    python tools/words.py --check    fail if it is not what would be written"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from harness.spending import QUOTA_DOLLARS  # noqa: E402
from harness.words import KINDS, OWN_TOOLS, PROGRAMS, WORDS  # noqa: E402

TARGET = ROOT / "packages" / "app" / "ui" / "static" / "js" / "words.js"


def text() -> str:
    """The module: each group with its names, each as [Chinese, English]."""
    def quoted(value) -> str:
        return json.dumps(value, ensure_ascii=False)

    lines = ["// Written by tools/words.py from src/harness/words.py, where these names are changed.",
             f"export const QUOTA_DOLLARS = {quoted(list(QUOTA_DOLLARS))}", "export const WORDS = {"]
    for group, names in WORDS.items():
        lines += [f"    {quoted(group)}: {{", *(f"        {quoted(name)}: {quoted(list(both))}," for name, both in names.items()), "    },"]
    lines += ["}", f"export const KINDS = {quoted(list(KINDS))}", "export const PROGRAMS = {"]
    for component, programs in PROGRAMS.items():
        lines += [f"    {quoted(component)}: {{", *(f"        {quoted(name)}: {quoted(list(one))}," for name, one in programs.items()), "    },"]
    return "\n".join([*lines, "}", f"export const OWN_TOOLS = {quoted(OWN_TOOLS)}", ""])


def main(arguments=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="write nothing; fail if the module is not up to date")
    args = parser.parse_args(arguments)
    if args.check:
        if TARGET.read_text(encoding="utf-8") != text():
            print(f"{TARGET.relative_to(ROOT).as_posix()} is not what src/harness/words.py says: python tools/words.py", file=sys.stderr)
            return 1
        return 0
    TARGET.write_text(text(), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
