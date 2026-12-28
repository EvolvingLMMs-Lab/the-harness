"""The Agent of the world is what answers in the product: whatever comes in is an event of the world and nothing else, the model executes only when
a node wakes it, and the frontends read the world. The model is a `StandIn`; the lives, the service and the routes are the real ones."""

from __future__ import annotations

import hashlib
import json
import threading
import time
import traceback
import unittest
from datetime import datetime, timezone
from unittest import mock

from test_life_chat import AGENT, PERSON, TalkCase, on_host  # first: it finds the packages
from test_life_world import LifeWorldCase, until

from earlier_agent import earlier_world, without_consent
from harness.sdk import Problem, chat_model
from harness_agent import host
from harness_agent.agent import Reply
from harness_agent.agent.behavior_tree import STEPS
from harness_agent.memory.state import Identity
from harness_agent.places.chats import MAIN
from harness_agent.runtime import world_ask
from harness_agent.runtime.life_world import NO_MODEL
from harness_agent.runtime.world_exchange import USER
from harness_agent.world import Model
from harness_agent.world.programs import shortened
from test_world_agent_wake import calls_in, cause_in
from harness_external_agents.acp import AcpError
from world_entries import add, asked

CHAT = "/App/chat"


def answers(text, participant=None):
    """What a model does that is woken by a message: it reads the conversation and then sends one there, one execution after another."""
    who = participant or on_host(USER)

    def answer(context, _call, _stopped):
        if "external event chat/message" not in cause_in(context):
            return Reply()
        done = [entry["program"] for entry in context if entry["from"] == "call"]
        return Reply([asked(CHAT, "read", participant=who)] if not done else
                     [asked(CHAT, "send", participant=who, content={"text": text})] if done == ["read"] else [])

    return answer


class Handler:
    """The connection of a frontend that is sent events."""

    def __init__(self):
        self.payloads = []
        self.wfile = self

    def send_response(self, _status):
        pass

    send_header = lambda self, *_: None  # noqa: E731
    end_headers = flush = lambda self: None

    def write(self, data):
        if data.startswith(b"event: chat"):
            self.payloads.append(json.loads(data.decode("utf-8").split("data: ", 1)[1]))


class AgentCase(TalkCase):
    def setUp(self):
        """Every execution of the model that begins anywhere in these tests is one of a wake."""
        begin, self.begun = Model.begin, []

        def noted(model, *given, **named):
            self.begun.append([(frame.name, frame.filename.replace("\\", "/").rpartition("harness_agent/")[2]) for frame in traceback.extract_stack()])
            return begin(model, *given, **named)

        patched = mock.patch.object(Model, "begin", noted)
        patched.start()
        self.addCleanup(patched.stop)
        super().setUp()
        self.addCleanup(self.only_by_wakes)
        for life in (self.ada, self.bo):  # what a new world has to begin with is over
            self.settled(life)
            life.given_ask.asked.clear()

    def only_by_wakes(self):
        for stack in self.begun:
            self.assertIn(("_ask_and_call", "agent/executions.py"), stack)

    def records_shown(self, **body):
        return [(row["event"], row["text"]) for row in self.ask("chat", **body)["records"]]

    def old_side(self, life):
        """What is in the folder of the conversations before there was a world."""
        folder = life.identity.directory / "sessions"
        return {str(file.relative_to(folder)): file.read_bytes() for file in folder.rglob("*") if file.is_file()}

    def file(self, life, name):
        return hashlib.sha256((life.identity.world_storage / name).read_bytes()).hexdigest()

    def everything(self, life):
        return {name: self.file(life, name) for name in ("world.db", "app.db", "agent.db")}


