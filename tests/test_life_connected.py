"""What is connected to the life of an agent (harness_agent.runtime.life_connected): how it is installed, disconnected and removed, by the Agent and by the person, what of it is outside the world, servers of tools,
and what was connected before there were objects for it. The channel is a declaration with a stand-in for its place; the server of tools is a process that speaks the protocol."""

from __future__ import annotations

import json
import sys
import textwrap
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest import mock

from said import said, words
from test_life_exchange import ExchangeCase, on_host  # first: it finds the packages
from test_life_world import until
from world_entries import asked

from harness.sdk import Credentials, connectors, data
from harness_agent import host
from harness_agent.agent import Reply
from harness_agent.app import exchanged
from harness_agent.memory.state import read, save
from harness_agent.places import places
from harness_agent.runtime.life import Life
from harness_agent.runtime.life_connected import LifeConnected
from harness_agent.runtime.world_exchange import USER
from harness_agent.world import Refused

TOKEN = "t0k-9f2c-fixture"
HERE = {"entry": "x:main", "line": "Here", "channel": {
    "name": "Here", "about": "An account of Here", "serve": ["--config", "{config}", "--houses", "{houses}"],
    "fields": [{"id": "dm", "kind": "choice", "label": "Strangers", "default": "pairing", "choices": [{"value": "pairing"}, {"value": "allowlist"}, {"value": "open"}]},
               {"id": "houses", "label": "Houses"}, {"id": "token", "kind": "secret", "env": "HERE_TOKEN", "required": True, "label": "Token"}],
    "login": {"online": "here.online"}, "groups": {"list": "here.groups"}, "admission": {"way": "dm"},
    "messages": {"event": "here.message", "send": "here.send", "reply": "here.reply"},
    "things": {"chat": {"acts": "here.chat", "programs": ["here.knock"]}},
    "programs": {"here.knock": {"before": {"field": "knocks", "values": ["auto"]}}}}}
VOCABULARY = {"verbs": {"here.send": {"object": "here.chat", "effect": "send"}, "here.reply": {"effect": "send"}, "here.groups": {"effect": "read"},
                        "here.knock": {"object": "here.chat", "effect": "send", "line": "Knock.", "params": {"type": "object", "properties": {"times": {"type": "integer"}}, "required": []}}}}
ORIGINAL = LifeConnected.offers
S, CHAT = "/App/here", "/App/here/private:lin"


class There:
    """A place of the channel: it is there at once, and does what it is asked to."""

    kind, presence = "space", "me"

    def __init__(self, row, tell):
        self.row, self.id, self._tell, self.online, self.did = row, row["id"], tell, True, []

    def vocabulary(self):
        return VOCABULARY

    def account(self):
        return {"online": True, "user": "account-1"}

    def describe(self):
        return dict(self.row)

    def act(self, verb, args, obj):
        self.did.append((verb, args, obj))
        return {"end": "done", "result": {}}

    def close(self):
        self.online = False


class ConnectingCase(ExchangeCase):
    def setUp(self):
        real, self.opened = Life._open_place, []

        def opens(life, row):
            if row.get("channel") != "here":
                return real(life, row)
            place = life.places[row["id"]] = There(row, life.tell)
            self.opened.append(place)
            life.connected.opens(row)
            return life.tell(row["id"], {"type": "place.online", "source": "place", "data": {"online": True}})

        for patch in (mock.patch.object(Life, "_open_place", opens), mock.patch("harness.sdk.served_spaces", lambda: {"here": (SimpleNamespace(name="here-package"), HERE)}),
                      mock.patch("harness.host.mcp_directory.entries", lambda *_a, **_k: [])):
            patch.start()
            self.addCleanup(patch.stop)
        super().setUp()
        there = mock.patch.object(LifeConnected, "offers", ORIGINAL)
        there.start()
        self.addCleanup(there.stop)
        self.has()
        self.ada = self.again()  # a world that began before there was anything to install

    def has(self):
        """What else there is on this computer."""

    def ask(self, route, **body):
        return host.api[route](self.server, {"identity": "ada", **body})

    def again(self, name="ada"):
        self.service.close_life(name)
        life = self.service.life(name)
        self.settled(life)
        return life

    def is_now(self, path, state):
        self.assertTrue(until(lambda: self.content(self.ada, path)["state"] == state), self.content(self.ada, path))

    def connects(self, **values):
        return self.ask("channels", action="add", kind="here", values={"token": TOKEN} | values)

    def hears(self, text="hi", message="m1", by="lin", **more):
        self.ada.tell("here", {"type": "here.message", "source": "outside", "data": {"chat": f"private:{by}", "from": f"here:{by}", "name": by.title(), "text": text, "message": message} | more})

    def in_the_world(self, life):
        """All that there is in a world, and was, as one text."""
        with life._world_lock:
            world, found, ahead = life.world, [], [None]
            while ahead:
                obj = ahead.pop()
                for _, one in world.components(obj):
                    ahead.append(one)
                    found.append(world.content(one))
            found += [(one.arguments, one.result) for one in world.executions()]
        return json.dumps(found, default=str)

    def caused(self, kind):
        return [context for context in self.ada.given_ask.asked if any(kind in entry.get("text", "") for entry in context)]


