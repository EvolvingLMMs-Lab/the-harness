"""What an agent wears are objects that it contains: they come with its beginning, by its own programs, and by what the person changes, and its picture is drawn with them."""

from __future__ import annotations

import base64
import io
import json
import shutil
import struct
import subprocess
import unittest
import zlib
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import test_life_agent  # noqa: F401  (the paths of the packages)
from earlier_agent import before_consent
from harness.sdk import Problem
from harness_agent.agent import accessories, initial
from harness_agent.app.consent import CONSENTING
from harness_agent.identity import look, take
from harness_agent.memory import state
from harness_agent.memory.state import Identity
from harness_agent.runtime.life_calendar import PERSON
from harness_agent.world import Refused, WorldError
from harness_avatar import MountSpec, SkinMountState, create_iris_skin, mint_asset, mount_asset
from test_life_chat import TalkCase
from test_life_world import until

ROOT = Path(__file__).resolve().parents[1]
RECIPE_JS = ROOT / "packages/app/ui/static/js/partner_recipe.js"
MADE_OF = ["behavior_tree", "blackboard", "memory"]
PLAIN = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


def picture(decor, **colors):
    """A PNG as the page where an agent is dressed saves it."""
    data = json.dumps({"version": 6, "hair": "bob", "decor": decor, "colors": {"hair.main": "#101010"} | {f"decor.{part}": color for part, color in colors.items()}}).encode()
    return PLAIN[:-12] + struct.pack(">I", len(data)) + b"gbRC" + data + struct.pack(">I", zlib.crc32(b"gbRC" + data)) + PLAIN[-12:]


def without_a_look(name):
    """An identity whose look has these by its id."""
    return next(id for id in (f"one-{number}" for number in range(1000)) if name in [one["name"] for one in look.born_with(id)])


class AccessoryCase(TalkCase):
    def worn(self, life):
        return {name: self.content(life, f"/Agent/{name}") for name in self.names(life, "/Agent") if name not in MADE_OF}

    def shown(self, id="ada"):
        """What a frontend has for the picture."""
        return next(row for row in self.ask("identities") if row["id"] == id)["accessories"]

    def new(self, id, **given):
        state.create(id, **given)
        life = self.service.life(id)
        self.settled(life)
        return life

    def pictured(self, id, *names):
        """The picture is drawn with these before long."""
        until(lambda: [one["name"] for one in self.shown(id) or ()] == list(names), 10)
        self.assertEqual([one["name"] for one in self.shown(id)], list(names))


class BeginningTests(AccessoryCase):
    def test_a_new_agent_begins_with_what_was_chosen(self):
        self.ask("identity", action="new", id="cy", avatar_png_b64=base64.b64encode(picture(["round"], round="#336699")).decode())
        cy = self.service.life("cy")
        self.settled(cy)
        self.assertEqual(sorted(self.names(cy, "/Agent")), sorted([*MADE_OF, "round"]))
        with cy._world_lock:
            world, obj = cy.world, cy.world.resolve("/Agent/round")
            self.assertEqual((world.path(obj), world.path(world.location(obj))), ("/Agent/round", "/Agent"))
            self.assertGreater(world.strength(obj), 0)
        [by] = [one for one in self.records(cy) if any((change.how, change.path) == ("created", "/Agent/round") for change in one.changed)]
        self.assertEqual((by.path, by.program), ("/Agent", "start"))
        self.assertEqual(self.call(cy, "/Agent/round", "read"), {"title": "Round glasses", "decor": "round", "colors": {"round": "#336699"}})
        self.assertNotIn("accessories", self.content(cy, "/Agent"))
        self.pictured("cy", "round")

    def test_without_a_picture_it_wears_what_its_look_has(self):
        id = without_a_look("music")
        born = look.born_with(id)
        life = self.new(id)
        self.assertEqual({name: accessories.shown(content) for name, content in self.worn(life).items()}, {one["name"]: one["content"] for one in born})
        self.service.close_life(id)
        self.assertEqual({one["name"] for one in self.shown(id)}, {one["name"] for one in born})  # its world is not open

    def test_an_uploaded_picture_has_none(self):
        self.assertEqual(self.worn(self.new("cy", avatar_bytes=PLAIN)), {})

    @unittest.skipUnless(shutil.which("node"), "no node")
    def test_the_look_of_an_id_is_the_one_that_is_drawn(self):
        ids = ["default", "ada", "蓝蓝", "a😀", *(f"partner-{number}" for number in range(300))]
        script = f"import {{ birthFace }} from {json.dumps(RECIPE_JS.as_uri())}\nconsole.log(JSON.stringify({json.dumps(ids)}.map(id => birthFace(id).decor)))"
        drawn = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, encoding="utf-8", check=True, timeout=120).stdout
        self.assertEqual([[one["name"] for one in look.born_with(id)] for id in ids], json.loads(drawn))


