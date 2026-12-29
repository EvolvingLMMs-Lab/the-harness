"""What lies outside a world for each component of the App (harness_agent.runtime.life_component): one interface that all of them have, one way to read a world that is not
open, and one way to get what was missed. A real `Service` with a real `Life` for each agent; no model is asked."""

from __future__ import annotations

import ast
import contextlib
import io
import threading
import unittest
from pathlib import Path
from unittest import mock

from test_life_exchange import ExchangeCase, on_host
from test_life_world import until

from harness_agent.app import COMPONENTS, exchanged, storage
from harness_agent.runtime.life_component import LifeComponent, Missed
from harness_agent.runtime.life_world import _LifeWorldMixin
from harness_agent.runtime.who import USER

RUNTIME = Path(__file__).resolve().parents[1] / "packages" / "agent" / "harness_agent" / "runtime"


def tree(name):
    return ast.parse((RUNTIME / f"{name}.py").read_text(encoding="utf-8"))


def named(node):
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else None


class InterfaceTests(ExchangeCase):
    def test_every_component_has_it_and_the_world_names_none_of_them(self):
        parts = {name for name, part in vars(self.ada).items() if isinstance(part, LifeComponent)}
        self.assertEqual(({id(getattr(self.ada, name)) for name in parts}, len(self.ada.components)), ({id(part) for part in self.ada.components}, len(parts)))
        self.assertGreaterEqual(len(parts), len(COMPONENTS))
        # What the opening of a world, its going on and its being put aside have components do goes through the list.
        does = {name for name in vars(LifeComponent) if not name.startswith("_")}
        for function in (node for node in ast.walk(tree("life_world")) if isinstance(node, ast.FunctionDef)):
            for call in (node for node in ast.walk(function) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in does):
                self.assertNotIn(named(call.func.value), parts, f"life_world.{function.name} calls {ast.unparse(call.func)}")

    def test_a_component_that_is_added_is_told_all_of_it(self):
        told = []

        class Another(LifeComponent):
            def world_opened(self, folder):
                told.append("opened")

            def world_will_go_on(self):
                told.append("will go on")

            def world_goes_on(self):
                told.append("goes on")

            def bring_from(self, before):
                told.append(("from", before.component("chat").content()["programs"]["send"]))

        def with_another(life):
            life.components = (*life.components, Another(life))

        opens = _LifeWorldMixin._open_world
        self.service.close_life("ada")
        with mock.patch.object(_LifeWorldMixin, "_open_world", lambda life: (with_another(life), opens(life))[1]), contextlib.redirect_stdout(io.StringIO()):
            self.service.life("ada")
            self.assertTrue(until(lambda: "goes on" in told))
            self.assertEqual(told, ["opened", "will go on", "goes on"])
            self.service.close_life("ada")
            (self.ada.identity.world_storage / "world.db").write_bytes(b"this is no database" * 100)
            told.clear()
            self.service.life("ada")
            self.assertTrue(until(lambda: "goes on" in told))
        self.assertEqual(told, ["opened", ("from", {"native": "chat.send"}), "will go on", "goes on"])


class KindsOfConnectionTests(unittest.TestCase):
    def test_an_account_and_a_server_of_tools_are_asked_the_same_and_told_apart_in_one_place(self):
        kinds = {one.name: {each.name: ast.unparse(each.args) for each in one.body if isinstance(each, ast.FunctionDef)} for one in tree("connected_kinds").body if isinstance(one, ast.ClassDef)}
        asked = {name: [part.partition(":")[0].lstrip("_") for part in given.split(", ")] for name, given in kinds["Channels"].items()}
        self.assertGreater(len(asked), 8)
        for name, given in asked.items():
            self.assertEqual([part.partition(":")[0].lstrip("_") for part in kinds["Servers"][name].split(", ")], given, name)
        tells = [one.name for one in ast.walk(tree("life_connected")) if isinstance(one, ast.FunctionDef) and ("SERVER" in (text := ast.unparse(one)) or "'mcp'" in text)]
        self.assertEqual(tells, ["_of", "_of_row"])