class SaidTests(AgentCase):
    def test_a_message_is_answered_by_the_agent(self):
        mind, before = self.ada.given_ask, self.old_side(self.ada)
        answer, handler = answers("hello back"), Handler()

        def shown_first(context, *given):
            # The frontend is given how it is and not each change: the wake goes on until it was shown that it does.
            until(lambda: any(payload["busy"] for payload in handler.payloads))
            return answer(context, *given)

        mind.answer = shown_first
        thread = threading.Thread(target=host.api["stream"](self.server, {"identity": "ada"}), args=(handler,), daemon=True)
        thread.start()
        self.assertTrue(until(lambda: handler.payloads))
        said = self.say("hello", client_id="c1")
        self.assertEqual(said["message_id"], f"/App/{PERSON}/1")
        self.comes(self.ada, PERSON, (on_host(USER), "hello", "received"), (AGENT, "hello back", "sent"))
        self.settled(self.ada)

        first = next(context for context in mind.asked if "external event chat/message" in cause_in(context))
        written = {one.result for program in ("write_facts", *STEPS, "write_cause") for one in self.records(self.ada, program=program)}
        self.assertEqual({entry["from"] for entry in first}, {"node"})
        self.assertLessEqual({shortened(entry["text"]) for entry in first}, written)  # all of it was written by nodes
        self.assertIn(f"/App/{PERSON}/1", cause_in(first))

        shown = self.ask("chat")
        self.assertEqual([(row["seq"], row["event"], row["text"], row["state"], row["from_owner"] if row["event"] == "user" else None)
                          for row in shown["records"]], [(1, "user", "hello", "received", True), (2, "reply", "hello back", "sent", None)])
        self.assertEqual((shown["busy"], shown["live"], shown["state"], shown["problem"]), (False, None, "running", None))
        self.assertTrue(until(lambda: [row["text"] for payload in handler.payloads for row in payload["records"] if row.get("state") != "sending"]
                              == ["hello", "hello back"]), handler.payloads)
        self.assertTrue(any(payload["busy"] for payload in handler.payloads))
        self.assertTrue(until(lambda: not handler.payloads[-1]["busy"]))
        self.assertEqual(self.old_side(self.ada), before)
        self.assertNotIn("chats.db", " ".join(before))

    def test_a_text_that_is_no_call_is_sent_by_nobody(self):
        self.ada.given_ask.answer = lambda *_: Reply(text="hello back")
        self.say("hello")
        self.settled(self.ada)
        self.assertGreaterEqual(len(self.ada.given_ask.asked), 1)
        self.assertEqual(self.records_shown(), [("user", "hello")])

    def test_two_messages_are_two_wakes(self):
        go = threading.Event()
        self.addCleanup(go.set)

        def answer(context, call, stopped):
            text = cause_in(context)
            if f"/App/{PERSON}/" in text and "external event" in text and not calls_in(context):
                number = text.split(f"/App/{PERSON}/")[1].split(",")[0]
                return Reply([asked(f"/App/{PERSON}/{number}", "read")])
            go.wait(20)
            return Reply()

        mind = self.ada.given_ask
        mind.answer = answer
        self.say("the first")
        self.say("the second")
        self.assertTrue(until(lambda: sum(len(calls_in(context)) == 1 for context in mind.asked) == 2))
        self.assertEqual(self.ask("chat")["busy"], True)
        # What each was woken for, and what came of the call it made. The conversation that both have goes on, so the second also has the first message.
        first, second = sorted((json.dumps([cause_in(context), *calls_in(context)]) for context in mind.asked if len(calls_in(context)) == 1),
                               key=lambda text: "the first" not in text)
        self.assertTrue("the first" in first and "the second" not in first)
        self.assertTrue("the second" in second and "the first" not in second)
        go.set()
        self.settled(self.ada)
        self.assertEqual(self.content(self.ada, "/Agent")["contexts"], {})

    def test_another_agent_is_answered_the_same_way(self):
        self.ada.given_ask.answer = answers("hello bo", on_host("bo"))
        path = self.send(self.bo, "ada", "hello ada")
        self.becomes(self.bo, path, "sent")
        self.comes(self.ada, "chat/harness:bo", (on_host("bo"), "hello ada", "received"), (AGENT, "hello bo", "sent"))
        self.comes(self.bo, "chat/harness:ada", (AGENT, "hello ada", "sent"), (on_host("ada"), "hello bo", "received"))
        chat = next(row["chat"] for row in self.ask("chats")["chats"] if row["thing"] == "private:bo")
        self.assertEqual(self.records_shown(chat=chat), [("user", "hello ada"), ("reply", "hello bo")])

    def test_what_a_platform_brings_is_answered_there(self):
        echo = self.connected(self.ada)
        for thing in ("private:stranger", "group:g"):
            name = f"echo/{thing}"
            with self.subTest(thing):
                self.ada.given_ask.answer = lambda context, _call, _stopped: Reply(
                    [asked(f"/App/{name}", "send", content={"text": f"hello {thing}"})] if not calls_in(context) and f"/App/{name}/1" in cause_in(context) else [])
                self.ada.tell("echo", self.entry(thing, message=thing))
                self.assertTrue(until(lambda: ("echo.send", {"text": f"hello {thing}"}, thing) in echo.did))
                self.assertTrue(until(lambda: [state for *_, state in self.talk(self.ada, name)] == ["received", "sent"]))
                self.settled(self.ada)
        self.assertFalse((self.ada.identity.directory / "approvals.json").exists())
        self.assertEqual(len(echo.did), 2)

    def test_a_question_and_its_answer(self):
        self.ada.given_ask.answer = answers("four")
        got = self.ask("dialogue", text="two and two?")
        self.assertEqual((got["answer"], got["messages"], got["session"]), ("four", ["four"], MAIN))
        self.ada.given_ask.answer = mock.Mock(side_effect=RuntimeError("the line is dead"))
        with self.assertRaises(Problem) as failed:
            self.ask("dialogue", text="and now?")
        self.assertIn("the line is dead", str(failed.exception))
        self.assertEqual(self.ask("life")["problem"]["state"], "failed")
        self.assertEqual(self.records_shown(), [("user", "two and two?"), ("reply", "four"), ("user", "and now?")])
        self.ada.pause()
        with self.assertRaises(Problem) as stopped:
            self.ask("dialogue", text="hello?")
        self.assertEqual(stopped.exception.code, "stopped")
        self.server.background = {}
        with self.assertRaises(Problem) as missing:
            self.ask("dialogue", text="anybody?")
        self.assertEqual(missing.exception.code, "no_life")

    def test_a_wake_is_stopped(self):
        waiting = threading.Event()

        def answer(_context, _call, stopped):
            waiting.set()
            self.assertTrue(stopped.wait(20))
            raise RuntimeError("cut off")

        self.ada.given_ask.answer = answer
        self.say("hello")
        self.assertTrue(waiting.wait(20))
        shown = self.ask("chat")
        self.assertEqual((shown["busy"], shown["stopping"], shown["live"]["text"], self.ask("life")["busy"]), (True, False, "", [MAIN]))
        self.assertTrue(self.ask("stop")["stopped"])
        self.settled(self.ada)
        shown = self.ask("chat")
        self.assertEqual((shown["busy"], shown["live"], shown["problem"]), (False, None, None))
        self.assertEqual(self.content(self.ada, "/Agent")["contexts"], {})
        self.assertEqual([one.result["ended"] for one in self.records(self.ada, program="wake")][-1], "stopped")
        self.assertFalse(self.ask("stop")["stopped"])

    def test_nothing_goes_on_by_itself(self):
        """Two hours of the clock of the world: the behavior tree is walked by it, and as nothing is to be done nothing is executed."""
        now = [time.time()]
        life = self.made(Identity("cy"), clock=lambda: now[0])
        life.start()
        self.settled(life)
        self.begun.clear()
        ticks = len(self.records(life, program="tick"))
        for _ in range(8):
            now[0] += 900
            life._rearm_loop()
            # The clock event that is due has occurred. `_next_due` does not say that: what is past is due at once, so later than now.
            self.assertTrue(until(lambda: life._world_due is not None and life._world_due > now[0]))
            self.settled(life)
        self.assertEqual((self.records(life, program="tick")[ticks:], self.begun), ([], []))
        names = {thread.name for thread in threading.enumerate() if "cy" in thread.name}
        self.assertEqual(names, {"life-cy"})


