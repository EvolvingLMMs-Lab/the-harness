"""Restricted Python source: checked before it is run, and run with every step counted.

The source defines one function `run`. It has a fixed set of builtins and the arguments it is given, and
reaches nothing else: no import, no attribute that begins with an underscore, no name that leads to the
interpreter. The caller counts the steps and stops the run by raising from `tick`.
"""

from __future__ import annotations

import ast
import functools
from collections.abc import Callable, Iterator
from types import CodeType
from typing import Any

_MAX_ACTION_CODE_CHARS = 65_536
_MAX_RANGE_SPAN = 20_000
_MAX_SEQ_REPEAT = 100_000
_MAX_SHIFT_BITS = 4_096
_MAX_EXP_RESULT_BITS = 16_384
_MAX_TRIVIAL_EXP = 1_000_000
_MAX_MUL_BITS = 32_768


class SandboxAbort(BaseException):
    """The run went over a limit. Not an `Exception`, so the source cannot catch it."""


_FORBIDDEN_NAMES: frozenset[str] = frozenset(
    {
        "open",
        "exec",
        "eval",
        "compile",
        "__import__",
        "getattr",
        "setattr",
        "delattr",
        "hasattr",
        "globals",
        "locals",
        "vars",
        "dir",
        "type",
        "super",
        "object",
        "input",
        "breakpoint",
        "help",
        "memoryview",
        "bytearray",
        "classmethod",
        "staticmethod",
        "property",
        "exit",
        "quit",
        "os",
        "sys",
        "subprocess",
        "socket",
        "pathlib",
        "shutil",
        "ctypes",
        "importlib",
        "builtins",
        "BaseException",
        "SystemExit",
        "KeyboardInterrupt",
        "GeneratorExit",
    }
)

_FORBIDDEN_ATTRS: frozenset[str] = frozenset(
    {
        "format",
        "format_map",
        "gi_frame",
        "gi_code",
        "gi_yieldfrom",
        "cr_frame",
        "cr_code",
        "cr_await",
        "ag_frame",
        "ag_code",
        "f_globals",
        "f_locals",
        "f_builtins",
        "f_back",
        "f_code",
        "tb_frame",
        "tb_next",
        "mro",
    }
)

_FORBIDDEN_AST_NODES: tuple[type[ast.AST], ...] = tuple(
    t
    for t in (
        ast.Import,
        ast.ImportFrom,
        ast.ClassDef,
        ast.Global,
        ast.Nonlocal,
        ast.With,
        ast.AsyncWith,
        ast.AsyncFunctionDef,
        ast.AsyncFor,
        ast.Await,
        ast.Yield,
        ast.YieldFrom,
        ast.Match,  # its patterns read attributes and bind names that are plain text in the tree
        *(getattr(ast, newer, None) for newer in ("TryStar", "TypeAlias", "TypeVar", "ParamSpec", "TypeVarTuple")),
    )
    if t is not None
)

# Operators whose result can be out of all proportion to the step they take.
_GUARDED: dict[type[ast.operator], str] = {ast.Pow: "pow", ast.LShift: "lshift", ast.Mult: "mult"}


def _identifier_error(ident: str) -> str:
    if "__" in ident:
        return f"dunder identifier {ident!r} is forbidden"
    if ident.startswith(("_guard", "_safe")):
        return f"reserved sandbox identifier {ident!r} is forbidden"
    if ident in _FORBIDDEN_NAMES:
        return f"identifier {ident!r} is forbidden in sandboxed actions"
    return ""


