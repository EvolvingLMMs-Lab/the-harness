"""The chat of the App (harness_agent.app.chat): one conversation with each participant, messages that come in and go out
as objects of the world, what may be called by whom, and reading a few of many messages."""

from __future__ import annotations

import ast
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.app import NOT_SENT, SENT, exchange, exchanged
from harness_agent.app.chat import CHANGED, KEPT, MESSAGE, READ_AT_MOST, _message
from harness_agent.world import CLOCK_EVENT, EXTERNAL_EVENT, Call, Event, WorldError
from said import said, words
from test_agent_app import AppCase
from test_world_objects import execute
from test_world_programs import CALL, source

ADA, BOB = {"platform": "mail", "account": "ada"}, {"platform": "mail", "account": "bob"}
APP = REPO / "packages" / "agent" / "harness_agent" / "app"


ABOUT = "/App/terminal"


def gave(case, component, happen):
    """What the program of a component that takes external events gave when this happened, without the participant (`test_agent_app_participants`)."""
    before = case.last()
    happen()
    return [record.result and {name: value for name, value in record.result.items() if name != "participant"} for record in case.w.executions(before)
            if record.path == f"/App/{component}" and record.program == "receive"]


def comes_twice(case, component, *shape, id="e1", **fields):
    """The path of what is created for an external event that comes in twice. What has another id, or none, is another event."""
    value = exchanged(component, *shape, id=id, **fields)

    def twice():
        for _ in range(2):
            case.w.event_occurred(EXTERNAL_EVENT, value)

    first, second = gave(case, component, twice)
    case.assertEqual(first, second)
    case.assertEqual(first["kind"], shape[0])
    case.content(first["object"])  # it is there
    return first["object"]


class ChatCase(AppCase):
    def setUp(self):
        super().setUp()
        self.agent = self.add("caller", {"programs": {"call": CALL}})  # what the Agent will be able to do, by an object of the test

    def begin(self, time=100):
        self.w.begin()
        self.w.event_occurred(CLOCK_EVENT, time)

    def comes(self, participant, text):
        self.external("chat", MESSAGE, participant=participant, content={"text": text})

    def ask(self, program, path="/App/chat", **given):
        return execute(self.w, self.agent, "call", {"path": path, "program": program, "with": given})

    def say(self, participant, text):
        return self.ask("send", participant=participant, content={"text": text})

    def states(self, path="/App/chat/mail:ada"):
        return [self.content(f"{path}/{name}")["state"] for name in self.names(path)]

    def texts(self, **asked):
        found = self.ask("read", **{"participant": ADA} | asked)
        return [words(message["content"]) for message in found["messages"]], found["before"]


class ChangedTests(ChatCase):
    """A message becomes another where it was said. It is the message itself that writes it down, and nobody is told of what is so already."""

    def change(self, path, participant=ADA, component="chat", **content):
        return gave(self, component, lambda: self.external(component, CHANGED, participant=participant, object=path, content=content))

    def test_it_is_edited_withdrawn_and_reacted_to(self):
        self.begin()
        self.comes(ADA, "tea at 4")
        path, before = "/App/chat/mail:ada/1", self.last()
        self.w.event_occurred(CLOCK_EVENT, 105)
        self.assertEqual(self.change(path, change="edited", text="tea at 5"), [{"kind": "changed", "object": path, "change": "edited"}])
        own = self.content(path)
        self.assertEqual((own["content"], own["edited"], own["time"], own["state"]), (said("tea at 5"), 105, 100, "received"))
        self.assertEqual([(one.path, one.program) for one in self.w.executions(before) if one.changed], [(path, "settle")])
        self.assertEqual(self.change(path, change="edited", text="tea at 5"), [None])
        for reaction, removed, there in (("👍", False, ["👍"]), ("🍵", False, ["👍", "🍵"]), ("👍", True, ["🍵"])):
            for again in (False, True):
                told = self.change(path, change="reaction", reaction=reaction, **({"removed": True} if removed else {}))
                self.assertEqual(told[0] is None, again)
            self.assertEqual(self.content(path)["reactions"], [{"participant": ADA, "reaction": one} for one in there])
        self.assertEqual(self.change(path, change="withdrawn"), [{"kind": "changed", "object": path, "change": "withdrawn"}])
        self.assertEqual(self.change(path, change="withdrawn"), [None])
        read = self.ask("read", participant=ADA)["messages"][0]
        self.assertEqual((read["withdrawn"], read["edited"], len(read["reactions"]), words(read["content"])), (105, 105, 1, "tea at 5"))
        mine = self.say(ADA, "fine")
        self.external("chat", SENT, object=mine, content={"message": {"id": "m9"}})
        self.assertEqual(self.content(mine)["content"], said("fine", id="m9"))
        self.change(mine, change="reaction", reaction="👍")
        self.assertEqual(self.content(mine)["reactions"], [{"participant": ADA, "reaction": "👍"}])

    def test_only_who_sent_it_edits_it_and_only_where_they_are(self):
        self.begin()
        self.comes(ADA, "hi")
        mine, path = self.say(ADA, "yes"), "/App/chat/mail:ada/1"
        for participant, object, content in (
                (BOB, path, {"change": "edited", "text": "no"}), (ADA, mine, {"change": "edited", "text": "no"}), (ADA, mine, {"change": "withdrawn"}),
                (BOB, path, {"change": "reaction", "reaction": "x"}), (None, path, {"change": "withdrawn"}), (ADA, path, {"change": "gone"}),
                (ADA, path, {"change": "edited"}), (ADA, path, {"change": "reaction", "reaction": ""}), (ADA, None, {"change": "withdrawn"}),
                (ADA, "/App/chat/mail:ada", {"change": "withdrawn"}), (ADA, "/caller", {"change": "withdrawn"})):
            with self.subTest(content, participant=participant, object=object):
                self.refused(exchanged("chat", CHANGED, participant=participant, object=object, content=content))


