"""The checks of The Harness and Ghost Bot, the same on a person's computer and in `.github/workflows/`.

A test is in a check because of where its file is and what it is called, and there is no list to add it to. Each Python
test file is executed in a process of its own, so that what one leaves behind changes no other, and the rest go on when one fails.

Examples:
    python tools/dev_check.py                               # all that a pull request needs, but for the terminal
    python tools/dev_check.py --only lint js                # these groups
    python tools/dev_check.py --only python --match 'test_world_*' test_quota_entries
    python tools/dev_check.py --only python --shard 2/4     # the second of four parts, as in CI
    python tools/dev_check.py --list                        # the groups and the files in each
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from fnmatch import fnmatch
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent.parent

# Packages that currently satisfy `python tools/check.py` (strict harness.sdk boundary).
# Kept here as a ratchet so none of these packages regress while remaining legacy
# direct imports in `agent` and `app` are migrated to `harness.sdk`.
CLEAN_PACKAGES: tuple[str, ...] = (
    "acp",
    "avatar",
    "browser",
    "computer",
    "dingtalk",
    "discord",
    "documents",
    "email",
    "eval",
    "external-agents",
    "feishu",
    "github",
    "local-models",
    "matrix",
    "mcp-example",
    "mcp-server",
    "perception",
    "qq",
    "slack",
    "telegram",
    "watch",
    "workspace",
)

# Where the test files of each group are. A Python file that is in one of the special groups is not in `python`.
PYTHON_TESTS: dict[str, tuple[str, ...]] = {
    # These need the libraries of the terminal chat, and tmux or a console of Windows.
    "terminal": ("tests/test_tui_*.py", "tests/test_chat_entrypoint.py", "tests/test_terminal_*.py", "tests/test_npm_launcher.py"),
    # About an hour (.github/workflows/nightly.yml): the tests of the Agent again, with each other way to compute the strengths of signals.
    "slow": ("tests/test_other_strengths_agent.py",),
    "python": ("tests/test_*.py", "packages/*/tests/test_*.py"),
}
JS_TESTS: tuple[str, ...] = (
    "packages/app/ui/static/js/**/*.test.mjs",
    "packages/*/tests/*.test.mjs",
    "plugins/*/tests/*.test.mjs",
    "tests/*.test.mjs",
)
SILENT = 15 * 60  # seconds in which a file may write nothing, not even that a test began: one that hangs is named and the others are executed, however slow the computer is. The slow ones have no limit

PYTHONPATH_PARTS: tuple[str, ...] = (
    "src",
    "packages/agent",
    "packages/app",
    "packages/avatar",
    "packages/documents",
    "packages/external-agents",
    "packages/workspace",
    "tests",
)

ALL_GROUPS: tuple[str, ...] = ("lint", "python", "js", "packages", "terminal", "slow", "pr")
DEFAULT_GROUPS: tuple[str, ...] = ("lint", "python", "js", "packages", "pr")


def build_pythonpath(root: Path = ROOT, existing: str | None = None, sep: str = os.pathsep) -> str:
    """Return a cross-platform PYTHONPATH for worktree-local imports."""
    parts = [str(root / rel) for rel in PYTHONPATH_PARTS]
    if existing:
        parts.extend(p for p in existing.split(sep) if p and p not in parts)
    return sep.join(parts)


def _found(patterns: Sequence[str], root: Path) -> list[str]:
    return sorted({path.relative_to(root).as_posix() for pattern in patterns for path in root.glob(pattern) if "node_modules" not in path.parts})


def python_test_files(group: str = "python", root: Path = ROOT) -> list[str]:
    """The test files of a group, by their paths in the repository."""
    if group != "python":
        return _found(PYTHON_TESTS[group], root)
    special = {file for name in PYTHON_TESTS if name != "python" for file in python_test_files(name, root)}
    return [file for file in _found(PYTHON_TESTS["python"], root) if file not in special]


def js_test_files(root: Path = ROOT) -> list[str]:
    """Return sorted relative JS test file paths for `node --test`."""
    return _found(JS_TESTS, root)


def chosen(files: list[str], match: Sequence[str] = (), shard: tuple[int, int] = (1, 1)) -> list[str]:
    """Those whose name, without its ending, is like one of `match`; then every n-th of them. The slow ones are next to each other by their names, so each part has some."""
    if match:
        files = [file for file in files if any(fnmatch(Path(file).name.partition(".")[0], one.removesuffix(".py")) for one in match)]
    part, parts = shard
    return files[part - 1::parts]


def _run(cmd: list[str], *, env: dict[str, str] | None = None, cwd: Path = ROOT) -> int:
    print(f"+ {' '.join(cmd)}", flush=True)
    proc = subprocess.run(cmd, cwd=cwd, env=env)
    return proc.returncode


def _run_file(file: str, env: dict[str, str], root: Path, silent: float | None) -> tuple[bool, str, str]:
    """Execute one test file. Gives whether it passed, what came of it in a few words, and what it wrote."""
    folder, name = str(Path(file).parent), Path(file).name
    package = [str(root / folder).removesuffix("tests").rstrip("/\\")] if file.startswith("packages/") else []
    env = {**env, "PYTHONPATH": os.pathsep.join([*package, env["PYTHONPATH"]])}
    # Into a file and not a pipe: a process that a test left behind would keep a pipe open.
    with tempfile.TemporaryFile() as out:
        written, code = 0, None
        with subprocess.Popen([sys.executable, "-m", "unittest", "discover", "-v", "-s", folder, "-p", name],
                              cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT) as process:
            while code is None:
                try:
                    code = process.wait(silent)
                except subprocess.TimeoutExpired:
                    before, written = written, os.fstat(out.fileno()).st_size
                    if written == before:
                        process.kill()
                        break
                except BaseException:
                    process.kill()
                    raise
        out.seek(0)
        text = out.read().decode("utf-8", errors="replace")
    ran = re.search(r"^Ran (\d+) tests? in", text, re.MULTILINE)
    count, skipped = int(ran[1]) if ran else 0, len(_skipped(text))
    if code is None:
        return False, f"nothing came for {silent:g} seconds", text
    if code in (0, 5) and not count and not skipped:  # 5 since Python 3.12
        return False, "no test in it", text
    return code == 0, f"{count} tests" + (f", {skipped} skipped" if skipped else ""), text


def _skipped(text: str) -> list[str]:
    """Why each test was skipped that was."""
    return [reason for _, reason in re.findall(r" skipped (['\"])(.*)\1\r?$", text, re.MULTILINE)]


def run_python_files(files: list[str], *, root: Path = ROOT, verbose: bool = False, silent: float | None = SILENT) -> int:
    """Execute these test files one after another, and say at the end which failed and what was skipped."""
    if not files:
        print("No test file is like that.", file=sys.stderr)
        return 1
    failed, skipped = [], {}
    with tempfile.TemporaryDirectory(prefix="harness-checks-", ignore_cleanup_errors=True) as own:
        env = {name: value for name, value in os.environ.items() if name != "OPENROUTER_API_KEY"}
        # What a test keeps in none of its own folders is not to be among what the person has.
        env |= {"PYTHONPATH": build_pythonpath(root, env.get("PYTHONPATH")), "PYTHONIOENCODING": "utf-8",
                "HARNESS_HOME": str(Path(own) / "home"), "HARNESS_DATA": str(Path(own) / "data")}
        for file in files:
            print(f"{file} ... ", end="", flush=True)
            began = time.monotonic()
            passed, what, text = _run_file(file, env, root, silent)
            print(f"{'ok' if passed else 'FAILED'} ({what}, {time.monotonic() - began:.1f} s)", flush=True)
            if not passed:
                failed.append(file)
            if verbose or not passed:
                print(text, flush=True)
            for reason in _skipped(text):
                skipped[file, reason] = skipped.get((file, reason), 0) + 1
    if skipped:
        print("\nSkipped, so not checked here:")
        for (file, reason), count in skipped.items():
            print(f"  {file}: {count} ({reason})")
    print(f"\n{len(files) - len(failed)} of {len(files)} test files passed" + "".join(f"\n  FAILED {file}" for file in failed), flush=True)
    return 1 if failed else 0


def run_group(group: str, *, base: str = "origin/main", root: Path = ROOT, verbose: bool = False, match: Sequence[str] = (), shard: tuple[int, int] = (1, 1)) -> int:
    py = sys.executable
    base_env = dict(os.environ)
    base_env.pop("OPENROUTER_API_KEY", None)

    if group == "lint":
        return _run([py, "-m", "ruff", "check", "--isolated", "--select", "E9,F63,F7", "src", "tests", "tools"],
                    env=base_env, cwd=root)

    if group in PYTHON_TESTS:
        return run_python_files(chosen(python_test_files(group, root), match, shard), root=root, verbose=verbose, silent=None if group == "slow" else SILENT)

    if group == "js":
        files = chosen(js_test_files(root), match, shard)
        if not files:
            print("No JS test files found.", file=sys.stderr)
            return 1
        node = os.environ.get("HARNESS_TEST_NODE") or "node"
        env = {**base_env, "HARNESS_TEST_PYTHON": base_env.get("HARNESS_TEST_PYTHON") or py}
        return _run([node, "--test", *files], env=env, cwd=root)

    if group == "packages":
        env = {**base_env, "PYTHONPATH": build_pythonpath(root, base_env.get("PYTHONPATH"))}
        return _run([py, "tools/check.py", *CLEAN_PACKAGES], env=env, cwd=root)

    if group == "pr":
        return _run([py, "tools/release.py", "check-pr", "--base", base], env=base_env, cwd=root)

    print(f"Unknown check group: {group!r}. Available: {', '.join(ALL_GROUPS)}", file=sys.stderr)
    return 2


def describe_groups(root: Path = ROOT) -> dict[str, object]:
    return {
        "default_groups": list(DEFAULT_GROUPS),
        "all_groups": list(ALL_GROUPS),
        "clean_packages": list(CLEAN_PACKAGES),
        "js_tests": js_test_files(root),
        **{f"{group}_tests": python_test_files(group, root) for group in PYTHON_TESTS},
    }


def _shard(text: str) -> tuple[int, int]:
    found = re.fullmatch(r"(\d+)/(\d+)", text)
    if not found or not 1 <= int(found[1]) <= int(found[2]):
        raise argparse.ArgumentTypeError(f"{text!r} is no part such as 2/4")
    return int(found[1]), int(found[2])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run local or CI verification groups for The Harness.")
    parser.add_argument(
        "--only",
        nargs="+",
        choices=ALL_GROUPS,
        help=f"Run only the named check groups (default: {' '.join(DEFAULT_GROUPS)}).",
    )
    parser.add_argument("--match", nargs="+", default=[], metavar="NAME", help="Of the test files only those with such a name, e.g. 'test_world_*'.")
    parser.add_argument("--shard", type=_shard, default=(1, 1), metavar="I/N", help="Of the test files only the I-th of N parts.")
    parser.add_argument("--base", default="origin/main", help="Git base ref for `pr` change-note check.")
    parser.add_argument("--no-pr", action="store_true", help="Skip the `pr` group when running defaults.")
    parser.add_argument("-v", "--verbose", action="store_true", help="Show what each Python test file writes, and not only of one that fails.")
    parser.add_argument("--list", action="store_true", help="List the check groups with their test files and exit.")
    parser.add_argument("--json", action="store_true", help="Output JSON (with --list).")
    args = parser.parse_args(argv)

    if args.list:
        info = describe_groups(ROOT)
        if args.json:
            print(json.dumps(info, indent=2))
            return 0
        print("Default groups:", ", ".join(DEFAULT_GROUPS))
        print("  lint: ruff E9,F63,F7 on src, tests, tools")
        print(f"  packages: {len(CLEAN_PACKAGES)} clean packages via tools/check.py")
        print(f"  pr: tools/release.py check-pr --base {args.base}")
        for group in ("python", "terminal", "slow", "js"):
            files = chosen(info[f"{group}_tests"], args.match, args.shard)
            print(f"  {group}: {len(files)} test files", *files, sep="\n    ")
        return 0

    for stream in (sys.stdout, sys.stderr):  # what a test wrote may have characters that the encoding of a pipe on Windows has not
        stream.reconfigure(encoding="utf-8")
    groups = list(args.only) if args.only else [g for g in DEFAULT_GROUPS if not (args.no_pr and g == "pr")]
    failed = []
    for group in groups:
        print(f"\n=== [{group}] ===", flush=True)
        if run_group(group, base=args.base, root=ROOT, verbose=args.verbose, match=args.match, shard=args.shard) != 0:
            failed.append(group)
    if failed:
        print(f"\nCheck groups failed: {', '.join(failed)}", file=sys.stderr)
        return 1
    print(f"\nAll check groups passed: {', '.join(groups)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