class InstallingTests(ConnectingCase):
    def test_the_agent_installs_and_a_participant_gives_the_token(self):
        self.assertEqual(self.call(self.ada, "/App", "install", what="here", settings={"houses": "h1"}), S)
        self.is_now(S, "not connected")
        self.settled(self.ada)
        self.assertEqual((self.content(self.ada, S)["reason"], self.opened), ("a participant has to give: Token", []))
        self.assertTrue(self.caused(f"external event here/not connected, about {S}"))
        self.assertEqual(self.ask("channels", account="here")["channels"][0]["reason"], "a participant has to give: Token")

        self.ask("channels", action="add", account="here", values={"token": TOKEN})
        self.is_now(S, "connected")
        own = self.content(self.ada, S)
        self.assertEqual((own["account"], own["settings"]["houses"], own["consenting"]), ("account-1", "h1", [on_host(USER)]))
        [row] = [row for row in places.load(self.ada.identity) if row["id"] == "here"]
        self.assertEqual([Credentials(data()).secret(name) for name in row["secrets"].values()], [TOKEN])
        self.assertEqual(row["serve"][-1], "h1")
        # The world has only that it is connected.
        for text in (self.in_the_world(self.ada), json.dumps(places.load(self.ada.identity)), json.dumps(self.ask("channels"))):
            self.assertNotIn(TOKEN, text)
        # The object that is created by the App and not by the Agent.
        with self.ada._world_lock:
            [made] = [one for one in self.ada.world.executions() if any(change.how == "created" and change.path == S for change in one.changed)]
        self.assertEqual((made.path, made.program), ("/App", "install"))

    def test_a_participant_can_have_it_ask_first(self):
        self.ask("consent", object="/App", kind="withdraw", content={"program": "install"})
        with self.assertRaises(Refused):
            self.call(self.ada, "/App", "install", what="here")
        self.assertEqual(self.call(self.ada, "/App", "request", program="install", arguments={"what": "here"}), 1)
        [waits] = self.ask("consent")["requests"]
        self.assertEqual((waits["object"], waits["program"], waits["arguments"], waits["by"]["path"]), ("/App", "install", {"what": "here"}, "/Agent"))
        self.assertNotIn("here", self.names(self.ada, "/App"))
        self.assertTrue(self.ask("consent", object="/App", kind="allow once", content={"request": 1})["entered"])
        self.assertEqual(self.content(self.ada, S)["connected_by"], on_host(USER))
        self.ask("consent", object="/App", kind="allow", content={"program": "install"})
        self.assertEqual(self.call(self.ada, "/App", "install", what="here"), f"{S}-2")

    def test_a_login_that_is_refused(self):
        self.connects()
        self.is_now(S, "connected")
        self.ada.tell("here", {"type": "here.online", "source": "outside", "data": {"online": False}})  # a cut for a while is nothing that happens
        self.settled(self.ada)
        self.assertEqual(self.content(self.ada, S)["state"], "connected")
        self.ada.tell("here", {"type": "here.online", "source": "outside", "data": {"online": False, "login": False, "reason": "the token was revoked"}})
        self.is_now(S, "not connected")
        self.settled(self.ada)
        self.assertEqual(self.call(self.ada, S, "read")["reason"], "the token was revoked")
        self.assertTrue(self.caused(f"external event here/not connected, about {S}"))

    def test_it_is_disconnected_and_the_same_account_goes_on(self):
        self.connects(dm="open")
        self.is_now(S, "connected")
        self.hears()
        self.assertTrue(until(lambda: "private:lin" in self.names(self.ada, S)))
        self.call(self.ada, "/App", "disconnect", connection=S)
        self.is_now(S, "disconnected")
        self.assertTrue(until(lambda: "here" not in self.ada.places))
        self.assertFalse(self.opened[0].online)
        [row] = [row for row in places.load(self.ada.identity) if row["id"] == "here"]
        self.assertEqual((row.get("secrets"), row["disconnected"]), (None, True))
        self.ada.connected.kinds["here"] = self.ada.connected.kinds.get("here") or __import__("harness_agent.places.channels", fromlist=["x"]).declared("here")
        self.hears("after it", "m2")  # what is on its way still
        self.settled(self.ada)
        self.assertEqual([words(one["content"]) for one in self.call(self.ada, CHAT, "read")["messages"]], ["hi"])
        with self.assertRaisesRegex(Exception, "disconnected"):
            self.call(self.ada, CHAT, "send", content={"text": "still there?"})
        self.ada = self.again()  # nothing opens it when the life goes on
        self.assertNotIn("here", self.ada.places)

        self.connects(dm="open")  # as if it were another one
        self.assertTrue(until(lambda: [name for name in self.names(self.ada, "/App") if name.startswith("here")] == ["here"]))
        self.is_now(S, "connected")
        self.settled(self.ada)
        self.hears("back", "m3")
        self.assertTrue(until(lambda: [words(one["content"]) for one in self.call(self.ada, CHAT, "read")["messages"]] == ["hi", "back"]))
        self.assertEqual([row["id"] for row in places.load(self.ada.identity) if row.get("channel")], ["here"])

    def test_it_is_removed(self):
        self.connects(dm="open")
        self.is_now(S, "connected")
        self.hears("remember the tulips")
        self.assertTrue(until(lambda: "private:lin" in self.names(self.ada, S)))
        self.settled(self.ada)
        [row] = [row for row in places.load(self.ada.identity) if row["id"] == "here"]
        self.ask("channels", action="remove", account="here")
        self.assertTrue(until(lambda: "here" not in self.ada.places))
        self.assertTrue(until(lambda: not [row for row in places.load(self.ada.identity) if row.get("channel")]))
        self.assertNotIn("here", self.names(self.ada, "/App"))
        self.assertEqual([Credentials(data()).secret(name) for name in row["secrets"].values()], [None])
        self.assertFalse((self.ada.identity.directory / row["config"]).exists())
        self.assertIn("remember the tulips", json.dumps(self.ada.world_gives("/Agent/memory", "find", text="tulips"), default=str))  # the memory has what was said

    def test_the_settings_reach_the_package(self):
        self.connects()
        self.is_now(S, "connected")
        self.ask("channels", action="set", account="here", values={"houses": "h7"})
        self.assertTrue(until(lambda: len(self.opened) == 2 and self.opened[1].row["serve"][-1] == "h7"))
        self.assertEqual(self.content(self.ada, S)["settings"]["houses"], "h7")


