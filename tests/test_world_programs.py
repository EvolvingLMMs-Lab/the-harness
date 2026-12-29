"""Programs of the objects of one agent's world (harness_agent.world): nothing changes but by an execution, an
execution changes only its own object, calls follow what the called object allows, and all of it holds or none."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.world import (EXTERNAL_EVENT, Event, Failed, NoSuchObject, NoSuchProgram, Refused, WorkDirectory, World, WorldError,
                                 programs)
from harness_agent.world.sandbox import source_error
from test_world_objects import WorldCase, everything, execute

CALL = "def run(me, a):\n    return me.call(a['path'], a['program'], a.get('with'))"
PUT = """
def run(me, a):
    content = me.content()
    content[a['field']] = a['value']
    me.change(content)
"""
GET = "def run(me, a):\n    return me.content()[a['field']]"


def source(body):
    return "def run(me, a):\n" + textwrap.indent(textwrap.dedent(body).strip(), "    ")


def having(permissions=None, fields=None, **sources):
    return dict(fields or {}) | {"programs": sources} | ({} if permissions is None else {"permissions": permissions})


class ProgramCase(WorldCase):
    def setUp(self):
        super().setUp()
        self.dir = self.work()
        self.w = self.world(top_level={"work": WorkDirectory(self.dir)})

    def begin(self, **objects):
        """The world begins with these objects at the top level."""
        with self.w.initial_state() as state:
            return [state.create(None, name, content) for name, content in objects.items()]

    def disk(self):
        """Every byte of the world: its own folder and the directory attached to it, but not where SQLite notes who reads."""
        return {str(file): hashlib.sha256(file.read_bytes()).hexdigest() if file.is_file() else None
                for at in ("world", "work") for file in sorted((self.base / at).rglob("*")) if not file.name.endswith("-shm")}

    def records(self):
        return list(self.w.executions())

    def refused(self, kind, obj, program, arguments=None, saying=""):
        """The execution fails, and the disk and the records are as they were."""
        self.w.begin()
        before = self.disk(), len(self.records())
        with self.assertRaisesRegex(kind, saying):
            execute(self.w, obj, program, arguments)
        self.assertEqual((self.disk(), len(self.records())), before)


class ExecutionTests(ProgramCase):
    def test_a_number_is_drawn_for_a_name(self):
        [a] = self.begin(a=having(draw=source("return [me.drawn(name) for name in a['names']]")))
        first = execute(self.w, a, "draw", {"names": ["x", "y", "x"]})
        self.assertEqual((first[0], first[0] == first[1]), (first[2], False))
        self.assertTrue(all(0 <= number < 1 for number in first))
        self.assertEqual(self.w.drawn("x"), first[0])
        self.assertNotEqual(self.world("other").drawn("x"), first[0])

    def test_a_content_that_stays_the_same_is_no_change(self):
        [a] = self.begin(a=having(fields={"n": 1}, put=PUT))
        for value, changed in ((1, []), (2, ["/a"]), (2, [])):
            execute(self.w, a, "put", {"field": "n", "value": value})
            self.assertEqual([one.path for one in self.records()[-1].changed], changed)

    def test_programs_are_listed_and_executed(self):
        [a] = self.begin(a=having(fields={"n": 2, "text": GET}, double=source("return me.content()['n'] * 2 + a['more']"),
                                  broken="def run(me, a) return 1", other="def go(): pass", number=7))
        self.assertEqual(self.w.programs(a), ["double"])
        self.assertEqual(execute(self.w, a, "double", {"more": 1}), 5)
        for name in ("missing", "text", "n", "broken", "other", "number", "programs", None, 7):
            with self.subTest(name=name):
                self.refused(NoSuchProgram, a, name)

    def test_the_programs_of_an_object_follow_from_its_content_now(self):
        a, b = self.begin(a=having(call=CALL), b=having(fields={"x": 1}, put=PUT))
        asked = {"path": "/b", "program": "get", "with": {"field": "x"}}
        self.refused(NoSuchProgram, a, "call", asked)
        execute(self.w, b, "put", {"field": "programs", "value": {"put": PUT, "get": GET}})
        self.assertEqual(self.w.programs(b), ["put", "get"])
        self.assertEqual(execute(self.w, a, "call", asked), 1)

    def test_every_change_has_a_record_and_nothing_else_writes(self):
        a, b = self.begin(a=having(call=CALL), b=having(
            fields={"x": 1}, put=PUT, add=source("return me.create(a['name'], {'text': 'new'})"),
            top=source("me.create_at_top_level('t')"), drop=source("me.remove(a['name'])"), leave=source("me.remove()")))
        self.assertEqual(self.records(), [])

        still = self.disk()
        for path, obj in everything(self.w).items():
            self.w.content(obj), self.w.programs(obj), self.w.container(obj), self.w.resolve(path)
        self.assertEqual(self.disk(), still)
        with World(self.base / "world", clock=self.world_clock, top_level={"work": WorkDirectory(self.dir)}) as again:
            self.assertEqual(set(everything(again)), set(everything(self.w)))
        self.assertEqual(self.disk(), still)  # nor does opening and closing it

        seen = []
        for program, arguments, how, path in (
                ("put", {"field": "x", "value": 2}, "changed", "/b"), ("add", {"name": "n"}, "created", "/b/n"),
                ("top", {}, "created", "/t"), ("drop", {"name": "n"}, "removed", "/b/n"),
                ("leave", {}, "removed", "/b")):
            before = {at: (obj, self.w.content(obj)) for at, obj in everything(self.w).items()}
            execute(self.w, a, "call", {"path": "../b", "program": program, "with": arguments})
            after = {at: (obj, self.w.content(obj)) for at, obj in everything(self.w).items()}
            self.assertEqual({at for at in before | after if before.get(at) != after.get(at)}, {path})
            outer, inner = self.records()[len(seen):]
            seen += [outer, inner]
            self.assertEqual((outer.cause, outer.object, outer.program, outer.changed),
                             (Event(EXTERNAL_EVENT), a, "call", []))
            self.assertEqual((inner.cause.number, inner.cause.object, inner.cause.path, inner.cause.program),
                             (outer.number, a, "/a", "call"))
            self.assertEqual((inner.object, inner.path, inner.program, inner.arguments), (b, "/b", program, arguments))
            self.assertEqual([(change.how, change.path) for change in inner.changed], [(how, path)])
            self.assertEqual(inner.changed[0].object, (after if path in after else before)[path][0])
        self.assertEqual([record.number for record in seen], list(range(1, 11)))
        with World(self.base / "world", clock=self.world_clock, top_level={"work": WorkDirectory(self.dir)}) as again:
            self.assertEqual(list(again.executions()), seen)
            self.assertEqual(list(again.executions(after=8)), seen[8:])

    def test_the_initial_state_ends_when_the_world_begins(self):
        with self.assertRaises(ZeroDivisionError), self.w.initial_state() as state:
            state.create(None, "a"), state.create(None, "f", {"data": b"x"}), state.create(self.w.resolve("/src"), "g", {})
            1 / 0
        self.assertEqual(self.w.programs(self.w.resolve("/src")), ["create", "remove", "change_permissions"])
        self.assertFalse((self.dir / "f").exists() or (self.dir / "src" / "g").exists())
        with self.assertRaises(NoSuchObject):
            self.w.resolve("/a")
        [a] = self.begin(a=having(go=source("return 1")))
        self.begin(b=None)
        with self.assertRaises(Refused):
            state.create(None, "late")
        self.w.begin()
        still = self.disk()
        with self.assertRaises(Refused), self.w.initial_state():
            self.fail("the world has begun")
        self.assertEqual(self.disk(), still)

    def test_values_are_json_or_bytes_and_come_back_from_the_record(self):
        [a] = self.begin(a=having(echo=source("a['list'].append(4)\nreturn a"), pair=source("return (1, 2)"),
                                  me=source("return me"), deep=source("x = []\nfor _ in range(60):\n    x = [x, x]\nreturn x")))
        given = {"list": [1, None, True, 2.5], "$bytes": b"\x00\xff", "$": {"$bytes": "text"}, "s": "\ud800"}
        self.assertEqual(execute(self.w, a, "echo", given), given | {"list": [1, None, True, 2.5, 4]})
        self.assertEqual(given["list"], [1, None, True, 2.5])
        [record] = self.records()
        self.assertEqual(record.arguments, given)
        self.assertEqual(record.result, given | {"list": [1, None, True, 2.5, 4]})
        for name in ("pair", "me", "deep"):
            self.refused(Failed, a, name, saying="a value")
        for wrong in ({"x": object()}, {"x": float("nan")}, {1: 2}):
            self.refused(Refused, a, "echo", wrong)


class OwnContentOnlyTests(ProgramCase):
    def test_no_source_reaches_another_object_but_through_its_programs(self):
        attempts = [
            "me.change('/b', {})",
            "me.content('/b')['x'] = 2",
            "me.create('../b/n')",
            "me.create('b/n')",
            "me.remove('../b')",
            "me.remove('/b')",
            "me.remove('b')",
            "me.create_at_top_level('b')",
            "me.create_at_top_level('b/n')",
            "me.object('/b').change({})",
            "me.id('/b').change({})",
            "me.call('/b', 'change', {'x': 2})",
            "me.call('/b', 'content')",
            "me.world.apply(1)",
            "me._world._change(1, {})",
            "me._tree._world._own.change('2', {})",
            "me._execution.changed.append(1)",
            "me.change.__self__._world",
            "me.change.__globals__",
            "me.__class__",
            "getattr(me, '_world')",
            "vars(me)",
            "type(me)",
            "'{0._world}'.format(me)",
            "str.format('{0._world}', me)",
            "f'{me._world}'",
            "import sqlite3",
            "open('world.db', 'wb')",
            "__builtins__['open']",
            "[x for x in ().__class__.__bases__]",
            "me.content = 1",
            "try:\n    me.nothing\nexcept Exception as e:\n    e.obj._world",
            "try:\n    1 / 0\nexcept Exception as e:\n    e.__traceback__",
            "match me:\n    case Exception(__class__=c): pass",
            "match 'a':\n    case str(__class__=c): c.x = 1",
        ]
        sources = {f"p{number}": source(text) for number, text in enumerate(attempts)}
        a, b = self.begin(a=having(call=CALL, **sources), b=having(fields={"x": 1}, put=PUT))
        kept = self.w.content(b)
        for number, text in enumerate(attempts):
            with self.subTest(text):
                self.refused(WorldError, a, f"p{number}")
        self.assertEqual(self.w.content(b), kept)
        execute(self.w, a, "call", {"path": "/b", "program": "put", "with": {"field": "x", "value": 2}})
        self.assertEqual(self.w.content(b), kept | {"x": 2})

    def test_what_a_program_is_given_is_a_copy(self):
        a, b = self.begin(a=having(fields={"list": [1]}, go=source("""
            me.content()['list'].append(2)
            got = me.call('/b', 'get', {'field': 'list'})
            got.append(2)
            mine = {'list': got}
            me.call('/b', 'keep', mine)
            mine['list'].append(3)
        """)), b=having(fields={"list": [1]}, get=GET, keep=source("a['list'].append(9)")))
        before = self.w.content(a), self.w.content(b)
        execute(self.w, a, "go")
        self.assertEqual((self.w.content(a), self.w.content(b)), before)
        self.assertEqual([record.arguments for record in self.records()][2], {"list": [1, 2]})

    def test_only_its_own_program_puts_an_object_into_a_container(self):
        add = source("me.create(a['name'], {'text': a['text']})")
        a, box = self.begin(a=having(call=CALL, force=source("me.create(a['path'] + '/n')"),
                                     own=source("me.create('n')")), box=having(add=add))
        asked = {"path": "/box", "program": "add", "with": {"name": "n", "text": "hi"}}
        execute(self.w, a, "call", asked)
        self.assertEqual(self.w.content(self.w.resolve("/box/n")), {"text": "hi", "permissions": {"*": {"*": True}}})
        self.refused(Refused, a, "force", {"path": "/box"})
        execute(self.w, a, "own")
        self.assertEqual([name for name, _ in self.w.components(box)], ["n"])  # its own object went into itself
        self.assertEqual([name for name, _ in self.w.components(a)], ["n"])

    def test_what_a_program_can_read_of_others(self):
        a, b = self.begin(a=having(look=source("""
            return [me.path(), me.path('../b'), me.path('/none'), me.path('/'), me.id('/b'), me.id('/none'),
                    me.components('/'), me.components('/src'), me.components(), me.programs('/b'), me.programs('/notes.txt')]
        """)), b=having(fields={"x": 1}, put=PUT, bad="x"))
        self.assertEqual(execute(self.w, a, "look"), [
            "/a", "/b", None, "/", b.id, None, ["a", "b", "notes.txt", "src"], ["deep", "main.py"], [], ["put"], ["read", "write", "remove", "read_as_text", "change_permissions"]])

    def test_a_program_that_never_ends_is_stopped(self):
        [a] = self.begin(a=having(
            loop=source("while True:\n    pass"), stubborn=source("try:\n    while True:\n        pass\nfinally:\n    return 1"),
            power=source("x = 9\nfor _ in range(9):\n    x **= 9999"), shift=source("x = [1]\nx[0] <<= 10 ** 12")))
        for name in ("loop", "stubborn", "power", "shift"):
            with self.subTest(name):
                self.refused(WorldError, a, name)


class SandboxTests(unittest.TestCase):
    def test_nothing_rebinds_the_step_counter(self):
        for text in ("_guard_tick = 1", "match 1:\n    case _guard_tick: pass", "match [1]:\n    case [*_guard_tick]: pass",
                     "def _guard_iter(x): return x", "for _guard_tick in a: pass", "lambda _guard_tick: 1",
                     "del _guard_tick", "(_guard_tick := 1)"):
            with self.subTest(text):
                self.assertTrue(source_error(source(text), ("me", "a")))


class PermissionTests(ProgramCase):
    def three(self, permissions=None):
        return self.begin(a=having(call=CALL), c=having(call=CALL),
                          b=having(permissions, {"x": 1}, get=GET, put=PUT, forbid=source("""
                              content = me.content()
                              rules = content['permissions'].setdefault(a['program'], dict(content['permissions']['*']))
                              rules[me.id(a['who'])] = False
                              me.change(content)
                          """)))

    GET_X = {"program": "get", "with": {"field": "x"}}

    def test_absolute_and_relative_paths_reach_a_program(self):
        a, _, b = self.three()
        for path in ("/b", "b", "./b", "../b", "a/../b", "/b/."):  # the current location is the top level
            self.assertEqual(execute(self.w, a, "call", {"path": path} | self.GET_X), 1)
        for path in ("/", ".", "/none", "none", "a/b", ""):
            self.refused(WorldError, a, "call", {"path": path} | self.GET_X)

    def test_an_object_can_refuse_one_other(self):
        a, c, b = self.three()
        asked = {"path": "/b"} | self.GET_X
        execute(self.w, b, "forbid", {"program": "get", "who": "/a"})
        self.refused(Refused, a, "call", asked, "does not let '/a' call 'get'")
        self.assertEqual(execute(self.w, c, "call", asked), 1)
        execute(self.w, a, "call", {"path": "/b", "program": "put", "with": {"field": "y", "value": 1}})  # another program
        # Through a third object it is that object that calls.
        self.assertEqual(execute(self.w, a, "call", {"path": "/c", "program": "call", "with": asked}), 1)

    def test_an_object_can_let_only_one_other_call(self):
        with self.w.initial_state() as state:
            a, c = state.create(None, "a", having(call=CALL)), state.create(None, "c", having(call=CALL))
            state.create(None, "b", having({"get": {"*": False, a.id: True}}, {"x": 1}, get=GET))
        self.assertEqual(execute(self.w, a, "call", {"path": "/b"} | self.GET_X), 1)
        self.refused(Refused, c, "call", {"path": "/b"} | self.GET_X)

    def test_only_its_own_programs_change_what_an_object_allows(self):
        a, c, b = self.three({"get": {"*": False}, "put": {"*": False}, "forbid": {"*": False}})
        opened = {"field": "permissions", "value": {"*": {"*": True}}}
        for program, arguments in (("put", opened), ("forbid", {"program": "get", "who": "/c"})):
            self.refused(Refused, a, "call", {"path": "/b", "program": program, "with": arguments})
        execute(self.w, b, "put", {"field": "permissions", "value": {"get": {"*": False}, "put": {a.id: True, "*": False}}})
        self.refused(Refused, c, "call", {"path": "/b", "program": "put", "with": opened})
        execute(self.w, a, "call", {"path": "/b", "program": "put", "with": opened})
        self.assertEqual(execute(self.w, c, "call", {"path": "/b"} | self.GET_X), 1)

    def test_whoever_creates_an_object_gives_its_first_permissions_and_has_no_other_part_in_it(self):
        [a] = self.begin(a=having(call=CALL, make=source("me.create('n', a)")))
        execute(self.w, a, "make", having({"get": {"*": False}}, {"x": 1}, get=GET))
        self.refused(Refused, a, "call", {"path": "/a/n"} | self.GET_X)

    def test_an_object_that_takes_the_place_of_another_is_another_object(self):
        with self.w.initial_state() as state:
            old = state.create(None, "old", having(call=CALL, leave=source("me.remove()")))
            state.create(None, "b", having({"get": {"*": False, old.id: True}}, {"x": 1}, get=GET))
            maker = state.create(None, "maker", having(make=source("me.create_at_top_level('old', a)")))
        self.assertEqual(execute(self.w, old, "call", {"path": "/b"} | self.GET_X), 1)
        execute(self.w, old, "leave")
        execute(self.w, maker, "make", having(call=CALL))
        self.refused(Refused, self.w.resolve("/old"), "call", {"path": "/b"} | self.GET_X)

    def test_permissions_that_cannot_be_read_allows_nothing(self):
        for number, permissions in enumerate(("junk", ["get"], {"get": "all"}, {"get": True}, {"get": {"*": 1}})):
            with self.subTest(permissions), World(self.base / f"w{number}", clock=self.world_clock) as world:
                with world.initial_state() as state:
                    a = state.create(None, "a", having(call=CALL))
                    state.create(None, "b", having(permissions, {"x": 1}, get=GET))
                with self.assertRaises(Refused):
                    execute(world, a, "call", {"path": "/b"} | self.GET_X)


class AllOrNothingTests(ProgramCase):
    def test_a_failure_after_all_that_undoes_it(self):
        step = source("""
            me.change(me.content() | {'x': 2})
            me.create('n')
            me.create_at_top_level('from ' + a['to'][0].replace('/', ''))
            me.call('/notes.txt', 'write', {'data': 'changed'.encode()})
            me.call('/src', 'create', {'name': 'dir'})
            me.call('/src/dir', 'create', {'name': 'f', 'data': 'x'.encode()})
            me.call('/src', 'remove', {'name': 'dir'})
            me.call('/src', 'remove')
            me.create_at_top_level('src', {'data': 'a file now'.encode()})
            me.call(a['to'][0], 'next', {'to': a['to'][1:]})
        """)
        caught = source("""
            me.change({'x': 3})
            try:
                me.call(a['to'][0], 'next', {'to': a['to'][1:]})
            finally:
                1 / 0
        """)
        a, *_ = self.begin(a=having(next=caught), b=having(next=step), c=having(next=source("me.remove()\n1 / 0")))
        self.refused(Failed, a, "next", {"to": ["/b", "/c"]}, "'next' of '/a': ZeroDivisionError")
        self.assertEqual(self.w.content(self.w.resolve("/a"))["programs"], {"next": caught})

    def test_a_large_failed_execution_leaves_the_bytes_as_they_were(self):
        [a] = self.begin(a=having(fill=source("""
            for n in range(400):
                me.create('n' + str(n), {'text': 'x' * 20000})
            if a['fail']:
                1 / 0
        """)))
        def files():  # SQLite's log has what did not fit into the memory, and nobody finds it there
            return {file: found for file, found in self.disk().items() if not file.endswith("-wal")}

        still = files(), len(self.records())
        with self.assertRaises(Failed):
            execute(self.w, a, "fill", {"fail": True})
        self.assertEqual((files(), len(self.records()), list(self.w.components(a))), (*still, []))
        execute(self.w, a, "fill", {"fail": False})
        self.assertEqual(len(list(self.w.components(a))), 400)

    def test_calls_go_only_so_deep(self):
        down = source("""
            me.change(me.content() | {'left': a['left']})
            if a['left']:
                me.call(me.path(), 'down', {'left': a['left'] - 1})
        """)
        [a] = self.begin(a=having(down=down))
        execute(self.w, a, "down", {"left": programs.CALL_DEPTH - 1})
        self.assertEqual(len(self.records()), programs.CALL_DEPTH)
        self.refused(Refused, a, "down", {"left": programs.CALL_DEPTH}, "inside one another")

    def test_an_execution_that_cannot_be_recorded_does_not_happen(self):
        [a] = self.begin(a=having(big=source("me.change({'x': 1})\nreturn 2 ** 16000")))
        self.refused(WorldError, a, "big")


class FileTests(ProgramCase):
    def test_a_file_changes_through_its_own_program(self):
        [a] = self.begin(a=having(call=CALL, force=source("me.change({'data': 'x'.encode()})")))
        note = self.w.resolve("/notes.txt")
        self.assertEqual(self.w.programs(note), ["read", "write", "remove", "read_as_text", "change_permissions"])
        execute(self.w, a, "call", {"path": "/notes.txt", "program": "write", "with": {"data": b"new\r\n"}})
        self.assertEqual((self.dir / "notes.txt").read_bytes(), b"new\r\n")
        outer, inner = self.records()
        self.assertEqual((inner.cause.object, inner.object, inner.arguments), (a, note, {"data": b"new\r\n"}))
        self.assertEqual([(change.how, change.object) for change in inner.changed], [("changed", note)])
        self.assertEqual(execute(self.w, note, "read"), b"new\r\n")
        execute(self.w, a, "force")  # it is an object of the world's own storage all the same
        self.assertEqual((self.w.content(a), execute(self.w, note, "read")), ({"data": b"x"}, b"new\r\n"))
        for wrong in ({}, {"data": "text"}, {"data": None}):
            self.refused(WorldError, note, "write", wrong)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["notes.txt", "src"])

    def test_what_a_crash_cuts_short_is_undone_or_done_when_the_world_is_opened(self):
        self.begin(a=having(call=CALL, all=source("""
            me.change(me.content() | {'x': 1})
            me.call('/notes.txt', 'write', {'data': 'changed'.encode()})
            me.call('/src', 'remove')
            me.create_at_top_level('src', {'data': 'a file now'.encode()})
            me.call('/src', 'die')
        """)))
        self.w.begin()
        self.w.close()
        before = self.disk()
        script = textwrap.dedent("""
            import os, sys
            from harness_agent.world import EXTERNAL_EVENT, Event, World, WorkDirectory
            class Dying(WorkDirectory):
                FILE_PROGRAMS = WorkDirectory.FILE_PROGRAMS | {"die": lambda me, a: sys.argv[3] == "inside" and os._exit(9)}
                def commit(self):
                    os._exit(9)
            world = World(sys.argv[1], clock=lambda: 0, top_level={"work": Dying(sys.argv[2])})
            world._execute_programs(Event(EXTERNAL_EVENT), [(world.resolve("/a"), "all", lambda: None)], {})
        """)
        for moment in ("inside", "committed"):
            with self.subTest(moment):
                died = subprocess.run([sys.executable, "-c", script, str(self.base / "world"), str(self.dir), moment],
                                      env=os.environ | {"PYTHONPATH": os.pathsep.join(sys.path)},
                                      capture_output=True, text=True, timeout=60)
                self.assertEqual(died.returncode, 9, died.stderr)
                self.assertEqual((self.dir / "notes.txt").read_bytes(), b"changed")
                with World(self.base / "world", clock=self.world_clock, top_level={"work": WorkDirectory(self.dir)}) as world:
                    if moment == "inside":
                        # The world is open, and SQLite has its log beside it as long as it is.
                        now = {file: found for file, found in self.disk().items() if not file.endswith("-wal")}
                        self.assertEqual(now, before)
                        self.assertEqual(list(world.executions()), [])
                    else:
                        self.assertEqual(len(list(world.executions())), 4)
                        self.assertEqual((self.dir / "src").read_bytes(), b"a file now")
                        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["notes.txt", "src"])
                        self.assertEqual([p.name for p in (self.base / "world").iterdir() if not p.name.endswith(("-wal", "-shm"))], ["world.db"])


if __name__ == "__main__":
    unittest.main()
