"""The terminal chat on an identity's chats: its conversation is the identity's main
conversation through the host (say, then the record polled), notices about its other chats are
"—" lines that are never written into the main conversation's record, approvals are answered
through the host, and /calendar, /library (the tree browsed like folders) and /usage draw what
the routes give; harness host and harness library tree in the core command line."""
import asyncio
import contextlib
import io
import os
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import helpers  # noqa: F401
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from harness.host.client import RemoteError
from harness.tui import agent as life_view
from harness.tui import views
from test_agent_frontends import Base
from test_agent_life import wait_for
from test_tui_recovery import chat as bare_chat


class Routes:
    """The test host as the session host answers over HTTP: a route its agent package does
    not have is refused with "no such route" (the chat then goes on without it)."""

    def __init__(self, host):
        self.host = host

    def __getattr__(self, name):
        return getattr(self.host, name)

    def get(self, path):
        try:
            return self.host.get(path)
        except KeyError:
            raise RemoteError("no such route") from None

    def post(self, path, body, timeout=None):
        try:
            return self.host.post(path, body, timeout)
        except KeyError:
            raise RemoteError("no such route") from None


class Following:
    """An AgentChat's records, read on a thread of their own until stopped."""

    def __init__(self, conversation):
        self.records, self.stop = [], threading.Event()
        self.thread = threading.Thread(target=self._read, args=(conversation,), daemon=True)
        self.thread.start()

    def _read(self, conversation):
        for record in conversation.records(self.stop):
            self.records.append(record)

    def close(self):
        self.stop.set()
        self.thread.join(5)


class AgentChatTests(Base):
    def setUp(self):
        super().setUp()
        mock.patch.object(life_view, "LOOK", 0.1).start()
        mock.patch.object(life_view, "POLL", 0.05).start()
        self.followers = []

    def tearDown(self):
        for following in self.followers:
            following.close()  # before the lives close and their folder goes
        super().tearDown()

    def follow(self, life):
        conversation = life_view.AgentChat(Routes(self.host), {"id": life.identity.id, "name": life.identity.name})
        following = Following(conversation)
        self.followers.append(following)
        return conversation, following

    def test_the_chat_is_the_main_conversation_and_others_are_notices_only(self):
        life = self.life(["Hello, owner."])
        conversation, following = self.follow(life)
        wait_for(lambda: conversation.life)
        conversation.send("hi")
        reply = wait_for(lambda: [r for r in following.records if r.get("event") == "reply"])
        self.assertEqual(reply[0]["text"], "Hello, owner.")
        self.assertTrue(any(r.get("event") == "user" and r["text"] == "hi" for r in following.records))
        # Something happens in another chat of the identity: a notice, printed only.
        life.chats.ensure("place-qq-group-1", kind="place", title="QQ · Weekend hike", place="qq")
        time.sleep(0.2)
        life.chats.record("place-qq-group-1", "outcome", verb="qq.send", end="refused",
                          reason="only the owner may have it touch files")
        found = wait_for(lambda: [r for r in following.records if r.get("event") == "notice"])
        line = life_view.lines(found[-1])[0]
        self.assertEqual(line[0], "— QQ · Weekend hike: qq.send refused (only the owner may have it touch files)")
        self.assertEqual([r for r in life.chats.read("main") if r["event"] in ("notice", "agent_state")], [])
        posted = [call[1] for call in self.host.calls if call[0] == "POST"]
        self.assertEqual(set(posted), {"/api/agent/opened", "/api/agent/say"})

    def test_agent_chat_supports_live_steer_route(self):
        life = self.life(["Steered reply."])
        conversation, following = self.follow(life)
        wait_for(lambda: conversation.life)
        res = conversation.steer("adjust course")
        self.assertEqual(res["chat"], "main")
        wait_for(lambda: [r for r in following.records if r.get("event") == "reply"])
        posted = [call[1] for call in self.host.calls if call[0] == "POST"]
        self.assertIn("/api/agent/steer", posted)

    def test_an_approval_is_answered_through_the_host(self):
        life = self.life()
        conversation, following = self.follow(life)
        answer = {}
        threading.Thread(target=lambda: answer.update(state=life.approvals.ask("main", "git push origin main",
                                                                                 verb="send")), daemon=True).start()
        card = wait_for(lambda: [r for r in following.records if r.get("event") == "approval"
                                 and r.get("state") == "waiting"])[0]
        self.assertIn(card["code"], conversation.pending)
        # The terminal chat asks; Enter on "Yes" answers it through the host.
        found = bare_chat(conversation=conversation, identity={"id": "default", "name": "default"})
        printed = []
        found._print = lambda *lines: printed.extend(lines)
        found._agent_show(card)
        self.assertEqual(found.ask["request_id"], card["code"])
        self.assertEqual([o[1] for o in found.ask["options"]], ["Allow once", "Allow for this session", "Deny"])
        self.assertIn("git push origin main", found.ask["what"])
        self.assertIn('a step of the kind "send"', found.ask["why"])
        found._answer(0)
        function, *args = found.sent[-1]
        function(*args)
        wait_for(lambda: answer.get("state"))
        self.assertEqual(answer["state"][0], "approved")
        with self.assertRaises(ValueError):
            conversation.confirm(True)  # nothing waits any more

    def test_the_chat_prints_records_and_skips_its_own_echo(self):
        conversation = SimpleNamespace(pending={}, title="Main conversation", life={})
        found = bare_chat(conversation=conversation, echoed="hello", identity={"id": "default", "name": "default"})
        printed = []
        found._print = lambda *lines: printed.extend(str(getattr(line, "plain", line)) for line in lines)
        found._agent_show({"event": "user", "text": "hello", "agent_chat": "main"})
        self.assertEqual(printed, [])
        found._agent_show({"event": "turn_started", "agent_chat": "main"})
        self.assertEqual(found.status, "RUNNING")
        found._agent_show({"event": "outcome", "verb": "git push", "end": "done", "agent_chat": "main"})
        found._agent_show({"event": "learned", "kind": "memory", "name": "pull requests in English",
                           "agent_chat": "main"})
        found._agent_show({"event": "notice", "text": "QQ · Weekend hike 14 new · /sessions", "agent_chat": "main"})
        self.assertEqual(printed, ["  ✓ git push done", "＋ noted  pull requests in English · private",
                                   "— QQ · Weekend hike 14 new · /sessions"])

    def test_agent_chat_set_model_preserves_options_and_syncs_meta(self):
        posted = []

        class StubHost:
            def get(self, path):
                return {"chat": "main", "held": False, "running": None, "queued": []}

            def post(self, path, body):
                posted.append((path, body))
                return {"chats": []}

        conv = life_view.AgentChat(StubHost(), {"id": "default", "name": "default"}, "main")
        self.assertTrue(conv._sync_meta({"model": "opus-4", "effort": "medium", "model_options": {"thinking": "on"}}))
        self.assertEqual((conv.model, conv.effort, conv.model_options), ("opus-4", "medium", {"thinking": "on"}))
        # Updating effort preserves model and model_options via POST /api/agent/chats
        conv.set_model(reasoning_effort="high")
        self.assertEqual(posted[-1], ("/api/agent/chats", {
            "identity": "default", "action": "model", "chat": "main",
            "model": "opus-4", "effort": "high", "model_options": {"thinking": "on"},
        }))
        # _control emits meta_now when meta changes
        emitted = list(conv._control({"meta": {"model": "sonnet-4", "effort": "low", "model_options": {"speed": "fast"}},
                                      "live": None}))
        meta_events = [row for row in emitted if row.get("event") == "meta_now"]
        self.assertEqual(len(meta_events), 1)
        self.assertEqual((meta_events[0]["model"], meta_events[0]["effort"], meta_events[0]["model_options"]),
                         ("sonnet-4", "low", {"speed": "fast"}))