class TakenForAGroupTests(ChatCase):
    """A private conversation that an earlier App had in the group chat, as a group with one other in it."""

    ADA = {"platform": "slack", "account": "U2"}
    GROUP, OLD, NEW = {"platform": "slack", "group": "dm:U2"}, "/App/group_chat/slack:dm%3AU2", "/App/chat/slack:U2"

    def handed(self, number, chat="dm:U2"):
        return {"text": f"n{number}", "entry": {"type": "slack.message", "data": {"chat": chat, "message": f"m{number}"}}}

    def old(self, *numbers):
        for number in numbers:
            self.w.event_occurred(CLOCK_EVENT, self.w.time() + 1)
            self.external("group_chat", MESSAGE, participant=self.ADA, content={"group": self.GROUP, "message": self.handed(number)}, id=f"m{number}")

    def new(self, number):
        self.w.event_occurred(CLOCK_EVENT, self.w.time() + 1)
        self.external("chat", MESSAGE, participant=self.ADA, content=self.handed(number), id=f"m{number}")

    def there(self):
        return [words(message["content"]) for message in self.ask("read", participant=self.ADA, limit=READ_AT_MOST)["messages"]]

    def test_the_next_message_brings_what_was_said_before(self):
        self.begin()
        self.old(1, 2)
        answer = self.ask("send", "/App/group_chat", group=self.GROUP, content={"text": "yes", "about": 7})
        self.old(3)
        self.new(4)
        self.assertEqual(self.there(), ["n4"])  # one of them is being sent, and what becomes of it is told to the group
        self.external("group_chat", SENT, object=answer)
        before, still = self.last(), self.content(self.OLD)
        self.new(5)
        self.assertEqual(self.there(), ["n1", "n2", "yes", "n3", "n4", "n5"])
        self.assertEqual({one.path for one in self.w.executions(before, program="read")} & {self.OLD}, {self.OLD})
        self.assertEqual({change.path.rpartition("/")[0] for one in self.w.executions(before) for change in one.changed if change.how == "created"}, {self.NEW})
        read = self.ask("read", participant=self.ADA)["messages"]
        self.assertEqual([message["sender"] for message in read], [self.ADA, self.ADA, {"object": "/caller"}, *[self.ADA] * 3])
        self.assertEqual([message["state"] for message in read], ["received", "received", "sent", *["received"] * 3])
        self.assertEqual(self.content(self.OLD), still)
        self.open()  # the world is opened again
        for number in (6, 6, 2, 5):  # and the platform repeats what it had handed over
            self.new(number)
        self.assertEqual(self.there(), ["n1", "n2", "yes", "n3", "n4", "n5", "n6"])

    def test_more_than_are_read_at_once(self):
        self.begin()
        self.old(*range(READ_AT_MOST + 5))
        self.new(500)
        self.assertEqual((len(self.names(self.NEW)), self.there()[-2:]), (READ_AT_MOST + 6, [f"n{READ_AT_MOST + 4}", "n500"]))
        self.assertEqual(words(self.content(f"{self.NEW}/1")["content"]), "n0")

    def test_another_group_is_not_touched(self):
        self.begin()
        self.old(1)
        self.external("chat", MESSAGE, participant={"platform": "mail", "account": "U2"}, content=self.handed(4))
        self.external("chat", MESSAGE, participant=self.ADA, content=self.handed(5, "dm:other"))
        self.assertEqual((self.names("/App/chat/mail:U2"), self.there()), (["1"], ["n5"]))


