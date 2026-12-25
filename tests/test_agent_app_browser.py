"""The browser of the App (harness_agent.app.browser): pages that are fetched once and kept, searches, subscriptions and the
items that come for them, what may be called by whom, and reading a few of many pages."""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.app import STORAGE, ObjectStore, exchanged, natives
from harness_agent.app import browser as module
from harness_agent.app.browser import NEW_ITEM, READ_AT_MOST, _page, natives_with, subscription_name
from harness_agent.world import CLOCK_EVENT, EXTERNAL_EVENT, WorldError
from test_agent_app import AppCase
from test_world_objects import execute
from test_world_programs import CALL, source

SITE, FEED = "https://example.com/a", "https://example.com/feed?x=1%2F2"
TEXT = "".join(f"{number:04}" for number in range(3000))
RESULTS = [{"title": f"r{number}", "url": f"https://example.com/{number}", "text": "..."} for number in range(3)]


class BrowserCase(AppCase):
    def setUp(self):
        self.asked = []
        self.outside = natives_with(self.fetch, self.search)
        super().setUp()
        self.agent = self.add("caller", {"programs": {"call": CALL}})  # what the Agent will be able to do, by an object of the test

    def open(self, send=None):
        if self.w is not None:
            self.w.close()
            self.store.close()
        self.store = ObjectStore(self.base / "world" / "app.db", natives() | self.outside)
        self.addCleanup(self.store.close)
        self.w = self.world(attached={STORAGE: self.store}, send=lambda number, value: self.sent.append(value))

    def fetch(self, url):
        self.asked.append(url)
        if "gone" in url:
            raise OSError("404 Not Found")
        return "A title", TEXT

    def search(self, query):
        self.asked.append(query)
        if query == "nothing works":
            raise TimeoutError
        return RESULTS

    def begin(self, time=100):
        self.w.begin()
        self.w.event_occurred(CLOCK_EVENT, time)

    def ask(self, program, path="/App/browser", **given):
        return execute(self.w, self.agent, "call", {"path": path, "program": program, "with": given})

    def comes(self, path, url, title="t"):
        self.external("browser", NEW_ITEM, object=path, content={"title": title, "url": url})

    def fails(self, program, path="/App/browser", because="", **given):
        still = self.disk()
        with self.assertRaisesRegex(WorldError, because):
            self.ask(program, path, **given)
        self.assertEqual(self.disk(), still)


