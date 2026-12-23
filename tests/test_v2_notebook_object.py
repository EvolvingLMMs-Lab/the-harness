"""The agent itself as a world object: its own notebook, on a real `SharedSubstrate`.

Follow-ups are judged by the kernel's own functions; the other party and the output it follows go through
the real Terminal object's file actions.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
for sub in ("src", "packages/agent", "tests"):
    if str(REPO / sub) not in sys.path:
        sys.path.insert(0, str(REPO / sub))

import harness_agent.places.notebook_object as notebook_object
from declared_action_checks import check_calls, check_form
from harness_agent.places.notebook_object import NotebookWorldObject
from harness_agent.places.terminal_object import TerminalWorldObject
from harness_agent.places.world_substrate import (
    BoundaryViolationError,
    DeclaresActions,
    SharedSubstrate,
    WorldEvent,
    WorldObject,
    WorldReceipt,
    declared_use,
    declared_write,
    follow_ups,
    world_writes,
)

T0 = 1_900_000_000.0


class World:
    """Opened again on the same directories, it is the same world after a restart."""

    def __init__(self, root: Path, start: float = T0) -> None:
        self.root, self.t = root, start
        self.sub = SharedSubstrate(root / "me", mounted_roots=(root / "project",), persist_dir=root / "state",
                                   clock=self.clock)
        self.notes_dir = root / "state" / "notebooks"
        self.book = NotebookWorldObject(self.sub, self.notes_dir)
        self.sub.register_object(self.book)
        self.sub.register_object(TerminalWorldObject(self.sub))

    def clock(self) -> float:
        self.t += 1.0
        return self.t

    def restarted(self) -> World:
        return World(self.root, self.t)

    def do(self, actor: str, action: str, args: dict[str, Any] | None = None, *, wake: str = "wake-1",
           obj: str = "notebook") -> WorldReceipt:
        return self.sub.invoke_object(actor, obj, action, args or {}, caused_by={"kind": "wake", "ref_id": wake})

    def leave(self, actor: str, text: str, *refs: str, wake: str = "wake-1") -> str:
        receipt = self.do(actor, "leave_note", {"text": text, **({"target_ids": list(refs)} if refs else {})}, wake=wake)
        assert receipt.ok, receipt.error
        return receipt.data["note_id"]

    def last(self) -> WorldEvent:
        return self.sub.events_since()[-1]

    def followed(self, thing: str) -> bool:
        return next(w for w in world_writes(self.sub.events_since()) if thing in w.wrote).followed_since is not None


class Base(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.w = World(Path(tmp.name))

    def assert_refused(self, receipt: WorldReceipt) -> None:
        """A failed action whose record is there and declares nothing."""
        self.assertFalse(receipt.ok)
        self.assertTrue(receipt.error)
        ev = self.w.last()
        self.assertIs(ev.payload["ok"], False)
        self.assertEqual((declared_write(ev), declared_use(ev)), (None, ()))


class KeepingTests(Base):
    def test_a_note_left_can_be_read_back_after_a_restart(self) -> None:
        text = "  first line\nsecond 行\n"
        first = self.w.leave("opus", text, "msg-1")
        second = self.w.leave("opus", "x" * 500)
        listed = self.w.do("opus", "list_notes").data["notes"]
        self.assertEqual([(n["id"], n["first_line"]) for n in listed], [(first, "first line"), (second, "x" * 200)])
        again = self.w.restarted()
        note = again.do("opus", "read_note", {"note_id": first}).data["note"]
        self.assertEqual(note, {"id": first, "text": text, "target_ids": ["msg-1"], "ts": listed[0]["ts"]})
        self.assertEqual(again.do("opus", "list_notes").data["notes"], listed)

    def test_a_removed_note_is_gone_and_stays_gone_after_a_restart(self) -> None:
        kept, gone = self.w.leave("opus", "kept"), self.w.leave("opus", "gone")
        self.assertTrue(self.w.do("opus", "remove_note", {"note_id": gone}).ok)
        for world in (self.w, self.w.restarted()):
            self.assertEqual([n["id"] for n in world.book.view("opus")["notes"]], [kept])
            self.assertFalse(world.do("opus", "read_note", {"note_id": gone}).ok)

    def test_each_agent_has_one_file_even_when_ids_differ_only_by_case(self) -> None:
        for actor in ("opus", "Opus", "../小/opus"):
            self.w.leave(actor, f"by {actor}")
            self.w.leave(actor, "another")
        files = list(self.w.notes_dir.iterdir())
        kept = {raw["actor_id"]: [n["text"] for n in raw["notes"]]
                for raw in (json.loads(f.read_text(encoding="utf-8")) for f in files)}
        self.assertEqual(len(files), 3)
        self.assertEqual(kept, {a: [f"by {a}", "another"] for a in ("opus", "Opus", "../小/opus")})

    def test_a_note_that_could_not_be_stored_is_not_there(self) -> None:
        kept = self.w.leave("opus", "kept")
        before = len(self.w.sub.events_since())
        with patch.object(notebook_object, "atomic_write", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.w.leave("opus", "lost")
            with self.assertRaises(OSError):
                self.w.do("opus", "remove_note", {"note_id": kept})
        self.assertEqual(len(self.w.sub.events_since()), before)
        self.assertEqual([n["id"] for n in self.w.book.view("opus")["notes"]], [kept])

    def test_a_directory_agents_can_write_in_is_refused(self) -> None:
        for inside in (self.w.sub.personal_root, self.w.sub.personal_root / "a" / "b", self.w.root / "project" / "notes"):
            with self.subTest(inside=inside), self.assertRaises(ValueError):
                NotebookWorldObject(self.w.sub, inside)


class OnlyItsOwnAgentTests(Base):
    def test_another_agent_sees_nothing_of_it_in_records_or_in_its_view(self) -> None:
        empty = self.w.book.view("sonnet")
        note = self.w.leave("opus", "opus-only", "msg-1")
        self.w.do("opus", "read_note", {"note_id": note})
        self.w.do("opus", "list_notes")
        self.w.do("opus", "read_note", {"note_id": "nowhere"})
        self.w.do("opus", "fly")
        self.w.do("opus", "remove_note", {"note_id": self.w.leave("opus", "gone")})
        records = [ev for ev in self.w.sub.events_since() if ev.kind == "object.invoked"]
        self.assertEqual([ev.vis for ev in records], [("opus",)] * 7)
        self.assertEqual([ev for ev in self.w.sub.events_since(actor_id="sonnet") if ev.kind == "object.invoked"], [])
        self.assertEqual((self.w.book.view("sonnet"), self.w.book.view("")), (empty, empty))
        self.assertEqual(empty, {"notes": []})
        self.assertEqual(self.w.do("sonnet", "list_notes").data["notes"], [])
        self.assertNotIn("opus-only", json.dumps(self.w.sub.kernel.get_entity("notebook").payload))

    def test_the_view_of_its_own_agent_is_the_listing(self) -> None:
        self.w.leave("opus", "one\ntwo")
        listed = self.w.do("opus", "list_notes").data["notes"]
        self.assertEqual(self.w.book.view("opus"), {"notes": [{**n, "vis": ["opus"]} for n in listed]})
        self.assertEqual(set(listed[0]), {"id", "first_line", "ts"})

    def test_a_foreign_note_is_refused_like_a_missing_one(self) -> None:
        note = self.w.leave("opus", "opus-only")
        for action in ("read_note", "remove_note"):
            for note_id in (note, "note-missing"):
                with self.subTest(action=action, note_id=note_id):
                    receipt = self.w.do("sonnet", action, {"note_id": note_id})
                    self.assert_refused(receipt)
                    self.assertEqual(receipt.error, f"no note {note_id!r} in the actor's notebook")
        self.assertTrue(self.w.do("opus", "read_note", {"note_id": note}).ok)
        self.assertFalse(self.w.followed(note))

    def test_without_an_actor_there_is_no_notebook(self) -> None:
        for action in ("leave_note", "list_notes"):
            with self.assertRaises(BoundaryViolationError):
                self.w.book.invoke("", action, {"text": "x"})


class DeclarationTests(Base):
    def test_leaving_declares_the_note_and_what_it_refers_to_and_no_place(self) -> None:
        plain = self.w.leave("opus", "same text")
        self.assertEqual((declared_write(self.w.last()), declared_use(self.w.last())), (((plain,), ""), ()))
        path = self.w.sub.personal_root / "a b.txt"
        citing = self.w.leave("opus", "same text", "msg-1", str(path), path.as_uri(), "https://example.org/x", "msg-1")
        ev = self.w.last()
        self.assertNotEqual(citing, plain)
        self.assertEqual((declared_write(ev), declared_use(ev)),
                         (((citing,), ""), ("msg-1", path.as_uri(), "https://example.org/x")))
        self.assertEqual((ev.target_ids, ev.uris), ((citing, "msg-1"), ()))

    def test_reading_declares_the_note_as_used_and_listing_and_removing_declare_nothing(self) -> None:
        note = self.w.leave("opus", "x", "msg-1")
        for action, args, used in (("read_note", {"note_id": note}, (note,)), ("list_notes", {}, ()),
                                   ("remove_note", {"note_id": note}, ())):
            with self.subTest(action=action):
                self.assertTrue(self.w.do("opus", action, args).ok)
                self.assertEqual((declared_write(self.w.last()), declared_use(self.w.last())), (None, used))

    def test_a_malformed_request_is_refused_and_leaves_nothing(self) -> None:
        for args in ({}, {"text": " \n"}, {"text": 3}, {"text": "x", "target_ids": "msg-1"},
                     {"text": "x", "target_ids": [""]}, {"text": "x", "target_ids": [1]}):
            with self.subTest(args=args):
                self.assert_refused(self.w.do("opus", "leave_note", args))
        self.assertEqual(self.w.book.view("opus"), {"notes": []})
        self.assertFalse(self.w.notes_dir.exists())


class FollowUpTests(Base):
    def make(self, wake: str, name: str = "out.txt") -> str:
        """opus leaves a file others can read."""
        return self.w.do("opus", "write_file", {"path": name, "content": wake}, wake=wake, obj="terminal").data["path"]

    def follow(self, uri: str) -> None:
        self.assertTrue(self.w.do("sonnet", "read_file", {"path": uri}, wake="wake-s", obj="terminal").ok)

    def test_a_note_read_in_a_later_burst_is_followed_once_another_party_follows_what_that_burst_left(self) -> None:
        note = self.w.leave("opus", "plan")
        written = self.w.last()
        self.w.do("opus", "read_note", {"note_id": note}, wake="wake-2")
        read = self.w.last()
        self.assertFalse(self.w.followed(note))  # reading alone
        out = self.make("wake-2")
        self.assertFalse(self.w.followed(note))
        self.follow(out)
        self.assertTrue(self.w.followed(note))
        self.assertEqual(follow_ups(self.w.sub.events_since(), written), (read,))

    def test_reading_it_in_the_burst_that_left_it_is_not_a_follow_up(self) -> None:
        note = self.w.leave("opus", "plan")
        self.w.do("opus", "read_note", {"note_id": note})
        self.follow(self.make("wake-1"))
        self.assertFalse(self.w.followed(note))

    def test_listing_or_removing_it_in_a_later_burst_is_not_a_follow_up(self) -> None:
        note = self.w.leave("opus", "plan")
        self.w.do("opus", "list_notes", wake="wake-2")
        self.w.do("opus", "remove_note", {"note_id": note}, wake="wake-2")
        self.follow(self.make("wake-2"))
        self.assertFalse(self.w.followed(note))

    def test_a_note_that_refers_to_what_another_agent_left_is_a_follow_up_of_it(self) -> None:
        out = self.make("wake-1")
        self.w.leave("sonnet", "worth keeping", str(self.w.sub.personal_root / "out.txt"), wake="wake-s")
        self.assertTrue(self.w.followed(out))


class DeclaredActionTests(Base):
    def test_every_action_is_declared_and_every_declaration_is_accepted(self) -> None:
        book = self.w.book
        self.assertIsInstance(book, WorldObject)
        self.assertIsInstance(book, DeclaresActions)
        parameters = check_form(self, book.declared_actions("opus"))
        self.assertEqual(set(parameters), {n.removeprefix("_do_") for n in dir(book) if n.startswith("_do_")})
        self.assertEqual(set(parameters), {"leave_note", "read_note", "list_notes", "remove_note"})
        spec = book.spec()
        self.assertEqual((spec.declared_action_count, spec.kappa_ext, spec.kappa_write), (len(parameters), 0, 1))
        note = self.w.leave("opus", "x")
        calls = [("leave_note", {"text": "y", "target_ids": [note]}), ("leave_note", {"text": "z"}),
                 ("read_note", {"note_id": note}), ("list_notes", {}), ("remove_note", {"note_id": note})]
        check_calls(self, parameters, calls)
        for action, args in calls:
            with self.subTest(action=action, args=args):
                receipt = self.w.do("opus", action, args)
                self.assertTrue(receipt.ok, receipt.error)
        self.assert_refused(self.w.do("opus", "fly"))
        book.declared_actions("opus")[0]["parameters"].clear()  # a copy: the declaration itself stays
        self.assertEqual(check_form(self, book.declared_actions("opus")), parameters)


if __name__ == "__main__":
    unittest.main()
