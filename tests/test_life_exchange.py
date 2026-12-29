"""The platform of the host (harness_agent.runtime.world_exchange): what one participant does reaches the App of an agent, whether it is
the person at a frontend or another agent. A real `Service` with a real `Life` for each agent; no model is asked."""

from __future__ import annotations

import ast
import inspect
import json
import os
import textwrap
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from said import said, words
from test_life_world import LifeWorldCase, until  # first: it finds the packages
from test_world_objects import everything

from harness.sdk import Problem
from harness_agent import host
from harness_agent.app import AGENT, participant_name
from harness_agent.app.chat import RECEIVED, SENDING
from harness_agent.memory.state import Identity, identifier
from harness_agent.runtime import life as life_module, world_exchange, world_outside
from harness_agent.runtime.life import Service
from harness_agent.runtime.world_exchange import PLATFORM, USER
from harness_agent.world import NoSuchObject
from world_entries import given


def on_host(account):
    return {"platform": PLATFORM, "account": account}


def conversation(account):
    return f"/App/chat/{participant_name(on_host(account))}"


class ExchangeCase(LifeWorldCase):
    def setUp(self):
        super().setUp()
        offline = mock.patch.object(life_module, "Life", lambda identity, **given: self.made(identity, **given | {"model": None, "model_state": None}))
        offline.start()
        self.addCleanup(offline.stop)
        self.server = SimpleNamespace(server_address=("127.0.0.1", 0), token="t")
        self.service = Service(self.server)
        self.server.background = {"agent": self.service}
        self.addCleanup(self.service.close)
        for name in ("ada", "bo"):
            Identity(name)
        self.ada, self.bo = self.service.life("ada"), self.service.life("bo")

    def post(self, **body):
        return host.api["exchange"](self.server, {"identity": "ada", **body})

    def send(self, life, account, text="hi"):
        """The Agent of a life sends a message. Gives its path."""
        return self.call(life, "/App/chat", "send", participant=on_host(account), content={"text": text})

    def settled_message(self, life, path):
        self.assertTrue(until(lambda: self.content(life, path)["state"] != SENDING))
        return self.content(life, path)

    def texts(self, life, account):
        return [words(self.content(life, f"{conversation(account)}/{name}")["content"]) for name in self.names(life, conversation(account))]


class InTests(ExchangeCase):
    def test_a_message_of_the_person_at_a_frontend(self):
        content = {"text": "hi", "participant": on_host("bo"), "sender": on_host("bo")}
        occurred = self.service.exchange.event(USER, "ada", "chat", "message", content=content)
        self.assertEqual((occurred.entered, occurred.reason), (True, None))
        self.assertEqual(self.names(self.ada, "/App/chat"), [participant_name(on_host(USER)), participant_name(on_host("bo"))])
        self.assertEqual(self.texts(self.ada, "bo"), [])
        self.assertEqual(self.content(self.ada, conversation(USER))["participant"], on_host(USER))
        message = self.content(self.ada, f"{conversation(USER)}/1")
        self.assertEqual((message["sender"], message["state"], message["content"]), (on_host(USER), RECEIVED, said("hi", participant=on_host("bo"), sender=on_host("bo"))))
        self.assertEqual([self.texts(self.bo, account) for account in (USER, "ada")], [[], []])

    def test_no_identity_has_the_account_of_the_person(self):
        with self.assertRaises(ValueError):
            identifier(USER)

    def test_an_agent_that_is_not_there(self):
        occurred = self.service.exchange.event(USER, "nobody", "chat", "message", content={"text": "hi"})
        self.assertFalse(occurred.entered)
        self.assertIn("'nobody'", occurred.reason)
        self.service.close_life("bo")
        self.assertFalse(self.service.exchange.event(USER, "bo", "chat", "message", content={"text": "hi"}).entered)
        self.assertIsNone(self.service.running("bo"))  # and it was not started

    def test_the_same_programs_whoever_it_is_from(self):
        def programs(account):
            """All that is executed for a message, without who it is from."""
            occurred = self.service.exchange.event(account, "ada", "chat", "message", content={"text": "hi"}, id="1")
            self.assertTrue(occurred.entered)
            found = [(one.path, one.program, given(one), one.result, [(change.how, change.path) for change in one.changed])
                     for one in self.records(self.ada) if one.number in occurred.executions and one.path.startswith("/App")]
            self.assertGreater(len(found), 2)
            shown = json.dumps(found, sort_keys=True)
            self.assertIn(account, shown)
            event = json.dumps([arguments["event"] for _, _, arguments, _, _ in found if isinstance(arguments, dict) and "content" in arguments and "event" in arguments][0])
            return shown.replace(event, "EVENT").replace(account, "ACCOUNT")

        self.assertEqual(programs(USER), programs("bo"))

    def test_nothing_asks_who_it_is(self):
        for source in (inspect.getsource(world_exchange), inspect.getsource(host.exchange)):
            for node in ast.walk(ast.parse(textwrap.dedent(source))):
                self.assertNotIsInstance(node, ast.Match)
                asked = [node] if isinstance(node, ast.Compare) else [node.test] if hasattr(node, "test") else getattr(node, "ifs", [])
                for part in (inner for one in asked for inner in ast.walk(one)):
                    named = getattr(part, "id", None) or getattr(part, "attr", None) or getattr(part, "value", None)
                    self.assertNotIn(named, ("USER", USER, "account", "sender", "owner") if isinstance(named, str) else ())