class PageTests(BrowserCase):
    def test_the_app_has_a_browser_with_five_programs_for_every_object(self):
        self.assertIn("browser", self.names("/App"))
        self.assertEqual(self.names("/App/browser"), [])
        content = self.content("/App/browser")
        self.assertEqual([name for name, who in content["permissions"].items() if who == {"*": True}],
                         ["open", "search", "read", "subscribe", "unsubscribe"])
        self.assertEqual(self.w.programs(self.w.resolve("/App/browser")),
                         ["open", "search", "read", "subscribe", "unsubscribe", "receive"])

    def test_a_page_is_fetched_once_and_kept(self):
        self.begin()
        opened = self.ask("open", url=SITE)
        about = {"url": SITE, "title": "A title", "state": "fetched", "time": 100}
        self.assertEqual(opened, about | {"page": "/App/browser/1", "text": TEXT[:2000], "length": 12000, "next": 2000})
        kept = self.content("/App/browser/1")
        self.assertEqual({name: kept[name] for name in (*about, "text")}, about | {"text": TEXT})
        self.w.event_occurred(CLOCK_EVENT, 200)

        read = lambda **given: self.ask("read", page=opened["page"], **given)
        self.assertEqual(read(), about | {"text": TEXT[:10000], "length": 12000, "next": 10000})
        self.assertEqual(read(start=10000), about | {"text": TEXT[10000:], "length": 12000, "next": None})
        self.assertEqual((read(start=7, limit=5)["text"], read(start=7, limit=5)["next"]), (TEXT[7:12], 12))
        self.assertEqual((read(start=11995, limit=5)["next"], read(start=20000)["text"]), (None, ""))
        self.assertEqual(self.ask("read", "/App/browser/1", start=7, limit=5), read(start=7, limit=5))
        self.assertEqual(self.asked, [SITE])
        for wrong in ({"start": -1}, {"limit": 0}, {"limit": READ_AT_MOST + 1}, {"limit": True}, {"start": "1"}, {"from": 1}):
            with self.subTest(wrong):
                self.fails("read", page=opened["page"], **wrong)
        self.assertEqual(self.ask("open", url=SITE)["page"], "/App/browser/2")  # as it is now, next to what it was

    def test_a_page_that_cannot_be_fetched_is_there_with_the_reason(self):
        self.begin()
        opened = self.ask("open", url="https://example.com/gone")
        self.assertEqual(opened, {"page": "/App/browser/1", "url": "https://example.com/gone", "title": None, "state": "failed",
                                  "reason": "404 Not Found", "time": 100, "text": "", "length": 0, "next": None})
        self.assertEqual(self.content("/App/browser/1")["reason"], "404 Not Found")
        self.assertEqual(self.ask("search", query="nothing works")["reason"], "TimeoutError")
        self.assertEqual([page["state"] for page in self.ask("read")["pages"]], ["failed", "failed"])

    def test_a_search_is_a_page_with_the_results(self):
        self.begin()
        about = {"query": "cats", "state": "fetched", "time": 100}
        self.assertEqual(self.ask("search", query="cats"),
                         about | {"page": "/App/browser/1", "results": RESULTS, "length": 3, "next": None})
        self.assertEqual(self.content("/App/browser/1")["results"], RESULTS)
        self.assertEqual(self.ask("read", page="/App/browser/1", start=1, limit=1),
                         about | {"results": RESULTS[1:2], "length": 3, "next": 2})
        self.assertEqual(self.asked, ["cats"])

    def test_without_a_way_to_fetch_nothing_is_opened(self):
        self.outside = {}
        self.open()
        self.begin()
        self.fails("open", because="nothing to fetch pages with", url=SITE)
        self.fails("search", because="nothing to search with", query="cats")
        self.assertEqual((self.names("/App/browser"), self.asked), ([], []))

    def test_what_is_not_right_is_not_opened(self):
        self.begin()
        self.ask("open", url=SITE)
        for program, given in (("open", {}), ("open", {"url": ""}), ("open", {"url": 7}), ("search", {"query": None}),
                               ("read", {"page": "/App/browser/2"}), ("read", {"page": "/App/browser"}), ("read", {"page": "/caller"}),
                               ("read", {"page": None}), ("read", {"limit": 0}), ("read", {"limit": 101}), ("read", {"before": "3"})):
            with self.subTest(f"{program} {given}"):
                self.fails(program, **given)
        self.assertEqual(self.asked, [SITE])

    def test_the_last_of_thousands_of_pages_are_read_without_the_others(self):
        self.begin()
        browser = self.w.resolve("/App/browser")
        with mock.patch("os.fsync"), self.w._changing():
            self.store.change(browser.key, self.w.content(browser) | {"pages": 5000})
            for number in range(1, 5001):
                self.store.create(browser.key, str(number), _page(
                    {"url": SITE, "title": str(number), "text": "x", "state": "fetched", "time": number}))
        read, content, before = [], self.store.content, self.last()

        def titles(**given):
            found = self.ask("read", **given)
            return [page["title"] for page in found["pages"]], found["before"]

        with mock.patch.object(self.store, "content", lambda key: read.append(key) or content(key)), \
                mock.patch.object(self.store, "components", side_effect=AssertionError("read every page")):
            self.assertEqual(titles(limit=3), (["4998", "4999", "5000"], 4998))
            self.assertEqual(titles(limit=2, before=4998), (["4996", "4997"], 4996))
            self.assertEqual(titles(limit=5, before=3), (["1", "2"], None))
            self.assertEqual((titles(before=1), titles(before=-9)), (([], None), ([], None)))
            self.assertEqual(self.ask("open", url=SITE)["page"], "/App/browser/5001")
            self.assertEqual(len(titles()[0]), 20)
        self.assertLess(len(set(read)), 40)
        self.assertLess(self.last() - before, 60)
        self.assertNotIn("text", self.ask("read", limit=1)["pages"][0])


