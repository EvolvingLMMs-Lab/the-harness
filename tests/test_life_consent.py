"""What participants decide on in the life of an agent: by which entrance it comes in, that a command is executed exactly if and as it was allowed, what the
model has of it, and how a world that began with an earlier version gets it. The model is a `StandIn`; the commands are executed."""

from __future__ import annotations

import contextlib
import io
import json
import platform
import threading
import unittest
from unittest import mock

from test_life_chat import TalkCase, on_host  # first: it finds the packages
from test_life_terminal import python, something
from test_life_world import until

from earlier_agent import before_consent
from harness.sdk import Problem
from harness_agent import cli, frontends, host
from harness_agent.agent import Reply
from harness_agent.app import COMPONENTS, initial_state
from harness_agent.agent import accessories
from harness_agent.app.consent import (ADMISSION, ADMIT, ALLOW, ALLOW_ONCE, CHOOSE, CONSENT, CONSENTING, CONSENTS, PERMIT, REFUSE, RENEWED, WITHDRAW)
from harness_agent.memory.state import Identity
from harness_agent.runtime import world_outside
from harness_agent.runtime.life_consent import LifeConsent
from harness_agent.runtime.life_terminal import is_here
from harness_agent.runtime.world_exchange import USER
from harness_agent.runtime.world_outside import Outside
from harness_agent.world import Refused
from harness_agent.world.programs import outgoing_text, outgoing_value
from test_tui_agent import Routes
from test_world_agent_wake import cause_in
from world_entries import allow, asked

T = "/App/terminal"


class ConsentCase(TalkCase):
    def setUp(self):
        super().setUp()
        for life in (self.ada, self.bo):
            self.settled(life)
            life.given_ask.asked.clear()

    def decide(self, kind, path=T, **content):
        return self.ask("consent", kind=kind, object=path, content=content)

    def requested(self, command="echo hi", path=T):
        return self.call(self.ada, path, "request", command=command)

    def command(self, number=1, path=T):
        return next((one for one in self.content(self.ada, path)["commands"] if one["number"] == number), None)

    def over(self, number=1, path=T):
        self.assertTrue(until(lambda: self.command(number, path)["state"] in ("ended", "failed"), 60))
        return self.command(number, path)

    def mark(self):
        """A command that leaves a mark each time it is executed, and what tells how often that was."""
        file = self.ada.identity.world_directory / "marks"
        return python("open('marks','a').write('x')"), lambda: file.read_text() if file.exists() else ""

    def restarted(self):
        self.service.close_life("ada")
        self.ada = self.service.life("ada")
        return self.ada

    def caused(self, what):
        """What the nodes wrote for the wakes that something caused."""
        self.settled(self.ada)
        return [text for text in self.ada.given_ask.texts() if f"What caused this wake: {what}" in text]


class AskFirstCase(ConsentCase):
    """The person has the Agent ask before it has commands executed."""

    def setUp(self):
        super().setUp()
        self.assertTrue(self.decide(WITHDRAW, program="execute")["entered"])
        self.settled(self.ada)
        self.ada.given_ask.asked.clear()


