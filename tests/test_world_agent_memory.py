"""The records of the memory are changed and removed, by whoever the Agent lets (harness_agent.agent.memory): the world and all that the Agent does by itself are the real ones, and a stand-in takes the place of the model."""

from __future__ import annotations

import threading
import unittest
from unittest import mock

from test_world_agent_rewrite import RewriteCase, change as change_node  # first: it finds the packages

from harness_agent.agent import Reply, memory
from harness_agent.agent.records import Records
from harness_agent.agent.tick import read_tree
from harness_agent.world import WorldError
from harness_agent.world.objects import Failed
from test_world_agent_growth import LAST, NOTHING
from test_world_agent_signals import PROBING
from test_world_agent_tick import ADA
from test_world_agent_wake import BOB, call, calls_in
from test_world_objects import execute

MEMORY = "/Agent/memory"
ALL = {"*": False}


def change(record, text="something else", **who):
    return call(MEMORY, "change", record=record, text=text, **who)


def remove(record, **who):
    return call(MEMORY, "remove", record=record, **who)


class MemoryCase(RewriteCase):
    def created(self, text="it was so"):
        return self.do(MEMORY, "create", text=text)

    def by_the_probe(self, asked):
        """Another object calls."""
        return execute(self.w, self.w.resolve(PROBING), "ask", {"path": asked["path"], "program": asked["program"], "with": asked["arguments"]})

    def does(self, asked):
        """The Agent calls, or whoever begins an execution as it does."""
        return self.do(asked["path"], asked["program"], **asked["arguments"])

    def text(self, record):
        return self.content(record)["text"]

    def there(self):
        return sorted(self.names(MEMORY), key=int)

    def find(self, **asked):
        return [one["record"] for one in self.do(MEMORY, "find", limit=100, **asked)["records"]]

    def not_let(self, asked, why="does not let"):
        before = {name: self.content(f"{MEMORY}/{name}") for name in self.there()}
        with self.assertRaisesRegex(WorldError, why):
            self.by_the_probe(asked)
        self.assertEqual({name: self.content(f"{MEMORY}/{name}") for name in self.there()}, before)


class WhoMayTests(MemoryCase):
    def test_every_object_may_at_first(self):
        one, other = self.created(), self.created("another")
        self.by_the_probe(change(one))
        self.by_the_probe(remove(other))
        self.assertEqual((self.text(one), other.rpartition("/")[2] in self.there()), ("something else", False))
        for asked in (call(MEMORY, "create", text="x"), call(MEMORY, "find"), call(MEMORY, "read", record=one), call(MEMORY, "keep", records=[]), call(MEMORY, "record", completed=one),
                      call(MEMORY, "permit", permissions={"change": {"*": True}})):
            with self.subTest(asked["program"]):
                self.not_let(asked)

    def test_the_agent_says_which_objects_may(self):
        one = self.created()
        self.asks(call(MEMORY, "permit", permissions={"change": ALL, "remove": ALL}))
        self.not_let(change(one))
        self.not_let(remove(one))
        self.asks(change(one, "by itself"))  # itself it always may
        self.assertEqual(self.text(one), "by itself")
        self.asks(call(MEMORY, "permit", permissions={"change": {PROBING: True}}))
        self.by_the_probe(change(one))
        self.not_let(remove(one))
        self.asks(remove(one))
        self.assertNotIn(one.rpartition("/")[2], self.there())

    def test_the_agent_says_for_which_participants(self):
        one = self.created()
        self.by_the_probe(change(one, "for Ada", participant=ADA))
        self.by_the_probe(change(one, "for Bob", participant=BOB))
        self.asks(call(MEMORY, "permit", participants={"change": {"test:bob": False}, "remove": {"*": False, "test:bob": True}}))
        self.not_let(change(one, participant=BOB))
        self.by_the_probe(change(one, "for Ada", participant=ADA))
        self.assertEqual(self.text(one), "for Ada")
        self.not_let(remove(one, participant=ADA))
        self.by_the_probe(remove(one, participant=BOB))
        self.assertNotIn(one.rpartition("/")[2], self.there())

    def test_a_record_changes_only_by_the_memory_and_the_agent(self):
        self.happened("a")
        one, of_trigger = self.created(), f"{MEMORY}/1"
        for asked in (call(one, "change", text="x"), call(one, "complete", result={}), call(of_trigger, "complete", result={}), call(of_trigger, "change", text="x")):
            with self.subTest(**asked):
                self.not_let(asked)
        self.assertEqual(self.by_the_probe(call(one, "read"))["text"], "it was so")
        self.asks(call(one, "change", text="by itself"))
        self.assertEqual(self.text(one), "by itself")