class ReceivingTests(ChatCase):
    def test_a_message_that_comes_in_is_an_object_of_the_conversation(self):
        self.begin()
        before = self.last()
        self.comes(ADA, "hi")
        self.assertEqual((self.names("/App/chat"), self.names("/App/chat/mail:ada")), (["mail:ada"], ["1"]))
        found = self.content("/App/chat/mail:ada/1")
        self.assertEqual([found[name] for name in ("content", "sender", "time", "state")], [said("hi"), ADA, 100, "received"])
        app, chat, conversation = self.w.executions(before)
        self.assertEqual([(record.path, record.program) for record in (app, chat, conversation)],
                         [("/App", "receive"), ("/App/chat", "receive"), ("/App/chat/mail:ada", "receive")])
        self.assertEqual((app.cause, app.caller), (Event(EXTERNAL_EVENT), None))
        self.assertEqual(chat.cause, Call(app.number, app.object, "/App", "receive"))
        self.assertEqual(conversation.cause, Call(chat.number, chat.object, "/App/chat", "receive"))
        self.assertEqual([[(change.how, change.path) for change in record.changed] for record in (app, chat, conversation)],
                         [[], [("created", "/App/chat/mail:ada")],
                          [("changed", "/App/chat/mail:ada"), ("created", "/App/chat/mail:ada/1")]])

        self.w.event_occurred(CLOCK_EVENT, 101)
        self.comes(ADA, "again")
        self.comes(BOB, "hello")
        self.assertEqual(self.names("/App/chat"), ["mail:ada", "mail:bob"])
        self.assertEqual((self.names("/App/chat/mail:ada"), self.names("/App/chat/mail:bob")), (["1", "2"], ["1"]))
        self.assertEqual(self.content("/App/chat/mail:ada/2")["time"], 101)
        self.assertEqual(self.sent, [])

    def test_the_chat_says_what_happened(self):
        self.begin()
        self.assertEqual(gave(self, "chat", lambda: self.comes(ADA, "hi")), [{"kind": "message", "object": "/App/chat/mail:ada/1"}])
        one, two = self.say(ADA, "one"), self.say(ADA, "two")
        self.assertEqual(gave(self, "chat", lambda: self.external("chat", SENT, object=one)), [{"kind": "sent", "object": one}])
        self.assertEqual(gave(self, "chat", lambda: self.external("chat", NOT_SENT, object=two)), [{"kind": "not sent", "object": two}])
        self.assertEqual(self.ask("read", two)["state"], "not sent")

    def test_a_message_that_comes_in_twice_is_created_once(self):
        self.begin()
        hi = {"participant": ADA, "content": {"text": "hi"}}
        path = comes_twice(self, "chat", MESSAGE, **hi)
        self.assertEqual((path, self.names("/App/chat/mail:ada")), ("/App/chat/mail:ada/1", ["1"]))
        self.assertEqual(comes_twice(self, "chat", MESSAGE, id="e2", **hi), "/App/chat/mail:ada/2")
        self.assertEqual(comes_twice(self, "chat", MESSAGE, **hi | {"participant": BOB}), "/App/chat/mail:bob/1")
        self.comes(ADA, "hi")
        self.comes(ADA, "hi")
        self.assertEqual(self.names("/App/chat/mail:ada"), ["1", "2", "3", "4"])
        self.open()
        self.external("chat", MESSAGE, id="e1", **hi)
        self.assertEqual(self.names("/App/chat/mail:ada"), ["1", "2", "3", "4"])
        for wrong in ("", 7, ["e1"]):
            with self.subTest(wrong):
                self.refused(exchanged("chat", MESSAGE, id=wrong, **hi))

    def test_what_was_said_in_an_earlier_world(self):
        self.begin()
        self.comes(ADA, "now")
        kept = [{"sender": ADA, "content": {"text": "then"}, "time": 7, "state": "received",
                 "event": exchange.event_key({"kind": MESSAGE, "participant": ADA, "id": "e1"})},
                {"sender": {"object": "/caller"}, "content": {"text": "too"}, "time": 8, "state": "not sent", "reason": "offline"}]
        happened = gave(self, "chat", lambda: self.external("chat", KEPT, content={"conversations": [{"participant": ADA, "messages": kept[::-1]}]}))
        self.assertEqual(happened, [{"kind": "kept", "object": "/App/chat"}])
        self.assertEqual((self.texts()[0], self.states(), self.sent), (["then", "too", "now"], ["received", "received", "not sent"], []))
        self.assertEqual([self.content(f"/App/chat/mail:ada/{number}")["time"] for number in (1, 2, 3)], [100, 7, 8])
        self.external("chat", MESSAGE, participant=ADA, content={"text": "then"}, id="e1")  # it came before
        self.assertEqual(len(self.names("/App/chat/mail:ada")), 3)
        self.refused(exchanged("chat", KEPT, participant=ADA, content={"conversations": [{"participant": BOB, "messages": kept}]}))

    def test_what_is_remembered_of_events_is_of_a_limited_size(self):
        self.begin()
        path, sizes = "/App/chat/mail:ada", []
        with mock.patch.object(exchange, "EVENTS_KEPT", 3):
            for number in range(1, 9):
                self.external("chat", MESSAGE, participant=ADA, content={"text": "hi"}, id=str(number) * 100 * number)
                sizes.append(len(str(self.content(path))))
            self.assertEqual([name for _, name in self.content(path)["events"]], ["6", "7", "8"])
            self.assertEqual(len(set(sizes[2:])), 1, sizes)
            comes_twice(self, "chat", MESSAGE, participant=ADA, content={"text": "hi"}, id="6" * 600)
        self.assertEqual(len(self.names(path)), 8)

    def test_every_participant_is_handled_alike(self):
        self.begin()
        runs = []
        for participant in ({"platform": "app", "account": "owner"}, {"platform": "app", "account": "agent"}):
            before = self.last()
            self.comes(participant, "hi")
            told = str([(record.number - before, record.path, record.program, record.arguments, record.result, record.changed)
                        for record in self.w.executions(before)])
            runs.append(re.sub(r"key='\d+'", "key", told.replace(participant["account"], "WHO")))
        self.assertEqual(*runs)
        self.assertIn("WHO", runs[0])

    def test_the_source_knows_no_special_participant(self):
        for file in sorted(APP.glob("*.py")):
            text = file.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"owner|master|principal|human|\bmain\b|\buser\b|主人", text, re.IGNORECASE), file.name)
            ast.parse(text)

    def test_another_object_that_waits_finds_the_message_there(self):
        other = self.add("other", {"startup": "go", "programs": {
            "go": source("me.wait('external event', 'look')"),
            "look": source("me.change(me.content() | {'found': me.call(a['value']['object'], 'read')['content']})")}})
        self.begin()
        before = self.last()
        self.comes(ADA, "hi")
        self.assertEqual(self.w.content(other)["found"], said("hi"))
        self.assertEqual([path for path, _ in self.steps(before)],
                         ["/App", "/App/chat", "/App/chat/mail:ada", "/other", "/App/chat/mail:ada/1"])

    def test_what_the_chat_does_not_know_is_refused(self):
        self.begin()
        self.comes(ADA, "hi")
        text = {"text": "hi"}
        for value in (exchanged("chat", "poke", participant=ADA), exchanged("chat", MESSAGE, content=text), {"component": "chat"},
                      exchanged("chat", MESSAGE, participant=BOB), exchanged("chat", MESSAGE, participant=BOB, content={"text": 1}),
                      exchanged("chat", MESSAGE, participant={"platform": "mail", "account": ""}, content=text),
                      exchanged("chat", SENT, object="/App/chat/mail:ada/2"), exchanged("chat", SENT, object="/caller"),
                      exchanged("chat", SENT, object="/App/chat/mail:ada"), exchanged("chat", SENT),
                      exchanged("chat", SENT, object="/App/chat/mail:ada/1")):  # which came in
            with self.subTest(value):
                self.refused(value)

    def test_the_world_is_opened_again(self):
        self.begin()
        self.comes(ADA, "hi")
        self.say(ADA, "hello")
        self.say(ADA, "lost")
        self.external("chat", SENT, object="/App/chat/mail:ada/2")
        self.open()
        self.w.begin()
        self.assertEqual(self.states(), ["received", "sent", "sending"])
        self.w.event_occurred(CLOCK_EVENT, 10 ** 6)
        self.comes(ADA, "back")
        self.assertEqual(self.names("/App/chat"), ["mail:ada"])
        self.assertEqual(self.texts(), (["hi", "hello", "lost", "back"], None))
        self.assertEqual(len(self.sent), 2)  # none is sent again


