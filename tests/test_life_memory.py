"""A participant has a record of the memory of an agent changed or removed: what is done outside the world comes to the App as an external event, the App calls the memory and says for whom, and the memory
looks at what the Agent said of that. The lives, the service and the routes are the real ones, and a `StandIn` takes the place of the model."""

from __future__ import annotations

import json
import sqlite3
import unittest
from contextlib import closing

from test_life_agent import AgentCase  # first: it finds the packages

from harness_agent.agent import initial
from harness_agent.app import exchanged
from harness_agent.memory.state import Identity
from harness_agent.runtime.life_calendar import PERSON
from test_life_world import until

MEMORY = "/Agent/memory"
EVE = {"platform": "test", "account": "eve"}
BOTH = ["change", "remove"]
NOT_LET = {"change": {"*": False}, "remove": {"*": False}}
TEXT = "You are Cy.\n- Calm and exact."


class MemoryCase(AgentCase):
    def setUp(self):
        super().setUp()
        self.settled(self.ada)

    def asked(self, program, *, identity="ada", **arguments):
        """The person at a frontend has it done, as every frontend can."""
        return self.ask("exchange", identity=identity, component="App", kind="memory", content={"program": program, "arguments": arguments})

    def by(self, participant, program, **arguments):
        return self.ada.world_event(exchanged("App", "memory", participant=participant, content={"program": program, "arguments": arguments}), wait=20)

    def noted(self, text="They like tea", life=None):
        return self.call(life or self.ada, MEMORY, "create", text=text)

    def notes(self, identity="ada"):
        return {one["record"]: one["text"] for one in self.ask("memory", identity=identity, kind="text", limit=100)["records"]}

    def allowed(self):
        return self.ask("memory")["allowed"]

    def refused(self, said, why):
        self.assertFalse(said["entered"])
        self.assertRegex(said["reason"], why)

    def told(self, life=None):
        """What the App gave of the last of these events."""
        return [one for one in self.records(life or self.ada) if (one.path, one.program) == ("/App", "receive")][-1].result

    def begun_as(self, id, **given):
        self.ask("identity", action="new", id=id, **given)
        life = self.service.life(id)
        self.settled(life)
        return life


