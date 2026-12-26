"""What the restricted source of a program may say, and what stops it while it runs (`world/sandbox.py`)."""

from __future__ import annotations

import ast
import textwrap
import time
import unittest

from harness_agent.world import sandbox
from harness_agent.world.sandbox import SandboxAbort, load_source, source_error

PARAMETERS = ("me", "a")


def source(body: str) -> str:
    return "def run(me, a):\n" + textwrap.indent(textwrap.dedent(body).strip(), "    ")


class Steps:
    """Counts steps and stops the run at a limit, as the caller of the sandbox does."""

    def __init__(self, limit: int = 20_000) -> None:
        self.limit = limit
        self.taken = 0

    def __call__(self) -> None:
        self.taken += 1
        if self.taken > self.limit:
            raise SandboxAbort(f"more than {self.limit} steps")


def run(code: str, me: object = None, a: object = None, steps: Steps | None = None) -> object:
    return load_source(code, PARAMETERS, steps or Steps())(me, a)


class RefusedSourceTests(unittest.TestCase):
    """Source that is refused before any of it runs."""

    def refused(self, code: object, saying: str) -> None:
        self.assertRegex(source_error(code, PARAMETERS), saying)
        if isinstance(code, str):
            steps = Steps()
            with self.assertRaisesRegex(ValueError, saying):
                load_source(code, PARAMETERS, steps)
            self.assertEqual(steps.taken, 0)

    def test_only_one_plain_run_with_the_given_parameters(self) -> None:
        for code, saying in (
            ("", "non-empty string"),
            (" \n", "non-empty string"),
            (None, "non-empty string"),
            (b"def run(me, a): pass", "non-empty string"),
            ("def run(me, a:\n", "syntax error"),
            ("def run(me, a):\n    return '\0'", "syntax error"),
            ("x = 1", "single top-level"),
            ("run = lambda me, a: 1", "single top-level"),
            ("async def run(me, a):\n    return 1", "single top-level"),
            ("if True:\n    def run(me, a): return 1", "single top-level"),
            ("def run(me, a): return 1\ndef run(me, a): return 2", "single top-level"),
            ("def run(me): return 1", "exactly 2 positional"),
            ("def run(me, a, b): return 1", "exactly 2 positional"),
            ("def run(me, a=1): return 1", "exactly 2 positional"),
            ("def run(me, a, /): return 1", "exactly 2 positional"),
            ("def run(me, a, *b): return 1", "exactly 2 positional"),
            ("def run(me, a, *, b=1): return 1", "exactly 2 positional"),
            ("def run(me, a, **b): return 1", "exactly 2 positional"),
            ("@len\ndef run(me, a): return 1", "decorators on 'run'"),
        ):
            with self.subTest(code):
                self.refused(code, saying)

    def test_the_parameters_are_those_of_the_caller(self) -> None:
        code = "def run(state, args, ctx):\n    return ctx"
        self.assertEqual(source_error(code, ("state", "args", "ctx")), "")
        self.assertRegex(source_error(code, PARAMETERS), "exactly 2 positional")

    def test_no_import_of_any_module(self) -> None:
        for text in ("import os", "import math", "import json as j", "from pathlib import Path", "from . import x",
                     "from math import *"):
            code = source("return 1")
            for where in (f"{text}\n{code}", code + "\n" + text, source(text) if "*" not in text else f"{text}\n{code}"):
                with self.subTest(where):
                    self.refused(where, r"Import(From)? is forbidden")
        self.refused(source("return __import__('os')"), "dunder identifier")

    def test_constructs_that_are_not_in_the_language(self) -> None:
        for body, construct in (
            ("class C:\n    pass", "ClassDef"),
            ("global x\nx = 1", "Global"),
            ("x = 1\ndef f():\n    nonlocal x\n    x = 2", "Nonlocal"),
            ("with a:\n    pass", "With"),
            ("yield 1", "Yield"),
            ("yield from a", "YieldFrom"),
            ("async def f():\n    pass", "AsyncFunctionDef"),
            ("match a:\n    case 1: pass", "Match"),
            ("@len\ndef f():\n    pass", "function decorators"),
            ("try:\n    x = 1\nexcept:\n    pass", "bare 'except:'"),
        ):
            with self.subTest(construct):
                self.refused(source(body), construct)

    def test_no_name_that_leads_out(self) -> None:
        self.assertLessEqual(
            {"open", "exec", "eval", "compile", "getattr", "setattr", "delattr", "globals", "locals", "vars", "dir",
             "type", "object", "super", "input", "breakpoint", "os", "sys", "subprocess", "socket", "importlib",
             "builtins", "BaseException", "SystemExit", "KeyboardInterrupt", "GeneratorExit"},
            sandbox._FORBIDDEN_NAMES,
        )
        for name in sorted(sandbox._FORBIDDEN_NAMES):
            for body in (f"return {name}", f"{name} = 1", f"def {name}(): pass", f"return lambda {name}: 1",
                         f"try:\n    pass\nexcept ValueError as {name}:\n    pass"):
                with self.subTest(body):
                    self.refused(source(body), "forbidden")
        self.refused(source("try:\n    pass\nexcept BaseException:\n    pass"), "'BaseException' is forbidden")
        self.refused(source("return __builtins__"), "dunder identifier")

    def test_no_attribute_that_leads_out(self) -> None:
        for body in ("return ().__class__.__bases__[0].__subclasses__()", "return me._hidden", "me._x = 1",
                     "del me._x"):
            with self.subTest(body):
                self.refused(source(body), "underscore attribute")
        self.assertLessEqual({"format", "format_map", "gi_frame", "f_globals", "f_back", "tb_frame", "mro"},
                             sandbox._FORBIDDEN_ATTRS)
        for name in sorted(sandbox._FORBIDDEN_ATTRS):
            with self.subTest(name):
                self.refused(source(f"return me.{name}"), rf"'\.{name}' is forbidden")

    def test_a_guarded_operator_takes_a_plain_name(self) -> None:
        for operator in ("*=", "**=", "<<="):
            for target in ("a[0]", "me.x"):
                with self.subTest(target + operator):
                    self.refused(source(f"{target} {operator} 9"), "take a plain name")

    def test_the_length_of_the_source(self) -> None:
        code = source("return 1") + "\n#"
        longest = code + "x" * (65_536 - len(code))
        self.assertEqual(source_error(longest, PARAMETERS), "")
        self.refused(longest + "x", "exceeds 65536 character limit")


