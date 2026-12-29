"""Fail-before-fix regression & contract tests for Markdown-aware protocol parsing
and SSOT whole-message `<done>` silent-end semantics."""
import unittest

import helpers  # noqa: F401
from harness.runtime.decision import protocol


class ProtocolMarkdownBoundaryTests(unittest.TestCase):
    def test_blockquote_and_backtick_done_example_is_never_treated_as_action(self):
        # Exact real-world failure from DeepSeek V4.1 Flash quoting WAKE prompt rules
        prose = (
            "这条规则写在系统唤醒提示词里：\n\n"
            '> "When you are woken autonomously and decide nothing needs to be said to anyone, '
            'reply with `<done>brief reason</done>` to end the turn silently."\n\n'
            "所以我当时选择了静默结束。"
        )
        self.assertFalse(protocol.looks_like_action(prose))
        with self.assertRaises(protocol.ProtocolError):
            protocol.parse_reply(prose)

    def test_inline_backtick_and_fenced_protocol_examples_are_plain_prose(self):
        doc_reply = (
            "你可以参考下面两种控制块写法（仅做说明）：\n"
            "- 静默结束：`<done>brief reason</done>` 或 `<done>`\n"
            "- 执行代码：`<python>print(1)</python>`\n\n"
            "```xml\n"
            "<python>\nprint('example only')\n</python>\n"
            "<done>example only</done>\n"
            "```\n"
            "正文里直接提到 <done> 标签也不会误触发。"
        )
        self.assertFalse(protocol.looks_like_action(doc_reply))
        with self.assertRaises(protocol.ProtocolError):
            protocol.parse_reply(doc_reply)

    def test_real_whole_message_done_and_fenced_done_parse_silently(self):
        for raw, expected in (
            ("<done>nothing urgent</done>", "nothing urgent"),
            ("  <DONE>\n  quiet check\n</DONE>  ", "quiet check"),
            ("<done></done>", "no reply needed"),
            ("```xml\n<done>fenced quiet</done>\n```", "fenced quiet"),
        ):
            self.assertTrue(protocol.looks_like_action(raw))
            parsed = protocol.parse_reply(raw)
            self.assertEqual(parsed.kind, "done")
            self.assertEqual(parsed.body, expected)

    def test_real_python_block_containing_markdown_and_done_strings_still_parses(self):
        raw = (
            "Checking the repo.\n"
            "<python>\n"
            'msg = "`<done>brief reason</done>`"\n'
            'doc = """```xml\n<done>x</done>\n```"""\n'
            "print(msg)\n"
            "</python>"
        )
        self.assertTrue(protocol.looks_like_action(raw))
        parsed = protocol.parse_reply(raw)
        self.assertEqual(parsed.kind, "python")
        self.assertEqual(parsed.thought, "Checking the repo.")
        self.assertIn('msg = "`<done>brief reason</done>`"', parsed.body)
        self.assertIn("print(msg)", parsed.body)

    def test_real_python_block_wrapping_fenced_code_still_parses(self):
        raw = "<python>\n```python\nprint(42)\n```\n</python>"
        parsed = protocol.parse_reply(raw)
        self.assertEqual(parsed.kind, "python")
        self.assertEqual(parsed.body, "print(42)")

    def test_stream_reply_text_does_not_blank_prose_quoting_tags(self):
        from harness_agent.runtime.session import stream_reply_text

        quoted = '规则原文是 `<done>brief reason</done>` 以及 `<python>print(1)</python>`。'
        self.assertEqual(stream_reply_text(quoted), quoted)
        self.assertIsNone(stream_reply_text("<done>quiet</done>"))
        self.assertIsNone(stream_reply_text("<py"))
        self.assertIsNone(stream_reply_text("Let me check.\n<python>\nprint(1)"))

    def test_zero_width_dsml_and_ascii_pipe_never_leak_as_prose(self):
        from harness import transcript
        from harness_agent.runtime.session import stream_reply_text

        # Exact byte pattern captured from real DeepSeek V4.1 Flash OpenRouter traces:
        # U+FF5C + U+200B (ZERO WIDTH SPACE) + DSML + U+FF5C
        leaked = (
            "<\uff5c\u200bDSML\uff5c calls>\n"
            '<\uff5c\u200bDSML\uff5c invoke name="python">\n'
            '<\uff5c\u200bDSML\uff5c parameter name="code" string="true">\n'
            "# Check state\nprint(1 + 1)\n"
            "</\uff5c\u200bDSML\uff5c parameter>\n"
            "</\uff5c\u200bDSML\uff5c invoke>\n"
            "</\uff5c\u200bDSML\uff5c calls>"
        )
        self.assertTrue(protocol.looks_like_action(leaked))
        self.assertIsNone(stream_reply_text(leaked))
        parsed = protocol.parse_reply(leaked)
        self.assertEqual(parsed.kind, "python")
        self.assertIn("print(1 + 1)", parsed.body)

        # ASCII pipe + tool_calls variant with malformed body must never render as chat prose
        malformed_ascii = "<|DSML| tool_calls><|DSML| invoke name=\"unknown_tool\">x</|DSML| invoke></|DSML| tool_calls>"
        self.assertTrue(protocol.looks_like_action(malformed_ascii))
        shown = transcript.presentation({"text": malformed_ascii})
        self.assertEqual(shown["kind"], "invalid")
        self.assertEqual(shown["body"], "")


if __name__ == "__main__":
    unittest.main()
