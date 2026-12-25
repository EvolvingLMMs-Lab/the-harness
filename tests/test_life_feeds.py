"""The subscriptions of an agent are the ones in its world: what the Agent and the person at a frontend do with them, how their sources
are looked at from outside, what the behaviour tree is told, reading an article, and what was kept elsewhere before."""

import contextlib
import io
import json
import threading
import time
import unittest
from unittest import mock

from test_life_exchange import ExchangeCase, on_host
from test_life_world import LifeWorldCase, _Model, until

from harness.sdk import Problem
from harness_agent import host
from harness_agent.app import exchanged
from harness_agent.app.browser import subscription_name
from harness_agent.memory.state import Identity
from harness_agent.places.chats import MAIN
from harness_agent.runtime.life import Life
from harness_agent.runtime.life_feeds import BROWSER
from harness_agent.runtime.world_exchange import USER

AGENT = {"object": "/Agent"}
NEWS, SITE = "https://news.example/feed.xml", "https://site.example/"
PATH = f"{BROWSER}/{subscription_name(NEWS)}"
START = 1_790_000_000.0


class Web:
    """Sources, by their URL, as a fetcher: each a list of items, the latest first, a page, or an exception."""

    def __init__(self):
        self.at, self.asked = {NEWS: ["a"]}, []
        self.go, self.waiting = threading.Event(), threading.Event()
        self.go.set()

    def __call__(self, url):
        self.asked.append(url)
        self.waiting.set()
        self.go.wait(20)
        found = self.at[url]
        if isinstance(found, Exception):
            raise found
        if isinstance(found, str):
            return found.encode(), "text/html"
        items = "".join(f"<item><guid>{one}</guid><title>Item {one}</title><link>https://news.example/{one}</link>"
                        f"<description>About {one}</description><pubDate>today</pubDate></item>" for one in found)
        return f"<rss version='2.0'><channel><title>News</title>{items}</channel></rss>".encode(), "application/rss+xml"


def told(life):
    """The events `feed.new_item` that the tree of a life is given."""
    return [row for row in life.chats.read(MAIN, limit=None) if row.get("kind") == "feed.new_item"]


def databases(case, life):
    return {name: value for name, value in case.disk(life).items() if name.endswith(".db")}


class FeedsCase(LifeWorldCase):
    def setUp(self):
        super().setUp()
        self.web, self.now = Web(), START
        self.addCleanup(self.web.go.set)

    def life(self, name="ada"):
        life = Life(Identity(name), model=lambda *a, **k: _Model(), clock=lambda: self.now, orient_on_start=False, feed_fetcher=self.web)
        self.lives.append(life)
        life.start()
        return life

    def ask(self, life, op, **given):
        return life.feeds_action(MAIN, {"op": op, **given})

    def later(self, life, seconds=901):
        """So much later, and the loop has looked at the time and the sources, and has nothing to do."""
        self.now += seconds
        asked = len(self.web.asked)
        life.inbox.put(("tick",))
        self.assertTrue(until(lambda: len(self.web.asked) > asked))
        self.quiet(life)

    def quiet(self, life):
        calm = 0
        for _ in range(400):
            calm = calm + 1 if life.inbox.empty() and not life.busy and not life.feeds._looking and not life._settling else 0
            if calm == 6:
                return
            time.sleep(0.05)
        self.fail("it does not settle")