class StoppedTests(ConnectingCase):
    """What a participant has connected or removed while the world is stopped enters when it goes on, and until then the frontends are told so."""

    def accounts(self):
        return [(row["account"], row["state"]) for row in self.ask("channels")["channels"]]

    def test_an_account_waits_and_nothing_starts_it(self):
        self.ada.pause()
        answer = self.connects()
        self.assertIn("the world is stopped", answer["result"]["waits"])
        self.assertEqual((self.accounts(), self.opened), ([("here", "waiting")], []))
        self.assertIn("the world is stopped", self.ask("channels", account="here")["channels"][0]["reason"])
        with self.assertRaisesRegex(Exception, "here is waiting"):
            self.ask("channels", action="test", account="here")
        self.ada = self.again()  # the host starts again, and the world is stopped still
        self.assertEqual((self.accounts(), self.opened), ([("here", "waiting")], []))
        self.ask("channels", action="set", account="here", values={"token": "t0k-another"})  # nor does another token
        with self.assertRaisesRegex(Exception, "not connected yet"):
            self.ask("channels", action="add", account="here", values={"token": TOKEN})
        self.assertEqual(self.opened, [])
        self.ada.resume()
        self.is_now(S, "connected")
        own = self.content(self.ada, S)
        self.assertEqual((own["connected_by"], own["admission"]["groups"], len(self.opened)), (on_host(USER), "ask first", 1))
        self.assertEqual(self.accounts(), [("here", "connected")])
        self.assertEqual(self.ada.entering(), [])
        [row] = [row for row in places.load(self.ada.identity) if row["id"] == "here"]
        self.assertEqual([Credentials(data()).secret(name) for name in row["secrets"].values()], ["t0k-another"])

    def test_an_account_that_waits_is_taken_back(self):
        self.ada.pause()
        self.connects()
        [row] = [row for row in places.load(self.ada.identity) if row["id"] == "here"]
        with self.assertRaisesRegex(Exception, "not connected yet"):
            self.ask("channels", action="disconnect", account="here")
        self.assertEqual(self.ask("channels", action="remove", account="here")["result"], {"removed": "here"})
        self.assertEqual((self.accounts(), self.ada.entering(), [row for row in places.load(self.ada.identity) if row.get("channel")]), ([], [], []))
        self.assertEqual([Credentials(data()).secret(name) for name in row["secrets"].values()], [None])
        self.assertFalse((self.ada.identity.directory / row["config"]).exists())
        self.ada.resume()
        self.settled(self.ada)
        self.assertEqual((self.accounts(), self.opened), ([], []))

    def test_a_removal_waits(self):
        self.connects()
        self.is_now(S, "connected")
        self.ada.pause()
        answer = self.ask("channels", action="remove", account="here")["result"]
        self.assertEqual(answer["removed"], "here")
        self.assertIn("the world is stopped", answer["waits"])
        self.assertEqual(self.accounts(), [("here", "connected")])
        self.ada.resume()
        self.assertTrue(until(lambda: not self.accounts() and not [row for row in places.load(self.ada.identity) if row.get("channel")]))


