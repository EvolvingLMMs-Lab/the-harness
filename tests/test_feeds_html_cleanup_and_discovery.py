"""Offline regression & contract tests for FeedWatch HTML cleanup, boilerplate
stability, and stdlib `<link rel="alternate">` feed auto-discovery.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
from unittest import TestCase, mock

import helpers  # noqa: F401


RSS_SAMPLE = (
    b"<?xml version='1.0' encoding='utf-8'?>"
    b"<rss version='2.0'><channel><title>Design &amp; Craft RSS</title>"
    b"<item><guid>r1</guid><title><![CDATA[AT&amp;T &mdash; Issue #1]]></title>"
    b"<link>https://example.test/post-1</link>"
    b"<description><![CDATA[<style>.x{color:red}</style><p>Don&#8217;t miss "
    b"this &amp; that.</p><script>alert(1)</script>]]></description></item>"
    b"</channel></rss>"
)

ATOM_SAMPLE = (
    b"<?xml version='1.0' encoding='utf-8'?>"
    b"<feed xmlns='http://www.w3.org/2005/Atom'><title>Lab &amp; Notes Atom</title>"
    b"<entry><id>a1</id><title>Release &quot;v2&quot;</title>"
    b"<link href='https://example.test/a1'/>"
    b"<updated>2026-12-07T08:00:00Z</updated>"
    b"<summary type='html'>&lt;p&gt;Clean &amp;amp; fast &amp;mdash; zero CSS.&lt;/p&gt;"
    b"&lt;noscript&gt;Enable JS&lt;/noscript&gt;</summary></entry>"
    b"</feed>"
)

JSON_FEED_SAMPLE = json.dumps({
    "version": "https://jsonfeed.org/version/1.1",
    "title": "Craft JSON Feed",
    "items": [
        {
            "id": "j1",
            "title": "New Layout",
            "url": "https://example.test/j1",
            "content_html": (
                "<style>body{background:#000}</style>"
                "<p>Hello &amp; welcome&#8212;clean summary.</p>"
                "<svg><path d='M0 0'/><text>SVG_NOISE</text></svg>"
            ),
            "date_published": "2026-12-07T08:00:00Z",
        }
    ],
}).encode("utf-8")


class FeedsHtmlCleanupAndDiscoveryTests(TestCase):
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

    def test_01_strip_html_removes_non_content_blocks_comments_unclosed_and_decodes_entities(self):
        from harness_agent.places.feeds import _strip_html, parse_feed_payload_with_type

        raw = (
            "<!-- secret comment -->"
            "<style>.hero > .btn { color: red; content: '</p>'; }</style>"
            "<script>window.__DATA__ = { secret: true };</script>"
            "<noscript>Please enable JavaScript</noscript>"
            "<svg viewBox='0 0 10 10'><title>Icon</title><text>SVG_NOISE</text></svg>"
            "<template><div>TEMPLATE_NOISE</div></template>"
            "<p>Don&#8217;t panic &amp; carry a towel &mdash; 100&nbsp;percent.</p>"
        )
        cleaned = _strip_html(raw, limit=400)
        self.assertEqual(cleaned, "Don’t panic & carry a towel — 100 percent.")
        for noise in (
            "secret comment",
            "color: red",
            "__DATA__",
            "enable JavaScript",
            "SVG_NOISE",
            "TEMPLATE_NOISE",
            "&amp;",
            "&mdash;",
            "&#8217;",
        ):
            self.assertNotIn(noise, cleaned)

        # Unclosed trailing <style> / <script> (e.g. truncated at MAX_FETCH_BYTES) never leaks CSS/JS.
        truncated = (
            "<p>Real visible text</p>"
            "<style>:root{--a:1;} .awwwards-card{display:grid;background:#111"
        )
        self.assertEqual(_strip_html(truncated, limit=400), "Real visible text")

        truncated_script = "<p>Visible</p><script>const huge = 'never_leak"
        self.assertEqual(_strip_html(truncated_script, limit=400), "Visible")

        # Plain text without HTML tags stays intact (including literal < and > comparisons).
        self.assertEqual(_strip_html("3 < 5 and 7 > 2", limit=400), "3 < 5 and 7 > 2")
        self.assertEqual(_strip_html("Simple   plain\ntext", limit=400), "Simple plain text")

        # RSS / Atom / JSON Feed summaries decode HTML entities & strip non-content blocks cleanly.
        t_rss, i_rss, st_rss = parse_feed_payload_with_type(RSS_SAMPLE, "https://example.test/rss.xml")
        self.assertEqual(st_rss, "rss")
        self.assertEqual(t_rss, "Design & Craft RSS")
        self.assertEqual(i_rss[0]["title"], "AT&T — Issue #1")
        self.assertEqual(i_rss[0]["summary"], "Don’t miss this & that.")

        t_atom, i_atom, st_atom = parse_feed_payload_with_type(ATOM_SAMPLE, "https://example.test/atom.xml")
        self.assertEqual(st_atom, "atom")
        self.assertEqual(t_atom, "Lab & Notes Atom")
        self.assertEqual(i_atom[0]["title"], 'Release "v2"')
        self.assertEqual(i_atom[0]["summary"], "Clean & fast — zero CSS.")

        t_jf, i_jf, st_jf = parse_feed_payload_with_type(
            JSON_FEED_SAMPLE,
            "https://example.test/feed.json",
            content_type="application/feed+json",
        )
        self.assertEqual(st_jf, "json")
        self.assertEqual(t_jf, "Craft JSON Feed")
        self.assertEqual(i_jf[0]["summary"], "Hello & welcome—clean summary.")

    def test_02_webpage_html_boilerplate_stability_and_main_content_preference(self):
        from harness_agent.places.feeds import FeedWatch, parse_feed_payload_with_type

        def _render_page(sponsor_banner: str, main_text: str) -> bytes:
            return (
                "<!doctype html><html><head>"
                "<!-- <title>Commented Fake Title</title> -->"
                "<title>Godly &amp; Showcase</title>"
                "<style>:root{--bg:#000} .banner{color:red} body{margin:0}</style>"
                "<script>window.SPONSOR='" + sponsor_banner + "';</script>"
                "</head><body>"
                f"<header><nav>Jobs: {sponsor_banner}</nav></header>"
                f"<aside>Sponsored slot: {sponsor_banner}</aside>"
                "<main>"
                f"<nav>Inline filter: {sponsor_banner}</nav>"
                f"<article><h1>Featured</h1><p>{main_text}</p>"
                f"<footer>Card ad: {sponsor_banner}</footer></article>"
                "<svg><title>Logo Icon</title><text>SVG_ICON</text></svg>"
                "</main>"
                f"<footer>Copyright 2026 | Hiring: {sponsor_banner}</footer>"
                "</body></html>"
            ).encode("utf-8")

        p1_title, p1_items, p1_type = parse_feed_payload_with_type(
            _render_page("Acme Hiring #1", "Minimal typography study"),
            "https://godly.example/",
            content_type="text/html",
        )
        p2_title, p2_items, p2_type = parse_feed_payload_with_type(
            _render_page("Globex Sponsor #99", "Minimal typography study"),
            "https://godly.example/",
            content_type="text/html",
        )
        self.assertEqual(p1_type, "html")
        self.assertEqual(p1_title, "Godly & Showcase")
        self.assertEqual(p1_items[0]["id"], p2_items[0]["id"])
        self.assertEqual(p1_items[0]["summary"], p2_items[0]["summary"])
        self.assertIn("Minimal typography study", p1_items[0]["summary"])
        for noise in ("Acme Hiring", "Globex Sponsor", "--bg:#000", "SVG_ICON", "Logo Icon"):
            self.assertNotIn(noise, p1_items[0]["summary"])

        # End-to-end FeedWatch polling: rotating chrome -> 0 deltas; changing <main> -> 1 delta, 1 snapshot.
        now = [1_750_000_000.0]
        current_html = [_render_page("Sponsor A", "Edition One")]
        watch = FeedWatch(
            Path(self.tmp.name) / "watch_html",
            clock=lambda: now[0],
            fetcher=lambda _u: (current_html[0], "text/html"),
        )
        sub = watch.subscribe("https://godly.example/", interval_seconds=60)
        fid = sub["subscribed"]["id"]
        self.assertEqual(sub["subscribed"]["source_type"], "html")
        self.assertIn("warning", sub)

        # Sponsor/nav/header/footer/aside changes only -> 0 deltas!
        for banner in ("Sponsor B", "Sponsor C", "Sponsor D"):
            now[0] += 120.0
            current_html[0] = _render_page(banner, "Edition One")
            self.assertEqual(watch.poll(fid, force=True), [])

        # Genuine <main> update -> exactly 1 delta and still 1 stored snapshot.
        now[0] += 120.0
        current_html[0] = _render_page("Sponsor D", "Edition Two")
        deltas = watch.poll(fid, force=True)
        self.assertEqual(len(deltas), 1)
        self.assertIn("Edition Two", deltas[0]["summary"])
        self.assertEqual(len(watch.read_items(fid)), 1)

        # Simple <body><p>...</p></body> without <main>/<article> still detects changes.
        simple_pages = [b"<html><head><title>Simple</title></head><body><p>Alpha</p></body></html>"]
        simple_watch = FeedWatch(
            Path(self.tmp.name) / "watch_simple",
            clock=lambda: now[0],
            fetcher=lambda _u: (simple_pages[0], "text/html"),
        )
        s_sub = simple_watch.subscribe("https://simple.example/", interval_seconds=60)
        s_fid = s_sub["subscribed"]["id"]
        self.assertEqual(simple_watch.read_items(s_fid)[0]["summary"], "Alpha")
        now[0] += 120.0
        simple_pages[0] = b"<html><head><title>Simple</title></head><body><p>Beta</p></body></html>"
        s_deltas = simple_watch.poll(s_fid, force=True)
        self.assertEqual(len(s_deltas), 1)
        self.assertEqual(s_deltas[0]["summary"], "Beta")

        # Fallback: page whose only text is inside <header> does NOT produce an empty summary,
        # while still excluding <head>/<style>/<script>.
        header_only = (
            b"<html><head><title>Header Only</title><style>.x{color:blue}</style></head>"
            b"<body><header><h1>Announcement Banner</h1></header><script>var k=1;</script></body></html>"
        )
        _, h_items, h_type = parse_feed_payload_with_type(
            header_only,
            "https://header-only.example/",
            content_type="text/html",
        )
        self.assertEqual(h_type, "html")
        self.assertEqual(h_items[0]["summary"], "Announcement Banner")

    def test_03_discover_alternate_feeds_filtering_resolution_and_dedup(self):
        from harness_agent.places.feeds import discover_alternate_feeds

        html = b"""<!doctype html>
        <html><head>
          <link rel="stylesheet" type="text/css" href="/app.css">
          <link rel="alternate" type="text/html" hreflang="fr" href="/fr/">
          <link rel="alternate" type="application/json+oembed" href="/oembed.json">
          <link rel="alternate" type="application/rss+xml" href="javascript:alert(1)">
          <link rel="alternate" type="application/rss+xml" href="mailto:feeds@example.test">
          <link rel="alternate" type="application/rss+xml" href="https://blog.example.test/posts/">
          <link rel="alternate" type="application/rss+xml; charset=UTF-8" href="/rss.xml">
          <link rel="alternate home" type="application/atom+xml" href="atom.xml">
          <link rel="alternate" type="application/feed+json" href="https://feeds.cdn.test/main.json">
          <link rel="alternate" type="application/rss+xml" href="https://blog.example.test/rss.xml">
        </head><body><p>Blog home</p></body></html>"""

        discovered = discover_alternate_feeds(html, "https://blog.example.test/posts/")
        self.assertEqual(
            discovered,
            [
                "https://blog.example.test/rss.xml",
                "https://blog.example.test/posts/atom.xml",
                "https://feeds.cdn.test/main.json",
            ],
        )

    def test_04_subscribe_auto_discovery_upgrade_persistence_and_custom_title(self):
        from harness_agent.places.feeds import FeedWatch

        pages = {
            "https://site-rss.example/": (
                b"<html><head><title>Site Home</title>"
                b"<link rel='alternate' type='application/rss+xml' href='/feed.xml'></head>"
                b"<body><p>Welcome</p></body></html>",
                "text/html",
            ),
            "https://site-rss.example/feed.xml": (RSS_SAMPLE, "application/rss+xml"),
            "https://site-atom.example/blog": (
                b"<html><head><title>Blog Home</title>"
                b"<link rel='alternate' type='application/atom+xml' href='atom.xml'></head>"
                b"<body><p>Blog</p></body></html>",
                "text/html",
            ),
            "https://site-atom.example/atom.xml": (ATOM_SAMPLE, "application/atom+xml"),
            "https://site-json.example/": (
                b"<html><head><title>Craft Home</title>"
                b"<link rel='alternate' type='application/feed+json' href='https://cdn.example/feed.json'></head>"
                b"<body><p>Craft</p></body></html>",
                "text/html",
            ),
            "https://cdn.example/feed.json": (JSON_FEED_SAMPLE, "application/feed+json"),
        }

        store_dir = Path(self.tmp.name) / "watch_discover"
        watch = FeedWatch(store_dir, fetcher=lambda u: pages[u])

        # 1. RSS upgrade without custom title adopts feed title and sets discovered_from (no warning).
        res_rss = watch.subscribe("https://site-rss.example/", added_by="Neon")
        self.assertNotIn("warning", res_rss)
        self.assertEqual(res_rss["discovered_from"], "https://site-rss.example/")
        self.assertEqual(res_rss["subscribed"]["url"], "https://site-rss.example/feed.xml")
        self.assertEqual(res_rss["subscribed"]["discovered_from"], "https://site-rss.example/")
        self.assertEqual(res_rss["subscribed"]["source_type"], "rss")
        self.assertEqual(res_rss["subscribed"]["title"], "Design & Craft RSS")
        self.assertEqual(res_rss["subscribed"]["item_count"], 1)

        # 2. Atom upgrade WITH custom title preserves caller's custom title.
        res_atom = watch.subscribe("https://site-atom.example/blog", title="My Lab Atom")
        self.assertNotIn("warning", res_atom)
        self.assertEqual(res_atom["discovered_from"], "https://site-atom.example/blog")
        self.assertEqual(res_atom["subscribed"]["url"], "https://site-atom.example/atom.xml")
        self.assertEqual(res_atom["subscribed"]["source_type"], "atom")
        self.assertEqual(res_atom["subscribed"]["title"], "My Lab Atom")

        # 3. JSON Feed upgrade across domain.
        res_json = watch.subscribe("https://site-json.example/")
        self.assertNotIn("warning", res_json)
        self.assertEqual(res_json["discovered_from"], "https://site-json.example/")
        self.assertEqual(res_json["subscribed"]["url"], "https://cdn.example/feed.json")
        self.assertEqual(res_json["subscribed"]["source_type"], "json")
        self.assertEqual(res_json["subscribed"]["title"], "Craft JSON Feed")

        # 4. Persisted discovered_from survives reload and appears in list().
        reloaded = FeedWatch(store_dir, fetcher=lambda u: pages[u])
        by_url = {f["url"]: f for f in reloaded.list()}
        self.assertEqual(by_url["https://site-rss.example/feed.xml"]["discovered_from"], "https://site-rss.example/")
        self.assertEqual(by_url["https://site-atom.example/atom.xml"]["discovered_from"], "https://site-atom.example/blog")
        self.assertEqual(by_url["https://cdn.example/feed.json"]["discovered_from"], "https://site-json.example/")

    def test_05_broken_or_html_alternates_fallback_warning_candidate_cap_and_error_behavior(self):
        from harness_agent.places.feeds import FeedWatch

        fetched: list[str] = []

        def _fetcher(url: str) -> tuple[bytes, str]:
            fetched.append(url)
            if url == "https://second-works.example/":
                return (
                    b"<html><head>"
                    b"<link rel='alternate' type='application/rss+xml' href='/broken.xml'>"
                    b"<link rel='alternate' type='application/rss+xml' href='/html-fake.xml'>"
                    b"<link rel='alternate' type='application/atom+xml' href='/real-atom.xml'>"
                    b"</head><body><p>Home</p></body></html>",
                    "text/html",
                )
            if url == "https://second-works.example/broken.xml":
                raise RuntimeError("HTTP 404")
            if url == "https://second-works.example/html-fake.xml":
                return (b"<html><body><p>Actually HTML</p></body></html>", "text/html")
            if url == "https://second-works.example/real-atom.xml":
                return (ATOM_SAMPLE, "application/atom+xml")
            if url == "https://many-broken.example/":
                return (
                    b"<html><head><title>Many Broken</title>"
                    b"<link rel='alternate' type='application/rss+xml' href='/c1.xml'>"
                    b"<link rel='alternate' type='application/rss+xml' href='/c2.xml'>"
                    b"<link rel='alternate' type='application/rss+xml' href='/c3.xml'>"
                    b"<link rel='alternate' type='application/rss+xml' href='/c4.xml'>"
                    b"<link rel='alternate' type='application/rss+xml' href='/c5.xml'>"
                    b"</head><body><main><p>Still readable HTML</p></main></body></html>",
                    "text/html",
                )
            if url.startswith("https://many-broken.example/c"):
                raise RuntimeError("HTTP 500")
            if url == "https://down.example/":
                raise RuntimeError("connection refused")
            if url == "https://direct-rss.example/rss.xml":
                return (RSS_SAMPLE, "application/rss+xml")
            raise AssertionError(f"unexpected URL fetch: {url}")

        watch = FeedWatch(Path(self.tmp.name) / "watch_fallback", fetcher=_fetcher)

        # Skips broken 404 & HTML-only candidate, upgrades cleanly on 3rd candidate.
        res_ok = watch.subscribe("https://second-works.example/")
        self.assertEqual(res_ok["subscribed"]["url"], "https://second-works.example/real-atom.xml")
        self.assertEqual(res_ok["subscribed"]["source_type"], "atom")
        self.assertEqual(res_ok["discovered_from"], "https://second-works.example/")
        self.assertNotIn("warning", res_ok)

        # Capped at 3 candidate attempts; falls back to html with factual warning.
        fetched.clear()
        res_cap = watch.subscribe("https://many-broken.example/")
        self.assertEqual(res_cap["subscribed"]["url"], "https://many-broken.example/")
        self.assertEqual(res_cap["subscribed"]["source_type"], "html")
        self.assertNotIn("discovered_from", res_cap)
        self.assertNotIn("discovered_from", res_cap["subscribed"])
        self.assertIn("warning", res_cap)
        self.assertIn("HTML", res_cap["warning"])
        self.assertEqual(
            fetched,
            [
                "https://many-broken.example/",
                "https://many-broken.example/c1.xml",
                "https://many-broken.example/c2.xml",
                "https://many-broken.example/c3.xml",
            ],
        )

        # Direct RSS feed emits NO warning and NO discovered_from.
        res_direct = watch.subscribe("https://direct-rss.example/rss.xml")
        self.assertEqual(res_direct["subscribed"]["source_type"], "rss")
        self.assertNotIn("warning", res_direct)
        self.assertNotIn("discovered_from", res_direct)
        self.assertNotIn("discovered_from", res_direct["subscribed"])

        # Fetch error records last_error and does NOT emit HTML fallback warning.
        res_err = watch.subscribe("https://down.example/")
        self.assertIn("connection refused", str(res_err["subscribed"]["last_error"]))
        self.assertNotIn("warning", res_err)

    def test_06_duplicate_discovery_merges_without_duplicate_rows_and_seed_false_is_offline(self):
        from harness_agent.places.feeds import FeedWatch

        fetched: list[str] = []
        pages = {
            "https://blog.example/": (
                b"<html><head><title>Blog</title>"
                b"<link rel='alternate' type='application/rss+xml' href='/feed.xml'></head>"
                b"<body><p>Blog home</p></body></html>",
                "text/html",
            ),
            "https://blog.example/feed.xml": (RSS_SAMPLE, "application/rss+xml"),
        }

        def _fetcher(url: str) -> tuple[bytes, str]:
            fetched.append(url)
            return pages[url]

        store_dir = Path(self.tmp.name) / "watch_dup"
        watch = FeedWatch(store_dir, fetcher=_fetcher)

        # First subscribe directly to the canonical RSS URL.
        first = watch.subscribe("https://blog.example/feed.xml", interval_seconds=300)
        fid = first["subscribed"]["id"]

        # Now subscribe to the homepage whose <link rel="alternate"> points to the same feed URL.
        dup = watch.subscribe(
            "https://blog.example/",
            title="Updated Blog Title",
            interval_seconds=120,
            added_by="Neon",
        )
        self.assertTrue(dup.get("already"))
        self.assertEqual(dup.get("discovered_from"), "https://blog.example/")
        self.assertEqual(dup["subscribed"]["id"], fid)
        self.assertEqual(dup["subscribed"]["url"], "https://blog.example/feed.xml")
        self.assertEqual(dup["subscribed"]["title"], "Updated Blog Title")
        self.assertEqual(dup["subscribed"]["interval_seconds"], 120.0)
        self.assertEqual(dup["subscribed"]["added_by"], "Neon")
        self.assertNotIn("warning", dup)

        # Zero duplicate rows in memory OR on disk in feeds.json!
        self.assertEqual(len(watch.list()), 1)
        persisted = json.loads((store_dir / "feeds.json").read_text(encoding="utf-8"))
        self.assertEqual(len(persisted["feeds"]), 1)
        self.assertEqual(persisted["feeds"][0]["id"], fid)

        # seed_existing=False performs ZERO network fetches and emits no warning.
        fetched.clear()
        offline = watch.subscribe("https://offline.example/", seed_existing=False)
        self.assertEqual(fetched, [])
        self.assertEqual(offline["subscribed"]["url"], "https://offline.example/")
        self.assertNotIn("warning", offline)
        self.assertNotIn("discovered_from", offline)

    def test_08_nested_div_chrome_aria_roles_hidden_and_void_tags_inside_main(self):
        from harness_agent.places.feeds import FeedWatch, parse_feed_payload_with_type

        def _render_div_soup(tick: int, editorial: str) -> bytes:
            return (
                "<!doctype html><html><head><title>Godly Gallery</title></head><body>"
                "<main>"
                f"<div class='sponsor-card' data-testid='sponsor-slot-{tick}'>"
                f"<img src='/sp-{tick}.png' alt='Sponsor' hidden></img>"
                "<br>"
                f"<div class='inner'><span>Partner #{tick}</span></div>"
                f"Outer sponsor tagline #{tick}"
                "</div>"
                f"<div class='hiring-banner'><div class='row'>Hiring Design Eng #{tick}</div></div>"
                f"<div id='cookie-consent'><p>Cookies #{tick}</p><input type='checkbox'></div>"
                f"<div role='complementary'><div class='rail'>Sidebar Promo #{tick}</div></div>"
                f"<div role='banner'><span>Top Announcement #{tick}</span></div>"
                f"<dialog open><p>Modal Promo #{tick}</p></dialog>"
                f"<form action='/subscribe'><input name='email'><button>Join #{tick}k</button></form>"
                f"<div hidden><div class='secret'>Hidden Draft #{tick}</div>Still Hidden #{tick}</div>"
                f"<div aria-hidden='true'><span>Decorative Counter #{tick}</span></div>"
                f"<div inert><p>Inert Drawer #{tick}</p></div>"
                f"<section data-nosnippet><div>NoSnippet Widget #{tick}</div></section>"
                "<article class='feature-card'>"
                f"<h1>{editorial}</h1>"
                "<div hidden='false'>Visible Flagged Note</div>"
                "</article>"
                "<div class='editorial-extra'>Curated interactive web design</div>"
                "</main></body></html>"
            ).encode("utf-8")

        _, items_a, stype = parse_feed_payload_with_type(
            _render_div_soup(1, "Spatial Canvas Study"),
            "https://godly.example/",
            content_type="text/html",
        )
        _, items_b, _ = parse_feed_payload_with_type(
            _render_div_soup(2, "Spatial Canvas Study"),
            "https://godly.example/",
            content_type="text/html",
        )
        self.assertEqual(stype, "html")
        summary = items_a[0]["summary"]
        self.assertEqual(items_a[0]["id"], items_b[0]["id"])
        self.assertEqual(summary, items_b[0]["summary"])
        self.assertIn("Spatial Canvas Study", summary)
        self.assertIn("Visible Flagged Note", summary)
        self.assertIn("Curated interactive web design", summary)
        for leaked in (
            "Partner #",
            "Outer sponsor tagline",
            "Hiring Design Eng",
            "Cookies #",
            "Sidebar Promo",
            "Top Announcement",
            "Modal Promo",
            "Join #",
            "Hidden Draft",
            "Still Hidden",
            "Decorative Counter",
            "Inert Drawer",
            "NoSnippet Widget",
        ):
            self.assertNotIn(leaked, summary)

        # Hidden/data-nosnippet stays excluded even from fallback_chunks on minimal pages.
        hidden_plus_chrome = (
            b"<html><head><title>Minimal</title></head><body>"
            b"<div hidden>NEVER_SHOW_HIDDEN</div>"
            b"<span aria-hidden='true'>NEVER_SHOW_ARIA_HIDDEN</span>"
            b"<div data-nosnippet>NEVER_SHOW_NOSNIPPET</div>"
            b"<header><h1>Announcement Banner</h1></header>"
            b"</body></html>"
        )
        _, m_items, _ = parse_feed_payload_with_type(
            hidden_plus_chrome,
            "https://minimal.example/",
            content_type="text/html",
        )
        self.assertEqual(m_items[0]["summary"], "Announcement Banner")

        # End-to-end polling: 0 false deltas across rotating div-soup ticks, 1 delta on editorial edit.
        now = [1_750_010_000.0]
        page = [_render_div_soup(1, "Spatial Canvas Study")]
        watch = FeedWatch(
            Path(self.tmp.name) / "watch_div_soup",
            clock=lambda: now[0],
            fetcher=lambda _u: (page[0], "text/html"),
        )
        fid = watch.subscribe("https://godly.example/", interval_seconds=60)["subscribed"]["id"]
        for tick in (2, 3, 4):
            now[0] += 120.0
            page[0] = _render_div_soup(tick, "Spatial Canvas Study")
            self.assertEqual(watch.poll(fid, force=True), [])

        now[0] += 120.0
        page[0] = _render_div_soup(5, "Kinetic Typography Archive")
        deltas = watch.poll(fid, force=True)
        self.assertEqual(len(deltas), 1)
        self.assertIn("Kinetic Typography Archive", deltas[0]["summary"])
        self.assertEqual(len(watch.read_items(fid)), 1)

    def test_09_token_boundary_safety_preserves_ad_substrings_in_editorial_classes(self):
        from harness_agent.places.feeds import parse_feed_payload_with_type

        html_doc = (
            b"<!doctype html><html><head><title>Editorial</title></head><body><main>"
            b"<div class='ad-banner'>Top Ad Noise</div>"
            b"<div class='sponsor-slot' />"
            b"<div class='lead-story thread-header read-more roadmap-card shadow-box padding-lg download-cta'>"
            b"Lead Designer Thread &amp; Roadmap"
            b"</div>"
            b"<p id='header-lead' data-section='reading-list' class='job-title'>Staff Craft Notes</p>"
            b"</main></body></html>"
        )
        _, items, stype = parse_feed_payload_with_type(
            html_doc,
            "https://editorial.example/",
            content_type="text/html",
        )
        self.assertEqual(stype, "html")
        self.assertEqual(
            items[0]["summary"],
            "Lead Designer Thread & Roadmap Staff Craft Notes",
        )

    def test_10_volatile_relative_time_and_live_counters_do_not_drift_digest(self):
        from harness_agent.places.feeds import (
            FeedWatch,
            _normalize_html_fingerprint_text,
            parse_feed_payload_with_type,
        )

        self.assertEqual(
            _normalize_html_fingerprint_text("Posted 3 mins ago · 128 online"),
            _normalize_html_fingerprint_text("Posted 18 mins ago · 412 online"),
        )
        self.assertEqual(_normalize_html_fingerprint_text("just now"), "")

        def _render_live(age_a: str, age_b: str, online: str, views: str, headline: str) -> bytes:
            return (
                "<!doctype html><html><head><title>Design Pulse</title></head><body><main>"
                f"<article><h1>{headline}</h1>"
                f"<p>Posted {age_a} · Updated {age_b} · {online} · {views}</p>"
                "<p>Deep dive into tactile shaders and spring physics.</p>"
                "</article></main></body></html>"
            ).encode("utf-8")

        first = _render_live("3 mins ago", "just now", "128 online", "1.2k views", "Shader Field Notes")
        second = _render_live("18 mins ago", "2 hours ago", "412 online", "1.9k views", "Shader Field Notes")

        _, items_1, _ = parse_feed_payload_with_type(first, "https://pulse.example/", content_type="text/html")
        _, items_2, _ = parse_feed_payload_with_type(second, "https://pulse.example/", content_type="text/html")

        # Human-readable summary stays completely natural and unmangled.
        self.assertIn("Posted 3 mins ago · Updated just now · 128 online · 1.2k views", items_1[0]["summary"])
        self.assertIn("Posted 18 mins ago · Updated 2 hours ago · 412 online · 1.9k views", items_2[0]["summary"])
        # Snapshot fingerprint ignores volatile relative-age and live-counter ticks.
        self.assertEqual(items_1[0]["id"], items_2[0]["id"])

        now = [1_750_020_000.0]
        current = [first]
        watch = FeedWatch(
            Path(self.tmp.name) / "watch_volatile",
            clock=lambda: now[0],
            fetcher=lambda _u: (current[0], "text/html"),
        )
        fid = watch.subscribe("https://pulse.example/", interval_seconds=60)["subscribed"]["id"]

        for payload in (
            second,
            _render_live("45 minutes ago", "1 day ago", "1,024 active users", "3.4K views", "Shader Field Notes"),
            _render_live("2 hrs ago", "3 weeks ago", "89 watching", "5,100 visitors", "Shader Field Notes"),
        ):
            now[0] += 120.0
            current[0] = payload
            self.assertEqual(watch.poll(fid, force=True), [])

        # Genuine editorial update -> 1 delta, 1 stored snapshot.
        now[0] += 120.0
        current[0] = _render_live("5 mins ago", "just now", "210 online", "2.0k views", "WebGPU Raymarching Primer")
        deltas = watch.poll(fid, force=True)
        self.assertEqual(len(deltas), 1)
        self.assertIn("WebGPU Raymarching Primer", deltas[0]["summary"])
        self.assertEqual(len(watch.read_items(fid)), 1)

    def test_11_off_summary_tail_churn_beyond_visible_window_emits_zero_duplicate_deltas(self):
        from harness_agent.places.feeds import FeedWatch, parse_feed_payload_with_type

        lead_body = " ".join(
            f"Paragraph {idx}: modular layout systems preserve typographic rhythm across viewports."
            for idx in range(1, 10)
        )
        self.assertGreater(len(lead_body), 600)

        def _render_long_page(hero: str, age: str, tail_shuffle: str) -> bytes:
            return (
                "<!doctype html><html><head><title>Longform Journal</title></head><body><main>"
                f"<article><h1>{hero}</h1><p>Updated {age}</p><p>{lead_body}</p>"
                f"<section class='related-reading'><h2>More Articles</h2><p>{tail_shuffle}</p></section>"
                "</article></main></body></html>"
            ).encode("utf-8")

        p1 = _render_long_page("Grid Systems in Practice", "just now", "Related: Alpha / Beta / Gamma")
        p2 = _render_long_page("Grid Systems in Practice", "25 minutes ago", "Related: Omega / Sigma / Delta")

        _, i1, _ = parse_feed_payload_with_type(p1, "https://journal.example/", content_type="text/html")
        _, i2, _ = parse_feed_payload_with_type(p2, "https://journal.example/", content_type="text/html")
        self.assertEqual(len(i1[0]["summary"]), 400)
        self.assertNotIn("Related:", i1[0]["summary"])
        self.assertEqual(i1[0]["id"], i2[0]["id"])

        now = [1_750_030_000.0]
        current = [p1]
        watch = FeedWatch(
            Path(self.tmp.name) / "watch_tail",
            clock=lambda: now[0],
            fetcher=lambda _u: (current[0], "text/html"),
        )
        fid = watch.subscribe("https://journal.example/", interval_seconds=60)["subscribed"]["id"]

        for age, tail in (
            ("10 mins ago", "Related: Card 99 / Card 12 / Card 04"),
            ("2 hours ago", "Related: Shuffle X / Shuffle Y / Shuffle Z"),
        ):
            now[0] += 120.0
            current[0] = _render_long_page("Grid Systems in Practice", age, tail)
            self.assertEqual(watch.poll(fid, force=True), [])

        now[0] += 120.0
        current[0] = _render_long_page("Optical Sizing Deep Dive", "just now", "Related: Shuffle X")
        deltas = watch.poll(fid, force=True)
        self.assertEqual(len(deltas), 1)
        self.assertIn("Optical Sizing Deep Dive", deltas[0]["summary"])

    def test_12_a_page_that_is_again_as_it_was_is_what_is_kept_of_it(self):
        from harness_agent.places.feeds import FeedWatch

        def page(stock: str) -> bytes:
            return (
                "<html><head><title>Nursery</title></head><body><main>"
                f"Mint plants: {stock}</main></body></html>"
            ).encode("utf-8")

        now = [1_750_040_000.0]
        current = [page("In stock")]
        watch = FeedWatch(
            Path(self.tmp.name) / "watch_restock",
            clock=lambda: now[0],
            fetcher=lambda _u: (current[0], "text/html"),
            article_fetcher=lambda _u: (current[0], "text/html"),
        )
        fid = watch.subscribe("https://nursery.example/mint", interval_seconds=60)["subscribed"]["id"]
        first = watch.read_items(fid)[0]
        self.assertEqual(first["summary"], "Mint plants: In stock")

        now[0] += 120.0
        current[0] = page("Sold out")
        self.assertEqual(len(watch.poll(fid, force=True)), 1)
        self.assertEqual(watch.read_items(fid)[0]["summary"], "Mint plants: Sold out")
        self.assertIn("Sold out", watch.read_article(fid, watch.read_items(fid)[0]["id"])["content"])

        # The page is as it was at first: its id was seen, so nothing is new, and what is kept is the page of now.
        now[0] += 120.0
        current[0] = page("In stock")
        self.assertEqual(watch.poll(fid, force=True), [])
        kept = watch.read_items(fid)
        self.assertEqual([(item["id"], item["summary"]) for item in kept], [(first["id"], "Mint plants: In stock")])
        self.assertEqual(kept[0]["seen_at"], now[0])
        self.assertIn("In stock", watch.read_article(fid, first["id"])["content"])

        # A poll of a page that did not change keeps the item as it is, with the time it came.
        came = now[0]
        now[0] += 120.0
        self.assertEqual(watch.poll(fid, force=True), [])
        self.assertEqual(watch.read_items(fid)[0]["seen_at"], came)

        # It is kept so by another process too.
        again = FeedWatch(Path(self.tmp.name) / "watch_restock", clock=lambda: now[0], fetcher=lambda _u: (current[0], "text/html"))
        self.assertEqual(again.read_items(fid)[0]["summary"], "Mint plants: In stock")

    def test_13_the_link_of_an_atom_entry_is_its_alternate(self):
        from harness_agent.places.feeds import parse_feed_payload_with_type

        def link_of(links: str) -> str:
            raw = (
                "<feed xmlns='http://www.w3.org/2005/Atom'><title>Garden</title>"
                f"<entry><id>urn:post:1</id><title>Mint</title>{links}</entry></feed>"
            ).encode("utf-8")
            _, items, source_type = parse_feed_payload_with_type(raw, "https://garden.example/feed.atom")
            self.assertEqual(source_type, "atom")
            return items[0]["link"]

        page, itself, audio = "https://garden.example/mint.html", "https://garden.example/entry-1.atom", "https://garden.example/mint.mp3"
        alternate = f"<link rel='alternate' type='text/html' href='{page}'/>"
        self_link = f"<link rel='self' type='application/atom+xml' href='{itself}'/>"
        enclosure = f"<link rel='enclosure' type='audio/mpeg' href='{audio}'/>"
        self.assertEqual(link_of(alternate + self_link), page)
        self.assertEqual(link_of(self_link + alternate + enclosure), page)
        self.assertEqual(link_of(self_link + f"<link href='{page}'/>" + enclosure), page)  # no rel is alternate
        self.assertEqual(link_of(f"<link rel='ALTERNATE' href='{page}'/>" + self_link), page)
        self.assertEqual(link_of(alternate + "<link rel='alternate' hreflang='de' href='https://garden.example/minze.html'/>"), page)
        # An entry without an alternate has the link it gives, and one without any has the feed.
        self.assertEqual(link_of(self_link), itself)
        self.assertEqual(link_of(""), "https://garden.example/feed.atom")

    def test_14_a_feed_is_read_in_the_encoding_it_names(self):
        from harness_agent.places.feeds import parse_feed_payload_with_type

        def rss(declaration: str) -> str:
            return (
                f"{declaration}<rss version='2.0'><channel><title>Café</title>"
                "<item><guid>1</guid><title>Jalapeño</title><link>https://cafe.example/1</link>"
                "<description>Crème brûlée</description></item></channel></rss>"
            )

        def read(raw: bytes, content_type: str = "application/xml") -> tuple[str, str, str]:
            title, items, source_type = parse_feed_payload_with_type(raw, "https://cafe.example/feed", content_type=content_type)
            self.assertEqual(source_type, "rss")
            return (title, items[0]["title"], items[0]["summary"])

        right = ("Café", "Jalapeño", "Crème brûlée")
        latin = rss("<?xml version=\"1.0\" encoding=\"ISO-8859-1\"?>").encode("latin-1")
        self.assertEqual(read(latin), right)  # the XML declaration
        self.assertEqual(read(rss("<?xml version='1.0'?>").encode("latin-1"), "text/xml; charset=ISO-8859-1"), right)  # the Content-Type
        self.assertEqual(read(latin, "application/rss+xml; charset=utf-8"), right)  # a charset the bytes are not in
        chinese = rss("<?xml version='1.0' encoding='gb2312'?>")
        for of, to in (("Café", "咖啡"), ("Jalapeño", "辣椒"), ("Crème brûlée", "焦糖布丁")):
            chinese = chinese.replace(of, to)
        self.assertEqual(read(chinese.encode("gb2312")), ("咖啡", "辣椒", "焦糖布丁"))  # one that the XML parser does not know
        self.assertEqual(read(rss("<?xml version='1.0' encoding='utf-16'?>").encode("utf-16")), right)  # a byte order mark
        self.assertEqual(read(b"\xef\xbb\xbf" + rss("<?xml version='1.0' encoding='utf-8'?>").encode("utf-8")), right)
        # UTF-8 as before, with or without a declaration, and what names no encoding it is in is still read.
        self.assertEqual(read(rss("<?xml version='1.0' encoding='UTF-8'?>").encode("utf-8")), right)
        self.assertEqual(read(rss("").encode("utf-8")), right)
        self.assertEqual(read(rss("<?xml version='1.0' encoding='no-such-encoding'?>").encode("utf-8")), right)
        self.assertEqual(read(rss("<?xml version='1.0' encoding='utf-8'?>").encode("latin-1"))[0], "Caf\ufffd")

        page = "<html><head><title>Café</title></head><body><main>Crème brûlée</main></body></html>".encode("latin-1")
        title, items, source_type = parse_feed_payload_with_type(page, "https://cafe.example/", content_type="text/html; charset=iso-8859-1")
        self.assertEqual((title, items[0]["summary"], source_type), ("Café", "Crème brûlée", "html"))

    def test_15_the_plain_text_of_a_json_feed_is_kept_as_it_is(self):
        from harness_agent.places.feeds import parse_feed_payload_with_type

        def summary_of(**entry) -> str:
            raw = json.dumps({
                "version": "https://jsonfeed.org/version/1.1",
                "title": "Swaps",
                "items": [{"id": "post", "title": "Seed swap", "url": "https://swap.example/1", **entry}],
            }).encode("utf-8")
            _, items, source_type = parse_feed_payload_with_type(raw, "https://swap.example/feed.json")
            self.assertEqual(source_type, "json")
            return items[0]["summary"]

        text = "Add <mint> to <pot> &amp; water."
        self.assertEqual(summary_of(content_text=text), text)
        self.assertEqual(summary_of(summary=text, content_html="<p>Other</p>"), text)
        self.assertEqual(summary_of(content_text="Two\n  lines"), "Two lines")
        long = summary_of(content_text="<b> " * 200)
        self.assertEqual((len(long), long[-1]), (400, "…"))
        # `content_html` is markup, as before.
        self.assertEqual(summary_of(content_html="<p>Add <b>mint</b> &amp; water.</p><script>x()</script>"), "Add mint & water.")
        self.assertEqual(summary_of(content_text="", content_html="<p>Only markup</p>"), "Only markup")

    def test_16_a_feed_that_begins_with_a_byte_order_mark_is_a_feed(self):
        from harness_agent.places.feeds import parse_feed_payload_with_type

        rss = (
            "<rss version='2.0'><channel><title>Sample</title><link>http://localhost/</link><description>News</description>"
            "<item><title>Alpha</title><guid isPermaLink='false'>a</guid></item>"
            "<item><title>Beta</title><guid isPermaLink='false'>b</guid></item></channel></rss>"
        )
        atom = (
            "<feed xmlns='http://www.w3.org/2005/Atom'><title>Sample</title>"
            "<entry><id>a</id><title>Alpha</title></entry><entry><id>b</id><title>Beta</title></entry></feed>"
        )
        json_feed = json.dumps({"version": "https://jsonfeed.org/version/1.1", "title": "Sample", "items": [
            {"id": "a", "title": "Alpha"}, {"id": "b", "title": "Beta"},
        ]})

        def read(raw: bytes, content_type: str) -> tuple[str, str, list[str]]:
            title, items, source_type = parse_feed_payload_with_type(raw, "http://127.0.0.1/feed", content_type=content_type)
            return (source_type, title, [item["title"] for item in items])

        # No XML declaration follows the mark: the mark alone must not make the feed a web page of one item.
        for body, kind, content_type in (
            (rss, "rss", "application/rss+xml; charset=utf-8"),
            (rss, "rss", ""),
            (atom, "atom", "application/atom+xml; charset=utf-8"),
            (json_feed, "json", "text/plain; charset=utf-8"),
        ):
            with self.subTest(kind=kind, content_type=content_type):
                expected = (kind, "Sample", ["Alpha", "Beta"])
                self.assertEqual(read(body.encode("utf-8"), content_type), expected)
                self.assertEqual(read(b"\xef\xbb\xbf" + body.encode("utf-8"), content_type), expected)
        self.assertEqual(read(rss.encode("utf-16"), "application/rss+xml"), ("rss", "Sample", ["Alpha", "Beta"]))

    def test_17_a_relative_link_of_an_item_is_an_address_in_its_feed(self):
        from harness_agent.places.feeds import parse_feed_payload_with_type

        feed_url = "http://127.0.0.1:8000/news/feed.xml"

        def atom(link: str, feed_attrs: str = "", entry_attrs: str = "", entry_id: str = "<id>urn:news:1</id>") -> dict:
            raw = (
                f"<feed xmlns='http://www.w3.org/2005/Atom' {feed_attrs}><title>Updates</title>"
                f"<entry {entry_attrs}>{entry_id}<title>New article</title>{link}</entry></feed>"
            ).encode("utf-8")
            _, items, source_type = parse_feed_payload_with_type(raw, feed_url)
            self.assertEqual(source_type, "atom")
            return items[0]

        abc = "<link href='abc'/>"
        # Without `xml:base` the base is the address of the feed.
        self.assertEqual(atom(abc)["link"], "http://127.0.0.1:8000/news/abc")
        self.assertEqual(atom("<link href='/abc'/>")["link"], "http://127.0.0.1:8000/abc")
        # `xml:base` of the feed, of the entry and of the link, each read against the one around it.
        self.assertEqual(atom(abc, "xml:base='http://127.0.0.1:9000/articles/'")["link"], "http://127.0.0.1:9000/articles/abc")
        self.assertEqual(atom(abc, "xml:base='/articles/'")["link"], "http://127.0.0.1:8000/articles/abc")
        self.assertEqual(
            atom(abc, "xml:base='http://127.0.0.1:9000/articles/'", "xml:base='2026/'")["link"],
            "http://127.0.0.1:9000/articles/2026/abc",
        )
        self.assertEqual(
            atom("<link rel='self' href='abc.atom'/><link xml:base='/pages/' href='abc'/>", "xml:base='/articles/'")["link"],
            "http://127.0.0.1:8000/pages/abc",
        )
        # A link that is an address already is as it was, and so is an entry without a link.
        self.assertEqual(atom("<link href='https://other.example/abc'/>", "xml:base='/articles/'")["link"], "https://other.example/abc")
        self.assertEqual(atom("<link href='mailto:editor@news.example'/>")["link"], "mailto:editor@news.example")
        self.assertEqual(atom("<link href='http://[not-an-address/abc'/>")["link"], "http://[not-an-address/abc")
        self.assertEqual(atom("", "xml:base='/articles/'")["link"], feed_url)
        # The ID of an entry that gives none is made of the link as the feed writes it, so that it stays what it was.
        self.assertEqual(atom(abc, entry_id="")["id"], hashlib.sha256(b"New article|abc|").hexdigest()[:16])

        def rss(link: str, channel_attrs: str = "") -> str:
            raw = (
                f"<rss version='2.0'><channel {channel_attrs}><title>Updates</title>"
                f"<item><guid>1</guid><title>New article</title>{link}</item></channel></rss>"
            ).encode("utf-8")
            _, items, source_type = parse_feed_payload_with_type(raw, feed_url)
            self.assertEqual(source_type, "rss")
            return items[0]["link"]

        self.assertEqual(rss("<link>abc</link>"), "http://127.0.0.1:8000/news/abc")
        self.assertEqual(rss("<link>abc</link>", "xml:base='http://127.0.0.1:9000/articles/'"), "http://127.0.0.1:9000/articles/abc")
        self.assertEqual(rss("<link>https://other.example/abc</link>"), "https://other.example/abc")
        self.assertEqual(rss(""), feed_url)

        def json_feed(entry: dict) -> str:
            raw = json.dumps({"version": "https://jsonfeed.org/version/1.1", "title": "Updates", "items": [
                {"id": "1", "title": "New article", **entry},
            ]}).encode("utf-8")
            _, items, source_type = parse_feed_payload_with_type(raw, feed_url)
            self.assertEqual(source_type, "json")
            return items[0]["link"]

        self.assertEqual(json_feed({"url": "abc"}), "http://127.0.0.1:8000/news/abc")
        self.assertEqual(json_feed({"url": "https://other.example/abc"}), "https://other.example/abc")
        self.assertEqual(json_feed({}), feed_url)

    def test_18_the_text_of_an_atom_xhtml_construct_is_read(self):
        from harness_agent.places.feeds import parse_feed_payload_with_type

        def entry(inner: str, title: str = "<title>New article</title>") -> dict:
            raw = (
                "<feed xmlns='http://www.w3.org/2005/Atom'><title>Updates</title>"
                f"<entry><id>urn:news:1</id>{title}{inner}</entry></feed>"
            ).encode("utf-8")
            _, items, source_type = parse_feed_payload_with_type(raw, "http://127.0.0.1:8000/feed.atom")
            self.assertEqual(source_type, "atom")
            return items[0]

        def xhtml(tag: str, inner: str) -> str:
            return f"<{tag} type='xhtml'><div xmlns='http://www.w3.org/1999/xhtml'>{inner}</div></{tag}>"

        self.assertEqual(entry(xhtml("summary", "<p>New seats available</p>"))["summary"], "New seats available")
        self.assertEqual(entry(xhtml("content", "<p>New seats available</p>"))["summary"], "New seats available")
        # Text before, inside and after the elements, in its order, with a space between blocks and none inside a word.
        self.assertEqual(
            entry(xhtml("summary", "Now: <p>New <b>seat</b>s</p><p>available</p> today"))["summary"],
            "Now: New seats available today",
        )
        # What is no text of the page is left out as in HTML, and a character that was escaped is that character.
        self.assertEqual(
            entry(xhtml("summary", "<style>p{color:red}</style><p>1 &lt; 2 &amp; <br/>3 &gt; 2</p><script>alert(1)</script>"))["summary"],
            "1 < 2 & 3 > 2",
        )
        self.assertEqual(entry(xhtml("summary", "<p>&lt;b&gt;not bold&lt;/b&gt;</p>"))["summary"], "<b>not bold</b>")
        # A prefix for the XHTML namespace is the same thing.
        self.assertEqual(
            entry("<summary type='xhtml' xmlns:x='http://www.w3.org/1999/xhtml'><x:div><x:p>New seats</x:p><x:p>available</x:p></x:div></summary>")["summary"],
            "New seats available",
        )
        # An empty summary still leaves the content to be read.
        self.assertEqual(entry(xhtml("summary", "") + xhtml("content", "<p>Body</p>"))["summary"], "Body")
        # The title of an entry and of the feed are text constructs too.
        self.assertEqual(entry("", xhtml("title", "New <em>seats</em>"))["title"], "New seats")
        raw = f"<feed xmlns='http://www.w3.org/2005/Atom'>{xhtml('title', 'Garden <em>news</em>')}</feed>".encode("utf-8")
        self.assertEqual(parse_feed_payload_with_type(raw, "http://127.0.0.1:8000/feed.atom")[0], "Garden news")
        # `text` and `html` constructs are read as before.
        self.assertEqual(entry("<summary>New seats &amp; tables</summary>")["summary"], "New seats & tables")
        self.assertEqual(entry("<summary type='html'>&lt;p&gt;New &lt;b&gt;seats&lt;/b&gt;&lt;/p&gt;</summary>")["summary"], "New seats")


if __name__ == "__main__":
    import unittest

    unittest.main()