class SendingTests(ChatCase):
    def test_three_messages_are_sent_and_one_is_not_accepted(self):
        seen = []

        def send(number, value):
            self.sent.append(value)
            seen.append((self.states(), self.last()))

        self.open(send)
        self.begin()
        before = self.last()
        paths = [self.say(ADA, text) for text in ("one", "two", "three")]
        self.assertEqual(paths, [f"/App/chat/mail:ada/{number}" for number in (1, 2, 3)])
        self.assertEqual(self.sent, [{"component": "chat", "kind": "message", "participant": ADA, "content": said(text), "object": path}
                                     for text, path in zip(("one", "two", "three"), paths)])
        self.assertEqual([states for states, _ in seen], [["sending"] * count for count in (1, 2, 3)])
        self.assertEqual([number - before for _, number in seen], [3, 6, 9])  # each after its own execution, recorded
        self.assertEqual(self.content(paths[0])["sender"], {"object": "/caller"})

        before = self.last()
        self.external("chat", SENT, object=paths[0])
        self.assertEqual(self.steps(before), [("/App", "receive"), ("/App/chat", "receive"), (paths[0], "settle")])
        self.external("chat", NOT_SENT, object=paths[1], content={"reason": "no such account"})
        self.assertEqual(self.states(), ["sent", "not sent", "sending"])
        self.external("chat", SENT, object=paths[2])
        self.assertEqual(self.states(), ["sent", "not sent", "sent"])
        self.assertEqual(self.content(paths[1])["reason"], "no such account")
        self.assertEqual(self.texts(), (["one", "two", "three"], None))
        self.assertEqual(len(self.sent), 3)

    def test_what_became_of_a_message_can_come_while_it_is_handed_over(self):
        self.open(lambda number, value: self.external("chat", SENT, object=value["object"]))
        self.begin()
        self.say(BOB, "hi")
        self.assertEqual(self.states("/App/chat/mail:bob"), ["sent"])

    def test_a_message_that_is_not_right_is_not_sent(self):
        self.begin()
        for given in ({"participant": ADA}, {"participant": ADA, "content": 7}, {"participant": ADA, "content": [{"type": "text"}]}, {"participant": ADA, "content": {}},
                      {"participant": "ada", "content": {"text": "hi"}}, {"content": {"text": "hi"}}):
            still = self.disk()
            with self.subTest(given), self.assertRaises(WorldError):
                self.ask("send", **given)
            self.assertEqual((self.disk(), self.sent), (still, []))


