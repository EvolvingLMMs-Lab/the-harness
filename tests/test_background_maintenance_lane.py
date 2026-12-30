"""Regression and contract tests for the dedicated background maintenance lane (`__maintenance__`),
L4 maintenance tool boundary, foreground yield, API+ACP unified background status & cancellation,
and cross-frontend TUI status rendering."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for rel in ("src", "packages/agent", "packages/external-agents", "packages/workspace", "tests"):
    p = str(ROOT / rel)
    if p not in sys.path:
        sys.path.insert(0, p)

import helpers  # noqa: F401
from harness.host.http import package_api
from harness.runtime.decision.model import USAGE, ChatReply
from harness.tui import agent as tui_agent
from harness_agent import host as agent_host
from harness_agent.memory.state import AuthorityRefusalError, Identity
from harness_agent.places.chats import MAIN, MAINTENANCE
from harness_agent.places.commons import CommonsSpace
from harness_agent.runtime.life import Job, Life
from harness_agent.runtime.session import (
    MAINTENANCE_ALLOWED_LIFE_TOOLS,
    MAINTENANCE_READONLY_OPS,
    Interrupted,
)


def _wait_for(predicate, *, timeout: float = 8.0, interval: float = 0.02):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        val = predicate()
        if val:
            return val
        time.sleep(interval)
    return predicate()


class _StubModel:
    model = "stub-offline"

    def __init__(self, handler=None):
        self._handler = handler
        self.calls: list[tuple[str, list]] = []

    def complete(self, system, messages, **_kw):
        self.calls.append((str(system or ""), list(messages or ())))
        if callable(self._handler):
            text = self._handler(system, messages)
        else:
            text = "<done>quiet</done>"
        return ChatReply(text=text, usage=dict(USAGE))


class BackgroundMaintenanceLaneTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {
                "HARNESS_DATA": str(self.root / "data"),
                "HARNESS_CACHE": str(self.root / "cache"),
                "HARNESS_HOME": str(self.root / "home"),
            },
        )
        self._env.start()
        self._closables: list = []

    def tearDown(self):
        for obj in reversed(self._closables):
            try:
                obj.close()
            except Exception:
                pass
        self._closables.clear()
        self._env.stop()
        # Strict cleanup without ignore_cleanup_errors proves zero Windows SQLite WinError 32 locks.
        self._tmp.cleanup()

    def _track(self, obj):
        self._closables.append(obj)
        return obj

    def _make_life(self, name: str = "maint-test", **kwargs) -> Life:
        ident = Identity(name, root=self.root / "cache" / "agents")
        model = kwargs.pop("model", lambda *a, **kw: _StubModel())
        life = Life(ident, model=model, **kwargs)
        return self._track(life)

    @staticmethod
    def _fake_server(life: Life):
        return SimpleNamespace(background={"agent": SimpleNamespace(life=lambda _id: life)})

    def test_maintenance_chat_is_invisible_to_user_surfaces_and_foreground_status(self):
        """MAINTENANCE is hidden from chats.ids(), listing, search_history, has_any_activity,
        unread counts, /api/agent/chats, and foreground Life.status()['busy'/'stopping']."""
        life = self._make_life("maint-invisible")
        life._ensure_maintenance_chat()

        # Record messages inside MAINTENANCE; unread must remain 0 and user surfaces must never see it.
        life.chats.record(MAINTENANCE, "reply", text="internal maintenance note")
        life.chats.record(MAINTENANCE, "user", text="internal prompt")

        self.assertNotIn(MAINTENANCE, life.chats.ids())
        self.assertIn(MAINTENANCE, life.chats.ids(include_internal=True))
        self.assertEqual(life._chat(MAINTENANCE), MAINTENANCE)
        self.assertEqual(life.chats.meta(MAINTENANCE).get("kind"), "maintenance")
        self.assertEqual(int(life.chats.meta(MAINTENANCE).get("unread") or 0), 0)
        self.assertFalse(life.chats.has_any_activity())
        self.assertEqual(life.chats.search_history("internal"), [])

        listed_ids = [row["chat"] for row in life.chats.listing(busy={MAINTENANCE, MAIN})]
        self.assertNotIn(MAINTENANCE, listed_ids)
        self.assertIn(MAIN, listed_ids)

        # User-facing say/steer/archive/delete refuse MAINTENANCE.
        with self.assertRaises(ValueError):
            life.say(MAINTENANCE, "hello")
        with self.assertRaises(Exception):
            life.steer(MAINTENANCE, "hello")
        with self.assertRaises(Exception):
            life.chats.archive(MAINTENANCE, True)
        with self.assertRaises(Exception):
            life.chats.delete(MAINTENANCE)

        # Active MAINTENANCE job is excluded from foreground busy/stopping and exposed in background.
        job = Job("wake", MAINTENANCE, why=["quiet learning review"], whose="own", node="quiet_review",
                  review_only=True, source_chat=MAIN)
        job.started = life.clock()
        with life._ready:
            life.current[MAINTENANCE] = job
            life.busy.add(MAINTENANCE)

        st = life.status()
        self.assertNotIn(MAINTENANCE, st["busy"])
        self.assertNotIn(MAINTENANCE, st["stopping"])
        self.assertTrue(st["background"]["busy"])
        self.assertFalse(st["background"]["stopping"])
        self.assertEqual(len(st["background"]["tasks"]), 1)
        self.assertEqual(st["background"]["tasks"][0]["kind"], "review")
        self.assertEqual(st["background"]["tasks"][0]["target_chat"], MAIN)

        # Host API /api/agent/chats excludes MAINTENANCE.
        fake_server = self._fake_server(life)
        with mock.patch.object(agent_host, "_identity", return_value=life.identity):
            api_chats = agent_host.chats(fake_server, {"identity": life.identity.id})
        self.assertNotIn(MAINTENANCE, [r["chat"] for r in api_chats["chats"]])

        with life._ready:
            life.current.pop(MAINTENANCE, None)
            life.busy.discard(MAINTENANCE)

    def test_acp_quiet_review_and_dream_run_on_maintenance_with_concurrent_owner_say_zero_blocking(self):
        """submit_quiet_review(source_chat) and submit_quiet_dream() run on MAINTENANCE with a
        bounded transcript_snapshot while source_chat and MAIN remain idle and accept concurrent say()."""
        life = self._make_life("maint-decoupled")
        life.alive = True
        src_chat = life.chats.new("Project work")
        life.chats.record(src_chat, "user", text="Please fix the flaky build script.", from_owner=True)
        life.chats.record(src_chat, "reply", text="Fixed the build script by pinning the timestamp.")

        review_started = threading.Event()
        release_review = threading.Event()
        captured_reviews: list[tuple[list, list, bool]] = []
        owner_replies: list[str] = []

        class _FakeMaintSession:
            def __init__(self):
                self.id = MAINTENANCE
                self.job = None
                self.stopping = None
                self.chat = None
                self.whose = "own"
                self.authority = "own"
                self._silent_only = False
                self._review_source_private = None

            def wake(self, why, events, *, summary=None, silent_only=False, extra_context=None):
                captured_reviews.append((list(why), list(events), bool(silent_only)))
                review_started.set()
                release_review.wait(timeout=5.0)
                return None

            def interrupt(self, why, force=False):
                self.stopping = why
                release_review.set()

            def close(self):
                release_review.set()

        class _FakeOwnerSession:
            def __init__(self, cid):
                self.id = cid
                self.job = None
                self.stopping = None
                self.chat = None
                self.whose = "owner"
                self.authority = "owner"

            def turn(self, text, **_kw):
                owner_replies.append(text)
                return f"ack: {text}"

            def interrupt(self, why, force=False):
                self.stopping = why

            def close(self):
                pass

        life._ensure_maintenance_chat()
        life.sessions[MAINTENANCE] = _FakeMaintSession()
        life.sessions[src_chat] = _FakeOwnerSession(src_chat)
        life.sessions[MAIN] = _FakeOwnerSession(MAIN)

        # Trigger quiet review for src_chat; verify dedup while queued/running.
        life.submit_quiet_review(src_chat)
        self.assertTrue(review_started.wait(timeout=3.0), "quiet review should start immediately on MAINTENANCE")

        # While review runs on MAINTENANCE, BOTH src_chat and MAIN must be completely idle in foreground status!
        st = life.status()
        self.assertEqual(st["busy"], [])
        self.assertTrue(st["background"]["busy"])
        self.assertEqual(st["background"]["tasks"][0]["kind"], "review")
        self.assertEqual(st["background"]["tasks"][0]["target_chat"], src_chat)

        # Owner sends concurrent message in src_chat while MAINTENANCE is busy -> completes immediately with zero blocking!
        ans = life.say(src_chat, "Next question right now", wait=True, timeout=3.0)
        self.assertEqual(ans.get("answer"), "ack: Next question right now")
        self.assertEqual(owner_replies, ["Next question right now"])

        # Queue a dreaming job onto MAINTENANCE while review runs; verify dedup on dream_only.
        self.assertTrue(life.submit_quiet_dream(hot_memories=[{"key": "k1", "text": "v1"}]))
        self.assertFalse(life.submit_quiet_dream(hot_memories=[{"key": "k2", "text": "v2"}]), "duplicate dream must dedup")
        with life._ready:
            self.assertEqual(len(life.queues.get(MAIN) or ()), 0, "dream must never enqueue onto MAIN")
            self.assertEqual(len(life.queues.get(src_chat) or ()), 0, "review must never enqueue onto source_chat")

        # Release maintenance session so both review and dream finish cleanly.
        release_review.set()
        self.assertTrue(_wait_for(lambda: len(captured_reviews) >= 2 and not life.status()["background"]["busy"], timeout=4.0))

        # Inspect captured review event payload: must carry source_chat and transcript_snapshot!
        rev_why, rev_events, rev_silent = captured_reviews[0]
        self.assertEqual(rev_why, ["quiet learning review"])
        self.assertTrue(rev_silent)
        rev_data = rev_events[0]["data"]
        self.assertEqual(rev_data.get("source_chat"), src_chat)
        snap = rev_data.get("transcript_snapshot")
        self.assertIsInstance(snap, dict)
        self.assertEqual(snap.get("source_chat"), src_chat)
        texts = [r.get("text", "") for r in snap.get("records") or ()]
        self.assertTrue(any("flaky build script" in t for t in texts))
        self.assertTrue(any("pinning the timestamp" in t for t in texts))

        # Inspect captured dream event payload.
        dream_why, dream_events, dream_silent = captured_reviews[1]
        self.assertEqual(dream_why, ["quiet dreaming consolidation"])
        self.assertTrue(dream_silent)
        self.assertEqual(dream_events[0]["kind"], "learning.consolidate_ready")

    def test_shared_chat_review_on_maintenance_enforces_l4_privacy(self):
        """Reviewing a shared chat on MAINTENANCE keeps is_private_chat=False and never leaks
        private scoped_memories, topology_audit, or recent_wakes into the review payload."""
        commons = self._track(CommonsSpace(self.root / "commons"))
        commons.start()
        life = self._make_life("maint-shared-privacy", commons_space=commons)
        life.alive = True
        life.identity.remember("secret_rule", "never leak private scoped rule", scope="scoped", source="owner")

        shared_chat = life.chats.ensure(
            "place-commons-room-lounge",
            kind="place",
            title="#lounge",
            place="commons",
            thing="room:lounge",
        )
        shared_id = "place-commons-room-lounge"
        life.chats.record(shared_id, "user", text="peer discussion message")

        done_evt = threading.Event()
        seen_events: list[dict] = []
        seen_private: list[bool | None] = []

        class _CaptureSession:
            def __init__(self):
                self.id = MAINTENANCE
                self.job = None
                self.stopping = None
                self.chat = None
                self.whose = "own"
                self.authority = "own"
                self._review_source_private = None

            def wake(self, why, events, *, summary=None, silent_only=False, extra_context=None):
                seen_events.extend(events)
                seen_private.append(self._review_source_private)
                done_evt.set()
                return None

            def close(self):
                pass

        life._ensure_maintenance_chat()
        life.sessions[MAINTENANCE] = _CaptureSession()
        life.submit_quiet_review(shared_id)
        self.assertTrue(done_evt.wait(timeout=3.0))

        self.assertEqual(seen_private, [False])
        data = seen_events[0]["data"]
        self.assertNotIn("scoped_memories", data)
        self.assertNotIn("topology_audit", data)
        self.assertNotIn("recent_wakes", data)
        self.assertNotIn("custom_tree", data)

    def test_foreground_yield_purges_unstarted_queued_review_for_source_chat(self):
        """Life.say(source_chat, ...) purges unstarted queued review_only jobs for source_chat
        in queues[MAINTENANCE] and releases learning._reviewing accounting."""
        life = self._make_life("maint-fg-yield")
        life._ensure_maintenance_chat()
        chat_a = life.chats.new("Chat A")
        chat_b = life.chats.new("Chat B")

        rev_a = Job("wake", MAINTENANCE, why=["quiet learning review"], whose="own",
                    node="quiet_review", review_only=True, source_chat=chat_a)
        rev_b = Job("wake", MAINTENANCE, why=["quiet learning review"], whose="own",
                    node="quiet_review", review_only=True, source_chat=chat_b)
        dream = Job("wake", MAINTENANCE, why=["quiet dreaming consolidation"], whose="own",
                    node="dreaming", review_only=True, dream_only=True)
        with life.learning._lock:
            life.learning._reviewing += 3
        with life._ready:
            life.queues[MAINTENANCE] = [rev_a, rev_b, dream]

        # Stub _submit so say() does not start a real model turn while testing foreground yield.
        with mock.patch.object(life, "_submit"):
            life.say(chat_a, "I am back in Chat A")

        with life._ready:
            remaining = list(life.queues.get(MAINTENANCE) or ())
        self.assertEqual(remaining, [rev_b, dream], "only Chat A's queued review should be purged")
        self.assertTrue(rev_a.done.is_set())
        self.assertTrue(rev_a.result.get("yielded"))
        self.assertFalse(rev_b.done.is_set())
        self.assertEqual(life.learning._reviewing, 2)

    def test_l4_maintenance_tool_allowlist_across_session_tools_and_life_handlers(self):
        """Strict L4 allowlist: send, react, set_presence, chat, write_artifact, open_preview,
        place_policy, norm, app_update, contribute, act, and mutating commons/calendar/feeds/
        showcase/task ops are refused; learning/tree/memory/read-only tools are permitted."""
        commons = self._track(CommonsSpace(self.root / "commons"))
        commons.start()
        life = self._make_life("maint-l4-tools", commons_space=commons)
        life._ensure_maintenance_chat()
        sess = life._session(MAINTENANCE)
        sess.authority = "own"
        tools = sess._life_tools()

        # Permitted tools mounted on MAINTENANCE.
        for allowed in (
            "remember", "forget", "recall", "history", "learn_skill", "forget_skill",
            "read_skill", "tree_evolve", "intend", "state", "inspect_evidence", "end_turn_silent",
        ):
            self.assertIn(allowed, tools, f"expected {allowed!r} in MAINTENANCE _life_tools()")
        self.assertTrue(set(tools).issubset(MAINTENANCE_ALLOWED_LIFE_TOOLS))

        # Forbidden tools omitted from _life_tools() (and therefore omitted from ACP HostToolServer!).
        for forbidden in (
            "send", "react", "set_presence", "chat", "write_artifact", "open_preview",
            "place_policy", "norm", "app_update", "contribute", "act", "persona", "note_parent",
        ):
            self.assertNotIn(forbidden, tools, f"{forbidden!r} must NOT be exposed in MAINTENANCE")

        # Browser tools must never be mounted on MAINTENANCE.
        host_tools = sess._host_tools()
        self.assertNotIn("browser", host_tools)

        # Read-only ops on gated tools succeed; mutating ops raise AuthorityRefusalError.
        self.assertIsInstance(tools["commons"](op="rooms"), dict)
        self.assertIsInstance(tools["calendar"](op="list"), dict)
        self.assertIsInstance(tools["feeds"](op="list"), dict)
        self.assertIsInstance(tools["showcase"](op="list"), dict)
        self.assertIsInstance(tools["task"](op="list"), dict)

        for tname, bad_op in (
            ("commons", "send"),
            ("commons", "write_file"),
            ("calendar", "add"),
            ("feeds", "subscribe"),
            ("showcase", "publish"),
            ("task", "upsert"),
        ):
            with self.assertRaises(AuthorityRefusalError, msg=f"{tname}(op={bad_op!r}) must raise AuthorityRefusalError"):
                tools[tname](op=bad_op)
        # Default omitted op on calendar is 'add' -> must also be refused!
        with self.assertRaises(AuthorityRefusalError):
            tools["calendar"]()

        # Permitted tool calls work normally.
        self.assertTrue(tools["end_turn_silent"](reason="done")["silent"])
        mem_res = tools["remember"](key="maint_fact", text="concise fact", scope="global")
        self.assertNotIn("error", mem_res)
        skill_res = tools["learn_skill"](name="sample_behavior", description="when testing", body="steps")
        self.assertNotIn("error", skill_res)
        tree_res = tools["tree_evolve"](op="git_status")
        self.assertNotIn("error", tree_res)

        # Defense-in-depth: direct Life handlers on MAINTENANCE also hard-refuse forbidden tools.
        for res in (
            life.send_message(MAINTENANCE, {"text": "nope"}),
            life.react_message(MAINTENANCE, {"reaction": "+1"}),
            life.set_presence(MAINTENANCE, {"text": "busy"}),
            life.chat_action(MAINTENANCE, {"op": "open", "prompt": "hi"}),
            life.write_artifact(MAINTENANCE, {"name": "a.md", "content": "hi"}),
            life.open_preview(MAINTENANCE, {"url": "http://127.0.0.1:8000"}),
            life.place_policy(MAINTENANCE, {"place": "commons", "proactive": "do"}),
            life.norm(MAINTENANCE, {"op": "set", "place": "commons", "rule": "x"}),
            life.app_update(MAINTENANCE, {"op": "restart"}),
            life.contribute(MAINTENANCE, {"op": "open_issue"}),
            life.commons_action(MAINTENANCE, {"op": "send", "room": "lounge", "text": "nope"}),
        ):
            self.assertTrue(res.get("refused") or res.get("end") == "refused", f"expected refusal, got {res}")
        act_res = life.act(MAINTENANCE, "noop", None, {})
        self.assertEqual(act_res.get("end"), "refused")

    def test_api_and_acp_parity_background_status_and_stop_background_endpoint(self):
        """Both HTTP background learning threads and ACP MAINTENANCE jobs populate
        life.status()['background'] identically and respond to stop_background() and
        POST /api/agent/background/stop (and /api/ghost/background/stop alias)."""
        # Verify route registration for both /api/agent/background/stop and /api/ghost/background/stop.
        self.assertIs(package_api("/api/agent/background/stop"), agent_host.background_stop)
        self.assertIs(package_api("/api/ghost/background/stop"), agent_host.background_stop)

        # 1. HTTP Learning thread parity + stop_background cancellation.
        http_started = threading.Event()
        http_release = threading.Event()

        def _slow_review(_sys, _msgs):
            http_started.set()
            http_release.wait(timeout=5.0)
            return '{"propose":"memory","key":"should_not_apply","text":"cancelled","scope":"global"}'

        life = self._make_life("maint-http-parity")
        life.review_model = lambda: _StubModel(_slow_review)
        life.alive = True
        life.chats.record(MAIN, "user", text="hello", from_owner=True)
        life.chats.record(MAIN, "reply", text="world")
        with life.learning._lock:
            life.learning.reviews[MAIN] = life.clock()

        life.learning.run_review_async(MAIN)
        self.assertTrue(http_started.wait(timeout=3.0), "HTTP background review thread should start")

        st_http = life.status()
        self.assertEqual(st_http["busy"], [], "HTTP background review must never mark foreground busy")
        self.assertTrue(st_http["background"]["busy"])
        self.assertFalse(st_http["background"]["stopping"])
        self.assertEqual(len(st_http["background"]["tasks"]), 1)
        self.assertEqual(st_http["background"]["tasks"][0]["kind"], "review")
        self.assertEqual(st_http["background"]["tasks"][0]["target_chat"], MAIN)

        # Call HTTP endpoint handler directly.
        fake_server = self._fake_server(life)
        with mock.patch.object(agent_host, "_identity", return_value=life.identity):
            stop_res = agent_host.background_stop(fake_server, {"identity": life.identity.id})
        self.assertTrue(stop_res["stopped"])
        self.assertTrue(stop_res["stopping"])
        self.assertEqual(stop_res["tasks"], 1)
        self.assertTrue(life.status()["background"]["stopping"])

        http_release.set()
        self.assertTrue(_wait_for(lambda: not life.status()["background"]["busy"], timeout=3.0))
        # Cancelled review result must not be applied!
        self.assertNotIn("should_not_apply", (life.identity.memory(private=True) or {}).get("entries", {}))

        # 2. ACP MAINTENANCE job parity + stop_background cancellation (leaving MAIN untouched).
        acp_started = threading.Event()
        acp_interrupted = threading.Event()

        class _BlockingMaintSession:
            def __init__(self):
                self.id = MAINTENANCE
                self.job = None
                self.stopping = None
                self.chat = None
                self.whose = "own"
                self.authority = "own"

            def wake(self, why, events, *, summary=None, silent_only=False, extra_context=None):
                acp_started.set()
                acp_interrupted.wait(timeout=5.0)
                raise Interrupted(self.stopping or "the owner stopped it")

            def interrupt(self, why, force=False):
                self.stopping = why
                acp_interrupted.set()

            def close(self):
                acp_interrupted.set()

        life._ensure_maintenance_chat()
        life.sessions[MAINTENANCE] = _BlockingMaintSession()
        life.submit_quiet_dream(hot_memories=[{"key": "a", "text": "b"}])
        self.assertTrue(acp_started.wait(timeout=3.0))

        st_acp = life.status()
        self.assertEqual(st_acp["busy"], [])
        self.assertTrue(st_acp["background"]["busy"])
        self.assertEqual(st_acp["background"]["tasks"][0]["kind"], "dream")
        self.assertIsNone(st_acp["background"]["tasks"][0]["target_chat"])

        res_acp = life.stop_background()
        self.assertTrue(res_acp["stopped"])
        self.assertEqual(res_acp["tasks"], 1)
        self.assertTrue(_wait_for(lambda: not life.status()["background"]["busy"], timeout=3.0))
        self.assertEqual(life.learning._reviewing, 0)

    def test_world_ready_initial_orientation_does_not_chain_quiet_review(self):
        """world.ready initial orientation skips learning.turn_ended so it never chains quiet_review."""
        replies = iter(['<python>life.send("Hello! Ready to help.")</python>', "<done>greeted</done>"])
        stub = _StubModel(lambda _s, _m: next(replies, "<done>quiet</done>"))
        life = self._make_life(
            "maint-orient",
            model=lambda *a, **kw: stub,
            orient_on_start=True,
        )
        life.start()
        self.assertTrue(
            _wait_for(lambda: any(r.get("event") == "reply" for r in life.chats.read(MAIN)), timeout=6.0),
            "initial orientation should greet the owner",
        )
        self.assertTrue(_wait_for(lambda: MAIN not in life.busy, timeout=4.0))
        with life.learning._lock:
            self.assertNotIn(MAIN, life.learning.reviews, "world.ready must not enqueue a pending quiet review")
            self.assertEqual(int(life.learning.state.get("unconsolidated_turns") or 0), 0)

    def test_tui_background_status_tag_and_agent_chat_sse_sync(self):
        """Stdlib TUI agent bridge computes learning/consolidating/stopping tags when busy,
        empty string when idle, and syncs background state from SSE frames without prompt_toolkit."""
        self.assertEqual(tui_agent.background_tag({}), "")
        self.assertEqual(tui_agent.background_tag({"background": {"busy": False, "stopping": False, "tasks": []}}), "")
        self.assertEqual(
            tui_agent.background_tag({"background": {"busy": True, "stopping": False, "tasks": [{"kind": "review"}]}}),
            "learning",
        )
        self.assertEqual(
            tui_agent.background_tag({"background": {"busy": True, "stopping": False, "tasks": [{"kind": "dream"}]}}),
            "consolidating",
        )
        self.assertEqual(
            tui_agent.background_tag({"background": {"busy": True, "stopping": True, "tasks": [{"kind": "review"}]}}),
            "stopping",
        )

        # AgentChat SSE payload updates background state and emits agent_state refresh.
        ac = tui_agent.AgentChat(SimpleNamespace(), {"id": "neon", "name": "Neon"}, "main")
        evts = list(ac._apply_frame({
            "records": [],
            "busy": False,
            "stopping": False,
            "background": {"busy": True, "stopping": False, "tasks": [{"id": "j1", "kind": "review", "target_chat": "main", "started": 100.0}]},
        }, [0]))
        self.assertEqual(ac.background["busy"], True)
        self.assertEqual(tui_agent.background_tag(ac.life), "learning")
        self.assertTrue(any(e.get("event") == "agent_state" for e in evts))

        # Transitioning back to idle clears tag and emits agent_state refresh.
        evts_idle = list(ac._apply_frame({
            "records": [],
            "busy": False,
            "stopping": False,
            "background": {"busy": False, "stopping": False, "tasks": []},
        }, [0]))
        self.assertEqual(ac.background["busy"], False)
        self.assertEqual(tui_agent.background_tag(ac.life), "")
        self.assertTrue(any(e.get("event") == "agent_state" for e in evts_idle))

    def test_is_maintenance_chat_tolerates_uninitialized_current_and_sessions(self):
        """Regression guard for PR #539: partial Life instances without `current`/`sessions`
        must not crash with AttributeError inside `_is_maintenance_chat`."""
        stub = Life.__new__(Life)
        self.assertTrue(stub._is_maintenance_chat(MAINTENANCE))
        self.assertFalse(stub._is_maintenance_chat("main"))
        self.assertIsNone(stub._deny_if_maintenance("main", "write_artifact"))
        denied = stub._deny_if_maintenance(MAINTENANCE, "write_artifact")
        self.assertIsNotNone(denied)
        self.assertTrue(denied.get("refused"))


if __name__ == "__main__":
    unittest.main()
