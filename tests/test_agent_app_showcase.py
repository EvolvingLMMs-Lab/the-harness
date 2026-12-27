"""The showcase of the App (harness_agent.app.showcase): works that go out and come in as objects of the world, one that
is an object of the world itself, the comments on them, and reading a few of many."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.app import NOT_SENT, SENT, STORAGE, ObjectStore, exchanged, natives
from harness_agent.app.exchange import event_key, remembering
from harness_agent.app.showcase import COMMENT, REMOVE, WORK, _comment, _work, same_work_content
from harness_agent.world import CLOCK_EVENT, EXTERNAL_EVENT, WorkDirectory, WorldError
from test_agent_app import AppCase
from test_agent_app_chat import comes_twice, gave
from test_world_objects import execute
from test_world_programs import CALL, source

ADA, BOB = {"platform": "hub", "account": "ada"}, {"platform": "hub", "account": "bob"}
SHOWCASE = "/App/showcase"
POEM = {"title": "Rain", "kind": "text/plain", "body": "It rains."}


class ShowcaseCase(AppCase):
    def setUp(self):
        self.dir = None
        super().setUp()
        self.agent = self.add("caller", {"programs": {"call": CALL, "move": source("return me.move(a['step'])")}})

    def open(self, send=None):
        """As the world of an agent is opened: with its files at the top level."""
        if self.w is not None:
            self.w.close()
            self.store.close()
        self.dir = self.dir or self.work()
        self.store = ObjectStore(self.base / "world" / "app.db", natives(self.COMPONENTS))
        self.addCleanup(self.store.close)
        self.w = self.world(top_level={"workspace": WorkDirectory(self.dir)}, attached={STORAGE: self.store},
                            send=send or (lambda number, value: self.sent.append(value)))

    def begin(self, time=100):
        self.w.begin()
        self.w.event_occurred(CLOCK_EVENT, time)

    def ask(self, program, path=SHOWCASE, **given):
        return execute(self.w, self.agent, "call", {"path": path, "program": program, "with": given})

    def comes(self, content=POEM, participant=ADA):
        self.external("showcase", WORK, participant=participant, content=content)

    def comment_comes(self, text, work=f"{SHOWCASE}/1", participant=BOB):
        self.external("showcase", COMMENT, participant=participant, content={"text": text}, object=work)

    def fields(self, path):
        return {name: value for name, value in self.content(path).items() if name not in ("programs", "permissions")}

    def state(self, path=f"{SHOWCASE}/1"):
        return self.content(path)["state"]

    def titles(self, **asked):
        found = self.ask("read", **asked)
        return [work["title"] for work in found["works"]], found["before"]

    def texts(self, **asked):
        found = self.ask("read", **{"work": f"{SHOWCASE}/1"} | asked)
        return [comment["text"] for comment in found["comments"]], found["before"]


class PublishingTests(ShowcaseCase):
    def test_the_app_contains_the_showcase(self):
        self.assertIn("showcase", self.names("/App"))
        self.assertLessEqual({"publish", "read", "comment"}, set(self.w.programs(self.w.resolve(SHOWCASE))))
        self.assertEqual(self.names(SHOWCASE), [])

    def test_a_work_is_there_before_it_is_sent_out_and_stays_whatever_becomes_of_it(self):
        seen = []

        def send(number, value):
            self.sent.append(value)
            seen.append(self.state(value["object"]))

        self.open(send)
        self.begin()
        first, second = self.ask("publish", **POEM), self.ask("publish", **POEM | {"title": "Snow"})
        self.assertEqual((first, second), (f"{SHOWCASE}/1", f"{SHOWCASE}/2"))
        self.assertEqual(seen, ["publishing", "publishing"])
        self.assertEqual(self.sent[0], {"component": "showcase", "kind": "work", "participant": None, "content": POEM, "object": first})
        self.assertEqual(self.fields(first), POEM | {"publisher": {"object": "/caller"}, "time": 100, "state": "publishing", "comments": 0})
        before = self.last()
        self.external("showcase", SENT, object=first)
        self.assertEqual(self.steps(before), [("/App", "receive"), (SHOWCASE, "receive"), (first, "settle")])
        self.external("showcase", NOT_SENT, object=second, content={"reason": "too long"})
        self.assertEqual((self.state(first), self.state(second), self.content(second)["reason"]), ("published", "not published", "too long"))
        self.assertEqual((self.names(SHOWCASE), len(self.sent)), (["1", "2"], 2))
        self.refused(exchanged("showcase", SENT, object=second))  # what became of it is known

    def test_a_work_that_is_an_object_contains_a_link_to_it(self):
        (self.dir / "site").mkdir()
        (self.dir / "site" / "index.html").write_text("<p>hi")
        self.begin()
        path = self.ask("publish", title="Site", kind="text/html", object="/site/../site/index.html")
        self.assertEqual(self.names(path), ["link"])
        file = self.w.resolve("/site/index.html")
        self.assertEqual(self.content(f"{path}/link"), {"link": file.id, "permissions": {"*": {"*": True}}})
        self.assertEqual(self.sent[0]["content"], {"title": "Site", "kind": "text/html", "object": "/site/index.html"})
        self.assertEqual(self.w.distance(self.w.resolve(path), file), 1)
        for step in ("App", "showcase", "1"):
            execute(self.w, self.agent, "move", {"step": step})
        self.assertEqual(self.w.location(self.agent), self.w.resolve(path))
        self.assertEqual(execute(self.w, self.agent, "move", {"step": "link"}), "/site/index.html")
        self.assertEqual(self.w.location(self.agent), file)
        self.ask("comment", work=path, text="done")
        self.assertEqual(self.names(path), ["link", "1"])
        work = self.ask("read", work=path)["work"]
        self.assertEqual((work["object"], "body" in work), ("/site/index.html", False))

    def test_a_work_that_is_not_right_is_not_published(self):
        self.begin()
        for given in ({}, {"title": "a", "kind": "b"}, POEM | {"title": ""}, POEM | {"kind": None}, POEM | {"body": 1},
                      POEM | {"object": "/caller"}, POEM | {"publisher": ADA}, POEM | {"participant": ADA}, POEM | {"state": "published"},
                      *({"title": "a", "kind": "b", "object": path} for path in ("/none", "none", "/", ".", "", None, "../../none"))):
            still = self.disk()
            with self.subTest(given), self.assertRaises(WorldError):
                self.ask("publish", **given)
            self.assertEqual((self.disk(), self.sent), (still, []))


class ReceivingTests(ShowcaseCase):
    def test_a_work_and_a_comment_of_participants_come_in(self):
        self.begin()
        before = self.last()
        self.comes()
        self.comment_comes("lovely")
        path = f"{SHOWCASE}/1"
        self.assertEqual(self.fields(path), POEM | {"publisher": ADA, "time": 100, "state": "published", "comments": 1})
        self.assertEqual(self.fields(f"{path}/1"), {"text": "lovely", "commenter": BOB, "time": 100, "state": "received"})
        records = list(self.w.executions(before))
        self.assertEqual([(record.path, record.program) for record in records],
                         [("/App", "receive"), (SHOWCASE, "receive"), ("/App", "receive"), (SHOWCASE, "receive"), (path, "receive")])
        created = [(record.path, change.path) for record in records for change in record.changed if change.how == "created"]
        self.assertEqual(created, [(SHOWCASE, path), (path, f"{path}/1")])
        self.assertEqual(self.sent, [])

    def test_what_comes_in_twice_is_created_once(self):
        self.begin()
        path = comes_twice(self, "showcase", WORK, participant=ADA, content=POEM)
        self.assertEqual((path, self.names(SHOWCASE)), (f"{SHOWCASE}/1", ["1"]))
        comment = {"participant": ADA, "content": {"text": "lovely"}, "object": path}
        self.assertEqual(comes_twice(self, "showcase", COMMENT, **comment), f"{path}/1")
        for _ in range(2):
            self.comes()
            self.comment_comes("lovely")
        self.assertEqual((self.names(SHOWCASE), self.names(path)), (["1", "2", "3"], ["1", "2", "3"]))
        self.assertEqual((self.titles()[0], self.texts()[0]), (["Rain"] * 3, ["lovely"] * 3))

    def test_the_showcase_says_what_happened(self):
        self.begin()
        path = f"{SHOWCASE}/1"
        for happen, kind, found in ((self.comes, WORK, path), (lambda: self.comment_comes("lovely"), COMMENT, f"{path}/1"),
                                    (lambda: self.external("showcase", SENT, object=self.ask("publish", **POEM)), SENT, f"{SHOWCASE}/2"),
                                    (lambda: self.external("showcase", NOT_SENT, object=self.ask("comment", work=path, text="x")), NOT_SENT, f"{path}/2")):
            with self.subTest(kind):
                self.assertEqual(gave(self, "showcase", happen), [{"kind": kind, "object": found}])
                self.content(found)

    def test_every_participant_is_handled_alike(self):
        self.begin()
        runs = []
        for participant in ({"platform": "app", "account": "owner"}, {"platform": "app", "account": "agent"}):
            before, path = self.last(), f"{SHOWCASE}/{len(runs) + 1}"
            self.comes(participant=participant)
            self.comment_comes("hm", path, participant)
            told = str([(record.number - before, record.path, record.program, record.arguments, record.result,
                         [(change.how, change.path) for change in record.changed]) for record in self.w.executions(before)])
            runs.append(told.replace(participant["account"], "WHO").replace(path, "WORK"))
        self.assertEqual(*runs)
        self.assertIn("WHO", runs[0])

    def test_what_the_showcase_does_not_know_is_refused(self):
        self.begin()
        self.comes()
        self.comment_comes("lovely")
        work, text = f"{SHOWCASE}/1", {"text": "hi"}
        for value in (exchanged("showcase", "poke", participant=ADA), {"component": "showcase"}, exchanged("showcase", WORK, content=POEM),
                      exchanged("showcase", WORK, participant=ADA), exchanged("showcase", WORK, participant=ADA, content="Rain"),
                      exchanged("showcase", WORK, participant=ADA, content={"title": "a", "kind": "b"}),
                      exchanged("showcase", WORK, participant=ADA, content={"title": "a", "kind": "b", "object": "/caller"}),
                      exchanged("showcase", WORK, participant=ADA, content=POEM | {"publisher": BOB}),
                      exchanged("showcase", WORK, participant={"platform": "hub"}, content=POEM),
                      exchanged("showcase", COMMENT, content=text, object=work), exchanged("showcase", COMMENT, participant=ADA, content=text),
                      exchanged("showcase", COMMENT, participant=ADA, content={"text": ""}, object=work),
                      exchanged("showcase", COMMENT, participant=ADA, content=text, object=f"{SHOWCASE}/2"),
                      exchanged("showcase", COMMENT, participant=ADA, content=text, object=f"{work}/1"),
                      exchanged("showcase", COMMENT, participant=ADA, content=text, object="/caller"),
                      exchanged("showcase", SENT, object=work), exchanged("showcase", SENT, object=f"{work}/1"),
                      exchanged("showcase", SENT, object=SHOWCASE), exchanged("showcase", SENT)):
            with self.subTest(value):
                self.refused(value)


class CommentingTests(ShowcaseCase):
    def test_a_comment_is_there_before_it_is_sent_out(self):
        seen = []

        def send(number, value):
            self.sent.append(value)
            seen.append(self.state(value["object"]))

        self.open(send)
        self.begin()
        self.comes()
        first, second = (self.ask("comment", work=f"{SHOWCASE}/1", text=text) for text in ("nice", "more"))
        self.assertEqual((first, second, seen), (f"{SHOWCASE}/1/1", f"{SHOWCASE}/1/2", ["sending"] * 2))
        self.assertEqual(self.sent[0], {"component": "showcase", "kind": "comment", "participant": None, "content": {"text": "nice"}, "object": first})
        self.assertEqual(self.content(first)["commenter"], {"object": "/caller"})
        self.external("showcase", SENT, object=first)
        self.external("showcase", NOT_SENT, object=second, content={"reason": "closed"})
        self.assertEqual((self.state(first), self.state(second), self.content(second)["reason"]), ("sent", "not sent", "closed"))
        self.assertEqual(self.texts(), (["nice", "more"], None))

    def test_a_comment_that_is_not_right_is_not_sent(self):
        self.begin()
        self.comes()
        self.comment_comes("lovely")
        work = f"{SHOWCASE}/1"
        for given in ({"work": f"{SHOWCASE}/2", "text": "hi"}, {"work": "/caller", "text": "hi"}, {"work": SHOWCASE, "text": "hi"},
                      {"work": f"{work}/1", "text": "hi"}, {"text": "hi"}, {"work": work}, {"work": work, "text": " "},
                      {"work": work, "text": "hi", "commenter": ADA}):
            still = self.disk()
            with self.subTest(given), self.assertRaises(WorldError):
                self.ask("comment", **given)
            self.assertEqual((self.disk(), self.sent), (still, []))


class ReplacingTests(ShowcaseCase):
    def test_who_published_a_work_publishes_another_in_its_place(self):
        (self.dir / "a.html").write_text("a")
        self.begin()
        path = self.ask("publish", title="Site", kind="html", object="/a.html", summary="s", name="a.html", tags=["t"])
        self.external("showcase", NOT_SENT, object=path, content={"reason": "closed"})
        self.assertEqual(self.ask("publish", work=path, title="Dot", kind="image", body=b"\x00\xff"), path)
        self.assertEqual(self.sent[-1], exchanged("showcase", WORK, object=path, content={"title": "Dot", "kind": "image", "body": b"\x00\xff"}))
        self.assertEqual(self.fields(path), {"title": "Dot", "kind": "image", "bytes": "AP8=", "publisher": {"object": "/caller"}, "time": 100,
                                             "changed": 100, "state": "publishing", "comments": 0})
        self.assertEqual((self.names(path), self.ask("read", work=path)["work"]["body"]), ([], b"\x00\xff"))
        for program, more in (("publish", POEM), ("remove", {})):  # it is not known yet what became of it
            with self.assertRaisesRegex(WorldError, "publishing now"):
                self.ask(program, work=path, **more)
        self.external("showcase", SENT, object=path)
        self.assertEqual((self.state(path), self.names(SHOWCASE)), ("published", ["1"]))

    def test_a_work_that_was_not_published_is_published_as_it_is(self):
        self.begin()
        given = {"title": "Dot", "kind": "image", "body": b"\x00\xff", "name": "dot.png", "tags": ["t"]}
        path = self.ask("publish", **given)
        self.external("showcase", NOT_SENT, object=path, content={"reason": "closed"})
        before = self.fields(path)
        self.assertEqual(self.ask("publish", work=path), path)
        self.assertEqual(self.sent[-1], exchanged("showcase", WORK, object=path, content=given))
        self.assertEqual(self.fields(path), {name: value for name, value in before.items() if name != "reason"} | {"state": "publishing"})
        self.external("showcase", SENT, object=path)
        self.assertEqual(self.state(path), "published")

    def test_a_participant_replaces_and_removes_its_own(self):
        self.begin()
        self.comes()
        self.comment_comes("lovely")
        path, last = f"{SHOWCASE}/1", self.last()
        self.external("showcase", WORK, participant=ADA, content=POEM, object=path)
        self.assertNotIn("changed", self.content(path))  # it is the same
        self.assertFalse([change for record in self.w.executions(last) for change in record.changed])
        self.external("showcase", WORK, participant=ADA, content=POEM | {"title": "Sun"}, object=path)
        self.assertEqual((self.titles()[0], self.texts()[0]), (["Sun"], ["lovely"]))
        for value in (exchanged("showcase", WORK, participant=BOB, content=POEM, object=path), exchanged("showcase", REMOVE, participant=BOB, object=path),
                      exchanged("showcase", REMOVE, object=path), exchanged("showcase", REMOVE, participant=ADA, object=f"{path}/1")):
            self.refused(value)
        for program, more in (("publish", POEM), ("remove", {})):
            with self.assertRaisesRegex(WorldError, "only who published"):
                self.ask(program, work=path, **more)
        self.assertEqual(gave(self, "showcase", lambda: self.external("showcase", REMOVE, participant=ADA, object=path)), [{"kind": REMOVE, "object": None}])
        self.assertEqual(self.names(SHOWCASE), [])

    def test_a_work_is_removed_once_it_is_gone_outside(self):
        self.begin()
        paths = [self.ask("publish", **POEM | {"title": title}) for title in "abc"]
        for path in paths:
            self.external("showcase", SENT, object=path)
        self.ask("remove", work=paths[1])
        self.assertEqual((self.sent[-1], self.state(paths[1])), (exchanged("showcase", REMOVE, object=paths[1]), "removing"))
        self.external("showcase", NOT_SENT, object=paths[1], content={"reason": "closed"})
        self.assertEqual((self.state(paths[1]), self.content(paths[1])["reason"]), ("published", "closed"))
        self.ask("remove", work=paths[1])
        self.external("showcase", SENT, object=paths[1])
        self.assertEqual(self.names(SHOWCASE), ["1", "3"])
        self.assertEqual((self.titles(), self.titles(limit=1), self.titles(limit=1, before=3)), ((["a", "c"], None), (["c"], 3), (["a"], None)))
        self.assertEqual(self.ask("publish", **POEM), f"{SHOWCASE}/4")

    def test_a_work_with_the_same_event_id_replaces_in_place_and_keeps_ownership(self):
        self.begin()
        self.w.event_occurred(EXTERNAL_EVENT, exchanged("showcase", WORK, participant=ADA, content=POEM, id="w-1"))
        path = f"{SHOWCASE}/1"
        self.comment_comes("lovely", work=path, participant=BOB)
        last = self.last()
        self.w.event_occurred(EXTERNAL_EVENT, exchanged("showcase", WORK, participant=ADA, content=POEM, id="w-1"))
        self.assertNotIn("changed", self.content(path))
        self.assertFalse([change for record in self.w.executions(last) for change in record.changed])

        self.w.event_occurred(CLOCK_EVENT, 120)
        updated = POEM | {"title": "Downpour", "body": "Hard rain."}
        self.w.event_occurred(EXTERNAL_EVENT, exchanged("showcase", WORK, participant=ADA, content=updated, id="w-1"))
        self.assertEqual(self.names(SHOWCASE), ["1"])
        self.assertEqual(self.fields(path), updated | {"publisher": ADA, "time": 100, "changed": 120, "state": "published", "comments": 1})
        self.assertEqual(self.texts(), (["lovely"], None))

        # Another external account cannot overwrite it, even if `events` mapped an event key to that work name.
        self.refused(exchanged("showcase", WORK, participant=BOB, content=POEM | {"title": "Hijack"}, object=path, id="w-1"))
        at = self.w.resolve(SHOWCASE)
        tampered = event_key(exchanged("showcase", WORK, participant=BOB, id="w-bob"))
        with self.w._changing():
            self.store.change(at.key, remembering(self.w.content(at), tampered, "1"))
        self.refused(exchanged("showcase", WORK, participant=BOB, content=POEM | {"title": "Hijack"}, id="w-bob"))
        self.assertEqual(self.ask("read", work=path)["work"]["title"], "Downpour")

        # Once removed, a late replay of the original creation event neither resurrects the work nor fails.
        self.external("showcase", REMOVE, participant=ADA, object=path)
        self.assertEqual(
            gave(self, "showcase", lambda: self.w.event_occurred(EXTERNAL_EVENT, exchanged("showcase", WORK, participant=ADA, content=POEM, id="w-1"))),
            [{"kind": WORK, "object": None}],
        )
        self.assertEqual(self.names(SHOWCASE), [])

    def test_same_work_content_normalizes_bytes_and_ignores_state_and_reason(self):
        stored = {"title": "Dot", "kind": "image", "bytes": "AP8=", "tags": ["t"], "state": "not published", "reason": "closed", "comments": 2}
        self.assertTrue(same_work_content(stored, {"title": "Dot", "kind": "image", "body": b"\x00\xff", "tags": ["t"]}))
        self.assertFalse(same_work_content(stored, {"title": "Dot", "kind": "image", "body": b"\x00\xfe", "tags": ["t"]}))
        self.assertFalse(same_work_content(stored, {"title": "", "kind": "image", "body": b"\x00\xff"}))


class PermissionTests(ShowcaseCase):
    def test_only_the_programs_of_the_showcase_change_it(self):
        self.begin()
        self.comes()
        comment = self.ask("comment", work=f"{SHOWCASE}/1", text="nice")
        work = self.ask("publish", **POEM)
        value = exchanged("showcase", WORK, participant=ADA, content=POEM)
        for path, program, given in (
                (SHOWCASE, "receive", value), ("/App", "receive", {"event": EXTERNAL_EVENT, "value": value}), (work, "point", {"id": "1"}),
                (work, "comment", {"text": "x", "commenter": ADA}), (work, "receive", {"text": "x", "commenter": ADA}),
                (work, "settle", {"kind": "sent", "reason": None}), (comment, "settle", {"kind": "sent", "reason": None})):
            still = self.disk()
            with self.subTest(f"{path} {program}"), self.assertRaisesRegex(WorldError, "does not let"):
                self.ask(program, path, **given)
            self.assertEqual(self.disk(), still)

    def test_source_of_another_object_cannot_change_it(self):
        attempts = [text.replace("PATH", repr(path)) for path in (SHOWCASE, f"{SHOWCASE}/1", f"{SHOWCASE}/1/1") for text in (
            "me.change(PATH, {})", "me.content(PATH)['state'] = 'sent'", "me.remove(PATH)", "me.create(PATH + '/9', {})",
            "me.create_at_top_level(PATH[1:] + '/9', {})", "me.send({'component': 'showcase'})", "me._world._change(PATH, {})",
            "me.id(PATH).change({})", "for step in PATH.split('/')[1:]:\n    me.move(step)\nme.remove('1')")]
        other = self.add("other", {"programs": {f"p{n}": source(text) for n, text in enumerate(attempts)}})
        self.begin()
        self.comes()
        self.comment_comes("lovely")
        for number, text in enumerate(attempts):
            still = self.disk()
            with self.subTest(text), self.assertRaises(WorldError):
                execute(self.w, other, f"p{number}")
            self.assertEqual(self.disk(), still)


class ReadingTests(ShowcaseCase):
    def test_works_and_comments_are_read_by_part(self):
        self.begin()
        for title in "abcde":
            self.comes(POEM | {"title": title})
        for text in "vwxyz":
            self.comment_comes(text)
        self.assertEqual(self.titles(), (list("abcde"), None))
        self.assertEqual(self.titles(limit=2), (["d", "e"], 4))
        self.assertEqual(self.titles(limit=2, before=4), (["b", "c"], 2))
        self.assertEqual(self.titles(limit=2, before=2), (["a"], None))
        self.assertEqual(self.titles(before=1), ([], None))
        self.assertEqual((self.texts(limit=3), self.texts(limit=3, before=3)), ((["x", "y", "z"], 3), (["v", "w"], None)))
        self.assertEqual(self.texts(work=f"{SHOWCASE}/2"), ([], None))
        self.assertEqual(self.ask("read", limit=1, before=2)["works"], [
            {"work": f"{SHOWCASE}/1", "title": "a", "kind": "text/plain", "publisher": ADA, "time": 100, "state": "published", "comments": 5}])
        self.assertEqual(self.ask("read", work=f"{SHOWCASE}/1", limit=1), {
            "work": {"work": f"{SHOWCASE}/1", "title": "a", "kind": "text/plain", "body": "It rains.", "publisher": ADA, "time": 100, "state": "published"},
            "comments": [{"comment": f"{SHOWCASE}/1/5", "text": "z", "commenter": BOB, "time": 100, "state": "received"}], "before": 5})
        for wrong in ({"limit": 0}, {"limit": 101}, {"limit": True}, {"before": "3"}, {"since": 3}, {"work": f"{SHOWCASE}/9"}, {"work": None}):
            with self.subTest(wrong), self.assertRaises(WorldError):
                self.ask("read", **wrong)

    def test_a_few_of_thousands_are_read_without_the_others(self):
        self.begin()
        self.comes()
        at, first = self.w.resolve(SHOWCASE), self.w.resolve(f"{SHOWCASE}/1")
        with mock.patch("os.fsync"), self.w._changing():
            self.store.change(at.key, self.w.content(at) | {"works": 5000})
            self.store.change(first.key, self.w.content(first) | {"comments": 5000})
            for n in range(1, 5001):
                self.store.create(first.key, str(n), _comment({"text": str(n), "commenter": BOB, "time": 100, "state": "received"}, at.id))
                if n > 1:
                    self.store.create(at.key, str(n), _work(POEM | {"title": str(n), "publisher": ADA, "time": 100, "state": "published"}, at.id))
        read, content, before = [], self.store.content, self.last()
        with mock.patch.object(self.store, "content", lambda key: read.append(key) or content(key)), \
                mock.patch.object(self.store, "components", side_effect=AssertionError("read every object")):
            self.assertEqual(self.titles(limit=3), (["4998", "4999", "5000"], 4998))
            self.assertEqual(self.texts(limit=3), (["4998", "4999", "5000"], 4998))
            self.comment_comes("new")
            self.comes(POEM | {"title": "new"})
        self.assertLess(len(set(read)), 20)
        self.assertLess(self.last() - before, 25)
        self.assertEqual((self.titles(limit=1), self.texts(limit=1)), ((["new"], 5001), (["new"], 5001)))

    def test_the_world_is_opened_again(self):
        self.begin()
        self.comes()
        work = self.ask("publish", **POEM)
        comment = self.ask("comment", work=f"{SHOWCASE}/1", text="nice")
        paths = (f"{SHOWCASE}/1", work, comment)
        contents = [self.content(path) for path in paths]
        self.open()
        self.w.begin()
        self.assertEqual([self.content(path) for path in paths], contents)
        self.external("showcase", SENT, object=work)
        self.external("showcase", SENT, object=comment)
        self.assertEqual([self.state(path) for path in paths], ["published", "published", "sent"])
        self.assertEqual(len(self.sent), 2)  # none is sent again


if __name__ == "__main__":
    unittest.main()