class OutTests(ExchangeCase):
    def test_an_agent_sends_nothing_to_itself(self):
        before = self.names(self.ada, "/App/chat")
        with self.assertRaisesRegex(Exception, "'harness:ada' is the account of this Agent itself"):
            self.send(self.ada, "ada", "hello me")
        self.becomes(self.ada, self.send(self.ada, "bo"), "sent")  # what is sent later has come by now
        self.assertEqual(self.names(self.ada, "/App/chat"), before)
        self.assertEqual((self.texts(self.ada, "bo"), self.texts(self.ada, USER)), (["hi"], []))
        self.assertEqual([one.path for one in self.records(self.ada) if one.program == "receive" and one.arguments.get("value", {}).get("kind") == "message"], [])

    def test_two_agents_talk(self):
        go, event = life_module.threading.Event(), self.service.exchange.event
        self.addCleanup(go.set)
        self.service.exchange.event = lambda *a, **k: (go.wait(20), event(*a, **k))[1]
        sent = self.send(self.ada, "bo", "hello bo")
        self.assertEqual(sent, f"{conversation('bo')}/1")
        self.assertEqual(self.content(self.ada, sent)["state"], SENDING)
        go.set()
        self.becomes(self.ada, sent, "sent")
        got = self.content(self.bo, f"{conversation('ada')}/1")
        self.assertEqual((got["sender"], got["content"], got["state"]), (on_host("ada"), said("hello bo"), RECEIVED))

        answer = self.send(self.bo, "ada", "hello ada")
        self.assertEqual(self.settled_message(self.bo, answer)["state"], "sent")
        self.assertEqual(self.texts(self.ada, "bo"), ["hello bo", "hello ada"])
        self.assertEqual(self.content(self.ada, f"{conversation('bo')}/2")["sender"], on_host("bo"))

        for life, other in ((self.ada, conversation("ada")), (self.bo, conversation("bo"))):
            with self.assertRaises(NoSuchObject):
                life.world.resolve(other)
        with self.assertRaisesRegex(ValueError, "belongs to another world"):
            self.bo.world.content(self.ada.world.resolve(sent))

    def test_what_is_sent_twice_arrives_once(self):
        requests, performer = [], self.ada._world_performers["chat", "message"][0]
        self.ada.register_outside("chat", "message", lambda request: (requests.append(request), performer(request), performer(request))[2])
        self.assertEqual(self.settled_message(self.ada, self.send(self.ada, "bo", "once"))["state"], "sent")
        self.assertEqual(self.texts(self.bo, "ada"), ["once"])
        self.settled_message(self.ada, self.send(self.ada, "bo", "once"))  # which is another one
        self.assertEqual(self.texts(self.bo, "ada"), ["once", "once"])
        self.assertEqual(len({request.id for request in requests}), 2)

    def test_a_message_of_a_world_begun_anew_is_another(self):
        self.settled_message(self.ada, self.send(self.ada, "bo", "before"))
        self.service.close_life("ada")
        folder = self.ada.identity.world_storage
        os.rename(folder, folder.with_name("before"))
        ada = self.service.life("ada")
        sent = self.send(ada, "bo", "after")
        self.assertEqual(sent, f"{conversation('bo')}/1")  # the same path and the same number as the first
        self.assertEqual(self.settled_message(ada, sent)["state"], "sent")
        self.assertEqual(self.texts(self.bo, "ada"), ["before", "after"])

    def test_messages_arrive_in_the_order_they_were_sent(self):
        event, texts = self.service.exchange.event, [str(number) for number in range(12)]

        def slower_at_first(*a, **k):
            time.sleep(0.2 if words(k["content"]) == "0" else 0)
            return event(*a, **k)

        self.service.exchange.event = slower_at_first
        for text in texts:
            last = self.send(self.ada, "bo", text)
        self.settled_message(self.ada, last)
        self.assertEqual(self.texts(self.bo, "ada"), texts)

    def test_a_message_to_the_person_at_a_frontend(self):
        self.settled(self.ada)
        version = self.ada.chats.version
        sent = self.send(self.ada, USER, "look")
        self.assertEqual(self.settled_message(self.ada, sent)["state"], "sent")
        self.settled(self.ada)
        self.assertGreater(self.ada.chats.version, version)
        shown = host.api["world"](self.server, {"identity": ["ada"], "path": [conversation(USER)]})
        self.assertEqual(shown["objects"], ["1"])
        shown = host.api["world"](self.server, {"identity": ["ada"], "path": [sent]})
        self.assertEqual((shown["content"]["content"], shown["content"]["sender"]), (said("look"), {"object": f"/{AGENT}"}))

    def test_a_message_that_reaches_nobody(self):
        self.service.close_life("bo")
        for participant, reason in ((on_host("nobody"), "'nobody'"), (on_host("bo"), "'bo'"),
                                    ({"platform": "mail", "account": "bo"}, "'mail'")):
            with self.subTest(participant):
                sent = self.call(self.ada, "/App/chat", "send", participant=participant, content={"text": "hi"})
                message = self.settled_message(self.ada, sent)
                self.assertEqual(message["state"], "not sent")
                self.assertIn(reason, message["reason"])
        self.assertIsNone(self.service.running("bo"))

    def test_a_world_that_does_not_answer(self):
        with mock.patch.object(world_exchange, "ANSWER", 0.2), self.bo._world_lock:
            message = self.settled_message(self.ada, self.send(self.ada, "bo"))
        self.assertEqual(message["state"], "not sent")
        self.assertIn("can still arrive", message["reason"])

    def test_another_kind_is_one_more_performer(self):
        """What the exchange sends for a component is a table, and a life gets all of it when it is made."""
        seen = []
        self.service.exchange._performers["moments", "post"] = lambda sender, request: (seen.append(sender.identity.id), ("sent", {}))[1]
        self.service.close_life("ada")
        ada = self.service.life("ada")
        post = self.call(ada, "/App/moments", "send", content={"text": "hi"})
        self.assertEqual(self.settled_message(ada, post)["state"], "sent")
        self.assertEqual(seen, ["ada"])
        self.assertFalse({"chat", "group_chat", "moments", "showcase"} & set(world_outside.IN_NO_ORDER))


