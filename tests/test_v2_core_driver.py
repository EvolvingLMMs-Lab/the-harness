"""The driver of the v2 core (`harness_agent.runtime.core_driver`): the loop of design section 3, mechanics only.

The world, its objects and the quota are real (`SharedWorld`, the App, a Terminal, a browser and a notebook
each, `CognitiveDynamics`); the model is a function that returns a fixed text, so nothing here says anything
about what an agent would do. One test case needs a thing that can look exactly the same twice, which none of
the four does: it uses a small object of its own on a real `SharedSubstrate`. Each test is named after the
property it holds.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import ghost_v2_check  # noqa: E402
import ghost_v2_story  # noqa: E402

from harness_agent.memory import state  # noqa: E402
from harness_agent.places.chats import Chats  # noqa: E402
from harness_agent.places.event_topology import EventTopologyGraph  # noqa: E402
from harness_agent.places.objective_broadcast import ObjectiveBroadcastField  # noqa: E402
from harness_agent.places.world_substrate import (  # noqa: E402
    LOOKED,
    SharedSubstrate,
    WorldEvent,
    WorldObjectSpec,
    WorldReceipt,
    write_follow_up_counts,
)
from harness_agent.runtime.core_driver import NOW, make_driver  # noqa: E402
from harness_agent.runtime.core_world import SharedWorld, owner_chat  # noqa: E402
from harness_agent.tree.dynamics import CognitiveDynamics  # noqa: E402

START = 1_800_000_000.0
# A quota on which one use of the model is felt within seconds, so that a test can wait for the price.
STEEP = {"threshold_gain": 100.0, "capacity_rate": 1.0 / 7200.0}
# One on which the price does not move at all: every want is above it.
FREE = {"threshold_gain": 0.0}


class Clock:
    """The time everything reads: a millisecond passes with every reading, the rest when a test says so."""

    def __init__(self) -> None:
        self.t = START

    def __call__(self) -> float:
        self.t = round(self.t + 0.001, 3)
        return self.t


class Model:
    """Gives the next of its answers, the last one again when there are no more, and keeps what it was given."""

    def __init__(self, *answers) -> None:
        self.answers = list(answers) or ["[]"]
        self.given: list[tuple[str, str, str]] = []

    def __call__(self, system, description, actions):
        self.given.append((system, description, actions))
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, BaseException):
            raise answer
        return answer


def chosen(object_id, action, arguments, references=()):
    return json.dumps([{"object": object_id, "action": action, "arguments": arguments, "references": list(references)}],
                      ensure_ascii=False)


def say(text, chat="main"):
    return chosen("app", "send_message", {"chat_id": chat, "text": text})


class DriverCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.data, self.home = Path(folder.name) / "data", Path(folder.name) / "home"
        self.clock = Clock()
        for patch in (mock.patch.dict(os.environ, {"HARNESS_HOME": str(self.home), "HARNESS_DATA": str(self.data)}),
                      mock.patch("time.time", self.clock)):
            patch.start()
            self.addCleanup(patch.stop)
        self.drivers, self.models, self.dynamics, self.cursors, self.chats = {}, {}, {}, {}, {}

    def shared_world(self) -> SharedWorld:
        self.world = SharedWorld(self.data / "core", commons=None, clock=self.clock)
        self.addCleanup(self.world.close)
        return self.world

    def live(self, name, *answers, only=None, quota=None, soul="") -> None:
        """Put an agent in the world, with every thing of its own or `only` those of some kinds."""
        identity = state.create(name, display=name.title(), soul=soul)
        chats = self.chats[name] = Chats(identity)
        self.addCleanup(chats.close)
        resident = self.world.join(identity, chats)
        objects = {k: o for k, o in resident.objects.items() if only is None or o.spec().kind in only}
        self.dynamics[name] = CognitiveDynamics(path=resident.state_dir / "dynamics.json", **(quota or FREE))
        self.models[name] = Model(*answers)
        self.given = getattr(self, "given", {})
        self.given[name] = {
            "agent_id": name, "name": name.title(), "self_description": soul, "substrate": self.world.substrate,
            "topology": self.world.topology, "field": self.world.field, "objects": objects,
            "dynamics": self.dynamics[name], "model": self.models[name], "state_dir": resident.state_dir / "driver",
            "clock": self.clock}
        self.build(name)

    def build(self, name) -> None:
        if name in self.drivers:
            self.drivers[name].close()  # the end of a process gives up what it holds
        self.drivers[name] = make_driver(**self.given[name])
        self.addCleanup(self.drivers[name].close)
        self.cursors[name] = 0

    def hand_over(self, name="ada") -> None:
        self.world.catch_up()
        for ev in self.world.records_since(self.cursors[name]):
            self.cursors[name] = ev.seq
            self.drivers[name].on_record(ev)

    def turn(self, name="ada") -> bool:
        """What `CoreLife.look` does: the new records, then the driver's moment when it has come."""
        self.hand_over(name)
        due, now = self.drivers[name].due(), self.clock()
        if due is None or due > now:
            return False
        self.world.refresh(now)
        with contextlib.redirect_stderr(io.StringIO()):
            self.drivers[name].on_due(now)
        return True

    def log(self, file, name="ada", op=None):
        found = ghost_v2_check.rows(self.data / "core" / "agents" / name / "driver" / file)
        return [row for row in found if op is None or row["op"] == op]

    def evaluations(self, name="ada"):
        return self.log("drive-evaluations.jsonl", name)

    def row(self, thing, name="ada", at=-1):
        return next(row for row in self.evaluations(name)[at]["table"] if row["thing"] == thing)

    def owner_says(self, text, to="ada"):
        return self.world.app.ingest_incoming_message(sender_id="owner", text=text, participants=["owner", to])

    def warm(self) -> None:
        """Something left in the App has been answered before. Without that the App's follow-up reading is 0
        from the first thing an agent leaves there on, and with it how much every agent wants to go there."""
        posted = self.world.substrate.invoke_object("cy", "app", "publish_moment", {"text": "an old post"},
                                                    caused_by={"kind": "wake", "ref_id": "cy"})
        self.world.app.ingest_incoming_moment_response(sender_id="owner", moment_id=posted.data["moment_id"])

    def records(self, **wanted):
        return [ev for ev in self.world.substrate.events_since(0)
                if all(getattr(ev, k) == v for k, v in wanted.items())]


