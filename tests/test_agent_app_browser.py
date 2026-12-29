"""The browser of the App (harness_agent.app.browser): pages that are asked for and written down by themselves once they come in,
searches, subscriptions and the items that come for them, what may be called by whom, and reading a few of many pages."""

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

from harness_agent.app import SENT, exchanged
from harness_agent.app import browser as module
from harness_agent.app.browser import (BROWSER, ITEMS, KEPT, NEW_ITEM, NOT_OPENED, OPEN, OPENED, READ_AT_MOST, SEARCH, SOURCE, SUBSCRIBE, UNSUBSCRIBE, _page,
                                       subscription_name)
from harness_agent.world import CLOCK_EVENT, EXTERNAL_EVENT, WorldError
from test_agent_app import ALONE, AppCase
from test_world_objects import execute
from test_world_programs import CALL, source

SITE, FEED = "https://example.com/a", "https://example.com/feed?x=1%2F2"
TEXT = "".join(f"{number:04}" for number in range(3000))
RESULTS = [{"title": f"r{number}", "url": f"https://example.com/{number}", "text": "..."} for number in range(3)]


class BrowserCase(AppCase):
    COMPONENTS = ALONE

    def setUp(self):
        super().setUp()
        self.agent = self.add("caller", {"programs": {"call": CALL}})  # what the Agent will be able to do, by an object of the test

    def begin(self, time=100):
        self.w.begin()
        self.w.event_occurred(CLOCK_EVENT, time)

    def ask(self, program, path="/App/browser", **given):
        return execute(self.w, self.agent, "call", {"path": path, "program": program, "with": given})

    def got(self, path, kind=OPENED, **content):
        """What was asked for a page comes in."""
        self.external("browser", kind, object=path, content=content)

    def opened(self, url=SITE, title="A title", text=TEXT):
        path = self.ask("open", url=url)
        self.got(path, title=title, text=text)
        return path

    def result(self, before):
        """What the program of the browser that takes external events gave."""
        return next(record.result for record in self.w.executions(before) if (record.path, record.program) == ("/App/browser", "receive"))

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
                         ["open", "search", "read", "subscribe", "unsubscribe", "receive", "permit"])

    def test_a_page_is_asked_for_and_nothing_waits_for_it(self):
        self.begin()
        path = self.ask("open", url=SITE)
        self.assertEqual(path, "/App/browser/1")
        self.assertEqual(self.sent, [exchanged("browser", OPEN, content={"url": SITE}, object=path)])
        self.assertEqual(self.ask("read", page=path), {"url": SITE, "title": None, "state": "opening", "time": 100, "text": "", "length": 0, "next": None})
        self.assertEqual(self.ask("read")["pages"], [{"page": path, "url": SITE, "title": None, "state": "opening", "time": 100}])
        message = self.ask("send", "/App/chat", participant={"platform": "mail", "account": "ada"}, content={"text": "look at this"})
        self.assertEqual((self.content(message)["state"], self.content(path)["state"]), ("sending", "opening"))

        self.w.event_occurred(CLOCK_EVENT, 105)
        before = self.last()
        self.got(path, title="A title", text=TEXT)
        self.assertEqual(self.steps(before), [("/App", "receive"), ("/App/browser", "receive"), (path, "settle")])
        self.assertEqual([[(change.how, change.path) for change in record.changed] for record in self.w.executions(before)][:3],
                         [[], [], [("changed", path)]])
        self.assertEqual(self.result(before), {"kind": OPENED, "object": path})
        kept = self.content(path)
        self.assertEqual([kept[name] for name in ("url", "title", "text", "state", "time")], [SITE, "A title", TEXT, "opened", 105])

    def test_a_page_is_kept_and_read_by_part(self):
        self.begin()
        path = self.opened()
        self.w.event_occurred(CLOCK_EVENT, 200)
        about = {"url": SITE, "title": "A title", "state": "opened", "time": 100}
        read = lambda **given: self.ask("read", page=path, **given)
        self.assertEqual(read(), about | {"text": TEXT[:10000], "length": 12000, "next": 10000})
        self.assertEqual(read(start=10000), about | {"text": TEXT[10000:], "length": 12000, "next": None})
        self.assertEqual((read(start=7, limit=5)["text"], read(start=7, limit=5)["next"]), (TEXT[7:12], 12))
        self.assertEqual((read(start=11995, limit=5)["next"], read(start=20000)["text"]), (None, ""))
        self.assertEqual(self.ask("read", path, start=7, limit=5), read(start=7, limit=5))
        self.assertEqual(len(self.sent), 1)
        for wrong in ({"start": -1}, {"limit": 0}, {"limit": READ_AT_MOST + 1}, {"limit": True}, {"start": "1"}, {"from": 1}):
            with self.subTest(wrong):
                self.fails("read", page=path, **wrong)
        self.assertEqual(self.ask("open", url=SITE), "/App/browser/2")  # as it is now, next to what it was

    def test_a_page_that_was_not_got_is_there_with_the_reason(self):
        self.begin()
        path, search = self.ask("open", url="https://example.com/gone"), self.ask("search", query="cats")
        before = self.last()
        self.got(path, NOT_OPENED, reason="404 Not Found")
        self.assertEqual(self.result(before), {"kind": NOT_OPENED, "object": path})
        self.assertEqual(self.ask("read", page=path), {"url": "https://example.com/gone", "title": None, "state": "not opened",
                                                       "reason": "404 Not Found", "time": 100, "text": "", "length": 0, "next": None})
        self.got(search, NOT_OPENED, reason="offline")
        self.assertEqual([(page["state"], page["reason"]) for page in self.ask("read")["pages"]],
                         [("not opened", "404 Not Found"), ("not opened", "offline")])

    def test_a_search_is_a_page_with_the_results(self):
        self.begin()
        path = self.ask("search", query="cats")
        self.assertEqual((path, self.sent), ("/App/browser/1", [exchanged("browser", SEARCH, content={"query": "cats"}, object=path)]))
        self.assertEqual(self.ask("read", page=path), {"query": "cats", "state": "searching", "time": 100, "results": [], "length": 0, "next": None})
        self.ask("subscribe", url=FEED)  # meanwhile
        before = self.last()
        self.got(path, results=RESULTS)
        self.assertEqual((self.steps(before)[-1], self.result(before)), ((path, "settle"), {"kind": OPENED, "object": path}))
        self.assertEqual((self.content(path)["results"], self.content(path)["state"]), (RESULTS, "opened"))
        self.assertEqual(self.ask("read", page=path, start=1, limit=1),
                         {"query": "cats", "state": "opened", "time": 100, "results": RESULTS[1:2], "length": 3, "next": 2})

    def test_pages_come_in_in_any_order(self):
        self.begin()
        first, second = self.ask("open", url=SITE), self.ask("open", url=FEED)
        self.got(second, title=None, text="two")
        self.assertEqual([self.content(path)["state"] for path in (first, second)], ["opening", "opened"])
        self.got(first, title="one", text="")
        self.assertEqual([self.content(path)["text"] for path in (first, second)], ["", "two"])

    def test_what_a_page_did_not_ask_for_is_refused(self):
        self.begin()
        done, page, search = self.opened(), self.ask("open", url=SITE), self.ask("search", query="cats")
        subscription = self.ask("subscribe", url=FEED)
        good, bad = {"title": "t", "text": "x"}, {"reason": "why"}
        for kind, path, content in (
                (OPENED, done, good), (NOT_OPENED, done, bad), (OPENED, search, good), (OPENED, page, {"results": RESULTS}), (OPENED, page, None),
                (OPENED, page, good | {"title": 1}), (OPENED, page, good | {"text": None}), (NOT_OPENED, page, None), (NOT_OPENED, page, {"reason": ""}),
                (OPENED, search, {"results": [{"title": "t"}]}), (OPENED, search, {"results": ["t"]}), (OPENED, "/App/browser/9", good),
                (OPENED, None, good), (OPENED, "/App/browser", good), (OPENED, subscription, good), (OPENED, "/caller", good), (SENT, page, None)):
            with self.subTest(f"{kind} {path} {content}"):
                self.refused(exchanged("browser", kind, object=path, content=content))

    def test_what_is_not_right_is_not_opened(self):
        self.begin()
        self.opened()
        for program, given in (("open", {}), ("open", {"url": ""}), ("open", {"url": 7}), ("search", {"query": None}),
                               ("read", {"page": "/App/browser/2"}), ("read", {"page": "/App/browser"}), ("read", {"page": "/caller"}),
                               ("read", {"page": None}), ("read", {"limit": 0}), ("read", {"limit": 101}), ("read", {"before": "3"})):
            with self.subTest(f"{program} {given}"):
                self.fails(program, **given)
        self.assertEqual(len(self.sent), 1)

    def test_the_last_of_thousands_of_pages_are_read_without_the_others(self):
        self.begin()
        browser = self.w.resolve("/App/browser")
        with mock.patch("os.fsync"), self.w._changing():
            self.store.change(browser.key, self.w.content(browser) | {"pages": 5000})
            for number in range(1, 5001):
                self.store.create(browser.key, str(number), _page(
                    {"url": SITE, "title": str(number), "text": "x", "state": "opened", "time": number}, browser.id))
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
            self.assertEqual(self.opened(), "/App/browser/5001")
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
        self.assertEqual(self.result(before), {"kind": NEW_ITEM, "object": path, "item": 1, "read": {"before": 2, "limit": 1}})
        first = {"title": "one", "url": "https://example.com/1", "time": 100}
        self.assertEqual(self.content(path)["items"], [first])
        self.w.event_occurred(CLOCK_EVENT, 200)
        before = self.last()
        self.comes(path, "https://example.com/1", "one")
        self.assertEqual((self.content(path)["items"], self.result(before)), ([first], None))
        self.comes(path, "https://example.com/2", "two")
        second = {"title": "two", "url": "https://example.com/2", "time": 200}
        self.assertEqual(self.ask("read", path), {"url": FEED, "title": None, "type": None, "by": {"object": "/caller"}, "items": [{"number": 1} | first, {"number": 2} | second], "before": None})
        self.assertEqual(self.ask("read", page=path, limit=1)["items"], [{"number": 2} | second])
        self.assertEqual(self.ask("read", page=path, limit=1)["before"], 2)
        self.assertEqual(self.sent, [])

    def test_a_participant_subscribes_by_the_same_program(self):
        self.begin()
        ada = {"platform": "mail", "account": "ada"}
        path, before = f"/App/browser/{subscription_name(FEED)}", self.last()
        self.external("browser", SUBSCRIBE, participant=ada, content={"url": FEED, "title": "news", "participant": {"object": "/Agent"}}, id="1")
        self.assertEqual((self.result(before), self.content(path)["by"]), ({"kind": SUBSCRIBE, "object": path, "participant": ada}, ada))
        self.assertIn(("/App/browser", "subscribe"), self.steps(before))
        self.assertEqual(self.ask("subscribe", url=FEED, title="other"), path)
        self.assertEqual((self.content(path)["title"], self.content(path)["by"]), ("other", ada))
        self.fails("subscribe", url=SITE, participant=ada)
        before = self.last()
        self.external("browser", UNSUBSCRIBE, participant=ada, content={"url": FEED})
        self.assertEqual((self.result(before), self.names("/App/browser")), ({"kind": UNSUBSCRIBE, "object": path, "participant": ada}, []))
        self.external("browser", SUBSCRIBE, participant=ada, content={"url": FEED}, id="1")  # the same event again
        self.assertEqual(self.names("/App/browser"), [])
        self.refused(exchanged("browser", UNSUBSCRIBE, participant=ada, content={"url": FEED}))
        self.refused(exchanged("browser", SUBSCRIBE, content={"url": FEED}))

    def test_what_a_source_had_and_items_with_an_id(self):
        self.begin()
        path = self.ask("subscribe", url=SITE)
        item = lambda id, **more: {"id": id, "title": f"t{id}", "url": SITE} | more
        self.external("browser", SOURCE, object=path, content={"title": "Site", "type": "html", "items": [item("a", time=7), item("b", time=9999)], "seen": ["z", "a"]})
        self.assertEqual([(one["id"], one["time"]) for one in self.ask("read", path)["items"]], [("a", 7), ("b", 100)])
        for id, number in (("a", None), ("z", None), ("c", 3)):  # all are at one URL
            before = self.last()
            self.external("browser", NEW_ITEM, object=path, content=item(id, summary="s"))
            self.assertEqual((self.result(before) or {}).get("item"), number)
        self.assertEqual([self.ask("read", path)[name] for name in ("title", "type")], ["Site", "html"])
        many = [item(str(number)) for number in range(ITEMS)]
        self.external("browser", SOURCE, object=path, content={"title": "Other", "type": "rss", "items": many})
        own = self.content(path)
        self.assertEqual((len(own["items"]), own["gone"], len(own["seen"]), own["title"], own["type"]), (ITEMS, 3, ITEMS, "Site", "rss"))
        self.assertEqual([(one["number"], one["id"]) for one in self.ask("read", path, limit=2)["items"]], [(302, "298"), (303, "299")])
        last = self.ask("read", path, before=5)
        self.assertEqual(([one["number"] for one in last["items"]], last["before"]), ([4], None))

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
        self.opened()
        search, path = self.ask("search", query="cats"), self.ask("subscribe", url=FEED)
        self.comes(path, "https://example.com/1")
        there, sent = {name: self.content(f"/App/browser/{name}") for name in self.names("/App/browser")}, len(self.sent)
        self.open()
        self.w.begin()
        self.assertEqual({name: self.content(f"/App/browser/{name}") for name in self.names("/App/browser")}, there)
        self.assertEqual((self.ask("read", page="/App/browser/1", limit=4)["text"], len(self.sent)), ("0000", sent))
        self.got(search, results=RESULTS)  # what was asked for before
        self.assertEqual(self.content(search)["results"], RESULTS)
        self.assertEqual(self.ask("open", url=SITE), "/App/browser/3")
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
        self.fails("settle", paths[1], because="does not let", state=OPENED, content={"title": "forged", "text": "x"})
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
        self.assertEqual(found, {"__future__", "collections.abc", "re", "typing", "harness_agent.app.component", "harness_agent.app.exchange", "harness_agent.world.parameters"})
        self.assertEqual({function for name, function in BROWSER.natives.items() if getattr(function, "__module__", "") != module.__name__}, set())
        self.assertFalse(hasattr(module, "natives_with"))


if __name__ == "__main__":
    unittest.main()
