"""The app package's part of the session host: its pages and typefaces, an identity's persona
files (only those) and a place chat's changes; `harness app` prints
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

from harness_app import cli, host  # noqa: E402


def server_with(identities, lives=None):
    def _telemetry(op, **kwargs):
        ident = kwargs.get("identity")
        life = (lives or {}).get(ident)
        if life is None:
            return None
        if op == "places":
            return {
                pid: dict(getattr(pobj, "row", None) or {})
                for pid, pobj in (getattr(life, "places", None) or {}).items()
            }
        if op == "chat_meta":
            return dict(life.chats.meta(kwargs.get("chat")) or {})
        return None

    return SimpleNamespace(telemetry_providers={"agent": _telemetry}, identities=identities)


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
        self.rows = [{"id": "default", "name": "Yu", "folder": str(self.identity), "current": True}]

    def tearDown(self):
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

    def test_persona_reads_and_writes_only_the_persona_files(self):
        server = server_with(self.rows)
        found = host.persona(server, {"identity": "default"})
        self.assertEqual([f["name"] for f in found["files"]], list(host.PERSONA))
        self.assertEqual(found["files"][1]["text"], "Keep it short.\n")
        host.persona(server, {"identity": "default", "file": "USER.md", "text": "Hikes on weekends.\n"})
        self.assertEqual((self.identity / "USER.md").read_text(encoding="utf-8"), "Hikes on weekends.\n")
        with self.assertRaises(ValueError):
            host.persona(server, {"identity": "default", "file": "identity.json", "text": "{}"})
        with self.assertRaises(ValueError):
            host.persona(server, {"identity": "nobody"})

    def test_a_folder_place_shows_its_changes_and_files_and_a_space_shows_none(self):
        project = self.root / "project"
        project.mkdir()
        (project / "parser.py").write_text("def parse(text):\n    raise ValueError\n", encoding="utf-8")
        for args in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]):
            subprocess.run(["git", "-C", str(project), *args], check=True, capture_output=True)
        (project / "parser.py").write_text("def parse(text):\n    return []\n", encoding="utf-8")
        metas = {"place-project": {"kind": "place", "place": "project"}, "place-qq": {"kind": "place", "place": "qq"}}
        places = {"project": SimpleNamespace(kind="folder", row={"kind": "folder", "folder": str(project)}),
                  "qq": SimpleNamespace(kind="space", row={"kind": "space", "address": "ws://x"}, folder=str(self.identity))}
        life = SimpleNamespace(chats=SimpleNamespace(meta=lambda chat: metas.get(chat, {"kind": "main"})), places=places)
        server = server_with(self.rows, {"default": life})
        found = host.place(server, {"identity": "default", "chat": "place-project"})
        self.assertEqual(found["folder"], "project")
        self.assertIn("+    return []", found["diff"])
        self.assertEqual([f["name"] for f in found["files"]], ["parser.py"])
        self.assertEqual(host.place(server, {"identity": "default", "chat": "place-qq"})["folder"], None)

    def test_a_chat_in_an_isolated_copy_shows_the_copy_and_open_folder_lists_folders(self):
        from harness.problems import Problem

        project, copy = self.root / "project", self.root / "copy"
        for folder, text in ((project, "old\n"), (copy, "new\n")):
            folder.mkdir()
            (folder / "notes.txt").write_text(text, encoding="utf-8")
        (project / ".git").mkdir()
        (self.root / ".hidden").mkdir()
        metas = {"chat-1": {"kind": "new", "place": "project", "copy": {"folder": str(copy)}}}
        places = {"project": SimpleNamespace(kind="folder", row={"kind": "folder", "folder": str(project)})}
        life = SimpleNamespace(chats=SimpleNamespace(meta=lambda chat: metas.get(chat, {"kind": "main"})), places=places)
        # the files and changes on the right are those of the copy the chat works in
        self.assertEqual(host.place(server_with(self.rows, {"default": life}), {"identity": "default", "chat": "chat-1"})["folder"], "copy")
        # "Open folder": the folders inside one, without the hidden ones, and where a repository starts
        found = host.folders(None, {"path": [str(self.root)]})
        self.assertEqual([(row["name"], row["git"]) for row in found["folders"]], [("agents", False), ("copy", False), ("project", True)])
        self.assertEqual((found["path"], found["parent"]), (str(self.root.resolve()), str(self.root.resolve().parent)))
        self.assertTrue(host.folders(None, {})["path"])  # without a path: the home folder
        with self.assertRaises(Problem) as missing:
            host.folders(None, {"path": str(self.root / "nowhere")})
        self.assertEqual(missing.exception.code, "no_folder")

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