class ToolTests(FeedsCase):
    def test_the_agent_subscribes_in_its_world(self):
        life = self.life()
        made = self.ask(life, "subscribe", url=NEWS)
        self.assertEqual(made["subscribed"] | {"last_checked": 0}, {
            "id": PATH, "url": NEWS, "title": "News", "source_type": "rss", "added_by": life.identity.name, "scope": "personal",
            "interval_seconds": 900.0, "last_checked": 0, "last_error": None, "item_count": 1})
        own = self.content(life, PATH)
        self.assertEqual((own["creator"], own["url"], [item["id"] for item in own["items"]]), (AGENT, NEWS, ["a"]))
        self.assertEqual(self.records(life, program="subscribe")[-1].cause.path, "/Agent")
        again = self.ask(life, "subscribe", url=NEWS, title="mine", interval_seconds=60)
        self.assertEqual((again["already"], again["subscribed"]["title"], again["subscribed"]["interval_seconds"]), (True, "mine", 60))
        listed = self.ask(life, "list")
        self.assertEqual((listed["counts"], listed["scope_counts"]), ({PATH: 1}, {"shared": 0, "personal": 1}))
        item, = self.ask(life, "read", id=PATH)["items"]
        self.assertEqual(item, {"id": "a", "title": "Item a", "link": "https://news.example/a", "summary": "About a", "published": "today",
                                "seen_at": START, "feed_id": PATH, "feed_title": "mine", "source_type": "rss", "scope": "personal"})
        self.quiet(life)
        self.assertEqual((told(life), self.web.asked), ([], [NEWS]))
        self.assertEqual(self.ask(life, "unsubscribe", id=PATH), {"unsubscribed": PATH, "scope": "personal"})
        self.assertIn("error", self.ask(life, "unsubscribe", id=PATH))
        self.assertEqual(self.names(life, BROWSER), [])
        self.assertEqual(list(life.identity.directory.glob("feeds*")), [])

    def test_what_is_looked_at_before_it_enters(self):
        self.web.at |= {SITE: f"<html><head><title>Site</title><link rel='alternate' type='application/rss+xml' href='{NEWS}'></head></html>",
                        "https://gone.example/": OSError("the line is dead"), "https://page.example/": "<title>Page</title><p>one</p>"}
        life = self.life()
        for wrong in ("", "ftp://x.example/", "x.example"):
            self.assertIn("http", self.ask(life, "subscribe", url=wrong)["error"])
        found = self.ask(life, "subscribe", url=SITE)
        self.assertEqual((found["discovered_from"], found["subscribed"]["id"], found["subscribed"]["discovered_from"]), (SITE, PATH, SITE))
        gone = self.ask(life, "subscribe", url="https://gone.example/")["subscribed"]
        self.assertEqual((gone["last_error"], gone["title"], gone["source_type"]), ("the line is dead", "gone.example", None))
        self.assertIn("warning", self.ask(life, "subscribe", url="https://page.example/"))
        self.assertEqual(len(self.names(life, BROWSER)), 3)

    def test_an_article_is_read_in_the_browser(self):
        life = self.life()
        self.ask(life, "subscribe", url=NEWS)
        got = {"ok": True, "raw_bytes": b"<title>A</title><p>one</p><p>two</p>", "content_type": "text/html", "charset": "utf-8"}
        with mock.patch("harness_agent.places.feeds.FeedWatch._default_fetch_article", return_value=got) as fetch:
            article = self.ask(life, "read_article", id=PATH, item_id="a", max_chars=5)
            self.assertEqual({name: article[name] for name in ("ok", "content", "total_chars", "next_offset", "truncated", "link", "page")},
                             {"ok": True, "content": "one\n\n", "total_chars": 8, "next_offset": 5, "truncated": True,
                              "link": "https://news.example/a", "page": f"{BROWSER}/1"})
            rest = self.ask(life, "read_article", id=PATH, item_id="a", offset=5)
            self.assertEqual((rest["content"], rest["next_offset"], fetch.call_count), ("two", None, 1))
            self.now += 1000
            self.assertEqual(self.ask(life, "read_article", id=PATH, item_id="a")["page"], f"{BROWSER}/2")
            fetch.return_value = {"ok": False, "error": "http_error", "detail": "HTTP 404"}
            self.now += 1000
            failed = self.ask(life, "read_article", id=PATH, item_id="a")
        self.assertEqual((failed["ok"], failed["error"], failed["detail"]), (False, "http_error", "HTTP 404"))
        self.assertEqual(self.content(life, f"{BROWSER}/1")["text"], "one\n\ntwo")
        self.assertEqual(self.ask(life, "read_article", id=PATH, item_id="z")["error"], "item_not_found")

    def test_looking_now(self):
        life = self.life()
        self.ask(life, "subscribe", url=NEWS)
        self.web.at[NEWS] = ["b", "a"]
        new = self.ask(life, "poll", id=PATH)
        self.assertEqual((new["count"], new["new_items"][0]["title"]), (1, "Item b"))
        self.quiet(life)
        self.assertEqual((told(life), len(self.content(life, PATH)["items"])), ([], 2))  # whoever asked has it
        self.web.at[NEWS] = ["c", "b", "a"]
        self.assertEqual(self.ask(life, "poll", emit=True)["count"], 1)
        self.assertTrue(until(lambda: [row["data"]["id"] for row in told(life)] == ["c"]))
        self.assertEqual(self.ask(life, "poll")["count"], 0)