class ProgramTests(AccessoryCase):
    def setUp(self):
        super().setUp()
        self.cy = self.new("cy", avatar_bytes=picture(["round", "beret"]))

    def test_it_takes_one_off_and_wears_another(self):
        self.pictured("cy", "round", "beret")
        self.call(self.cy, "/Agent", "take_off", name="round")
        self.assertEqual(list(self.worn(self.cy)), ["beret"])
        self.assertEqual([one.arguments for one in self.records(self.cy, program="take_off")], [{"name": "round"}])
        self.pictured("cy", "beret")
        self.assertEqual(self.call(self.cy, "/Agent", "wear", name="mine", content={"decor": "music", "colors": {"music": "#112233"}}), "/Agent/mine")
        self.assertEqual(self.call(self.cy, "/Agent/mine", "read")["decor"], "music")
        self.assertEqual(self.shown("cy")[-1], {"name": "mine", "decor": "music", "colors": {"music": "#112233"}})

    def test_the_model_does_it_in_a_wake(self):
        from harness_agent.agent import Reply
        from world_entries import asked

        self.cy.given_ask.answer = lambda context, *_: Reply([asked("/Agent", "take_off", name="round")] if all(one["from"] == "node" for one in context) else [])
        self.ask("say", identity="cy", text="take your glasses off")
        self.settled(self.cy)
        self.assertEqual(list(self.worn(self.cy)), ["beret"])
        self.pictured("cy", "beret")

    def test_one_that_cannot_be_drawn_is_worn_all_the_same(self):
        self.call(self.cy, "/Agent", "wear", name="song", content={"words": "la", "programs": {"sing": "def run(me, arguments):\n    return me.content()['words']"}})
        self.assertEqual(self.call(self.cy, "/Agent/song", "sing"), "la")
        self.assertEqual(self.shown("cy")[-1], {"name": "song"})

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

    def test_what_the_person_changes_goes_by_the_app(self):
        before = self.cy._last_execution()
        saved = self.dress(take_off=["round", "gone meanwhile"], wear=[{"name": "beret", "decor": "music", "colors": {"music": "#445566"}}])
        self.assertEqual((saved["waits"], [one["name"] for one in saved["accessories"]]), (False, ["beret", "beret-2"]))
        records = [(one.path, one.program, one.caller and one.caller.id == self.cy.world.resolve("/App").id) for one in self.records(self.cy, after=before)]
        self.assertEqual(records[0], ("/App", "receive", None))
        self.assertIn(("/Agent", "take_off", True), records)
        self.assertIn(("/Agent", "wear", True), records)
        saved = self.dress(take_off=["beret-2"], wear=[{"name": "beret-2", "decor": "music"}])  # another color
        self.assertEqual(saved["accessories"][-1], {"name": "beret-2", "title": "Headphones", "decor": "music"})

    def test_only_of_whom_the_consent_counts_and_only_the_app(self):
        from harness_agent.app import exchanged

        change = {"take_off": ["round"]}
        occurred = self.cy.world_event(exchanged("App", "accessories", participant={"platform": "test", "account": "eve"}, content=change), wait=20)
        self.assertRegex(occurred.reason, "does not count")
        self.call(self.cy, "/Agent", "create", name="tool", content={"programs": {"go": "def run(me, arguments):\n    return me.call('/Agent', 'take_off', {'name': 'round'})"}})
        with self.assertRaisesRegex(WorldError, "does not let"):
            self.call(self.cy, "/tool", "go")
        self.assertIn("round", self.worn(self.cy))

    def test_with_a_stopped_world_it_waits(self):
        self.cy.pause()
        until(lambda: self.cy._world_stopped)
        saved = self.dress(take_off=["round"])
        self.assertEqual((saved["waits"], [one["name"] for one in saved["accessories"]]), (True, ["round", "beret"]))
        self.cy.resume()
        self.pictured("cy", "beret")

    def test_what_is_no_accessory_is_refused(self):
        for wrong in ({"wear": [{"decor": "nothing known"}]}, {"wear": [{"decor": "round", "colors": {"round": "red"}}]}, ["round"], {"take_off": ["memory"]}):
            with self.subTest(wrong), self.assertRaises(Problem):
                self.ask("avatar", identity="cy", accessories=wrong)
        self.assertEqual(list(self.worn(self.cy)), ["round", "beret"])

    def test_the_file_and_the_picture_change_nothing(self):
        """Only the world says what is worn: another recipe does not, and neither do the arguments that did."""
        self.ask("avatar", identity="cy", avatar_png_b64=base64.b64encode(picture(["music"])).decode())
        self.ask("avatar", identity="cy", iris_mounts=[], clear_mounts=True, avatar_source="generated")
        self.settled(self.cy)
        self.assertEqual(list(self.worn(self.cy)), ["round", "beret"])
        self.assertNotIn("mounts", (self.cy.identity.directory / "avatar_iris.json").read_text(encoding="utf-8"))

    def test_whoever_adopts_it_begins_with_what_it_wears_now(self):
        self.dress(take_off=["round", "beret"], wear=[{"decor": "crown", "colors": {"crown": "#abcdef"}}])
        recipe = look.recipe(take.collect(Identity("cy"))["avatar.png"])
        self.assertEqual((recipe["decor"], recipe["colors"], recipe["hair"]), (["crown"], {"hair.main": "#101010", "decor.crown": "#abcdef"}, "bob"))
        card = self.root / "cy.png"
        take.share_card(Identity("cy"), card, confirm=lambda _preview: True)
        with redirect_stdout(io.StringIO()):
            other = take.adopt(card, id="dee")["identity"]
        life = self.service.life(other)
        self.settled(life)
        self.assertEqual(list(self.worn(life)), ["crown"])