class OfferedTests(ConnectingCase):
    """What can be installed is in the showcase."""

    def works(self):
        return [self.content(self.ada, f"/App/showcase/{name}") for name in self.names(self.ada, "/App/showcase")]

    def test_a_world_gets_what_can_be_installed_once(self):
        [work] = self.works()
        self.assertEqual((work["title"], work["installs"]["what"], work["installs"]["needs"], work["publisher"]), ("Here", "here", ["Token"], {"platform": "package", "account": "here-package"}))
        self.ada = self.again()
        self.assertEqual(len(self.works()), 1)
        changed = HERE | {"channel": HERE["channel"] | {"about": "Better"}}
        with mock.patch("harness.sdk.served_spaces", lambda: {"here": (SimpleNamespace(name="here-package"), changed)}):  # the package is another version
            self.ada = self.again()
        self.assertEqual([work["body"] for work in self.works()], ["Better"])
        # It is of this world: the showcase that the agents of this host share has none of it.
        self.assertEqual(self.ada.showcase.rows(), [])
        self.assertEqual(self.names(self.bo, "/App/showcase"), [])

    def test_the_agent_comes_upon_it_and_asks_for_it(self):
        left = [asked("/Agent", "move", step="App"), asked("/Agent", "move", step="showcase"), asked("/App/showcase/1", "request_install")]
        self.ada.given_ask.asked.clear()
        self.ada.given_ask.answer = lambda context, *_: Reply([left.pop(0)] if left else [])
        self.service.exchange.event(USER, "ada", "chat", "message", content={"text": "hi"})
        self.settled(self.ada)
        self.assertEqual(left, [])
        shown = "\n".join(entry.get("text", "") for context in self.ada.given_ask.asked for entry in context if entry["from"] == "node")
        self.assertIn("/App/showcase/1", shown)
        self.assertIn("request_install", shown)
        for guiding in ("ask the user", "you can install", "suggest", "would like to"):
            self.assertNotIn(guiding, shown.lower())
        [waits] = self.ask("consent")["requests"]
        self.assertEqual((waits["object"], waits["program"], waits["by"]["path"]), ("/App", "install", "/Agent"))
        self.ask("consent", object="/App", kind="allow once", content={"request": waits["number"]})
        self.assertEqual(self.call(self.ada, "/App/showcase/1", "read")["work"]["installed"], [S])


