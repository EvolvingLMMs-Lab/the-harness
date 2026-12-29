"""A world that an earlier version stored is, once it is opened, as one that began with the present version (`harness_agent.agent.upgrade`): the lives and the files are the real ones, and the worlds
were made by the earlier versions themselves (`earlier_worlds`)."""

import json
import sqlite3
import unittest
from contextlib import closing
from unittest import mock

from harness_agent.agent import accessories, growth, initial, nodes, situation
from harness_agent.agent.context import EXECUTED, TICKS
from harness_agent.app import exchanged
from harness_agent.app.attachments import stored as of_the_store
from harness_agent.app.tasks import programs
from harness_agent.memory.state import Identity
from harness_agent.runtime import life_world
from harness_agent.world import CLOCK_EVENT, World, signals

from earlier_worlds import BEFORE_TICKS, FILES, FIRST, STORED, WITH_ACCESSORIES, WITH_GROWN, lay
from test_life_chat import USER, on_host
from test_life_world import LifeWorldCase

LOOK = {"hair", "clothes", "face", "eyes"}
PAPERS = "/App/terminal/C:%2Fold%2Fpapers"


def schema(file):
    with closing(sqlite3.connect(file)) as db:
        return {(kind, name): [tuple(row[1:]) for row in db.execute(f"PRAGMA {'table' if kind == 'table' else 'index'}_info({name})")] + ([db.execute(
            "SELECT sql FROM sqlite_master WHERE name = ?", (name,)).fetchone()] if kind == "index" else [])
                for kind, name in db.execute("SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()} | {"version": db.execute("PRAGMA user_version").fetchone()}


def stored(identity):
    """What the files of a world hold: its objects, what was executed, and what is waited for."""
    found = {}
    for name in FILES:
        with closing(sqlite3.connect(identity.world_storage / f"{name}.db")) as db:
            tables = {table for [table] in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")} & {"objects", "executions", "unfinished", "startups", "arrivals", "outgoing"}
            found[name] = {table: db.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall() for table in tables}
    return found


class UpgradeCase(LifeWorldCase):
    def opened(self, version, id="ada"):
        """The life of an identity with a stored world, or without one. That is open and does not go on yet: nothing happens there."""
        identity = Identity(id)
        if version is not None:
            lay(identity, version)
        life = self.made(identity)
        with life._world_lock:
            life._build_world()
        return life

    def of(self, version, *, lay=lay):
        """The life of an identity whose world this is, which goes on."""
        identity = Identity(f"of-{version}")
        if lay:
            lay(identity, version)
        life = self.life(identity.id)
        self.settled(life)
        return life

    def everything(self, life):
        """The content of each object, by its path, with the ids of the App, the Agent and their parts as paths."""
        found, ahead, names = {}, [("", None)], {}
        with life._world_lock:
            while ahead:
                path, container = ahead.pop()
                for name, obj in life.world.components(container):
                    found[f"{path}/{name}"] = life.world.content(obj)
                    names[obj.id] = f"{path}/{name}"
                    ahead.append((f"{path}/{name}", obj))

        def named(value):
            if isinstance(value, dict):
                return {names.get(key, key): named(one) for key, one in value.items()}
            return [named(one) for one in value] if isinstance(value, list) else value

        return {path: own | {part: named(own[part]) for part in ("programs", "permissions") if part in own} for path, own in found.items()}


class AsNewTests(UpgradeCase):
    def test_the_files_are_as_new_ones(self):
        new = self.opened(None, "new")
        expected = {name: schema(new.world_folder / f"{name}.db") for name in FILES}
        for version in STORED:
            with self.subTest(version):
                life = self.opened(version, f"of-{version}")
                self.assertEqual({name: schema(life.world_folder / f"{name}.db") for name in FILES}, expected)

    def test_what_the_package_creates_is_as_in_a_new_world(self):
        """Each object that a new world begins with has the same programs, called by the same, and the same fields. So has each kind of object that is made there later."""
        new = self.life("new")
        self.settled(new)
        (folder := self.root / "papers").mkdir()
        self.assertTrue(new.world_event(exchanged("terminal", "connect", participant=on_host(USER), content={"place": {"folder": str(folder)}, "title": "papers", "system": "Windows", "shell": "powershell", "here": True, "instructions": None}), wait=20).entered)
        self.assertTrue(new.world_event(exchanged("chat", "message", participant=on_host(USER), content={"text": "hello"}, id="m1"), wait=20).entered)
        self.settled(new)
        fresh = self.everything(new)
        [workspace] = [path for path in fresh if path.startswith("/App/terminal/")]
        for version in STORED:
            with self.subTest(version):
                life = self.of(version)
                now = self.everything(life)
                like = {path: path for path in fresh if path.count("/") <= 2 and not path.startswith("/Agent/")} | {path: path for path in now if path in (
                    "/App/chat/harness:@user", "/Agent/behavior_tree", "/Agent/blackboard", "/Agent/memory", *(f"/Agent/{name}" for name in LOOK))}
                like |= {path: "/Agent/behavior_tree/1" for path in now if path.startswith("/Agent/behavior_tree/")} | {path: "/Agent/memory/1" for path in now if path.startswith("/Agent/memory/")}
                if version != BEFORE_TICKS:
                    like[PAPERS] = workspace
                self.assertLessEqual({"/App", "/Agent", "/App/terminal", "/Agent/behavior_tree/1", "/Agent/memory", *(f"/Agent/{name}" for name in LOOK)}, set(like))
                if version == FIRST:  # there the Agent was to ask before it had a command executed, and participants could decide otherwise: that is for them to say
                    for path in ("/App/terminal", PAPERS):
                        self.assertNotIn("/Agent", now[path]["permissions"]["execute"])
                        now[path]["permissions"]["execute"]["/Agent"] = True
                for path, other in like.items():
                    for part in ("programs", "permissions"):
                        self.assertEqual(json.dumps(now[path][part], sort_keys=True).replace(PAPERS, workspace), json.dumps(fresh[other][part], sort_keys=True), (path, part))
                    if path.startswith("/App") or path in ("/Agent", "/Agent/blackboard", "/Agent/memory"):
                        self.assertEqual(set(now[path]), set(fresh[other]), path)
                self.assertEqual([(one["event"], one["program"], one.get("every")) for one in now["/Agent"]["waits"]], [(one["event"], one["program"], one.get("every")) for one in fresh["/Agent"]["waits"]])
                self.assertEqual(now["/Agent"][initial.BROUGHT], initial.VERSION)

    def test_who_made_something_and_what_it_says(self):
        """What the components contain, as versions 11 to 14 had it: it said who made something by another name in each, and what was said as `text` and `files`."""
        life = self.life("ada")
        self.settled(life)
        file = life.chats.keep("a.gif", "image/gif", b"GIF89a")

        def enters(component, kind, content, **more):
            occurred = life.world_event(exchanged(component, kind, participant=on_host(USER), content=content, **more), wait=20)
            self.assertTrue(occurred.entered, occurred.reason)

        post, said = "/App/moments/mail:p", {"blocks": [{"type": "text", "text": "look"}, of_the_store(file["id"], file["name"], "image/gif", 6)]}
        enters("chat", "message", said)
        enters("group_chat", "message", {"group": {"platform": "commons", "group": "lounge"}, "message": said})
        life.world_event(exchanged("moments", "post", participant={"platform": "mail", "account": "bo"}, content={"id": "p", "post": said}), wait=20)
        enters("moments", "comment", said, object=post)
        enters("moments", "like", None, object=post)
        enters("showcase", "work", {"title": "Rain", "kind": "text", "body": "it rains"})
        enters("showcase", "comment", {"text": "wet"}, object="/App/showcase/1")
        enters("calendar", "create", {"text": "tea", "time": 9e9})
        enters("tasks", "create", {"text": "later", "appears": 9e9})
        enters("browser", "subscribe", {"url": "http://a.test/feed"})
        (folder := self.root / "papers").mkdir()
        enters("terminal", "connect", {"place": {"folder": str(folder)}, "title": "papers", "system": "Windows", "shell": "powershell", "here": True, "instructions": None})
        self.settled(life)
        now = self.everything(life)
        [liked] = [path for path, own in now.items() if own.get("kind") == "like"]
        [workspace] = [path for path in now if path.startswith("/App/terminal/")]
        with_files = {"/App/chat/harness:@user/1": "sender", "/App/group_chat/commons:lounge/1": "sender", post: "participant", f"{post}/1": "participant"}
        was = with_files | {liked: "participant", "/App/showcase/1": "publisher", "/App/showcase/1/1": "commenter", "/App/calendar/1": "creator", "/App/browser/http:%2F%2Fa.test%2Ffeed": "creator", workspace: "creator"}
        named = {"id": file["id"], "name": file["name"], "type": "image/gif", "size": 6}
        with life._world_lock, life.world._changing():
            world = life.world
            for path, name in was.items():
                obj = world.resolve(path)
                own = {name if field == "by" else field: value for field, value in world.content(obj).items()}
                if path in with_files:
                    own["content"] = {field: value for field, value in own["content"].items() if field != "blocks"} | {"text": "look", "files": [named]}
                    world._remove(world.resolve(f"{path}/attachment-1"))
                world._change(obj, own)
            own = world.content(tasks := world.resolve("/App/tasks"))
            [(number, later)] = own["coming"].items()  # one that has not appeared is no object
            world._change(tasks, own | {"coming": {number: later | {"task": {"creator" if name == "by" else name: value for name, value in later["task"].items()}}}})
            world._change(agent := world.resolve("/Agent"), world.content(agent) | {initial.BROUGHT: 11})
        last = life._last_execution()
        life.close()
        life = self.opened(None, "ada")
        then = self.everything(life)
        self.assertEqual({path: then[path].get("by") for path in was}, {path: now[path]["by"] for path in was})
        self.assertEqual({path for path in then.keys() | now.keys() if path.startswith("/App") and then.get(path) != now.get(path)}, set())
        life.close()
        life = self.life("ada")
        self.settled(life)
        done = [(one.path, one.program) for one in self.records(life, after=last)]  # what the tasks do after each version is no signal, so the model is not woken
        self.assertEqual((done, life.given_ask.asked), ([("/App/tasks", "renewed")], []))

    def test_what_was_written_of_what_came_is_as_it_is_written_now(self):
        for version in STORED[1:]:
            with self.subTest(version):
                life = self.opened(version, f"of-{version}")
                now = self.everything(life)
                situations = [own["situation"]["items"] for path, own in now.items() if path.startswith("/Agent/memory/") and "situation" in own] + [now["/Agent/blackboard"]["items"]]
                self.assertGreater(len(situations), 5)
                known = {change.object.id for one in life.world.executions() for change in one.changed}
                with life._world_lock:
                    known |= {life.world.resolve(path).id for path in now}
                for items in situations:
                    kinds = [one["what"] for one in items]
                    self.assertNotIn(CLOCK_EVENT, kinds)
                    self.assertEqual((kinds.count(situation.CLOCK), kinds.count(situation.TIME_OF_DAY)), (1, 1))
                    for one in items:
                        if situation.arrives(one["what"]) and one["object"] is not None:
                            self.assertIn(one["id"], known)
                self.assertEqual((now["/Agent"][EXECUTED], now["/Agent"][TICKS]), ([], {}))

    def test_what_grew_is_as_it_grows_now(self):
        life = self.opened(WITH_GROWN)
        now = self.everything(life)
        with life._world_lock:
            grown = growth.all_that_grew(life.world, life.world.resolve("/Agent/behavior_tree"))
        grown = {path: now[path] for path in grown if path in now}
        self.assertGreater(len(grown), 10)
        for path, own in grown.items():
            self.assertFalse(nodes.wakes(own), path)
            for judgment in own["condition"]:
                self.assertTrue(judgment["item"].get("id") or judgment["item"].get("no_object"), (path, judgment))
                self.assertNotEqual(judgment["item"]["what"], situation.CLOCK)
        self.assertEqual([path for path, own in now.items() if path.startswith("/Agent/behavior_tree/") and own["kind"] != nodes.LEAF], ["/Agent/behavior_tree/1"])  # those had waked the model
        added = [own for path, own in now.items() if path.startswith("/Agent/behavior_tree/1/") and own["condition"][0]["item"] == {"what": "external event chat/reaction", "object": "/App/chat"}]
        self.assertEqual(len(added), 1)  # which the model did, and it says what the model said


class KeptTests(UpgradeCase):
    def test_what_was_said_and_done_stays(self):
        for version in STORED[1:]:
            with self.subTest(version):
                life = self.opened(version, f"of-{version}")
                self.assertEqual(self.content(life, "/tool")["programs"], {"go": "def run(me, arguments): return 7"})
                notes = [own["text"] for path, own in self.everything(life).items() if path.startswith("/Agent/memory/") and "text" in own]
                self.assertIn("noted by the model", notes)
                self.assertEqual(self.content(life, PAPERS)["place"], {"folder": "C:\\old\\papers"})
                first = self.content(life, "/App/chat/harness:@user/1")
                self.assertEqual((first["by"], first["content"]), (on_host(USER), {"blocks": [{"type": "text", "text": "hello"}]}))
                life.close()
                life = self.of(version, lay=False)
                self.assertEqual([row["text"] for row in life.world_chat.page("main")["records"]], ["hello", "hello back", "note", "tool", "nothing", "nothing"])
                life.given_ask.asked.clear()
                self.assertTrue(life.world_event(exchanged("chat", "message", participant=on_host(USER), content={"text": "and now"}), wait=20).entered)
                self.settled(life)
                self.assertTrue(any("and now" in text for text in life.given_ask.texts()))

    def test_a_task_that_has_not_appeared_is_no_object_any_more(self):
        """There each task of the introduction was an object from the beginning. What had appeared stays, and the others are created when they appear, and wake the model by their signals."""
        def there():
            return {path: self.content(life, path)["group"] for path in map("/App/tasks/{}".format, self.names(life, "/App/tasks"))}

        for version in STORED:
            with self.subTest(version):
                life = self.opened(version, id := f"of-{version}")
                began, last = self.content(life, "/App/tasks")["began"], max((one.time for one in life.world.executions(limit=1, latest_first=True)), default=None)
                before = there()
                life.close()
                now = max(began or 0, last or 0) + 1
                life = self.made(Identity(id), clock=lambda: now)
                life.start()
                self.settled(life)
                stays = there()
                self.assertEqual(stays, {path: group for path, group in before.items() if group in (None, 1)})
                life.given_ask.asked.clear()
                began = self.content(life, "/App/tasks")["began"]
                for group, day in ((2, 1), (3, 3)):
                    now = programs._morning(began, day)
                    self.settled(life)
                    new = [path for path, its in there().items() if its == group]
                    self.assertEqual(len(new), 3 if group == 2 else 2)
                    self.assertFalse(set(new) & set(before))
                    self.assertTrue(any(new[0] in text for text in life.given_ask.texts()))
                self.assertLessEqual(set(stays), set(there()))

    def test_what_it_wears(self):
        for version in STORED:
            with self.subTest(version):
                life = self.of(version)
                worn = set(self.names(life, "/Agent")) - set(accessories.OWN_PARTS)
                self.assertLessEqual(LOOK, worn)
                self.assertEqual("hat" in worn, version == WITH_ACCESSORIES)
        self.call(life := self.lives[STORED.index(WITH_ACCESSORIES)], "/Agent", "take_off", name="hat")
        life.close()
        life = self.life(life.identity.id)
        self.settled(life)
        self.assertNotIn("hat", self.names(life, "/Agent"))

    def test_it_is_done_once_without_an_execution(self):
        for version in STORED:
            with self.subTest(version):
                lay(Identity(f"of-{version}"), version)
                with closing(sqlite3.connect(Identity(f"of-{version}").world_storage / "world.db")) as db:
                    [[last]] = db.execute("SELECT coalesce(max(number), 0) FROM executions")
                life = self.opened(None, f"of-{version}")
                self.assertEqual(list(life.world.executions(last)), [])
                there = self.everything(life)
                life.close()
                with mock.patch.object(World, "upgrading", side_effect=AssertionError):
                    self.assertEqual(self.everything(self.opened(None, f"of-{version}")), there)

    def test_what_is_new_comes_to_the_last_node_however_hard_that_was_to_trigger(self):
        """The least signal there is, of an object that was not there, wakes the model."""
        for version, threshold in ((FIRST, 50.0), (WITH_GROWN, 50.0), (WITH_GROWN, None)):
            with self.subTest(version, threshold=threshold):
                life = self.opened(version, id := f"of-{version}-{int(threshold or 0)}")
                life.close()
                self.as_an_earlier_version_left_it(life.identity, threshold)
                life = self.life(id)
                self.settled(life)
                life.given_ask.asked.clear()
                with mock.patch.object(signals, "received", lambda whole, distance: whole if distance == 0 else signals.LEAST_RECEIVED):
                    with life._world_lock, life.world._changing():
                        life.world._create(life.world.resolve("/App"), "new", {})
                    self.settled(life)
                self.assertEqual(sum("/App/new" in text for text in life.given_ask.texts()), 1)

    def as_an_earlier_version_left_it(self, identity, threshold):
        """The version before nodes knew whether they are the last. The last has this threshold, or the one it had."""
        with closing(sqlite3.connect(identity.world_storage / "agent.db")) as db, db:
            for key, text in db.execute("SELECT rowid, content FROM objects").fetchall():
                own = json.loads(text)
                if initial.BROUGHT in own:
                    own[initial.BROUGHT] = 11
                elif own.get("kind") == nodes.LEAF and nodes.wakes(own) and own["condition"][0]["item"] == nodes.CAUSE:
                    own.pop(nodes.HANDLES_REST, None)
                    own["condition"][0]["threshold"] = threshold or own["condition"][0]["threshold"]
                else:
                    continue
                db.execute("UPDATE objects SET content = ? WHERE rowid = ?", (json.dumps(own), key))

    def test_cut_short_the_world_is_as_it_was(self):
        for version in STORED:
            with self.subTest(version):
                identity = Identity(f"of-{version}")
                with mock.patch.object(life_world, "upgrade"):  # its files alone are as new ones
                    self.opened(version, identity.id).close()
                before = stored(identity)
                with mock.patch("harness_agent.agent.upgrade._Agent.upgrade", side_effect=OSError("cut")), mock.patch("builtins.print"), mock.patch("traceback.print_exc"):
                    life = self.made(identity)
                    life._open_world()
                    self.assertIsNone(life.world)
                    life.close()
                self.assertEqual(stored(identity), before)
                life = self.of(version, lay=False)
                self.assertEqual(self.content(life, "/Agent")[initial.BROUGHT], initial.VERSION)


del LifeWorldCase, UpgradeCase


if __name__ == "__main__":
    unittest.main()
