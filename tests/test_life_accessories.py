"""What an agent wears, its look and its accessories, are objects that it contains: they come with its beginning, by its own programs, and as gifts of the person, who can put them on it if it lets
that; and its picture is drawn from them alone."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import struct
import unittest
import zlib
from contextlib import redirect_stdout

import test_life_agent  # noqa: F401  (the paths of the packages)
from earlier_agent import before_consent, only_accessories
from harness.sdk import Problem
from harness_agent.agent import accessories, initial
from harness_agent.app import exchanged
from harness_agent.identity import look, take
from harness_agent.memory import state
from harness_agent.memory.state import Identity
from harness_agent.runtime.life_calendar import PERSON
from harness_agent.world import WorldError
from harness_avatar import MountSpec, SkinMountState, create_iris_skin, mint_asset, mount_asset
from test_life_chat import PERSON_THERE, TalkCase
from test_life_world import until

MADE_OF = ["behavior_tree", "blackboard", "memory"]
LOOK = ["hair", "clothes", "face", "eyes"]
EVE = {"platform": "test", "account": "eve"}
ADA = {"hair": "quiff", "wear": "school", "face": "base", "eyes": "base", "decor": "music"}
PLAIN = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


def picture(decor, colors=None, **look):
    """A PNG as the page where an agent is dressed saves it, with what is worn there."""
    chosen, seeds = {"hair": "bob", "bangs": "bowl", "wear": "tee", "face": "base", "eyes": "base"} | look, {"seed": look.get("seed", "abc"), "birthSeed": "5" * 64, "template": -1}
    return worn_as([{"hair": chosen["hair"], "bangs": chosen["bangs"], "colors": {"main": "#101010"}} | seeds, *({field: chosen[field]} | seeds for field in ("wear", "face", "eyes")),
                    *({"decor": one, "colors": {part: color for part, color in (colors or {}).items() if part in accessories.parts("decor", one)}} for one in decor)])


def worn_as(value):
    """A PNG with this in the chunk where what is worn is."""
    data = json.dumps(value).encode()
    return PLAIN[:-12] + struct.pack(">I", len(data)) + b"gbRC" + data + struct.pack(">I", zlib.crc32(b"gbRC" + data)) + PLAIN[-12:]


def decor(png):
    return [one["content"]["decor"] for one in look.worn_with(png) if "decor" in one["content"]]


def without_a_look(name):
    """An identity whose look has these by its id."""
    return next(id for id in (f"one-{number}" for number in range(1000)) if name in [one["name"] for one in look.born_with(id)])


class AccessoryCase(TalkCase):
    def worn(self, life):
        return {name: self.content(life, f"/Agent/{name}") for name in self.names(life, "/Agent") if name not in MADE_OF}

    def accessories(self, life):
        """All that it wears but for its look."""
        return [name for name in self.worn(life) if name not in LOOK]

    def row(self, id="ada"):
        return next(row for row in self.ask("identities") if row["id"] == id)

    def shown(self, id="ada"):
        """What a frontend has for the picture."""
        return self.row(id)["accessories"]

    def new(self, id, **given):
        state.create(id, **given)
        life = self.service.life(id)
        self.settled(life)
        return life

    def pictured(self, id, *names):
        """The picture is drawn with these accessories before long."""
        def there():
            return [one["name"] for one in self.shown(id) if one["name"] not in LOOK]

        until(lambda: there() == list(names), 10)
        self.assertEqual(there(), list(names))

    def gives(self, life, participant=PERSON_THERE, **what):
        """A participant gives the Agent something, as an event. Gives the last of what the App told of it."""
        self.assertTrue(life.world_event(exchanged("App", "accessories", participant=participant, content=what), wait=20).entered)
        self.settled(life)
        return [one for one in self.records(life) if (one.path, one.program) == ("/App", "receive")][-1].result

    def restarted(self, life):
        self.service.close_life(life.identity.id)
        life = self.service.life(life.identity.id)
        self.settled(life)
        return life


class BeginningTests(AccessoryCase):
    def test_a_new_agent_begins_with_what_was_chosen(self):
        self.ask("identity", action="new", id="cy", avatar_png_b64=base64.b64encode(picture(["round"], {"round": "#336699"}, wear="robe", face="slim", eyes="p1")).decode())
        cy = self.service.life("cy")
        self.settled(cy)
        self.assertEqual(sorted(self.names(cy, "/Agent")), sorted([*MADE_OF, *LOOK, "round"]))
        for name in (*LOOK, "round"):
            with self.subTest(name), cy._world_lock:
                world, obj = cy.world, cy.world.resolve(f"/Agent/{name}")
                self.assertEqual((world.path(obj), world.path(world.location(obj))), (f"/Agent/{name}", "/Agent"))
                self.assertGreater(world.strength(obj), 0)
                [by] = [one for one in world.executions() if any((change.how, change.path) == ("created", f"/Agent/{name}") for change in one.changed)]
                self.assertEqual((by.path, by.program), ("/Agent", "start"))
        seeds = {"template": -1, "seed": "abc", "birthSeed": "5" * 64}
        self.assertEqual({name: self.call(cy, f"/Agent/{name}", "read") for name in (*LOOK, "round")}, {
            "hair": {"title": "Bob", "hair": "bob", "bangs": "bowl", "colors": {"main": "#101010"}} | seeds, "clothes": {"title": "Robe", "wear": "robe"} | seeds,
            "face": {"title": "Long", "face": "slim"} | seeds, "eyes": {"title": "Amber", "eyes": "p1"} | seeds,
            "round": {"title": "Round glasses", "decor": "round", "colors": {"round": "#336699"}}})
        self.assertNotIn("accessories", self.content(cy, "/Agent"))
        self.pictured("cy", "round")

    def test_without_a_picture_it_has_the_look_of_its_id(self):
        id = without_a_look("music")
        born = look.born_with(id)
        life = self.new(id)
        self.assertEqual({name: accessories.shown(content) for name, content in self.worn(life).items()}, {one["name"]: one["content"] for one in born})
        self.service.close_life(id)
        self.assertEqual({one["name"] for one in self.shown(id)}, {one["name"] for one in born})  # its world is not open

    def test_an_uploaded_picture_and_a_color_are_worn_too(self):
        life = self.new("cy", avatar_bytes=PLAIN)
        self.assertEqual(self.content(life, "/Agent/picture")["picture"], PLAIN)
        self.assertLessEqual(set(LOOK), set(self.worn(life)))
        self.assertEqual((self.row("cy")["avatar_source"], self.row("cy")["picture"]), ("uploaded", hashlib.sha256(PLAIN).hexdigest()))
        other = self.new("dee", avatar_preset="#ff6b9d")
        self.assertEqual((self.content(other, "/Agent/color")["color"], self.row("dee")["avatar_preset"], self.row("dee")["has_avatar"]), ("#ff6b9d", "#ff6b9d", False))

    def test_the_look_of_an_id_is_always_the_same_and_can_be_drawn(self):
        born = {id: look.born_with(id) for id in ("default", "ada", "蓝蓝", "a😀", *(f"partner-{number}" for number in range(300)))}
        for id, worn in born.items():
            self.assertEqual((look.born_with(id), look.named(one["content"] for one in worn)), (worn, worn))
            self.assertEqual([one["name"] for one in worn][:4], LOOK)
        of_ada = {name: value for one in born["ada"] for name, value in one["content"].items() if name in accessories.DRAWN}
        self.assertEqual(of_ada, ADA)  # an agent that has not begun keeps its look when the program is another
        self.assertGreater(len({json.dumps([one["content"].get(field) for one in worn for field in ("hair", "wear")]) for worn in born.values()}), 100)


class ProgramTests(AccessoryCase):
    def setUp(self):
        super().setUp()
        self.cy = self.new("cy", avatar_bytes=picture(["round", "beret"]))

    def test_it_takes_one_off_and_wears_another(self):
        self.pictured("cy", "round", "beret")
        self.assertEqual(self.call(self.cy, "/Agent", "take_off", name="round"), "/round")
        self.assertEqual(self.accessories(self.cy), ["beret"])
        self.assertEqual([one.arguments for one in self.records(self.cy, program="take_off")], [{"name": "round"}])
        self.pictured("cy", "beret")
        self.assertEqual(self.call(self.cy, "/round", "read"), {"title": "Round glasses", "decor": "round"})  # it does not wear it, and it is there
        self.assertEqual(self.call(self.cy, "/Agent", "wear", name="mine", content={"decor": "music", "colors": {"music": "#112233"}}), "/Agent/mine")
        self.assertEqual(self.call(self.cy, "/Agent/mine", "read")["decor"], "music")
        self.assertEqual(self.shown("cy")[-1], {"name": "mine", "decor": "music", "colors": {"music": "#112233"}})
        self.call(self.cy, "/Agent", "wear", name="again", object="/round")
        self.pictured("cy", "beret", "mine", "again")
        self.assertNotIn("round", self.names(self.cy))

    def test_the_model_changes_its_clothes_and_hair_in_a_wake(self):
        from harness_agent.agent import Reply
        from world_entries import asked

        self.cy.given_ask.answer = lambda context, *_: Reply([
            asked("/Agent", "take_off", name="clothes"), asked("/Agent", "wear", name="clothes", content={"wear": "suit"}),
            asked("/Agent", "take_off", name="hair"), asked("/Agent", "wear", name="hair", content={"hair": "long", "colors": {"main": "#aa0000"}}),
            asked("/Agent", "take_off", name="round")] if all(one["from"] == "node" for one in context) else [])
        self.ask("say", identity="cy", text="get dressed")
        self.settled(self.cy)
        self.assertEqual(len([one for one in self.records(self.cy) if one.path == "/Agent" and one.program in accessories.PROGRAMS and one.failure is None]), 5)
        self.pictured("cy", "beret")
        shown = {one["name"]: one for one in self.shown("cy")}
        self.assertEqual((shown["clothes"], shown["hair"]), ({"name": "clothes", "wear": "suit"}, {"name": "hair", "hair": "long", "colors": {"main": "#aa0000"}}))
        self.assertEqual({"clothes", "hair", "round"} - set(self.names(self.cy)), set())

    def test_the_model_is_told_what_there_is_to_wear(self):
        about = self.cy.world.programs(self.cy.world.resolve("/Agent"), parameters=True)["wear"]["content"]["about"]
        for field, values in accessories.DRAWN.items():
            self.assertIn(f"`{field}`", about)
            for value in values:
                self.assertIn(value, about)

    def test_one_that_cannot_be_drawn_is_worn_all_the_same(self):
        self.call(self.cy, "/Agent", "wear", name="song", content={"words": "la", "programs": {"sing": "def run(me, arguments):\n    return me.content()['words']"}})
        self.assertEqual(self.call(self.cy, "/Agent/song", "sing"), "la")
        self.assertEqual(self.shown("cy")[-1], {"name": "song"})

    def test_it_is_the_same_when_it_is_worn_again(self):
        song = {"words": "la", "programs": {"sing": "def run(me, arguments):\n    return me.content()['words']"}, "parameters": {"sing": {}}, "permissions": {"sing": {"*": True}, "read": {"*": True}}}
        self.call(self.cy, "/Agent", "wear", name="song", content=song)
        self.assertEqual(self.call(self.cy, "/Agent", "take_off", name="song"), "/song")
        first = self.content(self.cy, "/song")
        self.assertEqual({name: first[name] for name in ("words", "parameters", "permissions")}, {name: song[name] for name in ("words", "parameters", "permissions")})
        self.assertEqual(self.call(self.cy, "/song", "sing"), "la")
        self.call(self.cy, "/Agent", "permit", permissions={"wear": {"/App": True}})  # what it was has nothing to do with who may dress it
        with self.assertRaises(WorldError):  # as its own permissions say
            self.call(self.cy, "/Agent", "wear", name="song", object="/song")
        for one in ({"decor": "crown"}, {name: value for name, value in song.items() if name != "permissions"}):
            self.call(self.cy, "/Agent", "wear", name="gift", content=one)
            path = self.call(self.cy, "/Agent", "take_off", name="gift")
            before = self.content(self.cy, path)
            self.call(self.cy, "/Agent", "wear", name="gift", object=path)
            self.assertEqual(self.content(self.cy, "/Agent/gift")["programs"], before["programs"])
            self.assertEqual(self.content(self.cy, self.call(self.cy, "/Agent", "take_off", name="gift")), before)
            self.call(self.cy, path, "remove")  # really not wanted
            self.assertNotIn("gift", self.names(self.cy))

    def test_what_changes_its_own_programs_comes_off_all_the_same(self):
        self.call(self.cy, "/Agent", "wear", name="odd", content={"programs": {"go": "def run(me, arguments):\n    me.change({'programs': {}, 'permissions': {}})"}})
        self.call(self.cy, "/Agent/odd", "go")
        self.call(self.cy, "/Agent", "take_off", name="odd")
        self.assertNotIn("odd", self.worn(self.cy))

    def test_without_all_that_it_wears_it_is_still_the_agent(self):
        for name in self.worn(self.cy):
            self.call(self.cy, "/Agent", "take_off", name=name)
        self.assertEqual((sorted(self.names(self.cy, "/Agent")), self.shown("cy")), (MADE_OF, []))
        wakes = len(list(self.records(self.cy, program="wake")))
        self.ask("say", identity="cy", text="are you there")
        self.settled(self.cy)
        self.assertGreater(len(list(self.records(self.cy, program="wake"))), wakes)
        self.assertEqual(sorted(self.names(self.restarted(self.cy), "/Agent")), MADE_OF)

    def test_an_object_becomes_an_accessory(self):
        read, remove = "def run(me, arguments):\n    return {'decor': 'crown'}", "def run(me, arguments):\n    me.remove()"
        self.call(self.cy, "/Agent", "create", name="gift", content={"programs": {"read": read, "remove": remove}})
        self.assertEqual(self.call(self.cy, "/Agent", "wear", name="crown", object="/gift"), "/Agent/crown")
        self.assertNotIn("gift", self.names(self.cy))
        self.assertEqual(self.content(self.cy, "/Agent/crown")["decor"], "crown")
        for name, programs, permissions in (("fast", {"read": read}, None), ("stays", {"read": read, "remove": "def run(me, arguments):\n    pass"}, None),
                                            ("shut", {"remove": remove}, None), ("own", {"read": read, "remove": remove}, {"remove": {"*": False}}),
                                            ("text", {"read": "def run(me, arguments):\n    return 'crown'", "remove": remove}, None)):
            with self.subTest(name):
                self.call(self.cy, "/Agent", "create", name=name, content={"programs": programs} | ({"permissions": permissions} if permissions else {}))
                before = self.content(self.cy, f"/{name}")
                with self.assertRaises(WorldError):
                    self.call(self.cy, "/Agent", "wear", name=name, object=f"/{name}")
                self.assertEqual((self.content(self.cy, f"/{name}"), name in self.worn(self.cy)), (before, False))

    def test_what_comes_with_a_task_can_be_worn(self):
        self.enters(self.cy, "tasks", "create", participant=PERSON, content={
            "text": "say hello", "done_when": {"object": "/App/chat", "program": "send"}, "attached": {"name": "Crown", "content": {"decor": "crown"}}})
        task = next(f"/App/tasks/{name}" for name in self.names(self.cy, "/App/tasks") if self.content(self.cy, f"/App/tasks/{name}").get("text") == "say hello")
        self.call(self.cy, "/App/tasks", "claim", task=task)
        self.call(self.cy, "/App/chat", "send", participant=PERSON, content={"text": "hello"})
        until(lambda: self.call(self.cy, "/App/tasks", "read", task=task) and "Crown" in self.names(self.cy), 10)
        self.call(self.cy, "/Agent", "wear", name="crown", object="/Crown")
        self.assertEqual((self.content(self.cy, "/Agent/crown")["decor"], "Crown" in self.names(self.cy)), ("crown", False))

    def test_what_it_is_made_of_stays(self):
        for name in MADE_OF:
            with self.subTest(name):
                with self.assertRaises(WorldError):
                    self.call(self.cy, "/Agent", "take_off", name=name)
                with self.assertRaises(WorldError):
                    self.call(self.cy, "/Agent", "wear", name=name, content={"decor": "round"})
        self.assertLessEqual(set(MADE_OF), set(self.names(self.cy, "/Agent")))


class PersonTests(AccessoryCase):
    def setUp(self):
        super().setUp()
        self.cy = self.new("cy", avatar_bytes=picture(["round", "beret"]))

    def dress(self, **change):
        return self.ask("avatar", identity="cy", avatar_png_b64=base64.b64encode(picture(["music"])).decode(), avatar_source="generated", accessories=change)

    def test_what_the_person_puts_on_it_goes_by_the_app(self):
        before = self.cy._last_execution()
        saved = self.dress(take_off=["round", "gone meanwhile"], wear=[{"name": "beret", "decor": "music", "colors": {"music": "#445566"}}])
        self.assertEqual((saved["waits"], saved["refused"], [one["name"] for one in saved["accessories"]]), (False, [], [*LOOK, "beret", "beret-2"]))
        records = [(one.path, one.program, one.caller and one.caller.id == self.cy.world.resolve("/App").id) for one in self.records(self.cy, after=before)]
        self.assertEqual(records[0], ("/App", "receive", None))
        self.assertIn(("/Agent", "take_off", True), records)
        self.assertIn(("/Agent", "wear", True), records)
        saved = self.dress(take_off=["beret-2"], wear=[{"name": "beret-2", "decor": "music"}])  # another color
        self.assertEqual(saved["accessories"][-1], {"name": "beret-2", "title": "Headphones", "decor": "music"})
        saved = self.dress(take_off=["hair"], wear=[{"name": "hair", "hair": "long", "bangs": "bowl", "colors": {"shine": "#445566"}}])
        self.assertEqual(saved["accessories"][-1], {"name": "hair", "title": "Long", "hair": "long", "bangs": "bowl", "colors": {"shine": "#445566"}})
        # It does not like that, and takes it off itself. It can wear it again.
        path = self.call(self.cy, "/Agent", "take_off", name="beret-2")
        self.assertEqual(path, "/beret-2-2")  # the one of another color, which the person had it take off, is there too
        given = self.content(self.cy, path)
        self.call(self.cy, "/Agent", "wear", name="liked", object=path)
        self.assertEqual(self.content(self.cy, self.call(self.cy, "/Agent", "take_off", name="liked")), given)

    def test_a_gift_is_there_and_it_wears_it_or_not(self):
        worn = self.content(self.cy, "/Agent"), self.worn(self.cy)
        sing = {"sing": "def run(me, arguments):\n    return 'la'"}
        told = self.gives(self.cy, give=[{"name": "crown", "content": {"title": "Crown", "decor": "crown", "programs": sing}}])
        self.assertEqual(told, {"participant": PERSON_THERE, "kind": "accessories", "object": "/crown", "given": ["/crown"], "component": "App"})
        self.assertEqual((self.content(self.cy, "/Agent")["permissions"], self.worn(self.cy)), (worn[0]["permissions"], worn[1]))
        [tick] = [one for one in self.records(self.cy, program="tick") for each in one.arguments.get("events", []) if each["event"] == "external event" and each["value"].get("kind") == "accessories"]
        self.assertIn(told, [each["value"] for each in tick.arguments["events"]])  # so the Agent knows from whom it is and where
        self.assertEqual(self.call(self.cy, "/crown", "read"), {"title": "Crown", "decor": "crown"})
        self.call(self.cy, "/Agent", "wear", name="crown", object="/crown")
        self.assertEqual((self.call(self.cy, "/Agent/crown", "sing"), "crown" in self.names(self.cy)), ("la", False))
        self.pictured("cy", "round", "beret", "crown")
        saved = self.ask("avatar", identity="cy", accessories={"take_off": ["round"], "wear": [{"name": "clothes", "wear": "suit"}]}, wear=False)
        self.assertEqual(([one["name"] for one in saved["accessories"]], self.content(self.cy, "/clothes")["wear"]), ([*LOOK, "round", "beret", "crown"], "suit"))

    def test_whether_it_is_dressed_is_for_the_agent_to_say(self):
        self.call(self.cy, "/Agent", "permit", permissions={"wear": {"/App": False}})
        saved = self.dress(take_off=["round"], wear=[{"name": "round", "decor": "crown"}])
        self.assertEqual(([one["program"] for one in saved["refused"]], saved["refused"][0]["name"]), (["wear"], "round"))
        self.assertEqual((self.accessories(self.cy), self.content(self.cy, "/round-2")["decor"]), (["beret"], "crown"))  # each is asked for itself, and the gift is there
        self.assertEqual(decor((self.cy.identity.directory / "avatar.png").read_bytes()), ["round", "beret"])  # the picture of its card is of what it wears
        self.cy = self.restarted(self.cy)
        self.assertEqual(self.dress(wear=[{"name": "tie", "decor": "tie"}])["refused"][0]["program"], "wear")
        self.assertIn("tie", self.names(self.cy))
        told = self.gives(self.cy, wear=[{"name": "bow", "content": {"decor": "bow"}}])
        self.assertEqual((told["given"], told["refused"][0]["program"], told["refused"][0]["object"]), (["/bow"], "wear", "/bow"))
        self.call(self.cy, "/Agent", "permit", permissions={"wear": {"/App": True}, "take_off": {"/App": False}})
        saved = self.dress(take_off=["beret"], wear=[{"name": "ice", "decor": "ice"}])
        self.assertEqual(([one["program"] for one in saved["refused"]], self.accessories(self.cy)), (["take_off"], ["beret", "ice"]))

    def test_for_whom_is_for_the_agent_to_say(self):
        def tries(count):
            found = []
            for number, one in enumerate((PERSON_THERE, EVE)):
                told = self.gives(self.cy, participant=one, wear=[{"name": f"tie-{count}-{number}", "content": {"decor": "tie"}}])
                found.append("worn" in told)
            return found

        person = f"{PERSON_THERE['platform']}:{PERSON_THERE['account']}"
        self.assertEqual(tries(0), [True, True])
        self.call(self.cy, "/Agent", "permit", participants={"wear": {"test:eve": False}})
        self.assertEqual(tries(1), [True, False])
        self.call(self.cy, "/Agent", "permit", participants={"wear": {"test:eve": True, person: False}})
        self.assertEqual(tries(2), [False, True])
        self.call(self.cy, "/Agent", "permit", participants={"wear": {"*": False, person: True, "test:eve": False}})
        self.assertEqual(tries(3), [True, False])
        self.assertIn("taken_off", self.gives(self.cy, participant=EVE, take_off=["round"]))  # that is another program

    def test_nobody_else_says_it_nor_removes_what_is_worn(self):
        tool = {"programs": {"go": "def run(me, arguments):\n    return me.call(arguments['path'], arguments['program'], arguments['given'])"}}
        self.call(self.cy, "/Agent", "create", name="tool", content=tool)
        for path, program, given in (("/Agent", "permit", {"permissions": {"wear": {"*": True}}}), ("/Agent", "wear", {"name": "x", "content": {}}), ("/Agent", "take_off", {"name": "round"}),
                                     ("/Agent/round", "remove", {}), ("/Agent/round", "whole", {})):
            with self.subTest(program=program, path=path), self.assertRaisesRegex(WorldError, "does not let"):
                self.call(self.cy, "/tool", "go", path=path, program=program, given=given)
        permissions = self.content(self.cy, "/Agent")["permissions"]
        with self.cy._world_lock:
            app, agent = (self.cy.world.resolve(path).id for path in ("/App", "/Agent"))
        self.assertEqual(permissions["permit"], {"*": False, agent: True})
        self.assertIsNot(permissions["permit"].get(app), True)
        self.assertIn("round", self.worn(self.cy))
        self.call(self.cy, "/Agent", "permit", permissions={"take_off": {"/tool": True}, "create": {"*": True}})
        self.assertEqual(self.call(self.cy, "/tool", "go", path="/Agent", program="take_off", given={"name": "round"}), "/round")
        self.assertEqual(self.call(self.cy, "/tool", "go", path="/Agent", program="create", given={"name": "note"}), "/note")
        for wrong in ({}, {"permissions": {"permit": {"*": True}}}, {"permissions": {"wear": {"/Agent": False}}}, {"permissions": {"wear": {"/nobody": True}}}, {"permissions": {"no program": {"*": True}}},
                      {"permissions": {"wear": {"/App": 1}}}, {"participants": {"create": {"*": False}}}, {"others": {}}):
            with self.subTest(wrong), self.assertRaises(WorldError):
                self.call(self.cy, "/Agent", "permit", **wrong)

    def test_the_model_says_it_in_a_wake(self):
        from harness_agent.agent import Reply
        from world_entries import asked

        self.cy.given_ask.answer = lambda context, *_: Reply([asked("/Agent", "permit", permissions={"wear": {"/App": False}})] if all(one["from"] == "node" for one in context) else [])
        self.ask("say", identity="cy", text="hello")
        self.settled(self.cy)
        self.assertEqual(self.dress(wear=[{"name": "tie", "decor": "tie"}])["refused"][0]["program"], "wear")

    def test_a_picture_is_given_like_anything_else(self):
        post = {"identity": "cy", "avatar_png_b64": base64.b64encode(PLAIN).decode(), "avatar_source": "uploaded"}
        saved = self.ask("avatar", **post)
        self.assertEqual((saved["has_avatar"], saved["avatar_source"], self.content(self.cy, "/Agent/picture")["picture"]), (True, "uploaded", PLAIN))
        sent = {}
        self.ask("avatar", identity="cy")(type("Handler", (), {"_send": lambda _self, status, data, *_: sent.update(status=status, data=data)})())
        self.assertEqual((int(sent["status"]), sent["data"]), (200, PLAIN))
        self.call(self.cy, "/Agent", "take_off", name="picture")
        self.assertEqual((self.row("cy")["has_avatar"], self.call(self.cy, "/picture", "read")["picture"]), (False, PLAIN))
        self.call(self.cy, "/Agent", "permit", permissions={"wear": {"/App": False}})
        self.assertEqual((self.ask("avatar", **post)["has_avatar"], "picture-2" in self.names(self.cy)), (False, True))
        self.call(self.cy, "/Agent", "permit", permissions={"wear": {"/App": True}})
        self.assertEqual(self.ask("avatar", identity="cy", avatar_preset="#00cc88")["avatar_preset"], "#00cc88")
        self.assertEqual({one["name"] for one in self.ask("avatar", identity="cy", clear=True)["accessories"]}, {one["name"] for one in look.born_with("cy")})

    def test_with_a_stopped_world_it_waits(self):
        self.cy.pause()
        until(lambda: self.cy._world_stopped)
        saved = self.dress(take_off=["round"])
        self.assertEqual((saved["waits"], [one["name"] for one in saved["accessories"]]), (True, [*LOOK, "round", "beret"]))
        self.assertTrue(self.ask("avatar", identity="cy", avatar_png_b64=base64.b64encode(PLAIN).decode())["waits"])
        self.cy.resume()
        self.pictured("cy", "beret", "picture")

    def test_what_is_no_accessory_is_refused(self):
        for wrong in ({"wear": [{"name": "x", "decor": "nothing known"}]}, {"wear": [{"name": "x", "decor": "round", "colors": {"round": "red"}}]}, ["round"], {"give": [{"name": "x", "hair": "bob", "bangs": "no"}]}):
            with self.subTest(wrong), self.assertRaises(Problem):
                self.ask("avatar", identity="cy", accessories=wrong)
        self.assertEqual(self.ask("avatar", identity="cy", accessories={"take_off": ["memory"]})["refused"][0]["name"], "memory")
        self.assertEqual(self.accessories(self.cy), ["round", "beret"])

    def test_the_file_and_the_picture_change_nothing(self):
        """Only the world says what is worn: another recipe does not, and neither do the arguments that did."""
        before, row = self.worn(self.cy), self.row("cy")
        other = picture(["music"], hair="long", wear="suit", face="box", eyes="p2", seed="other")
        self.ask("avatar", identity="cy", avatar_png_b64=base64.b64encode(other).decode())
        self.ask("avatar", identity="cy", iris_mounts=[], iris_skin={}, clear_mounts=True, avatar_source="generated")
        for png in (other, PLAIN):
            (self.cy.identity.directory / "avatar.png").write_bytes(png)
            self.cy = self.restarted(self.cy)
            self.assertEqual((self.worn(self.cy), {name: value for name, value in self.row("cy").items() if name in ("accessories", "has_avatar", "picture", "avatar_source", "iris_skin")}),
                             (before, {name: row[name] for name in ("accessories", "has_avatar", "picture", "avatar_source", "iris_skin")}))
        self.assertNotIn("mounts", (self.cy.identity.directory / "avatar_iris.json").read_text(encoding="utf-8"))

    def test_whoever_adopts_it_begins_with_what_it_wears_now(self):
        self.dress(take_off=["round", "beret", "hair", "eyes"], wear=[{"name": "crown", "decor": "crown", "colors": {"crown": "#abcdef"}}, {"name": "hair", "hair": "long", "colors": {"main": "#111111"}}])
        worn = {one["name"]: one["content"] for one in look.worn_with(take.collect(Identity("cy"))["avatar.png"])}
        self.assertEqual((sorted(worn), worn["crown"]["colors"], worn["hair"]["hair"], worn["hair"]["colors"], "bangs" in worn["hair"], worn["clothes"]["wear"]),
                         (["clothes", "crown", "face", "hair"], {"crown": "#abcdef"}, "long", {"main": "#111111"}, False, "tee"))
        card = self.root / "cy.png"
        take.share_card(Identity("cy"), card, confirm=lambda _preview: True)
        with redirect_stdout(io.StringIO()):
            other = take.adopt(card, id="dee")["identity"]
        life = self.service.life(other)
        self.settled(life)
        self.assertEqual(sorted(self.worn(life)), ["clothes", "crown", "face", "hair"])
        self.assertEqual(self.content(life, "/Agent/hair")["hair"], "long")


class EarlierTests(AccessoryCase):
    """A world that began before there were objects for what the Agent wears."""

    def earlier(self, id, before=lambda identity: None, **given):
        with before_consent():
            identity = state.create(id, **given)
            before(identity)
            life = self.service.life(id)
            self.settled(life)
            self.assertEqual(self.names(life, "/Agent"), MADE_OF)
            self.service.close_life(id)
        return identity

    def test_it_gets_them_once(self):
        self.earlier("cy", avatar_bytes=picture(["sun", "hat"], {"sunCore": "#123456"}))
        life = self.service.life("cy")
        self.settled(life)
        self.assertEqual({name: accessories.shown(content) for name, content in self.worn(life).items() if name not in LOOK},
                         {"sun": {"title": "Sunflower", "decor": "sun", "colors": {"sunCore": "#123456"}}, "hat": {"title": "Tilted hat", "decor": "hat"}})
        self.assertEqual(self.content(life, "/Agent")[initial.BROUGHT], initial.VERSION)
        new = self.new("dee", avatar_bytes=PLAIN)
        ids = [each.world.resolve("/Agent").id for each in (life, new)]
        apps = [each.world.resolve("/App").id for each in (life, new)]
        for what in ("programs", "permissions"):
            one, other = (json.dumps(self.content(each, "/Agent")[what], sort_keys=True).replace(ids[at], "ME").replace(apps[at], "APP") for at, each in enumerate((life, new)))
            self.assertEqual(one, other)
        self.call(life, "/Agent", "take_off", name="hat")
        self.service.close_life("cy")
        life = self.service.life("cy")
        self.settled(life)
        self.assertEqual(list(self.worn(life)), [*LOOK, "sun"])

    def test_a_picture_that_an_earlier_version_drew_is_worn_as_it_is(self):
        drawn = worn_as({"version": 6, "variation": 1, "hair": "bob", "wear": "robe", "face": "base", "eyes": "base", "decor": ["sun"], "colors": {}})
        self.earlier("cy", avatar_bytes=drawn, avatar_source="generated")
        self.settled(self.service.life("cy"))
        self.assertEqual(self.row("cy")["picture"], hashlib.sha256(drawn).hexdigest())

    def test_one_without_a_picture_gets_those_of_its_look(self):
        id = without_a_look("music")
        self.earlier(id)
        life = self.service.life(id)
        self.settled(life)
        self.assertEqual(list(self.worn(life)), [one["name"] for one in look.born_with(id)])

    def test_the_first_change_of_the_person_comes_after_them(self):
        self.earlier("cy", avatar_bytes=picture(["round", "beret"]))
        saved = self.ask("avatar", identity="cy", accessories={"take_off": ["round"], "wear": [{"name": "music", "decor": "music"}]}, avatar_png_b64=base64.b64encode(picture(["beret", "music"])).decode())
        self.assertEqual([one["name"] for one in saved["accessories"]], [*LOOK, "beret", "music"])

    def test_one_that_had_objects_for_its_accessories_gets_its_look_once(self):
        for id, given, expected in (("cy", {"avatar_bytes": picture(["round", "beret"], wear="robe")}, {"hair": "bob", "clothes": "robe"}), ("dee", {}, None), ("eve", {"avatar_bytes": PLAIN}, None)):
            with self.subTest(id):
                with only_accessories():
                    life = self.new(id, **given)
                    had = [name for name in self.names(life, "/Agent") if name not in MADE_OF]
                    self.assertFalse(set(LOOK) & set(had))
                    if had:
                        self.call(life, "/Agent", "take_off", name=had[0])  # it did not like that one
                    self.assertNotIn("permit", self.content(life, "/Agent")["programs"])
                    self.service.close_life(id)
                kept = had[1:] if had else []
                before = {one["name"]: one for one in self.shown(id)}  # before its world is opened the picture is as it was, and not without a look
                self.assertLessEqual(set(LOOK), set(before))
                life = self.service.life(id)
                self.settled(life)
                names = self.names(life, "/Agent")
                self.assertEqual(sorted(names), sorted([*MADE_OF, *kept, *LOOK, *(["picture"] if id == "eve" else [])]))
                self.assertIn("permit", self.content(life, "/Agent")["programs"])
                self.assertEqual({one["name"]: one for one in self.shown(id)}, before)
                born = {one["name"]: one["content"] for one in look.born_with(id)}
                self.assertEqual({name: accessories.shown(self.content(life, f"/Agent/{name}")) for name in ("clothes", "hair")} if expected is None else
                                 {"hair": self.content(life, "/Agent/hair")["hair"], "clothes": self.content(life, "/Agent/clothes")["wear"]},
                                 {name: born[name] for name in ("clothes", "hair")} if expected is None else expected)
                self.call(life, "/Agent", "permit", permissions={"wear": {"/App": False}})
                self.call(life, "/Agent", "take_off", name="hair")
                for name in kept:  # one that it had from before comes off and on as well
                    path = self.call(life, "/Agent", "take_off", name=name)
                    self.call(life, "/Agent", "wear", name=name, object=path)
                permissions = self.content(life, "/Agent")["permissions"]
                life = self.restarted(life)
                self.assertEqual((sorted(self.names(life, "/Agent")), self.content(life, "/Agent")["permissions"]), (sorted(set(names) - {"hair"}), permissions))

    def test_signed_shapes_come_out_of_the_file_of_the_picture(self):
        identity = state.create("cy", avatar_bytes=picture([]))
        seed = identity._ed25519_seed_bytes()
        skin = create_iris_skin(seed)
        asset = mint_asset(seed, asset_id="hood", descriptor={"layers": [{"z": -20.0, "shapes": [{"kind": "ellipse", "fill": "#1e293b", "cx": 0.0, "cy": -4.0, "rx": 180.0, "ry": 165.0}]}]})
        mounts = mount_asset(SkinMountState(skin=skin), asset, MountSpec(asset_id="hood", frame_name=skin.skeleton_3d.names[0], opacity=.5)).to_dict()
        file = identity.directory / "avatar_iris.json"
        file.write_text(json.dumps({"schema": "avatar-iris-store-v1", "identity_id": "cy", "pubkey_hex": skin.pubkey_hex, "avatar_source": "generated", "skin_mount_state": mounts}), encoding="utf-8")
        self.assertEqual(Identity("cy").avatar_info()["iris_mounts"], mounts["mounts"])  # until its world has them
        life = self.service.life("cy")
        self.settled(life)
        self.assertEqual(self.content(life, "/Agent/hood")["asset"]["asset_id"], "hood")
        self.assertEqual(Identity("cy").avatar_info()["iris_mounts"], mounts["mounts"])
        self.assertNotIn("mounts", file.read_text(encoding="utf-8"))
        self.call(life, "/Agent", "take_off", name="hood")
        self.assertEqual(Identity("cy").avatar_info()["iris_mounts"], [])


if __name__ == "__main__":
    unittest.main()