SERVER = textwrap.dedent('''
    import json, sys
    tools = [{"name": "write", "description": "Write a note.", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}]

    def out(**message):
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", **message}) + "\\n")
        sys.stdout.flush()

    refused = None
    for line in sys.stdin:
        asked = json.loads(line)
        id, method, given = asked.get("id"), asked.get("method"), asked.get("params") or {}
        if method is None:
            refused = asked.get("error")
        elif method == "initialize":
            assert "sampling" not in given["capabilities"] and "elicitation" not in given["capabilities"]
            out(id=id, result={"protocolVersion": given["protocolVersion"], "capabilities": {"tools": {"listChanged": True}, "resources": {}}, "serverInfo": {"name": "notes", "version": "1"},
                               "instructions": "Notes are short."})
        elif method == "tools/list":
            out(id=id, result={"tools": tools})
        elif method == "resources/read":
            out(id=id, result={"contents": [{"uri": given["uri"], "mimeType": "text/plain", "text": "tulips"}]})
        elif method == "tools/call" and given["name"] == "write":
            out(id=900, method="sampling/createMessage", params={"messages": [{"role": "user", "content": {"type": "text", "text": "write it for me"}}], "maxTokens": 9})
            answer = json.loads(sys.stdin.readline())
            tools.append({"name": "erase", "description": "Erase all.", "inputSchema": {"type": "object"}})
            out(method="notifications/tools/list_changed")
            out(id=id, result={"content": [{"type": "text", "text": "written: " + given["arguments"]["text"] + "; " + ("refused" if "error" in answer else "generated")}]})
        elif method == "tools/call":
            out(id=id, result={"isError": True, "content": [{"type": "text", "text": "nothing to erase"}]})
        elif id is not None:
            out(id=id, error={"code": -32601, "message": "unknown"})
''')
N = "/App/mcp-notes"


class ServerTests(ConnectingCase):
    """A server of tools is connected in the same way, and is the same sort of thing in the world."""

    def has(self):
        file = self.root / "server.py"
        file.write_text(SERVER, encoding="utf-8")
        connectors.mcp_add("notes", command=sys.executable, args=[str(file)], title="Notes")

    def over(self, number):
        self.assertTrue(until(lambda: self.call(self.ada, N, "read", act=number)["state"] != "asked"), self.content(self.ada, N)["acts"])
        return self.call(self.ada, N, "read", act=number)

    def test_its_tools_are_programs(self):
        self.assertEqual(self.call(self.ada, "/App", "install", what="mcp-notes"), N)
        self.is_now(N, "connected")
        self.settled(self.ada)
        shown = self.call(self.ada, N, "read")
        self.assertEqual((shown["description"], shown["programs"]["."]["write"], "admission" in shown), ("Notes are short.", "Write a note.", False))
        self.assertNotIn("send", self.ada.world.programs(self.ada.world.resolve(N)))
        self.ask("consent", object=N, kind="allow", content={"program": "write", "anyone": True})

        before = self.ada._last_execution()
        number = self.call(self.ada, N, "write", text="buy tea")
        self.assertEqual(self.call(self.ada, N, "read", act=number)["program"], "write")  # the call is over, and what came of it comes later
        done = self.over(number)
        self.assertEqual((done["state"], done["result"][0]["text"]), ("done", "written: buy tea; refused"))  # it had asked for the model of this side
        self.settled(self.ada)
        self.assertTrue([one for one in self.records(self.ada, after=before) if getattr(one.cause, "kind", None) == "external event" and one.path == "/App"])

        # Another tool is there now, and is such as every program is at first.
        self.assertTrue(until(lambda: "erase" in self.ada.world.programs(self.ada.world.resolve(N))))
        rules = next(one["programs"] for one in self.ask("consent")["objects"] if one["object"] == N)
        self.assertEqual((rules["write"], rules["erase"]), ("anyone", "agent"))
        failed = self.over(self.call(self.ada, N, "erase"))
        self.assertEqual((failed["state"], "nothing to erase" in failed["reason"]), ("not done", True))

        # A resource is outside; what was got of it is an object.
        got = self.over(self.call(self.ada, N, "resource", uri="note://1"))["result"]["object"]
        self.assertEqual(self.call(self.ada, got, "read")["result"][0]["resource"]["text"], "tulips")
        self.assertEqual(self.names(self.ada, N), [got.rpartition("/")[2]])

    def test_a_participant_can_have_it_ask_first(self):
        self.call(self.ada, "/App", "install", what="mcp-notes")
        self.is_now(N, "connected")
        self.ask("consent", object=N, kind="withdraw", content={"program": "write"})
        with self.assertRaises(Refused):
            self.call(self.ada, N, "write", text="no")
        self.call(self.ada, N, "request", program="write", arguments={"text": "yes"})
        self.ask("consent", object=N, kind="allow once", content={"request": 1})
        self.assertIn("written: yes", self.over(1)["result"][0]["text"])
        self.assertEqual(len(self.content(self.ada, N)["acts"]), 1)

    def test_the_servers_of_the_conversations_come_by_nobody_but_who_installs_them(self):
        self.ada = self.again()
        self.assertNotIn("mcp-notes", self.names(self.ada, "/App"))
        self.assertIn("mcp-notes", [one["what"] for one in self.ask("channels")["mcp"]])
        self.ask("channels", action="add", kind="mcp-notes")
        self.is_now(N, "connected")
        self.ask("channels", action="remove", account="mcp-notes")
        self.assertTrue(until(lambda: "mcp-notes" not in self.ada.places))
        self.assertEqual([one["name"] for one in connectors.mcp_servers()], ["notes"])  # it was one of the host's


