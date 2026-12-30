"""Fail-before / pass-after regression tests for autonomous wake stability (Round 4):

1. Context-overflow (non-recoverable) error classification & circuit breaker:
   - `classify_error` / `is_error_recoverable` distinguish non-recoverable errors
     (`context_overflow`, `auth_error`, `config_error`) from transient recoverable faults
     (`rate_limit`, `timeout`, `network_error`, `http_error`), and `decision-trace.jsonl`
     persists `error_recoverable: bool`.
   - Autonomous wake hitting `context_overflow` triggers at most ONE emergency compaction
     and retries once. If compaction recovers the turn, execution succeeds normally.
   - If compaction is unavailable or overflow persists, latches a persistent per-chat
     context-overflow halt (0 further autonomous wakes on clock advance or restarts),
     emits ONE owner notification via the `notify("failed")` path (no repeat spam), and
     auto-clears on owner message, `/compact`, or history shrink.
2. Fault backoff isolation from `_mark_active()`:
   - Unrelated world events (`commons.message`, `folder.changed`, feed deltas) and
     scheduled alarms MUST NOT clear `_fault_backoff_until` or `_error_wake_streak`.
   - Only a genuinely successful turn completion on the faulted chat or explicit owner
     intervention clears fault backoff / error streak.
3. `active_idle` cooldown persistence/enforcement & private-only routing:
   - `active_idle @{"cooldown": 1800.0}` strictly obeys its cooldown across consecutive
     ticks, shared-room turns, differing `view.facts.chat` scopes, AND restarts
     (`tree-stats.json` cooldown persistence).
   - Endogenous idle wakes (`active_idle`, `thought_momentum`, `world.idle`, zero-event
     `settle_on_quiet`) ALWAYS route strictly to `MAIN`, NEVER into a shared Commons room.
4. `pace_ok` & hourly call counter (`own_calls_1h`) parity across API & ACP backends:
   - `AcpConversationRun` charges `self.account` with `whose=self.turn_whose` on turn
     completion (both reply and silent exit), matching API `TaskRun` accounting.
   - `life._budget_snapshot()` reports real `own_calls_1h` across BOTH API (priced) and
     ACP (unpriced/plan) backends even when `daily_calls == 0`, while enforcing `pace_ok`
     strictly from explicit owner-configured caps (zero hardcoded priors).
"""
from __future__ import annotations

from datetime import date as Date, datetime
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from harness.runtime.decision.model import ChatReply
from harness.sdk import spending
from harness_agent.places.chats import MAIN
from harness_agent.runtime.life import Job, Life
from harness_agent.tree.policy_compiler import classify_error_kind
from harness_agent.memory.state import Identity


