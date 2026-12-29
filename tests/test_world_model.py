"""The model of a world (harness_agent/world/model.py): the quota that limits it, by its four operations and a
clock that the tests set; that the model is no object of the world; and, from the sources, that nothing else has
a model execute and that the quota is not told whom an execution is for."""

from __future__ import annotations

import ast
import os
from pathlib import Path
import random
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

import helpers

sys.path.insert(0, str(helpers.ROOT / "packages" / "agent"))
from harness.runtime.decision.model import ChatModel
from harness.sdk import Preempted, RequestCancellation, SpendingLimit
from harness_agent.memory import state
from harness_agent.world import Model, NoSuchObject, Remaining, World, open_model
from harness_agent.world import model as module

HOUR, DAY = 3600.0, 86400.0
CHAT = SimpleNamespace(model="m", provider="test", base_url=None, prices={})


class Clocked(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder, self.now = Path(folder.name) / "world", 1_000_000.0
        self.model = self.open()

    def open(self, **given) -> Model:
        return Model(self.folder, clock=lambda: self.now, **given)

    def use(self, dollars, chat=CHAT, seconds=1.0):
        """One execution, from beginning to end."""
        execution = self.model.begin(chat)
        self.assertIsNotNone(execution)
        self.model.report(execution, {"cost_usd": dollars, "seconds": seconds}, finished=True)

    def left(self) -> int:
        return self.model.remaining().left


class QuotaTests(Clocked):
    def test_without_a_limit_everything_executes(self):
        self.assertEqual(self.model.change()["limit"], None)
        for _ in range(30):
            self.use(1000.0)
        self.assertEqual(self.model.remaining(), Remaining(100, 999, 999.0))
        self.assertEqual(self.model.change(), {"limit": None, "left": 100, "next": None})

    def test_what_is_kept_comes_back_and_lets_begin(self):
        self.model.change(limit=6)     # $2 are kept at most, $4 come back in 24 hours
        self.assertEqual(self.model.remaining(), Remaining(100, 20, 1.7))   # at $0.10 an execution
        self.use(1.0)
        self.assertEqual(self.left(), 50)
        self.now += 6 * HOUR
        self.assertEqual(self.left(), 100)
        self.now += 100 * DAY          # no more than that is kept
        self.assertEqual(self.left(), 100)
        self.use(1.95)                 # $0.05 are left, it takes $0.10 to begin
        self.assertEqual(self.model.remaining()[:2], (0, 0))
        self.assertIsNone(self.model.begin(CHAT))
        back = self.model.change()["next"]
        self.assertAlmostEqual(back - self.now, 0.05 / 4 * DAY, places=3)
        self.now = back - 1
        self.assertIsNone(self.model.begin(CHAT))
        self.now = back + 1
        self.assertEqual(self.left(), 5)
        self.assertIsNotNone(self.model.begin(CHAT))

    def test_too_much_used_is_owed_up_to_a_quarter(self):
        self.model.change(limit=6)
        self.use(2.3)
        self.assertAlmostEqual(self.model.change()["next"] - self.now, 0.4 / 4 * DAY, places=3)
        self.model.change(fill=True)
        self.use(100.0)
        self.assertAlmostEqual(self.model.change()["next"] - self.now, 0.6 / 4 * DAY, places=3)   # 3.6 hours

    def test_the_usual_execution_is_the_median_of_the_last(self):
        self.model.change(limit=300)    # $100
        for dollars in (1, 1, 1, 50):
            self.use(dollars)
        self.model.change(fill=True)
        self.assertEqual(self.model.remaining().executions, 999)   # four are too few to know it
        self.use(1)
        self.model.change(fill=True)
        self.assertEqual(self.model.remaining(), Remaining(100, 100, 8.3))

    def test_in_any_24_hours_no_more_is_let_execute_than_the_limit_and_the_last_execution(self):
        """Whatever the pattern: what is used stays within the limit, plus what the executions that went on when it
        ran out used beyond it and is no longer owed."""
        for seed in range(3):
            pick = random.Random(seed)
            self.folder = self.folder.parent / f"world-{seed}"
            self.model = self.open()
            self.model.change(limit=9)
            used = []
            for _ in range(300):
                self.now += pick.choice((1, 60, 600, 4 * HOUR)) * pick.random()
                execution = self.model.begin(CHAT)
                if execution is None:
                    continue
                dollars = pick.choice((0.02, 0.1, 0.5, 0.9))
                self.model.report(execution, {"cost_usd": dollars}, finished=True)
                used.append((self.now, dollars))
            for at, _dollars in used:
                within = sum(dollars for when, dollars in used if at <= when < at + DAY)
                self.assertLessEqual(within, 9 + 0.9)

    def test_executions_that_go_on_use_together_and_all_are_stopped(self):
        self.model.change(limit=6)
        stopped = []
        going = [self.model.begin(CHAT, on_stop=lambda name=name: stopped.append(name)) for name in "abc"]
        self.assertEqual(self.left(), 85)      # each holds what it takes to begin
        self.assertTrue(self.model.report(going[0], {"cost_usd": 0.8}))
        self.assertTrue(self.model.report(going[1], {"cost_usd": 0.8}))
        self.assertEqual(self.left(), 15)      # $1.60 and what the third holds
        self.assertTrue(self.model.report(going[0], {"cost_usd": 0.9}))    # the whole each time, not what is new
        self.assertEqual(stopped, [])
        self.assertFalse(self.model.report(going[1], {"cost_usd": 1.2}))
        self.assertEqual((sorted(stopped), [one.stopped for one in going]), (["a", "b", "c"], ["quota"] * 3))
        self.assertEqual(self.model.remaining().left, 0)
        for one, dollars in zip(going, (0.9, 1.2, 0.0)):
            self.model.report(one, {"cost_usd": dollars}, finished=True)
        self.model.change(fill=True)
        self.assertEqual(self.left(), 100)     # nothing is held any more

    def test_an_execution_that_tells_nothing_is_estimated_by_its_time_and_settled_by_what_it_used(self):
        self.model.change(limit=6)
        execution = self.model.begin(CHAT)
        self.now += 600
        self.assertTrue(self.model.report(execution, {"seconds": 600}))
        self.assertAlmostEqual(self.model._now()[0]["there"], 1.5, places=2)     # $0.05 a minute, and $2 at most
        self.model.report(execution, {"cost_usd": 0.1, "seconds": 600}, finished=True)
        self.assertAlmostEqual(self.model._now()[0]["there"], 1.9, places=2)
        self.assertFalse(self.model.report(execution, {"cost_usd": 5}))          # it is over: nothing more is taken
        self.assertAlmostEqual(self.model._now()[0]["there"], 1.9, places=2)

    def test_what_a_usage_is_worth(self):
        priced = SimpleNamespace(prices={"input": 10.0, "output": 30.0})
        local = SimpleNamespace(prices={}, base_url="http://127.0.0.1:8000/v1")
        million = {"input_tokens": 3_000_000, "cached_tokens": 1_000_000, "cache_write_tokens": 1_000_000,
                   "output_tokens": 1_000_000}
        for chat, usage, dollars in ((CHAT, {**million, "cost_usd": 0.5}, 0.5), (priced, million, 10 + 12.5 + 1 + 30),
                                     (CHAT, million, 4 + 5 + 0.4 + 20), (local, million, 0.1 + 0.1 + 0.01 + 0.5),
                                     (CHAT, {"input_tokens": 0, "seconds": 9}, None)):
            worth = module._worth(chat, usage)
            self.assertEqual(None if worth is None else round(worth, 6), dollars)

    def test_a_change_of_the_limit_holds_at_once(self):
        self.model.change(limit=3)      # $1
        self.use(1.0)
        self.assertEqual(self.left(), 0)
        self.assertEqual(self.model.change(limit=6)["left"], 50)      # the dollar more that is kept is there
        self.assertEqual(self.model.change(limit=30)["left"], 90)
        self.assertEqual(self.model.change(limit=3)["left"], 100)     # no more than is kept at most
        self.use(0.5)
        self.assertEqual(self.model.change(limit=3)["left"], 50)      # the same again changes nothing
        self.assertEqual(self.model.change(limit=2)["left"], 75)      # $0.50 of $0.67
        self.assertEqual(self.model.change(limit=None)["left"], 100)
        self.use(500)
        self.assertEqual(self.model.change(limit=2)["left"], 100)     # from none: full
        self.use(5)
        self.assertEqual(self.model.change(fill=True)["left"], 100)
        for limit in (0, 0.5, 1000.5, -1, "3", True, float("nan")):
            with self.assertRaises(ValueError):
                self.model.change(limit=limit)
        going = self.model.begin(CHAT)
        self.model.change(limit=300)
        self.assertTrue(self.model.report(going, {"cost_usd": 50}))
        self.model.change(limit=1)
        self.assertEqual(going.stopped, "")
        self.assertFalse(self.model.report(going, {"cost_usd": 51}))  # what goes on is under the new limit too

    def test_it_is_kept_and_goes_on_after_a_restart(self):
        self.model.change(limit=6)
        self.use(1.5)
        going = self.model.begin(CHAT)
        self.model.report(going, {"cost_usd": 0.1})
        del self.model, going           # the process is gone: what it used is used, what it held is not
        self.now += 3 * HOUR            # $0.50 come back, also while nothing runs
        self.model = self.open(limit=600.0)
        self.assertEqual(self.model.remaining()[:2], (45, 9))
        self.assertEqual([path.name for path in sorted(self.folder.iterdir()) if path.suffix != ".lock"], ["model.json"])

    def test_a_clock_that_went_back_counts_as_no_time(self):
        self.model.change(limit=6)
        self.use(1.0)
        self.now -= 10 * DAY
        self.assertEqual(self.left(), 50)
        self.use(0.0)
        self.now += 3 * HOUR
        self.assertEqual(self.left(), 75)

    def test_two_openings_use_one_quota(self):
        other = self.open()
        self.model.change(limit=6)
        going = other.begin(CHAT)
        self.assertEqual(self.left(), 95)
        self.use(2.0)
        self.assertEqual((other.remaining().left, going.stopped), (0, "quota"))

    def test_whoever_runs_the_world_stops_one_execution_or_all(self):
        stopped = []
        one, two = (self.model.begin(CHAT, on_stop=lambda name=name: stopped.append(name)) for name in ("one", "two"))
        self.model.stop(one)
        self.model.stop(one)
        self.assertEqual((stopped, one.stopped, two.stopped), (["one"], "stopped", ""))
        self.assertFalse(self.model.report(one, {}))
        self.assertTrue(self.model.report(two, {}))
        self.model.pause()
        self.assertEqual((stopped, two.stopped), (["one", "two"], "paused"))
        self.assertIsNone(self.model.begin(CHAT))
        self.assertIsNone(self.open().begin(CHAT))
        self.model.resume()
        three = self.model.begin(CHAT, on_stop=lambda: stopped.append("three"))
        self.model.report(three, {}, finished=True)
        self.model.stop(three)      # also what would follow it is not to begin
        self.assertEqual((stopped[-1], three.stopped), ("three", "stopped"))
        self.assertIsNotNone(self.model.begin(CHAT))


class CompleteTests(Clocked):
    """`Model.complete`, around the requests of a ChatModel."""

    def chat(self, transport, **config) -> ChatModel:
        return ChatModel({"backend": "openai_chat", "base_url": "https://api.example.com/v1", "model": "m",
                          "prices": {"input": 1.0, "output": 1.0}, **config}, transport=transport)

    @staticmethod
    def body(tokens=1_000_000):
        return {"choices": [{"message": {"content": "hi"}}], "usage": {"prompt_tokens": tokens, "completion_tokens": 0}}

    def test_one_execution_for_each_request_also_for_one_sent_again(self):
        self.model.change(limit=6)
        sent, begun = [], []

        def transport(*_a, **_k):
            sent.append(self.left())
            if len(sent) < 3:
                raise RuntimeError("Provider HTTP 500: later")
            return self.body()

        with mock.patch("time.sleep"):
            reply = self.model.complete(self.chat(transport), "", [{"role": "user", "content": "hi"}], on_begin=begun.append)
        self.assertEqual((reply.text, len(sent), len(begun), len({id(one) for one in begun})), ("hi", 3, 3, 3))
        self.assertEqual(sent, [95, 95, 95])      # a request that failed used nothing
        self.assertEqual(self.left(), 50)
        self.assertTrue(all(one.finished for one in begun))

    def test_nothing_is_sent_again_when_it_is_used_up_meanwhile(self):
        self.model.change(limit=6)
        sent = []

        def transport(*_a, **_k):
            sent.append(1)
            self.use(3.0)
            raise RuntimeError("Provider HTTP 500: later")

        with mock.patch("time.sleep"), self.assertRaises(SpendingLimit):
            self.model.complete(self.chat(transport), "", [{"role": "user", "content": "hi"}])
        self.assertEqual(len(sent), 1)
        with self.assertRaises(SpendingLimit):
            self.model.complete(self.chat(transport), "", [{"role": "user", "content": "hi"}])
        self.assertEqual(len(sent), 1)

    def test_a_request_is_cut_off_when_the_quota_is_used_up_and_the_time_it_took_is_taken(self):
        self.model.change(limit=6)
        asked = threading.Event()

        def transport(_url, _headers, _payload, _timeout, *, cancellation):
            asked.set()
            cancellation.event.wait(10)
            self.now += 60
            cancellation.check()

        transport.cancellable = True
        failed = []

        def ask(cancellation=None):
            try:
                self.model.complete(self.chat(transport), "", [], **({"cancellation": cancellation} if cancellation else {}))
            except BaseException as error:  # noqa: BLE001 - Preempted is none of Exception
                failed.append(error)

        thread = threading.Thread(target=ask)
        thread.start()
        asked.wait(10)
        self.use(3.0)
        thread.join(10)
        self.assertIsInstance(failed[0], SpendingLimit)
        self.assertEqual(self.model._shared.running, [])
        # Stopped by whoever asked for it, it ends as a request that was cut off always did.
        self.model.change(fill=True)
        asked.clear()
        cancellation = RequestCancellation()
        thread = threading.Thread(target=ask, args=(cancellation,))
        thread.start()
        asked.wait(10)
        self.model.stop(self.model._shared.running[0])
        thread.join(10)
        self.assertIsInstance(failed[1], Preempted)
        self.assertAlmostEqual(self.model._now()[0]["there"], 2 - 0.05, places=2)

    def test_a_provider_that_refuses_ends_the_execution_and_no_more(self):
        """When to ask it again is for whoever asks: here nothing is held back, however often it refuses."""
        self.model.change(limit=6)
        for error in ("Provider HTTP 402: insufficient credits", "You've hit your usage limit, try again in 2 hours",
                      "Provider HTTP 429: rate limit reached") * 3:
            refusing = SimpleNamespace(prices={}, complete=mock.Mock(side_effect=RuntimeError(error)))
            with self.assertRaisesRegex(RuntimeError, error[:20]):
                self.model.complete(refusing, "", [])
            self.assertEqual(refusing.complete.call_count, 1)
            self.assertEqual((self.left(), self.model._shared.running), (100, []))
        self.model.change(limit=None)
        self.assertEqual(self.model.change(), {"limit": None, "left": 100, "next": None})


class TokensTests(Clocked):
    """How many tokens executions used, as whoever had the model execute reads it."""

    def test_of_several_executions(self):
        first = {"input_tokens": 100, "cached_tokens": 60, "output_tokens": 7, "cost_usd": 1, "context_tokens": 107, "context_window": 1000}
        second = {"input_tokens": 200, "cached_tokens": 0, "cache_write_tokens": 50, "output_tokens": 3, "context_tokens": 250, "context_window": 1000}
        self.assertEqual(module.tokens_of([first, second]), {"input_tokens": 300, "cached_tokens": 60, "cache_write_tokens": 50, "output_tokens": 10,
                                                             "context_tokens": 250, "context_window": 1000, "context_share": 0.25})
        self.assertEqual(module.tokens_of([module.tokens_of([first]), second]), module.tokens_of([first, second]))
        self.assertEqual(module.tokens_of([first, {"cost_usd": 0.0}]), module.tokens_of([first]))  # the last one failed

    def test_what_nobody_said_is_not_there(self):
        for usage, found in (({}, {}), ({"cost_usd": 0.5, "seconds": 3}, {}), ({"input_tokens": 0, "output_tokens": 0}, {}), ({"input_tokens": 5, "output_tokens": 0}, {"input_tokens": 5, "output_tokens": 0}),
                             ({"context_window": 1000}, {}), ({"context_tokens": 10}, {"context_tokens": 10})):
            with self.subTest(usage):
                self.assertEqual(module.tokens_of([usage]), found)

    def test_an_execution_has_what_was_reported_of_it(self):
        execution = self.model.begin(CHAT)
        self.model.report(execution, {"context_tokens": 40, "context_window": 100})
        self.assertEqual(module.tokens_of([execution.usage]), {"context_tokens": 40, "context_window": 100, "context_share": 0.4})
        self.model.report(execution, {"input_tokens": 90, "output_tokens": 1}, finished=True)
        self.model.report(execution, {"input_tokens": 7000}, finished=True)  # it is over
        self.assertEqual(module.tokens_of([execution.usage]), {"input_tokens": 90, "output_tokens": 1, "context_tokens": 40, "context_window": 100, "context_share": 0.4})


class WorldTests(Clocked):
    def test_the_model_is_no_object_of_the_world(self):
        with World(self.folder, clock=lambda: self.now, model=self.model) as world:
            with world.initial_state() as initial:
                chest = initial.create(None, "chest", {"n": 1})
                initial.create(chest, "coin", {})
            world.begin()
            self.assertIs(world.model, self.model)
            names, objects = [], [None]
            while objects:
                for name, found in world.components(objects.pop()):
                    names.append(name)
                    objects.append(found)
            self.assertEqual(sorted(names), ["chest", "coin"])
            for path in ("/model", "/model.json", "/World.model", "/quota", "/chest/model", "/chest/../model"):
                with self.assertRaises(NoSuchObject, msg=path):
                    world.resolve(path)
            for given in (self.model, self.model.begin(CHAT)):
                for ask in (world.location, world.container, world.content, world.path):
                    with self.assertRaises(Exception):
                        ask(given)
            # Whatever happens to it changes no object, and nothing that happens in the world changes it.
            before = (world.content(chest), len(list(world.executions())))
            self.model.change(limit=6)
            self.use(3.0)
            self.model.pause()
            self.assertEqual((world.content(chest), len(list(world.executions()))), before)
        with World(self.folder.parent / "other", clock=lambda: self.now) as world:
            self.assertIsNone(world.model)


class EarlierLimitTests(unittest.TestCase):
    """What earlier versions had in the settings: dollars a day, calls a day, and a part kept back."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        env = mock.patch.dict(os.environ, {"HARNESS_DATA": str(self.root / "data"), "HARNESS_HOME": str(self.root / "home")})
        env.start()
        self.addCleanup(env.stop)

    def identity(self, name, settings="", ran=False):
        identity = state.create(name, root=self.root / "agents")
        if settings:
            (identity.directory / "settings.toml").write_text(settings, encoding="utf-8")
        if ran:
            (identity.directory / "usage").mkdir(exist_ok=True)
            (identity.directory / "usage" / "limits.json").write_text('{"daily_budget": 0.0}', encoding="utf-8")
        return identity

    def limit(self, identity):
        return open_model(identity, clock=lambda: 5.0).change()["limit"]

    def test_a_limit_a_day_becomes_the_24_hour_limit_and_0_stays_none(self):
        own = self.identity("own", '[agent]\ndaily_budget = 3.0\nreserve = 0.5\ndaily_calls = 40\nproactive = "off"\n')
        self.assertEqual(self.limit(own), 3.0)
        self.assertEqual((own.directory / "settings.toml").read_text(encoding="utf-8").strip(), '[agent]\nproactive = "off"')  # the rest stays, also what nothing reads
        self.assertEqual(self.limit(self.identity("zero", "[agent]\ndaily_budget = 0.0\nreserve = 2.0\n")), None)
        self.assertEqual(self.limit(self.identity("calls", "[agent]\ndaily_calls = 9\n")), None)
        self.assertEqual(self.limit(self.identity("new")), None)

    def test_it_is_taken_over_once(self):
        own = self.identity("once", "[agent]\ndaily_budget = 3.0\n")
        self.assertEqual(self.limit(own), 3.0)
        open_model(own, clock=lambda: 5.0).change(limit=None)
        (own.directory / "settings.toml").write_text("[agent]\ndaily_budget = 3.0\n", encoding="utf-8")
        self.assertEqual(self.limit(own), None)

    def test_the_limit_this_computer_set_for_all_holds_for_those_that_ran_under_it(self):
        from harness.paths import data

        data().mkdir(parents=True, exist_ok=True)
        (data() / "config.toml").write_text("[agent]\ndaily_budget = 7.0\n", encoding="utf-8")
        before = (data() / "config.toml").read_text(encoding="utf-8")
        self.assertEqual(self.limit(self.identity("ran", ran=True)), 7.0)
        self.assertEqual(self.limit(self.identity("later")), None)
        self.assertEqual((data() / "config.toml").read_text(encoding="utf-8"), before)


class SourceTests(unittest.TestCase):
    """What the sources say."""

    FILE = helpers.ROOT / "packages" / "agent" / "harness_agent" / "world" / "model.py"

    # Whoever may ask a model directly, and why.
    COMPLETE = {
        "packages/agent/harness_agent/world/model.py": 1,          # here
        "src/harness/runtime/decision/thoughts.py": 2,             # outside an agent's world: a run of the harness alone
        "packages/local-models/harness_local_models/serve_vlm.py": 1,  # the server of a model, at the other end
        "src/harness/onboarding.py": 1,                            # a model being set up is tried before anybody has it
    }
    # The connection sends it, for the session of a task and for that of a wake.
    PROMPT = {"packages/external-agents/harness_external_agents/conversation.py": 1,
              "packages/external-agents/harness_external_agents/acp.py": 2}
    DELEGATE = {"src/harness/runtime/task/delegation.py": 1}

    @staticmethod
    def sources():
        for folder in ("src/harness", "packages"):
            for path in sorted((helpers.ROOT / folder).rglob("*.py")):
                name = path.relative_to(helpers.ROOT).as_posix()
                if "/tests/" not in name and "/benches/" not in name and "packages/eval/" not in name:
                    yield name, ast.parse(path.read_text(encoding="utf-8"))

    def test_nothing_else_asks_a_model(self):
        complete, prompt, delegate, posts = {}, {}, {}, {}
        for name, tree in self.sources():
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                called = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
                on = ast.unparse(node.func.value) if isinstance(node.func, ast.Attribute) else ""
                if called == "complete" and not on.endswith("world_model") and on != "thought":
                    complete[name] = complete.get(name, 0) + 1
                if called == "request" and node.args and getattr(node.args[0], "value", None) == "session/prompt" \
                        or called == "prompt" and on.endswith("connection"):
                    prompt[name] = prompt.get(name, 0) + 1
                if called == "external" and any(word.arg is None or word.arg == "budget" for word in node.keywords):
                    delegate[name] = delegate.get(name, 0) + 1
                if called == "transport" and on == "self":
                    posts[name] = posts.get(name, 0) + 1
        self.assertEqual(complete, self.COMPLETE)
        self.assertEqual(prompt, self.PROMPT)
        self.assertEqual(delegate, self.DELEGATE)
        self.assertEqual(posts, {"src/harness/runtime/decision/model.py": 1})

    def test_the_quota_is_not_told_whom_an_execution_is_for(self):
        text = self.FILE.read_text(encoding="utf-8")
        for word in ("whose", "owner", "reserve"):
            self.assertFalse(word in text, word)
        import inspect
        self.assertEqual(list(inspect.signature(Model.begin).parameters), ["self", "chat", "on_stop"])
        self.assertEqual(list(inspect.signature(Model.report).parameters), ["self", "execution", "usage", "finished"])

    def test_it_has_no_timer_no_thread_and_reads_no_time_of_the_system(self):
        for node in ast.walk(ast.parse(self.FILE.read_text(encoding="utf-8"))):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = {alias.name for alias in node.names} | {getattr(node, "module", None)}
                self.assertFalse(names & {"time", "datetime", "sched", "asyncio", "signal", "subprocess", "concurrent.futures"})
            if isinstance(node, ast.Attribute) and getattr(node.value, "id", "") == "threading":
                self.assertEqual(node.attr, "RLock")

    def test_nobody_else_computes_with_it_or_reads_its_file(self):
        for folder in ("src/harness", "packages"):
            for path in (helpers.ROOT / folder).rglob("*.py"):
                if path == self.FILE:
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                for word in ("KEPT_SHARE", "START_SHARE", "UNKNOWN_PRICES", "world\" / \"model.json", "world_model._"):
                    self.assertFalse(word in text, (word, path.name))


if __name__ == "__main__":
    unittest.main()