class TheLoop(DriverCase):
    def test_nothing_happens_without_a_trigger(self) -> None:
        self.shared_world()
        self.live("ada", only={"app"}, quota=STEEP)
        self.turn()
        self.clock.t += 60  # the price of the one use has gone up
        self.turn()
        self.assertEqual(self.evaluations()[-1]["decision"], "nothing")
        self.assertFalse(self.turn())
        records, evaluated, asked = len(self.records()), len(self.evaluations()), len(self.models["ada"].given)
        for _ in range(5):
            self.clock.t += 1
            self.drivers["ada"].on_due(self.clock())  # called although nothing is due
        self.assertEqual((len(self.records()), len(self.evaluations()), len(self.models["ada"].given)),
                         (records, evaluated, asked))

    def test_an_owners_message_leads_to_one_evaluation_which_sees_it_and_answers_as_that_burst(self) -> None:
        self.shared_world()
        self.live("ada", say("hello yourself"), only={"app"})
        self.live("bo", only={"app"})
        self.owner_says("the blue door is open", to="bo")
        arrived = self.owner_says("hello ada")
        self.assertTrue(self.turn())
        self.assertEqual([e["trigger"] for e in self.evaluations()], [{"kind": "record", "position": arrived.seq}])
        ((_, description, _),) = self.models["ada"].given
        self.assertIn("hello ada", description)
        self.assertNotIn("blue door", description)
        self.assertNotIn(owner_chat("bo"), description)
        (looked,) = self.log("bursts.jsonl", op="looked")
        self.assertEqual((looked["drawn_by"], looked["present"]), (arrived.seq, ["owner"]))
        (reply,) = self.records(actor_id="ada", action="send_message")
        self.assertEqual(reply.caused_by, {"kind": "wake", "ref_id": looked["burst"]})
        self.assertEqual(reply.payload["data"]["text"], "hello yourself")
        self.assertFalse(self.drivers["ada"]._drive.decided < arrived.seq)
        self.assertEqual([e["trigger"]["position"] for e in self.evaluations()].count(arrived.seq), 1)

    def test_a_thought_is_in_the_log_before_what_it_leads_to(self) -> None:
        self.shared_world()
        self.live("ada", say("hi"), only={"app"})
        self.owner_says("hello")
        seen = []
        real = self.world.substrate.invoke_object

        def invoke(*args, **given):
            seen.append(([t["burst"] for t in self.log("thoughts.jsonl")], given["caused_by"]["ref_id"]))
            return real(*args, **given)

        with mock.patch.object(self.world.substrate, "invoke_object", invoke):
            self.turn()
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][0], [seen[0][1]])

    def test_a_reply_that_is_continued_raises_the_thing_and_one_nobody_continues_lowers_it(self) -> None:
        self.shared_world()
        self.warm()
        self.live("ada", say("first"), "[]", only={"app"})
        self.owner_says("hello")
        self.turn()
        self.clock.t += 10
        self.turn()
        waiting = self.row("app")
        self.assertEqual((waiting["pending"], waiting["shuang"]), (1, 0))
        self.clock.t += 10
        answer = self.owner_says("go on")
        self.turn()
        settled = [row for row in self.log("settlements.jsonl") if row["after"] == "shuang"]
        self.assertEqual([(row["by"], row["ref_id"]) for row in settled], [("event", answer.event_id)])
        raised = self.row("app")
        self.assertEqual(raised["shuang"], 1)
        self.assertGreater(raised["want"], waiting["want"])
        # The next one is left alone for longer than any answer there ever took.
        self.models["ada"].answers = [say("second"), "[]"]
        self.turn()
        self.clock.t += 600
        self.world.app.ingest_incoming_moment(sender_id="owner", text="a sunset")
        self.turn()  # the next burst: the one that wrote it is over
        self.turn()
        second = next(row["thought"] for row in self.log("uses.jsonl", op="answered") if "second" in row["raw"])
        self.assertIn(second, {row["thought_id"] for row in self.log("settlements.jsonl") if row["after"] == "not_shuang"})
        lowered = self.row("app")
        self.assertGreater(lowered["not_shuang"], raised["not_shuang"])
        self.assertLess(lowered["p_used"], raised["p_used"])

    def test_an_empty_or_rejected_answer_does_nothing_and_is_logged(self) -> None:
        self.shared_world()
        self.live("ada", "[]", "I would rather say hello.", chosen("app", "no_such_action", {}), only={"app"})
        for _ in range(3):
            self.turn()
        self.assertEqual([ev.kind for ev in self.records(actor_id="ada")], [LOOKED] * 3)
        rows = self.log("uses.jsonl", op="answered")
        self.assertEqual([row["raw"] for row in rows[:2]], ["[]", "I would rather say hello."])
        self.assertEqual([row["accepted"] for row in rows], [[], [], []])
        self.assertEqual([(row["rejection"] or {}).get("reason") for row in rows], [None, "unparseable", "not_offered"])

    def test_a_failing_model_does_nothing_is_logged_and_was_a_use(self) -> None:
        self.shared_world()
        self.live("ada", RuntimeError("no answer"), only={"app"})
        dynamics = self.dynamics["ada"]
        with mock.patch.object(dynamics, "record_wake", wraps=dynamics.record_wake) as told:
            self.turn()
        self.assertEqual([ev.kind for ev in self.records(actor_id="ada")], [LOOKED])
        self.assertEqual([row["error"] for row in self.log("uses.jsonl", op="failed")], ["RuntimeError: no answer"])
        self.assertEqual(told.call_count, 1)
        self.assertEqual(self.drivers["ada"]._state.history("app").pending, 1)

    def test_an_answer_the_records_have_no_form_for_does_nothing(self) -> None:
        self.shared_world()
        self.live("ada", '[{"object": "app", "action": "send_message", "arguments": {"text": "\\ud800"}, "references": []}]',
                  only={"app"})
        self.turn()
        self.assertEqual([ev.kind for ev in self.records(actor_id="ada")], [LOOKED])
        self.assertEqual(self.log("uses.jsonl", op="answered")[0]["rejection"]["reason"], "wrong_arguments")

    def test_one_use_is_told_to_the_quota_once_and_the_price_goes_up(self) -> None:
        self.shared_world()
        self.live("ada", say("one"), only={"app"}, quota=STEEP)
        dynamics = self.dynamics["ada"]
        self.owner_says("hello")
        with mock.patch.object(dynamics, "record_wake", wraps=dynamics.record_wake) as told:
            self.turn()
        self.assertEqual([call.kwargs["woke"] for call in told.call_args_list], [True])
        self.assertGreater(dynamics.shadow_price(self.clock() + 30), dynamics.shadow_price(START + 1))

    def test_above_every_want_it_does_nothing_until_the_computed_moment_and_is_then_evaluated_once(self) -> None:
        self.shared_world()
        self.live("ada", only={"app"}, quota=STEEP)
        self.turn()
        self.clock.t += 60
        self.turn()
        last, driver = self.evaluations()[-1], self.drivers["ada"]
        self.assertEqual(last["decision"], "nothing")
        self.assertGreater(last["price"], last["table"][0]["want"])
        moment = driver.due()
        self.assertAlmostEqual(moment, last["next_look"], places=3)
        self.clock.t = round(moment - 1, 3)
        self.assertFalse(self.turn())
        self.clock.t = round(moment + 0.01, 3)
        with mock.patch.object(driver, "_visit") as went:  # what it does then is not the matter here
            self.assertTrue(self.turn())
            self.assertFalse(self.turn())
        self.assertEqual(went.call_count, 1)
        self.assertEqual(self.evaluations()[-1]["trigger"]["kind"], "price")
        self.assertEqual(len(self.evaluations()), 3)

    def test_what_an_object_refuses_is_a_result_the_agent_can_read(self) -> None:
        self.shared_world()
        self.warm()
        self.live("ada", say("hi", "dm:owner:nobody"), "[]", only={"app"})
        self.turn()
        (refused,) = self.records(actor_id="ada", action="send_message")
        self.assertEqual((refused.payload["ok"], refused.vis), (False, ("ada",)))
        self.turn()
        self.assertIn(refused.payload["error"], self.models["ada"].given[1][1])
        self.assertEqual(self.log("bursts.jsonl", op="did")[0]["refused"], refused.payload["error"])