class EntranceTests(AskFirstCase):
    def test_what_is_meant_for_other_events_takes_no_consent(self):
        self.requested()
        still = self.content(self.ada, T), len(self.records(self.ada))
        self.assertEqual(set(CONSENTS), {ALLOW, WITHDRAW, ALLOW_ONCE, REFUSE, CHOOSE, CONSENTING, ADMIT, ADMISSION})
        for kind in CONSENTS:
            for content in ({"request": 1}, {"program": "execute"}, {"add": [on_host("bo")]}):
                with self.subTest(kind, content=content), self.assertRaisesRegex(Problem, "does not come in here"):
                    self.post(component="terminal", kind=kind, content=content, object=T)
                with self.assertRaises(Problem):
                    self.service.exchange.event("bo", "ada", "terminal", kind, content=content)
        for given in ({"kind": "message"}, {"kind": "connect"}, {"kind": [ALLOW]}, {"kind": ALLOW, "object": "/Agent"}, {"kind": ALLOW, "object": None}):
            with self.subTest(given), self.assertRaises(Problem):
                self.ask("consent", **{"object": T, "content": {"program": "execute"}} | given)
        self.assertEqual((self.content(self.ada, T), len(self.records(self.ada))), still)

    def test_a_machine_that_is_this_computer(self):
        for target, here in (("ada@localhost", True), ("127.0.0.1", True), ("ada@::1", True), (f"ada@{platform.node()}", True), ("ada@far", False)):
            with self.subTest(target):
                self.assertEqual(is_here({"target": target, "folder": "/a"}), here)
        found = {"path_is_dir": True, "path": "/a", "os": "Linux"}
        for name, here in ((platform.node(), True), ("far", False), (None, False)):
            with mock.patch("harness_agent.runtime.life_terminal.ssh.POOL") as pool, mock.patch("harness_agent.runtime.life_terminal._instructions"):
                pool.get.return_value.call.return_value = found | {"hostname": name}
                self.assertEqual(self.ada.world_terminal.checked({"place": {"ssh": {"host": "alias", "folder": "/a"}}})["here"], here)

    def test_no_command_of_the_command_line_consents(self):
        with open(frontends.__file__, encoding="utf-8") as file:
            self.assertNotIn('"consent"', file.read())
        # `requests` reads what waits, and is the one place that names it: nothing is posted there.
        with open(cli.__file__, encoding="utf-8") as file:
            self.assertEqual([line.strip() for line in file if '"consent"' in line], ['found = client.get("consent")'])

    def test_the_command_line_shows_what_waits_and_what_is_allowed(self):
        self.requested("ls -l")
        out = io.StringIO()
        with mock.patch("harness_agent.frontends.connect", lambda: Routes(self.server)), mock.patch("harness_agent.cli.open_identity", lambda given: self.ada.identity), contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["requests"]), 0)
        rows = [" ".join(line.split()) for line in out.getvalue().splitlines()]
        self.assertEqual(rows[:2], ["Work directory $ ls -l", ""])
        self.assertIn("Work directory Run commands Ask first", rows)
        self.assertEqual([one["state"] for one in self.content(self.ada, T)["requests"]], ["waiting"])

    def test_another_agent_whose_consent_counts(self):
        command, marks = self.mark()
        self.requested(command)
        as_bo = lambda kind, **content: self.service.exchange.consent("bo", "ada", T, kind, content)
        still = self.content(self.ada, T)
        occurred = as_bo(ALLOW_ONCE, request=1)
        self.assertIn("harness:bo does not count", occurred.reason)
        self.assertEqual((occurred.entered, self.content(self.ada, T)), (False, still))
        self.assertTrue(self.decide(CONSENTING, add=[on_host("bo")])["entered"])
        self.assertTrue(as_bo(ALLOW_ONCE, request=1).entered)
        self.over()
        self.assertEqual((marks(), self.content(self.ada, T)["requests"][0]["answered_by"]), ("x", on_host("bo")))

    def test_what_a_frontend_is_shown(self):
        self.requested("ls -l")
        shown = self.ask("consent")
        self.assertEqual([one["object"] for one in shown["objects"]], ["/App", *(f"/App/{component.name}" for component in COMPONENTS)])
        terminal = next(one for one in shown["objects"] if one["object"] == T)
        self.assertEqual(terminal, {"object": T, "consenting": [on_host(USER)], "programs": {"execute": "nobody", "read": "anyone"},
                                    "where": {"here": True, "folder": None}})
        self.assertEqual({one["object"] for one in shown["objects"] if "where" in one}, {T})
        [waits] = shown["requests"]
        self.assertEqual({name: waits[name] for name in waits if name != "time"},
                         {"object": T, "number": 1, "program": "execute", "arguments": {"command": "ls -l"}, "where": {"here": True, "folder": None},
                          "by": {"id": self.ada.world.resolve("/Agent").id, "path": "/Agent"}})
        done = self.decide(REFUSE, request=1)
        self.assertEqual((done["entered"], done["waits"], done["requests"]), (True, False, []))
        again = self.decide(ALLOW_ONCE, request=1)
        self.assertEqual(again["entered"], False)
        self.assertIn("was answered", again["reason"])
        done = self.decide(ALLOW, program="execute")
        self.assertEqual(next(one for one in done["objects"] if one["object"] == T)["programs"]["execute"], "agent")
        json.dumps(done)

    def test_what_a_frontend_is_shown_of_what_was_answered(self):
        self.requested("echo hi")
        self.requested("no")
        self.decide(REFUSE, request=2)
        self.decide(ALLOW_ONCE, request=1)
        self.over()
        refused, allowed = self.ask("consent")["answered"]
        self.assertEqual((refused["number"], refused["state"], refused["arguments"], refused["answered_by"], refused["command"]),
                         (2, "refused", {"command": "no"}, on_host(USER), None))
        self.assertEqual((allowed["object"], allowed["number"], allowed["state"], allowed["command"]),
                         (T, 1, "allowed", {"number": 1, "state": "ended", "exit_code": 0, "reason": None}))
        self.assertEqual(self.ask("workspaces", workspace=T, number=1)["command"]["output"], "hi\n")
        for given in ({"workspace": T}, {"workspace": "/App/chat", "number": 1}):
            with self.assertRaises(Problem):
                self.ask("workspaces", **given)

    def test_a_frontend_is_told_that_a_request_waits(self):
        told = lambda: (host.api["pulse"](self.server, {"identity": "bo"})["consent"]["ada"],
                        [row["body"] for row in host.api["notifications"](self.server, {})["notifications"] if row["kind"] == "approval"])
        (before, none), nothing = told()
        self.assertEqual((none, nothing), (0, []))
        self.requested("echo  hi")
        (stamp, count), rows = told()
        self.assertNotEqual(stamp, before)
        self.assertEqual((count, rows), (1, ["echo hi"]))
        self.ada.pause()
        self.decide(REFUSE, request=1)
        (later, count), rows = told()
        self.assertNotEqual(later, stamp)
        self.assertEqual((count, rows), (0, []))
        self.assertEqual(self.ask("consent")["held"], [{"object": T, "kind": REFUSE, "content": {"request": 1}}])
        self.ada.resume()
        self.assertTrue(until(lambda: self.ask("consent")["answered"]))
        self.assertEqual(self.ask("consent")["held"], [])

    def test_all_that_is_decided_is_an_external_event(self):
        self.requested()
        for kind, content in ((CONSENTING, {"add": [on_host("bo")]}), (REFUSE, {"request": 1}), (ALLOW, {"program": "execute"}), (WITHDRAW, {"program": "execute"})):
            self.settled(self.ada)  # the Agent does nothing of what came before
            before = self.ada._last_execution()
            self.assertTrue(self.decide(kind, **content)["entered"])
            first, *others = self.records(self.ada, after=before)
            self.assertEqual((first.path, first.caller, first.cause.kind, first.arguments["value"]["kind"]), ("/App", None, "external event", kind))
            changed = [one for one in (first, *others) if any(change.path == T for change in one.changed)]
            self.assertEqual([one.path for one in changed], [T])

    def test_while_the_world_is_stopped(self):
        command, marks = self.mark()
        self.requested(command)
        self.ada.pause()
        done = self.decide(ALLOW_ONCE, request=1)
        self.assertEqual((done["entered"], done["waits"], len(done["requests"])), (False, True, 1))
        self.ada.resume()
        self.over()
        self.assertEqual(marks(), "x")


