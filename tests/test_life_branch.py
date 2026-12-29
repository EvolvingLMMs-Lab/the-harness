"""The person branches from a message of a conversation with an agent: what they and the model read in it, where what is said goes, and that nothing else is changed by it.
The model is a `StandIn`; the lives, the service and the routes are the real ones."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import threading
import unittest

from test_life_agent import AgentCase  # first: it finds the packages
from test_life_chat import AGENT, PERSON, on_host
from test_life_world import until

from harness.sdk import Problem
from harness_agent.agent import Reply
from harness_agent.app.component import ANYONE, only
from harness_agent.places.chats import MAIN
from harness_agent.runtime.world_exchange import USER
from test_world_agent_wake import calls_in, cause_in
from world_entries import asked

HERE = f"/App/{PERSON}"
CONVERSATION = "What the program `read` of "


class BranchCase(AgentCase):
    def talked(self, *pairs):
        """The person and the Agent said these one after another."""
        for mine, its in pairs:
            self.say(mine)
            self.settled_message(self.ada, self.send(self.ada, USER, its))
        self.settled(self.ada)

    def shown(self, chat=MAIN, **asked):
        return [row["text"] for row in self.ask("chat", chat=chat, **asked)["records"]]

    def messages(self, path=HERE):
        return {name: self.content(self.ada, f"{path}/{name}") for name in self.names(self.ada, path) if name.isdecimal()}

    def rows(self):
        return {row["chat"]: row for row in self.ask("chats")["chats"]}

    def path(self, chat):
        return self.ada.world_chat.path(chat)


class BranchTests(BranchCase):
    def test_from_an_answer_of_the_agent(self):
        self.talked(("one", "two"), ("three", "four"), ("five", "six"))
        before, conversation, objects = self.messages(), self.content(self.ada, HERE), self.names(self.ada, "/App/chat")
        ticks = len(self.records(self.ada, program="tick"))
        draft = f"branch:{HERE}/4"
        page = self.ask("chat", chat=draft)
        self.assertEqual([row["text"] for row in page["records"]], ["one", "two", "three", "four"])
        self.assertEqual((page["meta"]["kind"], page["meta"]["branched"]), ("branch", {"chat": MAIN, "title": "Main conversation", "seq": 4, "after": 4}))
        self.assertEqual((page["meta"]["unread"], page["waiting"], page["busy"]), (0, [], False))
        self.settled(self.ada)  # what was looked at and not said is nowhere
        self.assertEqual((self.names(self.ada, "/App/chat"), len(self.records(self.ada, program="tick"))), (objects, ticks))

        said = self.say("instead", chat=draft, client_id="b1")
        branch = said["chat"]
        self.assertEqual(said["message_id"], f"{self.path(branch)}/1")
        self.settled(self.ada)
        self.assertEqual(self.say("instead", chat=draft, client_id="b1"), said)  # sent once more
        self.assertEqual([one.arguments["events"][0]["event"] for one in self.records(self.ada, program="tick")[ticks:]].count("external event"), 2)
        self.assertEqual((self.messages(), self.content(self.ada, HERE)), (before, conversation))
        self.assertEqual((self.shown(branch), self.shown()), (["one", "two", "three", "four", "instead"], ["one", "two", "three", "four", "five", "six"]))
        self.assertEqual([(row["seq"], row["id"]) for row in self.ask("chat", chat=branch, after=["3"])["records"]], [(4, f"{HERE}/4"), (5, said["message_id"])])
        self.assertEqual(self.ask("chat")["meta"]["branches"], [{"chat": branch, "title": "instead", "id": f"{HERE}/4", "seq": 4}])

        self.say("seven")
        self.say("more", chat=branch)
        self.assertEqual((self.shown()[-1], self.shown(branch)[-2:]), ("seven", ["instead", "more"]))
        self.assertEqual(self.shown(branch, limit=["2"], before=["6"]), ["four", "instead"])
        self.assertEqual({chat: row["branched"]["chat"] for chat, row in self.rows().items() if "branched" in row}, {branch: MAIN})

    def test_from_a_message_of_the_person(self):
        kept = self.ask("attach", name="shot.png", type="image/png", data="iVBORw==")
        self.talked(("one", "two"))
        self.ask("say", content=[{"type": "text", "text": "look"}, {"type": "resource_link", "uri": kept["uri"], "name": "shot.png"}])
        own = self.messages()["3"]
        draft = f"branch:{HERE}/3"
        page = self.ask("chat", chat=draft)
        self.assertEqual(([row["text"] for row in page["records"]], page["meta"]["branched"]["seq"], page["meta"]["branched"]["after"]), (["one", "two"], 3, 2))
        [row] = [row for row in self.ask("chat")["records"] if row["seq"] == 3]  # what the frontend puts into the field again
        self.assertEqual((row["text"], row["files"][0]["id"]), ("look", kept["id"]))
        file = {"type": "resource_link", "uri": f"attachment:{row['files'][0]['id']}", "name": "shot.png"}
        branch = self.ask("say", chat=draft, content=[{"type": "text", "text": "look closer"}, file])["chat"]
        self.assertEqual(self.shown(branch), ["one", "two", "look closer"])
        self.assertEqual(self.ask("chat", chat=branch)["records"][-1]["files"], row["files"])
        self.assertEqual((self.messages()["3"], self.shown()), (own, ["one", "two", "look"]))
        self.assertEqual(self.ask("chat")["meta"]["branches"][0]["seq"], 3)

    def test_what_is_no_message_of_a_conversation_with_the_person(self):
        self.talked(("one", "two"))
        self.send(self.ada, "bo", "to bo")
        for wrong in (f"branch:{HERE}/9", f"branch:{HERE}", "branch:/App/chat/harness:bo/1", "branch:", "branch:/Agent", "c-none"):
            with self.subTest(wrong):
                for route in ("say", "dialogue", "chat"):
                    with self.assertRaises(Problem):
                        self.ask(route, text="hi", chat=wrong)

    def test_a_branch_of_a_branch_and_the_world_is_opened_again(self):
        self.talked(("one", "two"), ("three", "four"))
        first = self.say("a", chat=f"branch:{HERE}/2")["chat"]
        self.call(self.ada, self.path(first), "send", content={"text": "b"})
        second = self.say("c", chat=f"branch:{self.path(first)}/2")["chat"]
        self.say("d", chat=first)
        self.settled(self.ada)
        for _ in range(2):
            self.assertEqual((self.shown(), self.shown(first), self.shown(second)), (["one", "two", "three", "four"], ["one", "two", "a", "b", "d"], ["one", "two", "a", "b", "c"]))
            self.assertEqual(self.ask("chat", chat=second)["meta"]["branched"], {"chat": first, "title": "a", "seq": 4, "after": 4})
            self.assertEqual([(one["chat"], one["seq"]) for one in self.ask("chat", chat=second)["meta"]["branches"]], [(first, 2)])
            self.assertEqual([(one["chat"], one["seq"]) for one in self.ask("chat", chat=first)["meta"]["branches"]], [(second, 4)])
            self.service.close_life("ada")
            self.ada = self.service.life("ada")

    def test_unread_and_found(self):
        [bo] = set(self.rows()) - {MAIN}  # the conversation with the other agent
        self.talked(("where is it", "in the hall"))
        self.ask("opened")
        branch = self.say("the umbrella", chat=f"branch:{HERE}/2")["chat"]
        self.assertEqual({chat: row["unread"] for chat, row in self.rows().items()}, {MAIN: 0, branch: 0, bo: 0})
        self.settled_message(self.ada, self.call(self.ada, self.path(branch), "send", content="behind the hall door"))
        self.assertEqual({chat: row["unread"] for chat, row in self.rows().items()}, {MAIN: 0, branch: 1, bo: 0})
        self.assertEqual(self.ask("chat", chat=branch)["meta"]["last_unread_seq"], 4)
        self.assertEqual([(hit["chat"], hit["seq"]) for hit in self.ask("find", q="hall")["messages"]], [(branch, 4), (MAIN, 2)])
        self.ask("opened", chat=branch, through=2)
        self.assertEqual(self.rows()[branch]["unread"], 1)
        self.ask("opened", chat=branch, through=4)
        self.assertEqual(self.rows()[branch]["unread"], 0)

    def test_its_name_and_whether_it_is_shown(self):
        self.talked(("one", "two"))
        branch = self.say("  a long\n story ", chat=f"branch:{HERE}/2")["chat"]
        self.assertEqual(self.rows()[branch]["title"], "a long story")
        self.ask("chats", action="rename", chat=branch, title="Tea")
        self.ask("chats", action="hide", chat=branch)
        self.settled(self.ada)
        self.service.close_life("ada")
        self.ada = self.service.life("ada")
        self.assertEqual((self.rows()[branch]["title"], self.rows()[branch].get("hidden")), ("Tea", True))
        self.call(self.ada, self.path(branch), "send", content="news")
        self.assertNotIn("hidden", self.rows()[branch])
        self.ask("opened", chat=branch)
        self.assertNotIn("hidden", self.rows()[branch])
        self.ask("chats", action="rename", chat=branch, title="")
        self.assertEqual(self.rows()[branch]["title"], "a long story")
        for chat_ in (MAIN, "c-none"):
            with self.assertRaises(Problem):
                self.ask("chats", action="hide", chat=chat_)

    def test_the_work_directory_stays_as_it_is(self):
        folder, storage = self.ada.identity.world_directory, self.ada.identity.world_storage
        (folder / "a.py").write_bytes(b"print(1)\n")
        files = lambda: {str(file.relative_to(folder)): hashlib.sha256(file.read_bytes()).hexdigest() for file in folder.rglob("*")
                         if file.is_file() and storage not in file.parents}  # noqa: E731
        self.talked(("one", "two"))
        before = files()
        self.say("instead", chat=f"branch:{HERE}/2")
        self.settled(self.ada)
        self.assertEqual(files(), before)
        # Taking back what was done to a file is one more thing that is done: the Agent does it, and its memory has it.
        calls = [asked("/a.py", "write", text="print(0)\n")]
        self.ada.given_ask.answer = lambda context, *_: Reply([calls.pop()] if calls and "external event chat/message" in cause_in(context) else [])
        branch = next(chat for chat in self.rows() if chat != MAIN)
        self.say("back as it was", chat=branch)
        self.settled(self.ada)
        self.assertEqual((folder / "a.py").read_bytes().replace(b"\r\n", b"\n"), b"print(0)\n")
        records = [self.content(self.ada, f"/Agent/memory/{name}") for name in self.names(self.ada, "/Agent/memory")]
        self.assertTrue(any("/a.py" in json.dumps(one) and "back as it was" in json.dumps(one) for one in records))


class ModelTests(BranchCase):
    def answer_where_it_came(self, *, before=None):
        """The model answers each message by the program `send` of the conversation it is in, which it finds in what it is given. Gives the contexts of these wakes."""
        seen = []

        def answer(context, _call, stopped):
            cause = cause_in(context)
            if "external event chat/message" not in cause or calls_in(context):
                return Reply()
            path = cause.split("external event chat/message, about ")[1].split(",")[0].rpartition("/")[0]
            seen.append((path, context))
            if before is not None:
                before(path, stopped)
            return Reply([asked(path, "send", content=f"answer in {'the main one' if path == HERE else 'the branch'}")])

        self.ada.given_ask.answer = answer
        return seen

    @staticmethod
    def said_there(context, path):
        """What the context has of the conversation, and what it says of its programs."""
        texts = [entry["text"] for entry in context if entry["from"] == "node" and "text" in entry]
        return next(text for text in texts if text.startswith(f"{CONVERSATION}{path} gives")), next(text for text in texts if text.startswith("Programs of objects"))

    def test_what_it_is_given_and_where_its_answer_is(self):
        self.talked(("the red one", "it is red"), ("and later", "it is over there"))
        seen = self.answer_where_it_came()
        branch = self.say("the blue one", chat=f"branch:{HERE}/2")["chat"]
        self.settled(self.ada)
        [(path, context)] = seen
        self.assertEqual(path, self.path(branch))
        there, programs = self.said_there(context, path)
        for text, is_in in (("the red one", True), ("it is red", True), ("the blue one", True), ("and later", False), ("it is over there", False)):
            self.assertEqual(text in there, is_in, text)
        self.assertIn(f'"branched_from": {{"message": "{HERE}/2", "time": ', there)
        self.assertIn('"send": "send(content)', programs[programs.index(json.dumps(path)):])
        self.assertEqual((self.shown(branch)[-2:], len(self.shown())), (["the blue one", "answer in the branch"], 4))
        # What the Agent did in the other conversation is in its memory all the same.
        self.assertIn("and later", json.dumps([entry for entry in context if entry.get("kind") == "records"]))
        self.call(self.ada, "/App/chat", "send", participant=on_host(USER), content="by itself")
        self.assertEqual((self.shown()[-1], self.shown(branch)[-1]), ("by itself", "answer in the branch"))

    def test_what_goes_on_in_the_other_one_goes_on_there(self):
        self.talked(("one", "two"))
        go, begun = threading.Event(), threading.Event()
        self.addCleanup(go.set)

        def wait(path, _stopped):
            if path == HERE:
                begun.set()
                go.wait(20)

        self.answer_where_it_came(before=wait)
        self.say("three")
        self.assertTrue(begun.wait(20))
        branch = self.say("instead", chat=f"branch:{HERE}/2")["chat"]
        self.assertTrue(until(lambda: self.shown(branch)[-1] == "answer in the branch"))
        self.assertTrue(until(lambda: self.ada.busy == [MAIN]))
        go.set()
        self.settled(self.ada)
        self.assertEqual((self.shown()[-2:], self.shown(branch)), (["three", "answer in the main one"], ["one", "two", "instead", "answer in the branch"]))

    def test_one_of_them_is_stopped(self):
        self.talked(("one", "two"))
        begun = []
        self.answer_where_it_came(before=lambda path, stopped: (begun.append(path), stopped.wait(20)))
        self.say("three")
        branch = self.say("instead", chat=f"branch:{HERE}/2")["chat"]
        self.assertTrue(until(lambda: len(begun) == 2))
        self.assertTrue(self.ask("stop", chat=branch)["stopped"])
        self.assertTrue(until(lambda: self.ada.busy == [MAIN]))
        self.ask("stop")

    def test_the_command_line_waits_for_the_answer_there(self):
        self.talked(("one", "two"))
        self.answer_where_it_came()
        found = self.ask("dialogue", text="instead", chat=f"branch:{HERE}/2")
        self.assertEqual((found["answer"], self.shown(found["session"])), ("answer in the branch", ["one", "two", "instead", "answer in the branch"]))


class StoppedTests(BranchCase):
    def test_a_title_that_is_too_long_is_not_cut(self):
        self.talked(("one", "two"))
        branch = self.say("tea", chat=f"branch:{HERE}/2")["chat"]
        self.ask("chats", action="rename", chat=branch, title="x" * 80)
        with self.assertRaises(Problem) as refused:
            self.ask("chats", action="rename", chat=branch, title="x" * 80 + " / KEEP")
        self.assertEqual(refused.exception.code, "too_long")
        self.assertIn("a title is at most 80 characters, and this one is 87", str(refused.exception))
        self.assertEqual(self.rows()[branch]["title"], "x" * 80)

    def test_one_that_is_not_shown_is_shown_again_when_the_person_says_something_in_it(self):
        self.talked(("one", "two"))
        first, second = (self.say(text, chat=f"branch:{HERE}/2")["chat"] for text in ("tea", "coffee"))
        self.settled(self.ada)
        for chat in (first, second):
            self.ask("opened", chat=chat)
            self.ask("chats", action="hide", chat=chat)
        self.assertEqual([self.rows()[chat].get("hidden") for chat in (first, second)], [True, True])
        self.say("more", chat=first)  # as from a window that still has it open
        self.ask("pause")
        self.assertIn("queued", self.say("later", chat=second))
        self.assertEqual([self.rows()[chat].get("hidden") for chat in (first, second)], [None, None])
        self.ask("resume")
        self.settled(self.ada)
        self.assertEqual((self.shown(first)[-1], self.shown(second)[-1]), ("more", "later"))

    def test_what_is_said_while_the_world_is_stopped(self):
        self.talked(("one", "two"), ("three", "four"))
        there = self.say("a", chat=f"branch:{HERE}/2")["chat"]
        self.settled(self.ada)
        self.ask("pause")
        self.assertEqual(self.say("b", chat=there)["chat"], there)
        self.say("main")
        new = self.say("c", chat=f"branch:{HERE}/4", client_id="c1")
        self.assertEqual((new["queued"], self.say("d", chat=new["chat"])["chat"]), ("c1", new["chat"]))
        waiting = {chat: [one["text"] for one in self.ask("chat", chat=chat)["waiting"]] for chat in (MAIN, there, new["chat"])}
        self.assertEqual(waiting, {MAIN: ["main"], there: ["b"], new["chat"]: ["c", "d"]})
        self.assertEqual((self.shown(new["chat"]), self.rows()[new["chat"]]["title"]), (["one", "two", "three", "four"], "c"))
        self.ask("resume")
        self.settled(self.ada)
        self.assertEqual((self.shown()[-1], self.shown(there), self.shown(new["chat"])), ("main", ["one", "two", "a", "b"], ["one", "two", "three", "four", "c", "d"]))
        self.assertEqual(self.ask("chat", chat=new["chat"])["records"][-2]["client_id"], "c1")


class OtherWorldTests(BranchCase):
    def test_in_the_world_that_comes_after_one_that_cannot_be_read(self):
        self.talked(("one", "two"), ("one", "four"))
        first = self.say("a", chat=f"branch:{HERE}/2")["chat"]
        self.settled_message(self.ada, self.call(self.ada, self.path(first), "send", content={"text": "b"}))
        second = self.say("c", chat=f"branch:{self.path(first)}/2")["chat"]
        third = self.say("e", chat=f"branch:{HERE}/3")["chat"]
        self.ask("chats", action="rename", chat=second, title="Tea")
        self.settled(self.ada)
        chats = (MAIN, first, second, third)
        before = {chat: ([{name: row[name] for name in ("seq", "id", "text", "time", "state")} for row in self.ask("chat", chat=chat)["records"]], self.ask("chat", chat=chat)["meta"].get("branched"))
                  for chat in chats}
        self.service.close_life("ada")
        (self.ada.identity.world_storage / "world.db").write_bytes(b"this is no database" * 100)
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            self.ada = self.service.life("ada")
            self.settled(self.ada)
        self.assertIn("cannot be read", said.getvalue())
        self.assertNotIn("messages are only in", said.getvalue())
        self.assertEqual({chat: ([{name: row[name] for name in ("seq", "id", "text", "time", "state")} for row in self.ask("chat", chat=chat)["records"]], self.ask("chat", chat=chat)["meta"].get("branched"))
                          for chat in chats}, before)
        self.assertEqual(before[MAIN][0][-1]["text"], "four")
        self.assertEqual(self.rows()[second]["title"], "Tea")
        self.say("more", chat=second)
        self.assertEqual(self.shown(second), ["one", "two", "a", "b", "c", "more"])

    def test_a_conversation_of_an_earlier_version(self):
        """Only the chat could send in it. The world goes on with one that the Agent can send in."""
        self.say("hello")
        self.settled(self.ada)
        with self.ada._world_lock:  # nor had the chat what it has for that
            world = self.ada.world
            obj, there = world.resolve("/App/chat"), world.resolve(HERE)
            own, conversation = world.content(obj), world.content(there)
            conversation["permissions"]["send"] = only(obj.id)
            with world._changing():
                self.ada._world_storages[0].change(there.key, conversation | {field: {name: one for name, one in conversation[field].items() if name != "say"} for field in ("programs", "permissions")})
                self.ada._world_storages[0].change(obj.key, own | {field: {name: one for name, one in own[field].items() if name != "inside"} for field in ("programs", "permissions")})
        with self.assertRaisesRegex(Exception, "does not let"):
            self.call(self.ada, HERE, "send", content="no")
        self.service.close_life("ada")
        self.ada = self.service.life("ada")
        self.settled(self.ada)
        self.assertEqual(self.content(self.ada, HERE)["permissions"]["send"], ANYONE)
        self.settled_message(self.ada, self.call(self.ada, HERE, "send", content="yes"))
        self.assertEqual(self.talk(self.ada, PERSON), [(on_host(USER), "hello", "received"), (AGENT, "yes", "sent")])


del AgentCase, BranchCase


if __name__ == "__main__":
    unittest.main()
