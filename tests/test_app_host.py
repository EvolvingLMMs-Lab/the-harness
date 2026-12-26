"""The app package's part of the session host: its pages and typefaces, and the changes of a place; `harness app` prints
the address and opens no browser."""
import io
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
from unittest import TestCase, mock

import helpers  # noqa: F401  (source paths)
import sys

sys.path.insert(0, str(helpers.ROOT / "packages" / "app"))

from harness.sdk import Problem  # noqa: E402
from harness_app import cli, host  # noqa: E402


def server_with(identities, lives=None):
    service = SimpleNamespace(life=lambda identity: (lives or {})[identity])
    return SimpleNamespace(background={"agent": service}, identities=identities)


class AppHostSdkBoundaryTests(TestCase):
    def test_the_app_imports_the_core_only_through_the_sdk(self):
        from tools import check as package_check

        packages = package_check.packages_in(helpers.ROOT / "packages")
        problems = package_check.check(packages["app"], packages)
        core_imports = [problem for problem in problems if "; a package imports the harness only through harness.sdk" in problem]
        self.assertEqual(core_imports, [], "\n".join(core_imports))


class AppHostTests(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.folder.name)
        self.identity = self.root / "agents" / "default"
        self.identity.mkdir(parents=True)
        (self.identity / "SOUL.md").write_text("Keep it short.\n", encoding="utf-8")
        rows = [{"id": "default", "name": "Yu", "folder": str(self.identity), "current": True}]
        self.agent = mock.patch.object(host, "_agent", lambda name: (lambda server, body: rows) if name == "identities" else None)
        self.agent.start()

    def tearDown(self):
        self.agent.stop()
        self.folder.cleanup()

    def test_the_page_is_the_app(self):
        self.assertEqual(host.pages, {"/": "index.html"})
        for page in host.pages.values():
            self.assertTrue((host.STATIC / page).is_file())

    def test_the_typefaces_are_plain_static_files(self):
        """Every typeface a stylesheet of the page declares is a file the host serves: beside
        the stylesheet, never at a site's root (/archive-fonts/, which the host answers 404)."""
        import re

        declared = []
        for sheet in ("archive/archive.css", "tokens.css", "app.css"):
            path = host.STATIC / sheet
            css = path.read_text(encoding="utf-8")
            for face in re.findall(r"@font-face\s*{[^}]*}", css):
                for url in re.findall(r"url\('([^']+)'\)", face):
                    self.assertFalse(url.startswith("/"), url)
                    self.assertTrue((path.parent / url).is_file(), url)
                    declared.append(Path(url).stem)
        for face in ("inter-400", "jetbrains-mono-400", "space-grotesk-500"):
            self.assertIn(face, declared)
        self.assertNotIn("font", host.api)

    def test_the_shell_is_found_where_the_windows_installer_puts_it(self):
        from harness_app import shell

        exe = self.root / "The Harness" / "the-harness.exe"
        exe.parent.mkdir()
        exe.write_bytes(b"")
        with mock.patch.object(shell.sys, "platform", "win32"), mock.patch.object(shell.shutil, "which", return_value=None),                 mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.root)}):
            os.environ.pop("HARNESS_APP_SHELL", None)
            self.assertEqual(shell.find(), exe)

    def test_a_workspace_shows_its_changes_and_files_and_a_disconnected_one_shows_none(self):
        project = self.root / "project"
        project.mkdir()
        (project / "parser.py").write_text("def parse(text):\n    raise ValueError\n", encoding="utf-8")
        for args in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]):
            subprocess.run(["git", "-C", str(project), *args], check=True, capture_output=True)
        (project / "parser.py").write_text("def parse(text):\n    return []\n", encoding="utf-8")
        rows = [{"workspace": f"/App/terminal/{state}", "place": {"folder": str(project)}, "title": "parser", "state": state}
                for state in ("connected", "disconnected")]
        life = SimpleNamespace(world_terminal=SimpleNamespace(rows=lambda: rows))
        server = server_with([], {"default": life})
        changed = host.place_changes(server, {"identity": "default", "workspace": "/App/terminal/connected"})
        self.assertEqual(changed["folder"], "project")
        self.assertIn("+    return []", changed["files"][0]["diff"])
        self.assertEqual([f["name"] for f in host.place_tree(server, {"identity": "default", "workspace": "/App/terminal/connected"})["entries"]], ["parser.py"])
        self.assertIsNone(host.place_tree(server, {"identity": "default", "workspace": "/App/terminal/disconnected"})["folder"])
        with self.assertRaisesRegex(Problem, "disconnected"):  # a terminal there does not open somewhere else instead
            host.terminal(server, {"action": "open", "identity": "default", "workspace": "/App/terminal/disconnected"})

    def test_harness_app_prints_the_address_and_opens_no_browser(self):
        fake = SimpleNamespace(page=lambda: "http://127.0.0.1:8780/?token=key")
        out = io.StringIO()
        with mock.patch("harness.host.Host.connect", return_value=fake), \
                mock.patch.dict(os.environ, {"HARNESS_APP_SHELL": str(self.root / "missing.exe")}), \
                mock.patch("webbrowser.open") as browser, mock.patch("sys.stdout", out), mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(cli.app([]), 0)
        self.assertEqual(out.getvalue().strip(), "http://127.0.0.1:8780/?token=key")
        browser.assert_not_called()

    def test_the_package_manifest_loads(self):
        from harness.packages.manifest import load

        package = load(helpers.ROOT / "packages" / "app")
        self.assertEqual(package.provides["host"], ("harness_app.host",))
        self.assertEqual(set(package.provides["commands"]), {"app"})
        self.assertIn("pages", package.provides)