def _check(code: str, parameters: tuple[str, ...]) -> tuple[ast.Module | None, str]:
    signature = f"def run({', '.join(parameters)})"
    try:
        tree = ast.parse(code, mode="exec")
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        return None, f"action code syntax error: {exc}"

    run_defs = [
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "run"
    ]
    if len(run_defs) != 1:
        return None, f"action code must define a single top-level {signature!r}"
    run_def = run_defs[0]
    if run_def.decorator_list:
        return None, "decorators on 'run' are forbidden"
    fn_args = run_def.args
    if (
        fn_args.posonlyargs
        or len(fn_args.args) != len(parameters)
        or fn_args.vararg is not None
        or fn_args.kwonlyargs
        or fn_args.kwarg is not None
        or fn_args.defaults
    ):
        return None, f"{signature!r} must take exactly {len(parameters)} positional arguments"

    for node in ast.walk(tree):
        if isinstance(node, _FORBIDDEN_AST_NODES):
            return None, f"AST construct {type(node).__name__} is forbidden in sandbox"
        if isinstance(node, ast.FunctionDef):
            if node.decorator_list:
                return None, "function decorators are forbidden in sandbox"
            err = _identifier_error(node.name)
            if err:
                return None, err
        elif isinstance(node, ast.arg):
            err = _identifier_error(node.arg)
            if err:
                return None, err
        elif isinstance(node, ast.Name):
            err = _identifier_error(node.id)
            if err:
                return None, err
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("_"):
                return None, f"underscore attribute access '.{node.attr}' is forbidden"
            if node.attr in _FORBIDDEN_ATTRS:
                return None, f"attribute access '.{node.attr}' is forbidden"
        elif isinstance(node, ast.AugAssign):
            if type(node.op) in _GUARDED and not isinstance(node.target, ast.Name):
                return None, "write 'a[b] = a[b] * c' in full: '*=', '**=' and '<<=' take a plain name in sandbox"
        elif isinstance(node, ast.ExceptHandler):
            if node.type is None:
                return None, "bare 'except:' is forbidden in sandbox; catch specific Exception"
            if node.name:
                err = _identifier_error(node.name)
                if err:
                    return None, err

    return tree, ""


class _SandboxInstrumenter(ast.NodeTransformer):
    """Counts every step of checked source and guards the operators in `_GUARDED`."""

    @staticmethod
    def _tick_call() -> ast.Call:
        return ast.Call(func=ast.Name(id="_guard_tick", ctx=ast.Load()), args=[], keywords=[])

    def _tick_stmt(self) -> ast.Expr:
        return ast.Expr(value=self._tick_call())

    def visit_Module(self, node: ast.Module) -> ast.AST:
        self.generic_visit(node)
        node.body.insert(0, self._tick_stmt())
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        node.returns = None
        for a in (
            *node.args.posonlyargs,
            *node.args.args,
            *node.args.kwonlyargs,
        ):
            a.annotation = None
        if node.args.vararg is not None:
            node.args.vararg.annotation = None
        if node.args.kwarg is not None:
            node.args.kwarg.annotation = None
        self.generic_visit(node)
        node.body.insert(0, self._tick_stmt())
        return node

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST:
        self.generic_visit(node)
        if node.value is None:
            return ast.Pass()
        target = node.target
        return ast.Assign(targets=[target], value=node.value)

    def visit_While(self, node: ast.While) -> ast.AST:
        self.generic_visit(node)
        node.body.insert(0, self._tick_stmt())
        return node

    def visit_For(self, node: ast.For) -> ast.AST:
        self.generic_visit(node)
        node.iter = ast.Call(
            func=ast.Name(id="_guard_iter", ctx=ast.Load()),
            args=[node.iter],
            keywords=[],
        )
        node.body.insert(0, self._tick_stmt())
        return node

    def visit_comprehension(self, node: ast.comprehension) -> ast.AST:
        self.generic_visit(node)
        node.iter = ast.Call(
            func=ast.Name(id="_guard_iter", ctx=ast.Load()),
            args=[node.iter],
            keywords=[],
        )
        return node

    def visit_Lambda(self, node: ast.Lambda) -> ast.AST:
        self.generic_visit(node)
        node.body = ast.Subscript(
            value=ast.Tuple(elts=[self._tick_call(), node.body], ctx=ast.Load()),
            slice=ast.Constant(value=1),
            ctx=ast.Load(),
        )
        return node

    @staticmethod
    def _guarded(op: ast.operator, left: ast.expr, right: ast.expr) -> ast.Call:
        return ast.Call(
            func=ast.Name(id="_guard_binop", ctx=ast.Load()),
            args=[ast.Constant(value=_GUARDED[type(op)]), left, right],
            keywords=[],
        )

    def visit_BinOp(self, node: ast.BinOp) -> ast.AST:
        self.generic_visit(node)
        return self._guarded(node.op, node.left, node.right) if type(node.op) in _GUARDED else node

    def visit_AugAssign(self, node: ast.AugAssign) -> ast.AST:
        self.generic_visit(node)
        if type(node.op) not in _GUARDED:
            return node
        before = ast.Name(id=node.target.id, ctx=ast.Load())
        return ast.Assign(targets=[node.target], value=self._guarded(node.op, before, node.value))