class PutAsideTests(ExchangeCase):
    def test_it_is_opened_once_for_all_components(self):
        self.assertTrue(self.service.exchange.event("bo", "ada", "calendar", "create", content={"text": "tea", "time": self.ada.clock() + 9e5}).entered)
        self.service.close_life("ada")
        (self.ada.identity.world_storage / "world.db").write_bytes(b"this is no database" * 100)
        opened, begin = [], storage.ObjectStore.__init__
        with mock.patch.object(storage.ObjectStore, "__init__", lambda store, file, *more, **how: (opened.append(Path(file)), begin(store, file, *more, **how))[1]), \
                contextlib.redirect_stdout(io.StringIO()):
            ada = self.service.life("ada")
            self.assertTrue(until(lambda: [row["title"] for row in ada.calendar.rows()] == ["tea"]))
        now = {ada.world_folder / name for name in ("app.db", "agent.db")}
        self.assertEqual(sorted(file.name for file in opened if file not in now and file.name == "app.db"), ["app.db"])

    def test_nothing_else_opens_one(self):
        for file in RUNTIME.glob("*.py"):
            if file.stem not in ("unopened_world", "life_world"):
                called = {named(node.func) for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))) if isinstance(node, ast.Call)}
                self.assertNotIn("ObjectStore", called, file.stem)


class MissedTests(ExchangeCase):
    def test_whoever_tells_of_something_waits_for_nothing_and_it_is_looked_at_once(self):
        begun, go, seen = threading.Event(), threading.Event(), []
        self.addCleanup(go.set)
        missed = Missed(self.ada, "things", lambda of: iter([lambda: seen.append((of, 1)), lambda: seen.append((of, 2))]))
        self.ada.in_turn(lambda: (begun.set(), go.wait(20)))
        self.assertTrue(begun.wait(5))
        for of in ("a", "a", "b", "b", "a"):  # the last says how it is now, which is not what `b` said
            missed.look(of)
        self.ada.in_turn(lambda: seen.append("meanwhile"))
        self.assertEqual((seen, missed.over(0)), ([], False))
        go.set()
        self.assertTrue(missed.over(20))
        self.assertEqual([one for one in seen if one != "meanwhile"], [("a", 1), ("a", 2), ("b", 1), ("b", 2), ("a", 1), ("a", 2)])
        self.assertLess(seen.index("meanwhile"), 2)  # what comes to this life does not wait for all of them

    def test_what_cannot_be_got_is_said_and_the_rest_goes_on(self):
        seen = []

        def lacking(of):
            if of == "broken":
                raise OSError("the disk")
            yield lambda: seen.append(of)

        missed = Missed(self.ada, "things", lacking)
        with mock.patch.object(self.ada, "_world_warning") as warned:
            missed.look("broken")
            missed.look("whole")
            self.settled(self.ada)
        self.assertEqual((seen, [call.args for call in warned.call_args_list]), (["whole"], [("things are not all in the world: OSError: the disk",)]))

    def test_an_agent_does_not_wait_for_the_world_of_another(self):
        said = []
        with self.bo._world_lock:  # something in that world takes long
            for part in self.ada.components:
                if part.missed is not None:
                    part.missed.look()
            for _ in range(3):
                self.assertTrue(self.ada.world_event(exchanged("chat", "message", participant=on_host(USER), content={"text": "hi"}), wait=10).entered)
                said.append("hi")
        self.assertEqual(self.texts(self.ada, USER), said)

    def test_there_is_no_other_way(self):
        for name in ("world_moments", "world_showcase", "world_tasks", "life_group_chat"):
            used = {named(node) for node in ast.walk(tree(name))}
            self.assertIn("Missed", used, name)
            self.assertFalse(used & {"Thread", "Timer", "sleep"}, name)


if __name__ == "__main__":
    unittest.main()
