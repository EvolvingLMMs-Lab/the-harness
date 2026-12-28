"""The four frontends do the same thing: harness calendar / channels / library, harness.sdk.Agent
and the terminal chat (/calendar, /channels, /library, /usage, /sessions on the identity's
chats) all read and change one life through the host's /api/agent routes. A host in this
process serves the agent package's route handlers to them; a QQ account is the qq package's
space over the OneBot simulator."""
import asyncio
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest import TestCase, mock
from urllib.parse import parse_qs, urlsplit

import helpers  # noqa: F401  (source paths)

from test_agent_life import finish_loop, wait_for
from harness_agent.agent import Reply
from world_entries import StandIn, asked

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages" / "qq"))


class FakeHost:
    """The session host's /api/agent routes, served in this process by the agent package's
    handlers (JSON both ways, as over HTTP); every call is kept."""

    url = "http://127.0.0.1:0"

    def __init__(self, life):
        self.life = life
        from harness_agent.runtime.world_exchange import Exchange

        self.server = SimpleNamespace(background={"agent": SimpleNamespace(life=lambda name: life, exchange=Exchange(lambda name: life),
                                                                           lives={life.identity.id: life})})
        self.calls = []

    def _route(self, path):
        from harness_agent.host import api

        parts = urlsplit(path)
        return api[parts.path.rsplit("/", 1)[1]], parts

    def get(self, path):
        handler, parts = self._route(path)
        self.calls.append(("GET", parts.path, parts.query))
        return json.loads(json.dumps(handler(self.server, parse_qs(parts.query))))

    def post(self, path, body, timeout=None):
        handler, parts = self._route(path)
        self.calls.append(("POST", parts.path, body))
        return json.loads(json.dumps(handler(self.server, json.loads(json.dumps(body)))))


def run(main, *words):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = main(list(words))
    return status, out.getvalue(), err.getvalue()