class RouteTests(ExchangeCase):
    def test_the_person_does_something_in_the_app(self):
        done = {"identity": "ada", "entered": True, "reason": None}
        soon = time.time() + 9000
        self.assertEqual(self.post(component="chat", kind="message", content={"text": "hi"}, id="a", participant=on_host("bo")), done)
        self.assertEqual(self.post(component="chat", kind="message", content={"text": "hi"}, id="a"), done)  # again
        self.assertEqual(self.post(component="calendar", kind="create", content={"text": "tea", "time": soon}), done)
        before = self.names(self.ada, "/App/tasks")
        self.assertEqual(self.post(component="tasks", kind="create", content={"text": "water the plants"}), done)
        self.assertEqual(self.names(self.ada, "/App/chat"), [participant_name(on_host(USER)), participant_name(on_host("bo"))])
        self.assertEqual((self.texts(self.ada, USER), self.texts(self.ada, "bo")), (["hi"], []))
        entry = self.content(self.ada, "/App/calendar/1")
        self.assertEqual((entry["text"], entry["time"], entry["creator"]), ("tea", soon, on_host(USER)))
        task, = set(self.names(self.ada, "/App/tasks")) - set(before)
        task = self.content(self.ada, f"/App/tasks/{task}")
        self.assertEqual((task["text"], task["creator"]), ("water the plants", on_host(USER)))
        self.assertEqual(self.post(component="calendar", kind="change", content={"text": "coffee"}, object="/App/calendar/1"), done)
        self.assertEqual(self.content(self.ada, "/App/calendar/1")["text"], "coffee")

    def test_what_is_not_known_does_not_enter(self):
        self.settled(self.ada)
        world = self.ada.world
        contents = lambda: {path: world.content(obj) for path, obj in everything(world).items()}
        still, [last] = contents(), world.executions(latest_first=True, limit=1)
        for body in ({"component": "chat", "kind": "poke"}, {"component": "letters", "kind": "message"}, {},
                     {"component": ["chat"], "kind": "message"}, {"component": "chat", "kind": "message", "content": 7},
                     {"component": "calendar", "kind": "remove", "object": "/App/calendar/7"},
                     {"component": "chat", "kind": "message", "content": {"text": "hi"}, "id": 7}):
            with self.subTest(body), self.assertLogs("harness_agent.world", "WARNING"):
                answer = self.post(**body)
                self.assertEqual((answer["identity"], answer["entered"]), ("ada", False))
                self.assertTrue(answer["reason"])
        self.assertEqual(contents(), still)
        self.assertEqual([(one.path, one.failure is None, one.changed) for one in world.executions(last.number)], [("/App", False, [])] * 7)

    def test_an_agent_that_does_not_run(self):
        self.service.close_life("bo")
        self.assertEqual(self.post(identity="bo", component="chat", kind="message", content={"text": "hi"})["entered"], False)
        with self.assertRaises(Problem):
            host.api["exchange"](SimpleNamespace(background={}), {"identity": "ada", "component": "chat", "kind": "message"})


if __name__ == "__main__":
    unittest.main()