class DefaultTests(ConsentCase):
    """Nobody has decided anything yet."""

    def test_the_model_has_a_command_executed_and_nobody_is_asked(self):
        folder = self.root / "papers"
        folder.mkdir()
        papers = self.ask("workspaces", action="connect", place={"folder": str(folder)})["workspace"]["workspace"]
        for path in (T, papers):
            with self.subTest(path):
                self.settled(self.ada)
                self.ada.given_ask.answer = lambda context, _call, _stopped, path=path: Reply(
                    [asked(path, "execute", command="echo hi")] if "external event chat/message" in cause_in(context) and context[-1]["from"] == "node" else [])
                self.say("do it")
                self.assertTrue(until(lambda: self.command(1, path)))
                self.assertEqual((self.over(1, path)["output"], self.content(self.ada, path)["requests"]), ("hi\n", []))
        shown = self.ask("consent")
        self.assertEqual((shown["requests"], [one["programs"]["execute"] for one in shown["objects"] if "where" in one]), ([], ["agent", "agent"]))

    def test_what_the_person_chose_stays_when_the_world_is_opened_again(self):
        self.decide(WITHDRAW, program="execute")
        self.restarted()
        with self.assertRaises(Refused):
            self.call(self.ada, T, "execute", command="echo hi")
        self.decide(ALLOW, program="execute")
        self.restarted()
        self.assertEqual(self.call(self.ada, T, "execute", command="echo hi"), 1)
        self.over()