class StoppedTests(AgentCase):
    def setUp(self):
        super().setUp()
        self.echo = self.connected(self.ada)

    def both_come(self):
        """A message of the person, and one of a stranger on a platform."""
        queued = self.say("hello", client_id="c1")
        self.assertEqual(queued["queued"], "c1")
        self.ada.tell("echo", self.entry("private:u1"))
        self.assertTrue(until(lambda: len(self.ada.entering()) == 2))
        return queued

    def came(self, life):
        return [one.arguments["events"][0]["value"]["object"] for one in self.records(life, program="tick")
                if one.arguments["events"][0]["event"] == "external event"]

    def test_a_pause(self):
        waiting = threading.Event()
        self.ada.given_ask.answer = lambda _context, _call, stopped: (waiting.set(), stopped.wait(20), Reply())[2]
        self.ask("exchange", component="calendar", kind="create", content={"text": "tea", "time": time.time() + 2})
        self.assertTrue(waiting.wait(20))
        self.assertEqual(self.ask("pause")["state"], "paused")
        self.assertEqual((self.ada.executing(), self.content(self.ada, "/Agent")["contexts"]), (False, {}))
        self.ada.given_ask.asked.clear()
        still, before = self.everything(self.ada), len(self.came(self.ada))
        self.both_come()
        self.assertEqual(self.ask("life")["entering"], 2)
        shown = self.ask("chat")
        self.assertEqual((shown["records"], [row["text"] for row in shown["waiting"]], shown["state"]), ([], ["hello"], "paused"))
        time.sleep(2.5)  # the time of the entry passes
        self.assertEqual((self.everything(self.ada), self.ada.given_ask.asked), (still, []))
        file = self.ada.identity.directory / "world-entering.json"
        self.assertEqual(len(json.loads(file.read_text(encoding="utf-8"))), 2)

        self.service.close_life("ada")
        ada = self.service.life("ada")
        self.connected(ada)
        self.assertEqual((ada.state(), len(ada.entering()), ada.given_ask.asked), ("paused", 2, []))
        self.assertEqual(self.everything(ada), still)
        self.assertEqual(self.ask("resume")["state"], "running")
        self.settled(ada)
        self.assertEqual(self.came(ada)[before:], [f"/App/{PERSON}/1", "/App/echo/private:u1/1"])
        self.assertEqual([(row["text"], row["client_id"]) for row in self.ask("chat")["records"]], [("hello", "c1")])
        self.assertEqual((ada.entering(), json.loads(file.read_text(encoding="utf-8"))), ([], []))
        self.assertEqual(self.content(ada, "/App/calendar/1")["state"], "due")
        self.assertEqual(len(self.records(ada, program="come_due")), 1)
        self.assertTrue(any(f"/App/{PERSON}/1" in text for text in ada.given_ask.texts()))

    def test_what_became_of_a_message_is_known_when_the_world_goes_on(self):
        go, act = threading.Event(), self.echo.act
        self.addCleanup(go.set)
        self.echo.act = lambda *given: (go.wait(20), act(*given))[1]
        path = self.call(self.ada, "/App/echo", "send", account="u1", content={"text": "hey"})
        self.settled(self.ada)
        self.ada.pause()
        go.set()
        self.assertTrue(until(lambda: self.ada._entering))
        self.assertEqual(self.content(self.ada, path)["state"], "sending")
        self.service.close_life("ada")
        ada = self.service.life("ada")
        ada.resume()
        self.assertEqual(self.becomes(ada, path, "sent", "not sent")["state"], "sent")
        self.assertEqual(len(self.echo.did), 1)

    def test_no_model_that_can_execute(self):
        for why in (NO_MODEL,):
            with self.subTest(why):
                state = [why]
                self.ada.given_ask.answer = lambda context, *_: Reply([asked("/Agent", "adjacent_objects")] if not calls_in(context) else [])
                self.ada._model_state = lambda _name: state[0]
                self.ada.identity.set_setting("model", "chosen-by-the-user")
                own = self.ada.identity.own()
                self.assertTrue(until(lambda: self.ada._world_stopped == why))
                self.settled(self.ada)
                self.ada.given_ask.asked.clear()
                still, before = self.everything(self.ada), len(self.came(self.ada))
                self.both_come()
                self.assertEqual((self.ask("life")["state"], self.ask("chat")["state"], self.ask("life")["paused"]), (why, why, False))
                self.assertEqual((self.everything(self.ada), self.ada.given_ask.asked), (still, []))
                state[0] = ""  # nothing says that there is one now
                self.assertTrue(until(lambda: not self.ada.entering(), 15))
                self.settled(self.ada)
                self.assertEqual(len(self.came(self.ada)) - before, 2)
                self.assertTrue(self.ada.given_ask.asked)
                self.assertEqual((self.ask("life")["state"], self.ada.identity.own()), ("running", own))

    def test_a_new_agent_without_a_model(self):
        self.service.close_life("bo")
        with mock.patch.object(host.background(self.server).__class__, "make", autospec=True) as make:
            state = [NO_MODEL]
            make.side_effect = lambda _service, identity: self.made(identity, model_state=lambda _name: state[0])
            Identity("cy")
            life = self.service.life("cy")
        self.assertEqual((life.state(), self.records(life), self.names(life, "/App/chat")), (NO_MODEL, [], []))
        self.assertEqual(self.ask("chat", identity="cy")["records"], [])
        self.ask("say", identity="cy", text="hello")
        state[0] = ""
        self.assertTrue(until(lambda: life.world.begun() and self.names(life, f"/App/{PERSON}") == ["1"], 15))
        self.assertEqual(self.names(life, "/App/chat"), [f"harness:{USER}", "harness:ada", "harness:bo"])

    def test_what_a_new_agent_without_a_model_has_cannot_be_read_yet(self):
        """Its memory, behavior tree and blackboard are there when its world has begun: until then the routes say that, and what to do."""
        self.service.close_life("bo")
        with mock.patch.object(host.background(self.server).__class__, "make", autospec=True) as make:
            state = [NO_MODEL]
            make.side_effect = lambda _service, identity: self.made(identity, model_state=lambda _name: state[0])
            Identity("cy").begin_with("Remember citrus")
            life = self.service.life("cy")
        self.assertEqual(life.state(), NO_MODEL)
        for route in ("memory", "behavior_tree", "blackboard"):
            with self.subTest(route), self.assertRaises(Problem) as refused:
                self.ask(route, identity="cy")
            problem = refused.exception
            self.assertEqual((problem.code, problem.reason), ("not_begun", "the world of this agent has not begun: no model"))
            self.assertIn("the-harness model", problem.fix)
            self.assertNotIn("refresh", problem.fix)
        state[0] = ""
        self.assertTrue(until(lambda: life.world.begun(), 15))
        self.settled(life)
        self.assertEqual([record["text"] for record in self.ask("memory", identity="cy", text="citrus")["records"]], ["Remember citrus"])
        self.assertTrue(self.ask("behavior_tree", identity="cy")["nodes"])
        self.assertIn("items", self.ask("blackboard", identity="cy"))
        with self.assertRaises(Problem) as refused:  # what is not there in a world that has begun is as before
            host._read_there(self.server, {"identity": "cy"}, "/Agent/none", "read")
        self.assertEqual(refused.exception.code, "not_read")

    def test_the_quota_is_used_up(self):
        self.ask("usage", limit=1.0)
        mind, model = self.ada.given_ask, self.ada.world_model
        model.report(model.begin(None), {"cost_usd": 5.0}, finished=True)
        self.begun.pop()  # by the test itself
        self.assertEqual(self.ask("life")["state"], "out of quota")
        mind.asked.clear()
        records = self.content(self.ada, "/Agent/memory")["records"]
        self.say("hello")
        self.settled(self.ada)
        self.assertEqual((mind.asked, self.records_shown()), ([], [("user", "hello")]))
        self.assertGreater(self.content(self.ada, "/Agent/memory")["records"], records)
        record = self.content(self.ada, f"/Agent/memory/{records + 1}")
        self.assertEqual((record["result"]["ended"], record["result"]["executed"]), ("not begun", False))
        self.assertIsNone(self.ask("life")["problem"])

        still = self.everything(self.ada)
        self.ask("usage", fill=True)
        time.sleep(1)
        self.assertEqual((self.everything(self.ada), mind.asked, self.ask("life")["state"]), (still, [], "running"))
        self.say("again")
        self.settled(self.ada)
        self.assertTrue(mind.asked)


