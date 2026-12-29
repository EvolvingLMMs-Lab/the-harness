"""That every test there is, is in the checks: `tools/dev_check.py` and the workflows that execute it."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from fnmatch import fnmatch
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import dev_check  # noqa: E402

# Tests that another test, or another check, executes.
ELSEWHERE = {
    "examples/*/tests/*": "tests/test_starter_examples.py",
}


def workflow(name: str) -> str:
    return (ROOT / ".github" / name).read_text(encoding="utf-8")


def job(name: str, text: str | None = None) -> str:
    """What the workflow of the checks says of one job."""
    found = re.search(rf"^  {re.escape(name)}:\n((?:    .*\n|\n|  #.*\n)*)", text or workflow("workflows/checks.yml"), re.MULTILINE)
    assert found, f"no job {name}"
    return found[1]


def tracked() -> list[str]:
    said = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT, capture_output=True, encoding="utf-8", check=True)
    return [file for file in said.stdout.splitlines() if (ROOT / file).is_file()]


class EveryTestTests(unittest.TestCase):
    def test_each_test_file_of_the_repository_is_in_exactly_one_group(self):
        groups = [file for group in dev_check.PYTHON_TESTS for file in dev_check.python_test_files(group)] + dev_check.js_test_files()
        self.assertEqual(sorted(groups), sorted(set(groups)), "a file is in two groups")
        there = [file for file in tracked() if fnmatch(file.rpartition("/")[2], "test_*.py") or file.endswith(".test.mjs")]
        there = [file for file in there if not any(fnmatch(file, pattern) for pattern in ELSEWHERE)]
        self.assertEqual(sorted(there), sorted(groups), "a test file is where no check looks for it")
        for executes in ELSEWHERE.values():
            self.assertIn(executes, groups)

    def test_a_new_file_is_in_a_check_by_where_it_is(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            new = {"python": ["packages/new/tests/test_new.py", "tests/test_new.py"], "terminal": ["tests/test_tui_new.py"],
                   "js": ["packages/app/ui/static/js/deep/new.test.mjs", "plugins/new/tests/new.test.mjs", "tests/new_browser.test.mjs"]}
            for file in [*new["python"], *new["terminal"], *new["js"], "tests/helpers.py", "plugins/new/node_modules/x/tests/x.test.mjs"]:
                (root / file).parent.mkdir(parents=True, exist_ok=True)
                (root / file).touch()
            self.assertEqual(dev_check.python_test_files("python", root), new["python"])
            self.assertEqual(dev_check.python_test_files("terminal", root), new["terminal"])
            self.assertEqual(dev_check.js_test_files(root), new["js"])

    def test_the_parts_together_are_all_files_once(self):
        files = dev_check.python_test_files()
        for parts in (1, 6, len(files) + 1):
            divided = [file for part in range(1, parts + 1) for file in dev_check.chosen(files, shard=(part, parts))]
            self.assertEqual(sorted(divided), files)

    def test_files_are_chosen_by_their_names(self):
        files = ["packages/mail/tests/test_mail.py", "tests/test_world_a.py", "tests/test_world_b.py", "tests/one_browser.test.mjs"]
        self.assertEqual(dev_check.chosen(files, ["test_world_*"]), files[1:3])
        self.assertEqual(dev_check.chosen(files, ["test_mail.py", "*_browser"]), [files[0], files[3]])
        self.assertEqual(dev_check.chosen(files, ["test_nothing"]), [])


class ExecutionTests(unittest.TestCase):
    """How the files are executed."""

    def executed(self, files: dict[str, str], **options) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for file, text in files.items():
                (root / file).parent.mkdir(parents=True, exist_ok=True)
                (root / file).write_text(text, encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(out):
                code = dev_check.run_python_files(dev_check.python_test_files("python", root), root=root, **options)
            return code, out.getvalue()

    @staticmethod
    def case(body: str) -> str:
        return "import os, sys, time, unittest\n\nclass T(unittest.TestCase):\n    def test_it(self):\n        " + body + "\n"

    def test_the_others_are_executed_after_one_that_fails_and_the_failure_is_named(self):
        code, said = self.executed({"tests/test_a.py": self.case("self.fail('this is why')"), "tests/test_b.py": self.case("pass")})
        self.assertEqual(code, 1)
        self.assertIn("this is why", said)
        self.assertRegex(said, r"tests/test_b\.py \.\.\. ok \(1 tests")
        self.assertRegex(said, r"1 of 2 test files passed\n  FAILED tests/test_a\.py")

    def test_what_a_failure_wrote_is_shown_where_the_output_has_not_its_characters(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "tests" / "test_a.py"
            file.parent.mkdir()
            file.write_text(self.case("self.fail('\u2500 \u4e2d\u6587')"), encoding="utf-8")
            said = subprocess.run([sys.executable, "-c", "import sys; from pathlib import Path; import dev_check; root = Path(sys.argv[1]); "
                                   "dev_check.ROOT = root; dev_check.python_test_files = lambda *_: ['tests/test_a.py']; sys.exit(dev_check.main(['--only', 'python']))", folder],
                                  env={**os.environ, "PYTHONPATH": str(ROOT / "tools"), "PYTHONIOENCODING": "cp1252"}, capture_output=True, check=False)
        self.assertEqual(said.returncode, 1, said.stderr)
        self.assertIn("\u2500 \u4e2d\u6587", said.stdout.decode("utf-8"))
        self.assertIn("0 of 1 test files passed", said.stdout.decode("utf-8"))

    def test_what_one_file_leaves_behind_is_not_there_for_the_next(self):
        code, said = self.executed({"tests/test_a.py": self.case("sys.left = os.environ['LEFT'] = 'x'"),
                                    "tests/test_b.py": self.case("self.assertFalse(hasattr(sys, 'left') or 'LEFT' in os.environ)")})
        self.assertEqual(code, 0, said)

    def test_a_package_finds_its_own_modules(self):
        code, said = self.executed({"packages/new/harness_new.py": "X = 1\n", "packages/new/tests/test_new.py": self.case("import harness_new")})
        self.assertEqual(code, 0, said)

    def test_a_skipped_test_is_said_with_its_reason(self):
        code, said = self.executed({"tests/test_a.py": self.case("self.skipTest('no such library here')")})
        self.assertEqual(code, 0, said)
        self.assertIn("tests/test_a.py: 1 (no such library here)", said)

    def test_a_file_with_no_test_and_a_name_with_no_file_are_failures(self):
        code, said = self.executed({"tests/test_a.py": "class Forgotten:\n    def test_it(self): pass\n"})
        self.assertEqual(code, 1)
        self.assertIn("no test in it", said)
        self.assertEqual(self.executed({})[0], 1)

    def test_a_file_that_hangs_is_a_failure_and_the_next_is_executed(self):
        code, said = self.executed({"tests/test_a.py": self.case("print('it began', flush=True); time.sleep(60)"), "tests/test_b.py": self.case("pass")}, silent=3)
        self.assertEqual(code, 1)
        self.assertRegex(said, r"tests/test_a\.py \.\.\. FAILED \(nothing came for 3 seconds")
        self.assertIn("it began", said)
        self.assertRegex(said, r"tests/test_b\.py \.\.\. ok")

    def test_one_that_is_only_slow_is_not_stopped(self):
        code, said = self.executed({"tests/test_a.py": self.case("[(print(n, flush=True), time.sleep(0.5)) for n in range(16)]")}, silent=3)
        self.assertEqual(code, 0, said)


class WorkflowTests(unittest.TestCase):
    """That the workflows execute all groups, with what the tests need to be there."""

    def test_each_group_is_executed(self):
        checks = workflow("workflows/checks.yml")
        for group in ("lint", "packages", "python", "js"):
            self.assertIn(f"python tools/dev_check.py --only {group}", checks)
        self.assertIn("tools/release.py check-pr", checks)
        self.assertIn("python tools/dev_check.py --only terminal", workflow("actions/terminal-check/action.yml"))
        self.assertIn("python tools/dev_check.py --only slow", workflow("workflows/nightly.yml"))
        self.assertEqual({"lint", "packages", "python", "js", "pr", "terminal", "slow"}, set(dev_check.ALL_GROUPS))

    def test_all_parts_of_the_python_tests_are_executed_on_linux_and_windows(self):
        said = job("python-tests")
        parts = re.findall(r'"(\d+)/(\d+)"', said)
        self.assertEqual(parts, [(str(one), str(len(parts))) for one in range(1, len(parts) + 1)])
        self.assertIn("os: [ubuntu-latest, windows-latest]", said)
        self.assertIn("fail-fast: false", said)
        self.assertIn("--shard ${{ matrix.part }}", said)

    def test_what_tests_are_skipped_without_is_installed(self):
        self.assertIn("HARNESS_DOCUMENTS_PYTHON=", job("python-tests"))
        self.assertIn("-r packages/dingtalk/requirements.txt", job("python-tests"))
        self.assertIn("HARNESS_TEST_CHROME:", job("js-tests"))
        self.assertIn("pywinpty==", workflow("actions/terminal-check/action.yml"))

    def test_the_rust_tests_are_executed(self):
        self.assertIn("cargo test --locked", job("rust-check"))

    def test_the_tests_of_the_documentation_site_are_executed(self):
        self.assertIn("deno task test\n", job("docs-check"))
        self.assertRegex(json.loads((ROOT / "docs/deno.json").read_text(encoding="utf-8"))["tasks"]["test"], r"^deno test .* tools/$")

    def test_the_required_check_is_that_all_parts_passed(self):
        said = job("lint-and-tests")
        self.assertIn("if: always()", said)
        for part in ("static", "python-tests", "js-tests"):
            self.assertRegex(said, rf"needs: \[.*\b{part}\b.*\]")
            self.assertIn(f"needs.{part}.result == 'success'", said)
        for name in ("terminal (ubuntu-latest)", "terminal (macos-latest)"):
            self.assertIn(f"name: {name}\n", workflow("workflows/checks.yml"))


class DevCheckTests(unittest.TestCase):
    def test_clean_packages_exist_with_manifests(self):
        self.assertGreaterEqual(len(dev_check.CLEAN_PACKAGES), 10)
        for name in dev_check.CLEAN_PACKAGES:
            manifest = ROOT / "packages" / name / "package.toml"
            self.assertTrue(manifest.is_file(), f"Missing manifest for clean package {name!r}: {manifest}")

    def test_build_pythonpath_uses_explicit_separator_and_deduplicates(self):
        root = Path("/repo")
        win_path = dev_check.build_pythonpath(root, existing=f"C:\\custom;{root / 'src'}", sep=";")
        parts = win_path.split(";")
        self.assertEqual(parts[0], str(root / "src"))
        self.assertIn(str(root / "packages/agent"), parts)
        self.assertIn("C:\\custom", parts)
        self.assertEqual(parts.count(str(root / "src")), 1)

    def test_list_json_exposes_all_groups(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(dev_check.main(["--list", "--json"]), 0)
        said = json.loads(out.getvalue())
        self.assertEqual(said["all_groups"], list(dev_check.ALL_GROUPS))
        self.assertIn("tests/test_dev_check.py", said["python_tests"])
        for group in ("terminal", "slow", "js"):
            self.assertTrue(said[f"{group}_tests"])


if __name__ == "__main__":
    unittest.main()