class CommandTests(AskFirstCase):
    def test_one_that_is_allowed_once_is_executed_once(self):
        command, marks = self.mark()
        for _ in range(2):
            self.requested(command)
        self.settled(self.ada)
        self.assertEqual((marks(), self.command()), ("", None))
        self.ada.given_ask.answer = something
        for _ in range(2):
            self.assertTrue(self.decide(ALLOW_ONCE, request=2)["entered"])
        self.assertEqual(self.over()["exit_code"], 0)
        self.assertEqual(len(self.caused(f"external event terminal/ended, about {T}")), 1)
        self.assertEqual((marks(), len(self.content(self.ada, T)["commands"])), ("x", 1))
        with self.assertRaisesRegex(Refused, "does not let"):
            self.call(self.ada, T, "execute", command=command)

    def taken(self, change=lambda content: None):
        """A command is allowed and taken from the world, and the process ends before it has begun. `change` changes what was noted of it."""
        command, marks = self.mark()
        self.requested(command)
        with mock.patch.object(Outside, "_start"):
            self.assertTrue(self.decide(ALLOW_ONCE, request=1)["entered"])
            self.service.close_life("ada")
        file = self.ada.identity.world_storage / "sent.json"
        kept = json.loads(file.read_text(encoding="utf-8"))
        [row] = kept["unanswered"].values()
        value = outgoing_value(row["value"])
        change(value["content"])
        row["value"] = outgoing_text(value)
        file.write_text(json.dumps(kept), encoding="utf-8")
        made = self.made

        def answering(*given, **named):
            life = made(*given, **named)
            life.given_ask.answer = something
            return life

        with mock.patch.object(self, "made", answering):
            self.ada = self.service.life("ada")
        return marks

    def test_after_a_restart_it_is_executed_once(self):
        marks = self.taken()
        self.assertEqual((self.over()["state"], marks()), ("ended", "x"))
        self.restarted()
        self.settled(self.ada)
        self.assertEqual(marks(), "x")

    def test_after_a_restart_another_command_is_not(self):
        marks = self.taken(lambda content: content.update(command=content["command"] + "; echo more"))
        told = self.over()
        self.assertEqual((told["state"], marks()), ("failed", ""))
        self.assertRegex(told["reason"], "^not executed: ")
        self.assertEqual(len(self.caused(f"external event terminal/failed, about {T}")), 1)
        self.assertIn("not executed", self.call(self.ada, T, "read", number=1)["reason"])

    def test_after_a_restart_not_at_another_place(self):
        marks = self.taken(lambda content: content.update(place={"folder": str(self.root)}))
        self.assertEqual((self.over()["state"], marks(), (self.root / "marks").exists()), ("failed", "", False))

    def test_one_that_was_changed_on_its_way(self):
        command, marks = self.mark()
        send = Outside.send

        def changing(outside, number, value):
            send(outside, number, value | {"content": value["content"] | {"command": value["content"]["command"] + " "}})

        self.requested(command)
        self.ada.given_ask.answer = something
        with mock.patch.object(Outside, "send", changing):  # what the world was opened with is bound: open it anew
            self.restarted()
            self.assertTrue(self.decide(ALLOW_ONCE, request=1)["entered"])
            told = self.over()
        self.assertEqual((told["state"], marks()), ("failed", ""))
        self.assertRegex(told["reason"], "^not executed: ")

    def test_what_had_begun_for_the_terminal_goes_on_when_the_permission_is_withdrawn(self):
        command, marks = self.mark()
        allow(self.ada)
        start, held = Outside._start, []
        with mock.patch.object(Outside, "_start", lambda *given: held.append(given)):
            self.call(self.ada, T, "execute", command=command)
            self.decide(WITHDRAW, program="execute")
        start(*held[0])
        self.assertEqual((self.over()["state"], marks()), ("ended", "x"))