class WhatIsInFrontOfIt(DriverCase):
    def test_two_private_conversations_are_never_in_one_description_and_none_is_lost(self) -> None:
        self.shared_world()
        self.warm()
        self.live("ada", only={"app"})
        self.live("bo", only={"app"})
        self.turn()  # what is public and old
        self.owner_says("the owner's secret")
        self.world.substrate.invoke_object("bo", "app", "send_message", {"peer_id": "ada", "text": "what bo knows"},
                                           caused_by={"kind": "wake", "ref_id": "w"})
        self.turn()
        self.assertEqual(self.row("app")["changes"], 2)
        self.turn()
        self.assertEqual(self.row("app")["changes"], 1)  # what could not be said in front of the owner waits
        _, first, second = (given[1] for given in self.models["ada"].given)
        self.assertIn("the owner's secret", first)
        self.assertNotIn("what bo knows", first)
        self.assertIn("what bo knows", second)
        self.assertNotIn("the owner's secret", second)
        self.turn()
        self.assertEqual(self.row("app")["changes"], 0)

    def test_another_conversation_with_the_same_person_is_another_conversation(self) -> None:
        self.shared_world()
        self.live("ada", only={"app"})
        self.chats["ada"].ensure("side", kind="new", title="side")
        self.owner_says("in the main one")
        self.world.app.ingest_incoming_message(sender_id="owner", text="on the side", chat_id="side",
                                               participants=["owner", "ada"])
        self.turn()
        self.turn()
        first, second = (given[1] for given in self.models["ada"].given)
        self.assertIn("in the main one", first)
        self.assertNotIn("on the side", first)
        self.assertIn("on the side", second)
        self.assertNotIn("in the main one", second)
        self.assertEqual([v.offending for v in ghost_v2_check.check(self.data)], [[]] * 5)

    def test_what_everyone_can_see_is_shown_beside_a_private_conversation(self) -> None:
        self.shared_world()
        self.live("ada", only={"app"})
        self.world.app.ingest_incoming_moment(sender_id="owner", text="a sunset")
        self.owner_says("did you see it?")
        self.turn()
        self.assertEqual(self.log("bursts.jsonl", op="looked")[0]["present"], ["owner"])
        self.assertIn("a sunset", self.models["ada"].given[0][1])
        self.assertIn("did you see it?", self.models["ada"].given[0][1])

    def test_what_waits_for_an_answer_brings_its_conversation_with_it(self) -> None:
        self.shared_world()
        self.warm()
        self.live("ada", "[]", say("my reply"), "[]", only={"app"})
        self.turn()
        self.owner_says("hello")
        self.turn()
        self.turn()
        self.assertIn("my reply", self.models["ada"].given[2][1])
        self.assertEqual([row["present"] for row in self.log("bursts.jsonl", op="looked")], [[], ["owner"], ["owner"]])

    def test_a_public_post_does_not_show_the_name_of_a_private_conversation(self) -> None:
        self.shared_world()
        self.warm()
        self.live("ada", only={"app"})
        self.live("bo", only={"app"})
        self.world.substrate.invoke_object("ada", "app", "publish_moment", {"text": "a map"},
                                           caused_by={"kind": "wake", "ref_id": "w"})
        self.world.refresh(self.clock())
        near = [n.node_id for n in self.world.topology.expose_neighbors("app", 50, vis_filter="bo")]
        self.assertNotIn(f"chat:{owner_chat('ada')}", near)
        self.turn("bo")
        self.assertIn("a map", self.models["bo"].given[0][1])
        self.assertNotIn(owner_chat("ada"), self.models["bo"].given[0][1])

    def test_what_came_of_its_own_actions_is_in_front_of_it_the_next_time(self) -> None:
        self.shared_world()
        self.live("ada", chosen("terminal:ada", "read_file", {"path": "a.txt"}), "[]", only={"terminal"})
        (self.world.substrate.space_of("ada") / "a.txt").write_text("first line", encoding="utf-8")
        self.turn()
        self.turn()
        self.assertIn("text: first line", self.models["ada"].given[1][1])


