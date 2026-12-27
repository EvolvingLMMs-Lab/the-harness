"""Incremental execution scanning while wakes are active, and savepoint-free memory record reads."""

from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.agent import Reply, situation
from harness_agent.app import COMPONENTS
from harness_agent.world import WorldError
from test_world_agent_own_doings import OwnCase
from test_world_agent_tick import ADA, PROBE, StandIn, happens, leaf
from test_world_agent_wake import BOB, call


class IncrementalScanTests(OwnCase):
    COMPONENTS = (*COMPONENTS, PROBE)

    def setUp(self):
        super().setUp()
        self.ended.clear()
        # Add a fast `nothing` leaf for `probe/ping` so background ticks do not spawn extra wakes.
        self.do("/Agent/behavior_tree", "add", kind="leaf", position=1,
                condition=leaf("ok", 0, happens("ping"))["condition"], action={"kind": "nothing"})

    def hold_first_wake_and_queue_second(self):
        """Start one active wake that stays open and a second wake queued behind `call.waits()`."""
        first_started, second_queued = threading.Event(), threading.Event()
        release_first, release_second = threading.Event(), threading.Event()
        self.addCleanup(release_first.set)
        self.addCleanup(release_second.set)
        original_call = StandIn.__call__
        seen = 0
        lock = threading.Lock()

        def controlled_ask(stand_in, given, *, on_begin, call):
            nonlocal seen
            with lock:
                seen += 1
                which = seen
            if which == 2:
                call.waits()
                second_queued.set()
                release_second.wait(120)
            return original_call(stand_in, given, on_begin=on_begin, call=call)

        def answer(_given, _stopped):
            if not first_started.is_set():
                first_started.set()
                release_first.wait(120)
            return Reply()

        patched = mock.patch.object(StandIn, "__call__", controlled_ask)
        patched.start()
        self.addCleanup(patched.stop)
        self.stand_in.answer = answer

        self.event("chat", "message", participant=ADA, content={"text": "first"})
        self.assertTrue(first_started.wait(20))
        self.event("chat", "message", participant=BOB, content={"text": "second"})
        self.assertTrue(second_queued.wait(20))
        return release_first, release_second

    def test_ticks_scan_only_delta_while_long_and_queued_wakes_stay_open(self):
        release_first, release_second = self.hold_first_wake_and_queue_second()
        wakes = sorted(self.go.wakes, key=lambda w: w.execution.number)
        self.assertEqual([w.begun for w in wakes], [True, False])

        # Record calls in the active wake and build a 600-execution history span while both wakes stay open.
        sent = self.stand_in.call(call("/App/chat", "send", participant=ADA, content={"text": "working"}))["result"]
        for n in range(150):
            self.do("/App/probe", "ok", n=n)

        # Warm the incremental cursor once, then measure execution rows read across 8 subsequent ticks.
        self.happen("ping")
        rows_read = [0]
        raw_executions = self.w._own.executions

        def counted_executions(*args, **kwargs):
            rows = raw_executions(*args, **kwargs)
            rows_read[0] += len(rows)
            return rows

        before = self.last()
        with mock.patch.object(self.w._own, "executions", side_effect=counted_executions):
            self.event("chat", "sent", sent)
            for _ in range(7):
                self.happen("ping")

        self.assertEqual([w.begun for w in sorted(self.go.wakes, key=lambda w: w.execution.number)], [True, False])
        self.assertIn((situation.OWN, sent), self.came_since(before))
        # Across 8 ticks, an O(span * |wakes|) rescan over >600 rows and 2 wakes would read >10,000 rows;
        # the incremental cursor only reads the newly appended executions plus open-execution checks.
        self.assertLess(rows_read[0], 160)

        release_second.set()
        release_first.set()
        self.settled()
        self.assertIsNone(self.go._scan._from)

    def test_incremental_as_own_tracks_gone_works_recreated_paths_and_direct_files(self):
        release_first, release_second = self.hold_first_wake_and_queue_second()
        before = self.last()

        # 1) A Showcase work published and removed during the wake: `showcase/sent` after removal has `object=None`
        #    in the settled outcome and relies on `about` from the `/App` `SENT` event.
        work = self.stand_in.call(call("/App/showcase", "publish", title="Draft", kind="text", body="v1"))["result"]
        self.event("showcase", "sent", work)
        self.stand_in.call(call("/App/showcase", "remove", work=work))
        self.event("showcase", "sent", work)

        # 2) A workspace file written directly on disk (no world execution created it) counts as `OWN` while a wake runs;
        #    if removed and recreated by an execution outside the wake, that external creation is NOT `OWN`.
        (self.work / "direct.txt").write_text("by own tool", encoding="utf-8")
        self.happen("ping")
        self.stand_in.call(call("/direct.txt", "remove"))
        self.do("/Agent", "create", name="outside.txt", content={"data": b"outside"})

        came = self.came_since(before)
        self.assertIn((situation.OWN, work), came)
        self.assertIn((situation.OWN, None), came)
        self.assertIn((situation.OWN, "/direct.txt"), came)
        self.assertIn((situation.ARRIVED, "/outside.txt"), came)
        self.assertNotIn((situation.OWN, "/outside.txt"), came)

        release_second.set()
        release_first.set()
        self.settled()

    def test_memory_find_and_read_avoid_savepoints_and_propagate_failures(self):
        for idx in range(30):
            self.do("/Agent/memory", "create", text=f"entry {idx} needle" if idx in (4, 19) else f"entry {idx}")

        savepoints = [0]
        raw_savepoint = self.w._own.savepoint

        def counted_savepoint():
            savepoints[0] += 1
            return raw_savepoint()

        with mock.patch.object(self.w._own, "savepoint", side_effect=counted_savepoint):
            # Calling `find` at top level enters `_step(..., changes=True)` (0 top-level savepoints);
            # internal record `read` calls must use `reads` and create 0 nested savepoints across all 30 records.
            found = self.do("/Agent/memory", "find", text="needle", limit=10)["records"]
            single = self.do("/Agent/memory", "read", record=found[0]["record"])

        self.assertEqual(len(found), 2)
        self.assertIn("needle", single["text"])
        self.assertEqual(savepoints[0], 0)

        # If a record's `read` program fails, `_read_one` falls back to `me.call` and surfaces the WorldError.
        target = self.w.resolve(found[0]["record"])
        with self.w._changing():
            bad = dict(self.w.content(target))
            bad["programs"] = {"read": "def run(me, a):\n    raise ValueError('corrupted record')"}
            self.w._change(target, bad)
        with self.assertRaisesRegex(WorldError, "corrupted record"):
            self.do("/Agent/memory", "read", record=found[0]["record"])

    def test_queued_tick_retains_own_attribution_when_wake_concludes_before_walk(self):
        wake_started, release_wake = threading.Event(), threading.Event()
        in_walk, release_walk = threading.Event(), threading.Event()
        self.addCleanup(release_wake.set)
        self.addCleanup(release_walk.set)

        def answer(_given, _stopped):
            if not wake_started.is_set():
                wake_started.set()
                release_wake.wait(120)
            return Reply()

        self.stand_in.answer = answer
        self.event("chat", "message", participant=ADA, content={"text": "start"})
        self.assertTrue(wake_started.wait(20))
        sent = self.stand_in.call(call("/App/chat", "send", participant=ADA, content={"text": "outgoing"}))["result"]

        raw_walk = self.go._walk
        hold_first = [True]

        def delayed_walk(execution):
            if hold_first[0]:
                hold_first[0] = False
                in_walk.set()
                release_walk.wait(120)
            return raw_walk(execution)

        before = self.last()
        with mock.patch.object(self.go, "_walk", side_effect=delayed_walk):
            blocker = threading.Thread(target=lambda: self.happen("ping"), daemon=True)
            blocker.start()
            self.assertTrue(in_walk.wait(20))

            # Enqueue `chat/sent` and extra `ping` ticks into `_ahead` while the wake is still in `during` (`CONTEXTS`),
            # verify queued external `TICK` rows do not enter `_scan._open`, then let the wake conclude before `_ahead` drains.
            queued = threading.Thread(target=lambda: (self.event("chat", "sent", sent), self.happen("ping"), self.happen("ping")), daemon=True)
            queued.start()
            end_until = threading.Event()
            while len(self.go._ahead) < 3:
                end_until.wait(0.01)

            queued_tick_nums = {one.number for one in list(self.go._ahead)}
            self.go._scan.calls_for([wake.execution for wake in self.go.wakes if wake.execution is not None])
            self.assertGreaterEqual(self.go._scan._last, max(queued_tick_nums))
            self.assertTrue(queued_tick_nums.isdisjoint(self.go._scan._open))

            release_wake.set()
            while self.go.wakes:
                end_until.wait(0.01)
            self.assertIsNotNone(self.go._scan._from)

            release_walk.set()
            blocker.join(20)
            queued.join(20)

        self.settled()
        self.assertIn((situation.OWN, sent), self.came_since(before))
        self.assertIsNone(self.go._scan._from)


if __name__ == "__main__":
    unittest.main()
