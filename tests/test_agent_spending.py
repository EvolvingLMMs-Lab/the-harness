"""Spending: what a call costs (reported, estimated from prices, local, unpriced) and the
ledger it is kept in, which limits nothing; when the quota of the agent's model is used up a
conversation's turn ends while its program goes on, and the agent's dialogue stops calling
the model (test_world_model.py has the quota itself)."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest import TestCase, mock

import helpers  # noqa: F401  (source paths)
sys.path.insert(0, str(helpers.ROOT / "packages" / "agent"))
from harness import spending
from harness.runtime.decision.model import ChatModel, ChatReply, ScriptedChat
from harness.runtime.decision.thoughts import Thought
from harness.spending import Account, SpendingLimit
from harness_agent.memory import state
from harness_agent.world import Model, open_model


class Counting(ScriptedChat):
    def __init__(self, replies, usage=None, provider=None):
        super().__init__(replies)
        self.provider = provider  # openrouter: its calls have a price
        self.asked, self.usage = 0, usage or {}

    def complete(self, system, messages, **options):
        self.asked += 1
        reply = super().complete(system, messages)
        return ChatReply(reply.text, usage=dict(self.usage))


class CostTests(TestCase):
    def test_reported_estimated_local_and_unpriced(self):
        remote = SimpleNamespace(model="m", base_url="https://api.example.com/v1", prices={})
        self.assertEqual(spending.cost(remote, {"cost_usd": 0.25})["basis"], "reported")
        priced = SimpleNamespace(model="m", base_url="https://api.example.com/v1",
                                 prices={"input": 0.5, "output": 2.0})
        estimate = spending.cost(priced, {"input_tokens": 1_000_000, "output_tokens": 500_000})
        self.assertEqual((estimate["cost_usd"], estimate["basis"], estimate["priced"]), (1.5, "estimated", True))
        for url in ("http://localhost:11434/v1", "http://127.0.0.1:8000/v1", "http://192.168.1.20:8000/v1"):
            local = spending.cost(SimpleNamespace(model="m", base_url=url), {"input_tokens": 99})
            self.assertEqual((local["cost_usd"], local["priced"], local["basis"]), (0.0, False, "local"), url)
        self.assertEqual(spending.cost(remote, {})["cost_usd"], None)
        self.assertEqual(spending.cost(remote, {})["basis"], "unpriced")

    def test_prices_come_from_the_model_entry(self):
        from harness import model_list, providers
        row = model_list.entry({"provider": "deepseek", "model": "deepseek-chat", "prices": {"input": 0.27, "output": 1.1}})
        self.assertEqual(row["prices"], {"input": 0.27, "output": 1.1})
        with self.assertRaises(ValueError):
            model_list.entry({"provider": "deepseek", "model": "x", "prices": {"input": -1}})
        role = providers.model_role(row)
        self.assertEqual(role["prices"], {"input": 0.27, "output": 1.1})
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "test"}):
            self.assertEqual(ChatModel(role).prices, {"input": 0.27, "output": 1.1})


class AccountTests(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.account = Account(Path(temp.name) / "usage")
        self.paid = SimpleNamespace(model="paid", base_url=None)
        self.local = SimpleNamespace(model="local", base_url="http://127.0.0.1:8000/v1")

    def test_calls_are_kept_and_none_is_limited(self):
        self.account.charge(self.paid, {"cost_usd": 0.75}, {"kind": "chat", "id": "s1"})
        self.account.charge(self.paid, {"cost_usd": 50.0}, {"kind": "task", "id": "r1"})
        self.account.charge(self.local, {"input_tokens": 10})
        day = self.account.day()
        self.assertEqual((day["cost_usd"], day["calls"], day["priced_calls"], day["unpriced_calls"]), (50.75, 3, 2, 1))
        self.assertEqual({row["kind"] for row in day["by_source"] if "kind" in row}, {"chat", "task"})
        self.assertEqual(spending.line(day), "today $50.75 · 1 unpriced calls")
        with mock.patch("harness.spending.today", return_value="2200-01-01"):
            self.assertEqual(self.account.day()["cost_usd"], 0.0)

    def test_a_call_under_a_plan_is_counted_the_same_for_a_day_and_for_a_stretch(self):
        plan = SimpleNamespace(model="default", plan=True)
        for _ in range(3):
            self.account.charge(plan, {"cost_usd": 0.2})
        self.account.charge(self.local, {"input_tokens": 10})
        self.account.charge(self.paid, {"cost_usd": 0.75})
        day, span = self.account.day(), self.account.span("week")
        counts = ("calls", "priced_calls", "plan_calls", "unpriced_calls")
        self.assertEqual([day[name] for name in counts], [5, 1, 3, 1])
        self.assertEqual([day[name] for name in counts], [span["days"][-1][name] for name in counts])
        self.assertEqual([self.account.week()[0][name] for name in counts], [5, 1, 3, 1])
        self.assertEqual(span["calls"], {"total": 5, "priced": 1, "plan": 3, "unpriced": 1})
        self.assertEqual(spending.line(day), "today $0.75 · 1 unpriced calls")
        self.assertIn("1 priced calls, 3 calls under your plan, 1 calls without a price", spending.report(self.account)[0])

    def test_with_only_calls_under_a_plan_none_is_said_to_have_no_price(self):
        self.account.charge(SimpleNamespace(model="default", plan=True), {})
        day = self.account.day()
        self.assertEqual((day["plan_calls"], day["unpriced_calls"], spending.line(day)), (1, 0, "today $0.00"))
        self.account.charge(self.paid, {"cost_usd": 0.75})
        self.assertNotIn("plan", spending.report(Account(self.account.directory.parent / "none"))[0])

    def test_a_thought_is_charged_after_the_world_let_it_execute(self):
        chat = Counting(["one", "two"], usage={"cost_usd": 1.2}, provider="openrouter")
        world_model = Model(self.account.directory.parent / "world", clock=time.time, limit=3.0)
        first = Thought("main", "start", chat, "", [], timeout=10, account=self.account, source={"kind": "task"},
                        world_model=world_model)
        self.assertEqual(first.complete().text, "one")
        second = Thought("main", "start", chat, "", [], timeout=10, account=self.account, world_model=world_model)
        with self.assertRaises(SpendingLimit):
            second.complete()
        self.assertEqual(chat.asked, 1)
        self.assertEqual(self.account.day()["cost_usd"], 1.2)


class ConversationTests(TestCase):
    """A real conversation of the session host, charged to an identity's account."""

    def test_at_the_limit_the_turn_ends_and_the_program_goes_on(self):
        from harness import settings
        from harness.host.tasks import TaskHost, TaskServer
        program = ("<python>\nuntil(None)\nimport time\nfor tick in range(20):\n    print('tick', tick, flush=True)\n"
                   "    time.sleep(0.25)\n</python>")
        chat = Counting([program, "never asked"], usage={"cost_usd": 1.0})
        from harness import embodiments
        # The program gives the model its turn back at once: without an environment a
        # conversation would hold the turn 30 s for it, past its end.
        grace = embodiments._CORE_KINDS["none"].agent["runtime"]
        with tempfile.TemporaryDirectory() as root, mock.patch.dict(grace, {"turn_grace_seconds": 0}), \
                mock.patch.dict(os.environ, {settings.KEY: "test-no-network", "HARNESS_HOME": str(Path(root) / "home")}):
            account = Account(Path(root) / "home" / "agents" / "work" / "usage")
            world_model = open_model(state.create("work", root=Path(root) / "home" / "agents"), clock=time.time)
            world_model.change(limit=1.0)  # the first call uses it up
            app = TaskHost(Path(root) / "host", chat=chat, verifier=ScriptedChat([]))
            app.settings.update({"learning": {"mode": "frozen"}, "limits": {"agent_depth": 0}})
            server = TaskServer(("127.0.0.1", 0), app, token="test")
            try:
                run = app.start(server, "Count to eight", workspace="none",
                                runtime={"identity": "work", "account": str(account.directory)})
                task = server.conversations[run]
                path = task.directory / "events.jsonl"

                def records():
                    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] \
                        if path.exists() else []
                deadline = time.monotonic() + 60
                while not any(row["event"] == "turn_result" for row in records()) and time.monotonic() < deadline:
                    time.sleep(0.05)
                ended = next(row for row in records() if row["event"] == "turn_result")
                while time.monotonic() < deadline and not any(row["event"] == "cell" for row in records()):
                    time.sleep(0.05)
                later = records()
                spent = account.day()
                meta = json.loads((task.directory / "meta.json").read_text(encoding="utf-8"))
                with self.assertRaisesRegex(ValueError, "under HARNESS_HOME"):
                    app.start(server, "Elsewhere", workspace="none", runtime={"account": str(Path(root) / "x")})
            finally:
                for conversation in server.conversations.values():
                    conversation.close()
                for thread in list(app._threads.values()):
                    thread.join(15)
                app.close()
                server.server_close()
        self.assertEqual(ended["reason"], "spending")
        self.assertEqual(chat.asked, 1)  # the model was not asked again
        self.assertTrue(any(row["event"] == "spending_limit" for row in later))
        cell = next(row for row in later if row["event"] == "cell")
        self.assertEqual(cell["result"]["status"], "ok")
        self.assertIn("tick 19", cell["result"]["stdout"])
        # The turn ended while the program ran; the program went on to its end after it.
        self.assertGreater(cell["seq"], ended["seq"])
        self.assertGreater(cell["time"], ended["time"] + 2)
        self.assertEqual(meta["identity"], "work")
        self.assertEqual(spent["calls"], 1)
        self.assertEqual(spent["by_source"][0]["kind"], "task")
