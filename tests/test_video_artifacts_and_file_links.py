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
    def test_video_artifact_ssot_validation_and_defaults(self):
        from harness.core.artifacts import (
            CHAT_VIDEO_MAX_BYTES,
            chat_artifact_mime,
            default_chat_artifact_display,
            extract_chat_artifact_title,
            is_valid_chat_artifact_name,
            is_video_artifact_mime,
            normalize_chat_artifact_name,
            validate_video_artifact_bytes,
        )

        self.assertEqual(normalize_chat_artifact_name("cover_preview.mp4"), ("cover_preview.mp4", "video/mp4"))
        self.assertEqual(normalize_chat_artifact_name("clip.webm"), ("clip.webm", "video/webm"))
        self.assertEqual(normalize_chat_artifact_name("demo.ogv"), ("demo.ogv", "video/ogg"))
        self.assertEqual(normalize_chat_artifact_name("clip.mov"), ("clip.mov", "video/quicktime"))
        self.assertTrue(is_valid_chat_artifact_name("cover_preview.mp4"))
        self.assertTrue(is_video_artifact_mime(chat_artifact_mime("cover_preview.mp4")))
        self.assertEqual(default_chat_artifact_display("video/mp4"), "inline")
        self.assertEqual(default_chat_artifact_display("video/webm", "card"), "card")
        self.assertEqual(extract_chat_artifact_title("", "video/mp4", "cover_preview.mp4"), "cover preview")
        self.assertGreaterEqual(CHAT_VIDEO_MAX_BYTES, 20 * 1024 * 1024)

        # Valid magic headers pass
        validate_video_artifact_bytes(_SAMPLE_MP4, "video/mp4")
        validate_video_artifact_bytes(_SAMPLE_WEBM, "video/webm")
        validate_video_artifact_bytes(b"OggS\x00\x02" + b"\x00" * 32, "video/ogg")

        # Empty or mismatched magic bytes are rejected
        with self.assertRaises(ValueError):
            validate_video_artifact_bytes(b"", "video/mp4")
        with self.assertRaises(ValueError):
            validate_video_artifact_bytes(b"not a real video file at all", "video/mp4")
        with self.assertRaises(ValueError):
            validate_video_artifact_bytes(b"not a webm file", "video/webm")

    def test_write_artifact_video_roundtrip_and_app_host_raw_serving(self):
        from harness_agent.places.chats import Chats
        from harness_agent.runtime.life import Life
        from harness_app import host as app_host
        from harness.tui.agent import artifact_lines

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            identity_dir = root / "id"
            identity_dir.mkdir(parents=True)
            project = root / "project"
            project.mkdir()
            video_src = project / "cover.mp4"
            video_src.write_bytes(_SAMPLE_MP4)

            identity = SimpleNamespace(directory=identity_dir, id="default")
            chats = Chats(identity)
            try:
                chats.ensure("main", kind="main", title="Main")
                life = object.__new__(Life)
                life.chats = chats
                life._deny_if_worker = lambda chat, verb: None
                life._resolve_readable_file = lambda chat, raw_path, verb="", max_bytes=0: video_src

                # Video via raw inline text content is rejected
                with self.assertRaises(ValueError):
                    life.write_artifact("main", {"name": "cover.mp4", "content": "fake"})

                res = life.write_artifact("main", {
                    "path": str(video_src),
                    "name": "cover.mp4",
                    "title": "Cover animation",
                    "summary": "5.75s pacing update",
                })
                self.assertTrue(res["ok"])
                self.assertEqual(res["mime"], "video/mp4")
                self.assertEqual(res["display"], "inline")
                self.assertEqual(res["size"], len(_SAMPLE_MP4))

                srv = SimpleNamespace(background={})
                with mock.patch.object(app_host, "_identity_row", return_value={"id": "default", "folder": str(identity_dir)}):
                    listed = app_host.artifacts(srv, {"identity": "default", "chat": "main"})
                    self.assertEqual(len(listed["artifacts"]), 1)
                    self.assertTrue(listed["artifacts"][0]["is_video"])
                    self.assertFalse(listed["artifacts"][0]["is_image"])

                    meta = app_host.artifact(srv, {"identity": "default", "chat": "main", "name": "cover.mp4"})
                    self.assertTrue(meta["is_video"])
                    self.assertEqual(meta["text"], "")
                    self.assertIn("raw=1", meta["url"])

                    raw_bytes, mime, headers = app_host.artifact(
                        srv, {"identity": "default", "chat": "main", "name": "cover.mp4", "raw": "1"},
                    )
                    self.assertEqual(raw_bytes, _SAMPLE_MP4)
                    self.assertEqual(mime, "video/mp4")
                    csp = dict(headers).get("Content-Security-Policy", "")
                    self.assertIn("media-src", csp)

                tui_text = "\n".join(t for t, _ in artifact_lines({
                    "event": "artifact",
                    "name": "cover.mp4",
                    "title": "Cover animation",
                    "mime": "video/mp4",
                    "display": "inline",
                }))
                self.assertIn("video", tui_text)
                self.assertIn("/artifacts cover.mp4 to open or inspect", tui_text)
            finally:
                chats.close()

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

        art_dir = root / "agent_dir" / "sessions" / "c-proj" / "artifacts"
        art_dir.mkdir(parents=True)
        (art_dir / "plan.md").write_text("# Plan\n", encoding="utf-8")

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
        chats_meta = {
            "c-proj": {"place": "p-main", "kind": "place"},
            "c-unbound": {"kind": "new"},
            "c-room": {"place": "p-commons", "kind": "room"},
        }
        places = {
            "p-main": SimpleNamespace(row={"kind": "folder", "folder": str(project)}),
            "p-home": SimpleNamespace(row={"kind": "folder", "folder": str(sibling)}),
            "p-commons": SimpleNamespace(row={"kind": "space", "title": "Commons"}),
        }
        life = SimpleNamespace(
            identity=ident_obj,
            places=places,
            levels={"c-proj": "owner", "c-unbound": "owner", "c-room": "other"},
            chats=SimpleNamespace(meta=lambda cid: chats_meta.get(cid, {})),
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

    def test_relative_doc_workspace_artifact_suffix_sibling_and_security_boundaries(self):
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
                r1 = app_host.place_file(srv, {"identity": "neon", "chat": "c-proj", "path": "./src/pkg/app.py:42"})
                self.assertEqual(r1["path"], "src/pkg/app.py")
                r1b = app_host.place_file(srv, {"identity": "neon", "chat": "c-proj", "path": "docs/my%20guide.md#L1-L2"})
                self.assertEqual(r1b["path"], "docs/my guide.md")

                # 2. Doc-relative resolution via base_dir (`../AGENTS.md` from `docs/TESTING.md`)
                r2 = app_host.place_file(srv, {"identity": "neon", "chat": "c-proj", "path": "../AGENTS.md", "base_dir": "docs"})
                self.assertEqual(r2["path"], "AGENTS.md")

                # 3. Stripped root folder name prefix (`my-repo/src/pkg/app.py`)
                r3 = app_host.place_file(srv, {"identity": "neon", "chat": "c-proj", "path": "my-repo/src/pkg/app.py"})
                self.assertEqual(r3["path"], "src/pkg/app.py")

                # 4. Identity workspace & unbound chat fallback
                r4 = app_host.place_file(srv, {"identity": "neon", "chat": "c-proj", "path": "workspace/notes/memo.md"})
                self.assertEqual(r4["path"], "workspace/notes/memo.md")
                r4b = app_host.place_file(srv, {"identity": "neon", "chat": "c-unbound", "path": "notes/memo.md"})
                self.assertEqual(r4b["path"], "notes/memo.md")

                # 5. Chat artifacts fallback
                r5 = app_host.place_file(srv, {"identity": "neon", "chat": "c-proj", "path": "artifacts/plan.md"})
                self.assertEqual(r5["path"], "artifacts/plan.md")

                # 6. Bounded unique suffix match inside project; ambiguous matches are listed, not opened
                r6 = app_host.place_file(srv, {"identity": "neon", "chat": "c-proj", "path": "pieces/cover/cover.js"})
                self.assertEqual(r6["path"], "nested/pieces/cover/cover.js")
                r6b = app_host.place_file(srv, {"identity": "neon", "chat": "c-proj", "path": "dup.txt"})
                self.assertEqual(r6b["matches"], ["a/dup.txt", "b/dup.txt"])

                # 7. Connected sibling folder place in private chat (collision-free prefix!)
                r7 = app_host.place_file(
                    srv,
                    {"identity": "neon", "chat": "c-proj", "path": "building-autonomous-agents/pieces/cover/hero.js"},
                )
                self.assertEqual(r7["path"], "homepage/building-autonomous-agents/pieces/cover/hero.js")
                # Re-fetching with canonical prefixed path resolves sibling README without colliding with primary
                abs_sib = (env["sibling"] / "README.md").resolve()
                r7b = app_host.place_file(srv, {"identity": "neon", "chat": "c-proj", "path": abs_sib.as_uri() + "#L1"})
                self.assertEqual(r7b["path"], "homepage/README.md")
                self.assertIn("Homepage", r7b["text"])
                r7c = app_host.place_file(srv, {"identity": "neon", "chat": "c-proj", "path": r7b["path"]})
                self.assertIn("Homepage", r7c["text"])

                # 8. Shared/room chat MUST NOT cross into private workspace or sibling folder places
                with self.assertRaises(ValueError):
                    app_host.place_file(srv, {"identity": "neon", "chat": "c-room", "path": "workspace/notes/memo.md"})
                with self.assertRaises(ValueError):
                    app_host.place_file(
                        srv,
                        {"identity": "neon", "chat": "c-room", "path": "building-autonomous-agents/pieces/cover/hero.js"},
                    )

                # 9. Absolute path outside all connected roots raises Problem(code="outside_project") without leaking content
                with self.assertRaises(Problem) as ctx:
                    app_host.place_file(srv, {"identity": "neon", "chat": "c-proj", "path": str(env["outside"])})
                self.assertEqual(ctx.exception.code, "outside_project")

                # 10. Strict traversal & network/UNC/NUL rejection
                for bad in ("../../outside_secret.txt", "//server/share/a.txt", "file://server/share/a.txt", "/%2fserver/a.txt", "a\x00b.txt"):
                    with self.assertRaises(ValueError, msg=f"expected rejection for {bad!r}"):
                        app_host.place_file(srv, {"identity": "neon", "chat": "c-proj", "path": bad})
                with self.assertRaises(ValueError):
                    app_host.place_file(srv, {"identity": "neon", "chat": "c-proj", "path": "../../outside_secret.txt", "base_dir": "docs"})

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
                got = app_host.place_file(srv, {"identity": "neon", "chat": "c-proj", "path": "architecture.md"})
                self.assertEqual(got, {
                    "ambiguous": True,
                    "query": "architecture.md",
                    "matches": ["docs/en/contribute/architecture.md", "docs/zh-cn/contribute/architecture.md"],
                    "truncated": False,
                })
                # A longer suffix that is unique still opens the file directly
                one = app_host.place_file(srv, {"identity": "neon", "chat": "c-proj", "path": "zh-cn/contribute/architecture.md"})
                self.assertEqual(one["path"], "docs/zh-cn/contribute/architecture.md")
                # A file at the exact path wins over suffix matches
                (project / "architecture.md").write_text("# Root\n", encoding="utf-8")
                root_hit = app_host.place_file(srv, {"identity": "neon", "chat": "c-proj", "path": "architecture.md"})
                self.assertEqual(root_hit["path"], "architecture.md")
                # The list is bounded
                many = app_host.place_file(srv, {"identity": "neon", "chat": "c-proj", "path": "notes.txt"})
                self.assertEqual(len(many["matches"]), 10)
                self.assertTrue(many["truncated"])
                # Raw bytes need one file, and zero matches still report the missing file
                with self.assertRaises(ValueError):
                    app_host.place_file(srv, {"identity": "neon", "chat": "c-proj", "path": "dup.txt", "raw": "1"})
                with self.assertRaisesRegex(ValueError, "no file 'missing.md'"):
                    app_host.place_file(srv, {"identity": "neon", "chat": "c-proj", "path": "missing.md"})


if __name__ == "__main__":
    unittest.main()