class BrowseTests(unittest.IsolatedAsyncioTestCase):
    async def browse(self, typed, **options):
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            answer = asyncio.ensure_future(views.browse("Library", ["skills", "a", "b", "tree", "c"], **options))
            await asyncio.sleep(0.1)
            pipe.send_text(typed)
            return await asyncio.wait_for(answer, 5)

    async def test_group_names_are_not_picked_and_keys_come_back(self):
        self.assertEqual(await self.browse("\x1b[B\x1b[B\r", headers=[0, 3]), ("enter", 4))
        self.assertEqual(await self.browse("u", headers=[0, 3], keys="u"), ("u", 1))
        self.assertEqual(await self.browse("\x7f", headers=[0, 3], back=True), ("left", None))


class CoreCommandTests(unittest.TestCase):
    def test_harness_host_shows_the_identities_it_holds(self):
        from harness import cli

        class Host:
            url = "http://127.0.0.1:8780"

            def info(self):
                return {"pid": 4120, "version": "0.87.0", "started": time.time() - 60}

            def get(self, path):
                if path == "/api/agent/identities":
                    return [{"id": "default", "name": "Yu"}, {"id": "work", "name": "Work assistant"}]
                if path.startswith("/api/agent/life"):
                    return {"places": [1, 2, 3] if "default" in path else [1, 2], "busy": ["main"] if "default" in path else []}
                return {"chats": [{}, {}, {}]}

        lines = cli.host_lines(Host())
        self.assertIn("pid 4120", lines[0])
        self.assertEqual(lines[1], "  identities  default Yu (3 places) · work Work assistant (2 places)")
        self.assertEqual(lines[2], "  chats       6 · 1 working")
        out = io.StringIO()
        with mock.patch("harness.host.Host.connect", return_value=None), contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["host"]), 0)
        self.assertIn("no session host runs", out.getvalue())

    def test_harness_library_tree_is_the_identitys(self):
        from harness import cli

        given = []
        with mock.patch("harness.extensions.require", return_value=lambda words: given.append(words) or 0), \
                mock.patch("harness.packages.activate"):
            self.assertEqual(cli.main(["library", "tree", "desktop/spreadsheet", "--identity", "work"]), 0)
        self.assertEqual(given, [["tree", "desktop/spreadsheet", "--identity", "work"]])


if __name__ == "__main__":
    unittest.main()