class ChangeTests(MemoryCase):
    def test_only_what_it_says_changes(self):
        self.on["a"] = [call(MEMORY, "create", text="Ada likes tea")]
        self.happened("a")
        [one] = self.find(kind="text")
        before, found = self.content(one), self.do(MEMORY, "find", kind="text")["records"]
        self.world_clock.now += 1000
        self.does(change(one, "Ada likes coffee"))
        self.assertEqual(self.content(one), before | {"text": "Ada likes coffee"})
        self.assertEqual(self.do(MEMORY, "find", kind="text")["records"], [found[0] | {"text": "Ada likes coffee"}])
        self.assertEqual((self.find(text="tea", kind="text"), self.find(text="coffee", kind="text")), ([], [one]))

    def test_what_cannot_be_changed(self):
        self.happened("a")
        one = self.created()
        before = {name: self.content(f"{MEMORY}/{name}") for name in self.there()}
        for asked, why in ((change(f"{MEMORY}/1"), "has no text"), (change(one, ""), "is a text"), (change(one, 1), "is a text"), (change(f"{MEMORY}/99"), "contains no"), (change(PROBING), "contains no"),
                           (change(MEMORY), "contains no"), (change(None), "contains no"), (call(MEMORY, "change", record=one), "text"), (call(MEMORY, "change", record=one, text="x", time=1), "time|by its path"),
                           (remove(f"{MEMORY}/99"), "contains no"), (remove(PROBING), "contains no"), (call(MEMORY, "remove"), "record")):
            with self.subTest(str(asked)), self.assertRaisesRegex(Failed, why):
                self.does(asked)
        self.assertEqual({name: self.content(f"{MEMORY}/{name}") for name in self.there()}, before)