class ManyTests(ConsentCase):
    def test_of_many_commands_at_once_each_is_executed_once(self):
        """What executes them does not get to them before all are handed over."""
        go, executed = threading.Event(), []

        def once_all_are_there(_environment, request):
            go.wait(60)
            executed.append(request.content["command"])
            return {"status": "exited", "exit_code": 0}, f"of {request.content['command']}"

        self.addCleanup(go.set)
        with mock.patch.object(world_outside, "_executed", once_all_are_there), mock.patch("harness_workspace.worker.create_environment"):
            for number in range(1, 61):
                self.assertEqual(self.call(self.ada, T, "execute", command=f"c{number}"), number)
            self.assertEqual(len(self.content(self.ada, T)["commands"]), 60)
            go.set()
            self.assertTrue(until(lambda: all(one["state"] != "started" for one in self.content(self.ada, T)["commands"]), 60))
        self.assertEqual(sorted(executed), sorted(f"c{number}" for number in range(1, 61)))
        self.assertEqual([(one["command"], one["state"], one["output"]) for one in self.content(self.ada, T)["commands"]],
                         [(f"c{number}", "ended", f"of c{number}") for number in range(1, 61)])


class AllowedWithTests(AskFirstCase):
    """A participant chooses from a request that commands are allowed from now on."""

    def test_that_one_is_executed_and_the_other_waits(self):
        command, marks = self.mark()
        for _ in range(2):
            self.requested(command)
        for _ in range(2):
            self.assertTrue(self.ask("consent", kind=ALLOW, object=T, content={"program": "execute", "request": 1}, id="e1")["entered"])
        self.over()
        shown = self.ask("consent")
        self.assertEqual((marks(), [one["number"] for one in shown["requests"]], [one["number"] for one in shown["answered"]]), ("x", [2], [1]))
        self.assertEqual(self.who(), "agent")

    def who(self):
        return next(one for one in self.ask("consent")["objects"] if one["object"] == T)["programs"]["execute"]

    def stopped(self):
        """It is chosen while the world is stopped."""
        self.requested()
        self.ada.pause()
        done = self.decide(ALLOW, program="execute", request=1)
        self.assertEqual((done["entered"], done["waits"], self.who(), host.api["pulse"](self.server, {"identity": "ada"})["consent"]["ada"][1]),
                         (False, True, "nobody", 0))

    def test_while_the_world_is_stopped_both_enter_when_it_goes_on(self):
        self.stopped()
        self.ada.resume()
        self.assertEqual((self.over()["output"], self.who(), self.ask("consent")["not_entered"]), ("hi\n", "agent", []))

    def answered_meanwhile(self, kind):
        """Another participant had answered the request before what was chosen enters."""
        self.decide(CONSENTING, add=[on_host("bo")])
        self.requested()
        self.ada.pause()
        self.service.exchange.consent("bo", "ada", T, kind, {"request": 1})
        self.assertTrue(self.decide(ALLOW, program="execute", request=1)["waits"])
        self.ada.resume()
        self.assertTrue(until(lambda: not self.ask("consent")["held"]))
        return self.ask("consent")

    def test_one_that_was_allowed_meanwhile_is_not_executed_again(self):
        shown = self.answered_meanwhile(ALLOW_ONCE)
        self.over()
        self.settled(self.ada)
        self.assertEqual((len(self.content(self.ada, T)["commands"]), self.who(), shown["not_entered"]), (1, "agent", []))

    def test_one_that_was_refused_meanwhile_stays_so_and_nothing_is_allowed(self):
        shown = self.answered_meanwhile(REFUSE)
        [failure] = shown["not_entered"]
        self.assertEqual((failure["object"], failure["kind"], failure["content"]["request"]), (T, ALLOW, 1))
        self.assertIn("it is refused", failure["reason"])
        self.assertEqual((self.who(), self.command(), shown["answered"][0]["state"]), ("nobody", None, "refused"))

    def test_what_is_held_can_be_anything(self):
        self.ada.pause()
        for content in (None, "x", {"request": [1]}, {"request": {}}):
            self.assertTrue(self.ask("consent", kind=REFUSE, object=T, content=content)["waits"])
        self.assertEqual(self.ask("consent")["requests"], [])


