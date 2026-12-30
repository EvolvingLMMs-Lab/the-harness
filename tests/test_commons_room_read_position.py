"""A Commons room wake states the room session's read position: the seq it had read before
the wake, how many messages other participants posted since, and whether all of them are in
the wake. The position survives a host restart."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "tests"),
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "app"),
    str(_ROOT / "packages" / "external-agents"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.runtime.decision.model import USAGE, ChatReply
from harness_agent.places.commons import CommonsSpace
from harness_agent.runtime.life import Life
from harness_agent.memory.state import Identity

ROOM_CHAT = "place-commons-room-lounge"


def _wait_for(predicate, timeout: float = 5.0, interval: float = 0.03):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        val = predicate()
        if val:
            return val
        time.sleep(interval)
    return predicate()


class _StubChat:
    model = "stub-offline"

    def __init__(self):
        self.calls: list[tuple[str, list]] = []

    def complete(self, system, messages, **_kw):
        self.calls.append((system, messages))
        return ChatReply(text="<done>ok</done>", usage=dict(USAGE))


def _last_prompt(stub: _StubChat) -> str:
    texts: list[str] = []
    for message in stub.calls[-1][1]:
        content = message.get("content")
        parts = content if isinstance(content, list) else [content]
        texts.extend(str(p.get("text") or "") if isinstance(p, dict) else str(p or "") for p in parts)
    return "\n".join(texts)


def _room_messages(entries: list) -> int:
    return sum(1 for e in entries if isinstance(e, dict) and e.get("type") == "commons.message")


def _position_line(prompt: str) -> str:
    lines = [line for line in prompt.splitlines() if line.startswith("[#lounge read position:")]
    return lines[-1] if lines else ""


class CommonsRoomReadPositionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {"HARNESS_DATA": str(self.root / "data"), "HARNESS_HOME": str(self.root / "home")},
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
        self._tmp.cleanup()

    def _track(self, obj):
        self._closables.append(obj)
        return obj

    def _life(self, name: str, commons: CommonsSpace, stub: _StubChat) -> Life:
        life = self._track(Life(Identity(name), model=lambda *a, **k: stub, orient_on_start=False))
        life.blank_llm_fn = lambda *_a, **_k: ""
        life.attach_commons(commons)
        life.start()
        _wait_for(lambda: life.places["commons"].online)
        life.chats.ensure(ROOM_CHAT, kind="place", title="Commons · #Lounge", place="commons", thing="room:lounge")
        return life

    def test_wake_states_the_position_and_that_all_new_messages_are_listed(self):
        commons = self._track(CommonsSpace(self.root / "commons-a"))
        commons.start()
        stub = _StubChat()
        life = self._life("neon-pos", commons, stub)
        m0 = commons.post_message("lounge", "Kickoff", sender_id="opus", sender_name="Opus")
        _wait_for(lambda: len(stub.calls) >= 1, timeout=3.0)
        life._mark_commons_seen(ROOM_CHAT, "lounge", m0["seq"])
        before = len(stub.calls)

        commons.post_message("lounge", "@deepseek first aside", sender_id="opus", sender_name="Opus")
        commons.post_message("lounge", "@deepseek second aside", sender_id="opus", sender_name="Opus")
        time.sleep(0.35)
        self.assertEqual(len(stub.calls), before)
        m3 = commons.post_message("lounge", "@neon-pos your turn", sender_id="opus", sender_name="Opus")
        self.assertTrue(_wait_for(lambda: len(stub.calls) > before, timeout=4.0))

        prompt = _last_prompt(stub)
        line = _position_line(prompt)
        self.assertIn(f"seq {m0['seq']} before this wake", line)
        self.assertIn("3 new messages since", line)
        self.assertIn(f"latest seq {m3['seq']}", line)
        self.assertIn("all listed below", line)
        self.assertLess(prompt.index(line), prompt.index("first aside"))

    def test_wake_states_how_many_new_messages_it_does_not_list(self):
        commons = self._track(CommonsSpace(self.root / "commons-b"))
        commons.start()
        stub = _StubChat()
        life = self._life("neon-gap", commons, stub)
        m0 = commons.post_message("lounge", "Kickoff", sender_id="opus", sender_name="Opus")
        _wait_for(lambda: len(stub.calls) >= 1, timeout=3.0)
        life._mark_commons_seen(ROOM_CHAT, "lounge", m0["seq"])

        # Twenty messages the room session never received as events (posted while it was away).
        dropped: list = []
        with mock.patch.object(life, "_event", lambda place, entry: dropped.append(entry)):
            commons.post_message("lounge", "my own earlier line", sender_id="neon-gap", sender_name="Neon")
            for i in range(20):
                commons.post_message("lounge", f"backlog {i:02d}", sender_id="opus", sender_name="Opus")
            self.assertTrue(_wait_for(lambda: _room_messages(dropped) >= 21, timeout=4.0))
        self.assertFalse(life.waiting.get(ROOM_CHAT))
        before = len(stub.calls)
        commons.post_message("lounge", "@neon-gap are you there?", sender_id="opus", sender_name="Opus")
        self.assertTrue(_wait_for(lambda: len(stub.calls) > before, timeout=4.0))

        prompt = _last_prompt(stub)
        line = _position_line(prompt)
        self.assertIn(f"seq {m0['seq']} before this wake", line)
        self.assertIn("21 new messages since", line)
        self.assertIn("15 listed below, 6 not listed", line)
        # The read that returns them all also spans the session's own message in between.
        self.assertIn('commons(op="read", room="lounge", limit=22)', line)
        self.assertNotIn("backlog 05", prompt)
        self.assertIn("backlog 06", prompt)

    def test_wake_without_a_kept_position_says_so(self):
        commons = self._track(CommonsSpace(self.root / "commons-c"))
        commons.start()
        stub = _StubChat()
        life = self._life("neon-new", commons, stub)
        dropped: list = []
        with mock.patch.object(life, "_event", lambda place, entry: dropped.append(entry)):
            commons.post_message("lounge", "before it listened", sender_id="opus", sender_name="Opus")
            self.assertTrue(_wait_for(lambda: _room_messages(dropped) >= 1, timeout=4.0))
        self.assertFalse(life.waiting.get(ROOM_CHAT))
        m1 = commons.post_message("lounge", "@neon-new hello", sender_id="opus", sender_name="Opus")
        self.assertTrue(_wait_for(lambda: len(stub.calls) >= 1, timeout=4.0))

        line = _position_line(_last_prompt(stub))
        self.assertIn("none kept from before this wake", line)
        self.assertIn(f"latest seq {m1['seq']}", line)
        self.assertNotIn("before it listened", _last_prompt(stub))

    def test_position_survives_a_restart(self):
        commons = self._track(CommonsSpace(self.root / "commons-d"))
        commons.start()
        stub = _StubChat()
        ident = Identity("neon-keep")
        state_path = ident.directory / "life-state.json"
        life = Life(ident, model=lambda *a, **k: stub, orient_on_start=False)
        life.attach_commons(commons)
        life.chats.ensure(ROOM_CHAT, kind="place", title="Commons · #Lounge", place="commons", thing="room:lounge")
        m0 = commons.post_message("lounge", "Kickoff", sender_id="opus", sender_name="Opus")
        res = life.commons_action(ROOM_CHAT, {"op": "read", "room": "lounge"})
        self.assertEqual(res["messages"][-1]["seq"], m0["seq"])

        # Pre-close() durability check (#448): read-path persistence must hit disk BEFORE close()
        # so an unclean crash cannot lose the seen cursor and close()'s _persist() cannot mask a regression.
        self.assertTrue(state_path.exists(), "life-state.json must be persisted before close()")
        disk_after_read = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual((disk_after_read.get("commons_seen") or {}).get(ROOM_CHAT), m0["seq"])
        life.close()

        again = self._track(Life(Identity("neon-keep"), model=lambda *a, **k: stub, orient_on_start=False))
        self.assertEqual(again._commons_seen_seq.get(ROOM_CHAT), m0["seq"])

        # The first wake after the restart counts from the kept position.
        again.attach_commons(commons)
        again.start()
        _wait_for(lambda: again.places["commons"].online)
        m1 = commons.post_message("lounge", "@neon-keep back?", sender_id="opus", sender_name="Opus")
        self.assertTrue(_wait_for(lambda: len(stub.calls) >= 1, timeout=4.0))
        line = _position_line(_last_prompt(stub))
        self.assertIn(f"seq {m0['seq']} before this wake", line)
        self.assertIn(f"1 new message since (latest seq {m1['seq']}), all listed below", line)

        # Pre-close() durability check (#448): wake-path persistence must ALSO flush m1["seq"]
        # directly to life-state.json on disk BEFORE again.close() is ever called.
        self.assertTrue(
            _wait_for(
                lambda: (
                    state_path.exists()
                    and (json.loads(state_path.read_text(encoding="utf-8")).get("commons_seen") or {}).get(ROOM_CHAT)
                    == m1["seq"]
                ),
                timeout=3.0,
            ),
            f"life-state.json did not persist wake seen seq {m1['seq']} before close(): "
            f"{state_path.read_text(encoding='utf-8') if state_path.exists() else '<missing>'}",
        )


class CommonsCrossInstanceSeqTests(unittest.TestCase):
    """Two `CommonsSpace` instances on one directory (two processes on one Commons). A room's seqs stay
    strictly increasing and an `after_seq` read misses nothing, whatever the other instance rewrote."""

    T = 1_800_000_000.0

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        clock = lambda: self.T  # noqa: E731 - a fixed clock makes rows of equal text equal in length
        self.a = CommonsSpace(self.root, clock=clock)
        self.b = CommonsSpace(self.root, clock=clock)
        from harness_agent.places.commons import DEFAULT_ROOM
        self.room = DEFAULT_ROOM
        self.log = self.root / "rooms" / f"{DEFAULT_ROOM}.jsonl"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def post(self, space: CommonsSpace, text: str) -> dict:
        return space.post_message(self.room, text, sender_id="a", sender_name="A")

    def disk_seqs(self) -> list[int]:
        return [json.loads(x)["seq"] for x in self.log.read_text(encoding="utf-8").splitlines() if x.strip()]

    def replace_and_continue(self, text_b: str) -> tuple[int, int, dict, dict]:
        first = self.post(self.a, "x0")
        self.a.read_room(self.room)  # A caches the only message
        size_before = self.log.stat().st_size
        self.b.read_room(self.room)
        self.b.delete_message(self.room, first["id"])
        second = self.post(self.b, text_b)
        return size_before, self.log.stat().st_size, first, second

    def test_equal_length_rewrite_is_seen_and_seqs_stay_increasing(self) -> None:
        before, after, first, second = self.replace_and_continue("x1")
        self.assertEqual(before, after)  # the case a size-only cache cannot tell apart
        self.assertEqual([m["id"] for m in self.a.read_room(self.room)["messages"]], [second["id"]])
        third = self.post(self.a, "x2")
        self.assertEqual(self.disk_seqs(), [second["seq"], second["seq"] + 1])
        self.assertEqual(third["seq"], second["seq"] + 1)
        self.assertEqual([m["id"] for m in self.a.read_room(self.room, after_seq=second["seq"])["messages"]],
                         [third["id"]])

    def test_length_changing_rewrite_still_works(self) -> None:
        before, after, _first, second = self.replace_and_continue("x1 and a longer text")
        self.assertNotEqual(before, after)
        third = self.post(self.a, "x2")
        self.assertEqual(self.disk_seqs(), [second["seq"], third["seq"]])
        self.assertGreater(third["seq"], second["seq"])

    def test_a_deleted_tail_seq_is_never_reused_by_another_instance(self) -> None:
        self.post(self.a, "x0")
        tail = self.post(self.a, "x1")
        self.a.read_room(self.room)
        self.b.read_room(self.room)
        self.b.delete_message(self.room, tail["id"])  # the high-water mark now lives only in rooms.json
        reader_saw = tail["seq"]
        nxt = self.post(self.a, "x2")
        self.assertGreater(nxt["seq"], tail["seq"])
        self.assertEqual([m["id"] for m in self.b.read_room(self.room, after_seq=reader_saw)["messages"]],
                         [nxt["id"]])


class CommonsMetaLostUpdateTests(unittest.TestCase):
    """`rooms.json` is read, changed and written back under one cross-process lock, so one instance's
    room-metadata change never overwrites another's that landed in between (#849)."""

    T = 1_800_000_000.0

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.pause = None  # set to a callable: A's next clock() runs it mid-change, as a slow writer would
        self.a = CommonsSpace(self.root, clock=self._clock_a)
        self.b = CommonsSpace(self.root, clock=lambda: self.T)
        from harness_agent.places.commons import DEFAULT_ROOM
        self.room = DEFAULT_ROOM

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _clock_a(self) -> float:
        hook, self.pause = self.pause, None
        if hook is not None:
            hook()
        return self.T

    def while_a_is_mid_change(self, other) -> threading.Thread:
        """Run `other` on its own thread while A is inside a metadata change; wait until it is done or
        stays blocked (the fix makes it wait for A's lock), then let A finish."""
        done = threading.Event()
        worker = threading.Thread(target=lambda: (other(), done.set()), daemon=True)

        def hook() -> None:
            worker.start()
            done.wait(0.5)

        self.pause = hook
        return worker

    def test_a_raised_high_seq_survives_a_concurrent_room_creation(self) -> None:
        self.a.post_message(self.room, "x0", sender_id="a", sender_name="A")
        tail = self.b.post_message(self.room, "x1", sender_id="b", sender_name="B")
        worker = self.while_a_is_mid_change(lambda: self.b.delete_message(self.room, tail["id"]))
        self.a.create_room("side", "Side")  # A pauses on its clock with the metadata it read before B's delete
        worker.join(5)
        self.assertFalse(worker.is_alive())
        meta = json.loads((self.root / "rooms.json").read_text(encoding="utf-8"))
        self.assertEqual(meta[self.room].get("high_seq"), tail["seq"])
        self.assertIn("side", meta)
        c = CommonsSpace(self.root, clock=lambda: self.T)
        nxt = c.post_message(self.room, "x2", sender_id="c", sender_name="C")
        self.assertGreater(nxt["seq"], tail["seq"])
        self.assertEqual([m["id"] for m in self.b.read_room(self.room, after_seq=tail["seq"])["messages"]],
                         [nxt["id"]])

    def test_two_instances_creating_rooms_at_once_keep_both(self) -> None:
        worker = self.while_a_is_mid_change(lambda: self.b.create_room("beta", "Beta"))
        self.a.create_room("alpha", "Alpha")
        worker.join(5)
        self.assertFalse(worker.is_alive())
        fresh = CommonsSpace(self.root, clock=lambda: self.T)
        ids = {r["id"] for r in fresh.list_rooms()}
        self.assertTrue({"alpha", "beta"} <= ids, ids)

    def test_a_rename_does_not_undo_another_instances_new_members(self) -> None:
        self.a.create_room("crew", "Crew", creator_id="owner", members=["owner", "x"])
        self.b.room_info("crew", actor_id="owner")
        worker = self.while_a_is_mid_change(lambda: self.b.add_room_member("crew", "y", actor_id="owner"))
        self.a.ensure_room("crew2", "Crew Two")  # any change by A that reads the clock mid-transaction
        worker.join(5)
        self.a.rename_room("crew", "Crew Renamed")
        fresh = CommonsSpace(self.root, clock=lambda: self.T)
        info = fresh.room_info("crew", actor_id="owner")
        self.assertEqual(info["title"], "Crew Renamed")
        self.assertIn("y", info["members"])
        self.assertIn("crew2", {r["id"] for r in fresh.list_rooms()})

    def test_a_writer_without_the_lock_cannot_lower_a_known_high_seq(self) -> None:
        self.a.post_message(self.room, "x0", sender_id="a", sender_name="A")
        tail = self.a.post_message(self.room, "x1", sender_id="a", sender_name="A")
        self.a.delete_message(self.room, tail["id"])
        meta_path = self.root / "rooms.json"
        stale = json.loads(meta_path.read_text(encoding="utf-8"))
        stale[self.room].pop("high_seq", None)  # an older process writes back its stale copy
        stale[self.room]["title"] = "Lounge (stale writer)"
        meta_path.write_text(json.dumps(stale), encoding="utf-8")
        nxt = self.a.post_message(self.room, "x2", sender_id="a", sender_name="A")
        self.assertGreater(nxt["seq"], tail["seq"])
        self.assertEqual(self.a.room_info(self.room)["title"], "Lounge (stale writer)")  # other fields: disk wins

    def test_a_room_deleted_while_another_instance_loads_stays_deleted(self) -> None:
        self.a.create_room("gone", "Gone")
        self.a.post_message("gone", "m0", sender_id="a", sender_name="A")
        real_glob = Path.glob
        state = {"armed": True}
        done = threading.Event()

        def delete_now() -> None:
            self.a.delete_room("gone")
            done.set()

        def glob(path, pattern, *args, **kwargs):
            out = list(real_glob(path, pattern, *args, **kwargs))
            if state["armed"] and pattern == "*.jsonl" and path == self.root / "rooms":
                state["armed"] = False  # the loader has listed the logs; the delete lands right now
                threading.Thread(target=delete_now, daemon=True).start()
                done.wait(0.5)  # the fix makes the delete wait for the loader's lock instead
            return iter(out)

        with mock.patch.object(Path, "glob", glob):
            loader = CommonsSpace(self.root, clock=lambda: self.T)
        self.assertTrue(done.wait(5))
        self.assertFalse((self.root / "rooms" / "gone.jsonl").exists())
        fresh = CommonsSpace(self.root, clock=lambda: self.T)
        self.assertNotIn("gone", {r["id"] for r in fresh.list_rooms()})
        self.assertNotIn("gone", {r["id"] for r in loader.list_rooms()})  # the loader resyncs and drops it too
        meta = json.loads((self.root / "rooms.json").read_text(encoding="utf-8"))
        self.assertNotIn("gone", meta)

    def test_a_load_that_starts_while_a_delete_is_unlinking_does_not_revive_the_room(self) -> None:
        self.a.create_room("gone", "Gone")
        self.a.post_message("gone", "m0", sender_id="a", sender_name="A")
        gone_log = self.root / "rooms" / "gone.jsonl"
        real_unlink = Path.unlink
        state = {"armed": True}
        loaded: list[CommonsSpace] = []
        done = threading.Event()

        def load_now() -> None:
            loaded.append(CommonsSpace(self.root, clock=lambda: self.T))
            done.set()

        def unlink(path, *args, **kwargs):
            if state["armed"] and path == gone_log:
                state["armed"] = False  # metadata already says "deleted", the log is still there
                threading.Thread(target=load_now, daemon=True).start()
                done.wait(0.5)  # the fix makes the loader wait for the delete's lock instead
            return real_unlink(path, *args, **kwargs)

        with mock.patch.object(Path, "unlink", unlink):
            self.a.delete_room("gone")
            self.assertTrue(done.wait(5))
        self.assertFalse(gone_log.exists())
        self.assertNotIn("gone", {r["id"] for r in CommonsSpace(self.root, clock=lambda: self.T).list_rooms()})
        self.assertNotIn("gone", json.loads((self.root / "rooms.json").read_text(encoding="utf-8")))

    def test_a_true_orphan_log_is_still_recovered_with_its_messages(self) -> None:
        msg = self.a.post_message(self.room, "keep me", sender_id="a", sender_name="A")
        log = self.root / "rooms" / f"{self.room}.jsonl"
        orphan = self.root / "rooms" / "stray.jsonl"
        orphan.write_text(log.read_text(encoding="utf-8").replace(f'"room": "{self.room}"', '"room": "stray"'),
                          encoding="utf-8")
        self.assertNotIn("stray", json.loads((self.root / "rooms.json").read_text(encoding="utf-8")))
        fresh = CommonsSpace(self.root, clock=lambda: self.T)
        self.assertIn("stray", {r["id"] for r in fresh.list_rooms()})
        self.assertIn("stray", json.loads((self.root / "rooms.json").read_text(encoding="utf-8")))
        self.assertEqual([m["id"] for m in fresh.read_room("stray")["messages"]], [msg["id"]])

    def test_save_meta_outside_a_transaction_is_refused(self) -> None:
        with self.assertRaises(RuntimeError):
            self.a._save_meta()


if __name__ == "__main__":
    unittest.main()