class DueTests(LifeWorldCase):
    def test_an_entry_that_comes_due_reaches_the_agent(self):
        now = [1_790_000_000.0]
        life = self.made(Identity("ada"), clock=lambda: now[0])
        life.start()
        self.settled(life)
        for by in ("owner", "bo"):
            with self.subTest(by):
                entry = add(life, "tea", now[0] + 60, by=by, repeat="daily")["id"]
                self.settled(life)
                for day in range(2):
                    life.given_ask.asked.clear()
                    ticks = len(self.records(life, program="tick"))
                    now[0] = self.content(life, entry)["waits"][0]["time"]
                    life._rearm_loop()
                    self.assertTrue(until(lambda: self.content(life, entry)["due"] == now[0]))
                    self.settled(life)
                    self.assertEqual(self.names(life, entry), ["due"])
                    self.assertEqual(self.call(life, f"{entry}/due", "read"), {"participant": self.content(life, entry)["creator"], "entry": entry, "due": now[0]})
                    causes = [event["value"]["object"]["path"] for tick in self.records(life, program="tick")[ticks:]
                              for event in tick.arguments["events"] if event["event"] == "signal"]
                    self.assertEqual(causes.count(f"{entry}/due"), 1)
                    if day == 0:  # later a node that grew can handle it
                        self.assertTrue(any(f"{entry}/due" in text for text in life.given_ask.texts()), life.given_ask.texts())
        self.assertEqual([row["done"] for row in life.calendar.rows()], [self.content(life, row["id"])["due"] for row in life.calendar.rows()])


