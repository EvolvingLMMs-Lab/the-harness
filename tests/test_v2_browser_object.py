"""Ghost Bot v2 Wave 2B: the browser world object (wave2_contracts.md Frozen v1.5 section 3).

Runs against the real Wave 1 kernel (SharedSubstrate, EventTopologyGraph, ObjectiveBroadcastField)
and real files on disk. Web pages come from a stub fetcher; local pages are real files.
"""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
for sub in ("src", "packages/agent", "packages/browser", "packages/computer"):
    if str(REPO / sub) not in sys.path:
        sys.path.insert(0, str(REPO / sub))

from declared_action_checks import check_calls, check_form
from harness_agent.places.browser_object import (
    FEED_PUSH,
    OPS,
    SELF_BROWSE,
    TEXT_EXCERPT_CHARS,
    BrowserWorldObject,
)
from harness_agent.places.event_topology import EventTopologyGraph
from harness_agent.places.objective_broadcast import ObjectiveBroadcastField
from harness_agent.places.world_substrate import (
    DeclaresActions,
    SharedSubstrate,
    WorldEvent,
    WorldObjectSpec,
    WorldReceipt,
    world_writes,
)

T0 = 1_800_000_000.0
WAKE = {"kind": "wake", "ref_id": "wake-1"}
LONG_BODY = " ".join(f"word{i}" for i in range(3000))


class Clock:
    def __init__(self) -> None:
        self.t = T0

    def __call__(self) -> float:
        return self.t


class StubWeb:
    """Web pages by URL; records every fetch."""

    def __init__(self, pages: dict[str, str]) -> None:
        self.pages, self.calls = pages, []

    def __call__(self, url: str) -> dict:
        self.calls.append(url)
        if url not in self.pages:
            return {"ok": False, "error": "http_error", "detail": "HTTP 404"}
        return {"ok": True, "raw_bytes": self.pages[url].encode(), "content_type": "text/html", "charset": "utf-8",
                "final_url": url}


class Terminal:
    """A minimal second world object (stand-in for W2C) that passes target_ids through."""

    def spec(self) -> WorldObjectSpec:
        return WorldObjectSpec(id="terminal", kind="terminal", declared_action_count=4, kappa_ext=0, kappa_write=1,
                               cap=frozenset({"read", "reversible"}))

    def view(self, actor_id: str) -> dict:
        return {}

    def invoke(self, actor_id: str, action: str, args) -> WorldReceipt:
        return WorldReceipt(ok=True, object_id="terminal", action=action, outcome_key="exit:0", delta_hash="d",
                            ts=T0, artifacts=tuple(args.get("target_ids", ())))


def page(title: str, body: str, links: str = "") -> str:
    return (f"<!doctype html><html><head><title>{title}</title><script>alert('x')</script></head>"
            f"<body><article><h1>{title}</h1><p>{body}</p>{links}</article></body></html>")


class World:
    def __init__(self, root: Path, *, web: StubWeb | None = None, mounted: tuple[Path, ...] = ()) -> None:
        self.root, self.clock = root, Clock()
        self.web = web or StubWeb({})
        self.sub = SharedSubstrate(root / "me", mounted_roots=mounted, persist_dir=root / "state", clock=self.clock)
        self.etg, self.obf = EventTopologyGraph(), ObjectiveBroadcastField()
        self.sub.subscribe(self.etg.ingest_event)
        self.sub.subscribe(self.obf.ingest_event)
        self.browser = self.make_browser()
        self.sub.register_object(self.browser)
        self.obf.register_prior(self.browser.spec())

    def make_browser(self) -> BrowserWorldObject:
        return BrowserWorldObject(self.sub, state_path=self.root / "state" / "browser.json",
                                  content_dir=self.root / "state" / "pages", fetcher=self.web, clock=self.clock)

    def write(self, rel: str, text: str) -> Path:
        path = self.sub.personal_root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def disk_events(self) -> list[dict]:
        lines = (self.root / "state" / "events.jsonl").read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()


