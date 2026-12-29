"""What an identity requests, in the terminal chat: a command that waits is asked for in a box that answers nothing by itself, each answer is one kind
of the host's entrance, and what became of it is in the conversation. The routes and the world are the real ones, and the commands are executed."""
from __future__ import annotations

import asyncio
import threading
import unittest
from unittest import mock

from test_life_chat import Routes  # first: it finds the packages
import test_life_consent as consent
import test_tui_chat as tui_chat
from test_life_consent import T
from test_life_world import until
from test_tui_agent import Following

from harness import requests
from harness.tui import agent as life_view, views
from prompt_toolkit.document import Document
from harness_agent.agent import Reply
from test_tui_recovery import chat as bare_chat
from test_world_agent_wake import cause_in

HERE, THERE = {"here": True, "folder": None}, {"here": False, "folder": "/srv", "machine": "ada@far", "port": 22}


class WordTests(unittest.TestCase):
    def test_the_one_sentence_that_holds_where_it_is_executed(self):
        local = "Once allowed, this command can do anything you can do on this computer."
        self.assertEqual([requests.cost({"where": where}) for where in (HERE, {"here": True, "folder": "/srv", "machine": "ada@localhost"}, THERE)],
                         [local, local, "This command runs on ada@far and can change anything your account there can change."])
        self.assertEqual([requests.cost({"where": where}, True) for where in (HERE, THERE)],
                         ["The Agent will run commands here without asking you; they can do anything you can do on this computer.",
                          "Commands run on ada@far and can change anything your account there can change."])
        self.assertEqual([requests.where_text(where) for where in (HERE, THERE)], ["Work directory", "SSH · ada@far:22 · /srv"])

    def test_what_is_requested_of_a_connection_or_the_app(self):
        letter = {"object": "/App/email", "of": None, "number": 1, "program": "send_email", "arguments": {"to": "a@b.c", "text": "one\ntwo"}, "where": None, "by": {"path": "/Agent"}}
        react = letter | {"of": "/App/email/private:lin", "program": "message/react", "arguments": {}}
        install = letter | {"object": "/App", "program": "install", "arguments": {"what": "discord"}}
        self.assertEqual(requests.command_text(letter), "send email\n  to: a@b.c\n  text: one\n    two")
        self.assertEqual([requests.about(one, "Ada") for one in (letter, react, install)], ["Ada · email", "Ada · email · private:lin", "Ada · App"])
        self.assertEqual((requests.cost(letter), requests.program_text(react["program"])), ("", "message · react"))
        self.assertIn("runs on this computer", requests.cost(install))
        found = {"objects": [{"object": "/App/email", "programs": {"send_email": "nobody", "message/react": "agent"}}], "held": []}
        self.assertEqual([requests.rule_of(found, one) for one in (letter, react, install)], ["nobody", "agent", None])
        self.assertEqual(requests.rules(found), [])  # commands are executed nowhere of these
        self.assertIsNone(requests.rule_of(found | {"held": [{"object": "/App/email", "kind": "allow", "content": {"program": "send_email"}}]}, letter))
        self.assertIn("send email", requests.lines(letter | {"state": "refused"})[0][0])

    def test_nothing_in_a_command_is_left_unseen(self):
        self.assertEqual(requests.exact("a\x1b[2J\u202eb\r\n\tc"), "a\\u001b[2J\\u202eb\\u000d\n\tc")


class ChatCase(consent.EntranceTests.__base__):
    def setUp(self):
        super().setUp()
        for name in ("LOOK", "POLL", "FAST"):
            patched = mock.patch.object(life_view, name, 0.05)
            patched.start()
            self.addCleanup(patched.stop)
        self.posts = []
        self.routes = Routes(self.server)
        post = self.routes.post

        def posted(path, body, timeout=None):
            self.posts.append((path.rsplit("/", 1)[1], body))
            return post(path, body)

        self.routes.post = posted
        self.conversation = life_view.AgentChat(self.routes, {"id": "ada", "name": "Ada"})
        self.following = Following(self.conversation)
        self.addCleanup(self.following.close)
        self.taken = 0
        self.chat = bare_chat(host=self.routes, identity={"id": "ada", "name": "Ada"}, conversation=self.conversation, model_options=None,
                              put_off=set(), answering=set())
        self.printed = []
        self.chat._print = lambda *lines: self.printed.extend(str(line) for line in lines)
        self.chat._background = lambda function, *given: function(*given)

    def until(self, condition):
        """The chat shows what comes, as it does on its own thread, until this holds."""
        def shown():
            rows = self.following.records
            while self.taken < len(rows):
                self.taken += 1
                self.chat.show(rows[self.taken - 1])
            return condition()
        self.assertTrue(until(shown, 60))

    def options(self):
        return [words for _, words in self.chat.ask["options"]]

    def pick(self, words):
        self.chat._answer(self.options().index(words))

    def decided(self):
        return [(body["object"], body["kind"], body["content"]) for name, body in self.posts if name == "consent"]