class SubscriptionTests(BrowserCase):
    def test_a_subscription_comes_and_goes(self):
        self.begin()
        path = self.ask("subscribe", url=FEED)
        self.assertEqual(path, "/App/browser/https:%2F%2Fexample.com%2Ffeed?x=1%252F2")
        self.assertEqual({name: self.content(path)[name] for name in ("url", "items")}, {"url": FEED, "items": []})
        self.assertEqual(self.ask("subscribe", url=FEED), path)
        other = self.ask("subscribe", url=SITE)
        self.ask("open", url=SITE)
        self.assertEqual(self.names("/App/browser"), [path.rpartition("/")[2], other.rpartition("/")[2], "1"])
        found = self.ask("read")
        self.assertEqual(found["subscriptions"], [{"subscription": path, "url": FEED}, {"subscription": other, "url": SITE}])
        self.assertEqual([page["page"] for page in found["pages"]], ["/App/browser/1"])

        self.ask("unsubscribe", url=FEED)
        self.assertEqual(self.names("/App/browser"), [other.rpartition("/")[2], "1"])
        self.assertEqual(self.ask("read")["subscriptions"], [{"subscription": other, "url": SITE}])
        self.fails("unsubscribe", url=FEED)
        for wrong in ("1", "", None, "example.com", "https:"):  # a number is the name of a page
            with self.subTest(wrong):
                self.fails("subscribe", because="a URL", url=wrong)
                self.fails("unsubscribe", because="a URL", url=wrong)
        self.assertEqual(len({subscription_name(url) for url in ("a:/b", "a:%2Fb", "a:%252Fb")}), 3)

    def test_a_new_item_is_noted_once_by_the_subscription(self):
        self.begin()
        path = self.ask("subscribe", url=FEED)
        before = self.last()
        self.comes(path, "https://example.com/1", "one")
        self.assertEqual(self.steps(before), [("/App", "receive"), ("/App/browser", "receive"), (path, "receive")])
        first = {"title": "one", "url": "https://example.com/1", "time": 100}
        self.assertEqual(self.content(path)["items"], [first])
        self.w.event_occurred(CLOCK_EVENT, 200)
        self.comes(path, "https://example.com/1", "one")
        self.assertEqual(self.content(path)["items"], [first])
        self.comes(path, "https://example.com/2", "two")
        second = {"title": "two", "url": "https://example.com/2", "time": 200}
        self.assertEqual(self.ask("read", path), {"url": FEED, "items": [{"number": 1} | first, {"number": 2} | second], "before": None})
        self.assertEqual(self.ask("read", page=path, limit=1), {"url": FEED, "items": [{"number": 2} | second], "before": 2})
        self.assertEqual((self.asked, self.sent), ([], []))

    def test_what_the_browser_does_not_know_is_refused(self):
        self.begin()
        path = self.ask("subscribe", url=FEED)
        gone = self.ask("subscribe", url=SITE)
        self.ask("unsubscribe", url=SITE)
        self.ask("open", url=SITE)
        item = {"title": "t", "url": SITE}
        for value in (exchanged("browser", NEW_ITEM, object=gone, content=item), exchanged("browser", NEW_ITEM, content=item),
                      exchanged("browser", NEW_ITEM, object="/App/browser/1", content=item),
                      exchanged("browser", NEW_ITEM, object="/App/browser", content=item),
                      exchanged("browser", NEW_ITEM, object="/caller", content=item), exchanged("browser", NEW_ITEM, object=path),
                      exchanged("browser", NEW_ITEM, object=path, content={"title": "t"}),
                      exchanged("browser", NEW_ITEM, object=path, content=item | {"url": 7}),
                      exchanged("browser", "poke", object=path, content=item), {"component": "browser"}):
            with self.subTest(value):
                self.refused(value)

    def test_the_world_is_opened_again(self):
        self.begin()
        self.ask("open", url=SITE)
        self.ask("search", query="cats")
        path = self.ask("subscribe", url=FEED)
        self.comes(path, "https://example.com/1")
        there = {name: self.content(f"/App/browser/{name}") for name in self.names("/App/browser")}
        self.open()
        self.w.begin()
        self.assertEqual({name: self.content(f"/App/browser/{name}") for name in self.names("/App/browser")}, there)
        self.assertEqual(self.ask("read", page="/App/browser/1", limit=4)["text"], "0000")
        self.assertEqual(self.ask("open", url=SITE)["page"], "/App/browser/3")
        self.comes(path, "https://example.com/1")
        self.assertEqual(len(self.content(path)["items"]), 1)


class PermissionTests(BrowserCase):
    def test_only_the_programs_of_the_browser_change_it(self):
        paths = ["/App/browser", "/App/browser/1", f"/App/browser/{subscription_name(FEED)}"]
        attempts = [text.replace("PATH", repr(path)) for path in paths for text in (
            "me.call(PATH, 'change', {'content': {}})", "me.call(PATH, 'create', {'name': 'x'})", "me.call(PATH, 'remove')",
            "me.change(PATH, {})", "me.content(PATH)['text'] = 'x'", "me.remove(PATH)", "me.create(PATH + '/9', {})",
            "me._world._change(PATH, {})")]
        other = self.add("other", {"programs": {f"p{n}": source(text) for n, text in enumerate(attempts)}})
        self.begin()
        self.ask("open", url=SITE)
        self.ask("subscribe", url=FEED)
        item = {"title": "forged", "url": SITE}
        value = exchanged("browser", NEW_ITEM, object=paths[2], content=item)
        self.fails("receive", because="does not let", **value)
        self.fails("receive", paths[2], because="does not let", **item)
        self.fails("receive", "/App", because="does not let", event=EXTERNAL_EVENT, value=value)
        for number, text in enumerate(attempts):
            still = self.disk()
            with self.subTest(text), self.assertRaises(WorldError):
                execute(self.w, other, f"p{number}")
            self.assertEqual(self.disk(), still)

    def test_the_source_has_no_way_to_the_web(self):
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        found = {name for node in ast.walk(tree) for name in (
            [alias.name for alias in node.names] if isinstance(node, ast.Import) else
            [node.module] if isinstance(node, ast.ImportFrom) else [])}
        self.assertEqual(found, {"__future__", "re", "collections.abc", "functools", "typing",
                                 "harness_agent.app.component", "harness_agent.world.backends"})


if __name__ == "__main__":
    unittest.main()