class SourceTests(FeedsCase):
    def test_what_is_new_is_noted_and_told_once(self):
        life = self.life()
        self.ask(life, "subscribe", url=NEWS)
        self.quiet(life)
        self.assertEqual(life._loop_wake_clocks(self.now)["feeds"], START + 900)
        given, route = [], life._route
        life._route = lambda chat, event: (given.append((chat, event)) if event["kind"] == "feed.new_item" else None, route(chat, event))[1]
        self.web.at[NEWS] = ["c", "b", "a"]
        self.later(life)
        self.assertEqual([(item["id"], item["time"]) for item in self.content(life, PATH)["items"]], [("a", START), ("b", self.now), ("c", self.now)])
        rows = told(life)
        first = {event["seq"]: (chat, event) for chat, event in reversed(given)}  # one that waits is given again after a turn
        self.assertEqual([first[seq] for seq in sorted(first)], [(MAIN, {
            "seq": row["seq"], "time": row["time"], "kind": "feed.new_item", "scope": "world", "place": None,
            "data": {"feed_id": PATH, "feed_title": "News", "feed_url": NEWS, "source_type": "rss", "scope": "personal", "id": one,
                     "title": f"Item {one}", "link": f"https://news.example/{one}", "summary": f"About {one}", "published": "today",
                     "seen_at": self.now},
            "addressed": False, "own": False, "others": False}) for row, one in zip(rows, "bc", strict=True)])
        self.assertEqual(life._loop_planned_wake, min(self.now + 900, life._loop_planned_wake))
        self.later(life)
        self.assertEqual((len(self.content(life, PATH)["items"]), len(told(life))), (3, 2))
        before = databases(self, life)
        self.web.at[NEWS] = OSError("the line is dead")
        self.later(life)
        self.assertEqual((databases(self, life), len(told(life))), (before, 2))
        self.assertEqual(life.feeds.list()[0]["last_error"], "the line is dead")

    def test_a_page_is_new_each_time_it_is_another(self):
        self.web.at[SITE] = "<title>Site</title><p>one</p>"
        life = self.life()
        path = self.ask(life, "subscribe", url=SITE)["subscribed"]["id"]
        self.web.at[SITE] = "<title>Site</title><p>two</p>"
        self.later(life)
        self.assertEqual([(row["data"]["link"], row["data"]["summary"]) for row in told(life)], [(SITE, "two")])
        self.assertEqual([item["summary"] for item in self.ask(life, "read", id=path)["items"]], ["two"])

    def test_one_that_was_subscribed_to_in_the_world_is_looked_at(self):
        life = self.life()
        self.assertEqual(self.call(life, BROWSER, "subscribe", url=NEWS), PATH)
        self.later(life, 1)
        self.assertEqual((self.content(life, PATH)["type"], told(life)), ("rss", []))
        self.assertEqual(self.ask(life, "subscribe", url=SITE, seed_existing=False)["subscribed"]["last_checked"], None)
        self.web.at[SITE] = ["x"]
        self.later(life, 1)
        self.assertEqual([row["data"]["id"] for row in told(life)], ["x"])

    def test_the_world_is_not_held_meanwhile(self):
        life = self.life()
        self.ask(life, "subscribe", url=NEWS)
        self.quiet(life)
        self.web.at[NEWS] = ["b", "a"]
        self.web.go.clear()
        self.web.waiting.clear()
        self.now += 901
        life.inbox.put(("tick",))
        self.assertTrue(self.web.waiting.wait(20))
        occurred = life.world_event(exchanged("chat", "message", participant=on_host(USER), content={"text": "hi"}), wait=10)
        self.assertTrue(occurred.entered)
        self.assertTrue(life.feeds._looking)
        self.assertEqual(len(self.content(life, PATH)["items"]), 1)
        self.web.go.set()
        self.assertTrue(until(lambda: told(life)))

    def test_nothing_is_lost_while_it_is_paused(self):
        life = self.life()
        self.ask(life, "subscribe", url=NEWS)
        life.pause()
        self.web.at[NEWS] = ["b", "a"]
        self.ask(life, "poll", emit=True)
        self.quiet(life)
        self.assertEqual((told(life), len(self.content(life, PATH)["items"])), ([], 2))
        life.close()
        life = self.life()
        life.resume()
        self.assertTrue(until(lambda: [row["data"]["id"] for row in told(life)] == ["b"]))

    def test_a_url_that_another_agent_chose_is_not_one_of_this_computer(self):
        life = self.life()
        life.feeds._fetcher = fetch = mock.create_autospec(lambda url, *, trusted=True: None, side_effect=ValueError("no"))
        with mock.patch("harness_agent.places.feeds.FeedWatch._default_fetch", fetch):
            for account, trusted in (("bo", [mock.call(NEWS, trusted=False)]), (USER, [mock.call(NEWS)])):
                fetch.reset_mock()
                self.now += 1
                for kind in ("subscribe", "unsubscribe"):
                    self.assertTrue(life.world_event(exchanged("browser", kind, participant=on_host(account), content={"url": NEWS}), wait=20).entered)
                    if kind == "subscribe":
                        self.quiet(life)
                self.assertEqual(fetch.mock_calls, trusted)


