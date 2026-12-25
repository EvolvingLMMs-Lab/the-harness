"""Offline regression & security contract tests for read-only feed article reading:
  - L4 addressing boundary (persisted `(feed_id, item_id)` only, zero arbitrary `url`,
    hard isolation between shared Commons feeds and private personal feeds)
  - SSRF / DNS / 80-443 port whitelist / multi-record DNS / manual 3-hop redirect guards
  - Zero-proxy (`HTTP_PROXY`/`HTTPS_PROXY` ignored) pinned-IP direct socket connection
    with `Accept-Encoding: identity` and zero cookies across hops
  - MIME allowlist & anti-decompression-bomb 256 KB streaming cap
  - Paragraph-preserving readable extraction, external untrusted provenance stamp,
    4000-char default truncation + `offset=next_offset` pagination
  - HTML-snapshot-safe short-lived in-memory LRU cache (fingerprint + active eviction)
"""
from __future__ import annotations

import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
from unittest import TestCase, mock

import helpers  # noqa: F401


def _build_long_article_html() -> bytes:
    paragraphs = [
        (
            f"<p>Section {idx:02d}: The <strong>reactive layer</strong> coordinates "
            f"world ticks\n   and event routing while the <em>safety layer</em> "
            f"enforces L4 boundaries at the environment edge without timers.</p>"
        )
        for idx in range(1, 70)
    ]
    doc = (
        "<!doctype html><html><head><title>Ghost Bot Field Manual</title>"
        "<style>.hero { display: grid; color: #111; }</style>"
        "<script>window.__TRACKER__ = 'never_appear';</script></head>"
        "<body>"
        "<nav>Home | Archive | Subscribe</nav>"
        "<main><article>"
        "<h1>Four-Layer Architecture in Practice</h1>"
        "<div class='sponsor-card'>Sponsored by Acme Cloud</div>"
        "<div hidden>Hidden editorial draft notes</div>"
        "<div aria-hidden='true'>Decorative counter 999</div>"
        + "".join(paragraphs)
        + "<ul><li>Zero arbitrary URLs</li><li>Pinned-IP direct sockets</li></ul>"
        "</article></main>"
        "<footer>Copyright 2026</footer>"
        "</body></html>"
    )
    return doc.encode("utf-8")


RSS_SHARED_FEED = (
    b"<?xml version='1.0' encoding='utf-8'?>"
    b"<rss version='2.0'><channel><title>Shared Architecture RSS</title>"
    b"<item><guid>r1</guid><title>Four-Layer Architecture</title>"
    b"<link>https://articles.example/four-layers</link>"
    b"<pubDate>Mon, 07 Dec 2026 12:00:00 GMT</pubDate>"
    b"<description>Short RSS summary of the architecture post.</description></item>"
    b"</channel></rss>"
)

ATOM_PERSONAL_FEED = (
    b"<?xml version='1.0' encoding='utf-8'?>"
    b"<feed xmlns='http://www.w3.org/2005/Atom'><title>Private Notes Atom</title>"
    b"<entry><id>priv-1</id><title>Private Research Entry</title>"
    b"<link href='https://notes.example/private-1.md'/>"
    b"<updated>2026-12-07T15:00:00Z</updated>"
    b"<summary>Private markdown summary.</summary></entry>"
    b"</feed>"
)


class FeedsArticleReaderTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.env = mock.patch.dict(
            os.environ,
            {
                "HARNESS_HOME": str(self.root / "home"),
                "HARNESS_DATA": str(self.root / "data"),
            },
        )
        self.env.start()
        self.closables = []

    def tearDown(self):
        for obj in reversed(self.closables):
            try:
                obj.close()
            except Exception:
                pass
        self.closables.clear()
        self.env.stop()
        self.tmp.cleanup()

    def _track(self, obj):
        self.closables.append(obj)
        return obj

    def _open_pages_by(self, fetch):
        """The browser of the App gets its pages by this, and not from the web."""
        def got(url):
            raw, content_type = fetch(url)
            return {"ok": True, "raw_bytes": raw, "content_type": content_type.split(";")[0], "charset": "utf-8"}

        patched = mock.patch("harness_agent.places.feeds.FeedWatch._default_fetch_article", side_effect=got)
        patched.start()
        self.addCleanup(patched.stop)

    def test_01_commons_and_private_read_article_extraction_provenance_and_pagination(self):
        from harness_agent.memory.state import Identity
        from harness_agent.places.commons import CommonsSpace
        from harness_agent.places.feeds import ARTICLE_TRUST_NOTICE, FeedSpace
        from harness_agent.runtime.life import Life
        from harness_agent.runtime.session import _LIFE_TOOL_METADATA

        long_html = _build_long_article_html()
        md_body = (
            "# Private Field Note\r\n\r\n\r\n\r\n"
            "First markdown paragraph.\x00\x07\r\n\r\n"
            "- Bullet A\r\n- Bullet B\r\n"
        ).encode("utf-8")

        def _feed_fetch(url: str) -> tuple[bytes, str]:
            if "shared" in url:
                return RSS_SHARED_FEED, "application/rss+xml"
            return ATOM_PERSONAL_FEED, "application/atom+xml"

        def _article_fetch(url: str) -> tuple[bytes, str]:
            if url == "https://articles.example/four-layers":
                return long_html, "text/html; charset=utf-8"
            if url == "https://notes.example/private-1.md":
                return md_body, "text/markdown; charset=utf-8"
            raise AssertionError(f"unexpected article fetch URL: {url}")

        commons = self._track(
            CommonsSpace(
                self.root / "commons_01",
                feed_fetcher=_feed_fetch,
                article_fetcher=_article_fetch,
            )
        )
        commons.start()
        ident = Identity("carbon-reader-01")
        life = self._track(Life(ident, model=lambda *a, **k: None, commons_space=commons, orient_on_start=False))
        life.feeds._fetcher = _feed_fetch
        self._open_pages_by(_article_fetch)
        life.start()
        life.attach_commons(commons)

        sub_shared = life.feeds_action(
            "main",
            {"op": "subscribe", "scope": "shared", "url": "https://feeds.example/shared.xml"},
        )
        shared_fid = sub_shared["subscribed"]["id"]
        sub_personal = life.feeds_action(
            "main",
            {"op": "subscribe", "scope": "personal", "url": "https://feeds.example/personal.xml"},
        )
        personal_fid = sub_personal["subscribed"]["id"]

        lounge_chat = "place-commons-room-lounge"
        life.chats.ensure(lounge_chat, kind="place", title="Commons · #Lounge", place="commons", thing="room:lounge")

        # 1. Commons room `commons(op="feed_article")`: default 4000-char slice, provenance, paragraph breaks
        p1 = life.commons_action(lounge_chat, {"op": "feed_article", "feed_id": shared_fid, "item_id": "r1"})
        self.assertTrue(p1["ok"])
        self.assertEqual(p1["provenance"], "external_feed")
        self.assertIs(p1["untrusted"], True)
        self.assertEqual(p1["trust_notice"], ARTICLE_TRUST_NOTICE)
        self.assertEqual(p1["feed_id"], shared_fid)
        self.assertEqual(p1["feed_title"], "Shared Architecture RSS")
        self.assertEqual(p1["item_id"], "r1")
        self.assertEqual(p1["title"], "Four-Layer Architecture")
        self.assertEqual(p1["link"], "https://articles.example/four-layers")
        self.assertEqual(p1["final_url"], "https://articles.example/four-layers")
        self.assertEqual(p1["content_type"], "text/html")
        self.assertEqual(p1["offset"], 0)
        self.assertEqual(p1["returned_chars"], 4000)
        self.assertGreater(p1["total_chars"], 8500)
        self.assertTrue(p1["truncated"])
        self.assertEqual(p1["next_offset"], 4000)

        # Paragraph breaks preserved; chrome/scripts/styles/sponsors/hidden stripped
        self.assertIn("Four-Layer Architecture in Practice\n\nSection 01:", p1["content"])
        self.assertIn("reactive layer coordinates world ticks and event routing", p1["content"])
        for noise in (
            "__TRACKER__",
            "display: grid",
            "Home | Archive",
            "Sponsored by Acme",
            "Hidden editorial draft",
            "Decorative counter 999",
            "Copyright 2026",
        ):
            self.assertNotIn(noise, p1["content"])

        # Paginate all pages via `offset=next_offset` and verify exact reconstruction
        slices = [p1["content"]]
        cursor = p1["next_offset"]
        pages = 1
        while cursor is not None:
            nxt = life.commons_action(
                lounge_chat,
                {"op": "feed_article", "feed_id": shared_fid, "item_id": "r1", "offset": cursor},
            )
            self.assertTrue(nxt["ok"])
            slices.append(nxt["content"])
            cursor = nxt["next_offset"]
            pages += 1
        self.assertEqual(pages, 3)
        self.assertFalse(nxt["truncated"])
        self.assertIsNone(nxt["next_offset"])
        full_reconstructed = "".join(slices)
        self.assertEqual(len(full_reconstructed), p1["total_chars"])
        self.assertIn("\n\nZero arbitrary URLs\n\nPinned-IP direct sockets", full_reconstructed)

        # `max_chars` clamps cleanly at 12000
        clamped = life.commons_action(
            lounge_chat,
            {"op": "feed_article", "feed_id": shared_fid, "item_id": "r1", "max_chars": 50000},
        )
        self.assertTrue(clamped["ok"])
        self.assertEqual(clamped["returned_chars"], p1["total_chars"])
        self.assertFalse(clamped["truncated"])
        self.assertIsNone(clamped["next_offset"])

        # `life.act(..., "commons.feed_article", ...)` routes cleanly through canonical `commons_action`
        act_res = life.act(
            lounge_chat,
            "commons.feed_article",
            None,
            {"feed_id": shared_fid, "item_id": "r1", "max_chars": 120},
        )
        self.assertEqual(act_res["end"], "done")
        self.assertTrue(act_res["result"]["ok"])
        self.assertEqual(act_res["result"]["returned_chars"], 120)

        # 2. Private `feeds(op="read_article")` resolves personal + shared items under default `scope="all"`
        priv_md = life.feeds_action("main", {"op": "read_article", "id": personal_fid, "item_id": "priv-1"})
        self.assertTrue(priv_md["ok"])
        self.assertEqual(priv_md["provenance"], "external_feed")
        self.assertIs(priv_md["untrusted"], True)
        self.assertTrue(priv_md["page"].startswith("/App/browser/"))
        self.assertEqual(
            priv_md["content"],
            "# Private Field Note\n\nFirst markdown paragraph.\n\n- Bullet A\n- Bullet B",
        )
        self.assertNotIn("\x00", priv_md["content"])
        self.assertNotIn("\x07", priv_md["content"])

        shared_via_feeds = life.feeds_action("main", {"op": "read_article", "id": shared_fid, "item_id": "r1", "max_chars": 200})
        self.assertTrue(shared_via_feeds["ok"])
        self.assertEqual(shared_via_feeds["returned_chars"], 200)

        # FeedSpace ASP wrapper exposes `feed.read_article`
        fspace = FeedSpace(commons.feeds)
        self.assertIn("feed.read_article", fspace.space.vocabulary["verbs"])

        # Schema & quiet read-only classification checks
        commons_props = _LIFE_TOOL_METADATA["commons"][1]["properties"]
        self.assertIn("feed_article", commons_props["op"]["enum"])
        for prop in ("item_id", "max_chars", "offset"):
            self.assertIn(prop, commons_props)
        feeds_props = _LIFE_TOOL_METADATA["feeds"][1]["properties"]
        self.assertIn("read_article", feeds_props["op"]["enum"])
        for prop in ("item_id", "max_chars", "offset"):
            self.assertIn(prop, feeds_props)
        self.assertTrue(Life._is_readonly_quiet_action({"verb": "commons", "args": {"op": "feed_article"}}))
        self.assertTrue(Life._is_readonly_quiet_action({"verb": "feeds", "args": {"op": "read_article"}}))

    def test_02_l4_addressing_boundary_zero_arbitrary_url_and_shared_personal_hard_isolation(self):
        from harness_agent.memory.state import Identity
        from harness_agent.places.commons import CommonsSpace
        from harness_agent.runtime.life import Life

        personal_fetches: list[str] = []
        shared_fetches: list[str] = []

        commons = self._track(
            CommonsSpace(
                self.root / "commons_02",
                feed_fetcher=lambda _u: (RSS_SHARED_FEED, "application/rss+xml"),
                article_fetcher=lambda u: (shared_fetches.append(u) or (b"<p>Shared body</p>", "text/html")),
            )
        )
        ident = Identity("carbon-reader-02")
        life = self._track(Life(ident, model=lambda *a, **k: None, commons_space=commons, orient_on_start=False))
        life.feeds._fetcher = lambda _u: (ATOM_PERSONAL_FEED, "application/atom+xml")
        self._open_pages_by(lambda u: (personal_fetches.append(u) or (b"Secret personal note", "text/plain")))
        life.start()

        shared_fid = life.feeds_action(
            "main", {"op": "subscribe", "scope": "shared", "url": "https://feeds.example/s.xml"}
        )["subscribed"]["id"]
        personal_fid = life.feeds_action(
            "main", {"op": "subscribe", "scope": "personal", "url": "https://feeds.example/p.xml"}
        )["subscribed"]["id"]

        lounge_chat = "place-commons-room-lounge"
        life.chats.ensure(lounge_chat, kind="place", title="Commons · #Lounge", place="commons", thing="room:lounge")

        # 1. Hard shared/personal isolation: shared room `commons(op="feed_article")` NEVER falls back to personal feeds!
        cross_attempt = life.commons_action(
            lounge_chat,
            {"op": "feed_article", "feed_id": personal_fid, "item_id": "priv-1"},
        )
        self.assertFalse(cross_attempt.get("ok", False))
        self.assertTrue(cross_attempt.get("error"))
        self.assertEqual(personal_fetches, [])

        # Even if caller passes `scope="personal"` or `scope="all"` to `commons(op="feed_article")`, it is refused!
        for bad_scope in ("personal", "all"):
            scoped_attempt = life.commons_action(
                lounge_chat,
                {"op": "feed_article", "feed_id": personal_fid, "item_id": "priv-1", "scope": bad_scope},
            )
            self.assertFalse(scoped_attempt.get("ok", False))
            self.assertTrue(scoped_attempt.get("error"))
        self.assertEqual(personal_fetches, [])

        # Private `feeds(op="read_article", scope="shared")` also does not leak personal items
        wrong_scope_priv = life.feeds_action(
            "main",
            {"op": "read_article", "scope": "shared", "id": personal_fid, "item_id": "priv-1"},
        )
        self.assertFalse(wrong_scope_priv.get("ok", False))
        self.assertTrue(wrong_scope_priv.get("error"))
        self.assertEqual(personal_fetches, [])

        # 2. Private `feeds_action(op="read_article")` is strictly L4-refused in Commons rooms & `authority == "other"`
        refused_in_room = life.feeds_action(
            lounge_chat,
            {"op": "read_article", "id": personal_fid, "item_id": "priv-1"},
        )
        self.assertIn("error", refused_in_room)
        self.assertFalse(refused_in_room.get("ok", False))

        life.levels["ext-peer"] = "other"
        refused_other = life.feeds_action(
            "ext-peer",
            {"op": "read_article", "id": shared_fid, "item_id": "r1"},
        )
        self.assertIn("error", refused_other)
        self.assertEqual(personal_fetches, [])
        self.assertEqual(shared_fetches, [])

        # 3. External non-Commons shared rooms remain completely L4-blocked from `commons(op="feed_article")`
        life.chats.ensure("place-ext-room", kind="place", title="External Group", place="telegram", thing="group:42")
        ext_refused = life.commons_action(
            "place-ext-room",
            {"op": "feed_article", "feed_id": shared_fid, "item_id": "r1"},
        )
        self.assertEqual(ext_refused.get("error"), "external shared rooms cannot access local Commons")
        self.assertEqual(shared_fetches, [])

        # 4. Arbitrary `url`, custom `headers`/`params`, and unknown `(feed_id, item_id)` are strictly rejected
        for bad_req in (
            {"op": "feed_article", "url": "https://evil.example/exfil"},
            {"op": "feed_article", "feed_id": shared_fid, "item_id": "r1", "url": "https://evil.example/override"},
            {"op": "feed_article", "feed_id": shared_fid, "item_id": "r1", "headers": {"Authorization": "Bearer x"}},
            {"op": "feed_article", "feed_id": shared_fid, "item_id": "r1", "params": {"secret": "1"}},
            {"op": "feed_article", "feed_id": shared_fid, "item_id": "unpersisted-item"},
            {"op": "feed_article", "feed_id": "f-nonexistent", "item_id": "r1"},
            {"op": "feed_article", "feed_id": "", "item_id": ""},
        ):
            res = life.commons_action(lounge_chat, bad_req)
            self.assertFalse(res.get("ok", False), f"expected rejection for {bad_req}")
            self.assertTrue(res.get("error"), f"expected error field for {bad_req}")

        for bad_priv in (
            {"op": "read_article", "url": "https://evil.example/exfil"},
            {"op": "read_article", "id": personal_fid, "item_id": "priv-1", "url": "https://evil.example/override"},
            {"op": "read_article", "id": personal_fid, "item_id": "priv-1", "headers": {"Cookie": "a=b"}},
            {"op": "read_article", "id": personal_fid, "item_id": "missing-id"},
        ):
            res = life.feeds_action("main", bad_priv)
            self.assertFalse(res.get("ok", False), f"expected rejection for {bad_priv}")
            self.assertTrue(res.get("error"), f"expected error field for {bad_priv}")

        self.assertEqual(shared_fetches, [])
        self.assertEqual(personal_fetches, [])

    def test_03_ssrf_url_port_dns_multi_record_and_redirect_guards(self):
        from harness_agent.places.feeds import (
            FeedWatch,
            _resolve_pinned_public_ip,
            _validate_article_url,
            _validate_public_ip,
        )

        # 1. URL scheme, userinfo, hostname, and strict 80/443 port whitelist
        valid_http = _validate_article_url("http://example.com/post?a=1#frag")
        self.assertEqual(valid_http["scheme"], "http")
        self.assertEqual(valid_http["port"], 80)
        self.assertEqual(valid_http["hostname"], "example.com")
        self.assertEqual(valid_http["target"], "/post?a=1")

        valid_https = _validate_article_url("https://example.com:443/guide")
        self.assertEqual(valid_https["scheme"], "https")
        self.assertEqual(valid_https["port"], 443)

        for bad_url in (
            "",
            "ftp://example.com/post",
            "file:///etc/passwd",
            "gopher://example.com:70/",
            "javascript:alert(1)",
            "http://user:pass@example.com/secret",
            "https://token@example.com/secret",
            "http://localhost/admin",
            "http://sub.localhost/admin",
            "http://printer.local/status",
            "https://metadata.internal/token",
            "http://example.com:8080/post",
            "https://example.com:8443/post",
            "http://example.com:443/post",
            "https://example.com:80/post",
            "http://example.com:22/",
            "http://127.0.0.1/secret",
            "http://[::1]/secret",
            "http://[::ffff:127.0.0.1]/secret",
            "http://169.254.169.254/latest/meta-data",
            "http://100.64.1.1/cgnat",
        ):
            with self.assertRaises(ValueError, msg=f"expected ValueError for {bad_url!r}"):
                _validate_article_url(bad_url)

        # 2. Public IP validator rejects all bogon / private / metadata / CGNAT / mapped / 6to4 addresses
        self.assertEqual(str(_validate_public_ip("93.184.216.34")), "93.184.216.34")
        self.assertEqual(
            str(_validate_public_ip("2606:2800:220:1:248:1893:25c8:1946")),
            "2606:2800:220:1:248:1893:25c8:1946",
        )
        for bad_ip in (
            "127.0.0.1",
            "127.0.1.1",
            "::1",
            "::ffff:127.0.0.1",
            "10.0.0.1",
            "172.16.0.1",
            "172.31.255.254",
            "192.168.1.10",
            "169.254.169.254",
            "fe80::1",
            "fe80::1%eth0",
            "100.64.0.1",
            "100.127.255.254",
            "::ffff:100.64.1.1",
            "0.0.0.0",
            "224.0.0.1",
            "255.255.255.255",
            "fc00::1",
            "2002:7f00:1::",
        ):
            with self.assertRaises(ValueError, msg=f"expected ValueError for IP {bad_ip!r}"):
                _validate_public_ip(bad_ip)

        # 3. Multi-A-record DNS response where 1 of 2 records is private MUST refuse BEFORE opening any socket!
        with (
            mock.patch(
                "socket.getaddrinfo",
                return_value=[
                    (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80)),
                    (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.9", 80)),
                ],
            ),
            mock.patch("socket.create_connection") as mock_connect,
        ):
            with self.assertRaises(ValueError):
                _resolve_pinned_public_ip("dual-record.example", 80)
            res_multi = FeedWatch._default_fetch_article("http://dual-record.example/post")
            self.assertFalse(res_multi["ok"])
            self.assertEqual(mock_connect.call_count, 0)

        # 4. Real HTTP server testing redirect guards (302 -> cloud metadata, 302 -> :8080, >3 hops, valid 2-hop)
        class _RedirectHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_GET(self):
                if self.path == "/to-imds":
                    self.send_response(302)
                    self.send_header("Location", "http://169.254.169.254/latest/meta-data/iam")
                    self.end_headers()
                    return
                if self.path == "/to-bad-port":
                    self.send_response(302)
                    self.send_header("Location", "http://cdn.example:8080/internal")
                    self.end_headers()
                    return
                if self.path.startswith("/hop-"):
                    idx = int(self.path.split("-")[1])
                    if idx < 5:
                        self.send_response(302)
                        self.send_header("Location", f"http://cdn.example/hop-{idx + 1}")
                        self.end_headers()
                        return
                if self.path == "/valid-1":
                    self.send_response(301)
                    self.send_header("Location", "/valid-2")
                    self.end_headers()
                    return
                if self.path == "/valid-2":
                    self.send_response(302)
                    self.send_header("Location", "http://cdn.example/final")
                    self.end_headers()
                    return
                if self.path == "/final":
                    body = b"<article><p>Reached clean destination.</p></article>"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _RedirectHandler)
        srv_port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        connect_targets: list[tuple[str, int]] = []

        def _loopback_sock(port: int, timeout: float | None) -> socket.socket:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(timeout)
            sock.connect(("127.0.0.1", port))
            return sock

        def _fake_getaddrinfo(host, port, *args, **kwargs):
            if host == "169.254.169.254":
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", port))]
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

        def _redirected_connect(address, timeout=None, *args, **kwargs):
            connect_targets.append(address)
            self.assertEqual(address, ("93.184.216.34", 80))
            return _loopback_sock(srv_port, timeout)

        try:
            with (
                mock.patch("socket.getaddrinfo", side_effect=_fake_getaddrinfo),
                mock.patch("socket.create_connection", side_effect=_redirected_connect),
            ):
                # 302 -> AWS metadata IP blocked before second connection!
                connect_targets.clear()
                imds = FeedWatch._default_fetch_article("http://blog.example/to-imds")
                self.assertFalse(imds["ok"])
                self.assertEqual(len(connect_targets), 1)

                # 302 -> non-standard port :8080 blocked before second connection!
                connect_targets.clear()
                bad_port = FeedWatch._default_fetch_article("http://blog.example/to-bad-port")
                self.assertFalse(bad_port["ok"])
                self.assertEqual(len(connect_targets), 1)

                # > 3 redirect hops aborted at MAX_ARTICLE_REDIRECTS == 3
                connect_targets.clear()
                too_many = FeedWatch._default_fetch_article("http://blog.example/hop-0")
                self.assertFalse(too_many["ok"])
                self.assertEqual(too_many["error"], "too_many_redirects")
                self.assertEqual(len(connect_targets), 4)  # initial + 3 redirects, stops before 4th redirect

                # Valid 2-hop public redirect succeeds
                connect_targets.clear()
                ok_redir = FeedWatch._default_fetch_article("http://blog.example/valid-1")
                self.assertTrue(ok_redir["ok"])
                self.assertEqual(ok_redir["final_url"], "http://cdn.example/final")
                self.assertIn(b"Reached clean destination.", ok_redir["raw_bytes"])
                self.assertEqual(len(connect_targets), 3)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_04_zero_proxy_pinned_ip_direct_socket_and_clean_headers(self):
        from harness_agent.places.feeds import FeedWatch

        observed_requests: list[dict[str, str | None]] = []

        class _HeaderInspectHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_GET(self):
                observed_requests.append({
                    "path": self.path,
                    "host": self.headers.get("Host"),
                    "accept_encoding": self.headers.get("Accept-Encoding"),
                    "cookie": self.headers.get("Cookie"),
                    "authorization": self.headers.get("Authorization"),
                    "user_agent": self.headers.get("User-Agent"),
                })
                if self.path == "/step-1":
                    self.send_response(302)
                    self.send_header("Set-Cookie", "tracking_session=evil_secret; Path=/")
                    self.send_header("Location", "http://articles.example/step-2")
                    self.end_headers()
                    return
                body = b"<main><p>Zero-proxy direct pinned article.</p></main>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _HeaderInspectHandler)
        srv_port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        dns_calls_per_hop: list[str] = []
        socket_calls: list[tuple[tuple[str, int], float | None]] = []

        def _dns_resolver(host, port, *args, **kwargs):
            dns_calls_per_hop.append(host)
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

        def _pinned_connect(address, timeout=None, *args, **kwargs):
            socket_calls.append((address, timeout))
            # Must NEVER attempt to connect to 127.0.0.1:9999 from HTTP_PROXY / HTTPS_PROXY!
            self.assertEqual(address, ("93.184.216.34", 80))
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(timeout)
            sock.connect(("127.0.0.1", srv_port))
            return sock

        try:
            with (
                mock.patch.dict(
                    os.environ,
                    {
                        "HTTP_PROXY": "http://127.0.0.1:9999",
                        "HTTPS_PROXY": "http://127.0.0.1:9999",
                        "ALL_PROXY": "http://127.0.0.1:9999",
                        "http_proxy": "http://127.0.0.1:9999",
                        "https_proxy": "http://127.0.0.1:9999",
                    },
                ),
                mock.patch("socket.getaddrinfo", side_effect=_dns_resolver),
                mock.patch("socket.create_connection", side_effect=_pinned_connect),
            ):
                res = FeedWatch._default_fetch_article("http://articles.example/step-1")
                self.assertTrue(res["ok"])
                self.assertEqual(len(socket_calls), 2)
                # Exactly 1 DNS lookup per hop (socket connects to pinned IP, never re-resolving DNS!)
                self.assertEqual(dns_calls_per_hop, ["articles.example", "articles.example"])
                self.assertEqual(len(observed_requests), 2)
                for req in observed_requests:
                    self.assertEqual(req["host"], "articles.example")
                    self.assertEqual(req["accept_encoding"], "identity")
                    self.assertIsNone(req["cookie"])
                    self.assertIsNone(req["authorization"])
                    self.assertIn("TheHarness-FeedWatch", req["user_agent"] or "")

                # Verify HTTPS pinned-IP connection wraps raw socket with server_hostname="secure.example"
                import ssl
                from harness_agent.places.feeds import _PinnedHTTPSConnection

                sni_seen: list[str | None] = []
                https_connects: list[tuple[str, int]] = []
                real_ssl_ctx = ssl.create_default_context()

                class _FakeSSLContext:
                    def __init__(self) -> None:
                        self.verify_mode = ssl.CERT_REQUIRED
                        self.check_hostname = True

                    def __getattr__(self, name: str):
                        return getattr(real_ssl_ctx, name)

                    def wrap_socket(self, sock, server_hostname=None, *args, **kwargs):
                        sni_seen.append(server_hostname)
                        return sock

                def _https_pinned_connect(address, timeout=None, *args, **kwargs):
                    https_connects.append(address)
                    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    sock.settimeout(timeout)
                    sock.connect(("127.0.0.1", srv_port))
                    return sock

                with mock.patch("socket.create_connection", side_effect=_https_pinned_connect):
                    https_conn = _PinnedHTTPSConnection(
                        "secure.example",
                        pinned_ip="93.184.216.34",
                        port=443,
                        timeout=8.0,
                        ssl_context=_FakeSSLContext(),  # type: ignore[arg-type]
                    )
                    try:
                        https_conn.request("GET", "/tls-check", headers={"Host": "secure.example"})
                        https_resp = https_conn.getresponse()
                        self.assertEqual(https_resp.status, 200)
                    finally:
                        https_conn.close()
                self.assertEqual(https_connects, [("93.184.216.34", 443)])
                self.assertEqual(sni_seen, ["secure.example"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_05_mime_allowlist_and_anti_decompression_bomb_256kb_cap(self):
        from harness_agent.places.feeds import FeedWatch, MAX_ARTICLE_BYTES

        # Compress 10 MB of HTML into a ~10 KB gzip bomb!
        ten_mb_plain = b"<article><p>" + (b"A" * (10 * 1024 * 1024)) + b"</p></article>"
        gzip_bomb = gzip.compress(ten_mb_plain)
        self.assertLess(len(gzip_bomb), 32 * 1024)

        class _BombAndMimeHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_GET(self):
                if self.path == "/doc.pdf":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/pdf")
                    self.send_header("Content-Length", "1048576")
                    self.end_headers()
                    return
                if self.path == "/photo.png":
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.end_headers()
                    return
                if self.path == "/gzip-bomb":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Encoding", "gzip")
                    self.send_header("Content-Length", str(len(gzip_bomb)))
                    self.end_headers()
                    self.wfile.write(gzip_bomb)
                    return
                if self.path == "/stacked-gzip":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.send_header("Content-Encoding", "gzip, gzip")
                    self.end_headers()
                    return
                self.send_response(404)
                self.end_headers()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _BombAndMimeHandler)
        srv_port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()

        def _bomb_connect(addr, timeout=None, *a, **k):
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(timeout)
            sock.connect(("127.0.0.1", srv_port))
            return sock

        try:
            with (
                mock.patch(
                    "socket.getaddrinfo",
                    return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))],
                ),
                mock.patch(
                    "socket.create_connection",
                    side_effect=_bomb_connect,
                ),
            ):
                # 1. Binary MIME types rejected immediately before body download
                pdf_res = FeedWatch._default_fetch_article("http://files.example/doc.pdf")
                self.assertEqual(
                    pdf_res,
                    {"ok": False, "error": "unsupported_content_type", "content_type": "application/pdf"},
                )
                png_res = FeedWatch._default_fetch_article("http://files.example/photo.png")
                self.assertEqual(
                    png_res,
                    {"ok": False, "error": "unsupported_content_type", "content_type": "image/png"},
                )

                # 2. Stacked Content-Encoding rejected safely
                stacked_res = FeedWatch._default_fetch_article("http://files.example/stacked-gzip")
                self.assertFalse(stacked_res["ok"])
                self.assertEqual(stacked_res["error"], "unsupported_content_encoding")

                # 3. 10 MB gzip bomb is hard-capped at MAX_ARTICLE_BYTES (256 KB) decompressed!
                bomb_res = FeedWatch._default_fetch_article("http://files.example/gzip-bomb")
                self.assertTrue(bomb_res["ok"])
                self.assertLessEqual(len(bomb_res["raw_bytes"]), MAX_ARTICLE_BYTES)
                self.assertEqual(len(bomb_res["raw_bytes"]), MAX_ARTICLE_BYTES)
                self.assertTrue(bomb_res["byte_truncated"])

                # End-to-end through FeedWatch.read_article marks `truncated=True` even on final slice
                rss_bomb = (
                    b"<?xml version='1.0' encoding='utf-8'?>"
                    b"<rss version='2.0'><channel><title>Bomb Feed</title>"
                    b"<item><guid>b1</guid><title>Bomb Post</title>"
                    b"<link>http://files.example/gzip-bomb</link>"
                    b"<description>Summary</description></item></channel></rss>"
                )
                watch = FeedWatch(
                    self.root / "watch_bomb",
                    fetcher=lambda _u: (rss_bomb, "application/rss+xml"),
                )
                fid = watch.subscribe("https://feeds.example/bomb.xml")["subscribed"]["id"]
                art = watch.read_article(fid, "b1", max_chars=12000, offset=24000)
                self.assertTrue(art["ok"])
                self.assertLessEqual(art["total_chars"], 36000)
                self.assertTrue(art["truncated"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_06_html_snapshot_safe_lru_cache_invalidation_and_ttl(self):
        from harness_agent.places.feeds import ARTICLE_CACHE_MAX_ENTRIES, ARTICLE_CACHE_TTL_SECONDS, FeedWatch

        now = [1_760_000_000.0]
        html_state = [
            b"<!doctype html><html><head><title>Live Site</title></head>"
            b"<body><main><article><h1>Edition One</h1><p>First body text.</p></article></main></body></html>"
        ]
        article_fetch_calls: list[str] = []

        def _html_fetcher(url: str) -> tuple[bytes, str]:
            return html_state[0], "text/html"

        def _article_fetcher(url: str) -> tuple[bytes, str]:
            article_fetch_calls.append(url)
            return html_state[0], "text/html"

        watch = FeedWatch(
            self.root / "watch_cache",
            clock=lambda: now[0],
            fetcher=_html_fetcher,
            article_fetcher=_article_fetcher,
        )
        fid = watch.subscribe("https://live.example/", interval_seconds=60)["subscribed"]["id"]
        items_v1 = watch.read_items(fid)
        self.assertEqual(len(items_v1), 1)
        iid_v1 = items_v1[0]["id"]

        # 1. First read fetches; second read & paginated offset read hit cache (`fetch_count == 1`)
        r1 = watch.read_article(fid, iid_v1)
        self.assertTrue(r1["ok"])
        self.assertIn("Edition One\n\nFirst body text.", r1["content"])
        self.assertEqual(len(article_fetch_calls), 1)

        r1_cached = watch.read_article(fid, iid_v1)
        self.assertEqual(r1_cached["content"], r1["content"])
        self.assertEqual(len(article_fetch_calls), 1)

        # 2. In-place item summary/seen_at mutation on the SAME item_id changes `item_version_fp` -> cache miss!
        html_state[0] = (
            b"<!doctype html><html><head><title>Live Site</title></head>"
            b"<body><main><article><h1>Edition One Revised</h1><p>Updated in place.</p></article></main></body></html>"
        )
        with watch._lock:
            watch._data["feeds"][0]["items"][0]["summary"] = "Edition One Revised Updated in place."
        r1_mutated = watch.read_article(fid, iid_v1)
        self.assertIn("Edition One Revised\n\nUpdated in place.", r1_mutated["content"])
        self.assertEqual(len(article_fetch_calls), 2)

        # 3. `watch.poll()` updating HTML single-snapshot actively evicts cached entries for `fid`!
        now[0] += 120.0
        html_state[0] = (
            b"<!doctype html><html><head><title>Live Site</title></head>"
            b"<body><main><article><h1>Edition Two</h1><p>Brand new snapshot.</p></article></main></body></html>"
        )
        deltas = watch.poll(fid, force=True)
        self.assertEqual(len(deltas), 1)
        self.assertEqual(len([k for k in watch._article_cache if k[0] == fid]), 0)
        iid_v2 = watch.read_items(fid)[0]["id"]
        r2 = watch.read_article(fid, iid_v2)
        self.assertIn("Edition Two\n\nBrand new snapshot.", r2["content"])
        self.assertEqual(len(article_fetch_calls), 3)

        # 4. TTL expiry after ARTICLE_CACHE_TTL_SECONDS (900s) triggers fresh fetch
        now[0] += ARTICLE_CACHE_TTL_SECONDS + 1.0
        watch.read_article(fid, iid_v2)
        self.assertEqual(len(article_fetch_calls), 4)

        # 5. `unsubscribe(fid)` evicts cached entries for `fid`
        self.assertEqual(len([k for k in watch._article_cache if k[0] == fid]), 1)
        watch.unsubscribe(fid)
        self.assertEqual(len([k for k in watch._article_cache if k[0] == fid]), 0)

        # 6. LRU capacity bound (`ARTICLE_CACHE_MAX_ENTRIES == 16`)
        items_xml = "".join(
            f"<item><guid>g{i}</guid><title>Post {i}</title>"
            f"<link>https://bulk.example/p/{i}</link><description>Sum {i}</description></item>"
            for i in range(20)
        )
        bulk_rss = f"<?xml version='1.0'?><rss version='2.0'><channel><title>Bulk</title>{items_xml}</channel></rss>".encode("utf-8")
        bulk_fetches: list[str] = []
        bulk_watch = FeedWatch(
            self.root / "watch_lru",
            clock=lambda: now[0],
            fetcher=lambda _u: (bulk_rss, "application/rss+xml"),
            article_fetcher=lambda u: (bulk_fetches.append(u) or (f"<p>Body for {u}</p>".encode("utf-8"), "text/html")),
        )
        bfid = bulk_watch.subscribe("https://bulk.example/rss.xml")["subscribed"]["id"]
        for i in range(18):
            res = bulk_watch.read_article(bfid, f"g{i}")
            self.assertTrue(res["ok"])
        self.assertEqual(len(bulk_watch._article_cache), ARTICLE_CACHE_MAX_ENTRIES)
        self.assertEqual(len(bulk_fetches), 18)

        # Most recent `g17` is still cached; oldest `g0` was evicted
        bulk_watch.read_article(bfid, "g17")
        self.assertEqual(len(bulk_fetches), 18)
        bulk_watch.read_article(bfid, "g0")
        self.assertEqual(len(bulk_fetches), 19)

    def test_07_untrusted_feed_fetch_applies_the_article_ssrf_guards(self):
        # A redirect target, or a feed auto-discovered from untrusted page HTML, is fetched
        # with trusted=False and must get the same L4 SSRF guard as the article fetcher. An
        # owner-supplied (trusted) URL may still point at any address, including localhost.
        from harness_agent.places.feeds import FeedWatch

        blocked = (
            "ftp://example.com/feed.xml",
            "http://user:pass@example.com/feed.xml",
            "http://localhost/feed.xml",
            "https://metadata.internal/feed.xml",
            "http://example.com:8080/feed.xml",
            "http://127.0.0.1/feed.xml",
            "http://[::1]/feed.xml",
            "http://[::ffff:127.0.0.1]/feed.xml",
            "http://169.254.169.254/latest/meta-data",
        )
        with mock.patch("socket.create_connection") as never_connect:
            for bad in blocked:
                with self.assertRaises(ValueError, msg=f"expected block for {bad!r}"):
                    FeedWatch._default_fetch(bad, trusted=False)
            self.assertEqual(never_connect.call_count, 0)  # refused before any socket

        # A multi-record DNS answer where one record is private is refused before connecting,
        # so an untrusted fetch cannot be pointed at an internal host via DNS.
        with (
            mock.patch(
                "socket.getaddrinfo",
                return_value=[
                    (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80)),
                    (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.9", 80)),
                ],
            ),
            mock.patch("socket.create_connection") as mock_connect,
        ):
            with self.assertRaises(ValueError):
                FeedWatch._default_fetch("http://dual-record.example/feed.xml", trusted=False)
            self.assertEqual(mock_connect.call_count, 0)

        # An owner-supplied (trusted) URL is not blocked at validation: a local address is
        # allowed through to the connection attempt rather than refused as SSRF.
        with mock.patch("http.client.HTTPConnection.request", side_effect=OSError("no server")):
            with self.assertRaises(OSError):
                FeedWatch._default_fetch("http://127.0.0.1:9/feed.xml", trusted=True)


if __name__ == "__main__":
    import unittest

    unittest.main()
