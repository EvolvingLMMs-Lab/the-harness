"""Regression & contract tests for inline video artifacts, HTTP Range 206, and smart confined file link resolution."""
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
import tempfile
import threading
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen


_SAMPLE_MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41" + b"\x00" * 64
_SAMPLE_WEBM = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01\x42\xf7\x81\x01" + b"\x00" * 48


class TestVideoArtifactsAndRange(unittest.TestCase):
    def test_http_handler_answer_supports_range_206_and_416_for_binary_api_responses(self):
        from harness.host.http import Handler

        payload = _SAMPLE_MP4

        class MiniHandler(Handler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self._answer((payload, "video/mp4", [("X-Content-Type-Options", "nosniff")]))

        server = ThreadingHTTPServer(("127.0.0.1", 0), MiniHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            # Full 200 advertises Accept-Ranges: bytes
            with urlopen(f"http://127.0.0.1:{port}/video") as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.headers.get("Accept-Ranges"), "bytes")
                self.assertEqual(resp.headers.get("Content-Type"), "video/mp4")
                self.assertEqual(resp.read(), payload)

            # Byte range returns 206 Partial Content with exact slice
            req = Request(f"http://127.0.0.1:{port}/video", headers={"Range": "bytes=0-15"})
            with urlopen(req) as resp:
                self.assertEqual(resp.status, 206)
                self.assertEqual(resp.headers.get("Accept-Ranges"), "bytes")
                self.assertEqual(resp.headers.get("Content-Range"), f"bytes 0-15/{len(payload)}")
                self.assertEqual(resp.read(), payload[:16])

            # Out-of-bounds range returns 416
            bad_req = Request(f"http://127.0.0.1:{port}/video", headers={"Range": f"bytes={len(payload) + 10}-"})
            with self.assertRaises(HTTPError) as ctx:
                urlopen(bad_req)
            self.assertEqual(ctx.exception.code, 416)
        finally:
            server.shutdown()
            server.server_close()


class TestPlaceFileAndLinkResolution(unittest.TestCase):
    def _make_env(self, root: Path):
        project = root / "my-repo"
        (project / "docs").mkdir(parents=True)
        (project / "src" / "pkg").mkdir(parents=True)
        (project / "nested" / "pieces" / "cover").mkdir(parents=True)
        (project / "a").mkdir(parents=True)
        (project / "b").mkdir(parents=True)

        (project / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
        (project / "docs" / "TESTING.md").write_text("# Testing\n", encoding="utf-8")
        (project / "docs" / "my guide.md").write_text("# Guide\n", encoding="utf-8")
        (project / "src" / "pkg" / "app.py").write_text("print('hi')\n", encoding="utf-8")
        (project / "nested" / "pieces" / "cover" / "cover.js").write_text("// cover\n", encoding="utf-8")
        (project / "a" / "dup.txt").write_text("a\n", encoding="utf-8")
        (project / "b" / "dup.txt").write_text("b\n", encoding="utf-8")

        ws = root / "agent_dir" / "workspace"
        (ws / "notes").mkdir(parents=True)
        (ws / "notes" / "memo.md").write_text("# Memo\n", encoding="utf-8")

        sibling = root / "homepage"
        (sibling / "building-autonomous-agents" / "pieces" / "cover").mkdir(parents=True)
        (sibling / "building-autonomous-agents" / "pieces" / "cover" / "hero.js").write_text("// hero\n", encoding="utf-8")
        (sibling / "README.md").write_text("# Homepage\n", encoding="utf-8")

        outside = root / "outside_secret.txt"
        outside.write_text("external\n", encoding="utf-8")

        ident_obj = SimpleNamespace(
            id="neon",
            directory=root / "agent_dir",
            workspace_dir=lambda create=False: ws,
        )
        rows = [{"workspace": name, "place": {"folder": str(folder)}, "title": name, "state": "connected"}
                for name, folder in (("p-main", project), ("p-home", sibling))]
        life = SimpleNamespace(
            identity=ident_obj,
            world_terminal=SimpleNamespace(rows=lambda: rows),
        )
        srv = SimpleNamespace(background={})
        return {
            "srv": srv,
            "life": life,
            "identity_row": {"id": "neon", "folder": str(root / "agent_dir")},
            "project": project,
            "ws": ws,
            "sibling": sibling,
            "outside": outside,
        }

    def test_relative_doc_workspace_suffix_sibling_and_security_boundaries(self):
        from harness.sdk import Problem
        from harness_app import host as app_host

        with tempfile.TemporaryDirectory() as tmp:
            env = self._make_env(Path(tmp))
            srv = env["srv"]
            with (
                mock.patch.object(app_host, "_identity_row", return_value=env["identity_row"]),
                mock.patch.object(app_host, "_life", return_value=env["life"]),
            ):
                # 1. Direct relative + line suffix + URL-encoded space
                r1 = app_host.place_file(srv, {"identity": "neon", "workspace": "p-main", "path": "./src/pkg/app.py:42"})
                self.assertEqual(r1["path"], "src/pkg/app.py")
                r1b = app_host.place_file(srv, {"identity": "neon", "workspace": "p-main", "path": "docs/my%20guide.md#L1-L2"})
                self.assertEqual(r1b["path"], "docs/my guide.md")

                # 2. Doc-relative resolution via base_dir (`../AGENTS.md` from `docs/TESTING.md`)
                r2 = app_host.place_file(srv, {"identity": "neon", "workspace": "p-main", "path": "../AGENTS.md", "base_dir": "docs"})
                self.assertEqual(r2["path"], "AGENTS.md")

                # 3. Stripped root folder name prefix (`my-repo/src/pkg/app.py`)
                r3 = app_host.place_file(srv, {"identity": "neon", "workspace": "p-main", "path": "my-repo/src/pkg/app.py"})
                self.assertEqual(r3["path"], "src/pkg/app.py")

                # 4. Identity workspace & the workspace without a project
                r4 = app_host.place_file(srv, {"identity": "neon", "workspace": "p-main", "path": "workspace/notes/memo.md"})
                self.assertEqual(r4["path"], "workspace/notes/memo.md")
                r4b = app_host.place_file(srv, {"identity": "neon", "path": "notes/memo.md"})
                self.assertEqual(r4b["path"], "workspace/notes/memo.md")

                # 5. Bounded unique suffix match inside project; ambiguous matches are listed, not opened
                r6 = app_host.place_file(srv, {"identity": "neon", "workspace": "p-main", "path": "pieces/cover/cover.js"})
                self.assertEqual(r6["path"], "nested/pieces/cover/cover.js")
                r6b = app_host.place_file(srv, {"identity": "neon", "workspace": "p-main", "path": "dup.txt"})
                self.assertEqual(r6b["matches"], ["a/dup.txt", "b/dup.txt"])

                # 6. Connected sibling folder (collision-free prefix!)
                r7 = app_host.place_file(
                    srv,
                    {"identity": "neon", "workspace": "p-main", "path": "building-autonomous-agents/pieces/cover/hero.js"},
                )
                self.assertEqual(r7["path"], "homepage/building-autonomous-agents/pieces/cover/hero.js")
                # Re-fetching with canonical prefixed path resolves sibling README without colliding with primary
                abs_sib = (env["sibling"] / "README.md").resolve()
                r7b = app_host.place_file(srv, {"identity": "neon", "workspace": "p-main", "path": abs_sib.as_uri() + "#L1"})
                self.assertEqual(r7b["path"], "homepage/README.md")
                self.assertIn("Homepage", r7b["text"])
                r7c = app_host.place_file(srv, {"identity": "neon", "workspace": "p-main", "path": r7b["path"]})
                self.assertIn("Homepage", r7c["text"])

                # 7. Absolute path outside all connected roots raises Problem(code="outside_workspace") without leaking content
                with self.assertRaises(Problem) as ctx:
                    app_host.place_file(srv, {"identity": "neon", "workspace": "p-main", "path": str(env["outside"])})
                self.assertEqual(ctx.exception.code, "outside_workspace")

                # 8. Strict traversal & network/UNC/NUL rejection
                for bad in ("../../outside_secret.txt", "//server/share/a.txt", "file://server/share/a.txt", "/%2fserver/a.txt", "a\x00b.txt"):
                    with self.assertRaises(ValueError, msg=f"expected rejection for {bad!r}"):
                        app_host.place_file(srv, {"identity": "neon", "workspace": "p-main", "path": bad})
                with self.assertRaises(ValueError):
                    app_host.place_file(srv, {"identity": "neon", "workspace": "p-main", "path": "../../outside_secret.txt", "base_dir": "docs"})

    def test_ambiguous_bare_filename_lists_project_matches_inside_the_root(self):
        from harness_app import host as app_host

        with tempfile.TemporaryDirectory() as tmp:
            env = self._make_env(Path(tmp))
            srv = env["srv"]
            project = env["project"]
            for lang in ("en", "zh-cn"):
                (project / "docs" / lang / "contribute").mkdir(parents=True)
                (project / "docs" / lang / "contribute" / "architecture.md").write_text("# Architecture\n", encoding="utf-8")
            # A same-named file outside the project, reachable only through a symlink, is never listed
            (Path(tmp) / "linked").mkdir()
            (Path(tmp) / "linked" / "architecture.md").write_text("# Outside\n", encoding="utf-8")
            try:
                (project / "linked").symlink_to(Path(tmp) / "linked", target_is_directory=True)
            except (OSError, NotImplementedError):
                pass
            for i in range(12):
                (project / "many" / f"d{i:02d}").mkdir(parents=True)
                (project / "many" / f"d{i:02d}" / "notes.txt").write_text("n\n", encoding="utf-8")
            with (
                mock.patch.object(app_host, "_identity_row", return_value=env["identity_row"]),
                mock.patch.object(app_host, "_life", return_value=env["life"]),
            ):
                got = app_host.place_file(srv, {"identity": "neon", "workspace": "p-main", "path": "architecture.md"})
                self.assertEqual(got, {
                    "ambiguous": True,
                    "query": "architecture.md",
                    "matches": ["docs/en/contribute/architecture.md", "docs/zh-cn/contribute/architecture.md"],
                    "truncated": False,
                })
                # A longer suffix that is unique still opens the file directly
                one = app_host.place_file(srv, {"identity": "neon", "workspace": "p-main", "path": "zh-cn/contribute/architecture.md"})
                self.assertEqual(one["path"], "docs/zh-cn/contribute/architecture.md")
                # A file at the exact path wins over suffix matches
                (project / "architecture.md").write_text("# Root\n", encoding="utf-8")
                root_hit = app_host.place_file(srv, {"identity": "neon", "workspace": "p-main", "path": "architecture.md"})
                self.assertEqual(root_hit["path"], "architecture.md")
                # The list is bounded
                many = app_host.place_file(srv, {"identity": "neon", "workspace": "p-main", "path": "notes.txt"})
                self.assertEqual(len(many["matches"]), 10)
                self.assertTrue(many["truncated"])
                # Raw bytes need one file, and zero matches still report the missing file
                with self.assertRaises(ValueError):
                    app_host.place_file(srv, {"identity": "neon", "workspace": "p-main", "path": "dup.txt", "raw": "1"})
                with self.assertRaisesRegex(ValueError, "no file 'missing.md'"):
                    app_host.place_file(srv, {"identity": "neon", "workspace": "p-main", "path": "missing.md"})


if __name__ == "__main__":
    unittest.main()