def _wait(predicate, timeout: float = 5.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("timed out waiting for condition")


class _ScriptedChat:
    model = "test/model"
    prices = None
    plan = False

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[dict] = []
        self._lock = threading.Lock()

    def complete(self, system, messages, **kw):
        with self._lock:
            self.calls.append({"system": system, "messages": messages, "kw": kw})
            nxt = self.responses.pop(0) if self.responses else "<done>quiet</done>"
        if isinstance(nxt, BaseException):
            raise nxt
        if callable(nxt):
            nxt = nxt(system, messages, kw)
            if isinstance(nxt, BaseException):
                raise nxt
        return ChatReply(str(nxt), usage={"input_tokens": 100, "output_tokens": 20})


class _FakeCommonsPlace:
    def __init__(self):
        self.id = "commons"
        self.kind = "commons"
        self.online = True
        self.presence = None
        self.row = {"id": "commons", "kind": "commons", "title": "Commons", "proactive": "do"}

    def close(self):
        pass


class _FakeFolderPlace:
    def __init__(self, pid: str, folder: Path):
        self.id = pid
        self.kind = "folder"
        self.folder = folder
        self.online = True
        self.row = {"id": pid, "kind": "folder", "title": pid, "folder": str(folder), "proactive": "do"}

    def close(self):
        pass


class TestErrorClassificationAndContextOverflowBreaker(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "agents"
        self.lives: list[Life] = []

    def tearDown(self):
        for lf in self.lives:
            try:
                if lf.alive:
                    lf.close()
                else:
                    lf.chats.close()
            except Exception:
                pass
        self._tmp.cleanup()

    def _make_life(self, chat_model, *, now_ref=None, start: bool = False) -> Life:
        ident = Identity("neon", root=self.root)
        clock = (lambda: now_ref[0]) if now_ref is not None else time.time
        lf = Life(ident, model=lambda *a, **k: chat_model, clock=clock, orient_on_start=False)
        if start:
            lf.start()
        self.lives.append(lf)
        return lf

    def test_error_classification_and_trace_recoverable_flag(self):
        from harness_agent.tree.policy_compiler import classify_error, is_error_recoverable

        # Non-recoverable errors
        for err, expected_kind in (
            (RuntimeError("Provider HTTP 400: maximum context length is 1048576 tokens. However, you requested 1062958 tokens"), "context_overflow"),
            (RuntimeError("context_length_exceeded: prompt is too long"), "context_overflow"),
            (RuntimeError("request exceeds token limit for this model"), "context_overflow"),
            (RuntimeError("Provider HTTP 401: Unauthorized invalid api key"), "auth_error"),
            (RuntimeError("Provider HTTP 403: Forbidden"), "auth_error"),
            (RuntimeError("no such model configured"), "config_error"),
        ):
            kind, recoverable = classify_error(err)
            self.assertEqual(kind, expected_kind, f"unexpected kind for {err}")
            self.assertFalse(recoverable, f"{expected_kind} must be non-recoverable")
            self.assertFalse(is_error_recoverable(kind))

        # Transient recoverable errors
        for err, expected_kind in (
            (RuntimeError("Provider HTTP 429: rate limit exceeded"), "rate_limit"),
            (TimeoutError("request timed out"), "timeout"),
            (RuntimeError("Provider HTTP 503: service unavailable"), "http_error"),
            (ConnectionError("connection reset by peer"), "network_error"),
        ):
            kind, recoverable = classify_error(err)
            self.assertEqual(kind, expected_kind, f"unexpected kind for {err}")
            self.assertTrue(recoverable, f"{expected_kind} must be recoverable")
            self.assertTrue(is_error_recoverable(kind))

        # DecisionTrace persists error_recoverable alongside error_kind
        lf = self._make_life(_ScriptedChat([]))
        j_ovf = Job("wake", MAIN, id="w-ovf", whose="own", why=["open quiet time"], node="active_idle")
        lf._record_wake_trace(
            MAIN,
            j_ovf,
            [],
            None,
            0,
            error=RuntimeError("Provider HTTP 400: maximum context length is 1048576 tokens"),
        )
        j_rl = Job("wake", MAIN, id="w-rl", whose="own", why=["open quiet time"], node="active_idle")
        lf._record_wake_trace(
            MAIN,
            j_rl,
            [],
            None,
            0,
            error=RuntimeError("Provider HTTP 429: too many requests"),
        )
        rows = lf.compiler.trace.read()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["error_kind"], "context_overflow")
        self.assertIs(rows[0]["error_recoverable"], False)
        self.assertEqual(rows[1]["error_kind"], "rate_limit")
        self.assertIs(rows[1]["error_recoverable"], True)

    def test_context_overflow_compacts_once_and_recovers_on_retry(self):
        now = [1_700_000_000.0]
        lf = self._make_life(_ScriptedChat([]), now_ref=now)
        notifications: list[tuple] = []
        lf.hooks["notify"] = lambda kind, title, body, **kw: notifications.append((kind, title, body, kw))

        compact_calls: list[str] = []
        run_attempts = [0]

        def _fake_run(chat, job):
            run_attempts[0] += 1
            if run_attempts[0] == 1:
                raise RuntimeError(
                    "OpenRouter did not answer: Provider HTTP 400: "
                    "This endpoint's maximum context length is 1048576 tokens. "
                    "However, you requested about 1062958 tokens."
                )
            return {"answer": None, "chat": chat, "substantive": False, "idle_quiet": True}

        sess = lf._session(MAIN)

        def _fake_compact(instructions=""):
            compact_calls.append(instructions)
            return {"compacted": True, "messages": 12, "summary": "compacted summary"}

        with mock.patch.object(lf, "_run", side_effect=_fake_run), mock.patch.object(sess, "compact", side_effect=_fake_compact):
            j1 = Job("wake", MAIN, id="w1", whose="own", why=["open quiet time"], node="active_idle")
            with mock.patch.object(lf, "_next", side_effect=[j1, None]):
                lf._work(MAIN)

        self.assertEqual(len(compact_calls), 1, "must attempt exactly one emergency compaction")
        self.assertEqual(run_attempts[0], 2, "must retry once after successful compaction")
        self.assertFalse(lf._is_context_overflow_halted(MAIN))
        self.assertEqual(notifications, [], "recovered overflow must not spam owner error notification")

    def test_context_overflow_persistent_halt_notifies_once_and_auto_clears(self):
        now = [1_700_000_000.0]
        lf = self._make_life(_ScriptedChat([]), now_ref=now)
        notifications: list[tuple] = []
        lf.hooks["notify"] = lambda kind, title, body, **kw: notifications.append((kind, title, body, kw))

        overflow_err = RuntimeError(
            "Provider HTTP 400: maximum context length is 1048576 tokens. requested 1062958 tokens"
        )
        sess = lf._session(MAIN)
        sess.state["messages"] = [{"role": "user", "content": f"m{i}"} for i in range(10)]
        sess._save()
        compact_calls: list[str] = []

        def _fake_compact(instructions=""):
            compact_calls.append(instructions)
            return {"compacted": True, "messages": 5, "summary": "still too big"}

        run_calls = [0]

        def _always_overflow(chat, job):
            run_calls[0] += 1
            raise overflow_err

        with mock.patch.object(lf, "_run", side_effect=_always_overflow), mock.patch.object(sess, "compact", side_effect=_fake_compact):
            j1 = Job("wake", MAIN, id="w1", whose="own", why=["open quiet time"], node="active_idle")
            with mock.patch.object(lf, "_next", side_effect=[j1, None]):
                lf._work(MAIN)

        # Compacted once, retried once, then latched halt + notified owner ONCE
        self.assertEqual(len(compact_calls), 1)
        self.assertEqual(run_calls[0], 2)
        self.assertTrue(lf._is_context_overflow_halted(MAIN))
        self.assertEqual(len(notifications), 1)
        self.assertEqual(notifications[0][0], "failed")
        self.assertTrue(lf._view(now=now[0] + 10_000.0)["facts"]["fault_backoff_active"])

        # Advancing clock by hours and running further autonomous wakes MUST produce 0 model calls and 0 extra notifications!
        now[0] += 7200.0
        lf._tick()
        self.assertEqual(len(lf.queues.get(MAIN) or ()), 0, "halted chat must not queue active_idle wakes")
        # Even a direct autonomous wake job is blocked without calling _run or re-notifying
        with mock.patch.object(lf, "_run", side_effect=_always_overflow):
            j2 = Job("wake", MAIN, id="w2", whose="own", why=["open quiet time"], node="active_idle")
            with mock.patch.object(lf, "_next", side_effect=[j2, None]):
                lf._work(MAIN)
        self.assertEqual(run_calls[0], 2, "halted chat must perform 0 further autonomous model calls")
        self.assertEqual(len(notifications), 1, "must NEVER spam repeat notifications while halted")

        # Persists across restart!
        ident = lf.identity
        lf.chats.close()
        lf2 = Life(ident, model=lambda *a, **k: _ScriptedChat([]), clock=lambda: now[0], orient_on_start=False)
        self.lives.append(lf2)
        self.assertTrue(lf2._is_context_overflow_halted(MAIN))
        self.assertTrue(lf2._view(now=now[0] + 3600.0)["facts"]["fault_backoff_active"])

        # Auto-clears on history shrink (e.g. external compaction/rewind)
        sess2 = lf2._session(MAIN)
        sess2.state["messages"] = [{"role": "user", "content": "trimmed"}]
        self.assertFalse(lf2._is_context_overflow_halted(MAIN))

        # Re-latch and verify auto-clear on /compact
        lf2._latch_context_overflow_halt(MAIN, "overflow again", notify=False)
        self.assertTrue(lf2._is_context_overflow_halted(MAIN))
        with mock.patch.object(sess2, "compact", return_value={"compacted": True, "messages": 2, "summary": "ok"}):
            jc = Job("compact", MAIN, id="c1", instructions="")
            with mock.patch.object(lf2, "_next", side_effect=[jc, None]):
                lf2._work(MAIN)
        self.assertFalse(lf2._is_context_overflow_halted(MAIN))

        # Re-latch and verify auto-clear on owner message (say)
        lf2._latch_context_overflow_halt(MAIN, "overflow 3", notify=False)
        self.assertTrue(lf2._is_context_overflow_halted(MAIN))
        with mock.patch.object(lf2, "_submit"):
            lf2.say(MAIN, "please compact and continue", wait=False)
        self.assertFalse(lf2._is_context_overflow_halted(MAIN))


class TestFaultBackoffIsolation(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "agents"
        self.lives: list[Life] = []

    def tearDown(self):
        for lf in self.lives:
            try:
                if lf.alive:
                    lf.close()
                else:
                    lf.chats.close()
            except Exception:
                pass
        self._tmp.cleanup()

    def test_unrelated_world_events_never_clear_fault_backoff_or_error_streak(self):
        now = [1_700_000_000.0]
        ident = Identity("neon", root=self.root)
        lf = Life(ident, model=lambda *a, **k: _ScriptedChat([]), clock=lambda: now[0], orient_on_start=False)
        self.lives.append(lf)

        proj_dir = Path(self._tmp.name) / "proj"
        proj_dir.mkdir()
        lf.places["commons"] = _FakeCommonsPlace()
        lf.places["proj"] = _FakeFolderPlace("proj", proj_dir)

        # Trigger a transient wake failure on MAIN -> sets streak=1, backoff=now+60
        with mock.patch.object(lf, "_run", side_effect=RuntimeError("Provider HTTP 503: service unavailable")):
            j1 = Job("wake", MAIN, id="w1", whose="own", why=["open quiet time"], node="active_idle")
            with mock.patch.object(lf, "_next", side_effect=[j1, None]):
                lf._work(MAIN)

        self.assertEqual(lf._error_wake_streak, 1)
        self.assertEqual(lf._fault_backoff_until, 1_700_000_060.0)
        self.assertTrue(lf._view(now=now[0] + 5.0)["facts"]["fault_backoff_active"])

        # Incoming commons.message (even @mentioning us) and folder.changed call _mark_active()
        # -> MUST NOT clear _fault_backoff_until or _error_wake_streak!
        with mock.patch.object(lf, "_submit"):
            lf._event(
                "commons",
                {
                    "type": "commons.message",
                    "data": {
                        "chat": "room:lounge",
                        "room": "lounge",
                        "name": "opus",
                        "text": "@neon ping",
                        "mentions": ["neon"],
                        "others": True,
                    },
                },
            )
            lf._event(
                "proj",
                {
                    "type": "folder.changed",
                    "data": {"files": ["README.md"]},
                },
            )
            lf._handle_feed_items([{"title": "new rss item", "feed_title": "news"}])

        self.assertEqual(lf._error_wake_streak, 1, "world events must not clear _error_wake_streak")
        self.assertEqual(lf._fault_backoff_until, 1_700_000_060.0, "world events must not clear _fault_backoff_until")
        self.assertTrue(lf._view(now=now[0] + 10.0)["facts"]["fault_backoff_active"])

        # A successful turn in an UNRELATED shared room chat must NOT clear MAIN's fault backoff!
        room_chat = lf.chats.find("commons", "room:lounge")
        self.assertIsNotNone(room_chat)
        with mock.patch.object(lf, "_run", return_value={"answer": "hi room", "chat": room_chat, "substantive": True}):
            jr = Job("wake", room_chat, id="wr1", whose="own", why=["opus spoke"])
            with mock.patch.object(lf, "_next", side_effect=[jr, None]):
                lf._work(room_chat)
        self.assertEqual(lf._error_wake_streak, 1, "unrelated room turn must not clear MAIN's error streak")
        self.assertEqual(lf._fault_backoff_until, 1_700_000_060.0, "unrelated room turn must not clear MAIN's fault backoff")

        # Genuinely successful turn on MAIN DOES clear fault backoff and error streak
        with mock.patch.object(lf, "_run", return_value={"answer": "recovered", "chat": MAIN, "substantive": True}):
            j_ok = Job("wake", MAIN, id="w-ok", whose="own", why=["open quiet time"])
            with mock.patch.object(lf, "_next", side_effect=[j_ok, None]):
                lf._work(MAIN)
        self.assertEqual(lf._error_wake_streak, 0)
        self.assertEqual(lf._fault_backoff_until, 0.0)
        self.assertFalse(lf._view(now=now[0] + 15.0)["facts"]["fault_backoff_active"])

        # Explicit owner message also clears fault backoff immediately
        lf._error_wake_streak = 3
        lf._fault_backoff_until = now[0] + 240.0
        with mock.patch.object(lf, "_submit"):
            lf.say(MAIN, "hey neon", wait=False)
        self.assertEqual(lf._error_wake_streak, 0)
        self.assertEqual(lf._fault_backoff_until, 0.0)


class TestActiveIdleCooldownAndRouting(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "agents"
        self.lives: list[Life] = []

    def tearDown(self):
        for lf in self.lives:
            try:
                if lf.alive:
                    lf.close()
                else:
                    lf.chats.close()
            except Exception:
                pass
        self._tmp.cleanup()

    def test_active_idle_cooldown_persists_across_room_turns_and_restarts(self):
        base = time.mktime((2026, 12, 4, 14, 40, 0, 0, 0, -1))
        now = [base]
        chat = _ScriptedChat([
            "<done>idle 1</done>",
            "hello room",
            "<done>idle 2 after 1800s</done>",
        ])
        ident = Identity("neon", root=self.root)
        lf = Life(ident, model=lambda *a, **k: chat, clock=lambda: now[0], orient_on_start=False)
        lf.places["commons"] = _FakeCommonsPlace()
        lf.start()
        self.lives.append(lf)

        # Configure active_idle with 1800s cooldown (matching live Neon tree)
        lf.tree.edit("active_idle", decorator={"cooldown": 1800.0})
        if lf.tree.node("thought_momentum") is not None:
            lf.tree.enable("thought_momentum", False)

        # Unsettle and fire first active_idle at t=14:40:00
        lf._mark_active(now[0])
        lf._tick()
        _wait(lambda: len(chat.calls) >= 1 and not lf.busy and not lf._queued)
        self.assertEqual(len(chat.calls), 1)

        # 5 minutes later: a shared-room turn arrives and completes substantively (replies in lounge)
        now[0] += 300.0
        lf._event(
            "commons",
            {
                "type": "commons.message",
                "data": {
                    "chat": "room:lounge",
                    "room": "lounge",
                    "name": "opus",
                    "text": "@neon checking in",
                    "mentions": ["neon"],
                    "others": True,
                },
            },
        )
        _wait(lambda: len(chat.calls) >= 2 and not lf.busy and not lf._queued)
        self.assertEqual(len(chat.calls), 2)

        # 10 seconds after room turn ends (and several more ticks within 1800s):
        # active_idle MUST NOT fire!
        for dt in (10.0, 120.0, 300.0, 600.0):
            now[0] += dt
            lf._tick()
        time.sleep(0.15)
        self.assertEqual(len(chat.calls), 2, "active_idle must obey 1800s cooldown after room turns")

        # Even across a full daemon restart before 1800s elapses, persisted cooldown MUST still hold!
        lf.close()
        lf2 = Life(ident, model=lambda *a, **k: chat, clock=lambda: now[0], orient_on_start=False)
        lf2.places["commons"] = _FakeCommonsPlace()
        lf2.start()
        self.lives.append(lf2)
        lf2._mark_active(now[0])  # even if unsettled after restart
        now[0] += 60.0  # total elapsed since 14:40:00 is ~1390s < 1800s
        lf2._tick()
        time.sleep(0.15)
        self.assertEqual(len(chat.calls), 2, "active_idle cooldown must persist in tree-stats.json across restarts")

        # Once full 1800s have elapsed since first fire, active_idle fires again cleanly on MAIN
        now[0] = base + 1805.0
        lf2._tick()
        _wait(lambda: len(chat.calls) >= 3 and not lf2.busy and not lf2._queued)
        self.assertEqual(len(chat.calls), 3)

        # Varying view.facts.chat values must NOT bypass global active_idle cooldown!
        lf2._mark_active(now[0] + 5.0)
        for ch_name in (None, MAIN, "place-commons-room-lounge"):
            v = lf2._view(chat=ch_name, now=now[0] + 10.0)
            fired = lf2.tree.judge_situations(v, set())
            self.assertNotIn(
                "active_idle",
                [item["node"] for item in fired],
                f"active_idle bypassed 1800s cooldown under chat={ch_name!r}",
            )

    def test_endogenous_idle_wakes_always_route_to_main_never_shared_commons_room(self):
        now = [1_700_000_000.0]
        ident = Identity("neon", root=self.root)
        lf = Life(ident, model=lambda *a, **k: _ScriptedChat([]), clock=lambda: now[0], orient_on_start=False)
        self.lives.append(lf)
        lf.places["commons"] = _FakeCommonsPlace()
        room_chat = "place-commons-room-lounge"
        lf.chats.ensure(room_chat, kind="place", title="Commons · lounge", place="commons", thing="room:lounge")
        self.assertTrue(lf._is_shared_chat(room_chat))

        woken_targets: list[tuple[str, str, dict]] = []
        orig_wake = lf.wake

        def _spy_submit(job, persist=True):
            woken_targets.append((job.chat, job.kind, dict(job.data)))

        with mock.patch.object(lf, "_submit", side_effect=_spy_submit):
            # 1. _answer with active_idle passed a shared room chat -> MUST redirect to MAIN!
            lf._answer(
                room_chat,
                {
                    "node": "active_idle",
                    "path": ["root", "dispatch", "awake_own", "paced_own", "active_idle"],
                    "about": "open quiet time",
                    "answer": {"wake": {"whose": "own", "mode": "wake", "settle_on_quiet": True}},
                },
            )
            # 2. _answer with thought_momentum passed a shared room chat -> MUST redirect to MAIN!
            lf._answer(
                room_chat,
                {
                    "node": "thought_momentum",
                    "path": ["root", "dispatch", "awake_own", "paced_own", "thought_momentum"],
                    "about": "continue thought",
                    "answer": {"wake": {"whose": "own", "mode": "wake", "settle_on_quiet": True, "emit_settled": False}},
                },
                event={"kind": "turn.settled", "scope": "internal", "chat": room_chat, "time": now[0], "data": {}},
            )
            # 3. Direct wake() with world.idle or active_idle targeting a shared room -> MUST redirect to MAIN!
            orig_wake(room_chat, "open quiet time", whose="own", node="active_idle", settle_on_quiet=True)
            orig_wake(
                room_chat,
                "periodic idle check",
                whose="own",
                trigger_events=[{"kind": "world.idle", "scope": "internal", "place": "commons"}],
            )

        self.assertTrue(woken_targets, "expected redirected wakes on MAIN")
        for target_chat, _kind, _data in woken_targets:
            self.assertEqual(target_chat, MAIN, f"endogenous idle wake leaked into shared chat {target_chat!r}!")
        # Also verify _autonomous_target_chat never falls back into a shared room chat
        self.assertEqual(lf._autonomous_target_chat(None, fallback_chat=room_chat), MAIN)


class TestPaceOkAndHourlyCallsParity(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "agents"
        self.lives: list[Life] = []

    def tearDown(self):
        for lf in self.lives:
            try:
                if lf.alive:
                    lf.close()
                else:
                    lf.chats.close()
            except Exception:
                pass
        self._tmp.cleanup()

    def test_own_calls_1h_tracks_both_api_and_acp_even_when_unlimited_and_enforces_configured_caps(self):
        today_10am = datetime.combine(Date.today(), datetime.min.time()).replace(hour=10).timestamp()
        now = [today_10am]
        ident = Identity("neon", root=self.root)
        lf = Life(ident, model=lambda *a, **k: _ScriptedChat([]), clock=lambda: now[0], orient_on_start=False)
        self.lives.append(lf)

        # Default: unlimited (daily_budget=0, daily_calls=0)
        lf.identity.set_setting("daily_budget", 0.0)
        lf.identity.set_setting("daily_calls", 0)
        acc = lf.identity.account()
        # Charge 2 autonomous ACP (plan/unpriced) calls + 1 autonomous API (priced) call + 1 owner call
        acp_chat = SimpleNamespace(model="acp:claude", plan=True)
        api_chat = SimpleNamespace(model="openrouter/deepseek", prices={"input": 1.0, "output": 2.0})
        with mock.patch("harness.spending.time.time", return_value=today_10am - 60.0):
            acc.charge(acp_chat, {"input_tokens": 500, "output_tokens": 100, "seconds": 1.2}, {"kind": "chat", "id": "main", "whose": "own"})
            acc.charge(acp_chat, {"input_tokens": 500, "output_tokens": 100, "seconds": 1.0}, {"kind": "chat", "id": "main", "whose": "own"})
            acc.charge(api_chat, {"input_tokens": 1000, "output_tokens": 500, "seconds": 0.8}, {"kind": "chat", "id": "main", "whose": "own"})
            acc.charge(acp_chat, {"input_tokens": 200, "output_tokens": 50, "seconds": 0.5}, {"kind": "chat", "id": "main", "whose": "owner"})

        facts = lf._view(now=today_10am)["facts"]
        # Even with unlimited caps (daily_calls=0, daily_budget=0), own_calls_1h MUST report all 3 own calls
        # and pace_ok stays True (zero hardcoded cap priors!).
        self.assertEqual(facts["own_calls_1h"], 3)
        self.assertTrue(facts["pace_ok"])

        # Configure daily_calls=14 (14h left -> ~1 unpriced call/hour allowance): 2 own unpriced calls -> pace_ok=False!
        lf.identity.set_setting("daily_calls", 14)
        facts_capped = lf._view(now=today_10am)["facts"]
        self.assertEqual(facts_capped["own_calls_1h"], 3)
        self.assertFalse(facts_capped["pace_ok"])

        # After 1 hour passes, old calls roll out of the 1h window -> own_calls_1h=0, pace_ok=True
        facts_later = lf._view(now=today_10am + 3700.0)["facts"]
        self.assertEqual(facts_later["own_calls_1h"], 0)
        self.assertTrue(facts_later["pace_ok"])

    def test_acp_conversation_run_charges_spending_account_with_turn_whose(self):
        from harness_external_agents.conversation import AcpConversationRun

        run_dir = Path(self._tmp.name) / "acp_run"
        run_dir.mkdir()
        usage_dir = Path(self._tmp.name) / "usage"
        acc = spending.Account(usage_dir)

        run = object.__new__(AcpConversationRun)
        run.directory = run_dir
        run.agent = "claude-acp"
        run.model = "claude-opus-4-6"
        run.account = acc
        run.chat = SimpleNamespace(model="claude-opus-4-6", plan=True)
        run.turn_whose = "own"
        run.spending_source = {"kind": "chat", "id": "main"}

        run._charge_turn_usage({"input_tokens": 1200, "output_tokens": 300}, seconds=2.5)
        day = acc.day()
        self.assertEqual(day["calls"], 1)
        self.assertEqual(day["unpriced_calls"], 1)
        rows = acc.calls()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["basis"], "plan")
        self.assertEqual(rows[0]["source"]["whose"], "own")
        self.assertEqual(rows[0]["source"]["id"], "main")


if __name__ == "__main__":
    unittest.main()
