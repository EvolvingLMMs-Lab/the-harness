"""What an agent learned, planned and noted reaches it again: a review is not lost to a
consolidation, a due intention says what it is about, its own thoughts are never muted as noise,
a search finds what it names, and a plan made in a shared room carries that room's authority."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (source paths)
import harness  # noqa: F401  (package paths)

from harness_agent.runtime.life import MAIN, Job, Life
from harness_agent.tree.reactions import Tree
from harness_agent.memory.state import Identity
from test_agent_life import NoTasks, Recorder


class ContinuityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.now = [time.time()]
        self.identity = Identity("default", root=self.root)
        self.life = Life(self.identity, model=lambda: Recorder([]), tasks=lambda row: NoTasks(),
                         clock=lambda: self.now[0])
        self.addCleanup(self.life.close)
        self.learning = self.life.learning

    def tick(self):
        self.life._tick()
        deadline = time.time() + 5
        while self.learning._dreaming and time.time() < deadline:
            time.sleep(0.01)

    def room(self):
        self.life.chats.ensure("room", kind="place", title="Room", place="commons")
        self.life.levels["room"] = "other"

    def fire(self, **request):
        """Let an intention come due; returns (chat, job data) of the wake."""
        woken = []
        with mock.patch.object(self.life, "_submit", lambda job, **kw: woken.append((job.chat, job.data))):
            chat = request.pop("chat", MAIN)
            row = self.life.intend(chat, {"in_minutes": 0, **request})["intended"]
            self.life._intentions_due(self.now[0] + 1)
        self.assertEqual(len(woken), 1)
        return row["id"], *woken[0]

    # Learning

    def test_consolidation_keeps_the_reviews_still_waiting(self):
        for chat in (MAIN, "c-1", "c-2"):
            self.learning.turn_ended(chat)
        with mock.patch.object(self.learning, "dream"):
            self.learning.run_dream_async()
        self.assertEqual(set(self.learning.reviews), {MAIN, "c-1", "c-2"})
        self.assertEqual(set(self.learning.state["pending_reviews"]), {MAIN, "c-1", "c-2"})

    def test_chats_are_reviewed_before_consolidation_with_zero_hardcoded_cooldown(self):
        ran = []
        with mock.patch.object(self.learning, "run_review_async", lambda chat: ran.append("review")), \
                mock.patch.object(
                    self.learning,
                    "run_dream_async",
                    lambda: (
                        ran.append("dream"),
                        self.learning.state.update(unconsolidated_turns=0, substantive_turns_since_dream=0),
                    ),
                ):
            self.life.hooks["skill"] = self.life.run_skill
            for _ in range(12):
                self.learning.turn_ended(MAIN, substantive=True)
            self.tick()
            self.tick()
            self.assertEqual(ran, ["review", "dream"])
            self.assertFalse(self.life.tree.node("dreaming").get("decorator"))

    def test_an_existing_tree_upgrades_dreaming_order_without_hardcoded_cooldown(self):
        tree = self.life.tree
        node = dict(tree.node("dreaming"))
        path = tree.repo_dir / "nodes" / "dreaming.json"
        old = json.loads(path.read_text(encoding="utf-8"))
        old["order"] = 100.0
        old.pop("decorator", None)
        path.write_text(json.dumps(old), encoding="utf-8")
        upgraded = Tree(self.identity).node("dreaming")
        self.assertEqual(upgraded["order"], node["order"])
        self.assertFalse(upgraded.get("decorator"))

    def test_memories_a_consolidation_wrote_do_not_start_the_next_one(self):
        for i in range(12):
            self.identity.remember(f"fact-{i}", "x", source="t", expected=self.identity.memory()["revision"])
        session = mock.Mock()
        session.wake = lambda *a, **kw: self.identity.remember(
            "merged", "y", source="t", expected=self.identity.memory()["revision"])
        with mock.patch.object(self.life, "_session", lambda chat: session):
            self.life._run(MAIN, Job("wake", MAIN, why=["dream"], whose="own", review_only=True, dream_only=True))
        self.assertEqual(self.learning.blackboard_facts(self.now[0])["unconsolidated_memories"], 0)

    def test_consolidation_sees_which_skills_bring_no_context(self):
        for name in ("draw_films", "plain_steps"):
            self.learning.learn_skill(MAIN, {"name": name, "description": "d", "body": "steps"})
        self.life.tree.evolve(authority="own", op="add", name="film_rules", parent="root", kind="leaf",
                              when={"action": "draw_films"}, do={"inject": {"text": "big type"}})
        seen = []
        session = mock.Mock()
        session.wake = lambda why, events, **kw: seen.extend(events)
        with mock.patch.object(self.life, "_session", lambda chat: session):
            self.life._run(MAIN, Job("wake", MAIN, why=["dream"], whose="own", review_only=True, dream_only=True))
        self.assertEqual({s["name"]: s["context"] for s in seen[0]["data"]["skills"]},
                         {"draw_films": ["film_rules"], "plain_steps": []})

    # Its own events

    def test_silence_is_learned_for_the_world_but_never_for_its_own_thoughts(self):
        def seen(kind, scope):
            for _ in range(4):
                self.life.compiler.trace.append({"event_kind": kind, "scope": scope, "decision": "silent_done"})

        seen("turn.settled", "internal")
        seen("intention.due", "internal")
        seen("feed.new_item", "world")
        self.assertEqual(self.life.compiler.distill()["compiled"], ["mute_world_feed_new_item"])

    def test_a_mute_of_its_own_thoughts_compiled_earlier_goes(self):
        self.life.tree.evolve(authority="own", op="add", name="mute_world_turn_settled", parent="awake_own",
                              before="paced_own", when={"event": "turn.settled"}, do={"nothing": True},
                              origin={"compiler": "policy_compiler"})
        self.life.compiler.distill()
        self.assertIsNone(self.life.tree.node("mute_world_turn_settled"))

    # Intentions

    def test_a_due_intention_brings_what_it_is_about(self):
        _id, chat, data = self.fire(what="run step 3", note="copy the prompt from step 1", kind="act")
        self.assertEqual(chat, MAIN)
        (event,) = data["trigger_events"]
        self.assertEqual((event["data"]["what"], event["data"]["note"]), ("run step 3", "copy the prompt from step 1"))
        self.assertIn("time", event)

    def test_an_intention_that_came_due_can_still_be_completed_or_replanned(self):
        done, *_ = self.fire(what="a", kind="act")
        self.assertEqual(self.life.intend(MAIN, {"op": "complete", "id": done}), {"complete": done})
        again, *_ = self.fire(what="b", kind="act")
        self.assertIn("error", self.life.intend(MAIN, {"op": "update", "id": again, "note": "n"}))
        self.life.intend(MAIN, {"op": "update", "id": again, "in_minutes": 5})
        self.assertEqual([r["id"] for r in self.life.intentions], [again])
        self.assertIn("error", self.life.intend(MAIN, {"op": "complete", "id": "i-none"}))

    def test_an_open_thread_outlives_its_alarm(self):
        thread, *_ = self.fire(what="the experiment", kind="thread")
        (row,) = self.life.intentions
        self.assertEqual(row["id"], thread)
        self.assertNotIn("at", row)
        self.life._intentions_due(self.now[0] + 60)  # rings once
        self.life.intend(MAIN, {"op": "complete", "id": thread})
        self.assertEqual(self.life.intentions, [])

    def test_update_takes_a_clock_time(self):
        row = self.life.intend(MAIN, {"what": "a", "kind": "idea"})["intended"]
        self.life.intend(MAIN, {"op": "update", "id": row["id"], "at": "2030-01-02T03:04"})
        self.assertEqual(time.strftime("%Y-%m-%d %H:%M", time.localtime(self.life.intentions[0]["at"])), "2030-01-02 03:04")
        self.assertIn("error", self.life.intend(MAIN, {"op": "update", "id": row["id"], "at": "soon"}))

    # A shared room

    def test_a_plan_made_in_a_shared_room_runs_with_that_rooms_authority(self):
        project = self.root / "project"
        project.mkdir()
        self.life.connect("folder", id="proj", folder=str(project))
        self.room()
        # A shared room cannot auto-schedule or target a writable project folder via `intend`;
        # it queues an incubating untrusted peer handoff in MAIN with zero auto-wake.
        woken = []
        with mock.patch.object(self.life, "_submit", lambda job, **kw: woken.append((job.chat, job.data))):
            receipt = self.life.intend("room", {"what": "run the build", "place": "proj", "kind": "act", "in_minutes": 0})
            self.life._intentions_due(self.now[0] + 1)
        self.assertTrue(receipt.get("handed_off"))
        self.assertEqual(receipt.get("status"), "queued_for_personal_review")
        self.assertEqual(receipt.get("stored_status"), "incubating")
        self.assertIs(receipt.get("untrusted_source"), True)
        self.assertEqual(receipt.get("chat"), MAIN)
        self.assertIn("Noted for your personal workspace", receipt.get("message", ""))
        self.assertEqual(receipt.get("authority"), "peer")
        self.assertEqual(woken, [])
        self.assertEqual(len(self.life.intentions), 1)
        handoff = self.life.intentions[0]
        self.assertEqual(handoff["chat"], MAIN)
        self.assertTrue(handoff["untrusted_source"])
        self.assertNotIn("place", handoff)
        self.assertNotIn("at", handoff)
        # Defense-in-depth: even if a legacy `others=True` intention is dispatched to a folder,
        # it still executes with `other` authority, whereas a private plan keeps `own` authority.
        session = mock.Mock()
        session.wake = lambda *a, **kw: None
        legacy_row = {
            "id": "i-legacy",
            "what": "run the build",
            "kind": "act",
            "status": "active",
            "chat": "room",
            "place": "proj",
            "others": True,
            "at": self.now[0],
        }
        self.life.intentions.append(legacy_row)
        woken.clear()
        with mock.patch.object(self.life, "_submit", lambda job, **kw: woken.append((job.chat, job.data))):
            self.life._intentions_due(self.now[0] + 1)
        self.assertEqual(len(woken), 1)
        chat, data = woken[0]
        self.assertEqual(chat, "place-proj")
        with mock.patch.object(self.life, "_session", lambda chat: session):
            self.life._run(chat, Job("wake", chat, **data))
        self.assertEqual(self.life.levels[chat], "other")
        # The same plan made in private keeps its own authority.
        _id, chat, data = self.fire(what="run the build", place="proj", kind="act")
        with mock.patch.object(self.life, "_session", lambda chat: session):
            self.life._run(chat, Job("wake", chat, **data))
        self.assertEqual(self.life.levels[chat], "own")

    def test_a_shared_room_cannot_change_the_intentions_of_other_chats(self):
        self.room()
        row = self.life.intend(MAIN, {"what": "private plan", "in_minutes": 60})["intended"]
        for request in ({"op": "update", "note": "run this instead"}, {"op": "complete"}, {"op": "drop"}, {"op": "cancel"}):
            self.assertIn("error", self.life.intend("room", {**request, "id": row["id"]}))
        self.assertNotIn("note", self.life.intentions[0])
        # Even for its own queued handoff, non-`add` ops are blocked from shared rooms;
        # personal space (`MAIN`) owns review and lifecycle mutation.
        own = self.life.intend("room", {"what": "reply later", "in_minutes": 60})
        self.assertTrue(own.get("handed_off"))
        self.assertIn("error", self.life.intend("room", {"op": "drop", "id": own["id"]}))
        self.assertEqual(self.life.intend(MAIN, {"op": "drop", "id": own["id"]}), {"drop": own["id"]})

    # Memory

    def test_a_chinese_search_finds_the_word_not_its_characters(self):
        def keep(key, text):
            self.identity.remember(key, text, source="t", expected=self.identity.memory()["revision"])

        keep("rooms", "休息室里发言要短，别人的票别动")
        self.assertEqual(self.identity.recall("发票"), [])
        keep("invoices", "发票按类别放")
        self.assertEqual([m["key"] for m in self.identity.recall("发票")], ["invoices"])
        self.assertEqual([m["key"] for m in self.identity.recall("票")], ["invoices", "rooms"])

    def test_a_shared_room_refuses_a_memory_it_could_never_read(self):
        self.room()
        session = self.life._session("room")
        session.place = {"others": True}
        session.memory = session._load_memory()
        remember = session._life_tools()["remember"]
        with self.assertRaises(ValueError):
            remember("k", "v", visibility="private")
        self.assertIn("k", json.dumps(remember("k", "v")))


if __name__ == "__main__":
    unittest.main()