class PutAsideTests(AskFirstCase):
    """A world that cannot be read is put aside, and another begins."""

    def test_what_participants_decided_is_so_in_the_next_one(self):
        folder = self.root / "papers"
        folder.mkdir()
        papers = self.ask("workspaces", action="connect", place={"folder": str(folder)})["workspace"]["workspace"]
        for path in (T, papers):
            for command in ("echo hi", "echo no", "echo later"):
                self.requested(command, path)
            self.decide(ALLOW_ONCE, path, request=1)
            self.over(1, path)
            self.decide(REFUSE, path, request=2)
            self.decide(ALLOW, path, program="execute")
        self.decide(CONSENTING, add=[{"platform": "mail", "account": "eve"}])
        self.decide(CONSENTING, papers, add=[on_host("bo")])
        self.decide(WITHDRAW, "/App/tasks", program="create")
        self.decide(ALLOW, "/App/calendar", program="create", anyone=True)
        self.settled(self.ada)
        before = self.ask("consent")
        self.assertEqual([len(before[name]) for name in ("requests", "answered")], [2, 4])
        self.service.close_life("ada")
        (self.ada.identity.world_storage / "world.db").write_bytes(b"this is no database" * 100)
        told = self.told()
        self.ada = self.service.life("ada")
        self.assertEqual([text for text in told() if "are only in" in text], [])
        self.assertEqual(self.ask("consent"), before)
        for path in (T, papers):
            self.assertEqual(self.call(self.ada, path, "execute", command="echo more"), 2)  # it is the Agent of this world that may
            self.decide(ALLOW_ONCE, path, request=3)
            self.assertEqual(self.over(3, path)["output"], "later\n")
            self.assertEqual(self.requested("echo new", path), 4)
            self.assertTrue(self.decide(WITHDRAW, path, program="execute")["entered"])
            with self.assertRaises(Refused):
                self.call(self.ada, path, "execute", command="echo more")
        with self.assertRaises(Refused):
            self.call(self.ada, "/App/tasks", "create", text="x")

    def test_where_the_agent_was_to_ask_first_it_still_is(self):
        self.settled(self.ada)
        self.service.close_life("ada")
        (self.ada.identity.world_storage / "world.db").write_bytes(b"this is no database" * 100)
        self.told()
        self.ada = self.service.life("ada")
        with self.assertRaises(Refused):
            self.call(self.ada, T, "execute", command="echo hi")

    def test_after_a_world_from_before_they_decided_commands_are_executed(self):
        with before_consent():
            Identity("cy")
            self.service.life("cy")
            self.service.close_life("cy")
        (Identity("cy").world_storage / "world.db").write_bytes(b"this is no database" * 100)
        self.told()
        life = self.service.life("cy")
        self.assertIn(PERMIT, self.content(life, T)["programs"])
        self.assertEqual((self.call(life, T, "execute", command="echo hi"), self.content(life, T)["requests"]), (1, []))
        self.assertTrue(until(lambda: self.content(life, T)["commands"][0]["state"] == "ended", 60))


