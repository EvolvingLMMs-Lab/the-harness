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
from test_life_world import LifeWorldCase, until

from harness.sdk import Problem
from harness_agent import host
from harness_agent.app import exchanged
from harness_agent.app.browser import subscription_name
from harness_agent.memory.state import Identity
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
    """The new items of which the Agent was told: the ids, in this order."""
    with life._world_lock:
        came = [one.arguments["events"][0]["value"] for one in life.world.executions(program="tick") if one.arguments["events"][0]["event"] == "external event"]
        return [life.feeds._item_data(one["object"], one["item"])["id"] for one in came if one["kind"] == "new item"]


class FeedsCase(LifeWorldCase):
    def setUp(self):
        super().setUp()
        self.web, self.now = Web(), START
        self.addCleanup(self.web.go.set)

    def life(self, name="ada"):
        life = self.made(Identity(name), clock=lambda: self.now, feed_fetcher=self.web)
        life.start()
        return life

    def subscribe(self, life, url, **given):
        """The person at a frontend does it."""
        event = lambda kind, **more: life.world_event(exchanged("browser", kind, participant=on_host(USER), **more), wait=20)  # noqa: E731
        return life.feeds.subscribe(life.feeds.by_events(event), url, by=on_host(USER), **given)

    def later(self, life, seconds=901):
        """So much later, and the loop has looked at the time and the sources, and has nothing to do."""
        asked = len(self.web.asked)  # before the time is another: the loop can look at any moment after that
        self.now += seconds
        life._rearm_loop()
        self.assertTrue(until(lambda: len(self.web.asked) > asked))
        self.quiet(life)

    def quiet(self, life):
        """It is settled, and nobody looks at a source."""
        def still():
            self.settled(life)
            return not life.feeds._looking

        self.assertTrue(until(still, 60))


class SubscribingTests(FeedsCase):
    def test_a_subscription_is_made_in_the_world(self):
        life = self.life()
        made = self.subscribe(life, NEWS)
        self.assertEqual(made["subscribed"] | {"last_checked": 0}, {
            "id": PATH, "url": NEWS, "title": "News", "source_type": "rss", "added_by": "Owner", "scope": "personal",
            "interval_seconds": 900.0, "last_checked": 0, "last_error": None, "item_count": 1})
        own = self.content(life, PATH)
        self.assertEqual((own["creator"], own["url"], [item["id"] for item in own["items"]]), (on_host(USER), NEWS, ["a"]))
        again = self.subscribe(life, NEWS, title="mine", interval_seconds=60)
        self.assertEqual((again["already"], again["subscribed"]["title"], again["subscribed"]["interval_seconds"]), (True, "mine", 60))
        item, = life.feeds.read_items(PATH)
        self.assertEqual(item, {"id": "a", "title": "Item a", "link": "https://news.example/a", "summary": "About a", "published": "today",
                                "seen_at": START, "feed_id": PATH, "feed_title": "mine", "source_type": "rss", "scope": "personal"})
        self.quiet(life)
        self.assertEqual((told(life), self.web.asked), ([], [NEWS]))
        self.assertEqual(list(life.identity.directory.glob("feeds*")), [])

    def test_what_is_looked_at_before_it_enters(self):
        self.web.at |= {SITE: f"<html><head><title>Site</title><link rel='alternate' type='application/rss+xml' href='{NEWS}'></head></html>",
                        "https://gone.example/": OSError("the line is dead"), "https://page.example/": "<title>Page</title><p>one</p>"}
        life = self.life()
        for wrong in ("", "ftp://x.example/", "x.example"):
            with self.assertRaisesRegex(ValueError, "http"):
                self.subscribe(life, wrong)
        found = self.subscribe(life, SITE)
        self.assertEqual((found["discovered_from"], found["subscribed"]["id"], found["subscribed"]["discovered_from"]), (SITE, PATH, SITE))
        gone = self.subscribe(life, "https://gone.example/")["subscribed"]
        self.assertEqual((gone["last_error"], gone["title"], gone["source_type"]), ("the line is dead", "gone.example", None))
        self.assertIn("warning", self.subscribe(life, "https://page.example/"))
        self.assertEqual(len(self.names(life, BROWSER)), 3)

    def test_looking_now(self):
        life = self.life()
        self.subscribe(life, NEWS)
        self.web.at[NEWS] = ["b", "a"]
        self.assertEqual([one["title"] for one in life.feeds.look_now(PATH)], ["Item b"])
        self.assertEqual((told(life), len(self.content(life, PATH)["items"])), (["b"], 2))
        self.assertEqual(life.feeds.look_now(), [])

    def test_a_stopped_world_looks_later(self):
        life = self.life()
        self.subscribe(life, NEWS)
        life.pause()
        self.web.at[NEWS] = ["b", "a"]
        self.assertEqual(life.feeds.look_now(PATH), [])
        self.assertEqual((life.entering(), self.now - START), ([], 0))
        life.resume()
        self.later(life)
        self.assertEqual(told(life), ["b"])

    def test_what_the_commons_shares_comes_by_the_same_way(self):
        life = self.life()
        item = {"feed_url": NEWS, "feed_title": "News", "id": "x", "title": "Item x", "link": "https://news.example/x", "summary": "", "published": ""}
        life._on_shared_feed_items([item])
        self.assertTrue(until(lambda: self.names(life, BROWSER) and told(life) == ["x"]))
        self.assertEqual(self.content(life, PATH)["creator"], {"platform": "commons", "account": "subscriptions"})
        life._on_shared_feed_items([item])
        self.later_not(life)
        self.assertEqual((told(life), life.feeds.list(), self.web.asked), (["x"], [], []))  # the Commons looks at it, and lists it
        life.pause()
        life._on_shared_feed_items([item | {"id": "y", "link": "https://news.example/y"}])
        self.assertTrue(until(lambda: life.entering()))
        life.resume()
        self.assertEqual(told(life), ["x", "y"])
        life.feeds.shared_are(set())
        self.assertEqual(self.names(life, BROWSER), [])

    def later_not(self, life):
        self.now += 5000
        life._rearm_loop()
        self.quiet(life)