class RequestTests(ChatCase):
    def test_allowed_once_it_is_executed_and_what_became_of_it_is_shown(self):
        self.requested("echo hi")
        self.until(lambda: self.chat.ask is not None)
        self.assertEqual((self.chat.ask["what"], self.options()), ("$ echo hi", ["Allow once", "Always allow", "Refuse", "Later"]))
        drawn = "".join(text for _, text in self.chat._asking())
        self.assertIn("Ada · Work directory\n  Once allowed, this command can do anything you can do on this computer.", drawn)
        self.assertIn("❯ 4. Later", drawn)
        self.assertIn("Enter to answer · esc: Refuse", drawn)
        self.pick("Allow once")
        self.until(lambda: any("Exit 0" in line for line in self.printed))
        self.assertEqual(self.printed[-3:], ["✓ Allowed  $ echo hi  · Work directory", "$ echo hi  · Allowed · Exit 0", "  hi"])
        self.assertEqual((self.decided(), self.chat.ask), ([(T, "allow once", {"request": 1})], None))
        self.assertIn("$ echo hi  · Allowed · Exit 0", str(life_view.details(self.conversation.transcript_records())))
        again = Following(life_view.AgentChat(self.routes, {"id": "ada", "name": "Ada"}))
        self.addCleanup(again.close)
        self.assertTrue(until(lambda: [row["event"] for row in again.records if row.get("history")] == ["command"]))

    def test_refused(self):
        self.requested("echo hi")
        self.until(lambda: self.chat.ask is not None)
        self.chat._decline()  # Esc
        self.until(lambda: self.printed)
        self.assertEqual((self.printed, self.decided(), self.command()), (["⊘ Refused  $ echo hi  · Work directory"], [(T, "refuse", {"request": 1})], None))

    def test_what_the_model_asks_itself_has_the_options_it_gives(self):
        options = [{"optionId": "o1", "name": "Yes, and don't ask again", "kind": "allow_always"}, {"optionId": "o2", "name": "No", "kind": "reject_once"}]
        asked, chosen = threading.Event(), []

        def answer(context, call, _stopped):
            if "external event chat/message" in cause_in(context):
                number = call.step(T, "model_asks", {"command": "Edit files", "kind": "edit", "paths": ["/x/a.txt"], "options": options})
                asked.set()

                def over():
                    chosen.append(next(row for row in self.content(self.ada, T)["requests"] if row["number"] == number))
                    return chosen[-1]["state"] != "waiting"

                until(over, 60)
            return Reply()

        self.ada.given_ask.answer = answer
        self.say("hi")
        self.assertTrue(asked.wait(60))
        self.until(lambda: self.chat.ask is not None)
        self.assertEqual((self.chat.ask["what"], self.options()), ("Permission  Edit files\n  /x/a.txt", ["Yes, and don't ask again", "No", "Later"]))
        self.assertEqual(self.chat.ask["no"], 1)  # what Esc is
        self.pick("Yes, and don't ask again")
        self.until(lambda: chosen and chosen[-1]["state"] != "waiting")
        self.assertEqual((chosen[-1]["state"], chosen[-1]["option"], self.decided()), ("allowed", "o1", [(T, "choose", {"request": 1, "option": "o1"})]))

    def test_always_allowed_and_withdrawn(self):
        self.requested("echo hi")
        self.until(lambda: self.chat.ask is not None)
        self.pick("Always allow")
        self.assertEqual((self.options(), self.chat.ask["why"], self.decided()), (["Always allow", "Back"], requests.cost(HERE, True), []))
        self.chat._decline()  # Esc is Back there
        self.assertIn("Refuse", self.options())
        self.pick("Always allow")
        self.pick("Always allow")
        self.assertEqual(self.decided(), [(T, "allow", {"program": "execute", "request": 1})])
        self.assertIsNone(self.chat.ask)
        self.until(lambda: any("Exit 0" in line for line in self.printed))  # this one is allowed with it
        self.assertEqual(self.call(self.ada, T, "execute", command="echo free"), 2)
        self.assertEqual(self.over(2)["output"], "free\n")
        self.assertIsNone(self.chat.ask)
        self.listed("Work directory", 0)
        self.assertEqual(self.decided()[-1], (T, "withdraw", {"program": "execute"}))
        self.requested("echo again")
        self.until(lambda: self.chat.ask is not None)
        self.assertEqual(self.chat.ask["what"], "$ echo again")

    def listed(self, wanted, then=None):
        """`/requests`, and Enter on the row that begins so, then on the one with this number."""
        tasks, seen = [], []
        self.chat.app.create_background_task = tasks.append
        self.chat._view = lambda view: view

        async def choose(title, lines, **_):
            seen.append(lines)
            return next((at for at, line in enumerate(lines) if line.startswith(wanted)), None) if len(seen) == 1 else then

        with mock.patch.object(views, "choose", choose):
            self.chat.do_requests("")
            asyncio.run(tasks[0])
        return seen[0]

    def approvers(self, *steps):
        """`/requests`, the work directory, Who can approve, and then these: the row that is taken of each list, or what is typed. Gives the lists."""
        tasks, seen, left = [], [], ["Work directory", "Who can approve…", *steps]
        self.chat.app.create_background_task = tasks.append
        self.chat._view = lambda view: view

        async def choose(title, lines, *, text="", **_):
            seen.append((title, [line for line in lines], text))
            return next(at for at, line in enumerate(lines) if line.startswith(wanted)) if left and (wanted := left.pop(0)) else None

        async def typed(*_, **__):
            return left.pop(0)

        with mock.patch.object(views, "choose", choose), mock.patch.object(views, "ask", typed):
            self.chat.do_requests("")
            asyncio.run(tasks[0])
        self.assertEqual(left, [])
        return seen[2:]

    def test_whose_consent_counts_is_added_and_removed(self):
        bo, eve = {"platform": "harness", "account": "bo"}, {"platform": "mail", "account": "eve@x"}
        seen = self.approvers("Add…", "bo", "Add…", "mail:eve@x", "Add…", "nobody", "bo", "Remove", "You", "Remove", "Cancel")
        self.assertEqual(self.decided(), [(T, "consenting", {"add": [bo]}), (T, "consenting", {"add": [eve]}), (T, "consenting", {"remove": [bo]})])
        self.assertEqual([title for title, *_ in seen][-3:], ["Remove You?", "Remove yourself?", "Who can approve · Work directory"])
        self.assertEqual(seen[-1][1], ["You", "mail:eve@x", "Add…"])
        self.assertIn("No such name; write people on a platform as platform:account", [text for *_, text in seen])
        self.posts.clear()
        self.approvers("You", "Remove", "Remove")
        self.assertEqual(self.decided(), [(T, "consenting", {"remove": [requests.ME]})])

    def test_the_last_whose_consent_counts_stays(self):
        seen = self.approvers("You", "Remove")
        self.assertEqual(seen[-1][1:], (["You", "Add…"], "there is a participant whose consent counts for '/App/terminal'"))

    def test_what_did_not_enter_when_the_agent_went_on_is_told(self):
        self.decide("consenting", add=[{"platform": "harness", "account": "bo"}])
        self.requested("echo hi")
        self.until(lambda: self.chat.ask is not None)
        self.ada.pause()
        self.service.exchange.consent("bo", "ada", T, "refuse", {"request": 1})
        self.pick("Always allow")
        self.pick("Always allow")
        self.ada.resume()
        self.until(lambda: any("— Always allow: the request 1 was answered: it is refused" in line for line in self.printed))

    def test_later_keeps_it_among_those_that_are_listed(self):
        self.requested("echo hi")
        self.until(lambda: self.chat.ask is not None)
        self.pick("Later")
        self.assertEqual((self.chat.ask, self.decided(), len(self.chat.requests)), (None, [], 1))
        self.assertIn("waits for you", str(self.chat._status()))
        lines = self.listed("Work directory")
        self.assertEqual([" ".join(line.split()) for line in lines], ["Work directory $ echo hi", "Work directory Ask first"])
        self.assertEqual(self.chat.ask["what"], "$ echo hi")

    def test_a_command_answers_the_one_that_waits(self):
        self.chat.submit("/approve")
        self.assertEqual(self.chat.notes, ["Nothing waits here"])
        self.requested("echo hi")
        self.until(lambda: self.chat.ask is not None)
        self.pick("Later")
        self.chat.submit("/deny it is wrong")
        self.chat.submit("/approve session")
        self.assertEqual((self.chat.notes[1:], self.decided()), (["A refusal takes no reason: /deny", "Usage: /approve [always]"], []))
        self.chat.submit("/approve")
        self.assertEqual((self.decided(), self.chat.ask), ([(T, "allow once", {"request": 1})], None))
        self.until(lambda: any("Exit 0" in line for line in self.printed))
        self.requested("echo two")
        self.until(lambda: self.chat.ask is not None)
        self.pick("Later")
        self.chat.submit("/approve always")
        self.assertEqual((self.options(), len(self.decided())), (["Always allow", "Back"], 1))
        self.pick("Back")
        self.pick("Later")
        self.chat.submit("/reject")
        self.assertEqual(self.decided()[1:], [(T, "refuse", {"request": 2})])

    def test_a_command_shows_what_was_not_shown_yet_before_it_is_answered(self):
        self.chat.buffer.set_document(Document("/appro"))
        self.requested("echo hi")
        self.until(lambda: self.chat.requests)
        self.chat.buffer.set_document(Document(""))
        self.chat.submit("/approve")
        self.assertEqual((self.chat.ask["what"], self.decided()), ("$ echo hi", []))

    def test_of_several_that_wait_a_command_answers_the_one_that_is_picked(self):
        lists, tasks = [], []
        self.chat.app.create_background_task = tasks.append
        self.chat._view = lambda view: view

        async def choose(title, rows, **_):
            lists.append((title, [" ".join(row.split()) for row in rows]))
            return 1

        for number in (1, 2, 3):
            self.requested(f"echo {number}")
            self.until(lambda: self.chat.ask is not None)
            self.pick("Later")
        with mock.patch.object(views, "choose", choose):
            for command in ("/approve", "/deny"):
                self.chat.submit(command)
                asyncio.run(tasks.pop())
        rows = [f"Work directory $ echo {number}" for number in (1, 2, 3)]
        self.assertEqual(lists, [("Allow once", rows), ("Refuse", [rows[0], rows[2]])])
        self.assertEqual(self.decided(), [(T, "allow once", {"request": 2}), (T, "refuse", {"request": 3})])

    def test_shift_tab_changes_whether_commands_are_executed_without_asking(self):
        def mode():
            return "".join(text for _, text in self.chat._mode())

        self.until(lambda: self.chat._rule() is not None or self.conversation.nudge())
        self.assertEqual(mode(), "  ⏵⏵ Run commands: Ask first (shift+tab to cycle)")
        self.chat._cycle_level()
        self.assertEqual((self.options(), self.chat.ask["why"], self.decided()), (["Always allow", "Back"], requests.cost(HERE, True), []))
        self.pick("Always allow")
        self.assertEqual((mode(), self.decided()), ("  ⏵⏵ Run commands: Always allow (shift+tab to cycle)", [(T, "allow", {"program": "execute"})]))
        self.chat._cycle_level()  # that it asks again holds at once
        self.assertEqual((mode(), self.decided()[-1], self.chat.ask),
                         ("  ⏵⏵ Run commands: Ask first (shift+tab to cycle)", (T, "withdraw", {"program": "execute"}), None))
        self.decide("allow", program="execute")  # in the app
        self.until(lambda: requests.allowed(self.chat._rule()))
        self.conversation.chat = "c-1"  # a conversation on a platform is only read
        self.assertIsNone(self.chat._rule())

    def test_what_is_typed_answers_no_request(self):
        self.chat.buffer.set_document(Document("1"))
        self.requested("echo hi")
        self.until(lambda: self.chat.requests)
        self.assertIsNone(self.chat.ask)
        self.chat.buffer.set_document(Document(""))
        self.chat._next_request()
        self.assertIsNotNone(self.chat.ask)
        self.chat._note_field()
        self.assertFalse(self.chat.ask["note"])

    def test_one_that_was_answered_somewhere_else_is_not_asked_for_any_more(self):
        self.requested("echo hi")
        self.until(lambda: self.chat.ask is not None)
        self.decide("refuse", request=1)
        self.until(lambda: self.chat.ask is None)

    def test_while_the_agent_is_stopped(self):
        self.requested("echo hi")
        self.until(lambda: self.chat.ask is not None)
        self.ada.pause()
        self.pick("Allow once")
        self.assertEqual((self.chat.notes, self.chat.ask, self.chat.requests), (["— Allow once: Takes effect on resume"], None, []))
        self.assertEqual(self.printed, [])
        self.assertEqual([" ".join(line.split()) for line in self.listed("Work directory", 1)], ["Work directory Ask first"])
        self.pick("Always allow")
        self.assertEqual([" ".join(line.split()) for line in self.listed("none")], ["Work directory Always allow · Takes effect on resume"])
        self.ada.resume()
        self.until(lambda: any("Exit 0" in line for line in self.printed))

    def test_a_reason_why_it_did_not_enter(self):
        self.requested("echo hi")
        self.until(lambda: self.chat.ask is not None)
        self.decide("consenting", add=[{"platform": "harness", "account": "bo"}])
        self.decide("consenting", remove=[{"platform": "harness", "account": "@user"}])
        self.pick("Allow once")
        self.assertEqual(self.chat.notes, ["the consent of harness:@user does not count for '/App/terminal'"])
        self.assertIsNotNone(self.chat.ask)

    def test_a_long_command_is_whole_above_the_box(self):
        command = "\n".join(f"echo {number}" for number in range(200))
        self.requested(command)
        self.until(lambda: self.chat.ask is not None)
        self.assertEqual(self.printed[0], "$ " + command.replace("\n", "\n  "))
        self.assertRegex(self.chat.ask["what"], r"… \d+ more lines above$")


