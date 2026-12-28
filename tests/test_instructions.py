"""Instruction files (instructions.py): which are read, in what order, within what size, and what
the model gets."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import helpers  # noqa: F401
from harness import instructions


class InstructionFilesTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.data = self.base / "data"
        self.data.mkdir()
        patcher = mock.patch.dict(os.environ, {"HARNESS_DATA": str(self.data)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.repo = self.base / "repo"
        (self.repo / ".git").mkdir(parents=True)
        (self.repo / "pkg" / "sub").mkdir(parents=True)

    def write(self, path, text):
        path.write_text(text, encoding="utf-8")

    def test_files_from_the_user_and_the_root_down_to_the_folder(self):
        self.write(self.data / "AGENTS.md", "user rule\n@more.md\n")
        self.write(self.data / "more.md", "imported user rule")
        self.write(self.base / "AGENTS.md", "above the root: never read")
        self.write(self.repo / "AGENTS.md", "root rule\n<!-- for people -->\n`@not-an-import.md`\n")
        self.write(self.repo / "CLAUDE.md", "not read: AGENTS.md comes first")
        self.write(self.repo / "pkg" / "CLAUDE.md", "pkg rule")
        self.write(self.repo / "pkg" / "CLAUDE.local.md", "my local pkg rule")
        loaded = instructions.load(self.repo / "pkg", {})
        self.assertEqual([item.label for item in loaded.files][2:], ["AGENTS.md", "pkg/CLAUDE.md", "pkg/CLAUDE.local.md"])
        text = instructions.block(loaded)
        self.assertTrue(text.startswith(f"# AGENTS.md instructions for {self.repo / 'pkg'}\n\n<INSTRUCTIONS>\n"))
        for part in ("user rule", "imported user rule", "--- project-doc ---", "(from AGENTS.md)\nroot rule",
                     "pkg rule", "my local pkg rule", "`@not-an-import.md`"):
            self.assertIn(part, text)
        for absent in ("above the root", "AGENTS.md comes first", "for people"):
            self.assertNotIn(absent, text)
        self.assertLess(text.index("user rule"), text.index("root rule"))
        self.assertLess(text.index("root rule"), text.index("pkg rule"))

    def test_budget_cuts_and_tells_how_to_read_the_rest(self):
        self.write(self.repo / "AGENTS.md", "x" * 100)
        self.write(self.repo / "pkg" / "AGENTS.md", "never reached")
        loaded = instructions.load(self.repo / "pkg", {"max_bytes": 60})
        self.assertEqual([item.label for item in loaded.files], ["AGENTS.md"])
        self.assertTrue(loaded.files[0].cut)
        self.assertIn("Read it with read_file", loaded.files[0].text)
        self.assertEqual(len(loaded.warnings), 2)

    def test_settings_and_files_below_the_folder(self):
        self.write(self.data / "AGENTS.md", "user rule")
        self.write(self.repo / "AGENTS.md", "root rule")
        self.write(self.repo / "pkg" / "sub" / "AGENTS.md", "sub rule")
        self.assertEqual([item.label for item in instructions.load(self.repo, {"load": "user"}).files],
                         [f"~/{(self.data / 'AGENTS.md').relative_to(Path.home()).as_posix()}"]
                         if self.data.is_relative_to(Path.home()) else [(self.data / "AGENTS.md").as_posix()])
        self.assertEqual(instructions.load(self.repo, {"load": "off"}).files, [])
        self.assertNotIn("sub rule", instructions.block(instructions.load(self.repo, {})))
        told = set()
        found = instructions.nested(self.repo, "pkg/sub/main.py", {}, told)
        self.assertEqual([item.text for item in found], ["sub rule"])
        self.assertEqual(instructions.nested(self.repo, "pkg/sub/other.py", {}, told), [])

    def test_a_fence_inside_a_comment_does_not_bring_the_comment_back(self):
        self.write(self.repo / "notes.md", "internal test")
        self.write(self.repo / "AGENTS.md", "<!--\n```\n```\n@notes.md\n-->\nHello\n")
        loaded = instructions.load(self.repo, {"load": "all"})
        self.assertEqual([(item.label, item.text) for item in loaded.files if item.path.is_relative_to(self.repo.resolve())],
                         [("AGENTS.md", "Hello\n")])
        strip = instructions._without_comments
        self.assertEqual(strip("a\n<!-- one\n~~~\ntwo -->\nb\n~~~\n<!-- kept -->\n~~~\nc\n"),
                         "a\nb\n~~~\n<!-- kept -->\n~~~\nc\n")
        self.assertEqual(strip("  <!-- one --> \n<!-- two --> after\nline <!-- inline -->\n"),
                         "after\nline <!-- inline -->\n")
        self.assertEqual(strip("<!-- never closed\n```\n@notes.md\n```\n"), "<!-- never closed\n```\n@notes.md\n```\n")
        self.assertEqual(instructions._imports("<!-- never closed\n```\n@notes.md\n```\n@other.md\n"), ["other.md"])

    def test_an_at_sign_in_code_is_text(self):
        found = instructions._imports
        for name, text in {
            "a span of two backticks": "Here is an example: `` example @notes.md inside ``\n",
            "a span holding a backtick": "Write `` `@notes.md` `` to keep it literal.\n",
            "a span over two lines": "Run `npm install\n@notes.md` first.\n",
            "an indented block": "Example:\n\n    @notes.md\n\n    @notes.md\n\nEnd.\n",
            "an indented block at the start": "\t@notes.md\n",
            "a longer fence around a fence": "````markdown\n```text\n@notes.md\n```\n@notes.md\n````\n",
            "a tilde fence around backticks": "~~~\n```\n@notes.md\n~~~~\n",
            "a fence that never closes": "```\n@notes.md\n``` not the end\n@notes.md\n",
            "an indented block in a list": "- item\n\n      @notes.md\n",
        }.items():
            with self.subTest(name):
                self.assertEqual(found(text), [])
        for name, text in {
            "a line of its own": "@notes.md\n",
            "after a span": "See `this` and @notes.md and `that`.\n",
            "a backtick nothing closes, in another item": "- a ` alone\n- @notes.md\n- b ` alone\n",
            "after a closed fence": "```\ncode\n```\n@notes.md\n",
            "after a longer closing fence": "```\ncode\n`````\n@notes.md\n",
            "a paragraph of a list item": "- See these:\n\n    @notes.md\n",
            "a nested list item": "- Group\n    - @notes.md\n",
            "an indented line that goes on a paragraph": "Read\n    @notes.md\n",
            "backticks in a line that opens no fence": "``` a `b`\n@notes.md\n",
        }.items():
            with self.subTest(name):
                self.assertEqual(found(text), ["notes.md"])
        self.assertEqual(instructions._without_comments("Example:\n\n    <!-- kept -->\n"), "Example:\n\n    <!-- kept -->\n")
        self.write(self.repo / "notes.md", "internal test")
        self.write(self.repo / "AGENTS.md", "````markdown\n```text\n@notes.md\n```\n````\n\n    @notes.md\n\n`` a @notes.md ``\n")
        self.assertNotIn("notes.md", [item.label for item in instructions.load(self.repo, {}).files])

    def test_defaults_match_settings_schema_ssot(self):
        from harness import settings

        schema_inst = settings.SCHEMA["instructions"]
        self.assertEqual(set(instructions.DEFAULTS.keys()), set(schema_inst.keys()))
        for key, default in instructions.DEFAULTS.items():
            self.assertEqual(
                default,
                schema_inst[key][0],
                f"instructions.DEFAULTS[{key!r}] ({default!r}) drifted from settings.SCHEMA ({schema_inst[key][0]!r})",
            )

    def test_the_guide_gives_the_default_size(self):
        from harness import settings

        default = settings.SCHEMA["instructions"]["max_bytes"][0]
        docs = Path(__file__).resolve().parent.parent / "docs" / "src" / "content" / "docs"
        for page in (docs / "configure" / "instructions.md", docs / "zh-cn" / "configure" / "instructions.md"):
            text = page.read_text(encoding="utf-8")
            with self.subTest(page.relative_to(docs).as_posix()):
                self.assertIn(f"| `instructions.max_bytes` | `{default}` |", text)
                self.assertRegex(text, rf"`instructions\.max_bytes` ?[（(]{default}\D")