class RunningSourceTests(unittest.TestCase):
    """Source that is accepted, and the limits it meets while it runs."""

    def test_the_builtins_are_a_fixed_list(self) -> None:
        self.assertEqual(set(sandbox._SAFE_BUILTINS), {
            "None", "False", "True", "bool", "int", "float", "str", "tuple", "list", "dict", "set", "frozenset",
            "len", "min", "max", "sum", "abs", "round", "sorted", "reversed", "enumerate", "zip", "all", "any",
            "isinstance", "range", "Exception", "ValueError", "KeyError", "IndexError", "TypeError",
            "ZeroDivisionError", "RuntimeError",
        })
        for name in ("print", "id", "iter", "next", "callable", "bytes", "map", "StopIteration"):
            with self.subTest(name), self.assertRaises(NameError):
                run(source(f"return {name}"))

    def test_ordinary_source_runs(self) -> None:
        code = textwrap.dedent("""
            FACTOR: int = 3

            def scaled(x: int, *more, by=FACTOR, **rest) -> int:
                return x * by

            def run(me: dict, a: dict) -> dict:
                total: int
                total = 0
                for x in [y for y in a['values'] if y > 0]:
                    total += scaled(x)
                n = 2
                n **= 5
                n <<= 1
                n *= 2
                text = 'ab' * 2
                while total > 100:
                    total -= 1
                try:
                    a['missing']
                except KeyError as err:
                    text += str(err)
                return {'total': total, 'n': n, 'text': text, 'last': max(a['values'], key=lambda v: -v)}
        """)
        self.assertEqual(source_error(code, PARAMETERS), "")
        self.assertEqual(run(code, a={"values": [4, -1, 5]}),
                         {"total": 27, "n": 128, "text": "abab'missing'", "last": -1})

    def test_one_run_leaves_nothing_for_the_next(self) -> None:
        code = "seen = []\ndef run(me, a):\n    seen.append(1)\n    return len(seen)"
        self.assertEqual([run(code), run(code)], [1, 1])

    def test_every_way_to_go_on_is_counted(self) -> None:
        for name, body in (
            ("while", "while True:\n    pass"),
            ("for", "for x in a:\n    pass"),
            ("comprehension", "return [x + y for x in range(1000) for y in range(1000)]"),
            ("generator", "return sum(x for x in a)"),
            ("recursion", "def f(n):\n    return f(n - 1) if n else 0\nreturn [f(50) for _ in range(5000)]"),
            ("lambda", "f = lambda x: x\nreturn [f(1) for _ in range(20000)]"),
            ("caught", "while True:\n    try:\n        while True:\n            pass\n    except Exception:\n        pass"),
            ("finally", "try:\n    while True:\n        pass\nfinally:\n    a = 1"),
        ):
            with self.subTest(name):
                started = time.perf_counter()
                with self.assertRaisesRegex(SandboxAbort, "more than 500 steps"):
                    run(source(body), a=iter(int, 1), steps=Steps(500))
                self.assertLess(time.perf_counter() - started, 1.0)

    def test_the_top_level_and_every_call_take_a_step(self) -> None:
        steps = Steps()
        entry = load_source("def f():\n    return 1\ndef run(me, a):\n    return f() + (lambda: 1)()", PARAMETERS, steps)
        self.assertEqual(steps.taken, 1)
        self.assertEqual((entry(None, None), steps.taken), (2, 4))
        with self.assertRaises(SandboxAbort):
            load_source("while True:\n    pass\ndef run(me, a):\n    return 1", PARAMETERS, Steps(500))

    def test_endless_recursion_ends(self) -> None:
        with self.assertRaises((RecursionError, SandboxAbort)):
            run(source("u = (lambda f: f(f))\nreturn u(u)"))

    def test_the_source_cannot_catch_the_end_of_its_run(self) -> None:
        self.assertFalse(issubclass(SandboxAbort, Exception))
        with self.assertRaises(SandboxAbort):
            run(source("try:\n    return 2 ** 100000000\nexcept Exception:\n    return 'caught'"))

    def test_a_result_out_of_proportion_is_stopped_at_its_limit(self) -> None:
        for allowed, stopped, saying in (
            ("len(range(20000))", "range(20001)", "range span"),
            ("len(range(20000))", "sum(range(1000000))", "range span"),
            ("2 ** 16384", "2 ** 16385", "exponent bit-size"),
            ("1 ** 1000000", "1 ** 1000001", "exponent magnitude"),
            ("1.0 ** 1000000", "1.0 ** 1000001", "exponent magnitude"),
            ("1 << 4096", "1 << 4097", "bit-shift"),
            ("1 << 0", "1 << -1", "bit-shift"),
            ("'ab' * 50000", "'ab' * 50001", "sequence repetition"),
            ("50000 * [1, 2]", "50001 * [1, 2]", "sequence repetition"),
            ("(1,) * 100000", "(1,) * 100001", "sequence repetition"),
            ("(1 << 4000) * (1 << 4000)", "a * a", "integer multiplication"),
        ):
            with self.subTest(stopped):
                run(source(f"return {allowed}"))
                with self.assertRaisesRegex(SandboxAbort, saying):
                    run(source(f"return {stopped}"), a=1 << 20_000)
        for body, saying in (("a *= a", "integer multiplication"), ("a **= 9999", "exponent"), ("a <<= 9999", "bit-shift")):
            with self.subTest(body), self.assertRaisesRegex(SandboxAbort, saying):
                run(source(body), a=1 << 20_000)

    def test_guarded_operators_are_all_replaced(self) -> None:
        tree = sandbox._SandboxInstrumenter().visit(ast.parse(source("a **= 2 ** 3\nreturn [a * 2, lambda: a << 1]")))
        left = [node for node in ast.walk(tree) if isinstance(node, (ast.BinOp, ast.AugAssign))]
        self.assertEqual(left, [])


if __name__ == "__main__":
    unittest.main()