class RequestingHost(tui_chat.Host):
    """The host of an identity that requests commands."""

    def __init__(self, *given, **named):
        super().__init__(*given, **named)
        self.requests, self.last = [], 0

    def request(self, command):
        self.last += 1
        self.requests.append({"object": T, "number": self.last, "program": "execute", "arguments": {"command": command}, "where": HERE,
                              "by": {"id": "1", "path": "/Agent"}, "time": 1.0})

    def consent(self):
        return {"requests": self.requests, "answered": [], "held": [], "objects": [{"object": T, "consenting": [], "programs": {"execute": "nobody"}, "where": HERE}]}

    def get(self, path):
        return self.consent() if "/consent?" in path else super().get(path)

    def post(self, path, body, timeout=None):
        if not path.endswith("/consent"):
            return super().post(path, body, timeout)
        self.calls.append(("POST", "consent", body))
        self.requests = [one for one in self.requests if one["number"] != body["content"].get("request")]
        return self.consent() | {"entered": True, "waits": False, "reason": None}


class KeyTests(tui_chat.Driven):
    async def test_the_keys_of_a_message_answer_no_request(self):
        host = RequestingHost()
        chat = await self.open(host)
        await self.press("1 and")
        host.request("echo hi")
        await self.until(lambda: chat.requests)
        await self.press(" 1", "\r")
        self.assertEqual([body["content"] for body in host.posted("say")], [[{"type": "text", "text": "1 and 1"}]])
        await self.until(lambda: chat.ask is not None)
        await self.press("\r")  # one that was pressed twice
        self.assertEqual((chat.ask, host.posted("consent")), (None, []))
        host.request("echo two")
        await self.until(lambda: chat.ask is not None)
        await self.press("1")
        await self.until(lambda: host.posted("consent"))
        self.assertEqual([(body["kind"], body["content"]) for body in host.posted("consent")], [("allow once", {"request": 2})])
        host.request("echo three")
        await self.until(lambda: chat.ask is not None)
        await self.press("\x1b")
        await self.until(lambda: len(host.posted("consent")) == 2)
        self.assertEqual((host.posted("consent")[-1]["kind"], host.posted("consent")[-1]["content"]), ("refuse", {"request": 3}))

    async def test_the_commands_and_shift_tab_by_the_keys(self):
        host = RequestingHost()
        chat = await self.open(host)
        host.request("echo hi")
        await self.until(lambda: chat.ask is not None)
        await self.press("4", "/approve", "\r")
        await self.until(lambda: host.posted("consent"))
        await self.press("a draft", "\x1b[Z")
        await self.until(lambda: chat.ask is not None)
        await self.press("1")
        await self.until(lambda: len(host.posted("consent")) == 2)
        self.assertEqual([(body["kind"], body["content"]) for body in host.posted("consent")], [("allow once", {"request": 1}), ("allow", {"program": "execute"})])
        self.assertEqual(chat.buffer.text, "a draft")  # it is there again


del ChatCase


if __name__ == "__main__":
    unittest.main()