class RemoveTests(MemoryCase):
    def test_the_others_are_found_as_before(self):
        """Wherever the lines are that say what each is about, and also if these are made anew."""
        for looked_at in (200, 3):
            with self.subTest(looked_at), mock.patch.object(memory, "LOOKED_AT", looked_at):
                self.tearDownWorld()
                self.answers()
                self.on["a"] = [call(MEMORY, "create", text="of a")]
                self.happen("a", "/App/chat")
                self.settled()
                [wake], [of_a] = [one.record for one in self.ended], self.find(kind="text")
                notes = []
                for number in range(6):
                    self.world_clock.now += 10
                    notes.append((self.created(f"note {number}"), self.world_clock.now))
                self.assertEqual(self.find(objects=["/App/chat"]), [of_a, wake])
                for gone in (notes[0][0], notes[3][0], notes[4][0]):
                    self.does(remove(gone))
                left = [notes[5][0], notes[2][0], notes[1][0], of_a]
                before = None
                for anew in (False, True):
                    if anew:  # the lines are not where they were put
                        with self.w._changing():
                            self.w._change(self.w.resolve(MEMORY), self.content(MEMORY) | {"lines": "", "first": self.content(MEMORY)["records"] + 1, "put_away": 99})
                    self.assertEqual(self.find(kind="text"), left)
                    self.assertEqual(self.find(text="note", kind="text"), left[:-1])
                    self.assertEqual(self.find(objects=["/App/chat"]), [of_a, wake])
                    self.assertEqual(self.find(until=notes[4][1], text="note", kind="text"), left[1:-1])
                    self.assertEqual(self.find(since=notes[3][1], text="note", kind="text"), left[:1])
                    before = before or self.do(MEMORY, "find", limit=100)
                    self.assertEqual(self.do(MEMORY, "find", limit=100), before)
                again = self.created("note 6")
                self.assertGreater(int(again.rpartition("/")[2]), int(notes[5][0].rpartition("/")[2]))
                self.does(remove(wake))  # so it is not known any more what was recorded in that wake is about
                for anew in (False, True):
                    if anew:
                        with self.w._changing():
                            self.w._change(self.w.resolve(MEMORY), self.content(MEMORY) | {"lines": "", "first": self.content(MEMORY)["records"] + 1, "put_away": 99})
                    self.assertEqual((self.find(objects=["/App/chat"]), self.find(kind="text")), ([], [again, *left]))
                    self.assertNotIn("about", self.do(MEMORY, "find", kind="text")["records"][-1])

    def test_all_are_removed(self):
        self.happened("a")
        self.created()
        for name in self.there():
            self.does(remove(f"{MEMORY}/{name}"))
        self.assertEqual((self.there(), self.do(MEMORY, "find")), ([], {"records": [], "before": None}))
        self.assertEqual(self.do(MEMORY, "find", until=self.world_clock.now)["records"], [])
        self.happened("b")
        self.assertTrue(self.there())

    def test_one_of_a_trigger_is_there_until_it_is_over(self):
        asked, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def answer(given, _stopped):
            asked.set()
            release.wait(20)
            return Reply()

        self.stand_in.answer = answer
        self.happen("a")
        self.assertTrue(asked.wait(20))
        [wake] = self.go.wakes
        with self.assertRaisesRegex(Failed, "is not over"):
            self.does(remove(wake.record))
        release.set()
        self.settled()
        self.assertEqual(self.content(wake.record)["result"]["ended"], "done")
        self.does(remove(wake.record))
        self.assertNotIn(wake.record.rpartition("/")[2], self.there())

    def test_the_model_removes_records_in_a_wake(self):
        one = self.created()
        self.asks(call(MEMORY, "remove", record=one))
        record = self.ended[-1].record
        self.assertEqual(self.content(record)["result"]["changed_by"][0]["removed"], [one])
        self.assertEqual(self.find(objects=[one]), [record])

    def test_a_context_has_what_is_left(self):
        gone, stays = self.created("this is gone"), self.created("this stays")
        self.does(remove(gone))
        self.on["a"] = []
        self.happen("a")
        self.settled()
        given = str(self.stand_in.asked[-1])
        self.assertEqual(("this is gone" in given, "this stays" in given), (False, True))
        self.assertTrue(self.text(stays))


class ConditionTests(MemoryCase):
    def test_a_condition_is_determined_from_the_records_that_are_left(self):
        """The model acted once when the signal was 40, and a node that does nothing comes to cover that: it is kept from it as long as there is the record."""
        for removed in (False, True):
            with self.subTest(removed=removed):
                self.tearDownWorld()
                self.answers()
                self.acts = {40: self.ACT}
                node = self.of_terminal(50, NOTHING)
                self.assertEqual(self.arrives(40), (LAST, True))
                acted = self.ended[-1]
                if removed:
                    self.does(remove(acted.record))
                    for path in acted.grown:
                        self.do("/Agent/behavior_tree", "remove", node=path)
                while self.level(node) > 40:
                    before = self.level(node)
                    self.assertEqual(self.arrives(60)[0], node)
                    if self.level(node) > before:  # it was determined anew
                        break
                self.assertEqual(node in self.determined(), not removed)
                self.assertEqual(self.happened("something new"), [LAST])

    def test_what_is_kept_of_the_records_is_as_if_it_was_read_anew(self):
        for kind in "abab":
            self.happened(kind)
        self.does(change_node(LAST, condition=self.content(LAST)["condition"]))
        self.happened("c")
        memory_of = self.w.resolve(MEMORY)
        for name in self.there()[1::2]:
            self.does(remove(f"{MEMORY}/{name}"))
        self.happened("d")
        with self.go._changing, self.w.reading():
            kept, read = self.go._records, Records(self.w, memory_of)
            kept.drop_removed()
            self.assertEqual((kept._points, kept._nodes), (read._points, read._nodes))
            tree = read_tree(self.w, self.w.resolve("/Agent/behavior_tree"))
            for node in tree.each():
                if node.condition:
                    self.assertEqual(list(kept.covered(node.condition)), list(read.covered(node.condition)))


del RewriteCase, MemoryCase


if __name__ == "__main__":
    unittest.main()