class RouteTests(ExchangeCase):
    def setUp(self):
        super().setUp()
        self.web = self.ada.feeds._fetcher = Web()
        self.server.background["agent"].get_commons = lambda: self.commons
        self.commons = mock.Mock()
        self.commons.feeds.list.return_value = self.commons.feeds.read_items.return_value = []

    def ask(self, **body):
        return json.loads(json.dumps(host.api["feeds"](self.server, {"identity": "ada", "scope": "personal", **body})))

    def test_the_person_does_it_by_the_same_programs(self):
        def programs(does):
            last = self.ada._last_execution()
            does("subscribe", url=NEWS)
            creator = self.content(self.ada, PATH)["creator"]
            does("unsubscribe", id=PATH)
            return creator, [(one.path, one.program, [(change.how, change.path) for change in one.changed]) for one in self.records(self.ada, after=last)
                             if one.path not in ("/App", "/Agent") and one.program != "receive"]

        made = []
        by_person = programs(lambda action, **given: made.append(self.ask(action=action, **given)))
        by_agent = programs(lambda op, **given: self.ada.feeds_action(MAIN, {"op": op, "scope": "personal", **given}))
        self.assertEqual((by_person[0], by_agent[0]), (on_host(USER), AGENT))
        self.assertEqual([program for _, program, _ in by_agent[1]], ["subscribe", "unsubscribe"])
        self.assertEqual(by_person[1], by_agent[1])
        self.assertEqual((made[0]["ok"], made[0]["scope"], made[0]["subscribed"]["added_by"]), (True, "personal", "Owner"))
        self.assertEqual(made[1], {"ok": True, "unsubscribed": PATH, "scope": "personal"})
        for body in ({"action": "subscribe", "url": "x"}, {"action": "unsubscribe", "id": PATH}):
            with self.assertRaises(Problem) as refused:
                self.ask(**body)
            self.assertEqual(refused.exception.code, "bad_feed")
        self.assertEqual(list(self.ada.identity.directory.glob("feeds*")), [])

    def test_showing_them_changes_nothing(self):
        self.ask(action="subscribe", url=NEWS)
        self.settled(self.ada)
        still, last = self.disk(self.ada), self.ada._last_execution()
        self.ada.feeds.world_changed()  # read anew
        shown = self.ask()
        self.assertEqual(([row["id"] for row in shown["feeds"]], [item["id"] for item in shown["items"]], shown["counts"]), ([PATH], ["a"], {PATH: 1}))
        self.assertEqual(shown["feeds"][0]["latest"]["title"], "Item a")
        self.assertEqual(self.ask(scope="all")["scope_counts"], {"shared": 0, "personal": 1})
        self.assertEqual((self.disk(self.ada), self.ada._last_execution()), (still, last))


