"""Deterministic offline unit tests for examples/digest-skill."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from skills.digest import DigestSkill  # noqa: E402
from skills.digest.program import (  # noqa: E402
    build_digest,
    collect_digest_items,
    format_digest,
    parse_json_log,
    parse_markdown_log,
    parse_rss_items,
)


class DigestSkillTests(unittest.TestCase):
    def test_parse_markdown_log_extracts_sections_bullets_and_dated_lines(self):
        md = (
            "# Engineering\n"
            "- [09:00] Fixed cache invalidation\n"
            "* Plain bullet item\n"
            "2026-03-01T12:30:00Z Deployed patch\n"
        )
        items = parse_markdown_log(md, source="work.md")
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0].timestamp, "09:00")
        self.assertEqual(items[0].title, "Fixed cache invalidation")
        self.assertEqual(items[0].tags, ("Engineering",))
        self.assertEqual(items[1].title, "Plain bullet item")
        self.assertEqual(items[2].timestamp, "2026-03-01T12:30:00Z")
        self.assertEqual(items[2].title, "Deployed patch")

    def test_parse_json_log_supports_array_wrapped_and_jsonl(self):
        arr = '[{"title": "Alpha", "ts": "10:00", "tags": ["ci"]}, {"message": "Beta", "level": "WARN"}]'
        items_arr = parse_json_log(arr, source="arr.json")
        self.assertEqual([i.title for i in items_arr], ["Alpha", "Beta"])
        self.assertEqual(items_arr[0].tags, ("ci",))
        self.assertEqual(items_arr[1].tags, ("warn",))

        wrapped = '{"events": [{"event": "Sync complete", "summary": "42 files"}]}'
        items_wrapped = parse_json_log(wrapped, source="wrapped.json")
        self.assertEqual(len(items_wrapped), 1)
        self.assertEqual(items_wrapped[0].summary, "42 files")

        jsonl = '{"title": "First"}\nnot-json\n{"message": "Second"}\n'
        items_jsonl = parse_json_log(jsonl, source="stream.jsonl")
        self.assertEqual([i.title for i in items_jsonl], ["First", "Second"])

    def test_parse_rss_and_atom_feeds(self):
        rss = (
            "<rss version='2.0'><channel><item>"
            "<title>Harness <b>Release</b></title>"
            "<pubDate>Tue, 03 Mar 2026 08:00:00 GMT</pubDate>"
            "<link>https://example.org/release</link>"
            "<description>New stdlib cookbook examples.</description>"
            "</item></channel></rss>"
        )
        rss_items = parse_rss_items(rss, source="news.rss")
        self.assertEqual(len(rss_items), 1)
        self.assertEqual(rss_items[0].title, "Harness Release")
        self.assertIn("New stdlib cookbook examples.", rss_items[0].summary)
        self.assertIn("https://example.org/release", rss_items[0].summary)

        atom = (
            '<feed xmlns="http://www.w3.org/2005/Atom">'
            '<entry><title>Atom Entry</title><updated>2026-03-03T09:00:00Z</updated>'
            '<link href="https://example.org/atom"/><summary>Compact summary.</summary></entry>'
            "</feed>"
        )
        atom_items = parse_rss_items(atom, source="atom.xml")
        self.assertEqual(len(atom_items), 1)
        self.assertEqual(atom_items[0].title, "Atom Entry")
        self.assertEqual(atom_items[0].timestamp, "2026-03-03T09:00:00Z")
        self.assertIn("https://example.org/atom", atom_items[0].summary)

    def test_build_digest_and_mixin_summarize_mixed_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "01-notes.md").write_text("# Ops\n- [08:15] Rotated logs\n", encoding="utf-8")
            (root / "02-events.jsonl").write_text('{"title": "Nightly backup", "level": "ok"}\n', encoding="utf-8")
            (root / "03-feed.xml").write_text(
                "<rss><channel><item><title>Security Advisory</title></item></channel></rss>",
                encoding="utf-8",
            )
            (root / "ignored.txt").write_text("not parsed", encoding="utf-8")

            collected = collect_digest_items(root)
            self.assertEqual(len(collected), 3)

            digest = DigestSkill().summarize_digest(root, title="Morning Brief", date_label="2026-03-03")
            self.assertIn("# Morning Brief (2026-03-03)", digest)
            self.assertIn("Total items: 3 across 3 source(s).", digest)
            self.assertIn("## 01-notes.md (1)", digest)
            self.assertIn("## 02-events.jsonl (1)", digest)
            self.assertIn("## 03-feed.xml (1)", digest)
            self.assertNotIn("ignored.txt", digest)

            capped = build_digest(root, date_label="2026-03-03", max_items=2)
            self.assertIn("Total items: 2 across 2 source(s).", capped)

    def test_format_digest_empty_state(self):
        out = format_digest([], title="Daily Digest", date_label="2026-03-03")
        self.assertEqual(out, "# Daily Digest (2026-03-03)\n\nNo items found.")

    def test_standalone_skill_test_and_skill_md_contract(self):
        skill_dir = PKG_ROOT / "skills" / "digest"
        skill_md = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(skill_md.startswith("---\nname: digest\n"))

        program_src = (skill_dir / "program.py").read_text(encoding="utf-8")
        self.assertNotIn('if __name__ == "__main__":', program_src)

        proc = subprocess.run(
            [sys.executable, str(skill_dir / "test.py")],
            cwd=skill_dir,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, f"standalone test.py failed:\n{proc.stdout}\n{proc.stderr}")


if __name__ == "__main__":
    unittest.main()