class Base(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": self.folder.name, "HARNESS_DATA": self.folder.name})
        self.env.start()
        self.lives = []

    def tearDown(self):
        for life in self.lives:
            life.close()
        mock.patch.stopall()
        self.env.stop()
        self.folder.cleanup()

    def life(self):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        life = Life(Identity("default"))
        life.given_ask = StandIn(life)
        life.start()
        self.lives.append(life)
        self.host = FakeHost(life)
        mock.patch("harness_agent.frontends.connect", lambda: self.host).start()
        return life


class FrontendTests(Base):
    def test_calendar_is_the_same_in_the_command_line_and_python(self):
        from harness_agent.frontends import calendar_main
        from harness_agent.sdk import Agent

        life = self.life()
        at = time.strftime("%Y-%m-%dT%H:%M", time.localtime(time.time() + 3600))
        status, out, _ = run(calendar_main, "add", "weekly report", "--at", at, "--kind", "goal")
        self.assertEqual(status, 0)
        self.assertIn("weekly report", out)
        entry, = life.calendar.rows()
        number = entry["id"].rpartition("/")[2]
        self.assertEqual((entry["by"], entry["kind"]), ("owner", "goal"))
        # What it did is on the same week: a turn of its own that the safety layer refused.
        life.activity.log(kind="turn", who="own", title="tidy the spreadsheet", outcome="refused", refused=True,
                          start=time.time() - 600, end=time.time() - 300)
        life.activity.log(kind="asleep", title="asleep", who="tree", start=time.time() - 7200, end=time.time() - 3600)
        status, out, _ = run(calendar_main, "list")
        self.assertIn("weekly report", out)
        self.assertIn(f"[{number}]", out)
        self.assertRegex(out, r"⊘ +own +tidy the spreadsheet")
        self.assertIn("asleep", out)
        week = Agent().calendar()
        self.assertEqual({e["title"] for e in week["entries"]}, {"weekly report", "tidy the spreadsheet", "asleep"})
        later = time.strftime("%Y-%m-%dT%H:%M", time.localtime(time.time() + 7200))
        Agent().calendar_move(entry["id"], later)
        self.assertEqual(time.strftime("%Y-%m-%dT%H:%M", time.localtime(life.calendar.rows()[0]["at"])), later)
        status, out, _ = run(calendar_main, "remove", number)
        self.assertEqual(life.calendar.rows(), [])
        status, _, err = run(calendar_main, "remove", "nothing")
        self.assertEqual(status, 2)
        self.assertIn("no calendar entry", err)

    def test_the_showcase_and_the_tasks_in_the_command_line(self):
        from harness_agent.frontends import showcase_main, tasks_main

        life = self.life()
        status, out, _ = run(showcase_main, "publish", "Rain", "--content", "It rains.")
        self.assertEqual(status, 0)
        self.assertRegex(out, r"^published \d+: Rain\n$")  # what can be installed is there too, and not in this list
        work = out.split(":")[0].split()[1]
        self.assertEqual(run(showcase_main, "list")[1], f"{work} · Rain [markdown] · owner\n")
        self.assertEqual(run(showcase_main, "comment", work, "still raining")[0], 0)
        self.assertEqual(run(showcase_main, "read", work)[1], "Rain · owner\n\nIt rains.\n\nowner: still raining\n")
        self.assertEqual(run(showcase_main, "remove", work)[0], 0)
        self.assertEqual(run(showcase_main)[1], "(empty)\n")

        self.assertEqual(run(tasks_main, "create", "water the plants")[:2], (0, "created water the plants\n"))
        number = run(tasks_main, "list")[1].splitlines()[0].partition(" ")[0]
        self.assertEqual(run(tasks_main, "claim", number)[:2], (0, f"claimed {number}\n"))
        self.assertEqual(run(tasks_main)[1].splitlines()[0], f"{number} · water the plants [claimed] · owner → owner")
        status, _, err = run(tasks_main, "claim", number)
        self.assertEqual(status, 2)
        self.assertIn("claimed", err)
        self.assertEqual(life.showcase.rows(), [])

    def test_options_before_the_subcommand_are_kept(self):
        """--identity and --json say the same before a subcommand as after it, in every command."""
        from harness_agent import frontends

        self.life()
        asked_for = []

        def resolve(name, **how):
            asked_for.append(name)
            return "default"

        mock.patch("harness_agent.frontends.state.resolve", resolve).start()
        commands = {"calendar": (frontends.calendar_main, "list"), "channels": (frontends.channels_main, "list"),
                    "library": (frontends.library_main, "tree"), "commons": (frontends.commons_main, "rooms"),
                    "showcase": (frontends.showcase_main, "list"), "tasks": (frontends.tasks_main, "list"),
                    "feeds": (frontends.feeds_main, "list")}
        for name, (main, word) in commands.items():
            with self.subTest(command=name, options="before"):
                del asked_for[:]
                status, out, err = run(main, "--identity", "other", "--json", word)
                self.assertEqual((status, asked_for[:1]), (0, ["other"]), err)  # the command asks first, the host after it
                json.loads(out)
            with self.subTest(command=name, options="after"):
                del asked_for[:]
                status, out, err = run(main, word, "--identity", "other", "--json")
                self.assertEqual((status, asked_for[:1]), (0, ["other"]), err)  # the command asks first, the host after it
                json.loads(out)
            with self.subTest(command=name, options="both"):  # the later one is the one meant
                del asked_for[:]
                status, out, err = run(main, "--identity", "other", word, "--identity", "another")
                self.assertEqual((status, asked_for[:1]), (0, ["another"]), err)
                self.assertRaises(ValueError, json.loads, out)

    def test_calendar_keeps_a_stretch_given_before_list(self):
        from harness_agent.frontends import calendar_main

        self.life()
        before = json.loads(run(calendar_main, "--from", "2031-02-03", "--to", "2031-02-05", "-q", "nothing", "--json", "list")[1])
        after = json.loads(run(calendar_main, "list", "--from", "2031-02-03", "--to", "2031-02-05", "-q", "nothing", "--json")[1])
        self.assertEqual((before["start"], before["end"]), (after["start"], after["end"]))
        asked_weeks = [query for _, path, query in self.host.calls if path.endswith("/calendar")]
        self.assertEqual(len(asked_weeks), 2)
        self.assertEqual(asked_weeks[0], asked_weeks[1])  # the same question to the host, the query too
        self.assertIn("q=nothing", asked_weeks[0])

    def test_chats_and_usage_come_from_the_host(self):
        from harness_agent.sdk import Agent

        life = self.life()
        life.given_ask.answer = lambda context, *_: Reply([asked("/App/chat", "send", participant={"platform": "harness", "account": "@user"},
                                                                 content={"text": "hello"})] if "chat/message" in context[-1]["text"] else [])
        self.assertEqual(Agent().say("hi")["answer"], "hello")
        chats = Agent().chats()
        self.assertEqual((chats[0]["chat"], chats[0]["preview"]), ("main", "hello"))
        usage = Agent().usage(week=True)
        self.assertIn("by_source", usage["today"])
        self.assertEqual(len(usage["week"]), 7)
        self.assertTrue(any(call[1] == "/api/agent/chats" for call in self.host.calls))


class QQAccount:
    """The OneBot simulator and the qq package's space on a loop of their own."""

    def __init__(self):
        from harness_qq import space as qq
        from harness_qq.simulator import Simulator

        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        holder = {}

        async def start():
            holder["sim"] = Simulator()
            await holder["sim"].start()
            holder["space"] = qq.QQSpace(holder["sim"].address)
            ready = asyncio.Event()
            self.loop.create_task(holder["space"].serve("ws://127.0.0.1:0",
                                                        lambda a: (holder.update(address=a), ready.set())))
            await ready.wait()
            for _ in range(100):
                if holder["space"].online:
                    break
                await asyncio.sleep(0.05)

        asyncio.run_coroutine_threadsafe(start(), self.loop).result(20)
        self.sim, self.address, self.space = holder["sim"], holder["address"], holder["space"]

    def private(self, user, text):
        self.loop.call_soon_threadsafe(lambda: self.sim.private_message(user, text))

    def close(self):
        finish_loop(self.loop, self.thread, self.space.space.close, self.sim.close)


class ChannelTests(Base):
    def test_a_channel_is_added_and_who_comes_in_is_decided(self):
        from harness_agent.frontends import channels_main
        from harness_agent.sdk import Agent

        account = QQAccount()
        self.addCleanup(account.close)
        life = self.life()
        # The kind and what it asks for come from the package's declaration.
        status, out, _ = run(channels_main, "kinds")
        self.assertIn("--dm", out)
        # The account logs in through its own service (here, at once).
        status, out, err = run(channels_main, "add", "qq", "--dm", "pairing", "--address", account.address, "--no-wait")
        self.assertEqual(status, 0, err)
        row = wait_for(lambda: next((r for r in Agent().channels() if r["state"] == "connected"), None))
        self.assertEqual((row["account"], row["object"], row["admission"]["people"], row["people"], "dm" in row["values"]), ("qq", "/App/qq", "ask first", [], False))
        listed = self.host.get("/api/agent/channels?identity=default&account=qq")["channels"][0]["known_groups"]
        self.assertEqual({g["id"] for g in listed}, {"group:123", "group:456"})
        # A stranger asks to come in: the command line shows it with what was said, and the person decides at a frontend.
        account.private(777, "hello?")
        request = wait_for(lambda: (Agent().channels()[0]["asking"] or [None])[0])
        self.assertEqual((request["said"], request["words"][0]["text"]), (1, "hello?"))
        status, out, _ = run(channels_main, "list")
        self.assertRegex(out, r"request-1 · qq · .* · 1 message\(s\) · asks to come in")
        self.assertIn("hello?", out)

        def decide(kind, **content):
            self.assertTrue(self.host.post("/api/agent/consent", {"identity": "default", "object": "/App/qq", "kind": kind, "content": content})["entered"])

        decide("admit", request=request["request"])
        decide("admit", groups=["group:456"])
        decide("admission", people="only those listed", hears={"group:456": "addressed"})
        row = Agent().channels()[0]
        self.assertEqual((row["asking"], [one["participant"]["account"] for one in row["people"]]), ([], ["777"]))
        status, out, err = run(channels_main, "who", "qq")
        self.assertRegex(out, r"people listed · groups ask")
        self.assertRegex(out, r"group +group:456 .* · addressed")
        self.assertRegex(out, r"group +group:123 .* · not admitted")
        status, _, err = run(channels_main, "set", "qq", "--dm", "open")
        self.assertEqual(status, 1)
        self.assertIn("who comes in is decided in", err)
        status, out, _ = run(channels_main, "disconnect", "qq")
        self.assertEqual((status, Agent().channels()[0]["state"]), (0, "disconnected"))
        wait_for(lambda: "qq" not in life.places)
        status, out, _ = run(channels_main, "remove", "qq")
        self.assertEqual((status, Agent().channels()), (0, []))

    def test_what_is_decided_needs_an_account(self):
        from harness_agent.frontends import channels_main

        self.life()
        status, _, err = run(channels_main, "remove", "qq")
        self.assertEqual(status, 1)
        self.assertIn("no channel account 'qq'", err)
        self.assertIn("the-harness channels lists the accounts", err)

    def test_without_a_channel_package_there_are_no_kinds_and_it_says_where_they_come_from(self):
        from harness_agent.frontends import channels_main
        from harness_agent.sdk import Agent

        self.life()
        with mock.patch("harness.sdk.served_spaces", lambda: {}):
            found = self.host.get("/api/agent/channels?identity=default")
            self.assertEqual((found["kinds"], found["channels"]), ([], []))
            self.assertIn("the-harness install", found["from"]["en"])
            self.assertIn("扩展包", found["from"]["zh"])
            self.assertEqual(Agent.channel_kinds(), [])
            status, out, _ = run(channels_main)
            self.assertIn("no channel is installed", out)
            self.assertIn("the-harness install", out)
            # Adding a kind nobody provides says so, with what to do.
            with mock.patch("harness.packages.ensure", lambda *a, **k: None):
                status, _, err = run(channels_main, "add", "pigeon", "--no-wait")
            self.assertEqual(status, 2)
            self.assertIn("no installed package provides a channel called 'pigeon'", err)

    def test_channels_kinds_works_with_multiple_identities_without_host(self):
        from harness_agent.memory import state
        from harness_agent.frontends import channels_main

        state.create("second")
        with mock.patch("harness.sdk.served_spaces", lambda: {}), \
             mock.patch("harness.sdk.Host.connect", side_effect=AssertionError("should not connect host")):
            status, out, err = run(channels_main, "kinds")
        self.assertEqual(status, 0, err)
        self.assertIn("the-harness install", out)


class DeclarationTests(TestCase):
    """What a channel's package declares is all the agent knows of it (channels.checked)."""

    SPACE = {"line": "An account of a chat service", "entry": "example.space:main", "channel": {
        "name": {"en": "Example chat", "zh": "示例聊天"},
        "serve": ["--config", "{config}", "--server", "{server}"],
        "fields": [{"id": "dm", "kind": "choice", "label": {"en": "Strangers", "zh": "陌生人"},
                    "choices": [{"value": "pairing", "en": "Pairing code", "zh": "配对码"}, {"value": "open"}]},
                   {"id": "server", "label": "Server", "default": "wss://chat.example"},
                   {"id": "token", "kind": "secret", "env": "EXAMPLE_TOKEN", "required": True}],
        "login": {"text": {"en": "Scan the code ({server})."}, "online": "example.online"},
        "admission": {"way": "dm"},
        "messages": {"event": "example.message", "reply": "example.reply", "send": "example.send"}}}

    def test_a_declaration_gives_names_fields_steps_and_verbs(self):
        from harness_agent.places import channels

        found = channels.checked("example", "example-chat", self.SPACE)
        self.assertEqual((found["name"], found["package"]), ({"en": "Example chat", "zh": "示例聊天"}, "example-chat"))
        # One language given: it stands for both.
        self.assertEqual((found["groups"], found["admission"]), (None, {"way": "dm"}))
        self.assertEqual(found["login"]["text"], {"en": "Scan the code ({server}).", "zh": "Scan the code ({server})."})
        dm, server, token = found["fields"]
        self.assertEqual((dm["default"], dm["choices"][0]), ("pairing", {"value": "pairing", "en": "Pairing code",
                                                                         "zh": "配对码"}))
        self.assertEqual(dm["choices"][1], {"value": "open", "en": "open", "zh": "open"})
        self.assertEqual((token["kind"], token["env"], token["required"]), ("secret", "EXAMPLE_TOKEN", True))
        # The values of an account: defaults filled in, a choice checked, a secret kept apart.
        values, secrets = channels._values(found, {"token": "t0k"})
        self.assertEqual((values, secrets), ({"dm": "pairing", "server": "wss://chat.example"}, {"token": "t0k"}))
        self.assertEqual(channels._serve(found, "example-2", "default", "channels/example-2.json", values),
                         ["example", "--config", "channels/example-2.json", "--server", "wss://chat.example"])
        for wrong, code in (({"dm": "everyone", "token": "t"}, "field_choice"), ({}, "field_required"),
                            ({"colour": "red", "token": "t"}, "no_field")):
            with self.assertRaises(Exception) as refused:
                channels._values(found, wrong)
            self.assertEqual(refused.exception.code, code)

    def test_a_declaration_that_does_not_read_says_what_is_wrong(self):
        from harness_agent.places import channels

        broken = {"entry": "x:main", "channel": {"serve": ["--key", "{token}"], "messages": {},
                                                 "fields": [{"id": "token", "kind": "secret"}],
                                                 "groups": {"list": "x.groups"}}}
        with self.assertRaises(ValueError) as error:
            channels.checked("x", "x", broken)
        said = str(error.exception)
        for part in ("a secret names the environment variable", "serve names {token}", "messages.event is missing"):
            self.assertIn(part, said)
