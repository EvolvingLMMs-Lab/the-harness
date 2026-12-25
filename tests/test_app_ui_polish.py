"""Real-contract backend tests for the 5-item App UI & backend polish rework:
(a) Persistent attachment serving (MIME, nosniff, report..v2.pdf allowed, SVG attachment
    disposition, traversal/symlink blocking), empty input_text omission in Session._with_files,
    and single-bundle offline KaTeX / vendor hygiene.
(b) First-turn auto-title: UI-created default titles ("New conversation", "新对话", explicit
    title_source="default"), dedicated one-shot non-thinking ChatModel config + spending charge
    (never borrowing shared Life._model), non-HTTP/ACP fallback, user race guard, and SSE push.
(c) Overview aggregate endpoint against REAL Life.context(), REAL Life.intend(), REAL
    life.sessions[chat].state["pending"], and server.conversations.sessions().
"""
from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
from unittest import TestCase, mock
from urllib.parse import urlencode

import helpers  # noqa: F401

sys.path.insert(0, str(helpers.ROOT / "packages" / "app"))
sys.path.insert(0, str(helpers.ROOT / "packages" / "agent"))

from harness.host.http import Server  # noqa: E402
from harness.runtime.decision.model import ChatModel, ChatReply  # noqa: E402
from harness_agent.identity import titles  # noqa: E402
from harness_agent.places.chats import Chats  # noqa: E402
from harness_agent.runtime.session import Session  # noqa: E402
from harness_agent.memory.state import Identity  # noqa: E402
from harness_app import host as app_host  # noqa: E402


class _FakeModel:
    def __init__(self, reply_text="Reply from assistant"):
        self.reply_text = reply_text
        self.calls = 0

    def complete(self, system, messages, **kwargs):
        self.calls += 1
        return ChatReply(
            text=self.reply_text,
            reasoning="",
            usage={},
        )


def _start_server(root: Path, lives: dict):
    srv = Server(("127.0.0.1", 0), root, token="test-token")
    srv.background = {"agent": SimpleNamespace(life=lambda ident: lives[ident])}
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, srv.server_address[1]


def _http_get(port: int, path: str, token: str = "test-token"):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        headers = {"X-Session-API-Key": token} if token else {}
        conn.request("GET", path, headers=headers)
        resp = conn.getresponse()
        body = resp.read()
        return resp.status, dict(resp.getheaders()), body
    finally:
        conn.close()


class AppUiPolishTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.env_patch = mock.patch.dict(os.environ, {"HARNESS_HOME": str(self.root), "HARNESS_DATA": str(self.root)})
        self.env_patch.start()
        self.ident_dir = self.root / "agents" / "default"
        self.ident_dir.mkdir(parents=True)
        self.identity = Identity("default", root=self.root / "agents")
        self.identity_rows = [{"id": "default", "name": "Tester", "folder": str(self.identity.directory), "current": True}]
        self.patch_ident = mock.patch.object(
            app_host,
            "_agent",
            lambda name: (lambda server, body: self.identity_rows) if name == "identities" else None,
        )
        self.patch_ident.start()

    def tearDown(self):
        self.patch_ident.stop()
        self.env_patch.stop()
        self.tmp.cleanup()

    # ── (a) Attachments edge cases, Session._with_files, and single-bundle offline KaTeX ──

    def assert_pdf_headers(self, headers):
        self.assertEqual(headers["Content-Type"], "application/pdf")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertNotIn("attachment", headers.get("Content-Disposition", ""))
        csp = headers["Content-Security-Policy"]
        self.assertNotIn("sandbox", csp)
        self.assertIn("default-src 'none'", csp)
        self.assertIn("frame-ancestors 'self'", csp)

    def test_place_file_pdf_raw_and_active_content(self):
        project = self.root / "project"
        project.mkdir()
        pdf = b"%PDF-1.4\nwithout NULs\n"
        for name, content in {"report.PDF": pdf, "report.dat": pdf, "empty.pdf": b"", "page.html": b"<script>alert(1)</script>",
                              "script.js": b"alert(1)", "image.svg": b"<svg/>",
                              "photo.png": b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"}.items():
            (project / name).write_bytes(content)
        secret = self.root / "secret.pdf"
        secret.write_bytes(pdf)
        life = SimpleNamespace(places={"project": SimpleNamespace(row={"kind": "folder", "folder": str(project)})})
        srv, port = _start_server(self.root / "runs", {"default": life})
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        def request(path, **query):
            return _http_get(port, "/api/app/place_file?" + urlencode({"place": "project", "path": path, **query}), token="")

        for name in ("report.PDF", "report.dat", "empty.pdf"):
            with self.subTest(name=name):
                status, _, body = request(name, token="test-token")
                self.assertEqual(status, 200)
                info = json.loads(body)
                self.assertIs(info["binary"], True)
                self.assertEqual(info["mime"], "application/pdf")
                self.assertEqual(info["text"], "")
                status, headers, body = request(name, raw="1", token="test-token")
                self.assertEqual(status, 200)
                self.assertEqual(body, (project / name).read_bytes())
                self.assert_pdf_headers(headers)

        for name, mime in (("page.html", {"text/html"}), ("script.js", {"application/javascript", "text/javascript"}),
                           ("image.svg", {"image/svg+xml"})):
            with self.subTest(name=name):
                status, headers, body = request(name, raw="true", token="test-token")
                self.assertEqual(status, 200)
                self.assertEqual(body, (project / name).read_bytes())
                self.assertIn(headers["Content-Type"], mime)
                self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
                self.assertIn("sandbox", headers["Content-Security-Policy"])
                self.assertTrue(headers["Content-Disposition"].startswith("attachment;"))

        status, headers, body = request("photo.png", raw="1", token="test-token")
        self.assertEqual(status, 200)
        self.assertEqual(body, (project / "photo.png").read_bytes())
        self.assertEqual(headers["Content-Type"], "image/png")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("sandbox", headers["Content-Security-Policy"])
        self.assertIsNone(headers.get("Content-Disposition"))

        clip = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"
        (project / "clip.mp4").write_bytes(clip)
        (project / "voice.mp3").write_bytes(b"ID3\x03\x00\x00\x00\x00\x00\x00")
        status, info_headers, info_body = request("clip.mp4", token="test-token")
        self.assertEqual(status, 200)
        info = json.loads(info_body)
        self.assertIs(info["binary"], True)
        self.assertEqual(info["mime"], "video/mp4")
        status, headers, body = request("clip.mp4", raw="1", token="test-token")
        self.assertEqual(status, 200)
        self.assertEqual(body, clip)
        self.assertEqual(headers["Content-Type"], "video/mp4")
        self.assertIsNone(headers.get("Content-Disposition"))
        status, headers, body = request("voice.mp3", raw="1", token="test-token")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "audio/mpeg")
        self.assertIsNone(headers.get("Content-Disposition"))

        self.assertEqual(request("report.PDF", raw="1")[0], 401)
        self.assertEqual(request("../secret.pdf", raw="1", token="test-token")[0], 400)
        self.assertEqual(request("..\\secret.pdf", raw="true", token="test-token")[0], 400)
        if os.name != "nt":
            (project / "link.pdf").symlink_to(secret)
            self.assertEqual(request("link.pdf", raw="1", token="test-token")[0], 400)

    def test_open_path_accepts_local_file_uri(self):
        document = self.root / "论文 #1.pdf"
        document.touch()
        uri = document.as_uri()
        with mock.patch.object(app_host.subprocess, "Popen") as popen, \
                mock.patch.object(app_host.os, "startfile", create=True) as startfile:
            for path in (uri, uri.replace("file:///", "file://localhost/")):
                result = app_host.open_path(None, {"path": path})
                self.assertEqual(result["opened_with"], "system")
                if os.name == "nt":
                    startfile.assert_called_with(str(document.resolve()))
                else:
                    self.assertEqual(popen.call_args.args[0][-1], str(document.resolve()))
            for path in ("file://other-host/share/report.pdf", "file://localhost//other-host/share/report.pdf",
                         "file:relative.pdf", "file:///tmp/bad%00.pdf"):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    app_host.open_path(None, {"path": path})

    def test_attachment_serving_security_edge_cases_and_static_katex(self):
        chats = Chats(self.identity)
        chat_id = chats.new()
        png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
        pdf_bytes = b"%PDF-1.4\n%test\n"
        svg_bytes = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'

        png_row = chats.attach(chat_id, "diagram.png", png_bytes, "image/png")
        dots_row = chats.attach(chat_id, "report..v2.pdf", pdf_bytes, "application/pdf")
        svg_row = chats.attach(chat_id, "vector.svg", svg_bytes, "image/svg+xml")
        mislabeled_svg = chats.attach(chat_id, "mislabeled.svg", svg_bytes, "application/pdf")

        self.assertEqual(png_row["mime"], "image/png")
        self.assertEqual(png_row["size"], len(png_bytes))
        self.assertIn(f"/api/app/attachments/{png_row['id']}", png_row["url"])

        # Plant a secret outside files/ and unsafe index entries
        secret = self.identity.directory / "secret.txt"
        secret.write_text("TOP_SECRET", encoding="utf-8")
        files_dir = chats.folder(chat_id) / "files"
        idx_path = files_dir / "index.json"
        entries = json.loads(idx_path.read_text(encoding="utf-8"))
        entries.append({"id": "fescape0001", "name": "escape.txt", "mime": "text/plain", "file": "../../../secret.txt", "size": 10})
        entries.append({"id": "fslash00001", "name": "sub.txt", "mime": "text/plain", "file": "sub/secret.txt", "size": 10})

        sym_created = False
        sym_path = files_dir / "fsym000001-link.txt"
        try:
            os.symlink(secret, sym_path)
            entries.append({"id": "fsym000001", "name": "link.txt", "mime": "text/plain", "file": sym_path.name, "size": 10})
            sym_created = True
        except OSError:
            sym_created = False
        idx_path.write_text(json.dumps(entries), encoding="utf-8")

        fake_life = SimpleNamespace(chats=chats, identity=self.identity, places={}, alive=True, live={}, context=lambda c: {}, queue=lambda c: {})
        srv, port = _start_server(self.root / "runs", {"default": fake_life})
        try:
            # 1. Valid PNG attachment
            status, headers, body = _http_get(port, png_row["url"])
            self.assertEqual(status, 200)
            self.assertEqual(body, png_bytes)
            h_low = {k.lower(): v for k, v in headers.items()}
            self.assertEqual(h_low.get("content-type"), "image/png")
            self.assertEqual(h_low.get("x-content-type-options"), "nosniff")

            # 2. Legitimate filename containing '..' (report..v2.pdf) MUST succeed with 200
            st_dots, hdrs_dots, body_dots = _http_get(port, dots_row["url"])
            self.assertEqual(st_dots, 200)
            self.assertEqual(body_dots, pdf_bytes)
            self.assert_pdf_headers(hdrs_dots)

            # 3. SVG attachment MUST force Content-Disposition: attachment + sandboxed CSP + nosniff
            for row in (svg_row, mislabeled_svg):
                st_svg, headers, body_svg = _http_get(port, row["url"])
                self.assertEqual(st_svg, 200)
                self.assertEqual(body_svg, svg_bytes)
                self.assertEqual(headers["Content-Type"], "image/svg+xml")
                self.assertIn("attachment", headers["Content-Disposition"])
                self.assertIn("sandbox", headers["Content-Security-Policy"])
                self.assertEqual(headers["X-Content-Type-Options"], "nosniff")

            # 4. Path traversal, separators, and symlinks blocked with 403 + nosniff
            for bad_url in (
                "/api/app/attachments/..%2Fsecret.txt?identity=default",
                "/api/app/attachments/../../secret.txt?identity=default",
                f"/api/app/attachments/fescape0001?identity=default&chat={chat_id}",
                f"/api/app/attachments/fslash00001?identity=default&chat={chat_id}",
            ):
                st, hdrs, _ = _http_get(port, bad_url)
                self.assertEqual(st, 403, f"expected 403 for {bad_url}, got {st}")
                self.assertEqual({k.lower(): v for k, v in hdrs.items()}.get("x-content-type-options"), "nosniff")

            if sym_created:
                st, _, _ = _http_get(port, f"/api/app/attachments/fsym000001?identity=default&chat={chat_id}")
                self.assertEqual(st, 403)

            # 5. Missing valid ID -> 404
            st_404, _, _ = _http_get(port, f"/api/app/attachments/fmissing999?identity=default&chat={chat_id}")
            self.assertEqual(st_404, 404)

            # 6. Offline vendored single-bundle KaTeX + ESM Marked/DOMPurify + no test file under /static/
            for path, want_ct in (
                ("/static/app/vendor/katex/katex.min.css", "text/css"),
                ("/static/app/vendor/katex/katex.min.js", "text/javascript"),
                ("/static/app/vendor/katex/fonts/KaTeX_Main-Regular.woff2", "font/woff2"),
                ("/static/app/vendor/marked.js", "text/javascript"),
                ("/static/app/vendor/dompurify.js", "text/javascript"),
            ):
                st_s, hdrs_s, body_s = _http_get(port, path, token="")
                self.assertEqual(st_s, 200, path)
                self.assertGreater(len(body_s), 100)
                self.assertIn(want_ct, {k.lower(): v for k, v in hdrs_s.items()}.get("content-type", ""))
                if path.endswith(".js"):
                    self.assertNotIn(b"sourceMappingURL", body_s, f"dangling sourcemap in {path}")
                if path.endswith("katex.min.css"):
                    self.assertNotIn(b".woff)", body_s)
                    self.assertNotIn(b".ttf)", body_s)

            # Unminified katex.mjs and test file must NOT be served under /static/
            for gone_path in ("/static/app/vendor/katex/katex.mjs", "/static/app/js/markdown.test.mjs"):
                st_gone, _, _ = _http_get(port, gone_path, token="")
                self.assertEqual(st_gone, 404, f"{gone_path} should not be served")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_session_with_files_omits_empty_input_text(self):
        from harness.runtime.decision.messages import attachment_parts

        chats = Chats(self.identity)
        chat_id = chats.new()
        png_row = chats.attach(chat_id, "shot.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 8, "image/png")
        pdf_row = chats.attach(chat_id, "notes.pdf", b"%PDF-1.4\n", "application/pdf")
        sess = Session(self.identity, _FakeModel(), session=chat_id, chats=chats)

        # Image-only message (text == "") produces valid input_image parts with NO empty input_text
        img_paths, img_notes = sess._prepare_attachments([png_row])
        self.assertEqual(len(img_paths), 1)
        self.assertEqual(img_notes, "")
        parts = attachment_parts(img_paths)
        self.assertTrue(any(p.get("type") == "input_image" for p in parts))
        self.assertFalse(any(p.get("type") == "input_text" and p.get("text") == "" for p in parts))

        # Verify real ChatModel.payload accepts image parts cleanly
        cm = ChatModel({"backend": "openai_chat", "base_url": "http://127.0.0.1:9", "model": "demo"})
        payload = cm.payload("sys", [{"role": "user", "content": parts}])
        self.assertTrue(any(p.get("type") == "image_url" for p in payload["messages"][1]["content"]))

        # File-only attachment produces clean path note (non-image file not passed as inline image)
        file_paths, file_notes = sess._prepare_attachments([pdf_row])
        self.assertEqual(file_paths, [])
        self.assertIn("notes.pdf", file_notes)
        self.assertTrue(file_notes.lstrip().startswith("Files attached"))

    # ── (b) Native Auto-Title: UI defaults, one-shot ChatModel + billing, non-HTTP fallback, race guard & SSE ──

    # ── (c) Overview aggregate endpoint against REAL Life.context(), Life.intend(), sessions & tasks ──

    def test_inline_title_parser_and_stream_filter(self):
        """Pure inline `<chat_title>` parser handles plain text, blocks, partial chunks, refusals, and unclosed tags."""

        # Plain text & block extraction
        t, rest = titles.extract_inline_title("<chat_title>排查附件预览问题</chat_title>\n好的，我来看看。")
        self.assertEqual(t, "排查附件预览问题")
        self.assertEqual(rest, "好的，我来看看。")

        t2, rest2 = titles.extract_inline_title("  <chat_title>「修复自动标题」。</chat_title>\n<python>\nprint(1)\n</python>")
        self.assertEqual(t2, "修复自动标题")
        self.assertEqual(rest2, "<python>\nprint(1)\n</python>")

        # Preserves leading indentation of next line
        t3, rest3 = titles.extract_inline_title("<chat_title>缩进测试</chat_title>\n    indented()")
        self.assertEqual(t3, "缩进测试")
        self.assertEqual(rest3, "    indented()")

        # Refusal strings are rejected as titles while tag is still stripped
        t4, rest4 = titles.extract_inline_title("<chat_title>I cannot generate a title</chat_title>\nHello!")
        self.assertIsNone(t4)
        self.assertEqual(rest4, "Hello!")

        # Non-leading tag is untouched
        t5, rest5 = titles.extract_inline_title("Normal text mentioning <chat_title>demo</chat_title>")
        self.assertIsNone(t5)
        self.assertEqual(rest5, "Normal text mentioning <chat_title>demo</chat_title>")

        # Incremental streaming filter
        self.assertEqual(titles.strip_inline_title_stream("你好"), (None, "你好", False))
        self.assertEqual(titles.strip_inline_title_stream("<div>"), (None, "<div>", False))
        self.assertEqual(titles.strip_inline_title_stream("<chat_"), (None, "", True))
        self.assertEqual(titles.strip_inline_title_stream("<chat_title>排查"), (None, "", True))
        self.assertEqual(
            titles.strip_inline_title_stream("<chat_title>排查问题</chat_title>\n正文开始"),
            ("排查问题", "正文开始", False),
        )
        # Unclosed malformed tag releases once blank line or max length is exceeded
        unclosed = "<chat_title>forgot to close\n\nActual reply body"
        self.assertEqual(titles.strip_inline_title_stream(unclosed), (None, unclosed, False))
        long_unclosed = "<chat_title>" + ("a" * 170)
        self.assertEqual(titles.strip_inline_title_stream(long_unclosed), (None, long_unclosed, False))

    def test_sidebar_filter_ssh_list_and_docked_overview_ui(self):
        """Sidebar filter menu, vertical SSH host list, and desktop-docked Overview are wired cleanly."""
        root = Path(__file__).resolve().parents[1]
        static = root / "packages" / "app" / "ui" / "static"
        sidebar_js = (static / "js" / "sidebar.js").read_text(encoding="utf-8")
        composer_js = (static / "js" / "composer.js").read_text(encoding="utf-8")
        panel_js = (static / "js" / "panel.js").read_text(encoding="utf-8")
        css = (static / "app.css").read_text(encoding="utf-8")

        # 1. Sidebar filter menu & sort/group/mark-read actions
        self.assertIn("chats-filter", sidebar_js)
        self.assertIn("Mark All as Read", sidebar_js)
        self.assertIn("Sort Conversations", sidebar_js)
        self.assertIn("Group By", sidebar_js)

        # 2. SSH dialog uses vertical scrollable list (.ssh-list / .ssh-row), not wrapped preset pill cloud
        self.assertIn("class=\"ssh-list\"", composer_js)
        self.assertIn("class=\"ssh-row", composer_js)
        self.assertNotIn("presets ssh-hosts", composer_js)
        self.assertIn(".ssh-list {", css)

        # 3. Dual-state Right Side Panel vs Floating Overview (>= 1040px)
        self.assertIn("(min-width: 1040px)", panel_js)
        self.assertIn("overview.card", panel_js)
        self.assertIn("sidePanelOpen", panel_js)
        self.assertIn("@media (max-width: 1039px)", css)
        self.assertNotIn("border-radius: 0;", css.splitlines()[15])

    def test_fetch_prs_sync_preserves_draft_flag_and_state(self):
        """Local and SSH PR queries request isDraft and expose draft boolean alongside state."""
        from harness_app import overview as app_overview
        from harness.core import ssh as core_ssh

        sample = json.dumps([
            {
                "number": 211,
                "title": "Open PR",
                "state": "OPEN",
                "isDraft": False,
                "url": "https://github.com/org/repo/pull/211",
                "headRefName": "feat/open",
            },
            {
                "number": 212,
                "title": "Draft PR",
                "state": "OPEN",
                "isDraft": True,
                "url": "https://github.com/org/repo/pull/212",
                "headRefName": "wip/draft",
            },
        ])
        seen_cmds = []

        def _fake_run(cmd, **kwargs):
            seen_cmds.append(cmd)
            return SimpleNamespace(returncode=0, stdout=sample, stderr="")

        with mock.patch("shutil.which", return_value="gh"), mock.patch("subprocess.run", side_effect=_fake_run):
            rows = app_overview._fetch_prs_sync(self.root)

        self.assertEqual(len(seen_cmds), 1)
        self.assertIn("isDraft", seen_cmds[0][seen_cmds[0].index("--json") + 1])
        self.assertEqual(rows[0]["state"], "OPEN")
        self.assertFalse(rows[0]["draft"])
        self.assertEqual(rows[1]["state"], "OPEN")
        self.assertTrue(rows[1]["draft"])

        # Verify remote SSH helper also requests isDraft and maps draft
        ssh_src = Path(core_ssh.__file__).read_text(encoding="utf-8")
        self.assertIn("number,title,state,isDraft,url,headRefName", ssh_src)
        self.assertIn('"draft": bool(r.get("isDraft"))', ssh_src)
