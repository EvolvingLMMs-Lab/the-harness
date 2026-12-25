"""Contract tests for interactive HTML widget artifacts across core, agent, app host, and TUI."""
import unittest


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