class Restart(DriverCase):
    class Stopped(BaseException):
        """The process ends here."""

    def test_stopped_between_a_thought_and_its_actions_it_goes_on_without_doing_anything_twice(self) -> None:
        self.shared_world()
        self.warm()
        self.live("ada", self.Stopped(), only={"app"})
        self.owner_says("hello")
        with self.assertRaises(self.Stopped):
            self.turn()
        (thought,) = self.log("thoughts.jsonl")
        self.assertEqual([row["op"] for row in self.log("uses.jsonl")], ["asked"])
        with open(self.data / "core" / "agents" / "ada" / "driver" / "uses.jsonl", "ab") as fh:
            fh.write(b'{"op": "answ')  # a line the stop cut off
        self.models["ada"].answers = [say("hi"), "[]"]
        self.build("ada")
        while len(self.log("thoughts.jsonl")) < 3:
            self.assertTrue(self.turn())
        self.assertEqual(len(self.records(actor_id="ada", action="send_message")), 1)
        settled = {row["thought_id"]: row["after"] for row in self.log("settlements.jsonl")}
        self.assertEqual(settled[thought["thought_id"]], "not_shuang")
        self.assertEqual(self.row("app")["visits"], len(self.log("bursts.jsonl", op="looked")) - 1)  # but the last
        self.assertEqual([v.offending for v in ghost_v2_check.check(self.data)], [[]] * 5)

    def test_a_stop_before_the_drive_was_told_is_made_up_for(self) -> None:
        self.shared_world()
        self.live("ada", say("hi"), only={"app"})
        self.owner_says("hello")
        with mock.patch("harness_agent.tree.subjective_drive.DriveState.record_thought_needed", side_effect=self.Stopped), \
                self.assertRaises(self.Stopped):
            self.turn()
        self.build("ada")
        (thought,) = self.log("thoughts.jsonl")
        self.assertEqual(self.drivers["ada"]._state.thought_state(thought["thought_id"]), "pending")
        self.assertTrue(self.turn())

    def test_what_happened_while_it_was_away_is_new_to_it(self) -> None:
        self.shared_world()
        self.live("ada", only={"app"}, quota=STEEP)
        self.turn()
        self.clock.t += 60
        self.turn()
        self.owner_says("while you were out")
        self.build("ada")
        self.assertEqual(self.drivers["ada"].due(), NOW)
        self.assertEqual(self.evaluations()[-1]["decision"], "nothing")