class SelfBrowseTests(Base):
    def test_open_local_html_returns_title_and_readable_text_and_the_canonical_uri(self) -> None:
        w = World(self.root)
        path = w.write("out/report.html", page("Lattice report", LONG_BODY))
        receipt = w.browser.act("opus", "open_local", {"path": "out/report.html"}, caused_by=WAKE)
        canonical = w.sub.resolve_uri(path).as_uri()
        self.assertTrue(receipt.ok, receipt.error)
        self.assertEqual(receipt.data["canonical_uri"], canonical)
        self.assertEqual(receipt.data["title"], "Lattice report")
        self.assertEqual(len(receipt.data["text_excerpt"]), TEXT_EXCERPT_CHARS)
        self.assertIn("word0", receipt.data["text_excerpt"])
        self.assertNotIn("alert(", receipt.data["text_excerpt"])
        self.assertTrue(Path(receipt.data["content_path"]).read_text(encoding="utf-8").endswith("word2999"))
        # Same canonical URI whether the agent names a relative path, an absolute path or a file:// URI.
        for alias in (str(path), path.as_uri()):
            again = w.browser.act("opus", "open_local", {"path": alias}, caused_by=WAKE)
            self.assertEqual(again.data["canonical_uri"], canonical)

    def test_self_browse_event_on_disk(self) -> None:
        web = StubWeb({"https://example.org/a": page("A", "alpha")})
        w = World(self.root, web=web)
        w.browser.act("opus", "open_url", {"url": "https://example.org/a",
                                                "target_ids": ["thought-7", "https://example.org/earlier"]},
                      caused_by=WAKE)
        ev = w.disk_events()[-1]
        self.assertEqual((ev["kind"], ev["action"], ev["actor_id"], ev["source_id"]),
                         ("object.invoked", "self_browse", "opus", "browser"))
        self.assertEqual(ev["action_kind"], "object.invoked:self_browse")
        self.assertEqual(ev["payload"]["args"]["op"], "open_url")
        self.assertEqual(ev["payload"]["data"]["action_key"], "open_url:https://example.org/a")
        self.assertEqual(ev["caused_by"], WAKE)
        self.assertEqual(ev["payload"]["data"]["browse_mode"], SELF_BROWSE)
        self.assertEqual(ev["payload"]["data"]["url"], "https://example.org/a")
        self.assertIn("https://example.org/a", ev["uris"])
        self.assertIn("https://example.org/a", ev["target_ids"])
        self.assertIn("thought-7", ev["target_ids"])  # caller target_ids pass through
        self.assertIn("https://example.org/earlier", ev["target_ids"])
        self.assertEqual(ev["uris"], ["https://example.org/a"])  # and never pose as opened addresses
        self.assertTrue(ev["event_id"] and ev["seq"] > 0)
        self.assertEqual(w.sub.get_event(ev["event_id"]).payload["data"]["title"], "A")

    def test_every_agent_action_marks_self_browse_and_navigation_updates_tabs(self) -> None:
        web = StubWeb({"https://example.org/a": page("A", "alpha", '<a href="/b">b</a>'),
                       "https://example.org/b": page("B", "beta")})
        w = World(self.root, web=web)
        w.browser.act("opus", "open_url", {"url": "https://example.org/a"}, caused_by=WAKE)
        followed = w.browser.act("opus", "follow_link", {"href": "/b"}, caused_by=WAKE)
        self.assertEqual(followed.data["url"], "https://example.org/b")
        w.browser.act("opus", "read_page", {}, caused_by=WAKE)
        w.browser.act("opus", "bookmark", {}, caused_by=WAKE)
        view = w.browser.view("opus")
        self.assertEqual([t["url"] for t in view["tabs"]], ["https://example.org/b"])
        self.assertEqual(view["bookmarks"][0]["url"], "https://example.org/b")
        w.browser.act("opus", "close_tab", {}, caused_by=WAKE)
        self.assertEqual(w.browser.view("opus")["tabs"], [])
        rows = [(e["action"], e["payload"]["data"].get("op"), e["payload"]["data"].get("browse_mode"))
                for e in w.disk_events() if e["kind"] == "object.invoked"]
        self.assertEqual({a for a, _, _ in rows}, {"self_browse"})
        self.assertEqual({o for _, o, _ in rows}, set(OPS) - {"open_local"})
        self.assertEqual({m for _, _, m in rows}, {SELF_BROWSE})

    def test_no_browser_action_is_a_write_not_even_a_bookmark_or_a_stored_snapshot(self) -> None:
        web = StubWeb({"https://example.org/a": page("A", "alpha", '<a href="/b">b</a>'),
                       "https://example.org/b": page("B", "beta")})
        w = World(self.root, web=web)
        w.write("notes.html", page("Notes", "n"))
        for op, args in (("open_url", {"url": "https://example.org/a"}), ("follow_link", {"href": "/b"}),
                         ("read_page", {}), ("open_local", {"path": "notes.html"}), ("close_tab", {}),
                         ("open_url", {"url": "https://example.org/missing"}),
                         ("bookmark", {}), ("bookmark", {})):  # nothing later can point at a bookmark
            with self.subTest(op=op):
                receipt = w.browser.act("opus", op, args, caused_by=WAKE)
                self.assertNotIn("wrote", receipt.data)
                self.assertNotIn("wrote_in", receipt.data)
        self.assertEqual(len(w.browser.view("opus")["bookmarks"]), 1)
        self.assertTrue(list((self.root / "state" / "pages").iterdir()))  # snapshots are its own working files
        pushed = w.browser.ingest_feed_update("hn", {"id": "1", "title": "t", "link": "https://news.example/1"})
        self.assertNotIn("wrote", pushed.payload["data"])
        self.assertEqual(world_writes(w.sub.events_since()), [])

    def test_loading_a_page_declares_its_address_as_used_and_no_other_action_declares_use(self) -> None:
        web = StubWeb({"https://example.org/a": page("A", "alpha", '<a href="/b">b</a>'),
                       "https://example.org/b": page("B", "beta")})
        w = World(self.root, web=web)
        local = w.sub.resolve_uri(w.write("notes.html", page("Notes", "n"))).as_uri()
        for op, args, address in (("open_url", {"url": "https://example.org/a"}, "https://example.org/a"),
                                  ("follow_link", {"href": "/b"}, "https://example.org/b"),
                                  ("read_page", {}, "https://example.org/b"),
                                  ("open_local", {"path": "notes.html"}, local)):
            with self.subTest(op=op):
                self.assertEqual(w.browser.act("opus", op, args, caused_by=WAKE).data["used"], [address])
        for op, args in (("bookmark", {}), ("close_tab", {}), ("open_url", {"url": "https://example.org/missing"}),
                         ("open_local", {"path": "nowhere.html"})):
            with self.subTest(op=op):
                self.assertNotIn("used", w.browser.act("opus", op, args, caused_by=WAKE).data)
        pushed = w.browser.ingest_feed_update("hn", {"id": "1", "title": "t", "link": "https://news.example/1"})
        self.assertNotIn("used", pushed.payload["data"])

    def test_tabs_bookmarks_history_and_feeds_survive_a_restart(self) -> None:
        web = StubWeb({"https://example.org/a": page("A", "alpha")})
        w = World(self.root, web=web)
        w.write("notes.html", page("Notes", "n"))
        w.browser.act("opus", "open_url", {"url": "https://example.org/a"}, caused_by=WAKE)
        w.browser.act("opus", "bookmark", {}, caused_by=WAKE)
        w.browser.act("opus", "open_local", {"path": "notes.html"}, caused_by=WAKE)
        w.browser.ingest_feed_update("hn", {"id": "1", "title": "t", "link": "https://news.example/1"})
        before = w.browser.view("opus")
        self.assertEqual((len(before["tabs"]), before["active_tab"], len(before["bookmarks"]), before["history_len"]),
                         (2, "tab-2", 1, 2))
        reborn = w.make_browser()
        self.assertEqual(reborn.view("opus"), before)
        self.assertEqual(reborn._history, w.browser._history)
        opened = reborn.invoke("opus", "self_browse", {"op": "open_url", "url": "https://example.org/a"})
        self.assertEqual(opened.data["tab_id"], "tab-3")  # tab numbering continues

    def test_failures_are_recorded_without_state_change(self) -> None:
        w = World(self.root, web=StubWeb({}))
        before = w.browser.view("opus")
        for action, args in (("open_url", {"url": "https://example.org/missing"}), ("open_url", {"url": "ftp://x/y"}),
                             ("open_url", {"url": "https://user:pw@example.org/"}), ("follow_link", {"href": "/x"}),
                             ("read_page", {}), ("close_tab", {"tab_id": "tab-9"}), ("fly", {}),
                             ("ingest_feed_update", {"feed_id": "x"}), (None, {})):
            with self.subTest(action=action, args=args):
                receipt = w.browser.act("opus", action, args, caused_by=WAKE)
                self.assertFalse(receipt.ok)
                self.assertTrue(receipt.error)
                self.assertEqual(w.browser.view("opus"), before)
        self.assertTrue(all(not e["payload"]["ok"] for e in w.disk_events() if e["kind"] == "object.invoked"))


