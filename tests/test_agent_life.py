"""The life of an agent with the space of the qq package on a OneBot simulator: what is said in a group and in private is
answered there, and what comes during a pause afterwards. And how the service starts the lives."""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from unittest import TestCase, mock

import helpers  # noqa: F401  (source paths)


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages" / "qq"))


def finish_loop(loop, thread, *closing):
    """Close what runs on a fixture's own event loop, end every task still on it, and close
    the loop. A task left pending is destroyed whenever it is collected, and asyncio writes
    that onto the stderr of whatever test runs then."""
    async def shut():
        for close in closing:
            await close()
        tasks = [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    asyncio.run_coroutine_threadsafe(shut(), loop).result(10)
    loop.call_soon_threadsafe(loop.stop)
    thread.join(10)
    loop.close()


def wait_for(check, seconds=20.0):
    end = time.time() + seconds
    while time.time() < end:
        found = check()
        if found:
            return found
        time.sleep(0.05)
    raise AssertionError("timed out")


class QQ:
    """The OneBot simulator and the qq package's space, on a loop of their own."""

    def __init__(self, folder):
        from harness_qq import space as qq
        from harness_qq.simulator import Simulator

        config = Path(folder) / "qq.json"
        config.write_text(json.dumps({"identity": "default", "dm": "open", "groups": {"123": "mention"}, "owner": "555"}),
                          encoding="utf-8")
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        holder = {}

        async def start():
            holder["sim"] = Simulator()
            await holder["sim"].start()
            holder["space"] = qq.QQSpace(holder["sim"].address, settings=qq.Settings(config))
            ready = asyncio.Event()
            self.loop.create_task(holder["space"].serve("ws://127.0.0.1:0", lambda a: (holder.update(address=a), ready.set())))
            await ready.wait()
            for _ in range(100):
                if holder["space"].online:
                    break
                await asyncio.sleep(0.05)

        asyncio.run_coroutine_threadsafe(start(), self.loop).result(20)
        self.raw, self.address, self.space = holder["sim"], holder["address"], holder["space"]
        loop, raw = self.loop, self.raw

        class OnItsLoop:
            """The simulator is driven from its own loop."""
            def __getattr__(self, name):
                return lambda *a, **k: loop.call_soon_threadsafe(lambda: getattr(raw, name)(*a, **k))

        self.sim = OnItsLoop()

    def close(self):
        finish_loop(self.loop, self.thread, self.space.space.close, self.raw.close)


class QQTests(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        patched = mock.patch.dict(os.environ, {"HARNESS_HOME": self.folder.name, "HARNESS_DATA": self.folder.name})
        patched.start()
        self.addCleanup(patched.stop)
        self.qq = QQ(self.folder.name)
        self.addCleanup(self.qq.close)

    def test_it_answers_in_the_group_and_in_private(self):
        from harness_agent.agent import Reply
        from harness_agent.memory.state import Identity
        from harness_agent.runtime.life import Life
        from world_entries import StandIn, asked

        def answer(context, _call, _stopped):
            """To the message that is what the wake is about, once."""
            if any(entry["from"] == "call" for entry in context):
                return Reply()
            about = "\n".join(entry["text"] for entry in context if entry["text"].startswith("What caused this wake"))
            for path, component, who in (("/App/group_chat/qq:group%3A123/", "group_chat", {"group": {"platform": "qq", "group": "group:123"}}),
                                         ("/App/chat/qq:777/", "chat", {"participant": {"platform": "qq", "account": "777"}})):
                if "chat/message, " in about and path in about:
                    return Reply([asked(f"/App/{component}", "send", **who, content={"text": f"about {about.split(path)[1].split(',')[0]}"})])
            return Reply()

        life = Life(Identity("default"))
        life.given_ask = StandIn(life)
        life.given_ask.answer = answer
        life.start()
        self.addCleanup(life.close)
        life.connect("space", id="qq", title="QQ", address=self.qq.address, channel="qq")
        wait_for(lambda: life.places["qq"].online)

        def sent():
            return [(one.get("group_id") or one.get("user_id"), json.dumps(one["message"])) for one in list(self.qq.raw.sent)]

        self.qq.sim.group_message(123, 42, "what time tomorrow?", at_self=True, name="Ming")
        wait_for(lambda: len(sent()) == 1)
        self.qq.sim.private_message(777, "hello?")  # who it does not know
        wait_for(lambda: len(sent()) == 2)
        life.pause()
        self.qq.sim.group_message(123, 42, "and where?", name="Ming")
        wait_for(lambda: life.entering())
        time.sleep(0.5)
        self.assertEqual(len(sent()), 2)
        life.resume()
        wait_for(lambda: len(sent()) == 3)
        self.assertEqual([str(where) for where, _ in sent()], ["123", "777", "123"])
        for (_, text), part in zip(sent(), ("about 1", "about 1", "about 3")):
            self.assertIn(part, text)


class ServiceLifecycleConcurrencyTests(TestCase):
    """Service.life() must serialize startup per identity so concurrent HTTP requests
    never spawn duplicate Life instances or race on .turn.lock."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": self.folder.name, "HARNESS_DATA": self.folder.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.folder.cleanup()

    def test_service_life_locks_per_identity_without_blocking_other_identities(self):
        from harness_agent.runtime.life import Service
        from harness_agent.memory import state as agent_state

        agent_state.create("alpha")
        agent_state.create("beta")
        server = type("Srv", (), {"server_address": ("127.0.0.1", 0), "token": "t"})()
        service = Service(server)

        alpha_entered = threading.Event()
        release_alpha = threading.Event()

        class FakeLife:
            def __init__(self, ident):
                self.identity = ident
                self.alive = False
                self.closed = False

            def start(self):
                if self.identity.id == "alpha":
                    alpha_entered.set()
                    release_alpha.wait(timeout=5)
                self.alive = True

            def attach_commons(self, *args, **kwargs):
                pass

            def close(self):
                self.alive = False
                self.closed = True

        service.make = FakeLife

        alpha_holder = {}
        t_alpha = threading.Thread(target=lambda: alpha_holder.setdefault("life", service.life("alpha")))
        t_alpha.start()
        self.assertTrue(alpha_entered.wait(timeout=5))

        # Starting beta must not block while alpha is still starting.
        beta_life = service.life("beta")
        self.assertTrue(beta_life.alive)
        self.assertEqual(beta_life.identity.id, "beta")

        release_alpha.set()
        t_alpha.join(timeout=5)
        self.assertTrue(alpha_holder["life"].alive)

        service.close_life("alpha")
        self.assertTrue(alpha_holder["life"].closed)
        self.assertNotIn("alpha", service.lives)
        self.assertEqual([item.identity.id for item in service.active()], ["beta"])
        service.close()
        self.assertTrue(beta_life.closed)
        self.assertEqual(service.active(), [])
