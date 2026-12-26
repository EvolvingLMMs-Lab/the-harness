"""Offline contract & regression tests for Autonomy Phase 3 (Local Multi-Agent Commons)
and Phase 4 (Universal World Watch / Feeds + Passive Private Showcase):
1. Real ASP v0 CommonsSpace multi-agent broadcast, anti-echo, reactions, rooms, presence,
   owner participation, and strict L4 privacy isolation in shared rooms.
2. Zero-domain-prior FeedWatch (RSS 2.0, Atom 1.0, JSON Feed, generic HTML delta) with
   zero-LLM-cost delta detection and L4 authority enforcement.
3. Passive Showcase (Markdown, HTML, SVG, workspace file copy), zero chat spam, L4 boundary.
4. Cross-frontend SSOT parity across Host HTTP API, Desktop App JS, Terminal TUI, and CLI.
5. Single-brain `turn.settled` scoping to `main` and first-person sleep wake wording.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from unittest import TestCase, mock

import helpers  # noqa: F401



class Phase34CommonsFeedsShowcaseTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(
            os.environ,
            {"HARNESS_HOME": self.tmp.name, "HARNESS_DATA": self.tmp.name},
        )
        self.env.start()
        self.closables = []

    def tearDown(self):
        for obj in reversed(self.closables):
            try:
                obj.close()
            except Exception:
                pass
        self.env.stop()
        self.tmp.cleanup()

    def test_14_feed_source_type_detection_and_legacy_fallback(self):
        from harness_agent.places.feeds import FeedWatch, parse_feed_payload, parse_feed_payload_with_type

        rss = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>Harbor RSS</title>
        <item><guid>r1</guid><title>Tide Note</title><link>http://x/1</link><pubDate>Sat, 05 Dec 2026 10:00:00 GMT</pubDate><description>Low tide.</description></item>
        </channel></rss>"""
        atom = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>Lab Atom</title>
        <entry><id>a1</id><title>Release</title><link href="http://x/a1"/><updated>2026-12-05T11:00:00Z</updated><summary>Notes</summary></entry>
        </feed>"""
        jfeed = json.dumps({
            "version": "https://jsonfeed.org/version/1.1",
            "title": "JSON Feed",
            "items": [{"id": "j1", "title": "Sketch", "url": "http://x/j1", "date_published": "2026-12-05T12:00:00Z", "summary": "Line"}],
        }).encode("utf-8")
        html = b"<html><head><title>Plain Page</title></head><body><p>Snapshot text.</p></body></html>"

        self.assertEqual(parse_feed_payload_with_type(rss, "http://x/rss")[2], "rss")
        self.assertEqual(parse_feed_payload_with_type(atom, "http://x/atom")[2], "atom")
        self.assertEqual(parse_feed_payload_with_type(jfeed, "http://x/feed.json", content_type="application/json")[2], "json")
        self.assertEqual(parse_feed_payload_with_type(html, "http://x/page", content_type="text/html")[2], "html")
        # Backward-compatible 2-tuple helper stays unchanged
        self.assertEqual(len(parse_feed_payload(rss, "http://x/rss")), 2)

        payloads = {
            "http://example.test/rss": (rss, "application/rss+xml"),
            "http://example.test/page": (html, "text/html"),
        }
        store_dir = Path(self.tmp.name) / "feeds_types"
        watch = FeedWatch(store_dir, fetcher=lambda u: payloads[u], scope="shared")
        sub_rss = watch.subscribe("http://example.test/rss", added_by="Neon")
        sub_html = watch.subscribe("http://example.test/page", added_by="Grok")
        self.assertEqual(sub_rss["subscribed"]["source_type"], "rss")
        self.assertEqual(sub_rss["subscribed"]["added_by"], "Neon")
        self.assertEqual(sub_rss["subscribed"]["scope"], "shared")
        self.assertEqual(sub_html["subscribed"]["source_type"], "html")
        self.assertEqual(sub_html["subscribed"]["added_by"], "Grok")

        # Reload from disk preserves source_type and added_by
        reloaded = FeedWatch(store_dir, fetcher=lambda u: payloads[u], scope="shared")
        by_url = {f["url"]: f for f in reloaded.list()}
        self.assertEqual(by_url["http://example.test/rss"]["source_type"], "rss")
        self.assertEqual(by_url["http://example.test/rss"]["added_by"], "Neon")
        self.assertEqual(by_url["http://example.test/page"]["source_type"], "html")
        self.assertEqual(by_url["http://example.test/page"]["added_by"], "Grok")
        items = reloaded.read_items()
        self.assertTrue(all(it.get("scope") == "shared" and it.get("source_type") in ("rss", "html") for it in items))

        # Legacy feeds.json without source_type infers "html" for page-* items and None otherwise
        legacy_dir = Path(self.tmp.name) / "feeds_legacy"
        legacy_dir.mkdir(parents=True, exist_ok=True)
        (legacy_dir / "feeds.json").write_text(json.dumps({
            "feeds": [
                {"id": "f_page", "url": "http://legacy/p", "title": "P", "items": [{"id": "page-1234", "title": "P"}]},
                {"id": "f_unknown", "url": "http://legacy/u", "title": "U", "items": [{"id": "guid-1", "title": "U"}]},
            ]
        }), encoding="utf-8")
        legacy_watch = FeedWatch(legacy_dir)
        legacy_by_id = {f["id"]: f for f in legacy_watch.list()}
        self.assertEqual(legacy_by_id["f_page"]["source_type"], "html")
        self.assertIsNone(legacy_by_id["f_unknown"]["source_type"])
        self.assertEqual(legacy_by_id["f_page"]["scope"], "personal")

    def test_16_html_feed_replaces_single_snapshot_and_normalizes_legacy_rows(self):
        from harness_agent.places.feeds import FeedWatch

        now = [1_750_000_000.0]
        pages = {
            "html": b"<html><head><title>Godly</title></head><body><p>Hero v1</p></body></html>",
            "rss": (
                b"<?xml version='1.0'?><rss version='2.0'><channel><title>Lab RSS</title>"
                b"<item><guid>r1</guid><title>Post 1</title><link>http://example.test/1</link><description>One</description></item>"
                b"</channel></rss>"
            ),
        }

        def _fetch(url: str) -> tuple[bytes, str]:
            if url.endswith("/rss"):
                return pages["rss"], "application/rss+xml"
            return pages["html"], "text/html"

        store_dir = Path(self.tmp.name) / "feeds_html_single"
        watch = FeedWatch(store_dir, clock=lambda: now[0], fetcher=_fetch, scope="shared")

        sub_html = watch.subscribe("http://example.test/godly", interval_seconds=60)
        sub_rss = watch.subscribe("http://example.test/rss", interval_seconds=60)
        html_fid = sub_html["subscribed"]["id"]
        rss_fid = sub_rss["subscribed"]["id"]

        self.assertEqual(sub_html["subscribed"]["source_type"], "html")
        self.assertEqual(sub_html["subscribed"]["item_count"], 1)

        # HTML page changes 3 times -> each change emits 1 delta, while stored items stay strictly 1 (latest in-place).
        for idx, body in enumerate(("Hero v2", "Hero v3", "Hero v4"), start=1):
            now[0] += 120.0
            pages["html"] = f"<html><head><title>Godly</title></head><body><p>{body}</p></body></html>".encode("utf-8")
            deltas = watch.poll(html_fid, force=True)
            self.assertEqual(len(deltas), 1)
            self.assertIn(body, deltas[0]["summary"])
            self.assertEqual(deltas[0]["source_type"], "html")

            by_id = {f["id"]: f for f in watch.list()}
            self.assertEqual(by_id[html_fid]["item_count"], 1)
            self.assertIn(body, by_id[html_fid]["latest"]["summary"])
            html_items = watch.read_items(html_fid, limit=20)
            self.assertEqual(len(html_items), 1)
            self.assertIn(body, html_items[0]["summary"])

            # Meanwhile RSS continues accumulating distinct items up to MAX_ITEMS_PER_FEED.
            rss_entries = "".join(
                f"<item><guid>r{n}</guid><title>Post {n}</title><link>http://example.test/{n}</link><description>Body {n}</description></item>"
                for n in range(1, idx + 2)
            )
            pages["rss"] = f"<?xml version='1.0'?><rss version='2.0'><channel><title>Lab RSS</title>{rss_entries}</channel></rss>".encode("utf-8")
            rss_deltas = watch.poll(rss_fid, force=True)
            self.assertEqual(len(rss_deltas), 1)

        # Mixed feed_items never stacks duplicate HTML snapshots; RSS has all 4 items.
        mixed = watch.read_items(limit=20)
        self.assertEqual(sum(1 for it in mixed if it["feed_id"] == html_fid), 1)
        self.assertEqual(sum(1 for it in mixed if it["feed_id"] == rss_fid), 4)

        # Persisted feeds.json also keeps only 1 HTML snapshot and 4 RSS items after reload.
        reloaded = FeedWatch(store_dir, clock=lambda: now[0], fetcher=_fetch, scope="shared")
        reloaded_by_id = {f["id"]: f for f in reloaded.list()}
        self.assertEqual(reloaded_by_id[html_fid]["item_count"], 1)
        self.assertIn("Hero v4", reloaded_by_id[html_fid]["latest"]["summary"])
        self.assertEqual(reloaded_by_id[rss_fid]["item_count"], 4)

        # Legacy feeds.json with 5 pre-existing HTML snapshots normalizes cleanly on load/list/read.
        legacy_dir = Path(self.tmp.name) / "feeds_html_legacy_multi"
        legacy_dir.mkdir(parents=True, exist_ok=True)
        (legacy_dir / "feeds.json").write_text(json.dumps({
            "feeds": [
                {
                    "id": "f_explicit_html",
                    "url": "http://legacy.test/godly",
                    "title": "Godly",
                    "source_type": "html",
                    "items": [
                        {"id": f"page-{i}", "title": "Godly", "link": "http://legacy.test/godly", "summary": f"Snap {i}", "seen_at": 100.0 + i * 10.0}
                        for i in (3, 5, 1, 4, 2)
                    ],
                },
                {
                    "id": "f_inferred_html",
                    "url": "http://legacy.test/inferred",
                    "title": "Inferred",
                    "items": [
                        {"id": f"page-a{i}", "title": "Inferred", "link": "http://legacy.test/inferred", "summary": f"Old {i}", "seen_at": 500.0 - i * 10.0}
                        for i in range(5)
                    ],
                },
            ]
        }), encoding="utf-8")

        legacy_watch = FeedWatch(legacy_dir, clock=lambda: now[0], fetcher=_fetch, scope="shared")
        leg_by_id = {f["id"]: f for f in legacy_watch.list()}
        self.assertEqual(leg_by_id["f_explicit_html"]["item_count"], 1)
        self.assertEqual(leg_by_id["f_explicit_html"]["latest"]["id"], "page-5")
        self.assertEqual(leg_by_id["f_inferred_html"]["source_type"], "html")
        self.assertEqual(leg_by_id["f_inferred_html"]["item_count"], 1)
        self.assertEqual(leg_by_id["f_inferred_html"]["latest"]["id"], "page-a0")

        leg_mixed = legacy_watch.read_items(limit=20)
        self.assertEqual(len(leg_mixed), 2)
        self.assertEqual({it["id"] for it in leg_mixed}, {"page-5", "page-a0"})


if __name__ == "__main__":
    import unittest
    unittest.main()