class BoundaryTests(Base):
    def vectors(self, w: World, outside: Path) -> list[str]:
        secret = outside / "secret.html"
        secret.write_text(page("secret", "s"), encoding="utf-8")
        vs = [
            str(secret), secret.as_uri(), "../outside/secret.html", "../../etc/passwd", "out/../../outside/secret.html",
            "file://evil.example/share/x.html", "file:///" + str(secret).replace("\\", "/") + "?q=1",
            secret.as_uri() + "#frag", "\\\\server\\share\\x.html", "//server/share/x.html", "\\\\?\\C:\\x.html",
            "\\\\.\\PhysicalDrive0", "CON", "nul.html", "out/aux.txt", "COM1", "LPT1.txt", "notes.html:secret",
            "C:notes.html", "javascript:alert(1)", "data:text/html,<p>x</p>", "ftp://example.org/x", "",
            "out/\x00x.html", "/etc/passwd" if os.name != "nt" else "\\Windows\\win.ini",
        ]
        link = w.sub.personal_root / "escape"
        try:
            os.symlink(outside, link, target_is_directory=True)
        except OSError:
            if os.name == "nt":  # no symlink privilege: a junction escapes the same way
                import _winapi
                _winapi.CreateJunction(str(outside), str(link))
            else:
                raise
        vs += ["escape/secret.html", (link / "secret.html").as_uri()]
        return vs

    def test_open_local_refuses_every_escape(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        w = World(self.root)
        vectors = self.vectors(w, outside)
        self.assertGreaterEqual(len(vectors), 20)
        for v in vectors:
            with self.subTest(vector=v):
                receipt = w.browser.invoke("opus", "self_browse", {"op": "open_local", "path": v})
                self.assertFalse(receipt.ok)
                self.assertEqual(w.browser.view("opus")["tabs"], [])
        w.write("ok.html", page("ok", "fine"))
        self.assertTrue(w.browser.invoke("opus", "self_browse", {"op": "open_local", "path": "ok.html"}).ok)
        wrong_action = w.browser.invoke("opus", "open_local", {"op": "open_local", "path": "ok.html"})
        self.assertFalse(wrong_action.ok)  # only action="self_browse" reaches an op
        self.assertIn("self_browse", wrong_action.error)

    def test_mounted_roots_are_authorized_too(self) -> None:
        mount = self.root / "workspace"
        mount.mkdir()
        (mount / "index.html").write_text(page("Mounted", "m"), encoding="utf-8")
        w = World(self.root, mounted=(mount,))
        receipt = w.browser.invoke("opus", "self_browse", {"op": "open_local", "path": str(mount / "index.html")})
        self.assertTrue(receipt.ok, receipt.error)
        self.assertEqual(receipt.data["canonical_uri"], Path(os.path.realpath(mount / "index.html")).as_uri())

    def test_browser_shield_keeps_http_only_without_a_resolver_and_authorizes_with_one(self) -> None:
        try:
            from benches.browser.runtime import BrowserShield
            from harness_computer.shield import DesktopShieldProfile
        except ImportError as exc:  # the browser package must be importable in this environment
            self.fail(f"browser runtime not importable: {exc}")
        outside = self.root / "outside"
        outside.mkdir()
        w = World(self.root)
        good = w.write("site/index.html", page("Site", "s"))
        profile = DesktopShieldProfile(screen=(1280, 800))
        plain = BrowserShield(profile)
        self.assertTrue(plain.check({"type": "navigate", "url": "https://example.org/"}).command)
        self.assertFalse(plain.check({"type": "navigate", "url": good.as_uri()}).command)
        guarded = BrowserShield(profile, local_resolver=w.sub.resolve_uri)
        for alias in (good.as_uri(), str(good), "site/index.html"):
            with self.subTest(alias=alias):
                result = guarded.check({"type": "navigate", "url": alias})
                self.assertEqual(result.command, {"type": "navigate", "url": w.sub.resolve_uri(good).as_uri()})
        self.assertEqual(guarded.check({"type": "navigate", "url": "https://example.org/"}).command,
                         {"type": "navigate", "url": "https://example.org/"})
        vectors = self.vectors(w, outside)
        for v in vectors:
            with self.subTest(vector=v):
                self.assertFalse(guarded.check({"type": "navigate", "url": v}).command)
        self.assertFalse(guarded.check({"type": "navigate", "url": good.as_uri(), "extra": 1}).command)


class FeedPushTests(Base):
    def test_feed_push_follows_the_exogenous_invariant(self) -> None:
        w = World(self.root)
        before_tabs = w.browser.view("")["tabs"]
        w.browser.ingest_feed_update("feed-hn", {"id": "i1", "title": "Ring attention", "link": "https://news.example/1",
                                                 "summary": "long context", "feed_title": "HN"})
        ev = w.disk_events()[-1]
        self.assertEqual((ev["kind"], ev["action"], ev["actor_id"], ev["action_kind"]),
                         ("object.exogenous", "", "", "object.exogenous"))
        self.assertEqual(ev["caused_by"], {"kind": "exogenous", "ref_id": "feed-hn"})
        self.assertEqual(ev["payload"]["browse_mode"], FEED_PUSH)
        self.assertEqual(ev["payload"]["data"]["browse_mode"], FEED_PUSH)
        self.assertEqual(ev["payload"]["exogenous_kind"], FEED_PUSH)
        self.assertEqual((ev["uris"], ev["target_ids"]), (["https://news.example/1"], ["https://news.example/1"]))
        self.assertEqual(w.browser.view("")["tabs"], before_tabs)
        self.assertEqual(w.browser.view("")["feeds"]["feed-hn"]["unread"], 1)

    def test_feedwatch_deltas_fold_in(self) -> None:
        w = World(self.root)
        events = w.browser.ingest_feed_updates([{"feed_id": "a", "id": "1", "link": "https://x.example/1"},
                                                {"feed_id": "b", "id": "2", "link": "https://y.example/2"}])
        self.assertEqual([e.caused_by["ref_id"] for e in events], ["a", "b"])
        with self.assertRaises(ValueError):
            w.browser.ingest_feed_update("", {"id": "x"})
        with self.assertRaises(ValueError):
            w.browser.ingest_feed_update("c", {"id": "x", "link": "javascript:alert(1)"})


class KernelSeamTests(Base):
    def test_obf_counts_self_browse_as_interaction_and_feed_push_as_exogenous(self) -> None:
        pages = {f"https://example.org/{i}": page(f"P{i}", f"body {i}") for i in range(8)}
        w = World(self.root, web=StubWeb(pages))
        for i in range(8):
            w.browser.act("opus", "open_url", {"url": f"https://example.org/{i}"}, caused_by=WAKE)
        for i in range(40):
            w.browser.ingest_feed_update("feed", {"id": str(i), "link": f"https://news.example/{i}"})
        state = w.obf.to_dict()["objects"]["browser"]
        self.assertEqual(len(state["window_actions"]), 8)
        # 40 pushes plus the substrate's own `object.registered` event, which OBF also folds in as an
        # exogenous transition ('' -> 'registered'); a single constant transition adds no entropy.
        self.assertEqual(state["window_exo"][0], ["", "registered"])
        self.assertEqual(len(state["window_exo"]), 41)
        w.obf.update_calibration("browser")
        vec = w.obf.vector("browser")
        self.assertGreater(vec["h_exo"], 3.0)
        self.assertEqual(vec["unprocessed"], 40.0)
        # Pushes alone never raise empowerment: a browser that only received them stays at its decayed prior.
        only_push = World(self.root / "b")
        for i in range(40):
            only_push.browser.ingest_feed_update("feed", {"id": str(i), "link": f"https://news.example/{i}"})
        only_push.obf.update_calibration("browser")
        self.assertEqual(only_push.obf.to_dict()["objects"]["browser"]["window_actions"], [])
        self.assertEqual(only_push.obf.vector("browser")["empowerment"], 0.5 * math.log2(len(OPS)))  # prior only

    def test_pages_are_topology_nodes_and_a_reference_bridges_24_hours(self) -> None:
        w = World(self.root, web=StubWeb({"https://example.org/paper": page("Paper", "p")}))
        w.sub.register_object(Terminal())
        w.browser.act("opus", "open_url", {"url": "https://example.org/paper"}, caused_by=WAKE)
        self.assertIn("https://example.org/paper", w.etg.nodes())
        w.clock.t = T0 + 20 * 3600  # far beyond the 30-minute co-occurrence window
        w.sub.invoke_object("opus", "terminal", "write_file", {"target_ids": ["https://example.org/paper"]},
                            caused_by={"kind": "event", "ref_id": w.disk_events()[-1]["event_id"]})
        self.assertGreater(w.etg.channel_weights("terminal", "https://example.org/paper", t=w.clock.t)["ref"], 0.0)
        field = w.obf.diffuse(w.etg, t=w.clock.t)
        self.assertIn("https://example.org/paper", field)

    def test_local_page_uri_matches_resolve_uri_character_for_character(self) -> None:
        w = World(self.root)
        path = w.write("art/plot.html", page("Plot", "x"))
        w.browser.act("opus", "open_local", {"path": "art/plot.html"}, caused_by=WAKE)
        ev = w.disk_events()[-1]
        self.assertEqual(ev["uris"], [w.sub.resolve_uri(path).as_uri()])
        self.assertIn(w.sub.resolve_uri(path).as_uri(), w.etg.nodes())

    def test_invalid_cause_has_no_side_effect(self) -> None:
        w = World(self.root, web=StubWeb({"https://example.org/a": page("A", "a")}))
        n_events = len(w.disk_events())
        for bad in ("self_wake", {"kind": "dream", "ref_id": "x"}, {"kind": "wake"}, {"kind": "timer", "ref_id": "t"}):
            with self.subTest(caused_by=bad), self.assertRaises(ValueError):
                w.sub.invoke_object("opus", "browser", "self_browse", {"op": "open_url", "url": "https://example.org/a"},
                                    caused_by=bad)
        for bad in ({}, None):
            with self.subTest(act_caused_by=bad), self.assertRaises(ValueError):
                w.browser.act("opus", "open_url", {"url": "https://example.org/a"}, caused_by=bad)
        self.assertEqual(len(w.disk_events()), n_events)
        self.assertEqual(w.browser.view("opus")["tabs"], [])
        self.assertEqual(w.web.calls, [])

    def test_kernel_gate_forbids_importing_the_browser_object(self) -> None:
        sys.path.insert(0, str(REPO / "tests"))
        from test_v2_kernel_dag_gate import import_violations
        for module in ("objective_broadcast", "event_topology", "world_substrate"):
            problems, _ = import_violations("from harness_agent.places import browser_object\n",
                                            f"harness_agent.places.{module}")
            self.assertTrue(problems, module)


class SharedPreviewTests(Base):
    def share(self, w: World, uri: str, *, moment_id: str = "m-1", vis=("*",)) -> WorldEvent:
        """An App-side share (W2A stand-in): a moment that references the artifact."""
        return w.sub.emit_event(WorldEvent(seq=0, ts=w.clock(), kind="object.invoked", actor_id="opus", source_id="app",
                                           action="publish", target_ids=(uri,), uris=(uri,), vis=vis,
                                           caused_by=WAKE, payload={"moment_id": moment_id, "text": "made a plot"}))

    def snapshot(self, w: World):
        state = (self.root / "state" / "browser.json")
        return (len(w.disk_events()), w.browser.view("opus"), w.browser.view("owner"), list(w.browser._history),
                state.read_bytes() if state.exists() else b"", list(w.web.calls))

    def test_preview_is_read_only_and_reports_whether_the_agent_opened_it(self) -> None:
        w = World(self.root)
        path = w.write("art/plot.html", page("Plot", "the curve bends at 3"))
        uri = w.sub.resolve_uri(path).as_uri()
        self.share(w, uri)
        before = self.snapshot(w)
        preview = w.browser.get_shared_preview(viewer="owner", moment_id="m-1")
        self.assertTrue(preview["ok"], preview)
        self.assertEqual(self.snapshot(w), before)  # no event, no tab, no history, no state write, no fetch
        self.assertEqual((preview["source_kind"], preview["source_id"], preview["canonical_uri"], preview["title"]),
                         ("moment", "m-1", uri, "Plot"))
        self.assertIn("the curve bends at 3", preview["text_excerpt"])
        self.assertNotIn("<", preview["text_excerpt"])
        self.assertEqual(preview["headers"], {"X-Content-Type-Options": "nosniff"})
        self.assertTrue(preview["snapshot_mime"].startswith("text/plain"))
        self.assertFalse(preview["opened_by_agent"])
        w.browser.act("opus", "open_local", {"path": "art/plot.html"}, caused_by=WAKE)
        self.assertTrue(w.browser.get_shared_preview(moment_id="m-1")["opened_by_agent"])
        by_uri = w.browser.get_shared_preview(uri=str(path))
        self.assertEqual((by_uri["source_id"], by_uri["canonical_uri"]), ("m-1", uri))

    def test_preview_refuses_invisible_shares_unlinked_and_unauthorized_paths(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "x.html").write_text(page("x", "x"), encoding="utf-8")
        w = World(self.root)
        path = w.write("art/private.html", page("Private", "p"))
        self.share(w, w.sub.resolve_uri(path).as_uri(), moment_id="m-private", vis=("carbon",))
        self.share(w, (outside / "x.html").as_uri(), moment_id="m-outside")
        before = self.snapshot(w)
        for kwargs in ({"moment_id": "m-private"}, {"moment_id": "m-outside"}, {"moment_id": "m-none"},
                       {"uri": str(outside / "x.html")}, {"uri": str(path)}, {}):
            with self.subTest(**kwargs):
                self.assertFalse(w.browser.get_shared_preview(viewer="owner", **kwargs)["ok"])
        self.assertTrue(w.browser.get_shared_preview(viewer="carbon", moment_id="m-private")["ok"])
        self.assertEqual(self.snapshot(w), before)


class WhoCanSeeTests(Base):
    def test_tabs_bookmarks_and_browsing_of_one_agent_are_visible_to_it_alone(self) -> None:
        web = StubWeb({f"https://example.org/{n}": page(n, n, '<a href="/b">b</a>') for n in ("a", "b")})
        w = World(self.root, web=web)
        w.browser.act("opus", "open_url", {"url": "https://example.org/a"}, caused_by=WAKE)
        w.browser.act("opus", "bookmark", {}, caused_by=WAKE)
        mine = w.browser.view("opus")
        self.assertEqual([(t["url"], t["vis"]) for t in mine["tabs"]], [("https://example.org/a", ["opus"])])
        self.assertEqual([(b["url"], b["vis"]) for b in mine["bookmarks"]], [("https://example.org/a", ["opus"])])
        for other in ("sonnet", ""):
            self.assertNotIn("example.org", json.dumps(w.browser.view(other)))
        # Nor does acting reach another's tab, by its id or as the active one.
        for op, args in (("read_page", {}), ("read_page", {"tab_id": "tab-1"}), ("follow_link", {"href": "/b"}),
                         ("bookmark", {}), ("close_tab", {"tab_id": "tab-1"})):
            refused = w.browser.act("sonnet", op, args, caused_by=WAKE)
            self.assertFalse(refused.ok)
            self.assertNotIn("example.org", json.dumps(refused.to_dict()))
        kept = w.browser.act("sonnet", "bookmark", {"url": "https://example.org/a"}, caused_by=WAKE)
        self.assertEqual((kept.outcome_key, kept.data["bookmarks"]), ("bookmark:added", 1))
        w.browser.act("sonnet", "open_url", {"url": "https://example.org/b"}, caused_by=WAKE)
        self.assertEqual(w.browser.act("sonnet", "close_tab", {}, caused_by=WAKE).data["tabs"], 0)
        self.assertEqual(w.browser.view("opus"), mine)
        self.assertEqual({(ev.actor_id, ev.vis) for ev in w.sub.events_since() if ev.kind == "object.invoked"},
                         {("opus", ("opus",)), ("sonnet", ("sonnet",))})
        # Whose the feeds are nothing says: they are visible to whoever can see the browser.
        pushed = w.browser.ingest_feed_update("hn", {"id": "1", "title": "t"})
        self.assertEqual(pushed.vis, ("*",))
        self.assertEqual(w.browser.view("sonnet")["feeds"], w.browser.view("opus")["feeds"])


class DeclaredActionTests(Base):
    def test_every_operation_is_declared_and_the_declaration_is_accepted(self) -> None:
        w = World(self.root, web=StubWeb({"https://example.org/a": page("A", "alpha", '<a href="/a">a</a>')}))
        w.write("notes.html", page("Notes", "n"))
        self.assertIsInstance(w.browser, DeclaresActions)
        parameters = check_form(self, w.browser.declared_actions("opus"))
        self.assertEqual(set(parameters), {SELF_BROWSE})
        ops = parameters[SELF_BROWSE]["properties"]["op"]["enum"]
        self.assertEqual(set(ops), {n.removeprefix("_do_") for n in dir(BrowserWorldObject) if n.startswith("_do_")})
        calls = [
            (SELF_BROWSE, {"op": "open_url", "url": "https://example.org/a"}),
            (SELF_BROWSE, {"op": "open_local", "path": "notes.html"}),
            (SELF_BROWSE, {"op": "follow_link", "href": "/a", "tab_id": "tab-1"}),
            (SELF_BROWSE, {"op": "read_page"}),
            (SELF_BROWSE, {"op": "bookmark", "url": "https://example.org/a", "title": "A"}),
            (SELF_BROWSE, {"op": "close_tab"}),
        ]
        check_calls(self, parameters, calls)
        self.assertEqual({args["op"] for _, args in calls}, set(ops))
        for action, args in calls:
            with self.subTest(args=args):
                receipt = w.sub.invoke_object("opus", "browser", action, args, caused_by=WAKE)
                self.assertTrue(receipt.ok, receipt.error)


if __name__ == "__main__":
    unittest.main()
