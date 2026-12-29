"""Contract tests for interactive HTML widget artifacts across core, agent, app host, and TUI."""
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest import mock


class TestInteractiveWidgetArtifacts(unittest.TestCase):
    def test_ssot_name_validation_mime_and_title_extraction(self):
        from harness.core.artifacts import (
            CHAT_ARTIFACT_MAX_BYTES,
            chat_artifact_mime,
            default_chat_artifact_display,
            extract_chat_artifact_title,
            is_valid_chat_artifact_name,
            normalize_chat_artifact_name,
        )

        self.assertEqual(normalize_chat_artifact_name("plan.md"), ("plan.md", "text/markdown"))
        self.assertEqual(normalize_chat_artifact_name("plan"), ("plan.md", "text/markdown"))
        self.assertEqual(normalize_chat_artifact_name("picker.html"), ("picker.html", "text/html"))
        self.assertEqual(normalize_chat_artifact_name("picker.HTM"), ("picker.html", "text/html"))

        for bad in ("../escape.html", "sub/dir.html", "a\\b.md", "bad.js", "bad.exe", "bad.sh", "x\x00.html"):
            with self.assertRaises(ValueError, msg=f"expected ValueError for {bad!r}"):
                normalize_chat_artifact_name(bad)
            self.assertFalse(is_valid_chat_artifact_name(bad))

        self.assertTrue(is_valid_chat_artifact_name("logo_picker.html"))
        self.assertTrue(is_valid_chat_artifact_name("implementation_plan.md"))
        self.assertEqual(chat_artifact_mime("logo_picker.html"), "text/html")
        self.assertEqual(chat_artifact_mime("implementation_plan.md"), "text/markdown")

        # Defaults: HTML widgets default to inline, Markdown defaults to card (and stays card even if inline asked)
        self.assertEqual(default_chat_artifact_display("text/html"), "inline")
        self.assertEqual(default_chat_artifact_display("text/html", "card"), "card")
        self.assertEqual(default_chat_artifact_display("text/markdown"), "card")
        self.assertEqual(default_chat_artifact_display("text/markdown", "inline"), "card")
        with self.assertRaises(ValueError):
            default_chat_artifact_display("text/html", "popup")

        # Title extraction from <title>, <h1>, and fallback
        self.assertEqual(
            extract_chat_artifact_title("<!doctype html><title>WhaleBot &amp; Logo</title><body></body>", "text/html", "f.html"),
            "WhaleBot & Logo",
        )
        self.assertEqual(
            extract_chat_artifact_title("<div><h1>Pick a <b>Theme</b></h1></div>", "text/html", "f.html"),
            "Pick a Theme",
        )
        self.assertEqual(extract_chat_artifact_title("<div>hello</div>", "text/html", "f.html"), "f.html")
        self.assertGreaterEqual(CHAT_ARTIFACT_MAX_BYTES, 256 * 1024)

    def test_write_artifact_html_roundtrip_and_app_host_json_api(self):
        from harness.core.artifacts import CHAT_ARTIFACT_MAX_BYTES
        from harness_agent.places.chats import Chats
        from harness_agent.runtime.life import Life
        from harness_app import host as app_host

        with tempfile.TemporaryDirectory() as tmp:
            identity_dir = Path(tmp) / "id"
            identity_dir.mkdir(parents=True)
            identity = SimpleNamespace(directory=identity_dir, id="default")
            chats = Chats(identity)
            try:
                chats.ensure("main", kind="main", title="Main")
                life = object.__new__(Life)
                life.chats = chats

                html = "<!doctype html><html><head><title>Logo Variants</title></head><body><button>M1</button></body></html>"
                res = life.write_artifact("main", {
                    "name": "logo_variants.html",
                    "summary": "Compare M1 and M2 logo curves.",
                    "content": html,
                })
                self.assertTrue(res["ok"])
                self.assertEqual(res["name"], "logo_variants.html")
                self.assertEqual(res["title"], "Logo Variants")
                self.assertEqual(res["mime"], "text/html")
                self.assertEqual(res["display"], "inline")
                self.assertEqual(len(res["rev"]), 12)

                # Updating content changes rev deterministically
                res2 = life.write_artifact("main", {
                    "name": "logo_variants.html",
                    "title": "Logo Variants v2",
                    "display": "card",
                    "content": html.replace("M1", "M2"),
                })
                self.assertNotEqual(res2["rev"], res["rev"])
                self.assertEqual(res2["display"], "card")

                # Oversized payload rejected
                with self.assertRaises(ValueError):
                    life.write_artifact("main", {
                        "name": "huge.html",
                        "content": "<div>" + ("x" * (CHAT_ARTIFACT_MAX_BYTES + 16)) + "</div>",
                    })

                # Disallowed extension and traversal rejected
                with self.assertRaises(ValueError):
                    life.write_artifact("main", {"name": "evil.js", "content": "alert(1)"})
                with self.assertRaises(ValueError):
                    life.write_artifact("main", {"name": "../evil.html", "content": "<div>x</div>"})

                # Chat timeline records mime, display, and rev
                recs = [r for r in chats.read("main") if r.get("event") == "artifact"]
                self.assertEqual(len(recs), 2)
                self.assertEqual(recs[0]["mime"], "text/html")
                self.assertEqual(recs[0]["display"], "inline")
                self.assertEqual(recs[1]["display"], "card")
                self.assertEqual(recs[1]["rev"], res2["rev"])

                # app_host serves JSON payload with mime + rev (never raw HTML response on host origin)
                srv = SimpleNamespace(background={})
                with mock.patch.object(app_host, "_identity_row", return_value={"id": "default", "folder": str(identity_dir)}):
                    listed = app_host.artifacts(srv, {"identity": "default", "chat": "main"})
                    self.assertEqual(len(listed["artifacts"]), 1)
                    self.assertEqual(listed["artifacts"][0]["name"], "logo_variants.html")
                    self.assertEqual(listed["artifacts"][0]["mime"], "text/html")

                    got = app_host.artifact(srv, {"identity": "default", "chat": "main", "name": "logo_variants.html"})
                    self.assertIsInstance(got, dict)
                    self.assertEqual(got["mime"], "text/html")
                    self.assertEqual(got["rev"], res2["rev"])
                    self.assertIn("<button>M2</button>", got["text"])

                    with self.assertRaises(ValueError):
                        app_host.artifact(srv, {"identity": "default", "chat": "main", "name": "../evil.html"})
                    with self.assertRaises(ValueError):
                        app_host.artifact(srv, {"identity": "default", "chat": "main", "name": "evil.js"})
            finally:
                chats.close()

    def test_mcp_write_artifact_schema_exposes_display_and_html_support(self):
        from harness_agent.runtime.session import _LIFE_TOOL_METADATA

        desc, schema = _LIFE_TOOL_METADATA["write_artifact"]
        self.assertIn(".html", desc)
        props = schema["properties"]
        self.assertIn("display", props)
        self.assertEqual(props["display"]["enum"], ["inline", "card"])
        self.assertIn(".html", props["name"]["description"])

    def test_tui_artifact_lines_renders_clean_html_widget_fallback(self):
        from harness.tui.agent import artifact_lines

        lines = artifact_lines({
            "event": "artifact",
            "name": "logo_variants.html",
            "title": "WhaleBot Logo Variants",
            "summary": "Compare M1 and M2 curves.",
            "mime": "text/html",
            "display": "inline",
        })
        rendered = "\n".join(text for text, _ in lines)
        self.assertIn("widget", rendered)
        self.assertIn("WhaleBot Logo Variants", rendered)
        self.assertIn("/artifacts logo_variants.html to open or inspect", rendered)
        self.assertNotIn("<div", rendered)

        md_lines = artifact_lines({
            "event": "artifact",
            "name": "plan.md",
            "title": "Plan",
            "mime": "text/markdown",
            "request_approval": True,
        })
        md_rendered = "\n".join(text for text, _ in md_lines)
        self.assertIn("artifact", md_rendered)
        self.assertIn("/artifacts plan.md to review & approve", md_rendered)


if __name__ == "__main__":
    unittest.main()
