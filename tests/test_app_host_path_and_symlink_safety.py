"""Regression tests for path containment, Windows drive-relative escapes, UNC blocking, and symlink handling in harness_app.host."""

from __future__ import annotations

from contextlib import chdir
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from harness_app import host as app_host


class AppHostPathAndSymlinkSafetyTests(unittest.TestCase):
    def test_markdown_media_prefers_artifacts_then_exact_project_root(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            project = root / "project"
            project.mkdir()
            artifacts = root / "artifacts"
            artifacts.mkdir()
            with (
                patch.object(app_host, "_artifacts_dir", return_value=artifacts),
                patch.object(app_host, "_place_folder", return_value=project),
            ):
                for name in ("root.png", "clip.mp4"):
                    query = {"identity": "default", "chat": "main", "name": name, "raw": "1"}
                    media = {**query, "project_fallback": "1"}
                    (project / name).write_bytes(b"project")
                    with self.assertRaises(ValueError):
                        app_host.artifact(None, query)
                    with self.assertRaises(ValueError):
                        app_host.artifact(None, {**media, "raw": "0"})
                    self.assertEqual(app_host.artifact(None, media)[0], b"project")
                    (artifacts / name).write_bytes(b"artifact")
                    self.assertEqual(app_host.artifact(None, media)[0], b"artifact")

                if os.name != "nt":
                    (project / "link.png").symlink_to(artifacts / "root.png")
                    (project / "blocked.png").write_bytes(b"project")
                    (artifacts / "blocked.png").symlink_to(project / "root.png")
                    for name in ("link.png", "blocked.png"):
                        with self.assertRaises(ValueError):
                            app_host.artifact(None, {**media, "name": name})

                (project / "docs").mkdir()
                (project / "docs" / "nested.png").write_bytes(b"nested")
                (project / "report.md").write_text("report", encoding="utf-8")
                for name in ("missing.png", "nested.png", "report.md", "../root.png"):
                    with self.assertRaises(ValueError):
                        app_host.artifact(None, {**media, "name": name})

    def test_artifacts_dir_rejects_drive_relative_and_traversal_chat_ids(self):
        with tempfile.TemporaryDirectory() as td:
            row = {"folder": td}
            for bad_chat in ("C:escaped", "D:foo", "..", ".", "a/b", "a\\b", "foo:bar", "a\x00b"):
                with self.assertRaises(ValueError, msg=f"chat={bad_chat!r} must be rejected"):
                    app_host._artifacts_dir_from_row(row, bad_chat)
            ok = app_host._artifacts_dir_from_row(row, "main")
            self.assertEqual(ok, (Path(td) / "sessions" / "main" / "artifacts").resolve())

    def test_skill_rejects_parent_dotdot_and_drive_relative_names(self):
        with tempfile.TemporaryDirectory() as td:
            ident_dir = Path(td)
            (ident_dir / "SOUL.md").write_text("private soul", encoding="utf-8")
            good_skill = ident_dir / "skills" / "demo"
            good_skill.mkdir(parents=True)
            (good_skill / "SKILL.md").write_text("# Demo", encoding="utf-8")

            with patch.object(app_host, "_identity_row", return_value={"id": "default", "folder": str(ident_dir)}):
                for bad in ("..", ".", "a/b", "a\\b", "C:demo", "demo\x00"):
                    with self.assertRaises(ValueError, msg=f"skill name={bad!r} must be rejected"):
                        app_host.skill(None, {"identity": "default", "name": bad})
                got = app_host.skill(None, {"identity": "default", "name": "demo"})
                self.assertEqual(got["name"], "demo")
                self.assertEqual([f["name"] for f in got["files"]], ["SKILL.md"])

    def test_open_path_rejects_raw_unc_and_nul_paths(self):
        for bad in (r"\\attacker\share\payload.exe", "//attacker/share/payload.exe", "%2f%2fattacker/share/x", "foo\x00bar"):
            with self.assertRaises(ValueError, msg=f"open_path({bad!r}) must be rejected"):
                app_host.open_path(None, {"path": bad})

    def test_place_search_skips_symlinks_and_place_changes_handles_untracked_external_symlink(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            outside = root / "outside"
            outside.mkdir()
            (outside / "secret.txt").write_text("do not leak", encoding="utf-8")

            proj = root / "proj"
            proj.mkdir()
            (proj / "README.md").write_text("hello\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=str(proj), check=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(proj), check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=str(proj), check=True)
            subprocess.run(["git", "add", "README.md"], cwd=str(proj), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(proj), check=True)

            dir_link = proj / "ext_dir"
            file_link = proj / "ext_file.txt"
            broken_link = proj / "broken.txt"
            try:
                os.symlink(str(outside), str(dir_link), target_is_directory=True)
                os.symlink(str(outside / "secret.txt"), str(file_link))
                os.symlink(str(outside / "missing.txt"), str(broken_link))
            except (OSError, NotImplementedError):
                self.skipTest("symlinks unavailable in this environment")

            with (
                patch.object(app_host, "_identity_row", return_value={"id": "default", "folder": str(root)}),
                patch.object(app_host, "_place_ssh", return_value=None),
                patch.object(app_host, "_place_folder", return_value=proj),
                patch.object(app_host, "_life", return_value=None),
            ):
                # place() must not crash on broken symlink
                listed = app_host.place(None, {"identity": "default"})
                self.assertIn("README.md", [f["name"] for f in listed["files"]])

                # place_search() must not follow directory symlinks outside root
                searched = app_host.place_search(None, {"identity": "default", "q": ""})
                paths = [m["path"] for m in searched["matches"]]
                self.assertIn("README.md", paths)
                self.assertFalse(any("secret.txt" in p for p in paths), f"symlink leaked external file: {paths}")

                # place_changes() must not fail with ValueError on untracked external symlinks
                changes = app_host.place_changes(None, {"identity": "default"})
                self.assertIsInstance(changes["files"], list)
                for row in changes["files"]:
                    self.assertNotIn("do not leak", row.get("diff") or "")

    def test_place_endpoints_guard_symlinks_and_stat_errors_without_os_symlink_privilege(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj = root / "proj"
            proj.mkdir()
            (proj / "ok.txt").write_text("hello", encoding="utf-8")
            (proj / "link_dir").mkdir()
            (proj / "link_dir" / "secret.txt").write_text("secret", encoding="utf-8")
            (proj / "broken.txt").write_text("x", encoding="utf-8")

            orig_is_symlink = Path.is_symlink
            orig_stat = Path.stat

            def fake_is_symlink(p):
                if p.name == "link_dir":
                    return True
                return orig_is_symlink(p)

            def fake_stat(p, *a, **kw):
                if p.name == "broken.txt" and kw.get("follow_symlinks", True):
                    raise FileNotFoundError("broken symlink")
                return orig_stat(p, *a, **kw)

            with (
                patch.object(app_host, "_identity_row", return_value={"id": "default", "folder": str(root)}),
                patch.object(app_host, "_place_ssh", return_value=None),
                patch.object(app_host, "_place_folder", return_value=proj),
                patch.object(app_host, "_life", return_value=None),
                patch.object(Path, "is_symlink", fake_is_symlink),
                patch.object(Path, "stat", fake_stat),
            ):
                listed = app_host.place(None, {"identity": "default"})
                names = [f["name"] for f in listed["files"]]
                self.assertIn("ok.txt", names)
                self.assertNotIn("broken.txt", names)

                searched = app_host.place_search(None, {"identity": "default", "q": ""})
                paths = [m["path"] for m in searched["matches"]]
                self.assertIn("ok.txt", paths)
                self.assertFalse(any("secret.txt" in p for p in paths))

                with patch.object(app_host, "_git_status_map", return_value={"../escape": "??", "link_dir": "??"}):
                    changes = app_host.place_changes(None, {"identity": "default"})
                    self.assertEqual(len(changes["files"]), 2)
                    for row in changes["files"]:
                        self.assertEqual(row["diff"], "")


class AppHostRevealTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.folder = Path(workspace.name).resolve()
        self.document = self.folder / "论文, notes #1.txt"
        self.document.touch()
        self.popen = self.enterContext(patch.object(app_host.subprocess, "Popen"))
        self.run = self.enterContext(patch.object(app_host.subprocess, "run"))

    def test_reveal_on_macos_uses_validated_path(self):
        with (
            patch.object(app_host, "os", SimpleNamespace(name="posix")),
            patch.object(app_host.sys, "platform", "darwin"),
        ):
            result = app_host.open_path(None, {"path": str(self.document), "reveal": True})

        self.assertEqual(result, {"ok": True, "opened_with": "file_manager"})
        self.assertEqual(self.popen.call_args.args[0], ["open", "-R", str(self.document)])
        self.run.assert_not_called()

    def test_reveal_on_windows_selects_files_and_opens_folders(self):
        windows_root = self.folder / "Windows"
        explorer = windows_root / "explorer.exe"
        windows = SimpleNamespace(name="nt", environ={"SystemRoot": str(windows_root)}, startfile=Mock())
        for path, switch in ((self.document, "/select,"), (self.folder, "")):
            with self.subTest(path=path), patch.object(app_host, "os", windows):
                result = app_host.open_path(None, {"path": str(path), "reveal": True})

                self.assertEqual(result, {"ok": True, "opened_with": "file_manager"})
                self.assertEqual(self.popen.call_args.args[0], f'"{explorer}" {switch}"{path}"')
                self.assertEqual(self.popen.call_args.kwargs["executable"], str(explorer))
        windows.startfile.assert_not_called()
        self.run.assert_not_called()

    def test_reveal_on_linux_uses_file_manager_show_items(self):
        with (
            patch.object(app_host, "os", SimpleNamespace(name="posix")),
            patch.object(app_host.sys, "platform", "linux"),
        ):
            result = app_host.open_path(None, {"path": str(self.document), "reveal": True})

        self.assertEqual(result, {"ok": True, "opened_with": "file_manager"})
        command = self.run.call_args.args[0]
        self.assertEqual(command, [
            "gdbus", "call", "--session", "--dest", "org.freedesktop.FileManager1",
            "--object-path", "/org/freedesktop/FileManager1", "--method",
            "org.freedesktop.FileManager1.ShowItems", f"['{self.document.as_uri()}']", "''",
        ])
        self.assertTrue(self.run.call_args.kwargs["check"])
        self.popen.assert_not_called()

    def test_reveal_on_linux_falls_back_to_folder(self):
        errors = (
            FileNotFoundError("gdbus"),
            subprocess.CalledProcessError(1, "gdbus"),
            subprocess.TimeoutExpired("gdbus", 3),
        )
        with (
            patch.object(app_host, "os", SimpleNamespace(name="posix")),
            patch.object(app_host.sys, "platform", "linux"),
        ):
            for error in errors:
                for path in (self.document, self.folder):
                    with self.subTest(error=error, path=path):
                        self.run.side_effect = error
                        result = app_host.open_path(None, {"path": str(path), "reveal": True})

                        self.assertEqual(result, {"ok": True, "opened_with": "file_manager"})
                        self.assertEqual(self.popen.call_args.args[0], ["xdg-open", str(self.folder)])

    def test_open_still_uses_default_application_or_editor(self):
        with (
            patch.object(app_host, "os", SimpleNamespace(name="posix")),
            patch.object(app_host.sys, "platform", "darwin"),
            patch.object(app_host.shutil, "which", return_value="/editor/code"),
        ):
            for reveal in ({}, {"reveal": False}):
                with self.subTest(reveal=reveal):
                    body = {"path": str(self.document), **reveal}
                    self.assertEqual(app_host.open_path(None, body)["opened_with"], "system")
                    self.assertEqual(self.popen.call_args.args[0], ["open", str(self.document)])
                    body["editor"] = "code"
                    self.assertEqual(app_host.open_path(None, body)["opened_with"], "code")
                    self.assertEqual(self.popen.call_args.args[0], ["/editor/code", str(self.document)])
                    body["reveal"] = True
                    self.assertEqual(app_host.open_path(None, body)["opened_with"], "file_manager")
                    self.assertEqual(self.popen.call_args.args[0], ["open", "-R", str(self.document)])
        self.run.assert_not_called()

    def test_reveal_resolves_contextual_relative_paths_within_the_project(self):
        project = self.folder / "project"
        docs = project / "docs"
        docs.mkdir(parents=True)
        for name in ("report.txt", "missing-here.txt"):
            (self.folder / name).touch()
        document = docs / "report.txt"
        document.touch()
        context = {"identity": "default", "chat": "main", "base_dir": "docs"}

        with (
            chdir(self.folder),
            patch.object(app_host, "_identity_row", return_value={"id": "default"}),
            patch.object(app_host, "_authorized_local_roots", return_value=(project, [])),
            patch.object(app_host, "os", SimpleNamespace(name="posix")),
            patch.object(app_host.sys, "platform", "darwin"),
        ):
            app_host.open_path(None, {**context, "path": "report.txt", "reveal": True})
            self.assertEqual(self.popen.call_args.args[0], ["open", "-R", str(document)])
            app_host.open_path(None, {**context, "path": "report.txt"})
            self.assertEqual(self.popen.call_args.args[0], ["open", str(self.folder / "report.txt")])
            self.popen.reset_mock()
            with self.assertRaises(ValueError):
                app_host.open_path(None, {**context, "path": "missing-here.txt", "reveal": True})
            self.popen.assert_not_called()

    def test_reveal_rejects_invalid_paths_before_launch(self):
        for path in (
            "bad\x00name", "//other-host/share", "%2f%2fother-host/share", "file://other-host/name",
            "file://localhost//other-host/name", "file:///bad%00name", str(self.folder / "missing"),
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                app_host.open_path(None, {"path": path, "reveal": True})
        self.run.assert_not_called()
        self.popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
