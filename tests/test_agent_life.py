"""The resident life of an identity: a QQ group through the OneBot simulator, the owner's
words from several frontends in one queue, pausing, a restart carrying on from the record,
and old events reaching the model as one summary."""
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

from harness.runtime.decision.model import ScriptedChat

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


class Recorder(ScriptedChat):
    """Scripted replies; what each call was shown is kept."""

    def __init__(self, replies):
        super().__init__([json.dumps(r) if not isinstance(r, str) else r for r in replies])
        self.seen = []
        self.lock = threading.Lock()

    def complete(self, system, messages, **options):
        with self.lock:
            self.seen.append(messages)
            return super().complete(system, messages, **options)


class NoTasks:
    def submit(self, goal, *, library=None):
        raise AssertionError("no task expected")

    def cancel(self, run):
        pass


class QQ:
    """The OneBot simulator and the qq package's space, on a loop of their own."""

    def __init__(self, folder):
        from harness_qq import space as qq
        from harness_qq.simulator import Simulator

        config = Path(folder) / "qq.json"
        config.write_text(json.dumps({"identity": "default", "groups": {"123": "mention"}, "owner": "555"}),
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


class LifeTests(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": self.folder.name, "HARNESS_DATA": self.folder.name})
        self.env.start()
        self.qq = QQ(self.folder.name)

    def tearDown(self):
        self.qq.close()
        self.env.stop()
        self.folder.cleanup()

    def life(self, chat, connect=True):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        identity = Identity("default")
        life = Life(identity, model=lambda: chat, tasks=lambda row: NoTasks())
        life.start()
        if connect and not any(p.get("kind") == "space" for p in __import__("harness_agent.places.places", fromlist=["load"]).load(identity)):
            life.connect("space", id="qq", title="QQ", address=self.qq.address, channel="qq")
        wait_for(lambda: life.places["qq"].online)
        return life

    def records(self, life, chat, event=None):
        return [r for r in life.chats.read(chat) if event is None or r["event"] == event]

    def test_a_mention_in_the_group_wakes_it_and_it_answers_there(self):
        chat = Recorder(['<python>\nlife.send("7:30 at the south gate")\n</python>', "<done>replied</done>"])
        life = self.life(chat)
        self.qq.sim.group_message(123, 42, "anyone around?", name="Ming")
        self.qq.sim.group_message(123, 42, "what time tomorrow?", at_self=True, name="Ming")
        group = wait_for(lambda: life.chats.find("qq", "group:123"))
        done = wait_for(lambda: [r for r in self.records(life, group, "outcome") if r.get("verb") == "qq.reply"])
        self.assertEqual(done[0]["end"], "done")
        # One wake for the mention; the unmentioned message only went into the record.
        self.assertGreaterEqual(len(chat.seen), 1)
        events = [r for r in self.records(life, group, "event") if r["kind"] == "qq.message"]
        self.assertEqual([r["addressed"] for r in events], [False, True])
        # The list marks the group's chat; the main conversation stays the owner's private chat.
        row = next(r for r in life.chats.listing() if r["chat"] == group)
        self.assertGreater(row["unread"], 0)
        life.close()

    def test_paused_it_records_and_answers_after_resuming(self):
        chat = Recorder(['<python>\nlife.send("here now")\n</python>', "<done>replied</done>"])
        life = self.life(chat)
        life.pause()
        self.qq.sim.group_message(123, 42, "hello?", at_self=True)
        group = wait_for(lambda: life.chats.find("qq", "group:123"))
        wait_for(lambda: self.records(life, group, "event"))
        time.sleep(0.5)
        self.assertEqual(chat.seen, [])
        life.resume()
        wait_for(lambda: [r for r in self.records(life, group, "outcome") if r.get("verb") == "qq.reply"])
        self.assertGreaterEqual(len(chat.seen), 1)
        life.close()

    def test_the_owner_from_two_frontends_is_one_queue_and_qq_joins_the_main_conversation(self):
        from harness_agent.memory.state import Identity

        Identity("default").set_setting("proactive", "off")
        chat = Recorder(["one", "two", "three"])
        life = self.life(chat)
        first = life.say("main", "from the app")
        second = life.say("main", "from the terminal")
        wait_for(lambda: len(self.records(life, "main", "reply")) == 2)
        self.qq.sim.private_message(555, "from my phone")
        replies = wait_for(lambda: len(self.records(life, "main", "reply")) == 3 and self.records(life, "main", "reply"))
        self.assertEqual([r["text"] for r in replies], ["one", "two", "three"])
        users = self.records(life, "main", "user")
        self.assertEqual([u["text"] for u in users], ["from the app", "from the terminal", "from my phone"])
        self.assertEqual(users[2]["channel"], "qq")
        self.assertNotEqual(first["queued"], second["queued"])
        wait_for(lambda: [r for r in self.records(life, "main", "outcome") if r.get("verb") == "reply"])
        life.close()

    def test_after_a_restart_queued_work_is_done_and_old_events_come_as_one_summary(self):
        from harness_agent.memory.state import Identity

        chat = Recorder(["<done>nothing worth answering now</done>"])
        life = self.life(chat)
        # Opt into stale-event folding explicitly (default stale_hours is 0 = preserve all timestamps).
        life.identity.set_setting("stale_hours", 6.0)
        life.pause()
        self.qq.sim.group_message(123, 42, "old question", at_self=True)
        group = wait_for(lambda: life.chats.find("qq", "group:123"))
        wait_for(lambda: life.waiting.get(group))
        # Ten hours pass while it is down.
        for event in life.waiting[group]:
            event["time"] -= 10 * 3600
        life._persist()
        life.close()
        state = json.loads((Identity("default").directory / "life-state.json").read_text(encoding="utf-8"))
        self.assertTrue(state["paused"])
        again = self.life(chat, connect=False)
        again.resume()
        wait_for(lambda: self.records(again, group, "done"))
        shown = json.dumps(chat.seen[-1], ensure_ascii=False)
        self.assertIn("earlier events older than 6 hours", shown)
        self.assertIn("old question", shown)
        again.close()

    def test_say_and_steer_persist_client_id_and_attachments_on_user_record(self):
        from harness_agent import host as agent_host
        from harness_agent.runtime.world_exchange import Exchange

        chat = Recorder(["got it"])
        life = self.life(chat)
        try:
            att = life.chats.attach("main", "shot.png", b"\x89PNG\r\n\x1a\n", "image/png")
            svc = type("Svc", (), {"life": lambda _self, _id: life, "exchange": Exchange(lambda _id: life)})()
            server = type("Srv", (), {"background": {"agent": svc}})()
            res = agent_host.say(server, {
                "identity": "default",
                "chat": "main",
                "text": "check screenshot",
                "files": [att["id"]],
                "client_id": "p-client-42",
            })
            self.assertIn("queued", res)
            wait_for(lambda: len(self.records(life, "main", "reply")) == 1)
            users = self.records(life, "main", "user")
            self.assertEqual(len(users), 1)
            self.assertEqual(users[0].get("client_id"), "p-client-42")
            self.assertEqual(len(users[0].get("files") or []), 1)
            self.assertEqual(users[0]["files"][0]["id"], att["id"])

            # Verify Session.steer also persists client_id and serialized files on its user record
            session = life.sessions["main"]
            sent_msgs = []
            fake_run = type("Run", (), {
                "status": "RUNNING",
                "send_message": lambda _self, msg, files=(): sent_msgs.append((msg, list(files))),
            })()
            session._in_turn = True
            session._task_run = fake_run
            try:
                ok = session.steer("follow up", files=[att], client_id="p-steer-7")
                self.assertTrue(ok)
            finally:
                session._in_turn = False
                session._task_run = None
            steered_users = [u for u in self.records(life, "main", "user") if u.get("steered")]
            self.assertEqual(len(steered_users), 1)
            self.assertEqual(steered_users[0].get("client_id"), "p-steer-7")
            self.assertEqual(steered_users[0]["files"][0]["id"], att["id"])
        finally:
            life.close()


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

    def test_concurrent_service_life_starts_single_instance_without_turn_lock_errors(self):
        from harness_agent.runtime.life import Life, Service
        from harness_agent.memory import state as agent_state

        agent_state.create("claude")
        chat = Recorder(["<done>nothing to do</done>"])
        created = []
        created_lock = threading.Lock()
        server = type("Srv", (), {"server_address": ("127.0.0.1", 0), "token": "t"})()
        service = Service(server)

        def make_life(identity):
            time.sleep(0.05)  # widen the startup window so concurrent callers overlap reliably
            life = Life(identity, model=lambda: chat, tasks=lambda row: NoTasks(), orient_on_start=True)
            with created_lock:
                created.append(life)
            return life

        service.make = make_life

        workers = 4
        barrier = threading.Barrier(workers)
        results = [None] * workers
        errors = []

        def worker(idx):
            try:
                barrier.wait(timeout=5)
                results[idx] = service.life("claude")
            except BaseException as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(workers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15)

        try:
            self.assertEqual(errors, [])
            self.assertEqual(len(created), 1, f"expected 1 Life instance, got {len(created)}")
            self.assertEqual(len({id(item) for item in results}), 1)

            life = results[0]
            wait_for(lambda: any(r.get("event") in ("done", "reply") for r in life.chats.read("main")))
            rows = life.chats.read("main")
            started = [r for r in rows if r.get("event") == "life" and r.get("state") == "started"]
            reactions = [r for r in rows if r.get("event") == "reaction" and r.get("node") == "unhandled_world"]
            err_rows = [r for r in rows if r.get("event") == "error"]
            self.assertEqual(len(started), 1)
            self.assertEqual(len(reactions), 1)
            self.assertEqual(err_rows, [])
        finally:
            for item in created:
                if item.alive:
                    item.close()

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