class EarlierTests(AccessoryCase):
    """A world that began before there were objects for what the Agent wears."""

    def earlier(self, id, before=lambda identity: None, **given):
        with before_consent():
            identity = state.create(id, **given)
            before(identity)
            life = self.service.life(id)
            self.settled(life)
            self.assertEqual(self.names(life, "/Agent"), MADE_OF)
            self.assertIsNone(self.shown(id))
            self.service.close_life(id)
        return identity

    def test_it_gets_them_once(self):
        self.earlier("cy", avatar_bytes=picture(["sun", "hat"], sunCore="#123456"))
        life = self.service.life("cy")
        self.settled(life)
        self.assertEqual({name: accessories.shown(content) for name, content in self.worn(life).items()},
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
        self.assertEqual(list(self.worn(life)), ["sun"])

    def test_one_without_a_picture_gets_those_of_its_look(self):
        id = without_a_look("music")
        self.earlier(id)
        life = self.service.life(id)
        self.settled(life)
        self.assertEqual(list(self.worn(life)), [one["name"] for one in look.born_with(id)])

    def test_the_first_change_of_the_person_comes_after_them(self):
        self.earlier("cy", avatar_bytes=picture(["round", "beret"]))
        saved = self.ask("avatar", identity="cy", accessories={"take_off": ["round"], "wear": [{"decor": "music"}]}, avatar_png_b64=base64.b64encode(picture(["beret", "music"])).decode())
        self.assertEqual([one["name"] for one in saved["accessories"]], ["beret", "music"])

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
