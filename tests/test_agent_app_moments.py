"""Moments of the App (harness_agent.app.moments): posts with their comments and likes that come in and go out, from a
post to the chat with its participant, what may be called by whom, and reading a few of many posts."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.app import NOT_SENT, SENT, exchanged
from harness_agent.app.moments import COMMENT, LIKE, POST, _comment_or_like, _post, post_name
from harness_agent.world import CLOCK_EVENT, WorldError
from said import said, words
from test_agent_app import ALONE, AppCase
from test_agent_app_chat import comes_twice, gave
from test_world_objects import execute
from test_world_programs import CALL, source

ADA, BOB = {"platform": "app", "account": "ada"}, {"platform": "app", "account": "bob"}
SELF = {"object": "/caller"}
M, P = "/App/moments", "/App/moments/app:p1"
SOURCE = REPO / "packages" / "agent" / "harness_agent" / "app" / "moments.py"


class MomentsCase(AppCase):
    COMPONENTS = ALONE

    def setUp(self):
        super().setUp()
        self.agent = self.add("caller", {"programs": {"call": CALL}})  # what the Agent will be able to do, by an object of the test

    def begin(self, time=100):
        self.w.begin()
        self.w.event_occurred(CLOCK_EVENT, time)

    def posts(self, participant, id, text="hi"):
        self.external("moments", POST, participant=participant, content={"id": id, "post": {"text": text}})

    def comments(self, participant, text, post=P):
        self.external("moments", COMMENT, participant=participant, content={"text": text}, object=post)

    def likes(self, participant, post=P):
        self.external("moments", LIKE, participant=participant, object=post)

    def became(self, kind, path, reason=None):
        self.external("moments", kind, object=path, content=None if reason is None else {"reason": reason})

    def ask(self, program, path=M, **given):
        return execute(self.w, self.agent, "call", {"path": path, "program": program, "with": given})

    def not_done(self, program, path=M, **given):
        """Asking for this changes nothing and sends nothing."""
        still, sent = self.disk(), len(self.sent)
        with self.assertRaises(WorldError) as raised:
            self.ask(program, path, **given)
        self.assertEqual((self.disk(), len(self.sent)), (still, sent))
        return str(raised.exception)

    def state(self, path):
        return self.content(path)["state"]

    def texts(self, **asked):
        found = self.ask("read", **asked)
        return [words(post["content"]) for post in found["posts"]], found["before"]

    def named(self, **asked):
        """The names of the comments and of the likes that are read."""
        found = self.ask("read", **{"post": P} | asked)
        return [one["name"] for one in found["comments"]], [one["name"] for one in found["likes"]], found["before"]


class ReceivingTests(MomentsCase):
    def test_moments_is_there_when_a_world_begins(self):
        self.begin()
        self.assertIn("moments", self.names("/App"))
        self.assertEqual(self.names(M), [])
        self.assertEqual(self.w.programs(self.w.resolve(M)), ["send", "comment", "like", "read", "receive", "permit"])
        self.assertEqual(self.ask("read"), {"posts": [], "before": None})

    def test_a_post_that_comes_in_is_created_by_moments(self):
        self.begin()
        before = self.last()
        self.posts(ADA, "p1", "sunny")
        self.assertEqual(self.steps(before), [("/App", "receive"), (M, "receive")])
        self.assertEqual([(change.how, change.path) for change in list(self.w.executions(before))[1].changed], [("changed", M), ("created", P)])
        found = self.content(P)
        self.assertEqual([found[name] for name in ("participant", "content", "time", "state")], [ADA, said("sunny"), 100, "received"])
        self.posts({"platform": "mail", "account": "ada"}, "p1")  # another platform calls another post so
        self.posts(ADA, "a/b:c")
        self.assertEqual(self.names(M), ["app:p1", "mail:p1", "app:a%2Fb%3Ac"])
        self.assertEqual(post_name("app", "a/b:c"), "app:a%2Fb%3Ac")
        self.assertEqual(self.sent, [])

    def test_a_comment_and_a_like_that_come_in_are_created_by_the_post(self):
        self.begin()
        self.posts(ADA, "p1")
        for come, name, content in ((lambda: self.comments(BOB, "nice"), "1", said("nice")), (lambda: self.likes(BOB), "app:bob", None)):
            before = self.last()
            come()
            self.assertEqual(self.steps(before), [("/App", "receive"), (M, "receive"), (P, "receive")])
            *others, post = self.w.executions(before)
            self.assertEqual([record.changed for record in others], [[], []])
            self.assertEqual({change.path for change in post.changed if change.how == "created"}, {f"{P}/{name}"})
            found = self.content(f"{P}/{name}")
            self.assertEqual((found["participant"], found.get("content"), found["time"], found["state"]), (BOB, content, 100, "received"))
        self.comments(ADA, "thanks")
        self.assertEqual(self.names(P), ["1", "app:bob", "2"])
        # And on a post that was sent out from here, which the outside knows by the path it was given.
        own = self.ask("send", content={"text": "mine"})
        self.comments(ADA, "yours?", own)
        self.likes(ADA, own)
        self.assertEqual(self.names(own), ["1", "app:ada"])

    def test_what_comes_in_twice_is_created_once(self):
        self.begin()
        post = {"participant": ADA, "content": {"id": "p1", "post": {"text": "hi"}}}
        self.assertEqual(comes_twice(self, "moments", POST, id=None, **post), P)  # it has the name its platform gave it
        self.assertEqual((self.names(M), self.texts()), (["app:p1"], (["hi"], None)))
        comment = {"participant": BOB, "content": {"text": "nice"}, "object": P}
        self.assertEqual(comes_twice(self, "moments", COMMENT, **comment), P + "/1")
        self.assertEqual(comes_twice(self, "moments", LIKE, participant=BOB, object=P), P + "/app:bob")
        self.comments(BOB, "nice")
        self.comments(BOB, "nice")
        self.assertEqual((self.names(P), self.named()), (["1", "app:bob", "2", "3"], (["1", "2", "3"], ["app:bob"], None)))
        self.refused(exchanged("moments", LIKE, participant=BOB, object=P, id="e2"))  # another like, of one who likes it already

    def test_moments_says_what_happened(self):
        self.begin()
        for happen, kind, path in ((lambda: self.posts(ADA, "p1"), "post", P), (lambda: self.comments(BOB, "nice"), "comment", P + "/1"),
                                   (lambda: self.likes(BOB), "like", P + "/app:bob"),
                                   (lambda: self.became(SENT, self.ask("send", content={"text": "x"})), "sent", M + "/2"),
                                   (lambda: self.became(NOT_SENT, self.ask("like", post=P)), "not sent", P + "/like")):
            with self.subTest(kind):
                self.assertEqual(gave(self, "moments", happen), [{"kind": kind, "object": path}])
                self.content(path)

    def test_every_participant_is_handled_alike(self):
        self.begin()
        runs = []
        for who in ("the-owner", "an-agent"):
            before = self.last()
            participant = {"platform": "app", "account": who}
            self.posts(participant, f"by-{who}")
            self.comments(participant, "hi", f"{M}/app:by-{who}")
            self.likes(participant, f"{M}/app:by-{who}")
            told = str([(record.number - before, record.path, record.program, record.arguments, record.result, record.changed)
                        for record in self.w.executions(before)])
            self.assertIn(who, told)
            runs.append(re.sub(r"key='\d+'", "key", told.replace(who, "WHO")))
        self.assertEqual(*runs)
        self.assertIsNone(re.search(r"owner|master|principal|human|\bmain\b|\buser\b|主人|room|房间|动态|presen|在场|seat|座位",
                                    SOURCE.read_text(encoding="utf-8"), re.IGNORECASE))

    def test_what_moments_does_not_know_is_refused(self):
        self.begin()
        self.posts(ADA, "p1")
        self.comments(BOB, "hi")
        self.likes(BOB)
        text, post = {"text": "hi"}, {"id": "p2", "post": {"text": "hi"}}
        for value in ({"component": "moments"}, exchanged("moments", "poke", participant=ADA), exchanged("moments", POST, content=post),
                      exchanged("moments", POST, participant=ADA), exchanged("moments", POST, participant=ADA, content=text),
                      exchanged("moments", POST, participant=SELF, content=post), exchanged("moments", POST, participant=ADA, content=post | {"id": ""}),
                      exchanged("moments", POST, participant=ADA, content=post | {"post": {"text": 1}}),
                      exchanged("moments", POST, participant=BOB, content=post | {"id": "p1"}),  # there already
                      exchanged("moments", COMMENT, participant=BOB, content=text), exchanged("moments", COMMENT, content=text, object=P),
                      exchanged("moments", COMMENT, participant=BOB, content=text, object=M + "/app:p2"),
                      exchanged("moments", COMMENT, participant=BOB, content=text, object=P + "/1"),
                      exchanged("moments", COMMENT, participant=BOB, content=text, object="/caller"),
                      exchanged("moments", COMMENT, participant=BOB, content={}, object=P), exchanged("moments", LIKE, object=P),
                      exchanged("moments", LIKE, participant=BOB, object=P),  # who likes it already
                      exchanged("moments", SENT), exchanged("moments", SENT, object=P), exchanged("moments", SENT, object=P + "/1"),
                      exchanged("moments", SENT, object=P + "/7"), exchanged("moments", SENT, object=M), exchanged("moments", SENT, object="/caller")):
            with self.subTest(value):
                self.refused(value)

    def test_the_world_is_opened_again(self):
        self.begin()
        self.posts(ADA, "p1", "one")
        self.comments(BOB, "hi")
        self.likes(BOB)
        self.became(SENT, self.ask("comment", post=P, content={"text": "mine"}))
        self.became(NOT_SENT, self.ask("like", post=P), "why")
        self.ask("send", content={"text": "two"})
        read = lambda: (self.ask("read"), self.ask("read", post=P))
        there, sent = read(), len(self.sent)
        self.open()
        self.w.begin()
        self.assertEqual((read(), len(self.sent)), (there, sent))
        self.assertEqual([self.state(f"{P}/{name}") for name in self.names(P)], ["received", "received", "sent", "not sent"])
        self.assertEqual(self.state(M + "/2"), "sending")
        self.became(SENT, M + "/2")
        self.posts(ADA, "p3", "three")
        self.assertEqual(self.texts(), (["one", "two", "three"], None))


class SendingTests(MomentsCase):
    def test_a_post_is_sent(self):
        self.begin()
        paths = [self.ask("send", content={"text": text}) for text in ("one", "two")]
        self.assertEqual(paths, [M + "/1", M + "/2"])
        self.assertEqual(self.sent, [exchanged("moments", POST, content=said(text), object=path) for text, path in zip(("one", "two"), paths)])
        self.assertEqual([self.content(paths[0])[name] for name in ("participant", "content", "time", "state")], [SELF, said("one"), 100, "sending"])
        before = self.last()
        self.became(SENT, paths[0])
        self.assertEqual(self.steps(before), [("/App", "receive"), (M, "receive"), (paths[0], "settle")])
        self.became(NOT_SENT, paths[1], "offline")
        self.assertEqual([self.state(path) for path in paths], ["sent", "not sent"])
        self.assertEqual(self.content(paths[1])["reason"], "offline")
        self.assertEqual((self.texts(), len(self.sent)), ((["one", "two"], None), 2))

    def test_a_comment_and_a_like_are_sent(self):
        self.begin()
        self.posts(ADA, "p1")
        comments = [self.ask("comment", post=P, content={"text": "nice"}), self.ask("comment", post="app:p1", content={"text": "very"})]
        like = self.ask("like", post=P)
        self.assertEqual((comments, like), ([P + "/1", P + "/2"], P + "/like"))
        self.assertEqual(self.sent, [exchanged("moments", COMMENT, participant=ADA, content=said("nice"), object=comments[0]),
                                     exchanged("moments", COMMENT, participant=ADA, content=said("very"), object=comments[1]),
                                     exchanged("moments", LIKE, participant=ADA, object=like)])
        self.assertEqual([(self.state(path), self.content(path)["participant"]) for path in (*comments, like)], [("sending", SELF)] * 3)
        self.became(SENT, comments[0])
        self.became(NOT_SENT, comments[1], "too short")
        self.became(SENT, like)
        self.assertEqual([self.state(path) for path in (*comments, like)], ["sent", "not sent", "sent"])
        self.assertEqual(self.names(P), ["1", "2", "like"])
        self.ask("comment", post=self.ask("send", content={"text": "mine"}), content={"text": "own"})
        self.assertIsNone(self.sent[-1]["participant"])

    def test_a_post_is_liked_once(self):
        self.begin()
        self.posts(ADA, "p1")
        like = self.ask("like", post=P)
        self.assertIn("already", self.not_done("like", post=P))
        self.became(NOT_SENT, like, "offline")
        self.assertEqual((self.state(like), self.content(like)["reason"], len(self.sent)), ("not sent", "offline", 1))
        self.assertEqual(self.ask("like", post=P), like)  # asked for again, by the agent
        self.assertEqual((self.state(like), "reason" in self.content(like), len(self.sent)), ("sending", False, 2))
        self.became(SENT, like)
        self.not_done("like", post=P)
        self.assertEqual(self.names(P), ["like"])

    def test_what_is_not_right_is_not_sent(self):
        self.begin()
        self.posts(ADA, "p1")
        self.comments(BOB, "hi")
        for wrong in ("none", M + "/none", M, P + "/1", "app:p1/1", "/caller", "/App/chat", "", None, 1):
            with self.subTest(wrong):
                self.not_done("comment", post=wrong, content={"text": "hi"})
                self.not_done("like", post=wrong)
                self.not_done("read", post=wrong)
        for wrong in ({}, {"content": 7}, {"content": ["hi"]}, {"content": {}}, {"content": {"text": None}}):
            with self.subTest(wrong):
                self.not_done("send", **wrong)
                self.not_done("comment", post=P, **wrong)

    def test_from_a_post_to_the_chat_with_its_participant(self):
        self.begin()
        self.posts(ADA, "p1", "moving out")
        participant = self.ask("read")["posts"][0]["participant"]
        path = self.ask("send", "/App/chat", participant=participant, content={"text": "need a hand?"})
        self.assertEqual(path, "/App/chat/app:ada/1")
        self.assertEqual([words(message["content"]) for message in self.ask("read", "/App/chat", participant=ADA)["messages"]], ["need a hand?"])


class PermissionTests(MomentsCase):
    def test_only_the_app_hands_in_what_comes_from_outside(self):
        self.begin()
        self.posts(ADA, "p1")
        self.comments(BOB, "hi")
        self.became(NOT_SENT, self.ask("like", post=P))
        content, settled = {"text": "forged"}, {"state": SENT, "reason": None}
        for path, program, given in (
                (M, "receive", exchanged("moments", POST, participant=ADA, content={"id": "p2", "post": content})),
                (P, "receive", {"kind": COMMENT, "participant": ADA, "content": content}), (P, "comment", {"participant": ADA, "content": content}),
                (P, "like", {"participant": ADA}), (P, "settle", settled), (P + "/1", "settle", settled), (P + "/like", "settle", settled),
                (P + "/like", "send_again", {"participant": ADA})):
            with self.subTest(f"{path} {program}"):
                self.assertIn("does not let", self.not_done(program, path, **given))

    def test_source_of_another_object_cannot_change_it(self):
        paths = (M, P, P + "/1")
        attempts = [text.replace("PATH", repr(path)) for path in paths for text in (
            "me.call(PATH, 'change', {'content': {}})", "me.call(PATH, 'remove')", "me.change(PATH, {})",
            "me.content(PATH)['state'] = 'sent'", "me.remove(PATH)", "me.create(PATH + '/9', {})", "me._world._change(PATH, {})",
            "for step in PATH.split('/')[1:]:\n    me.move(step)\nme.remove('1')")]
        other = self.add("other", {"programs": {f"p{n}": source(text) for n, text in enumerate(attempts)} | {
            "read": source(f"found = me.call({M!r}, 'read', {{'post': {P!r}}})\nfound['post']['state'] = 'x'\nfound['comments'].clear()")}})
        self.begin()
        self.posts(ADA, "p1")
        self.comments(BOB, "hi")
        contents = [self.content(path) for path in paths]
        for number, text in enumerate(attempts):
            still = self.disk()
            with self.subTest(text), self.assertRaises(WorldError):
                execute(self.w, other, f"p{number}")
            self.assertEqual(self.disk(), still)
        execute(self.w, other, "read")
        self.assertEqual([self.content(path) for path in paths], contents)


class ReadingTests(MomentsCase):
    def test_posts_are_read_by_time_and_part(self):
        self.begin(0)
        for time, text in enumerate("abcdefg", 1):
            self.w.event_occurred(CLOCK_EVENT, time)
            self.posts(ADA, text, text) if time % 2 else self.ask("send", content={"text": text})
        self.assertEqual(self.names(M), ["app:a", "2", "app:c", "4", "app:e", "6", "app:g"])
        self.assertEqual(self.texts(), (list("abcdefg"), None))
        self.assertEqual(self.texts(since=4), (list("efg"), None))
        self.assertEqual(self.texts(since=7), ([], None))
        self.assertEqual(self.texts(limit=3), (list("efg"), "app:e"))
        self.assertEqual(self.texts(limit=3, before="app:e"), (list("bcd"), "2"))
        self.assertEqual(self.texts(limit=3, before="2"), (["a"], None))
        self.assertEqual(self.texts(before="app:a"), ([], None))
        self.assertEqual(self.texts(limit=2, since=4), (list("fg"), "6"))
        self.assertEqual(self.texts(limit=2, since=4, before="6"), (["e"], None))
        self.assertEqual(self.ask("read", limit=1), {"before": "app:g", "posts": [
            {"name": "app:g", "participant": ADA, "content": said("g"), "time": 7, "state": "received"}]})
        for wrong in ({"limit": 0}, {"limit": 101}, {"limit": True}, {"since": "4"}, {"before": 2}, {"before": "none"}, {"before": "../chat"},
                      {"before": M + "/2"}, {"after": 3}):
            with self.subTest(wrong):
                self.not_done("read", **wrong)

    def test_the_comments_and_likes_of_a_post_are_read(self):
        self.begin()
        self.posts(ADA, "p1")
        self.comments(BOB, "one")
        self.likes(BOB)
        self.w.event_occurred(CLOCK_EVENT, 101)
        self.ask("comment", post=P, content={"text": "two"})
        self.ask("like", post=P)
        self.assertEqual(self.ask("read", post="app:p1"), {
            "post": {"name": "app:p1", "participant": ADA, "content": said("hi"), "time": 100, "state": "received"},
            "comments": [{"name": "1", "participant": BOB, "content": said("one"), "time": 100, "state": "received"},
                         {"name": "2", "participant": SELF, "content": said("two"), "time": 101, "state": "sending"}],
            "likes": [{"name": "app:bob", "participant": BOB, "time": 100, "state": "received"},
                      {"name": "like", "participant": SELF, "time": 101, "state": "sending"}], "before": None})
        self.assertEqual(self.named(limit=3), (["2"], ["app:bob", "like"], "app:bob"))
        self.assertEqual(self.named(limit=3, before="app:bob"), (["1"], [], None))
        self.assertEqual(self.named(since=100), (["2"], ["like"], None))
        self.not_done("read", post=P, limit=101)

    def test_a_few_of_thousands_are_read_without_the_others(self):
        self.begin()
        self.posts(ADA, "p1")
        moments, post = self.w.resolve(M), self.w.resolve(P)

        def fields(number, previous):
            return {"participant": ADA, "content": said(str(number)), "time": 100 + number, "state": "received", "previous": previous}

        with mock.patch("os.fsync"), self.w._changing():
            self.store.change(moments.key, self.w.content(moments) | {"posts": 3001, "last": "app:n3000"})
            self.store.change(post.key, self.w.content(post) | {"comments": 3000, "last": "3000"})
            for number in range(1, 3001):
                self.store.create(moments.key, f"app:n{number}", _post(fields(number, f"app:n{number - 1}" if number > 1 else "app:p1"), moments.id, []))
                self.store.create(post.key, str(number), _comment_or_like(
                    {"kind": COMMENT} | fields(number, str(number - 1) if number > 1 else None), moments.id, post.id, []))
        read, content, before = [], self.store.content, self.last()
        with mock.patch.object(self.store, "content", lambda key: read.append(key) or content(key)), \
                mock.patch.object(self.store, "components", side_effect=AssertionError("read every one")):
            self.assertEqual(self.texts(limit=3), (["2998", "2999", "3000"], "app:n2998"))
            self.assertEqual(self.texts(limit=2, before="app:n3"), (["1", "2"], "app:n1"))
            self.assertEqual(self.texts(since=3098), (["2999", "3000"], None))
            self.assertEqual(self.named(limit=2), (["2999", "3000"], [], "2999"))
            self.posts(BOB, "new", "new")
            self.comments(BOB, "new")
            self.likes(BOB)
        self.assertLess(len(set(read)), 30)
        self.assertLess(self.last() - before, 50)
        self.assertEqual((self.texts(limit=1), self.named(limit=2)), ((["new"], "app:new"), (["3001"], ["app:bob"], "3001")))


if __name__ == "__main__":
    unittest.main()