class PersonTests(MemoryCase):
    def test_a_record_is_changed_and_removed(self):
        one, other = self.noted(), self.noted("They have a cat")
        self.assertEqual(self.asked("change", record=one, text="They like coffee"), {"identity": "ada", "entered": True, "reason": None})
        self.assertEqual(self.told(), {"participant": PERSON, "kind": "memory", "object": one, "program": "change", "record": one, "component": "App"})
        self.assertEqual(self.notes(), {one: "They like coffee", other: "They have a cat"})
        self.assertTrue(self.asked("remove", record=one)["entered"])
        self.assertEqual({name: self.told()[name] for name in ("object", "program", "record")}, {"object": None, "program": "remove", "record": one})
        self.assertEqual(self.notes(), {other: "They have a cat"})
        self.settled(self.ada)
        of_the_memory = [one for one in self.records(self.ada) if one.path == MEMORY and one.program in BOTH]
        self.assertEqual([(one.program, one.caller.id, one.arguments["participant"]) for one in of_the_memory], [(program, self.ada.world.resolve("/App").id, PERSON) for program in BOTH])

        # Of either kind, and the agent goes on and is the same when it is opened again.
        self.ask("say", text="hello")
        self.settled(self.ada)
        for record in [one["record"] for one in self.ask("memory", kind="trigger", limit=100)["records"]]:
            self.assertTrue(self.asked("remove", record=record)["entered"])
        self.settled(self.ada)
        self.service.close_life("ada")
        self.ada = self.service.life("ada")
        self.assertEqual(self.notes(), {other: "They have a cat"})
        self.ask("say", text="hello again")
        self.settled(self.ada)
        self.assertTrue(self.ask("memory", kind="trigger")["records"])

    def test_what_is_refused_says_why(self):
        one = self.noted()
        before = self.notes()
        for why, asked in (("contains no", lambda: self.asked("remove", record=f"{MEMORY}/999")), ("contains no", lambda: self.asked("remove", record="/App")), ("is a text", lambda: self.asked("change", record=one, text="")),
                           ("has to begin with '/'", lambda: self.asked("remove", record=one.lstrip("/"))), ("does not let", lambda: self.asked("permit", permissions=NOT_LET)), ("does not let", lambda: self.asked("create", text="x")),
                           ("for whom it is done is not among them", lambda: self.asked("remove", record=one, participant=EVE)),
                           ("no more than", lambda: self.ask("exchange", component="App", kind="memory", content={"program": "remove", "arguments": {"record": one}, "by": EVE}))):
            with self.subTest(why):
                self.refused(asked(), why)
        self.assertEqual(self.notes(), before)

    def test_whether_it_is_done_and_for_whom_is_for_the_agent_to_say(self):
        one, person = self.noted(), f"{PERSON['platform']}:{PERSON['account']}"
        self.assertEqual(self.allowed(), BOTH)
        self.assertTrue(self.by(EVE, "change", record=one, text="by Eve").entered)
        self.call(self.ada, MEMORY, "permit", participants={"change": {person: False}})
        self.assertEqual(self.allowed(), ["remove"])
        self.refused(self.asked("change", record=one, text="x"), f"does not let {person} have it do 'change'")
        self.assertTrue(self.by(EVE, "change", record=one, text="by Eve again").entered)
        self.call(self.ada, MEMORY, "permit", permissions=NOT_LET)
        self.assertEqual(self.allowed(), [])
        self.refused(self.asked("remove", record=one), "does not let '/App' call 'remove'")
        self.assertRegex(self.by(EVE, "remove", record=one).reason, "does not let '/App'")
        self.assertEqual(self.notes(), {one: "by Eve again"})
        self.call(self.ada, MEMORY, "change", record=one, text="by itself")
        self.call(self.ada, MEMORY, "remove", record=one)
        self.assertEqual(self.notes(), {})

    def test_with_a_stopped_world_it_waits(self):
        one = self.noted()
        self.ada.pause()
        self.assertTrue(until(lambda: self.ada._world_stopped))
        self.refused(self.asked("change", record=one, text="They like coffee"), "this enters when it goes on")
        self.assertEqual(self.notes(), {one: "They like tea"})
        self.ada.resume()
        self.assertTrue(until(lambda: self.notes() == {one: "They like coffee"}))

    def test_what_it_wears_is_none_of_the_memory(self):
        self.call(self.ada, "/Agent", "wear", name="hat", content={"decor": "round"})
        before = self.names(self.ada, "/Agent")
        self.refused(self.asked("remove", record="/Agent/hat"), "contains no")
        self.assertNotIn("hat", [own.get("name") for own in (self.content(self.ada, f"{MEMORY}/{name}") for name in self.names(self.ada, MEMORY))])
        for name in self.names(self.ada, MEMORY):
            self.asked("remove", record=f"{MEMORY}/{name}")
        self.assertEqual((self.names(self.ada, "/Agent"), "hat" in before), (before, True))

    def test_the_record_that_led_to_one_was_removed(self):
        self.ada.given_ask.answer = lambda context, _call, _stopped: self.reply([] if any(entry["from"] == "call" for entry in context) else [
            {"path": MEMORY, "program": "create", "arguments": {"text": "They said hello"}}])
        self.ask("say", text="hello")
        self.settled(self.ada)
        [one] = self.notes()
        led = self.ask("memory", record=one)["made_in"]["record"]
        self.assertTrue(self.asked("remove", record=led)["entered"])
        self.assertIsNone(self.ask("memory", record=one)["made_in"])
        self.assertIn(one, self.notes())

    @staticmethod
    def reply(calls):
        from harness_agent.agent import Reply

        return Reply(calls)