class PermissionTests(ChatCase):
    def test_only_the_programs_of_the_chat_change_it(self):
        self.begin()
        self.comes(ADA, "hi")
        self.say(ADA, "hello")
        chat, conversation, message = "/App/chat", "/App/chat/mail:ada", "/App/chat/mail:ada/2"
        value = exchanged("chat", MESSAGE, participant=ADA, content={"text": "forged"})
        for path, program, given in (
                ("/App", "receive", {"event": EXTERNAL_EVENT, "value": value}), ("/App", "start", {}), (chat, "receive", value),
                (conversation, "receive", {"content": {"text": "forged"}}),
                (conversation, "send", {"content": {"text": "forged"}, "sender": ADA}),
                (message, "settle", {"state": "sent", "reason": None})):
            still = self.disk()
            with self.subTest(f"{path} {program}"), self.assertRaisesRegex(WorldError, "does not let"):
                execute(self.w, self.agent, "call", {"path": path, "program": program, "with": given})
            self.assertEqual(self.disk(), still)

    def test_source_of_another_object_cannot_change_it(self):
        paths = ("/App/chat", "/App/chat/mail:ada", "/App/chat/mail:ada/1")
        attempts = [text.replace("PATH", repr(path)) for path in paths for text in (
            "me.call(PATH, 'change', {'content': {}})", "me.call(PATH, 'create', {'name': 'x'})", "me.call(PATH, 'remove')",
            "me.change(PATH, {})", "me.content(PATH)['state'] = 'sent'", "me.remove(PATH)", "me.create(PATH + '/9', {})",
            "me.create_at_top_level(PATH[1:] + '/9', {})", "me.wait('external event', PATH)", "me.send({'component': 'chat'})",
            "me._world._change(PATH, {})", "me.id(PATH).change({})", "me.programs(PATH)[0](me, {})",
            "for step in PATH.split('/')[1:]:\n    me.move(step)\nme.remove('1')")]
        attempts += ["me.remove('App')", "me.create_at_top_level('App', {})", "me.remove('../App')"]
        silent = ["me.call('/App/chat/mail:ada/1', 'read')['state'] = 'sent'",
                  "me.call('/App/chat', 'read', {'participant': {'platform': 'mail', 'account': 'ada'}})['messages'].clear()"]
        other = self.add("other", {"programs": {f"p{n}": source(text) for n, text in enumerate(attempts + silent)}})
        self.begin()
        self.comes(ADA, "hi")
        contents = [self.content(path) for path in paths]
        for number, text in enumerate(attempts):
            still = self.disk()
            with self.subTest(text), self.assertRaises(WorldError):
                execute(self.w, other, f"p{number}")
            self.assertEqual(self.disk(), still)
        for number in range(len(attempts), len(attempts + silent)):
            execute(self.w, other, f"p{number}")
        self.assertEqual([self.content(path) for path in paths], contents)
        self.assertEqual((self.names("/App/chat"), self.names("/App/chat/mail:ada"), self.sent), (["mail:ada"], ["1"], []))