class TwoInOneWorld(DriverCase):
    def test_the_same_readings_and_different_tables_after_different_histories(self) -> None:
        self.shared_world()
        self.live("ada", say("hi"), "[]", only={"app"})
        self.live("bo", only={"app"})
        self.owner_says("hello")
        self.turn("ada")
        self.owner_says("and?")
        now = self.clock()
        self.world.refresh(now)
        for name in ("ada", "bo"):
            self.hand_over(name)
            self.drivers[name].on_due(now)
        ada, bo = self.row("app", "ada"), self.row("app", "bo")
        for reading in ("h_exo", "empowerment", "writes", "followed"):
            self.assertEqual(ada[reading], bo[reading], reading)
        self.assertEqual((ada["shuang"], bo["shuang"]), (1, 0))
        self.assertNotEqual(ada["visits"], bo["visits"])

    def test_the_notebook_is_one_of_four_things_and_nobody_elses(self) -> None:
        self.shared_world()
        note = chosen("notebook:ada", "leave_note", {"text": "only mine", "target_ids": ["a.txt"]})
        self.live("ada", note, only={"notebook"})
        self.live("bo")
        self.assertEqual({o.spec().kind for o in self.given["bo"]["objects"].values()},
                         {"app", "browser", "terminal", "notebook"})
        self.turn("ada")
        self.assertEqual(self.world.substrate.get_object("notebook:ada").view("ada")["notes"][0]["first_line"], "only mine")
        for _ in range(4):
            self.turn("bo")
        looked = {row["thing"] for row in self.log("bursts.jsonl", "bo", op="looked")}
        self.assertEqual(looked, set(self.given["bo"]["objects"]))
        self.assertNotIn("only mine", json.dumps(self.models["bo"].given))
        self.assertNotIn("notebook:ada", json.dumps(self.models["bo"].given))
        with self.assertRaises(PermissionError):
            self.world.substrate.look("bo", "notebook:ada", caused_by={"kind": "wake", "ref_id": "w"})