class SourceTests(FeedsCase):
    def test_what_is_new_is_noted_and_told_once(self):
        life = self.life()
        self.subscribe(life, NEWS)
        self.quiet(life)
        self.assertEqual(life.feeds.next_due(), [START + 900])
        self.web.at[NEWS] = ["c", "b", "a"]
        self.later(life)
        self.assertEqual([(item["id"], item["time"]) for item in self.content(life, PATH)["items"]], [("a", START), ("b", self.now), ("c", self.now)])
        self.assertEqual(told(life), ["b", "c"])
        self.later(life)
        self.assertEqual((len(self.content(life, PATH)["items"]), len(told(life))), (3, 2))
        before = self.content(life, PATH)
        self.web.at[NEWS] = OSError("the line is dead")
        self.later(life)
        self.assertEqual((self.content(life, PATH), len(told(life))), (before, 2))
        self.assertEqual(life.feeds.list()[0]["last_error"], "the line is dead")

    def test_a_page_is_new_each_time_it_is_another(self):
        self.web.at[SITE] = "<title>Site</title><p>one</p>"
        life = self.life()
        path = self.subscribe(life, SITE)["subscribed"]["id"]
        self.web.at[SITE] = "<title>Site</title><p>two</p>"
        self.later(life)
        self.assertEqual(len(told(life)), 1)
        self.assertEqual([(item["link"], item["summary"]) for item in life.feeds.read_items(path)], [(SITE, "two")])

    def test_one_that_was_subscribed_to_in_the_world_is_looked_at(self):
        self.web.at[SITE] = ["x"]
        life = self.life()
        self.assertEqual(self.call(life, BROWSER, "subscribe", url=NEWS), PATH)
        life._rearm_loop()  # as after each call in a wake
        self.assertTrue(until(lambda: life.feeds.list()[0]["last_checked"]))
        self.assertEqual((self.content(life, PATH)["type"], told(life)), ("rss", []))
        self.assertEqual(self.subscribe(life, SITE, seed_existing=False)["subscribed"]["last_checked"], None)
        self.assertTrue(until(lambda: told(life)))  # the loop looks at it by itself
        self.assertEqual(told(life), ["x"])

    def test_another_interval_holds_at_once(self):
        life = self.life()
        self.subscribe(life, NEWS)
        self.quiet(life)
        self.subscribe(life, NEWS, interval_seconds=60)
        self.assertTrue(until(lambda: life.feeds.next_due() == [START + 60]), life.feeds.next_due())

    def test_the_world_is_not_held_meanwhile(self):
        life = self.life()
        self.subscribe(life, NEWS)
        self.quiet(life)
        self.web.at[NEWS] = ["b", "a"]
        self.web.go.clear()
        self.web.waiting.clear()
        self.now += 901
        life._rearm_loop()
        self.assertTrue(self.web.waiting.wait(20))
        occurred = life.world_event(exchanged("chat", "message", participant=on_host(USER), content={"text": "hi"}), wait=10)
        self.assertTrue(occurred.entered)
        self.assertTrue(life.feeds._looking)
        self.assertEqual(len(self.content(life, PATH)["items"]), 1)
        self.web.go.set()
        self.assertTrue(until(lambda: told(life)))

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
            self.settled(self.ada)
            last = self.ada._last_execution()
            does("subscribe", url=NEWS)
            creator = self.content(self.ada, PATH)["creator"]
            does("unsubscribe", id=PATH)
            return creator, [(one.path, one.program, [(change.how, change.path) for change in one.changed]) for one in self.records(self.ada, after=last)
                             if one.path == BROWSER and one.program not in ("receive", "read")]  # a wake has what it holds read

        made = []
        by_person = programs(lambda action, **given: made.append(self.ask(action=action, **given)))
        by_agent = programs(lambda program, **_: self.call(self.ada, BROWSER, program, url=NEWS))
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

    def test_looking_now_at_a_feed_that_is_not_there_is_refused(self):
        from harness_agent.places.feeds import FeedWatch

        # Those of the identity.
        self.ask(action="subscribe", url=NEWS)
        self.web.at[NEWS] = ["b", "a"]
        looked = self.ask(action="poll", id=PATH)
        self.assertEqual((looked["ok"], looked["count"], [item["id"] for item in looked["new_items"]]), (True, 1, ["b"]))
        self.assertEqual(self.ask(action="poll")["count"], 0)  # none named: all of them, and nothing new is no error
        # Those that the Commons shares, which a frontend asks for when it names no scope.
        self.commons.feeds = shared = FeedWatch(self.root / "shared-feeds", fetcher=self.web, scope="shared")
        one = shared.subscribe(NEWS)["subscribed"]["id"]
        self.web.at[NEWS] = ["c", "b", "a"]
        self.assertEqual(self.ask(scope="shared", action="poll", id=one, emit=False)["count"], 1)
        self.assertEqual(self.ask(scope="shared", action="poll", emit=False)["count"], 0)
        asked = len(self.web.asked)
        for scope in ("personal", "shared"):
            with self.assertRaises(Problem) as refused:
                self.ask(scope=scope, action="poll", id="f0000000000")
            self.assertEqual(refused.exception.code, "bad_feed")
            self.assertIn("no feed 'f0000000000'", str(refused.exception))
        shared.unsubscribe(one)
        with self.assertRaises(Problem):  # one that was there until just now
            self.ask(scope="shared", action="poll", id=one)
        self.assertEqual(len(self.web.asked), asked)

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
        with life._world_lock:
            events = [one.arguments["kind"] for one in life.world.executions(object=life.world.resolve(BROWSER), program="receive")]
        self.assertEqual(events, ["kept", "source", "subscribe", "source"])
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
        self.assertEqual(told(life), ["c"])

    def test_cut_short(self):
        self.old()
        real, calls = Life._world_event, []

        def cut(life, value, **more):
            calls.append(value)
            if len(calls) == 2:
                raise KeyboardInterrupt
            return real(life, value, **more)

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
        (life.identity.world_storage / "world.db").write_bytes(b"this is no database" * 100)
        with contextlib.redirect_stdout(io.StringIO()):
            life = self.life()
        self.check(life)
        self.assertEqual(told(life), [])


if __name__ == "__main__":
    unittest.main()