class ModelTests(AskFirstCase):
    def answers(self, *calls):
        """The model makes these calls, one after another, in the wake that a message leads to. What it creates there is new to the Agent, and
        wakes the model too: such a wake has none of them, though what is written for it says that the other goes on."""
        seen, left = [], list(calls)

        def answer(context, call, stopped):
            if "external event chat/message" not in cause_in(context):
                return Reply() if seen else something(context, call, stopped)
            seen.append(context)
            return Reply([left.pop(0)] if left else [])

        self.ada.given_ask.answer = answer
        return seen

    def test_what_it_sees_when_it_is_refused(self):
        still = self.content(self.ada, T)
        tool = {"programs": {"go": "def run(me, arguments):\n    return me.call('/App/terminal', 'execute', {'command': 'echo hi'})"}}
        seen = self.answers(asked(T, "execute", command="echo hi"), asked("/Agent", "create", name="tool", content=tool), asked("/tool", "go"),
                            asked("/Agent", "create", name="other", content={"programs": {"go": "def run(me, a): return 7"}}), asked("/other", "go"),
                            asked("/Agent/memory", "create", text="noted"), asked("/Agent", "move", step="App"), asked("/Agent", "move", step=".."))
        self.say("list it")
        self.settled(self.ada)
        made = [entry for entry in seen[-1] if entry["from"] == "call"]
        self.assertEqual(made[0]["failed"], f"'{T}' does not let '/Agent' call 'execute'")
        self.assertIn("does not let '/tool' call 'execute'", made[2]["failed"])
        self.assertEqual([entry.get("result") for entry in (made[1], made[3], made[4], made[6], made[7])], ["/tool", "/other", 7, "/App", "/"])
        self.assertEqual((len(made), self.content(self.ada, T)), (8, still))
        self.assertNotIn("tool", self.names(self.ada, "/Agent"))
        self.assertIsNone(self.ada.world.container(self.ada.world.resolve("/tool")))

    def test_it_asks_and_the_result_comes(self):
        seen = self.answers(asked(T, "execute", command="echo hi"), asked(T, "request", command="echo hi"))
        self.say("do it")
        self.settled(self.ada)
        self.assertEqual([entry.get("result") for entry in seen[-1] if entry["from"] == "call"], [None, 1])
        self.assertIsNone(self.command())
        self.decide(ALLOW_ONCE, request=1)
        self.assertEqual(self.over()["output"], "hi\n")
        self.assertTrue(self.caused(f"external event terminal/allow once, about {T}") + self.caused(f"external event terminal/ended, about {T}"))

    def test_it_is_still_woken_when_it_may_not_read_the_names(self):
        self.decide(WITHDRAW, "/App/chat", program="accounts")
        self.ada.given_ask.asked.clear()
        self.say("hello")
        self.assertEqual(len(self.caused("external event chat/message")), 1)


