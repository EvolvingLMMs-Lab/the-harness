"""Every way there is to have an agent's model execute, one test for each: with the quota used up the model is asked
no single time, whatever it is asked for, and with the quota back it is asked again. Then what happens when it runs
out half way, and that an execution uses the same whomever it is for.

The models are stand-ins that count how often they are asked: a chat model in this process, the HTTP transport, an
agent that speaks ACP in a process of its own, and a command line agent."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

import helpers

sys.path.insert(0, str(helpers.ROOT / "packages" / "agent"))
sys.path.insert(0, str(helpers.ROOT / "packages" / "external-agents"))
from harness.runtime.decision.model import ChatReply
from harness.sdk import SpendingLimit
from harness_agent.memory import state
from harness_agent.runtime.life import Life
from harness_agent.world import Model, open_model
from harness_external_agents.acp import AcpSession
from harness_external_agents.acp_runtime import SharedPeerPool
from harness_external_agents.agents import ExternalAgent
from harness_external_agents.conversation import AcpConversationRun, blank_complete_acp
from quota_helper import use_up

HTTP = {"backend": "openai_chat", "base_url": "https://api.example.com/v1", "model": "m"}


class Counting:
    """A chat model that counts how often it is asked."""

    model, provider = "counting", "test"
    context_window = None

    def __init__(self, *replies, dollars=0.01):
        self.replies, self.dollars, self.asked = list(replies), dollars, 0
        self.before = lambda: None

    def complete(self, system, messages, **_options):
        self.asked += 1
        self.before()
        text = self.replies.pop(0) if self.replies else "<done>ok</done>"
        return ChatReply(text, usage={"input_tokens": 10, "output_tokens": 1, "cost_usd": self.dollars})


# An ACP agent. Each prompt is written to the log; "SLOW" goes on, telling what it cost, until it is cancelled.
AGENT = r'''
import json, sys, threading, time
log, cancelled, sessions = sys.argv[1], set(), 0
lock = threading.Lock()

def send(message):
    with lock:
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        sys.stdout.flush()

def update(sid, **what):
    send({"method": "session/update", "params": {"sessionId": sid, "update": what}})

def prompt(ident, sid, text):
    with open(log, "a", encoding="utf-8") as out:
        out.write(json.dumps(text) + "\n")
    cost = 0.0
    if "LIMIT" in text:
        return send({"id": ident, "error": {"code": -32000, "message": "You've hit your usage limit, try again in 2 hours"}})
    if "SLOW" in text:
        while sid not in cancelled:
            cost += 0.05
            update(sid, sessionUpdate="usage_update", used=90000, size=100000, cost={"currency": "USD", "amount": cost})
            time.sleep(0.05)
        cancelled.discard(sid)
        return send({"id": ident, "result": {"stopReason": "cancelled"}})
    if "FILL" in text:
        update(sid, sessionUpdate="usage_update", used=90000, size=100000, cost={"currency": "USD", "amount": 0.01})
    if "REFUSED" in text:
        send({"id": 900, "method": "session/request_permission", "params": {"sessionId": sid, "toolCall": {
            "toolCallId": "t", "kind": "execute", "title": "rm", "rawInput": {"command": "rm"}},
            "options": [{"optionId": "a", "kind": "allow_once"}, {"optionId": "r", "kind": "reject_once"}]}})
        time.sleep(0.5)
    elif "without a reply after a tool call" not in text:
        update(sid, sessionUpdate="agent_message_chunk", content={"type": "text", "text": "said"})
    send({"id": ident, "result": {"stopReason": "end_turn", "usage": {"inputTokens": 100, "cachedReadTokens": 50, "outputTokens": 5}}})

for line in sys.stdin:
    message = json.loads(line)
    method, params, ident = message.get("method"), message.get("params") or {}, message.get("id")
    if method == "initialize":
        send({"id": ident, "result": {"protocolVersion": 1, "agentCapabilities": {}}})
    elif method == "session/new":
        sessions += 1
        send({"id": ident, "result": {"sessionId": f"s{sessions}", "configOptions": []}})
    elif method == "session/cancel":
        cancelled.add(params["sessionId"])
    elif method == "session/prompt":
        text = "\n".join(part.get("text", "") for part in params["prompt"])
        threading.Thread(target=prompt, args=(ident, params["sessionId"], text), daemon=True).start()
    elif method is not None and ident is not None:
        send({"id": ident, "result": {}})
'''


class Entries(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        env = mock.patch.dict(os.environ, {"HARNESS_DATA": str(self.root / "data"), "HARNESS_HOME": str(self.root / "home")})
        env.start()
        self.addCleanup(env.stop)
        self.chat = Counting()

    def wait(self, until, seconds=20.0):
        deadline = time.monotonic() + seconds
        while not (found := until()):
            self.assertLess(time.monotonic(), deadline, "it did not come about")
            time.sleep(0.01)
        return found

    def life(self, chat=None, *, start=False, **given) -> Life:
        identity = state.Identity("default")
        life = Life(identity, model=lambda *_a, **_k: chat or self.chat, clock=time.time, orient_on_start=False, **given)
        life.blank_llm_fn = None
        life.review_model = lambda: chat or self.chat
        self.addCleanup(lambda: life.alive and life.close() or life.chats.close())
        if start:
            life.start()
        return life

    def none_then_some(self, model: Model, do, asked=None):
        """Nothing is asked with the quota used up; with the quota back it is."""
        asked = asked or (lambda: self.chat.asked)
        before = asked()
        use_up(model)
        do()
        self.assertEqual(asked(), before)
        model.change(limit=None)
        do()
        self.assertGreater(asked(), before)

    def assertRefused(self, function, *args, **given):
        """`function` may do nothing, or say that the quota is used up."""
        try:
            return function(*args, **given)
        except SpendingLimit:
            return None


class TurnTests(Entries):
    """What a turn asks a model for by the way: its roles, its own compaction, its sub-agents."""

    def test_a_sub_agent_of_the_command_line(self):
        started, model = self.root / "started", Model(self.root / "world", clock=time.time)
        script = self.root / "agent.py"
        script.write_text(f"open({str(started)!r}, 'a').write('x')\nprint('{{\"said\": \"done\"}}', flush=True)\n", encoding="utf-8")

        class Agent(ExternalAgent):
            kind = "test"

            def command(self):
                return [sys.executable, str(script)]

            def argv(self, executable):
                return executable

            def read(self, event):
                self._used["1"] = {"cost_usd": 0.4}
                self.result = event["said"]

        ends = []

        def do():
            agent = Agent("do it", self.root / f"agent-{len(ends)}", budget={}, world_model=model)
            agent.start().join(20)
            ends.append(agent.summary)

        self.none_then_some(model, do, lambda: len(started.read_text()) if started.exists() else 0)
        self.assertIn("quota is used up", ends[0]["error"])
        self.assertEqual(ends[1]["status"], "finished")
        model.change(limit=3)
        do()
        self.assertEqual(model.remaining().left, 60)     # what it said it cost

class OutsideLifeTests(Entries):
    def test_a_conversation_of_the_host_asks_the_world_of_its_identity(self):
        from harness.host.tasks import TaskHost

        state.Identity("default")
        model = TaskHost._world_model("default")
        use_up(model)
        self.assertEqual(open_model(state.Identity("default"), clock=time.time).remaining().left, 0)
        self.assertIsNone(TaskHost._world_model(None))


class AcpTests(Entries):
    """An agent that executes its model itself: one execution for each prompt."""

    def setUp(self):
        super().setUp()
        self.agent, self.log = self.root / "agent.py", self.root / "prompts.jsonl"
        self.agent.write_text(AGENT, encoding="utf-8")
        self.pool = SharedPeerPool()
        self.addCleanup(self.pool.close_all)
        self.model = Model(self.root / "world", clock=time.time)
        self.argv = [sys.executable, "-X", "utf8", "-u", str(self.agent), str(self.log)]

    def prompts(self) -> list:
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()] if self.log.exists() else []

    def conversation(self, name="run", **runtime):
        config = SimpleNamespace(main={"backend": "acp", "agent": "acp:one", "model": "default"}, runtime=runtime)
        run = AcpConversationRun(config, self.root / name, self.argv, cwd=self.root, peer_pool=self.pool)
        run.world_model, run.ends = self.model, []
        run.on_turn_done = lambda reason, result: run.ends.append((reason, result))
        thread = threading.Thread(target=run.run, daemon=True)
        thread.start()
        self.addCleanup(lambda: (run.close(), thread.join(10)))
        self.wait(lambda: run.status == "IDLE")
        return run

    def turn(self, run, text):
        before = len(run.ends)
        run.send_message(text)
        self.wait(lambda: len(run.ends) > before)
        return run.ends[-1]

    def used_up_by_the_first(self):
        """The first prompt that ends has used the quota up."""
        report = self.model.report

        def reported(execution, usage=None, **end):
            return report(execution, {**(usage or {}), "cost_usd": 500.0} if end.get("finished") else usage, **end)

        return mock.patch.object(self.model, "report", reported)

    def test_a_turn(self):
        run = self.conversation()
        self.none_then_some(self.model, lambda: self.turn(run, "hello"), lambda: len(self.prompts()))
        self.assertEqual([reason for reason, _ in run.ends], ["spending", "reply"])
        self.assertIsInstance(run.ends[0][1], SpendingLimit)

    def test_an_agent_whose_provider_refuses_is_asked_again_with_the_next_message(self):
        for asked in (1, 2, 3, 4):      # a run that failed is over: the next message has one of its own
            self.assertEqual(self.turn(self.conversation(f"run-{asked}"), "LIMIT")[0], "error")
            self.assertEqual(len(self.prompts()), asked)
        self.assertEqual((self.model.change()["left"], self.model._shared.running), (100, []))
        self.assertEqual(self.turn(self.conversation(), "hello"), ("reply", "said"))

    def test_a_message_put_in_while_a_turn_goes_on(self):
        run = self.conversation()
        self.model.change(limit=300)
        with self.used_up_by_the_first():
            run.send_message("SLOW")
            self.wait(self.prompts)
            run.send_message("and this")            # the prompt is ended, and this is the next of the turn
            self.wait(lambda: run.ends)
        self.assertEqual((run.ends[0][0], len(self.prompts())), ("spending", 1))
        self.model.change(limit=None)
        self.assertEqual(self.turn(run, "and this"), ("reply", "said"))

    def test_the_compaction_in_a_turn(self):
        run = self.conversation(compact_at_tokens=1000)
        self.turn(run, "FILL")
        self.assertEqual(len(self.prompts()), 1)
        self.none_then_some(self.model, lambda: self.turn(run, "next"), lambda: len(self.prompts()))
        self.assertIn("Summarize our conversation", self.prompts()[1])

    def test_a_compaction_asked_for(self):
        run = self.conversation()
        self.none_then_some(self.model, lambda: self.assertRefused(run.compact), lambda: len(self.prompts()))

    def test_the_prompt_after_a_step_was_refused(self):
        run = self.conversation()
        run.approval_handler = lambda _request: (False, "the policy says no")
        self.model.change(limit=3)
        with self.used_up_by_the_first():
            reason, _ = self.turn(run, "REFUSED")
        self.assertEqual((reason, len(self.prompts())), ("spending", 1))
        self.model.change(limit=None)
        self.turn(run, "REFUSED")
        self.assertEqual(len(self.prompts()), 3)

    def test_a_prompt_without_a_conversation(self):
        self.none_then_some(self.model, lambda: self.assertRefused(
            blank_complete_acp, "acp:one", self.argv, prompt="grow", peer_pool=self.pool, world_model=self.model),
            lambda: len(self.prompts()))

    def test_a_task_of_the_host_with_an_agent(self):
        with mock.patch("harness_external_agents.acp.home", return_value=self.root):
            session = AcpSession(self.root / "task", "acp:one", self.root, self.argv)
            self.addCleanup(session.close)
            session.world_model = self.model
            session.start("hello", ()) if hasattr(session, "start") else session.open("hello", ())
            self.wait(lambda: session.status == "IDLE" and self.prompts())
            before = len(self.prompts())
            use_up(self.model)
            with self.assertRaises(SpendingLimit):
                session.send_message("again")
            self.assertEqual(len(self.prompts()), before)
            self.model.change(limit=3)
            self.model.change(fill=True)
            session.send_message("SLOW")
            self.wait(lambda: self.model.remaining().left == 0)      # it tells what it costs, and is cancelled
            self.wait(lambda: session.status == "IDLE")
            self.assertEqual((len(self.prompts()), self.model._shared.running), (before + 1, []))

    def test_a_prompt_is_cancelled_and_settled_when_the_quota_runs_out(self):
        from harness.spending import Account

        run = self.conversation()
        run.account = Account(self.root / "usage")
        self.model.change(limit=3)          # $1, and it tells $0.05 more every 0.05 seconds
        reason, error = self.turn(run, "SLOW")
        self.assertEqual((reason, type(error)), ("spending", SpendingLimit))
        self.assertEqual((self.model.remaining().left, self.model._shared.running), (0, []))
        there = self.model._now()[0]["there"]
        self.assertTrue(-0.25 <= there <= 0.01, there)
        # A turn that was cut short is charged as well: what it would have cost, under the plan it runs on.
        day = run.account.day()
        self.assertEqual((day["calls"], day["cost_usd"]), (1, 0.0))
        self.assertGreaterEqual(run.account.calls()[0]["plan_usd"], 1.0)
        self.model.change(limit=None)
        self.assertEqual(self.turn(run, "hello"), ("reply", "said"))

    def test_a_prompt_that_is_stopped_is_settled_with_what_it_used(self):
        run = self.conversation()
        self.model.change(limit=300)
        run.send_message("SLOW")
        self.wait(lambda: self.model.remaining().left < 100)
        run.cancel()
        self.wait(lambda: run.ends)
        self.assertEqual((run.ends[0][0], self.model._shared.running), ("interrupted", []))


del Entries
if __name__ == "__main__":
    unittest.main()
