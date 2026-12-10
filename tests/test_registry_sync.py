"""Contract and regression tests for `tools/release.py sync-registry` and registry CI wiring."""

import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import release  # noqa: E402


def _make_package(root: Path, name: str, *, version: str = "0.1.0", harness_req: str = ">=0.1.0,<2",
                  depends: dict[str, str] | None = None, module_code: str = "VALUE = 1\n",
                  test_code: str | None = None) -> Path:
    folder = root / name
    pkg_dir = folder / f"harness_{name.replace('-', '_')}"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    deps_line = ""
    if depends:
        inner = ", ".join(f'{k} = "{v}"' for k, v in depends.items())
        deps_line = f"depends = {{ {inner} }}\n"
    (folder / "package.toml").write_text(
        f'[package]\nname = "{name}"\nversion = "{version}"\nsummary = "Test {name}"\n'
        f'harness = "{harness_req}"\n{deps_line}',
        encoding="utf-8",
    )
    (folder / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    (pkg_dir / "__init__.py").write_text(module_code, encoding="utf-8")
    if test_code is not None:
        tdir = folder / "tests"
        tdir.mkdir(exist_ok=True)
        (tdir / f"test_{name.replace('-', '_')}.py").write_text(test_code, encoding="utf-8")
    return folder


class SyncRegistryTests(unittest.TestCase):
    def test_sync_publishes_clean_packages_skips_unchecked_and_is_idempotent(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_path = Path(tmp)
            pkgs = tmp_path / "packages"
            reg = tmp_path / "registry"
            pkgs.mkdir()
            reg.mkdir()

            _make_package(
                pkgs,
                "alpha",
                test_code=(
                    "import unittest\n"
                    "import harness_alpha\n"
                    "class T(unittest.TestCase):\n"
                    "    def test_ok(self):\n"
                    "        self.assertEqual(harness_alpha.VALUE, 1)\n"
                ),
            )
            _make_package(
                pkgs,
                "dirty-pkg",
                module_code="from harness.paths import home\n",
            )
            _make_package(
                pkgs,
                "future-pkg",
                harness_req=">=99.0.0,<100",
            )

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = release.main(["sync-registry", "--root", str(pkgs), "--registry", str(reg), "--json"])
            self.assertEqual(rc, 0, buf.getvalue())
            report = json.loads(buf.getvalue())
            self.assertEqual([item["name"] for item in report["published"]], ["alpha"])
            self.assertEqual(report["failed"], [])
            skipped = {item["name"]: item["reason"] for item in report["skipped"]}
            self.assertEqual(skipped["dirty-pkg"], "check_failed")
            self.assertEqual(skipped["future-pkg"], "incompatible_harness")

            index = json.loads((reg / "index.json").read_text(encoding="utf-8"))
            self.assertIn("alpha", index["packages"])
            self.assertEqual(index["packages"]["alpha"]["latest"], "0.1.0")
            self.assertTrue((reg / index["packages"]["alpha"]["versions"]["0.1.0"]["file"]).is_file())

            # Second run is a clean idempotent no-op.
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = release.main(["sync-registry", "--root", str(pkgs), "--registry", str(reg), "--json"])
            self.assertEqual(rc2, 0)
            report2 = json.loads(buf2.getvalue())
            self.assertEqual(report2["published"], [])
            skipped2 = {item["name"]: item["reason"] for item in report2["skipped"]}
            self.assertEqual(skipped2["alpha"], "already_published")

    def test_sync_orders_interdependent_packages_topologically(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_path = Path(tmp)
            pkgs = tmp_path / "packages"
            reg = tmp_path / "registry"
            pkgs.mkdir()
            reg.mkdir()

            # Alphabetically "alpha" < "zeta", but alpha depends on zeta ^0.2.
            _make_package(pkgs, "zeta", version="0.2.0")
            _make_package(
                pkgs,
                "alpha",
                version="0.1.0",
                depends={"zeta": "^0.2"},
                test_code=(
                    "import unittest\n"
                    "import harness_alpha\n"
                    "class T(unittest.TestCase):\n"
                    "    def test_ok(self):\n"
                    "        self.assertEqual(harness_alpha.VALUE, 1)\n"
                ),
            )

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = release.main(["sync-registry", "--root", str(pkgs), "--registry", str(reg), "--json"])
            self.assertEqual(rc, 0, buf.getvalue())
            report = json.loads(buf.getvalue())
            self.assertEqual(report["failed"], [])
            self.assertEqual([item["name"] for item in report["published"]], ["zeta", "alpha"])

            index = json.loads((reg / "index.json").read_text(encoding="utf-8"))
            self.assertEqual(index["packages"]["zeta"]["latest"], "0.2.0")
            self.assertEqual(index["packages"]["alpha"]["latest"], "0.1.0")

    def test_sync_fails_atomically_without_polluting_registry_when_later_package_fails(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_path = Path(tmp)
            pkgs = tmp_path / "packages"
            reg = tmp_path / "registry"
            pkgs.mkdir()
            reg.mkdir()

            subprocess.run(["git", "init", "-q"], cwd=reg, check=True)
            subprocess.run(["git", "config", "user.name", "Test Bot"], cwd=reg, check=True)
            subprocess.run(["git", "config", "user.email", "bot@example.com"], cwd=reg, check=True)
            (reg / ".gitkeep").write_text("", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=reg, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=reg, check=True)
            before_head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=reg, text=True).strip()

            _make_package(pkgs, "alpha", version="0.1.0")
            _make_package(
                pkgs,
                "broken-test",
                test_code=(
                    "import unittest\n"
                    "class T(unittest.TestCase):\n"
                    "    def test_fail(self):\n"
                    "        self.fail('boom')\n"
                ),
            )

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = release.main(
                    ["sync-registry", "--root", str(pkgs), "--registry", str(reg), "--commit", "--json"]
                )
            self.assertEqual(rc, 1)
            report = json.loads(buf.getvalue())
            self.assertEqual(report["published"], [])
            self.assertEqual([item["name"] for item in report["failed"]], ["broken-test"])
            self.assertFalse((reg / "alpha").exists())
            self.assertFalse((reg / "index.json").exists())
            after_head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=reg, text=True).strip()
            self.assertEqual(after_head, before_head)
            status = subprocess.check_output(["git", "status", "--porcelain"], cwd=reg, text=True).strip()
            self.assertEqual(status, "")

    def test_sync_fails_on_invalid_manifest(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_path = Path(tmp)
            pkgs = tmp_path / "packages"
            reg = tmp_path / "registry"
            bad = pkgs / "bad-manifest"
            bad.mkdir(parents=True)
            reg.mkdir()
            (bad / "package.toml").write_text('[package]\nname = "bad-manifest"\nversion = "not-semver"\n',
                                             encoding="utf-8")

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = release.main(["sync-registry", "--root", str(pkgs), "--registry", str(reg), "--json"])
            self.assertEqual(rc, 1)
            report = json.loads(buf.getvalue())
            self.assertEqual(report["published"], [])
            self.assertEqual([item["name"] for item in report["failed"]], ["bad-manifest"])
            self.assertFalse((reg / "index.json").exists())

    def test_workflows_wire_registry_sync_into_docs_deploy(self):
        registry_wf = (ROOT / ".github" / "workflows" / "registry.yml").read_text(encoding="utf-8")
        docs_wf = (ROOT / ".github" / "workflows" / "docs.yml").read_text(encoding="utf-8")
        self.assertIn("name: registry", registry_wf)
        self.assertIn("sync-registry", registry_wf)
        self.assertIn("python -m pip install -e harness", registry_wf)
        self.assertIn("actions: write", registry_wf)
        self.assertIn("gh workflow run docs.yml", registry_wf)
        self.assertNotIn("--no-deps", registry_wf)
        self.assertNotIn("workflow_run:", registry_wf)
        self.assertIn("workflows: [release]", docs_wf)
        self.assertNotIn("workflows: [release, registry]", docs_wf)
        self.assertIn("workflow_dispatch:", docs_wf)


if __name__ == "__main__":
    unittest.main()