class BroughtOverTests(FeedsCase):
    def old(self):
        """The subscriptions of an identity as earlier versions kept them."""
        def item(id, link):
            return {"id": id, "title": f"Item {id}", "link": link, "summary": "", "published": "", "seen_at": START - 5000}

        rows = [{"id": "f1", "url": NEWS, "title": "News", "source_type": "rss", "added_by": "Ada", "interval_seconds": 1800.0, "created": START - 9000,
                 "last_checked": START - 60, "last_error": None, "seen_ids": ["old", "a", "b"],
                 "items": [item("b", "https://news.example/b"), item("a", "https://news.example/a")]},
                {"id": "f2", "url": SITE, "title": "Mine", "source_type": "html", "added_by": "Owner", "interval_seconds": 900.0, "created": START - 8000,
                 "last_checked": START - 60, "last_error": None, "seen_ids": ["page-1"], "items": [item("page-1", SITE)]}]
        directory = Identity("ada").directory
        (directory / "feeds.json").write_text(json.dumps({"feeds": rows}), encoding="utf-8")
        return directory

    def check(self, life):
        """What the two had is there, and none of it is new."""
        self.assertEqual([(row["url"], row["title"], row["creator"], [item["id"] for item in row["items"]]) for row in life.feeds.rows()],
                         [(NEWS, "News", AGENT, ["b", "a"]), (SITE, "Mine", on_host(USER), ["page-1"])])
        self.assertEqual([row["seen"] for row in life.feeds.rows()], [["old", "a", "b"], ["page-1"]])
        self.assertEqual([(row["interval_seconds"], row["last_checked"]) for row in life.feeds.list()], [(1800.0, START - 60), (900.0, START - 60)])

    def test_once(self):
        directory = self.old()
        text = (directory / "feeds.json").read_text(encoding="utf-8")
        life = self.life()
        self.check(life)
        self.assertEqual(life.feeds.read_items(PATH)[0]["seen_at"], START - 5000)
        self.assertFalse((directory / "feeds.json").exists())
        self.assertEqual((directory / "feeds.json.moved").read_text(encoding="utf-8"), text)
        self.assertEqual(json.loads((directory / "feeds-moved.json").read_text(encoding="utf-8")),
                         {"done": True, "feeds": {"f1": PATH, "f2": f"{BROWSER}/{subscription_name(SITE)}"}})
        life.close()
        (directory / "feeds.json").write_text(text, encoding="utf-8")  # an earlier version was used again
        life = self.life()
        self.check(life)
        self.web.at |= {NEWS: ["c", "b", "a", "old"], SITE: OSError("off")}
        self.later(life, 1800)
        self.assertEqual([row["data"]["id"] for row in told(life)], ["c"])

    def test_cut_short(self):
        self.old()
        real, calls = Life._world_event, []

        def cut(life, value):
            calls.append(value)
            if len(calls) == 2:
                raise KeyboardInterrupt
            return real(life, value)

        with mock.patch.object(Life, "_world_event", cut), self.assertRaises(KeyboardInterrupt):
            self.life()
        self.lives[-1].close()
        self.check(self.life())

    def test_a_file_that_cannot_be_read_stays(self):
        file = self.old() / "feeds.json"
        file.write_text("[{", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as said:
            life = self.life()
        self.assertIn("feeds.json cannot be read", said.getvalue())
        self.assertEqual((life.feeds.rows(), file.read_text(encoding="utf-8")), ([], "[{"))

    def test_from_a_world_that_was_put_aside(self):
        self.old()
        life = self.life()
        life.close()
        (life.identity.directory / "world" / "world.db").write_bytes(b"this is no database" * 100)
        with contextlib.redirect_stdout(io.StringIO()):
            life = self.life()
        self.check(life)
        self.assertEqual(told(life), [])


if __name__ == "__main__":
    unittest.main()