class EarlierWorldTests(LifeWorldCase):
    """A world that an earlier version began goes on with the Agent of this one."""

    def earlier(self):
        identity = Identity("ada")
        (identity.world_directory / "note.txt").write_bytes(b"kept")
        clock = time.time
        with earlier_world(identity, clock) as (world, agent):
            from harness_agent.app import exchanged

            for number in range(3):
                world.event_occurred("external event", exchanged("chat", "message", participant=on_host(USER), content={"text": str(number)}, id=str(number)))
            agent.call("/App/chat", "send", {"participant": on_host(USER), "content": {"text": "yes"}})
            agent.call("/App/calendar", "create", {"text": "tea", "time": clock() + 9000})
            agent.call("/App/browser", "subscribe", {"url": "http://127.0.0.1:9/feed"})
            agent.call("/App/terminal", "execute", {"command": "echo hi"})
            agent.call("/App/showcase", "publish", {"title": "Rain", "kind": "text", "body": "it rains"})
            world.event_occurred("external event", exchanged("tasks", "create", participant=on_host(USER), content={"text": "water the plants"}))
            world.event_occurred("clock event")
            for step in ("App", "calendar"):
                agent.move(step)
            return self.inside(world), agent.number

    @staticmethod
    def inside(world):
        """The content of every object but the Agent and what it contains, and where the Agent is."""
        found, ahead = {}, [("", None)]
        while ahead:
            path, container = ahead.pop()
            for name, obj in world.components(container):
                here = f"{path}/{name}"
                if here != "/Agent":
                    found[here] = {name: value for name, value in world.content(obj).items() if name != "accounts"}  # what it is called comes after
                    ahead.append((here, obj))
        return found | {"at": world.path(world.location(world.resolve("/Agent")))}

    def stayed(self, world, before):
        """Nothing is another, but for what an object of the App has besides since participants decide who may call its programs, and for who may have a
        command executed (`test_life_consent`)."""
        now = self.inside(world)
        for path in (path for path in now if path != "at" and "permit" in now[path].get("programs", {})):
            now[path] = without_consent(now[path])
        for field in ("programs", "permissions"):  # the App itself installs and removes since then
            now["/App"][field] = {name: now["/App"][field][name] for name in before["/App"][field]}
        now["/App/terminal"]["permissions"]["execute"] = before["/App/terminal"]["permissions"]["execute"]
        self.assertEqual(now, before)

    def opened_now(self):
        """What is sent out is held back, so that nothing answers it."""
        life = self.life(start=False)
        never = threading.Event()
        self.addCleanup(never.set)
        for component, kind in (("chat", "message"), ("terminal", "execute"), ("showcase", "work"), ("browser", "open")):
            life.register_outside(component, kind, lambda request: (request.closing.wait(60), never.wait(0), ("sent", {}))[2])
        life.feeds.look_if_due = lambda _now: None
        life.start()
        return life

    def test_it_goes_on_with_the_new_agent(self):
        before, start = self.earlier()
        life = self.opened_now()
        with life._world_lock:
            self.stayed(life.world, before)
            self.assertEqual(len(before["/App/tasks"]["lists"]) > 0, True)
        self.assertEqual(before["at"], "/App/calendar")
        self.assertEqual(self.names(life, "/Agent"), ["behavior_tree", "blackboard", "memory", "hair", "clothes", "face", "eyes"])  # and what it looks like
        self.assertEqual(self.names(life, "/Agent/behavior_tree"), ["1"])
        self.assertEqual(self.names(life, "/Agent/behavior_tree/1"), ["1", "2"])
        first = next(iter(self.records(life, after=start - 1)))
        self.assertEqual((first.program, first.number), ("start", start))
        self.assertIsNotNone(first.ended)
        self.assertEqual(life.world.unfinished(), [])

        new = self.life("bo")
        for what in ("programs", "permissions"):
            with self.subTest(what):
                one, other = (self.content(each, "/Agent")[what] for each in (life, new))
                ids = [each.world.resolve("/Agent").id for each in (life, new)]
                self.assertEqual(json.dumps(one).replace(ids[0], "ME"), json.dumps(other).replace(ids[1], "ME"))
        for path in ("/Agent/behavior_tree", "/Agent/behavior_tree/1", "/Agent/behavior_tree/1/1", "/Agent/blackboard", "/Agent/memory"):
            self.assertEqual(set(self.content(life, path)), set(self.content(new, path)), path)
        self.assertEqual([one["program"] for one in self.content(life, "/Agent")["waits"]], ["tick"] * 3)

        self.settled(life)
        life.given_ask.asked.clear()
        self.assertTrue(self.said(life, "and now").entered)
        self.settled(life)
        self.assertTrue(any(f"/App/{PERSON}/5" in text for text in life.given_ask.texts()))
        self.assertEqual([row["text"] for row in life.world_chat.page(MAIN)["records"]], ["0", "1", "2", "yes", "and now"])

        life.close()
        still = self.disk(life)
        life = self.opened_now()
        self.settled(life)
        life.close()
        self.assertEqual({name: value for name, value in self.disk(life).items() if name.endswith(".db")},
                         {name: value for name, value in still.items() if name.endswith(".db")})

    def said(self, life, text):
        from harness_agent.app import exchanged

        return life.world_event(exchanged("chat", "message", participant=on_host(USER), content={"text": text}), wait=20)

    def test_a_paused_one_waits_as_it_is(self):
        before, _ = self.earlier()
        identity = Identity("ada")
        (identity.directory / "life-state.json").write_text(json.dumps({"paused": True, "intentions": ["kept"]}), encoding="utf-8")
        life = self.opened_now()
        self.assertEqual(self.names(life, "/Agent"), [])
        self.assertEqual(len(life.world_chat.page(MAIN)["records"]), 4)
        life.resume()
        self.assertEqual(self.names(life, "/Agent"), ["behavior_tree", "blackboard", "memory", "hair", "clothes", "face", "eyes"])  # and what it looks like
        with life._world_lock:
            self.stayed(life.world, before)
        self.assertEqual(json.loads((identity.directory / "life-state.json").read_text(encoding="utf-8"))["intentions"], ["kept"])

    def test_cut_short_it_is_brought_to_its_end(self):
        """The process ended after the Agent was another and before the execution of `start` was over."""
        from harness_agent.world import UnfinishedExecution

        self.earlier()
        with mock.patch.object(UnfinishedExecution, "end", side_effect=OSError("cut")), mock.patch("builtins.print"):
            life = self.opened_now()
            self.assertIsNone(life.world)
            life.close()
        life = self.opened_now()
        self.assertEqual(life.world.unfinished(), [])
        self.assertEqual(self.names(life, "/Agent/behavior_tree/1"), ["1", "2"])



