"""Contract tests for the standalone L4-read-only `examples/digest-skill/` BT skill."""

from __future__ import annotations

import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "tests"),
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
    str(_ROOT / "packages" / "workspace"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.cli import main as cli_main  # noqa: E402
from harness_agent.memory import sources  # noqa: E402
from harness_agent.memory.state import Identity  # noqa: E402

EXAMPLE_DIR = _ROOT / "examples" / "digest-skill"
PROGRAM_PATH = EXAMPLE_DIR / "program.py"
TEST_PATH = EXAMPLE_DIR / "test.py"


class DigestSkillExampleTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {
                "HARNESS_DATA": str(self.root / "data"),
                "HARNESS_HOME": str(self.root / "home"),
                "GIT_CONFIG_GLOBAL": "/dev/null",
                "GIT_CONFIG_NOSYSTEM": "1",
            },
        )
        self._env.start()
        self._closables: list = []

    def tearDown(self):
        for obj in reversed(self._closables):
            try:
                obj.close()
            except Exception:
                pass
        self._closables.clear()
        self._env.stop()
        self._tmp.cleanup()

    def test_02_summarizes_feed_calendar_folder_and_local_sources(self):
        ns = runpy.run_path(str(PROGRAM_PATH))
        main = ns["main"]
        build_digest = ns["build_digest"]
        parse_markdown_log = ns["parse_markdown_log"]
        parse_json_log = ns["parse_json_log"]
        parse_rss_items = ns["parse_rss_items"]

        md_items = parse_markdown_log("# Ops\n- [08:00] Rotated keys\n", source="ops.md")
        self.assertEqual(len(md_items), 1)
        self.assertEqual(md_items[0]["tags"], ["Ops"])

        json_items = parse_json_log('{"event": "Sync complete", "summary": "42 files"}\n', source="sync.jsonl")
        self.assertEqual(len(json_items), 1)
        self.assertEqual(json_items[0]["title"], "Sync complete")
        self.assertEqual(json_items[0]["summary"], "42 files")

        rss_items = parse_rss_items(
            "<rss><channel><item><title>Harness <b>Release</b></title></item></channel></rss>",
            source="rss.xml",
        )
        self.assertEqual(rss_items[0]["title"], "Harness Release")

        t0 = 1_796_400_000.0
        ev_feed = {
            "seq": 10,
            "time": t0,
            "kind": "feed.new_item",
            "scope": "world",
            "place": "feeds",
            "data": {"feed_title": "Python Insider", "title": "Python 3.13.2"},
        }
        ev_cal = {
            "seq": 11,
            "time": t0 + 15.0,
            "kind": "calendar.due",
            "scope": "internal",
            "data": {"id": "cal-1", "title": "Weekly triage", "due_at": t0 + 15.0},
        }
        ev_folder = {
            "seq": 12,
            "time": t0 + 30.0,
            "kind": "folder.changed",
            "scope": "world",
            "place": "workspace",
            "data": {"files": ["notes.md", "events.jsonl"]},
        }

        hold = main(event=ev_feed, waiting=[ev_feed], now=t0 + 10.0, min_items=2, max_wait_s=60.0)
        self.assertTrue(hold.get("holding"))
        self.assertEqual(hold.get("recheck_in"), 50.0)

        busy = main(event=ev_feed, waiting=[ev_feed], now=t0 + 10.0, chat_busy=True, min_items=1)
        self.assertTrue(busy.get("holding"))
        self.assertTrue(busy.get("deferred_busy"))

        gate = main(
            event=ev_folder,
            waiting=[ev_feed, ev_cal, ev_folder],
            now=t0 + 30.0,
            min_items=3,
            match={"kinds": ["feed.new_item", "calendar.due", "folder.changed"]},
            mode="gate",
            date_label="2026-12-12",
        )
        self.assertTrue(gate.get("ready"))
        self.assertEqual(gate["consume_seqs"], [10, 11, 12])
        self.assertIn("Python 3.13.2", gate["summary"])
        self.assertIn("Weekly triage", gate["summary"])
        self.assertIn("notes.md, events.jsonl", gate["summary"])

        log_dir = self.root / "logs"
        log_dir.mkdir()
        (log_dir / "notes.md").write_text("- [09:00] Checked build\n", encoding="utf-8")
        combined = build_digest(sources=log_dir, events=[ev_feed], date_label="2026-12-12")
        self.assertIn("# Daily Digest (2026-12-12)", combined)
        self.assertIn("Checked build", combined)
        self.assertIn("Python 3.13.2", combined)

    def test_04_cli_skills_add_and_agent_adopt_test_in_isolated_env(self):
        # Ensure default identity exists before running CLI skills add & agent adopt --test
        ident = Identity("default")
        self.assertEqual(cli_main(["skills", "add", str(EXAMPLE_DIR)]), 0)
        self.assertEqual(cli_main(["agent", "adopt", "--test"]), 0)
        skill_dir = sources.global_skills_root() / "digest_skill"
        approved = sources.global_skill_approved_program(ident, "digest_skill", skill_dir)
        self.assertEqual(approved, skill_dir / "program.proposed.py", f"expected per-identity approval for {skill_dir}")


if __name__ == "__main__":
    unittest.main()
