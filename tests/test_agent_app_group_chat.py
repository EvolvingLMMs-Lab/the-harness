"""The group chat of the App (harness_agent.app.group_chat): groups that are joined and left, by
the agent or by others, messages in them that come in and go out, what may be called by whom, and reading a few of many messages."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.app import NOT_SENT, SENT, exchanged
from harness_agent.app.group_chat import EARLIER, JOIN, JOINED, LEAVE, MESSAGE, NOT_JOINED, _message, group_name
from harness_agent.world import CLOCK_EVENT, WorldError
from said import said, words
from test_agent_app import ALONE, AppCase
from test_agent_app_chat import comes_twice, gave
from test_world_objects import execute
from test_world_programs import CALL, source

HERE, THERE = {"platform": "app", "group": "g1"}, {"platform": "discord", "group": "g/1"}
ADA, BOB = {"platform": "app", "account": "ada"}, {"platform": "app", "account": "bob"}
GROUPS, G = "/App/group_chat", "/App/group_chat/app:g1"
SOURCE = REPO / "packages" / "agent" / "harness_agent" / "app" / "group_chat.py"


class GroupCase(AppCase):
    COMPONENTS = ALONE

    def setUp(self):
        super().setUp()
        self.agent = self.add("caller", {"programs": {"call": CALL}})  # what the Agent will be able to do, by an object of the test

    def begin(self, *joined, time=100):
        self.w.begin()
        self.w.event_occurred(CLOCK_EVENT, time)
        for group in joined:
            self.became(SENT, self.ask("join", group=group))

    def comes(self, participant, text, group=HERE):
        self.external("group_chat", MESSAGE, participant=participant, content={"group": group, "message": {"text": text}})

    def became(self, kind, path, reason=None):
        self.external("group_chat", kind, object=path, content=None if reason is None else {"reason": reason})

    def is_in(self, group=HERE, kind=JOINED, participant=None, **content):
        """The platform says that the agent is in a group now, or with `NOT_JOINED` no longer."""
        self.external("group_chat", kind, participant=participant, content={"group": group} | content)

    def ask(self, program, path=GROUPS, **given):
        return execute(self.w, self.agent, "call", {"path": path, "program": program, "with": given})

    def say(self, text, group=HERE):
        return self.ask("send", group=group, content={"text": text})

    def not_done(self, program, **given):
        """Asking for this changes nothing and sends nothing."""
        still, sent = self.disk(), len(self.sent)
        with self.assertRaises(WorldError) as raised:
            self.ask(program, **given)
        self.assertEqual((self.disk(), len(self.sent)), (still, sent))
        return str(raised.exception)

    def state(self, path=G):
        return self.content(path)["state"]

    def texts(self, **asked):
        found = self.ask("read", **{"group": HERE} | asked)
        return [words(message["content"]) for message in found["messages"]], found["before"]


class GroupTests(GroupCase):
    def test_the_group_chat_is_there_when_a_world_begins(self):
        self.begin()
        self.assertIn("group_chat", self.names("/App"))
        self.assertEqual(self.names(GROUPS), [])
        self.assertEqual(self.w.programs(self.w.resolve(GROUPS)), ["send", "read", "join", "leave", "receive", "admitting", "admit", "read_request", "permit"])

    def test_a_group_is_joined_and_left(self):
        self.begin()
        before = self.last()
        self.assertEqual(self.ask("join", group=HERE), G)
        self.assertEqual(self.steps(before)[1:], [(GROUPS, "join"), (G, "join")])
        self.assertEqual((self.names(GROUPS), self.content(G)["group"], self.state()), (["app:g1"], HERE, "joining"))
        self.assertEqual(self.sent, [exchanged("group_chat", JOIN, content={"group": HERE}, object=G)])
        self.not_done("join", group=HERE)
        self.not_done("leave", group=HERE)
        before = self.last()
        self.became(SENT, G)
        self.assertEqual(self.steps(before), [("/App", "receive"), (GROUPS, "receive"), (G, "settle")])
        self.assertEqual(self.state(), "joined")
        self.not_done("join", group=HERE)

        self.assertEqual(self.ask("leave", group=HERE), G)
        self.assertEqual(self.state(), "leaving")
        self.assertEqual(self.sent[1:], [exchanged("group_chat", LEAVE, content={"group": HERE}, object=G)])
        self.became(SENT, G)
        self.assertEqual(self.state(), "not joined")
        self.not_done("leave", group=HERE)
        self.assertIn("is not joined", self.not_done("leave", group=THERE))
        self.assertEqual(self.names(GROUPS), ["app:g1"])

    def test_a_group_that_is_not_joined_or_not_left_stays_as_it_was(self):
        self.begin()
        self.ask("join", group=HERE)
        self.became(NOT_SENT, G, "invitation only")
        found = self.ask("read", group=HERE)
        self.assertEqual(found, {"state": "not joined", "reason": "invitation only", "messages": [], "before": None})
        self.ask("join", group=HERE)  # asked for again, by the agent
        self.assertNotIn("reason", self.content(G))
        self.became(SENT, G)
        self.ask("leave", group=HERE)
        self.became(NOT_SENT, G, "offline")
        self.assertEqual((self.state(), self.content(G)["reason"]), ("joined", "offline"))
        self.say("still here")
        self.assertEqual([value["kind"] for value in self.sent], [JOIN, JOIN, LEAVE, MESSAGE])

    def test_the_agent_is_brought_into_a_group_and_removed(self):
        self.begin()
        before = self.last()
        self.is_in(participant=BOB)
        brought = list(self.w.executions(before))
        self.assertEqual(self.steps(before), [("/App", "receive"), (GROUPS, "receive"), (G, "settle")])
        self.assertEqual((self.names(GROUPS), self.content(G)["group"], self.state(), self.sent), (["app:g1"], HERE, "joined", []))
        self.is_in()  # said again
        self.assertEqual((self.names(GROUPS), self.state()), (["app:g1"], "joined"))
        self.comes(ADA, "welcome")
        self.say("hello")

        before = self.last()
        self.is_in(kind=NOT_JOINED, reason="removed by bob")
        self.assertEqual(self.steps(before), [("/App", "receive"), (GROUPS, "receive"), (G, "settle")])
        self.assertEqual((self.state(), self.content(G)["reason"]), ("not joined", "removed by bob"))
        self.assertIn("not joined", self.not_done("send", group=HERE, content={"text": "why"}))
        self.assertEqual(self.texts(), (["welcome", "hello"], None))
        self.is_in()
        self.assertEqual((self.state(), "reason" in self.content(G)), ("joined", False))
        self.say("back")

        # What the agent asked for itself is written down by the same program of a group.
        before = self.last()
        self.became(SENT, self.ask("join", group=THERE))
        answered = [one for one in self.w.executions(before) if one.program != "read"][-1]
        self.assertEqual((answered.path, answered.program, answered.caller), (GROUPS + "/discord:g%2F1", brought[-1].program, brought[-1].caller))
        self.assertEqual([(change.how, change.path) for change in answered.changed], [("changed", answered.path)])
        fields = [{name: value for name, value in self.content(path).items() if name not in ("group", "messages")} for path in (G, answered.path)]
        self.assertEqual(*fields)

    def test_the_platform_says_it_before_it_answers(self):
        self.begin()
        for program, kind, state in (("join", JOINED, "joined"), ("leave", NOT_JOINED, "not joined")) * 2:
            for answer in (SENT, NOT_SENT):
                with self.subTest(program, answer=answer):
                    self.is_in(kind=NOT_JOINED if program == "join" else JOINED) if self.names(GROUPS) else None
                    self.ask(program, group=HERE)
                    self.is_in(kind=kind)
                    self.assertEqual(self.state(), state)
                    self.became(answer, G)
                    self.assertEqual(self.state(), state)
                    self.refused(exchanged("group_chat", answer, object=G))  # nothing is asked any more
        self.is_in()
        self.ask("leave", group=HERE)
        self.is_in()  # as is known: it is in the group until it has left
        self.assertEqual(self.state(), "leaving")

    def test_the_name_of_a_group(self):
        self.assertEqual((group_name(HERE), group_name(THERE)), ("app:g1", "discord:g%2F1"))
        self.begin()
        for wrong in (None, "g1", {}, {"platform": "app"}, ADA, HERE | {"group": ""}, HERE | {"group": 1}, HERE | {"more": 1}):
            for program in ("join", "leave", "read", "send"):
                with self.subTest(wrong, program=program):
                    self.not_done(program, group=wrong, **({"content": {"text": "hi"}} if program == "send" else {}))


class MessageTests(GroupCase):
    def test_a_message_that_comes_in_is_created_by_the_group(self):
        self.begin(HERE)
        before = self.last()
        self.comes(ADA, "hi")
        app, groups, group = self.w.executions(before)
        self.assertEqual([(record.path, record.program) for record in (app, groups, group)],
                         [("/App", "receive"), (GROUPS, "receive"), (G, "receive")])
        self.assertEqual([[(change.how, change.path) for change in record.changed] for record in (app, groups, group)],
                         [[], [], [("changed", G), ("created", G + "/1")]])
        self.w.event_occurred(CLOCK_EVENT, 101)
        self.comes(BOB, "hello")
        self.assertEqual([[self.content(f"{G}/{number}")[name] for name in ("sender", "content", "time", "state")] for number in (1, 2)],
                         [[ADA, said("hi"), 100, "received"], [BOB, said("hello"), 101, "received"]])

    def test_a_message_in_a_group_that_is_not_known_or_not_joined(self):
        self.begin()
        before = self.last()
        self.comes(ADA, "one")  # before the platform says that the agent is in the group
        self.assertEqual([(record.path, record.program, [(change.how, change.path) for change in record.changed])
                          for record in self.w.executions(before)],
                         [("/App", "receive", []), (GROUPS, "receive", [("created", G)]), (G, "receive", [("changed", G), ("created", G + "/1")])])
        self.assertEqual(self.state(), "joined")
        self.is_in()
        self.assertEqual((self.state(), self.names(G)), ("joined", ["1"]))
        self.ask("leave", group=HERE)
        self.comes(ADA, "two")  # it is in the group until it has left
        self.assertEqual(self.state(), "leaving")
        self.not_done("send", group=HERE, content={"text": "hi"})
        self.became(SENT, G)
        self.assertEqual(self.state(), "not joined")
        self.comes(ADA, "three")
        self.assertEqual((self.state(), self.texts()), ("joined", (["one", "two", "three"], None)))
        self.ask("join", group=THERE)
        self.not_done("send", group=THERE, content={"text": "hi"})  # not yet

    def test_two_messages_are_sent_and_one_is_not_accepted(self):
        self.begin(HERE)
        self.sent.clear()
        paths = [self.say("one"), self.say("two")]
        self.assertEqual(paths, [G + "/1", G + "/2"])
        self.assertEqual(self.sent, [exchanged("group_chat", MESSAGE, content={"group": HERE, "message": said(text)}, object=path)
                                     for text, path in zip(("one", "two"), paths)])
        self.assertEqual([self.state(path) for path in paths], ["sending", "sending"])
        self.assertEqual(self.content(paths[0])["sender"], {"object": "/caller"})
        self.became(NOT_SENT, paths[1], "too long")
        self.assertEqual([self.state(path) for path in paths], ["sending", "not sent"])
        self.became(SENT, paths[0])
        self.assertEqual([self.state(path) for path in paths], ["sent", "not sent"])
        self.assertEqual(self.content(paths[1])["reason"], "too long")
        self.assertEqual((self.texts(), len(self.sent)), ((["one", "two"], None), 2))

    def test_the_group_chat_says_what_happened(self):
        self.begin()
        for happen, kind, path in ((self.is_in, "joined", G), (lambda: self.comes(ADA, "hi"), "message", G + "/1"),
                                   (lambda: self.became(SENT, self.say("one")), "sent", G + "/2"),
                                   (lambda: self.became(NOT_SENT, self.say("two"), "no"), "not sent", G + "/3"),
                                   (lambda: self.became(SENT, self.ask("leave", group=HERE)), "sent", G),
                                   (lambda: self.is_in(kind=NOT_JOINED), "not joined", G)):
            with self.subTest(kind, path=path):
                self.assertEqual(gave(self, "group_chat", happen), [{"kind": kind, "object": path}])
                self.content(path)

    def test_a_message_that_comes_in_twice_is_created_once(self):
        self.begin()
        hi = {"participant": ADA, "content": {"group": HERE, "message": {"text": "hi"}}}
        self.assertEqual(comes_twice(self, "group_chat", MESSAGE, **hi), G + "/1")
        self.assertEqual(comes_twice(self, "group_chat", MESSAGE, **hi | {"participant": BOB}), G + "/2")
        self.comes(ADA, "hi")
        self.comes(ADA, "hi")
        self.assertEqual(self.names(G), ["1", "2", "3", "4"])
        self.is_in(kind=NOT_JOINED)
        self.external("group_chat", MESSAGE, id="e1", **hi)  # it tells nothing of now
        self.assertEqual((self.state(), self.names(G)), ("not joined", ["1", "2", "3", "4"]))

    def test_messages_that_come_in_later_than_they_were_sent(self):
        self.begin()
        earlier = [{"participant": who, "id": id, "message": {"text": text}} for who, id, text in ((ADA, "e1", "one"), (BOB, "e2", "two"))]
        self.assertEqual(gave(self, "group_chat", lambda: self.external("group_chat", EARLIER, content={"group": HERE, "messages": earlier})),
                         [{"kind": "earlier messages", "object": G}])
        self.assertEqual([(own["sender"], own["content"], own["state"]) for own in (self.content(f"{G}/{number}") for number in self.names(G))],
                         [(ADA, said("one"), "received"), (BOB, said("two"), "received")])
        self.assertEqual(self.state(), "joined")
        # Each is the same event as when it comes by itself, whichever is first.
        self.external("group_chat", MESSAGE, id="e1", participant=ADA, content={"group": HERE, "message": {"text": "one"}})
        self.external("group_chat", MESSAGE, id="e3", participant=ADA, content={"group": HERE, "message": {"text": "three"}})
        self.external("group_chat", EARLIER, content={"group": HERE, "messages": [*earlier, earlier[0] | {"id": "e3"}]})
        self.assertEqual(self.texts(), (["one", "two", "three"], None))
        self.refused(exchanged("group_chat", EARLIER, content={"group": HERE, "messages": [earlier[0] | {"id": "e4"}, {"participant": ADA}]}))
        self.assertEqual(len(self.names(G)), 3)

    def test_what_the_platform_says_of_a_message_that_is_sent(self):
        self.begin(HERE)
        path = self.say("hello")
        self.external("group_chat", SENT, object=path, content={"message": {"id": "m1", "seq": 4}})
        self.assertEqual((self.state(path), self.content(path)["content"]), ("sent", said("hello", id="m1", seq=4)))

    def alike(self, *runs):
        """What each run executed, but for the words that are its own, is the same."""
        found = []
        for run, words in runs:
            before = self.last()
            run()
            told = str([(record.number - before, record.path, record.program, record.arguments, record.result, record.changed)
                        for record in self.w.executions(before)])
            for n, word in enumerate(words):
                self.assertIn(word, told)
                # Only where it stands by itself: the name of the folder of the test may hold the same letters.
                told = re.sub(rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])", f"WORD{n}", told)
            found.append(re.sub(r"key='\d+'", "key", told))
        for other in found[1:]:
            self.assertEqual(other, found[0])

    def test_groups_of_every_platform_are_handled_alike(self):
        self.begin()

        def run(group):
            path = self.ask("join", group=group)
            self.became(SENT, path)
            self.comes(ADA, "hi", group)
            self.became(SENT, self.say("hello", group))
            self.became(NOT_SENT, self.say("again", group), "no")
            self.ask("read", group=group)
            self.ask("leave", group=group)
            self.became(SENT, path)

        groups = [{"platform": "matrix", "group": "first"}, {"platform": "discord", "group": "second"}]
        self.alike(*((lambda group=group: run(group), group.values()) for group in groups))
        self.assertEqual(self.names(GROUPS), ["matrix:first", "discord:second"])

    def test_every_participant_is_handled_alike(self):
        # Two groups, so that both are the first to send a message in theirs.
        self.begin(HERE, {"platform": "app", "group": "g2"})
        self.alike(*((lambda who=who, group=group: self.comes({"platform": "app", "account": who}, "hi", {"platform": "app", "group": group}),
                      (who, group)) for who, group in (("the-owner", "g1"), ("an-agent", "g2"))))
        self.comes({"platform": "app", "account": "an-agent"}, "me too")
        self.assertEqual(self.texts(), (["hi", "me too"], None))
        self.assertIsNone(re.search(r"owner|master|principal|human|\bmain\b|\buser\b|主人|room|房间|presen|在场|seat|座位|discord|slack",
                                    SOURCE.read_text(encoding="utf-8"), re.IGNORECASE))

    def test_what_the_group_chat_does_not_know_is_refused(self):
        self.begin(HERE)
        self.comes(ADA, "hi")
        good = {"group": HERE, "message": {"text": "hi"}}
        for value in ({"component": "group_chat"}, exchanged("group_chat", "poke", participant=ADA, content=good),
                      exchanged("group_chat", MESSAGE, content=good), exchanged("group_chat", MESSAGE, participant=ADA),
                      exchanged("group_chat", MESSAGE, participant={"object": "/caller"}, content=good),
                      exchanged("group_chat", MESSAGE, participant=ADA, content={"text": "hi"}),
                      exchanged("group_chat", MESSAGE, participant=ADA, content={"group": HERE}),
                      exchanged("group_chat", MESSAGE, participant=ADA, content=good | {"message": {"text": 1}}),
                      exchanged("group_chat", MESSAGE, participant=ADA, content=good | {"group": ADA}),
                      exchanged("group_chat", MESSAGE, participant=ADA, content={"group": THERE, "message": {}}),
                      exchanged("group_chat", JOINED), exchanged("group_chat", JOINED, content={"group": "g1"}), exchanged("group_chat", NOT_JOINED),
                      exchanged("group_chat", NOT_JOINED, content={"group": THERE}),  # which was never known
                      exchanged("group_chat", JOIN, content={"group": THERE}), exchanged("group_chat", SENT),
                      exchanged("group_chat", SENT, object=G), exchanged("group_chat", SENT, object=G + "/1"),
                      exchanged("group_chat", SENT, object=G + "/2"), exchanged("group_chat", SENT, object=GROUPS),
                      exchanged("group_chat", SENT, object="/caller")):
            with self.subTest(value):
                self.refused(value)

    def test_the_world_is_opened_again(self):
        self.begin(HERE)
        self.ask("join", group=THERE)
        self.comes(ADA, "hi")
        self.became(SENT, self.say("hello"))
        self.became(NOT_SENT, self.say("no"), "why")
        self.say("lost")
        sent = len(self.sent)
        self.open()
        self.w.begin()
        self.assertEqual((self.state(), self.state(GROUPS + "/discord:g%2F1")), ("joined", "joining"))
        self.assertEqual([self.state(f"{G}/{name}") for name in self.names(G)], ["received", "sent", "not sent", "sending"])
        self.became(SENT, GROUPS + "/discord:g%2F1")
        self.comes(ADA, "back")
        self.assertEqual((self.texts(), len(self.sent)), ((["hi", "hello", "no", "lost", "back"], None), sent))


class PermissionTests(GroupCase):
    def test_only_the_app_hands_in_what_comes_from_outside(self):
        self.begin(HERE)
        self.comes(ADA, "hi")
        self.say("hello")
        content = {"text": "forged"}
        for path, program, given in (
                (GROUPS, "receive", exchanged("group_chat", MESSAGE, participant=ADA, content={"group": HERE, "message": content})),
                (G, "receive", {"content": content, "sender": ADA}), (G, "send", {"content": content, "sender": ADA}), (G, "join", {}),
                (G, "leave", {}), (G, "settle", {"state": SENT, "reason": None}), (G + "/2", "settle", {"state": SENT, "reason": None})):
            with self.subTest(f"{path} {program}"):
                still = self.disk()
                with self.assertRaisesRegex(WorldError, "does not let"):
                    self.ask(program, path, **given)
                self.assertEqual(self.disk(), still)

    def test_source_of_another_object_cannot_change_it(self):
        paths = (GROUPS, G, G + "/1")
        attempts = [text.replace("PATH", repr(path)) for path in paths for text in (
            "me.call(PATH, 'change', {'content': {}})", "me.call(PATH, 'remove')", "me.change(PATH, {})",
            "me.content(PATH)['state'] = 'sent'", "me.remove(PATH)", "me.create(PATH + '/9', {})", "me._world._change(PATH, {})",
            "for step in PATH.split('/')[1:]:\n    me.move(step)\nme.remove('1')")]
        other = self.add("other", {"programs": {f"p{n}": source(text) for n, text in enumerate(attempts)} | {
            "read": source(f"found = me.call({G!r}, 'read')\nfound['state'] = 'x'\nfound['messages'].clear()")}})
        self.begin(HERE)
        self.comes(ADA, "hi")
        contents = [self.content(path) for path in paths]
        for number, text in enumerate(attempts):
            still = self.disk()
            with self.subTest(text), self.assertRaises(WorldError):
                execute(self.w, other, f"p{number}")
            self.assertEqual(self.disk(), still)
        execute(self.w, other, "read")
        self.assertEqual([self.content(path) for path in paths], contents)


class ReadingTests(GroupCase):
    def test_messages_are_read_by_group_time_and_part(self):
        self.begin(HERE, THERE, time=0)
        for time, text in enumerate("abcdefg", 1):
            self.w.event_occurred(CLOCK_EVENT, time)
            self.comes(ADA, text) if time % 2 else self.say(text)
        self.comes(BOB, "x", THERE)
        self.assertEqual(self.texts(), (list("abcdefg"), None))
        self.assertEqual(self.texts(group=THERE), (["x"], None))
        self.assertEqual(self.texts(since=4), (list("efg"), None))
        self.assertEqual(self.texts(since=7), ([], None))
        self.assertEqual(self.texts(limit=3), (list("efg"), 5))
        self.assertEqual(self.texts(limit=3, before=5), (list("bcd"), 2))
        self.assertEqual(self.texts(limit=3, before=2), (["a"], None))
        self.assertEqual(self.texts(limit=2, since=4), (list("fg"), 6))
        self.assertEqual(self.ask("read", group=HERE, limit=1), {"state": "joined", "before": 7, "messages": [
            {"number": 7, "sender": ADA, "content": said("g"), "time": 7, "state": "received"}]})
        self.assertEqual(self.ask("read", group={"platform": "app", "group": "none"}), {"state": "not joined", "messages": [], "before": None})
        self.assertEqual(len(self.names(GROUPS)), 2)  # reading created nothing
        for wrong in ({"limit": 0}, {"limit": 101}, {"since": "4"}, {"before": 1.5}, {"after": 3}):
            with self.subTest(wrong):
                self.not_done("read", group=HERE, **wrong)

    def test_a_few_of_thousands_of_messages_are_read_without_the_others(self):
        self.begin(HERE)
        group, groups = self.w.resolve(G), self.w.resolve(GROUPS).id
        inside = SimpleNamespace(path=lambda: G, id=lambda path=None: group.id if path is None else groups)
        with mock.patch("os.fsync"), self.w._changing():
            self.store.change(group.key, self.w.content(group) | {"messages": 5000})
            for number in range(1, 5001):
                self.store.create(group.key, str(number), _message(
                    inside, {"sender": ADA, "content": said(str(number)), "time": 100 + number, "state": "received"}, []))
        read, content, before = [], self.store.content, self.last()
        with mock.patch.object(self.store, "content", lambda key: read.append(key) or content(key)), \
                mock.patch.object(self.store, "components", side_effect=AssertionError("read every message")):
            self.assertEqual(self.texts(limit=3), (["4998", "4999", "5000"], 4998))
            self.assertEqual(self.texts(limit=2, before=3), (["1", "2"], None))
            self.assertEqual(self.texts(since=5097), (["4998", "4999", "5000"], None))
            self.comes(ADA, "new")
        self.assertLess(len(set(read)), 20)
        self.assertLess(self.last() - before, 40)
        self.assertEqual(self.texts(limit=1), (["new"], 5001))


if __name__ == "__main__":
    unittest.main()