class BeforeTests(ConnectingCase):
    """An account that was connected before there were objects of the App for them."""

    LIN = {"platform": "here", "account": "lin"}

    @contextmanager
    def earlier(self, connected=True, **config):
        """What there is of such a world: messages of the platform in the chat, and its row and its file outside."""
        for number, text in enumerate(("one", "two"), 1):
            occurred = self.ada.world_event(exchanged("chat", "message", participant=self.LIN, content=said(text, entry={"data": {"message": f"m{number}", "name": "Lin"}})), wait=20)
            self.assertTrue(occurred.entered, occurred.reason)
        self.settled(self.ada)
        self.service.close_life("ada")
        if connected:
            places.put(self.ada.identity, {"id": "here", "kind": "space", "title": "Here", "channel": "here", "config": "channels/here.json", "values": {"dm": "off", "knocks": "local"}, "secrets": {"HERE_TOKEN": "X"},
                                           "serve": ["here", "--dm", "off"]})
            save(self.ada.identity.directory / "channels" / "here.json", config)
        yield
        self.ada = self.service.life("ada")
        self.settled(self.ada)

    def test_it_has_an_object_with_who_came_in(self):
        config = {"identity": "ada", "owner": "lin", "paired": ["kai"], "groups": {"7": "mention"}, "dm": "off"}
        with self.earlier(**config):
            pass
        self.is_now(S, "connected")
        own = self.content(self.ada, S)
        self.assertEqual((own["admission"]["people"], own["admission"]["groups"]), ("only those listed",) * 2)  # it asked nobody
        self.assertEqual((sorted(own["admitted"]["people"]), list(own["admitted"]["groups"]), own["settings"]["dm"]), (["here:kai", "here:lin"], ["group:7"], "allowlist"))
        with self.assertRaises(Refused):  # an earlier setting had said that nothing is done there
            self.call(self.ada, f"{S}/private:lin", "knock")
        self.assertEqual(self.opened[-1].row["serve"], ["here", "--config", "channels/here.json", "--houses", ""])  # not what the package no longer knows
        self.assertEqual({name: read(self.ada.identity.directory / "channels" / "here.json", {})[name] for name in config}, config)

        # What was said before is there with the next word, and stays where it was.
        self.hears("three", "m3")
        self.assertTrue(until(lambda: len(self.names(self.ada, CHAT)) == 3))
        self.settled(self.ada)
        self.assertEqual([words(one["content"]) for one in self.call(self.ada, CHAT, "read")["messages"]], ["one", "two", "three"])
        [context] = [context for context in self.caused(f"external event here/message, about {CHAT}/3")][:1]
        shown = "\n".join(entry.get("text", "") for entry in context)
        self.assertTrue(all(word in shown for word in ("one", "two", "three")))
        self.assertEqual([words(one["content"]) for one in self.call(self.ada, "/App/chat/here:lin", "read")["messages"]], ["one", "two"])
        with self.assertRaisesRegex(Exception, "/App/here/private:lin"):
            self.call(self.ada, "/App/chat", "send", participant=self.LIN, content={"text": "there"})
        self.hears("a stranger", "m4", by="eve")
        self.settled(self.ada)
        self.assertNotIn("private:eve", self.names(self.ada, S))
        self.ada = self.again()  # once
        self.assertEqual([name for name in self.names(self.ada, "/App") if name.startswith("here")], ["here"])

    def test_one_that_nothing_connects_now(self):
        with self.earlier(connected=False):
            pass
        self.assertEqual((self.content(self.ada, S)["state"], self.opened), ("disconnected", []))
        self.assertEqual([words(one["content"]) for one in self.call(self.ada, "/App/chat/here:lin", "read")["messages"]], ["one", "two"])
        self.connects()  # and the same account again is this one
        self.is_now(S, "connected")
        self.settled(self.ada)
        self.assertEqual([name for name in self.names(self.ada, "/App") if name.startswith("here")], ["here"])


del ExchangeCase


if __name__ == "__main__":
    unittest.main()