class AboutTests(ChatCase):
    def links(self):
        return {name: dict(self.w.links(self.w.resolve(f"/App/chat/mail:ada/{name}"))) for name in self.names("/App/chat/mail:ada")}

    def test_a_message_about_an_object_has_a_link_to_it(self):
        self.begin()
        about = self.w.resolve(ABOUT)
        self.external("chat", MESSAGE, participant=ADA, content={"text": "in", "about": ABOUT})
        self.assertEqual(self.ask("send", participant=ADA, content={"text": "out", "about": "/App/./terminal", "more": 1}), "/App/chat/mail:ada/2")
        self.comes(ADA, "of nothing")
        self.assertEqual(self.links(), {"1": {"about": about}, "2": {"about": about}, "3": {}})
        self.assertEqual([one["content"] for one in self.ask("read", participant=ADA)["messages"]],
                         [said("in", about=ABOUT), said("out", about=ABOUT, more=1), said("of nothing")])
        self.assertEqual(self.sent[-1]["content"], said("out", more=1))
        self.assertEqual([one.path.rpartition("/")[2] for one in self.w.executions() if one.program == "point" and "/chat/" in one.path], ["1", "2"])
        self.assertEqual(sorted(name for name, _ in self.w.linked(self.w.resolve("/App/chat/mail:ada"))), ["1", "2"])
        self.open()
        self.assertEqual(self.links(), {"1": {"about": about}, "2": {"about": about}, "3": {}})

    def test_what_is_not_there_is_refused(self):
        self.begin()
        self.comes(ADA, "hi")
        for about in ("/App/none", "terminal", "/", "", 1, None):
            with self.subTest(about):
                self.refused(exchanged("chat", MESSAGE, participant=ADA, content={"text": "x", "about": about}))
                with self.assertRaises(WorldError):
                    self.ask("send", participant=ADA, content={"text": "x", "about": about})
        with self.assertRaisesRegex(WorldError, "does not let"):
            self.external("chat", MESSAGE, participant=ADA, content={"text": "x", "about": ABOUT})
            self.ask("point", "/App/chat/mail:ada/2", id="1")

    def test_messages_of_an_earlier_world(self):
        self.begin()
        messages = [{"sender": ADA, "content": {"text": str(about), "about": about}, "time": 1, "state": "received"} for about in (ABOUT, "/gone")]
        self.external("chat", KEPT, content={"conversations": [{"participant": ADA, "messages": messages}]})
        self.assertEqual(self.links(), {"1": {"about": self.w.resolve(ABOUT)}, "2": {}})
        self.assertEqual(self.content("/App/chat/mail:ada/2/about")["link"], "/gone")