@functools.lru_cache(maxsize=256)
def _compiled(code: str, parameters: tuple[str, ...]) -> tuple[CodeType | None, str]:
    if not code.strip():
        return None, "action code must be a non-empty string"
    if len(code) > _MAX_ACTION_CODE_CHARS:
        return None, f"action code exceeds {_MAX_ACTION_CODE_CHARS} character limit"
    tree, err = _check(code, parameters)
    if tree is None:
        return None, err
    try:
        instrumented = ast.fix_missing_locations(_SandboxInstrumenter().visit(tree))
        return compile(instrumented, "<program>", "exec"), ""
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        return None, f"action code syntax error: {exc}"


def source_error(code: Any, parameters: tuple[str, ...]) -> str:
    """Why this cannot be run as source whose `run` takes these parameters; empty when it can."""
    return _compiled(code, parameters)[1] if isinstance(code, str) else "action code must be a non-empty string"


def _safe_range(*args: int) -> range:
    r = range(*args)
    if len(r) > _MAX_RANGE_SPAN:
        raise SandboxAbort(f"range span {len(r)} exceeds {_MAX_RANGE_SPAN}")
    return r


_SAFE_BUILTINS: dict[str, Any] = {
    "None": None,
    "False": False,
    "True": True,
    "bool": bool,
    "int": int,
    "float": float,
    "str": str,
    "tuple": tuple,
    "list": list,
    "dict": dict,
    "set": set,
    "frozenset": frozenset,
    "len": len,
    "min": min,
    "max": max,
    "sum": sum,
    "abs": abs,
    "round": round,
    "sorted": sorted,
    "reversed": reversed,
    "enumerate": enumerate,
    "zip": zip,
    "all": all,
    "any": any,
    "isinstance": isinstance,
    "range": _safe_range,
    "Exception": Exception,
    "ValueError": ValueError,
    "KeyError": KeyError,
    "IndexError": IndexError,
    "TypeError": TypeError,
    "ZeroDivisionError": ZeroDivisionError,
    "RuntimeError": RuntimeError,
}


def load_source(code: str, parameters: tuple[str, ...], tick: Callable[[], Any]) -> Any:
    """What the source names `run`, ready to be called. `tick` is called at every step from here on."""
    compiled, err = _compiled(code, parameters)
    if compiled is None:
        raise ValueError(err)

    def _guard_iter(iterable: Any) -> Iterator[Any]:
        tick()
        for item in iterable:
            tick()
            yield item

    def _guard_binop(op_tag: str, left: Any, right: Any) -> Any:
        tick()
        if op_tag == "pow":
            if isinstance(left, (int, float)) and isinstance(right, (int, float)):
                if abs(right) > _MAX_TRIVIAL_EXP:
                    raise SandboxAbort("exponent magnitude limit exceeded")
                if isinstance(left, int) and isinstance(right, int) and right > 0 and abs(left) > 1:
                    est_bits = right * max(1, abs(left).bit_length() - 1)
                    if est_bits > _MAX_EXP_RESULT_BITS:
                        raise SandboxAbort("exponent bit-size limit exceeded")
            return left**right
        if op_tag == "lshift":
            if isinstance(right, int) and (right < 0 or right > _MAX_SHIFT_BITS):
                raise SandboxAbort("bit-shift limit exceeded")
            return left << right
        if op_tag == "mult":
            if isinstance(left, (str, bytes, list, tuple)) and isinstance(right, int):
                if len(left) * max(0, right) > _MAX_SEQ_REPEAT:
                    raise SandboxAbort("sequence repetition limit exceeded")
            elif isinstance(right, (str, bytes, list, tuple)) and isinstance(left, int):
                if len(right) * max(0, left) > _MAX_SEQ_REPEAT:
                    raise SandboxAbort("sequence repetition limit exceeded")
            elif isinstance(left, int) and isinstance(right, int):
                if left.bit_length() + right.bit_length() > _MAX_MUL_BITS:
                    raise SandboxAbort("integer multiplication size limit exceeded")
            return left * right
        raise SandboxAbort(f"unsupported guarded op {op_tag!r}")

    names: dict[str, Any] = {
        "__builtins__": dict(_SAFE_BUILTINS),
        "_guard_tick": tick,
        "_guard_iter": _guard_iter,
        "_guard_binop": _guard_binop,
    }
    exec(compiled, names, names)  # noqa: S102
    return names.get("run")
