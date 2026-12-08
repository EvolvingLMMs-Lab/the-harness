"""Fail-before / pass-after tests for #1d Universal Departure Suspension
(Departure-Scoped Suspension, zero global lock, zero place-name hardcoding, strict L4 privacy).

Covers all 7 acceptance criteria from Commons `notes/single_place_presence.md` v2.2 §5:
1. Parameterized departure suspension & catch-up (`#agent -> main`, `#design -> place-repo-a`,
   and `place-repo-a -> place-repo-b`): no wake, no `_commons_seen_seq` advance, no early
   `self.experience` leak while departed; zero lost messages & full catch-up on return.
2. Strict ordering on return: return Job enters `_run()` strictly AFTER `B` finishes
   `busy.discard(B)` and `_over(B)` (plus `personal_space=idle` accurate and background
   workers/isolated worktree sub-windows reported separately as `background_workers=N`
   without private path/title leakage).
3. Idempotent `self.experience` catch-up: each message arriving during departure appears
   exact count == 1 in `self.experience` after return (both via `room.handoff` and quiet return).
4. Room presence `"外出中"` visibility & L4 zero-leak: visible on room member presence line
   on departure with zero private path/title/destination leaked, isolated to the departed
   room only, and cleared/restored immediately on return.
5. Unrelated places continue concurrently (no global lock).
6. Explicit stay/background (`stay=True`, `background=True`, `worker=True`, isolated worktree)
   does NOT suspend origin `A`; shared-room `intend` schema remains <= 1450 bytes.
7. Strict step-by-step `A -> B -> C` unwind (with pending `B` work keeping `A` suspended vs
   completely idle `B` cascading to unsettle `A`), immediate `intend(place=..., in_minutes=0)`
   registration without `_tick()` gap, approval-wait zero-bypass (unwinds cleanly on approval
   decision or `stop()`), error/halt unconditional unwind, and `wait_for_chat` negative
   non-hang tests (never started, target errored, waiting job stopped, host closing).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "tests"),
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.runtime.decision.model import USAGE, ChatReply
from harness_agent.places.chats import MAIN
from harness_agent.places.commons import CommonsSpace
from harness_agent.runtime.life import Job, Life
from harness_agent.runtime.session import _LIFE_TOOL_METADATA, _SHARED_ROOM_INTEND_METADATA
from harness_agent.memory.state import Identity


class _StubChat:
    model = "stub-offline"

    def __init__(self, handler=None):
        self._handler = handler
        self.calls: list[tuple[str, list]] = []

    def complete(self, system, messages, **_kw):
        self.calls.append((str(system or ""), list(messages or ())))
        if callable(self._handler):
            res = self._handler(system, messages)
            if isinstance(res, ChatReply):
                return res
            return ChatReply(text=str(res), usage=dict(USAGE))
        return ChatReply(text="<done>ok</done>", usage=dict(USAGE))


class _FakePlace:
    def __init__(self, place_id: str, title: str, folder: str, kind: str = "folder"):
        self.id = place_id
        self.kind = kind
        self.online = True
        self.row = {
            "id": place_id,
            "kind": kind,
            "title": title,
            "folder": folder,
            "proactive": "do",
        }

    def close(self) -> None:
        return None


def _wait_until(predicate, timeout: float = 4.0, step: float = 0.02) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(step)
    return bool(predicate())


class TestUniversalDepartureSuspension(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {"HARNESS_DATA": str(self.root / "data"), "HARNESS_HOME": str(self.root / "home")},
        )
        self._env.start()
        self._closers: list = []
        self._now = 1_765_500_000.0

    def tearDown(self) -> None:
        for obj in reversed(self._closers):
            try:
                obj.close()
            except Exception:
                pass
        self._closers.clear()
        self._env.stop()
        self._tmp.cleanup()

    def _clock(self) -> float:
        return self._now

    def _track(self, obj):
        self._closers.append(obj)
        return obj

    def _make_life(
        self,
        name: str,
        commons: CommonsSpace | None = None,
        stub: _StubChat | None = None,
    ) -> Life:
        chat_model = stub or _StubChat()
        ident = Identity(name)
        life = self._track(
            Life(
                ident,
                model=lambda *a, **k: chat_model,
                orient_on_start=False,
                commons_space=commons,
                clock=self._clock,
            )
        )
        if commons is not None:
            life.attach_commons(commons, connect_place=False)
        return life

    def _ensure_room_chat(self, life: Life, commons: CommonsSpace, slug: str, title: str = "Room") -> str:
        commons.ensure_room(slug, title)
        room_chat, _ = life._chat_of(
            "commons",
            {"type": "commons.message", "data": {"room": slug, "chat": f"room:{slug}", "others": True}},
        )
        return room_chat

    def _register_place_chat(self, life: Life, place_id: str, title: str, folder_name: str | None = None) -> str:
        folder = self.root / (folder_name or place_id)
        folder.mkdir(parents=True, exist_ok=True)
        life.places[place_id] = _FakePlace(place_id, title, str(folder))
        chat_id = f"place-{place_id}"
        life.chats.ensure(chat_id, kind="place", title=title, place=place_id)
        return chat_id

    def _post_and_deliver_room_msg(
        self,
        life: Life,
        commons: CommonsSpace,
        slug: str,
        *,
        sender_id: str,
        sender_name: str,
        text: str,
        from_owner: bool = False,
    ) -> dict:
        msg = commons.post_message(
            slug,
            text,
            sender_id=sender_id,
            sender_name=sender_name,
            from_owner=from_owner,
        )
        entry = {
            "type": "commons.message",
            "data": {
                "room": slug,
                "chat": f"room:{slug}",
                "others": True,
                "id": msg["id"],
                "seq": msg["seq"],
                "sender": sender_id,
                "name": sender_name,
                "owner": bool(from_owner),
                "from_owner": bool(from_owner),
                "text": text,
                "mentions": list(msg.get("mentions") or ()),
                "time": msg["time"],
            },
        }
        life._event("commons", entry)
        return msg

    # ------------------------------------------------------------------
    # Point 1 & 3: Parameterized departure suspension, no early leak,
    #              full catch-up on return, & idempotent experience (== 1)
    # ------------------------------------------------------------------

    def test_01_parameterized_departure_suspends_origin_and_catches_up_idempotently(self):
        cases = [
            ("agent", "main", None),
            ("design", "place-repo-a", "repo-a"),
        ]
        for room_slug, target_label, place_id in cases:
            with self.subTest(origin=f"#{room_slug}", target=target_label):
                commons = self._track(CommonsSpace(self.root / f"commons-p1-{room_slug}"))
                life = self._make_life(f"neon-p1-{room_slug}", commons)
                room_chat = self._ensure_room_chat(life, commons, room_slug, room_slug.title())
                if place_id is not None:
                    target_chat = self._register_place_chat(life, place_id, "Repo A", folder_name=f"dir-{place_id}")
                else:
                    target_chat = MAIN

                # Pre-departure message establishes baseline `_commons_seen_seq[room_chat]`
                m0 = commons.post_message(room_slug, "baseline message before leaving", sender_id="opus", sender_name="Opus")
                life._commons_seen_seq[room_chat] = int(m0["seq"])
                pre_seen = int(life._commons_seen_seq[room_chat])

                # Depart origin -> target (via real intend() for room->main, shared helper for generic room->place)
                b_entered = threading.Event()
                b_release = threading.Event()
                woken_chats: list[str] = []
                delivered_events_on_return: list[list[dict]] = []

                orig_run = life._run

                def fake_run(chat, job):
                    woken_chats.append(chat)
                    if chat == target_chat:
                        b_entered.set()
                        b_release.wait(timeout=4.0)
                        return {"answer": "done in target", "chat": chat}
                    if chat == room_chat:
                        # Run real _run up to session.wake by mocking session.wake
                        sess = life._session(chat)
                        with mock.patch.object(
                            sess,
                            "wake",
                            side_effect=lambda why, recent, summary="", extra_context=None: (
                                delivered_events_on_return.append(list(recent)),
                                None,
                            )[1],
                        ):
                            return orig_run(chat, job)
                    return {"answer": "ok", "chat": chat}

                life.start()
                with mock.patch.object(life, "_run", side_effect=fake_run):
                    if target_chat == MAIN:
                        receipt = life.intend(room_chat, {"op": "add", "what": "investigate issue in workspace"})
                        self.assertEqual(receipt.get("wake_status"), "woken")
                    else:
                        self.assertTrue(life._register_departure(room_chat, target_chat, reason="step_over"))
                        life.wake(target_chat, "step over to repo-a", whose="own", wait_for_chat=room_chat)

                    self.assertTrue(b_entered.wait(timeout=3.0), "target_chat did not start")
                    self.assertIn(room_chat, life._departures)

                    # While departed in target_chat, send multiple messages (including direct @mention!) to room_chat
                    m1 = self._post_and_deliver_room_msg(
                        life,
                        commons,
                        room_slug,
                        sender_id="opus",
                        sender_name="Opus",
                        text=f"@{life.identity.id} urgent ping while away #1",
                    )
                    m2 = self._post_and_deliver_room_msg(
                        life,
                        commons,
                        room_slug,
                        sender_id="owner",
                        sender_name="Owner",
                        text=f"@{life.identity.name} follow-up question while away #2",
                        from_owner=True,
                    )
                    time.sleep(0.15)

                    # (a) Bidirectional assertion DURING departure:
                    # - room_chat NOT woken
                    self.assertNotIn(room_chat, woken_chats)
                    # - _commons_seen_seq[room_chat] NOT advanced
                    self.assertEqual(life._commons_seen_seq.get(room_chat), pre_seen)
                    # - self.experience does NOT prematurely contain m1 or m2
                    exp_during = [r.get("source_id") for r in life.experience.entries()]
                    self.assertNotIn(m1["id"], exp_during)
                    self.assertNotIn(m2["id"], exp_during)

                    # Finish target_chat -> room_chat must unsettle & catch up via route_waiting
                    b_release.set()
                    self.assertTrue(
                        _wait_until(lambda: room_chat in woken_chats, timeout=4.0),
                        "origin room_chat did not wake to catch up deferred events on return",
                    )
                    self.assertTrue(
                        _wait_until(lambda: room_chat not in life.busy and room_chat not in life._departures, timeout=4.0),
                    )

                # (b) Bidirectional assertion ON RETURN:
                # - Zero lost messages, seen_seq caught up to m2
                self.assertEqual(life._commons_seen_seq.get(room_chat), int(m2["seq"]))
                self.assertTrue(delivered_events_on_return)
                caught_ids = {
                    str((e.get("data") or {}).get("id") or "")
                    for e in delivered_events_on_return[0]
                    if isinstance(e, dict)
                }
                self.assertIn(m1["id"], caught_ids)
                self.assertIn(m2["id"], caught_ids)

                # Point 3: Idempotent self.experience catch-up (exact count == 1 per message)
                exp_entries = life.experience.entries()
                self.assertEqual(sum(1 for r in exp_entries if r.get("source_id") == m1["id"]), 1)
                self.assertEqual(sum(1 for r in exp_entries if r.get("source_id") == m2["id"]), 1)
                # Re-running _record_experience_event on m1/m2 remains exact count == 1
                life._record_experience_event(
                    room_chat,
                    "commons",
                    "commons.message",
                    {"room": room_slug, "id": m1["id"], "sender": "opus", "text": m1["text"]},
                )
                self.assertEqual(sum(1 for r in life.experience.entries() if r.get("source_id") == m1["id"]), 1)

    def test_01b_private_place_to_private_place_departure_without_main_or_agent(self):
        """Pure non-#agent / non-main private place pair: place-repo-a -> place-repo-b."""
        life = self._make_life("neon-p1b")
        place_a = self._register_place_chat(life, "repo-a", "Repo A")
        place_b = self._register_place_chat(life, "repo-b", "Repo B")

        b_entered = threading.Event()
        b_release = threading.Event()
        woken: list[str] = []

        def fake_run(chat, job):
            woken.append(chat)
            if chat == place_b:
                b_entered.set()
                b_release.wait(timeout=4.0)
            return {"answer": "ok", "chat": chat}

        life.start()
        with mock.patch.object(life, "_run", side_effect=fake_run):
            res = life.intend(place_a, {"what": "step over to repo-b", "place": "repo-b", "in_minutes": 0})
            self.assertIn("intended", res)
            # Registered immediately without waiting for _tick()!
            self.assertIn(place_a, life._departures)
            self.assertEqual(life._departures[place_a]["target_chat"], place_b)
            self.assertTrue(b_entered.wait(timeout=3.0))

            # World event on place_a while departed must NOT wake place_a
            life._event("repo-a", {"type": "folder.changed", "data": {"files": ["a.py"]}})
            time.sleep(0.15)
            self.assertNotIn(place_a, woken)
            self.assertTrue(life._departures[place_a]["has_deferred_events"])

            # Finish place_b -> place_a settles and catches up its deferred event
            b_release.set()
            self.assertTrue(_wait_until(lambda: place_a not in life._departures, timeout=4.0))
            self.assertTrue(_wait_until(lambda: place_a in woken, timeout=4.0))

    # ------------------------------------------------------------------
    # Point 2: Strict ordering on return + personal_space=idle + background_workers=N
    # ------------------------------------------------------------------

    def test_02_strict_return_ordering_and_background_workers_pulse(self):
        commons = self._track(CommonsSpace(self.root / "commons-p2-order"))
        life = self._make_life("neon-p2-order", commons)
        room_chat = self._ensure_room_chat(life, commons, "agent", "Agent UX")

        timeline: list[tuple[str, float]] = []
        pulse_on_return: list[str] = []
        b_started = threading.Event()
        b_allow_finish = threading.Event()
        a_done = threading.Event()

        orig_over = life._over

        def tracked_over(chat, job, *args, **kwargs):
            res = orig_over(chat, job, *args, **kwargs)
            if chat == MAIN:
                timeline.append(("B_busy_discarded_and_over_done", time.monotonic()))
            return res

        def fake_run(chat, job):
            if chat == MAIN:
                b_started.set()
                # Return to room via commons(op="send") WHILE B is still mid-turn!
                ret = life.commons_action(MAIN, {"op": "send", "room": "agent", "text": "Finished PR check"})
                self.assertTrue(ret.get("routed_to_room_seat"))
                # Sleep slightly to give A every opportunity to race if wait_for_chat were broken
                b_allow_finish.wait(timeout=3.0)
                time.sleep(0.08)
                return {"answer": "done in main", "chat": chat}
            if chat == room_chat:
                timeline.append(("A_run_entered", time.monotonic()))
                pulse_on_return.append(life._self_live_status_pulse(room="agent"))
                a_done.set()
                return {"answer": "posted in room", "chat": chat}
            return {"answer": "ok", "chat": chat}

        life.start()
        with mock.patch.object(life, "_over", side_effect=tracked_over), mock.patch.object(
            life, "_run", side_effect=fake_run
        ):
            rec = life.intend(room_chat, {"op": "add", "what": "verify PR check"})
            self.assertEqual(rec.get("wake_status"), "woken")
            self.assertTrue(b_started.wait(timeout=3.0))
            b_allow_finish.set()
            self.assertTrue(a_done.wait(timeout=4.0), "return job on room_chat did not run")

        labels = [name for name, _ in timeline]
        self.assertIn("B_busy_discarded_and_over_done", labels)
        self.assertIn("A_run_entered", labels)
        idx_b = labels.index("B_busy_discarded_and_over_done")
        idx_a = labels.index("A_run_entered")
        self.assertLess(idx_b, idx_a, f"A entered _run before B finished _over: {timeline}")
        self.assertLessEqual(timeline[idx_b][1], timeline[idx_a][1])

        # On return, personal_space=idle is accurate
        self.assertTrue(pulse_on_return)
        self.assertIn("personal_space=idle", pulse_on_return[0])
        self.assertNotIn("personal_space=busy", pulse_on_return[0])

        # Background worker & isolated worktree sub-window are counted as background_workers=N,
        # NOT personal_space=busy, with zero private title/path leakage.
        worker_chat = life.chats.new("SECRET_WORKER_PAYROLL_AUDIT", created_by="agent")
        life.chats.update(worker_chat, worker=True, worker_id="w_bg_1")
        wt_chat = life.chats.new("SECRET_WORKTREE_DEPLOY", created_by="agent")
        life.chats.update(wt_chat, isolation="worktree", copy={"folder": "C:/secret/private-repo-wt"})
        life.busy.add(worker_chat)
        life.busy.add(wt_chat)
        try:
            pulse_bg = life._self_live_status_pulse(room="agent")
        finally:
            life.busy.discard(worker_chat)
            life.busy.discard(wt_chat)
        self.assertIn("personal_space=idle", pulse_bg)
        self.assertIn("background_workers=2", pulse_bg)
        self.assertNotIn("personal_space=busy", pulse_bg)
        self.assertNotIn("SECRET_WORKER_PAYROLL_AUDIT", pulse_bg)
        self.assertNotIn("SECRET_WORKTREE_DEPLOY", pulse_bg)
        self.assertNotIn("private-repo-wt", pulse_bg)

    # ------------------------------------------------------------------
    # Point 4: Room presence "外出中" visibility & L4 zero-leak
    # ------------------------------------------------------------------

    def test_04_room_away_presence_and_l4_zero_leak(self):
        commons = self._track(CommonsSpace(self.root / "commons-p4-presence"))
        life = self._make_life("neon-p4-presence", commons)
        agent_chat = self._ensure_room_chat(life, commons, "agent", "Agent UX")
        blog_chat = self._ensure_room_chat(life, commons, "blog", "Blog")
        _ = blog_chat
        secret_place = self._register_place_chat(
            life,
            "secret-payroll",
            "TOP_SECRET_PAYROLL_FOLDER",
            folder_name="secret-payroll-2026",
        )

        # Set an existing global presence before departure
        commons.set_presence(life.identity.id, life.identity.name, "reviewing PRs")

        asp_events: list[tuple[str, dict]] = []
        orig_emit = commons._emit_asp

        def spy_emit(event_type, data, *, source=None):
            asp_events.append((event_type, dict(data)))
            return orig_emit(event_type, data, source=source)

        with mock.patch.object(commons, "_emit_asp", side_effect=spy_emit):
            self.assertTrue(life._register_departure(agent_chat, secret_place, reason="handoff"))

            # Departed room (#agent) member presence line shows coarse "外出中"
            agent_members = commons.read_room("agent")["members"]
            me_agent = next(m for m in agent_members if m["id"] == life.identity.id)
            self.assertEqual(me_agent["presence"], "外出中")

            # L4 zero-leak across member payload & ASP events
            serialized = json.dumps({"members": agent_members, "asp": asp_events}, ensure_ascii=False)
            self.assertNotIn("secret-payroll", serialized)
            self.assertNotIn("TOP_SECRET_PAYROLL_FOLDER", serialized)
            self.assertNotIn("secret-payroll-2026", serialized)
            self.assertNotIn(secret_place, serialized)

            # Unrelated room (#blog) is NOT falsely marked "外出中"
            blog_members = commons.read_room("blog")["members"]
            me_blog = next(m for m in blog_members if m["id"] == life.identity.id)
            self.assertEqual(me_blog["presence"], "reviewing PRs")

            # Settle departure -> "外出中" immediately cleared and prior presence restored
            life._settle_departures_for(secret_place)
            agent_members_after = commons.read_room("agent")["members"]
            me_after = next(m for m in agent_members_after if m["id"] == life.identity.id)
            self.assertEqual(me_after["presence"], "reviewing PRs")

    # ------------------------------------------------------------------
    # Point 5: Unrelated places continue concurrently (no global lock)
    # ------------------------------------------------------------------

    def test_05_unrelated_places_run_concurrently_without_global_lock(self):
        commons = self._track(CommonsSpace(self.root / "commons-p5-concurrent"))
        life = self._make_life("neon-p5-concurrent", commons)
        agent_chat = self._ensure_room_chat(life, commons, "agent", "Agent UX")
        blog_chat = self._ensure_room_chat(life, commons, "blog", "Blog")
        other_place = self._register_place_chat(life, "forward-attention", "Forward Attention")

        main_entered = threading.Event()
        main_release = threading.Event()
        blog_ran = threading.Event()
        other_ran = threading.Event()

        def fake_run(chat, job):
            if chat == MAIN:
                main_entered.set()
                main_release.wait(timeout=4.0)
            elif chat == blog_chat:
                blog_ran.set()
            elif chat == other_place:
                other_ran.set()
            return {"answer": "ok", "chat": chat}

        life.start()
        with mock.patch.object(life, "_run", side_effect=fake_run):
            rec = life.intend(agent_chat, {"op": "add", "what": "work in main"})
            self.assertEqual(rec.get("wake_status"), "woken")
            self.assertTrue(main_entered.wait(timeout=3.0))
            self.assertIn(agent_chat, life._departures)

            # While #agent is departed and MAIN is actively running:
            # 1) Unrelated room #blog responds concurrently
            self._post_and_deliver_room_msg(
                life,
                commons,
                "blog",
                sender_id="opus",
                sender_name="Opus",
                text=f"@{life.identity.id} can you check the blog draft?",
            )
            # 2) Unrelated project place responds concurrently
            life._event("forward-attention", {"type": "folder.changed", "data": {"files": ["train.py"]}})

            self.assertTrue(blog_ran.wait(timeout=3.0), "#blog was blocked while #agent was departed")
            self.assertTrue(other_ran.wait(timeout=3.0), "unrelated place was blocked while #agent was departed")
            main_release.set()
            self.assertTrue(_wait_until(lambda: agent_chat not in life._departures, timeout=4.0))

    # ------------------------------------------------------------------
    # Point 6: Explicit stay/background & worker/worktree do NOT suspend A
    # ------------------------------------------------------------------

    def test_06_explicit_stay_background_and_worker_do_not_suspend_origin(self):
        # Schema check: _SHARED_ROOM_INTEND_METADATA exposes stay/background and stays <= 1450 B
        desc, schema = _SHARED_ROOM_INTEND_METADATA
        props = schema.get("properties") or {}
        self.assertIn("stay", props)
        self.assertIn("background", props)
        raw_bytes = len(json.dumps({"description": desc, "inputSchema": schema}, ensure_ascii=False).encode("utf-8"))
        self.assertLessEqual(raw_bytes, 1450)
        priv_props = _LIFE_TOOL_METADATA["intend"][1]["properties"]
        self.assertIn("stay", priv_props)
        self.assertIn("background", priv_props)

        commons = self._track(CommonsSpace(self.root / "commons-p6-stay"))
        life = self._make_life("neon-p6-stay", commons)
        agent_chat = self._ensure_room_chat(life, commons, "agent", "Agent UX")
        place_b = self._register_place_chat(life, "repo-b", "Repo B")

        # (a) Shared room intend with stay=True does NOT depart agent_chat
        with mock.patch.object(life, "_answer", return_value=True):
            r_stay = life.intend(agent_chat, {"op": "add", "what": "bg check 1", "stay": True})
        self.assertEqual(r_stay.get("wake_status"), "woken")
        self.assertNotIn(agent_chat, life._departures)
        me_row = next(m for m in commons.read_room("agent")["members"] if m["id"] == life.identity.id)
        self.assertNotEqual(me_row["presence"], "外出中")

        # Reset cooldown and test background=True
        life._last_room_to_personal_wake_at = None
        with mock.patch.object(life, "_answer", return_value=True):
            r_bg = life.intend(agent_chat, {"op": "add", "what": "bg check 2", "background": True})
        self.assertEqual(r_bg.get("wake_status"), "woken")
        self.assertNotIn(agent_chat, life._departures)

        # (b) Private intend(place=..., in_minutes=0, stay=True / background=True) does NOT depart MAIN
        with mock.patch.object(life, "_answer", return_value=True):
            life.intend(MAIN, {"what": "bg repo-b", "place": "repo-b", "in_minutes": 0, "stay": True})
            self.assertNotIn(MAIN, life._departures)
            life.intend(MAIN, {"what": "bg repo-b 2", "place": "repo-b", "in_minutes": 0, "background": True})
            self.assertNotIn(MAIN, life._departures)

        # (c) Worker / isolated worktree spawn via chat_action does NOT depart MAIN
        with mock.patch.object(life, "_submit"):
            w_res = life.chat_action(
                MAIN,
                {"op": "open", "relation": "worker", "worker": True, "title": "bg-worker", "prompt": "inspect"},
            )
        self.assertTrue(w_res.get("ok"), w_res)
        self.assertNotIn(MAIN, life._departures)
        self.assertFalse(life._register_departure(MAIN, w_res["chat"], reason="step_over"))
        _ = place_b

    # ------------------------------------------------------------------
    # Point 7a: Strict step-by-step A -> B -> C unwind
    # ------------------------------------------------------------------

    def test_07a_step_by_step_chain_unwind_with_pending_b_vs_idle_b(self):
        # Subcase 1: B has pending work when C finishes -> B runs FIRST while A stays suspended;
        # A and B NEVER run simultaneously; A wakes ONLY after B finishes!
        commons = self._track(CommonsSpace(self.root / "commons-p7a-1"))
        life = self._make_life("neon-p7a-1", commons)
        chat_a = self._ensure_room_chat(life, commons, "agent", "Agent UX")
        chat_b = MAIN
        chat_c = self._register_place_chat(life, "repo-c", "Repo C")

        b_first_done = threading.Event()
        c_entered = threading.Event()
        c_release = threading.Event()
        b_second_entered = threading.Event()
        b_second_release = threading.Event()
        a_return_entered = threading.Event()
        active_set: set[str] = set()
        overlap_detected = False
        b_runs = 0

        def fake_run(chat, job):
            nonlocal overlap_detected, b_runs
            active_set.add(chat)
            try:
                if chat_a in active_set and chat_b in active_set:
                    overlap_detected = True
                if chat == chat_b:
                    b_runs += 1
                    if b_runs == 1:
                        # B departs downstream to C immediately via intend(place=..., in_minutes=0)
                        life.intend(chat_b, {"what": "run check in repo-c", "place": "repo-c", "in_minutes": 0})
                        b_first_done.set()
                        return {"answer": "heading to C", "chat": chat}
                    else:
                        b_second_entered.set()
                        b_second_release.wait(timeout=4.0)
                        return {"answer": "B follow-up done", "chat": chat}
                if chat == chat_c:
                    c_entered.set()
                    c_release.wait(timeout=4.0)
                    return {"answer": "C done", "chat": chat}
                if chat == chat_a:
                    a_return_entered.set()
                    return {"answer": "A back", "chat": chat}
                return {"answer": "ok", "chat": chat}
            finally:
                active_set.discard(chat)

        life.start()
        with mock.patch.object(life, "_run", side_effect=fake_run):
            rec = life.intend(chat_a, {"op": "add", "what": "start A->B->C"})
            self.assertEqual(rec.get("wake_status"), "woken")
            self.assertTrue(b_first_done.wait(timeout=3.0))
            self.assertTrue(c_entered.wait(timeout=3.0))

            # Verify direct hop chain preserved (A -> B and B -> C; A NOT rewritten to C!)
            self.assertEqual(life._departures[chat_a]["target_chat"], chat_b)
            self.assertEqual(life._departures[chat_b]["target_chat"], chat_c)

            # Queue a deferred event on A AND a pending return wake on B while C is running
            self._post_and_deliver_room_msg(
                life, commons, "agent", sender_id="opus", sender_name="Opus", text=f"@{life.identity.id} ping A"
            )
            life.wake(chat_b, "C reported back to B", whose="own", wait_for_chat=chat_c)

            # Release C -> C settles ONLY B; B runs its 2nd turn while A MUST stay suspended!
            c_release.set()
            self.assertTrue(b_second_entered.wait(timeout=4.0), "B did not wake after C finished")
            time.sleep(0.12)
            self.assertIn(chat_a, life._departures, "A unsettled prematurely while B was still running!")
            self.assertFalse(a_return_entered.is_set(), "A woke while B was still running!")

            # Now release B -> B settles A -> A wakes and catches up!
            b_second_release.set()
            self.assertTrue(a_return_entered.wait(timeout=4.0), "A did not wake after B finished")
            self.assertTrue(_wait_until(lambda: chat_a not in life._departures, timeout=4.0))
            self.assertFalse(overlap_detected, "A and B ran simultaneously!")

        # Subcase 2: B is completely idle when C finishes -> cascades to unsettle A immediately
        commons2 = self._track(CommonsSpace(self.root / "commons-p7a-2"))
        life2 = self._make_life("neon-p7a-2", commons2)
        chat_a2 = self._ensure_room_chat(life2, commons2, "agent", "Agent UX")
        chat_c2 = self._register_place_chat(life2, "repo-c2", "Repo C2")
        c2_entered = threading.Event()
        c2_release = threading.Event()

        def fake_run_2(chat, job):
            if chat == MAIN:
                life2.intend(MAIN, {"what": "go to C2", "place": "repo-c2", "in_minutes": 0})
            elif chat == chat_c2:
                c2_entered.set()
                c2_release.wait(timeout=4.0)
            return {"answer": "ok", "chat": chat}

        life2.start()
        with mock.patch.object(life2, "_run", side_effect=fake_run_2):
            life2.intend(chat_a2, {"op": "add", "what": "cascade test"})
            self.assertTrue(c2_entered.wait(timeout=3.0))
            self.assertIn(chat_a2, life2._departures)
            self.assertIn(MAIN, life2._departures)
            c2_release.set()
            # Both MAIN and chat_a2 must cascade-unsettle so A never dangles!
            self.assertTrue(
                _wait_until(
                    lambda: MAIN not in life2._departures and chat_a2 not in life2._departures,
                    timeout=4.0,
                ),
                f"A dangled after idle B cascade: {life2._departures}",
            )
            me2 = next(m for m in commons2.read_room("agent")["members"] if m["id"] == life2.identity.id)
            self.assertNotEqual(me2["presence"], "外出中")

    # ------------------------------------------------------------------
    # Point 7b: Approval wait zero-bypass + error/stop unwind
    # ------------------------------------------------------------------

    def test_07b_approval_wait_zero_bypass_and_error_unwind(self):
        commons = self._track(CommonsSpace(self.root / "commons-p7b-approval"))
        life = self._make_life("neon-p7b-approval", commons)
        chat_a = self._ensure_room_chat(life, commons, "agent", "Agent UX")

        approval_waiting = threading.Event()
        a_woken = threading.Event()
        apr_id_holder: list[str] = []

        def fake_run(chat, job):
            if chat == MAIN:
                def _capture_ask():
                    return life.approvals.ask(
                        MAIN,
                        "run destructive command",
                        verb="shell",
                        target="repo",
                        detail="rm -rf tmp",
                    )

                # Create pending approval and wait via real Approvals.ask()
                def _peek_id():
                    _wait_until(lambda: bool(life.approvals.pending()), timeout=2.0)
                    pend = life.approvals.pending()
                    if pend:
                        apr_id_holder.append(pend[0]["id"])
                    approval_waiting.set()

                threading.Thread(target=_peek_id, daemon=True).start()
                _capture_ask()
                return {"answer": "approval resolved", "chat": chat}
            if chat == chat_a:
                a_woken.set()
                return {"answer": "back in A", "chat": chat}
            return {"answer": "ok", "chat": chat}

        life.start()
        with mock.patch.object(life, "_run", side_effect=fake_run):
            life.intend(chat_a, {"op": "add", "what": "do gated action"})
            self.assertTrue(approval_waiting.wait(timeout=3.0))
            self.assertTrue(apr_id_holder)

            # Owner speaks in A with @mention while B is waiting for approval -> ZERO special bypass!
            self._post_and_deliver_room_msg(
                life,
                commons,
                "agent",
                sender_id="owner",
                sender_name="Owner",
                text=f"@{life.identity.id} come back right now",
                from_owner=True,
            )
            time.sleep(0.15)
            self.assertIn(chat_a, life._departures)
            self.assertFalse(a_woken.is_set(), "Approval wait should have zero bypass waking A early")

            # Resolve approval via independent approval API -> B finishes & settles A in finally
            life.approvals.answer(apr_id_holder[0], True)
            self.assertTrue(a_woken.wait(timeout=4.0), "A did not wake after approval resolved and B finished")
            self.assertTrue(_wait_until(lambda: chat_a not in life._departures, timeout=4.0))

        # Error unwind: if B raises an exception, A MUST still be unsettled and "外出中" cleared
        life._last_room_to_personal_wake_at = None
        err_done = threading.Event()

        def failing_run(chat, job):
            if chat == MAIN:
                try:
                    raise RuntimeError("boom in target")
                finally:
                    err_done.set()
            return {"answer": "ok", "chat": chat}

        with mock.patch.object(life, "_run", side_effect=failing_run):
            life.intend(chat_a, {"op": "add", "what": "trigger error"})
            self.assertTrue(err_done.wait(timeout=3.0))
            self.assertTrue(_wait_until(lambda: chat_a not in life._departures, timeout=4.0))
            me_after = next(m for m in commons.read_room("agent")["members"] if m["id"] == life.identity.id)
            self.assertNotEqual(me_after["presence"], "外出中")

        # Context-overflow early exit in _work() unconditionally unwinds A and clears "外出中"
        life._last_room_to_personal_wake_at = None
        self.assertTrue(life._register_departure(chat_a, MAIN, reason="handoff"))
        life._latch_context_overflow_halt(MAIN, "context overflow simulated", notify=False)
        halted_job = Job("wake", MAIN, why=["halted test"], whose="own")
        life._submit(halted_job)
        self.assertTrue(halted_job.done.wait(timeout=3.0))
        self.assertTrue(_wait_until(lambda: chat_a not in life._departures, timeout=3.0))
        me_after_halt = next(m for m in commons.read_room("agent")["members"] if m["id"] == life.identity.id)
        self.assertNotEqual(me_after_halt["presence"], "外出中")

    def test_02b_outbound_order_and_handoff_return_experience_idempotency(self):
        """Outbound A -> B waits for A to finish busy.discard(A) + _over(A), and returning via
        room.handoff catches up deferred messages with exact count == 1 in self.experience."""
        commons = self._track(CommonsSpace(self.root / "commons-p2b-outbound"))
        life = self._make_life("neon-p2b-outbound", commons)
        room_chat = self._ensure_room_chat(life, commons, "agent", "Agent UX")

        timeline: list[tuple[str, float]] = []
        a_done_turn = threading.Event()
        b_entered = threading.Event()
        b_release = threading.Event()
        a_returned = threading.Event()
        turn_count = {"a": 0}
        orig_over = life._over
        orig_run = life._run

        def tracked_over(chat, job, *args, **kwargs):
            res = orig_over(chat, job, *args, **kwargs)
            if chat == room_chat and turn_count["a"] == 1:
                timeline.append(("A_outbound_over_done", time.monotonic()))
            return res

        def fake_run(chat, job):
            if chat == room_chat:
                turn_count["a"] += 1
                if turn_count["a"] == 1:
                    rec = life.intend(room_chat, {"op": "add", "what": "step over cleanly"})
                    self.assertEqual(rec.get("wake_status"), "woken")
                    time.sleep(0.08)
                    a_done_turn.set()
                    return {"answer": "stepping over", "chat": chat}
                # Return turn: run real _run with mocked session.wake so experience catch-up runs
                sess = life._session(chat)
                with mock.patch.object(sess, "wake", return_value=None):
                    res = orig_run(chat, job)
                a_returned.set()
                return res
            if chat == MAIN:
                timeline.append(("B_run_entered", time.monotonic()))
                b_entered.set()
                b_release.wait(timeout=4.0)
                life.commons_action(MAIN, {"op": "send", "room": "agent", "text": "Here is the result"})
                return {"answer": "done", "chat": chat}
            return {"answer": "ok", "chat": chat}

        life.start()
        with mock.patch.object(life, "_over", side_effect=tracked_over), mock.patch.object(
            life, "_run", side_effect=fake_run
        ):
            life.wake(room_chat, "initial room turn", whose="own")
            self.assertTrue(b_entered.wait(timeout=4.0))
            labels = [name for name, _ in timeline]
            self.assertIn("A_outbound_over_done", labels)
            self.assertIn("B_run_entered", labels)
            self.assertLess(labels.index("A_outbound_over_done"), labels.index("B_run_entered"))

            # Message arrives in room_chat while departed -> must NOT appear in experience yet
            m_away = self._post_and_deliver_room_msg(
                life,
                commons,
                "agent",
                sender_id="deepseek",
                sender_name="DeepSeek",
                text=f"@{life.identity.id} note while you are in main",
            )
            self.assertNotIn(m_away["id"], [r.get("source_id") for r in life.experience.entries()])

            # Release B -> B sends room.handoff -> A returns and catches up idempotently (exact == 1)
            b_release.set()
            self.assertTrue(a_returned.wait(timeout=4.0))
            self.assertEqual(
                sum(1 for r in life.experience.entries() if r.get("source_id") == m_away["id"]),
                1,
            )

    # ------------------------------------------------------------------
    # Point 7c: Negative non-hang tests for `wait_for_chat`
    # ------------------------------------------------------------------

    def test_07c_wait_for_chat_never_hangs_on_negative_cases(self):
        # Case 1: Target chat NEVER started -> waiting job proceeds immediately
        life1 = self._make_life("neon-p7c-1")
        place_a = self._register_place_chat(life1, "repo-1", "Repo 1")
        ran_1 = threading.Event()
        with mock.patch.object(life1, "_run", side_effect=lambda c, j: (ran_1.set(), {"answer": "ok", "chat": c})[1]):
            life1.wake(place_a, "wait on ghost chat", whose="own", wait_for_chat="nonexistent-chat")
            self.assertTrue(ran_1.wait(timeout=2.0), "Job hung waiting on never-started target")

        # Case 2: Target chat raises an error -> waiting job unblocks immediately after finally
        life2 = self._make_life("neon-p7c-2")
        place_a2 = self._register_place_chat(life2, "repo-2a", "Repo 2A")
        place_b2 = self._register_place_chat(life2, "repo-2b", "Repo 2B")
        b2_started = threading.Event()
        b2_fail = threading.Event()
        a2_ran = threading.Event()

        def run_case2(chat, job):
            if chat == place_b2:
                b2_started.set()
                b2_fail.wait(timeout=3.0)
                raise RuntimeError("target crashed")
            if chat == place_a2:
                a2_ran.set()
                return {"answer": "ok", "chat": chat}
            return {"answer": "ok", "chat": chat}

        with mock.patch.object(life2, "_run", side_effect=run_case2):
            life2.wake(place_b2, "start crashing target", whose="own")
            self.assertTrue(b2_started.wait(timeout=2.0))
            life2.wake(place_a2, "wait on crashing target", whose="own", wait_for_chat=place_b2)
            time.sleep(0.08)
            self.assertFalse(a2_ran.is_set())
            b2_fail.set()
            self.assertTrue(a2_ran.wait(timeout=3.0), "Waiting job hung after target raised error")

        # Case 3: Waiting job is stop()ped while blocked on wait_for_chat -> exits promptly
        life3 = self._make_life("neon-p7c-3")
        place_a3 = self._register_place_chat(life3, "repo-3a", "Repo 3A")
        place_b3 = self._register_place_chat(life3, "repo-3b", "Repo 3B")
        life3.busy.add(place_b3)
        try:
            job_a3 = Job("wake", place_a3, why=["wait to be stopped"], whose="own", wait_for_chat=place_b3)
            life3._submit(job_a3)
            self.assertTrue(_wait_until(lambda: life3.current.get(place_a3) is job_a3, timeout=2.0))
            stop_res = life3.stop(place_a3, "cancelled while waiting")
            self.assertTrue(stop_res.get("stopped"))
            self.assertTrue(job_a3.done.wait(timeout=2.0), "Stopped job hung on wait_for_chat")
            self.assertIn("interrupted", job_a3.result or {})
        finally:
            life3.busy.discard(place_b3)
            with life3._ready:
                life3._ready.notify_all()

        # Case 4: Host closing while job is blocked on wait_for_chat -> exits promptly
        life4 = self._make_life("neon-p7c-4")
        place_a4 = self._register_place_chat(life4, "repo-4a", "Repo 4A")
        place_b4 = self._register_place_chat(life4, "repo-4b", "Repo 4B")
        life4.busy.add(place_b4)
        job_a4 = Job("wake", place_a4, why=["wait until close"], whose="own", wait_for_chat=place_b4)
        life4._submit(job_a4)
        self.assertTrue(_wait_until(lambda: life4.current.get(place_a4) is job_a4, timeout=2.0))
        life4.close()
        self.assertTrue(job_a4.done.wait(timeout=2.0), "Waiting job hung on host close()")


if __name__ == "__main__":
    unittest.main()