class Tray:
    """A thing that looks the same whatever was put in it; what is put in is put where others put theirs."""

    def __init__(self, oid: str, clock: Clock) -> None:
        self.oid, self.put, self.clock, self.keeps = oid, 0, clock, True

    def spec(self) -> WorldObjectSpec:
        return WorldObjectSpec(self.oid, "tray", 2, 0, 1)

    def view(self, actor_id: str) -> dict:
        return {"made_of": "wood"}

    def declared_actions(self, actor_id: str) -> list[dict]:
        return [{"action": "put", "description": "Leaves a thing in the tray.",
                 "parameters": {"type": "object", "properties": {"text": {"type": "string"}}}}]

    def invoke(self, actor_id, action, args) -> WorldReceipt:
        self.put += 1
        thing = f"{self.oid}/{self.put}"
        return WorldReceipt(True, self.oid, action, action, f"d{self.put}", self.clock(), artifacts=(thing,),
                            data={"id": thing, "text": args["text"], "wrote": [thing], "wrote_in": self.oid} if self.keeps else {})



class WithoutTheModel(DriverCase):
    def setUp(self) -> None:
        super().setUp()
        root = self.data / "core"
        self.substrate = SharedSubstrate(root / "space", persist_dir=root / "world", clock=self.clock)
        topology, field = EventTopologyGraph(substrate=self.substrate, clock=self.clock), ObjectiveBroadcastField()
        self.trays = {oid: Tray(oid, self.clock) for oid in ("tray:1", "tray:2")}
        for tray in self.trays.values():
            self.substrate.register_object(tray)
            field.register_prior(tray.spec())
        self.substrate.subscribe(topology.ingest_event)
        self.model = Model(chosen("tray:1", "put", {"text": "a leaf"}), "[]")
        self.driver = make_driver(
            agent_id="ada", name="Ada", self_description="", substrate=self.substrate, topology=topology, field=field,
            objects={"tray:1": self.trays["tray:1"]}, dynamics=CognitiveDynamics(**FREE), model=self.model,
            state_dir=root / "agents" / "ada" / "driver", clock=self.clock)
        self.addCleanup(self.driver.close)
        self.substrate.subscribe(self.driver.on_record)
        self.field, self.topology = field, topology
        # What is put there gets answered: see `warm`.
        self.cy_puts()
        self.substrate.invoke_object("dee", "tray:1", "put", {"text": "a shell"}, caused_by={"kind": "wake", "ref_id": "dee"})

    def turn(self, name="ada") -> bool:
        due, now = self.driver.due(), self.clock()
        if due is None or due > now:
            return False
        for thing, counts in write_follow_up_counts(self.substrate.events_since(0)).items():
            self.field.set_write_counts(thing, *counts)
        self.field.diffuse(self.topology, t=now)
        self.driver.on_due(now)
        return True

    def arrives(self, thing):
        self.substrate.emit_event(WorldEvent(seq=0, ts=self.clock(), kind="object.exogenous", actor_id="", source_id=thing,
                                             outcome_key="x", caused_by={"kind": "exogenous", "ref_id": "x"}))

    def cy_puts(self):
        self.substrate.invoke_object("cy", "tray:1", "put", {"text": "a stone"}, caused_by={"kind": "wake", "ref_id": f"cy{self.clock()}"})

    def puts(self):
        return [ev for ev in self.substrate.events_since(0) if ev.actor_id == "ada" and ev.action == "put"]

    def learn(self) -> None:
        """Cy puts something, Ada answers it with a thought, and Cy goes on: the thought was 爽."""
        self.cy_puts()
        self.turn()
        self.clock.t += 10
        self.cy_puts()

    def test_a_stored_way_is_performed_in_the_same_situation_and_the_model_is_not_used(self) -> None:
        self.learn()
        asked = len(self.model.given)
        self.assertEqual(asked, 1)
        self.assertTrue(self.turn())
        self.assertEqual(len(self.model.given), asked)
        self.assertEqual([ev.payload["args"] for ev in self.puts()], [{"text": "a leaf"}] * 2)
        (replay,) = self.log("replays.jsonl", op="replayed")
        self.assertEqual(self.puts()[1].caused_by["ref_id"], replay["burst"])
        self.assertEqual(replay["way"], self.log("thoughts.jsonl")[0]["thought_id"])
        self.assertEqual(len(self.log("thoughts.jsonl")), 1)  # it is no use of the model
        history = self.driver._state.history("tray:1")
        self.assertEqual((history.visits, history.needed), (2, 1))

    def test_its_own_doing_is_no_situation_to_repeat_itself_in(self) -> None:
        self.learn()
        self.turn()
        for _ in range(3):
            self.turn()  # set off by what it did itself
        self.assertEqual(len(self.log("replays.jsonl", op="replayed")), 1)
        self.assertEqual(len(self.puts()), 2)

    def test_a_way_whose_replay_is_given_up_is_retired_and_the_model_is_needed_again(self) -> None:
        self.learn()
        self.turn()
        self.clock.t += 600  # longer than anything put there ever waited
        self.arrives("tray:2")
        self.turn()  # a later burst: the one that replayed is over
        self.arrives("tray:2")
        self.turn()
        (settled,) = self.log("replays.jsonl", op="settled")
        self.assertEqual((settled["state"], settled["retired"]), ("not_shuang", True))
        asked = len(self.model.given)
        self.cy_puts()
        self.turn()
        self.assertEqual(len(self.model.given), asked + 1)
        self.assertEqual(len(self.log("replays.jsonl", op="replayed")), 1)

    def test_a_replay_that_left_nothing_has_nothing_to_be_given_up_and_keeps_its_way(self) -> None:
        self.learn()
        self.trays["tray:1"].keeps = False
        self.turn()
        self.clock.t += 600
        for _ in range(2):
            self.arrives("tray:2")
            self.turn()
        self.assertEqual(self.log("replays.jsonl", op="settled"), [])
        self.assertTrue(self.driver._ways.ways()[0].active)

    def test_a_way_that_could_not_be_written_is_told_again_and_kept(self) -> None:
        self.learn()
        with mock.patch("harness_agent.memory.learned_ways.open", side_effect=OSError("disk"), create=True), \
                self.assertRaises(OSError):
            self.turn()
        self.assertTrue(self.turn())
        self.assertEqual(len(self.log("replays.jsonl", op="replayed")), 1)

    def test_a_replay_that_is_followed_keeps_its_way(self) -> None:
        self.learn()
        self.turn()
        self.clock.t += 5
        self.cy_puts()
        self.turn()
        self.assertEqual([row["state"] for row in self.log("replays.jsonl", op="settled")], ["shuang"])
        self.assertEqual(len(self.log("replays.jsonl", op="replayed")), 2)
        self.assertEqual([v.offending for v in ghost_v2_check.check(self.data)], [[]] * 5)
        self.assertIn("照存下的做法做", self.story())

    def story(self) -> str:
        logs = ghost_v2_check.read_logs(self.data)
        return "\n".join(line for logged in logs.agents for line in ghost_v2_story.tell(logs, logged))