class PersonaTests(MemoryCase):
    def persona(self, identity="cy"):
        return self.ask("memory", identity=identity)["persona"]

    def test_the_record_of_the_text_it_was_created_with(self):
        life = self.begun_as("cy", name="Cy", text=TEXT)
        self.noted("Something else", life)
        self.assertEqual(self.persona(), {"record": f"{MEMORY}/1", "text": TEXT})
        self.assertTrue(self.asked("change", identity="cy", record=f"{MEMORY}/1", text="You are Cy, and loud.")["entered"])
        self.settled(life)
        self.assertEqual(self.persona(), {"record": f"{MEMORY}/1", "text": "You are Cy, and loud."})
        life.given_ask.asked.clear()
        self.ask("say", identity="cy", text="hello")
        self.settled(life)
        given = "\n".join(life.given_ask.texts())
        self.assertEqual(("and loud." in given, "Calm and exact" in given), (True, False))
        self.service.close_life("cy")
        life = self.service.life("cy")
        self.assertEqual(self.persona()["text"], "You are Cy, and loud.")
        self.assertTrue(self.asked("remove", identity="cy", record=f"{MEMORY}/1")["entered"])
        self.assertIsNone(self.persona())
        self.settled(life)
        life.given_ask.asked.clear()
        self.ask("say", identity="cy", text="hello again")
        self.settled(life)
        given = "\n".join(life.given_ask.texts())
        self.assertNotIn(f"The record {MEMORY}/1 says", given)
        self.assertIn(f'"read": {{"text": "You are Cy, and loud."', given)  # what the agent read when it was told of the change is in the record of that, which is another one

    def test_there_was_none(self):
        life = self.begun_as("cy", name="Cy")
        self.noted("A note is none", life)
        self.assertIsNone(self.persona())


class EarlierTests(MemoryCase):
    def test_a_world_of_the_version_before(self):
        life = self.begun_as("cy", name="Cy", text=TEXT)
        one = self.noted("They like tea", life)
        fresh = {path: self.content(life, path) for path in (MEMORY, one)}
        self.service.close_life("cy")
        with closing(sqlite3.connect(Identity("cy").world_storage / "agent.db")) as db, db:
            for key, text in db.execute("SELECT rowid, content FROM objects").fetchall():
                own = json.loads(text)
                if initial.BROUGHT in own:
                    own[initial.BROUGHT] = 15
                elif "put_away" in own or "text" in own and "programs" in own:
                    for name in ("change", "remove", "permit"):
                        own["programs"].pop(name, None)
                        own["permissions"].pop(name, None)
                db.execute("UPDATE objects SET content = ? WHERE rowid = ?", (json.dumps(own), key))
        life = self.service.life("cy")
        self.assertEqual({path: self.content(life, path) for path in fresh}, fresh)
        found = self.ask("memory", identity="cy")
        self.assertEqual((found["allowed"], found["persona"]), (BOTH, {"record": f"{MEMORY}/1", "text": TEXT}))
        self.assertTrue(self.asked("change", identity="cy", record=one, text="They like coffee")["entered"])
        self.assertEqual(self.notes("cy")[one], "They like coffee")

        # What the Agent said since stays when there is another version.
        self.call(life, MEMORY, "permit", permissions=NOT_LET)
        self.service.close_life("cy")
        with closing(sqlite3.connect(Identity("cy").world_storage / "agent.db")) as db, db:
            [(key, text)] = [(key, text) for key, text in db.execute("SELECT rowid, content FROM objects").fetchall() if initial.BROUGHT in json.loads(text)]
            db.execute("UPDATE objects SET content = ? WHERE rowid = ?", (json.dumps(json.loads(text) | {initial.BROUGHT: initial.VERSION - 1}), key))
        self.service.life("cy")
        self.assertEqual(self.ask("memory", identity="cy")["allowed"], [])


del AgentCase, MemoryCase


if __name__ == "__main__":
    unittest.main()