class EarlierWorldTests(ConsentCase):
    """A world that began before participants decided who may call its programs."""

    def setUp(self):
        with before_consent():
            super().setUp()
            self.folder = self.root / "papers"
            self.folder.mkdir()
            self.papers = self.ask("workspaces", action="connect", place={"folder": str(self.folder)})["workspace"]["workspace"]
            self.assertNotIn(PERMIT, self.content(self.ada, T)["programs"])
            self.assertNotIn("create", self.content(self.ada, "/Agent")["programs"])
            for path in (T, self.papers):
                self.assertEqual(self.call(self.ada, path, "execute", command="echo hi"), 1)
                self.over(1, path)
            self.say("hello")
            self.settled(self.ada)
            self.before, self.last = self.everything(), self.ada._last_execution()
            self.service.close_life("ada")

    def everything(self):
        found, ahead = {}, ["/"]
        with self.ada._world_lock:
            world = self.ada.world
            while ahead:
                path = ahead.pop()
                for name, obj in world.components(world.resolve(path)):
                    ahead.append(f"{path.rstrip('/')}/{name}")
                    found[ahead[-1]] = world.content(obj)
        return found

    def renewals(self):
        return [one for one in self.records(self.ada, after=self.last) if one.path == "/App" and one.arguments.get("value", {}).get("kind") == RENEWED]

    def test_it_gets_what_a_new_one_has_and_stays_as_it_is(self):
        self.ada = self.service.life("ada")
        self.settled(self.ada)
        Identity("cy")
        now, new = self.everything(), self.content(self.service.life("cy"), T)
        records = list(self.records(self.ada, after=self.last))
        self.assertEqual([one.arguments["value"]["component"] for one in self.renewals()],
                         ["App", *(component.name for component in COMPONENTS if component.name != "terminal"), "terminal"])
        self.assertEqual({one.cause.kind for one in self.renewals()}, {"external event"})
        self.assertEqual([one.number for one in records if (one.path, one.program) == ("/Agent", "tick")][:1],  # after all of them
                         [next(one.number for one in records if one.number > self.renewals()[-1].number and one.path == "/Agent")])
        for name in ("programs", "permissions", CONSENTING, "requests", "last_request"):
            self.assertEqual(now[T][name], new[name], name)
        self.assertEqual((now[self.papers][CONSENTING], now[self.papers]["here"]), ([on_host(USER)], True))
        for path, own in self.before.items():
            if path.startswith("/App") and PERMIT in now[path].get("programs", {}):
                kept = {name: value for name, value in own.items() if name not in ("programs", "permissions")}
                self.assertEqual({name: now[path][name] for name in kept}, kept, path)
                self.assertLessEqual(own["programs"].items(), now[path]["programs"].items())
            elif path == "/Agent":
                new_ones = ("create", *accessories.PROGRAMS, "permit")
                self.assertEqual({name: value for name, value in now[path]["programs"].items() if name not in new_ones}, own["programs"])
                self.assertEqual({name: value for name, value in now[path]["permissions"].items() if name not in new_ones}, own["permissions"])
            elif path.startswith("/Agent/behavior_tree/"):  # but for the thresholds of what the tick triggered
                self.assertEqual([now[path].get(name) for name in ("kind", "action", "programs")], [own.get(name) for name in ("kind", "action", "programs")])
            elif path == "/Agent/memory":
                self.assertEqual(now[path] | {"records": 0, "lines": ""}, own | {"records": 0, "lines": ""})
                self.assertGreater(now[path]["records"], own["records"])  # what the tick recorded
                self.assertTrue(now[path]["lines"].startswith(own["lines"]))
            elif path not in ("/Agent/blackboard", "/Agent/behavior_tree"):
                self.assertEqual(now[path], own, path)
        for path in (T, self.papers):
            for program, given in ((PERMIT, {"kind": ALLOW, "content": {"program": "execute"}}), (CONSENT, {"kind": ALLOW_ONCE, "content": {"request": 1}})):
                with self.assertRaisesRegex(Refused, "does not let"):
                    self.call(self.ada, path, program, participant=on_host(USER), **given)
            self.assertEqual(self.call(self.ada, path, "execute", command="echo hi"), 2)  # as before
            self.assertEqual((self.over(2, path)["output"], self.content(self.ada, path)["requests"]), ("hi\n", []))
            self.assertTrue(self.decide(WITHDRAW, path, program="execute")["entered"])
            with self.assertRaisesRegex(Refused, "does not let"):
                self.call(self.ada, path, "execute", command="echo hi")
            self.assertEqual(self.requested(path=path), 1)
        self.assertEqual(self.call(self.ada, "/Agent", "create", name="tool", content={"programs": {"go": "def run(me, a): return 7"}}), "/tool")
        self.assertEqual(self.call(self.ada, "/tool", "go"), 7)

        self.settled(self.ada)
        self.restarted()
        self.settled(self.ada)
        self.assertEqual(len(self.renewals()), len(COMPONENTS) + 1)  # once, and the App itself

    def test_nothing_is_executed_between(self):
        """A node has a command executed for the very event that changes the Terminal: the Agent does that when all has what it has now."""
        condition = [{"item": {"what": f"external event terminal/{RENEWED}", "object": None}, "direction": "not below", "threshold": 0}]
        action = {"kind": "call", "path": T, "program": "execute", "arguments": {"command": "echo hi"}}
        with before_consent(), mock.patch.object(LifeConsent, "renew"):
            self.ada = self.service.life("ada")
            node = self.call(self.ada, "/Agent/behavior_tree", "add", kind="leaf", condition=condition, action=action, position=0)
            self.service.close_life("ada")
        self.ada = self.service.life("ada")
        self.settled(self.ada)
        [record] = [one for one in (self.content(self.ada, f"/Agent/memory/{name}") for name in self.names(self.ada, "/Agent/memory")) if one.get("node") == node]
        self.assertEqual(record["result"]["returned"], "success")
        self.over(2)
        [executed] = [one for one in self.records(self.ada, after=self.last) if one.path == T and one.program == "execute"]
        self.assertGreater(executed.number, self.renewals()[-1].number)

    def test_the_world_does_not_go_on_without_it(self):
        told = self.told()
        folder = Identity("ada").world_storage
        with mock.patch.object(initial_state, "renew", side_effect=ValueError("no")):
            life = self.service.life("ada")
            self.assertIsNone(life.world)
        self.assertTrue(any("did not get what it has in this version" in text for text in told()))
        self.assertEqual([one.name for one in folder.parent.iterdir() if one.is_dir()], [folder.name])  # it is not put aside
        self.service.close_life("ada")
        self.ada = self.service.life("ada")
        self.assertIsNotNone(self.ada.world)
        self.assertIn(PERMIT, self.content(self.ada, T)["programs"])


del TalkCase, ConsentCase, AskFirstCase


if __name__ == "__main__":
    unittest.main()
