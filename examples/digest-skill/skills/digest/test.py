"""Self-contained stdlib test for Ghost Bot's `run_test()` and standalone execution."""

from __future__ import annotations

from pathlib import Path
import tempfile

if "build_digest" not in globals():
    from program import build_digest, parse_json_log, parse_markdown_log, parse_rss_items


def run_checks() -> None:
    md_items = parse_markdown_log("# Work\n- [09:30] Shipped digest skill\n", source="notes.md")
    assert len(md_items) == 1
    assert md_items[0].timestamp == "09:30"
    assert md_items[0].tags == ("Work",)

    json_items = parse_json_log('{"title": "Build passed", "level": "info"}\n', source="ci.jsonl")
    assert len(json_items) == 1
    assert json_items[0].tags == ("info",)

    rss_items = parse_rss_items(
        "<rss><channel><item><title>Release 1.0</title><pubDate>Mon, 01 Jan 2026</pubDate></item></channel></rss>",
        source="feed.xml",
    )
    assert len(rss_items) == 1
    assert rss_items[0].title == "Release 1.0"

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "a.md").write_text("- [10:00] Checked logs\n", encoding="utf-8")
        digest = build_digest(root, date_label="2026-01-01")
        assert "# Daily Digest (2026-01-01)" in digest
        assert "Checked logs" in digest


run_checks()