class TheLogsAreRead(DriverCase):
    def lived(self) -> None:
        """Two agents, the owner, a private conversation each, and a use of the model settled either way."""
        self.shared_world()
        self.live("ada", say("hello owner"), "[]", quota=STEEP)
        self.live("bo", say("bo speaking"), "[]", only={"app"})
        self.owner_says("a question for ada")
        self.owner_says("the blue door is open", to="bo")
        for name in ("ada", "bo", "ada"):
            self.turn(name)
        self.owner_says("thank you ada")
        for _ in range(4):
            self.clock.t += 5
            for name in ("ada", "bo"):
                self.turn(name)
        self.clock.t = self.drivers["ada"].due() + 1
        for _ in range(3):
            self.turn("ada")
        (self.data / "core" / "agents" / "ada" / "limits.jsonl").write_text(
            json.dumps({"ts": START, "daily_budget": 0.0, "daily_calls": 50, "reserve": 0.0}) + "\n", encoding="utf-8")

    def verdicts(self):
        return [verdict.offending for verdict in ghost_v2_check.check(self.data)]

    def change(self, path, where, change) -> None:
        """Rewrite the first row of a log that `where` picks."""
        full = self.data / "core" / path
        rows = ghost_v2_check.rows(full)
        row = next(row for row in rows if where(row))
        change(row)
        full.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")

    def test_the_checker_passes_and_fails_on_every_rule_that_is_broken(self) -> None:
        self.lived()
        self.assertEqual(self.verdicts(), [[]] * 5)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(ghost_v2_check.main([str(self.data)]), 0)
        self.assertEqual(out.getvalue().count(" pass "), 5)

        driver = "agents/ada/driver"

        def mine(row):
            return row["actor_id"] == "ada" and row["kind"] == "object.invoked"

        def asked(row):
            return row["op"] == "asked"

        def in_first_action(text):
            def change(row):
                actions = json.loads(row["actions"])
                actions[0]["description"] = text
                row["actions"] = json.dumps(actions)
            return change

        cases = [
            (1, "world/events.jsonl", mine, lambda r: r.update(caused_by=None)),
            (1, "world/events.jsonl", mine, lambda r: r.update(caused_by={"kind": "wake", "ref_id": "made-up"})),
            (1, f"{driver}/drive-evaluations.jsonl", lambda r: r["decision"] == "go", lambda r: r.update(decision="nothing")),
            (2, "world/events.jsonl", mine,
             lambda r: r.update(caused_by={"kind": "timer", "ref_id": "t", "created_by": "host"})),
            (2, f"{driver}/drive-evaluations.jsonl", lambda r: True, lambda r: r.update(trigger={"kind": "clock"})),
            (2, f"{driver}/drive-evaluations.jsonl", lambda r: r["number"] == 2, lambda r: r["trigger"].update(position=1)),
            (2, f"{driver}/drive-evaluations.jsonl", lambda r: r["trigger"]["kind"] == "price", lambda r: r.update(price=9.0)),
            (3, f"{driver}/uses.jsonl", asked, lambda r: r.update(system=r["system"] + " You should greet people.")),
            (3, f"{driver}/uses.jsonl", asked, in_first_action("Say something every hour.")),
            (4, f"{driver}/uses.jsonl", asked, lambda r: r.update(description=r["description"] + "\nthe blue door is open")),
            (4, f"{driver}/uses.jsonl", asked, lambda r: r.update(description=r["description"] + f"\n- chat:{owner_chat('bo')}")),
            (4, f"{driver}/uses.jsonl", asked, lambda r: r.update(present=[])),
            (4, f"{driver}/uses.jsonl", asked, lambda r: r["arrived"].append(
                next(ev.seq for ev in self.records() if ev.payload.get("text") == "the blue door is open"))),
            (5, "agents/ada/limits.jsonl", lambda r: True, lambda r: r.update(daily_calls=1)),
        ]
        for rule, path, where, change in cases:
            with self.subTest(rule=rule, path=path):
                full = self.data / "core" / path
                kept = full.read_bytes()
                self.change(path, where, change)
                self.assertTrue(self.verdicts()[rule - 1])
                with contextlib.redirect_stdout(io.StringIO()) as printed:
                    self.assertEqual(ghost_v2_check.main([str(self.data)]), 1)
                self.assertIn(f"{rule}. fail", printed.getvalue())
                full.write_bytes(kept)
        self.assertEqual(self.verdicts(), [[]] * 5)

    def test_the_checker_counts_what_the_model_cost(self) -> None:
        self.lived()
        calls = self.data / "core" / "model" / "calls.jsonl"
        calls.write_text(json.dumps({"time": START + 5, "agent": "ada", "cost_usd": 0.4}) + "\n", encoding="utf-8")
        self.assertEqual(self.verdicts(), [[]] * 5)
        self.change("agents/ada/limits.jsonl", lambda r: True, lambda r: r.update(daily_budget=0.3))
        self.assertIn("$0.4000", self.verdicts()[4][0])

    def test_the_story_tells_every_evaluation_and_every_settlement(self) -> None:
        self.lived()
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            ghost_v2_story.main([str(self.data), "ada"])
        told = printed.getvalue()
        self.assertEqual(told.count("次评估。起因"), len(self.evaluations()))
        self.assertEqual(told.count("次想结算为"), len(self.log("settlements.jsonl")))
        for words in ("== ada ==", "a question for ada", "hello owner", "结算为爽", "结算为不爽", "价钱降到了", "没有去"):
            self.assertIn(words, told)
        self.assertNotIn("== bo ==", told)
        with self.assertRaises(SystemExit):
            ghost_v2_story.main([str(self.data), "nobody"])