class ReadingTests(ChatCase):
    def test_messages_are_read_by_participant_time_and_part(self):
        self.begin()
        for time, text in enumerate("abcdefg", 1):
            self.w.event_occurred(CLOCK_EVENT, time)
            self.comes(ADA, text) if time % 2 else self.say(ADA, text)
        self.comes(BOB, "x")
        self.assertEqual(self.texts(), (list("abcdefg"), None))
        self.assertEqual(self.texts(participant=BOB), (["x"], None))
        self.assertEqual(self.texts(participant=ADA | {"account": "eve"}), ([], None))
        self.assertEqual(self.names("/App/chat"), ["mail:ada", "mail:bob"])  # reading created nothing
        self.assertEqual(self.texts(since=4), (list("efg"), None))
        self.assertEqual(self.texts(since=7), ([], None))
        self.assertEqual(self.texts(limit=3), (list("efg"), 5))
        self.assertEqual(self.texts(limit=3, before=5), (list("bcd"), 2))
        self.assertEqual(self.texts(limit=3, before=2), (["a"], None))
        self.assertEqual(self.texts(limit=2, since=4), (list("fg"), 6))
        self.assertEqual(self.texts(limit=2, since=4, before=6), (["e"], None))
        self.assertEqual(self.texts(limit=3, since=4), (list("efg"), None))
        message = self.ask("read", participant=ADA, limit=1)["messages"][0]
        self.assertEqual(message, {"number": 7, "sender": ADA, "content": said("g"), "time": 7, "state": "received"})
        self.assertEqual(self.ask("read", "/App/chat/mail:ada", limit=1)["messages"], [message])
        for wrong in ({"limit": 0}, {"limit": 101}, {"limit": True}, {"since": "4"}, {"before": 1.5}, {"after": 3}):
            with self.subTest(wrong), self.assertRaises(WorldError):
                self.texts(**wrong)

    def test_a_few_of_thousands_of_messages_are_read_without_the_others(self):
        self.begin()
        self.comes(ADA, "1")
        conversation, chat = self.w.resolve("/App/chat/mail:ada"), self.w.resolve("/App/chat").id
        with mock.patch("os.fsync"), self.w._changing():
            self.store.change(conversation.key, self.w.content(conversation) | {"messages": 5000})
            for number in range(2, 5001):
                self.store.create(conversation.key, str(number), _message(
                    {"sender": ADA, "content": said(str(number)), "time": 100 + number, "state": "received"}, chat, conversation.id, []))
        read, content, before = [], self.store.content, self.last()
        with mock.patch.object(self.store, "content", lambda key: read.append(key) or content(key)), \
                mock.patch.object(self.store, "components", side_effect=AssertionError("read every message")):
            self.assertEqual(self.texts(limit=5), (["4996", "4997", "4998", "4999", "5000"], 4996))
            self.assertEqual(self.texts(limit=2, before=3), (["1", "2"], None))
            self.assertEqual(self.texts(since=5097), (["4998", "4999", "5000"], None))
            self.comes(ADA, "new")
            self.assertLess(len(set(read)), 20)
            self.assertLess(self.last() - before, 40)
            again = exchanged("chat", MESSAGE, participant=ADA, content={"text": "once"}, id="e1")
            self.w.event_occurred(EXTERNAL_EVENT, again)
            read.clear()
            self.assertEqual(gave(self, "chat", lambda: self.w.event_occurred(EXTERNAL_EVENT, again)),
                             [{"kind": MESSAGE, "object": "/App/chat/mail:ada/5002"}])
            self.assertLess(len(read), 40)
            self.assertLessEqual(len(set(read)), 4)
        self.assertEqual(self.texts(limit=2), (["new", "once"], 5001))
        self.assertIsNone(self.w._component(conversation, "5003"))

    def test_a_message_has_the_time_the_clock_showed_when_it_came(self):
        self.w.begin()
        self.world_clock.now = 3
        self.comes(ADA, "early")
        self.world_clock.now = 5
        self.comes(ADA, "late")
        self.assertEqual((self.texts(), self.texts(since=4)), ((["early", "late"], None), (["late"], None)))
        self.assertEqual(self.content("/App/chat/mail:ada/1")["time"], 3)


if __name__ == "__main__":
    unittest.main()