class ExternalTests(AgentCase):
    """The model is an external agent. What it answers is what the test says; the process is not started."""

    def setUp(self):
        super().setUp()
        life = self.ada
        life.given_ask = None
        life.model_factory = lambda name=None, **_more: chat_model({"backend": "acp", "agent": "acp:claude-acp", "model": name or "default"})
        self.asked, self.error = [], None
        for patched in (mock.patch.object(world_ask, "first", lambda _name: self.run_agent),
                        mock.patch("harness.model_list.select", return_value={"provider": "acp:claude-acp", "model": "default"})):
            patched.start()
            self.addCleanup(patched.stop)

    def run_agent(self, chat, _tools, *, world_model, on_begin, cwd, on_asked, on_refused, **_more):
        execution = world_model.begin(chat)
        try:
            on_begin(execution)
            self.asked.append((chat.model, cwd))
            on_asked()
            if self.error is not None:
                on_refused()
                raise self.error
            return ""
        finally:
            world_model.report(execution, {"cost_usd": 0.0}, finished=True)

    def reached(self, until_when, said="You've hit your limit"):
        data = {} if until_when is None else {"resetsAt": datetime.fromtimestamp(until_when, timezone.utc).isoformat().replace("+00:00", "Z")}
        self.error = AcpError(-32003, said, data)

    def comes_to_nothing(self):
        self.say()
        self.settled(self.ada)

    def test_it_works_in_the_work_directory(self):
        self.comes_to_nothing()
        self.assertEqual(self.asked[0], ("default", str(self.ada.identity.world_directory)))

    def test_a_limit_of_the_account_holds_until_it_resets(self):
        until_when = int(time.time()) + 3600
        self.ada.world_model.change(limit=30)
        self.reached(until_when)
        self.comes_to_nothing()
        self.assertEqual(len(self.asked), 1)
        shown, quota = self.ask("life"), self.ada.world_model.change()
        self.assertEqual((shown["state"], shown["problem"]["code"], shown["problem"]["until"], shown["quota"]["left"]), ("plan limit", "plan_limit", until_when, 100))
        self.error = None
        self.comes_to_nothing()
        self.comes_to_nothing()
        self.assertEqual((len(self.asked), self.ada.world_model.change()), (1, quota))  # nothing executed, and the quota is as it was
        last = max((one for one in self.records(self.ada, program="wake")), key=lambda one: one.number)
        self.assertEqual(last.result["ended"], "not begun")
        # When it is over it executes again, for what comes then.
        self.ada._limited = (self.ada._limited[0], time.time() - 1)
        self.comes_to_nothing()
        self.assertEqual((len(self.asked), self.ask("life")["state"], self.ask("life")["problem"]), (2, "running", None))

    def test_whoever_waits_for_the_answer_is_told_why_there_is_none(self):
        self.reached(None)
        with self.assertRaisesRegex(Exception, "hit your limit"):
            self.ask("dialogue", text="hi", timeout=60)

    def test_another_model_is_not_held_by_it(self):
        self.reached(time.time() + 3600)
        self.comes_to_nothing()
        self.assertEqual(self.ask("life")["state"], "plan limit")
        self.error, chosen = None, ("other", None, {})
        with mock.patch.object(self.ada, "_chosen_model", lambda: chosen):
            self.ada._rearm_loop()  # as when a setting of the identity was written
            self.settled(self.ada)
            self.assertEqual((self.ask("life")["state"], self.ask("life")["problem"]), ("running", None))
            self.comes_to_nothing()
        self.assertEqual([model for model, _ in self.asked], ["default", "other"])

    def test_a_limit_without_a_time_is_tried_again_with_what_comes_next(self):
        self.reached(None)
        self.comes_to_nothing()
        self.comes_to_nothing()
        self.assertEqual((len(self.asked), self.ask("life")["state"], self.ask("life")["problem"]["code"]), (2, "running", "plan_limit"))

    def test_what_is_no_part_of_the_plan_is_called_so(self):
        said = "Third-party apps now draw from your extra usage, not your plan limits."
        self.error = AcpError(-32603, f"API Error: 400 {said}")
        self.comes_to_nothing()
        problem = self.ask("life")["problem"]
        self.assertEqual((problem["code"], said in problem["error"], len(self.asked), self.ask("life")["state"]), ("extra_usage", True, 1, "running"))

    def test_how_many_at_once_is_a_setting(self):
        self.assertEqual(self.ada._at_once._limit(), 4)
        self.ada.identity.set_setting("wakes_at_once", 2)
        self.assertEqual(self.ada._at_once._limit(), 2)


del TalkCase


if __name__ == "__main__":
    unittest.main()