class WhatARecordSays(DriverCase):
    def test_a_look_carries_the_key_an_action_then_would_and_moves_no_reading(self) -> None:
        self.shared_world()
        self.live("ada", only={"app"})
        self.world.refresh(self.clock())
        before = self.world.field.to_dict()["objects"]
        view, look = self.world.substrate.look("ada", "app", caused_by={"kind": "wake", "ref_id": "w"})
        self.world.refresh(self.clock())
        self.assertEqual(self.world.field.to_dict()["objects"], before)
        self.assertEqual((look.kind, look.vis, look.actor_id), (LOOKED, ("ada",), "ada"))
        self.assertEqual(view, json.loads(json.dumps(self.world.app.view("ada"))))
        self.world.substrate.invoke_object("ada", "app", "set_presence", {"presence_text": "here"},
                                           caused_by={"kind": "wake", "ref_id": "w"})
        self.assertEqual(self.records(actor_id="ada")[-1].prev_state_key, look.prev_state_key)

    def test_a_record_nobody_named_the_sender_of_came_from_no_party(self) -> None:
        from harness_agent.places.world_substrate import who_did

        def record(seq, **given):
            return WorldEvent(seq=seq, ts=float(seq), kind="object.exogenous", source_id="s", event_id=f"e{seq}", **given)

        outside = {"kind": "exogenous", "ref_id": "x"}
        events = [record(1, actor_id="", caused_by=outside, payload={"sender_id": "owner"}),
                  record(2, actor_id="", caused_by=outside),
                  record(3, actor_id="ada"),
                  record(4, actor_id="", caused_by={"kind": "event", "ref_id": "e3"}),
                  record(5, actor_id=""),
                  record(6, actor_id="", caused_by={"kind": "event", "ref_id": "e1"})]
        self.assertEqual(who_did(events), {"e1": "owner", "e2": None, "e3": "ada", "e4": "ada", "e5": "", "e6": "owner"})


if __name__ == "__main__":
    unittest.main()
