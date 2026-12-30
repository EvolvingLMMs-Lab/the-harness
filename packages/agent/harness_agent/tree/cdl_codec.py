"""Pure-stdlib bidirectional CDL (Concept Definition Language, WAFR 2024 CROW) codec,
static validator, Harness Skill/BT compiler & exporter, and optional bounded closed-world
symbolic pre-verifier (Iterative Widening / Proposition 1).

Zero external heavy dependencies (Python 3.11 standard library only).

Covers WAFR 2024 Appendices C & D (CDL-Core):
- Declarations: `domain`, `problem`, `typedef`, `feature`, `controller`, `generator`,
  optional closed-world `objects:` and `init:`.
- Rules: `behavior` and `action` blocks with typed parameters, `goal:`, `body:`
  (`let`, `bind <v>: <T> where <cond>`, `assert <cond>`, `do <ctrl>(...)`,
  `achieve <goal>`, `commit`, `sequential:`, `unordered:`, `foreach <v>: <T>:`,
  `promotable:` with optional `<L, M, R>` sub-blocks, `if`/`else`), and `eff:`.
- Static Validator (`validate_cdl`): enforces WAFR 2024 Appendix D.1 data-oblivious /
  finiteness rules — rejects `while` loops and direct/indirect self-recursive `behavior`
  cycles in the `achieve` call graph, and validates declared types, features, controllers,
  and arities with line/column diagnostics.
- Importer (`compile_cdl_to_harness` / `import_cdl`): compiles validated CDL into Phase 1–3
  `SKILL.md` files (+ optional stdlib `program.py`/`test.py`/`check.py` skeletons) and
  Standard Growing Behavior Tree `Selector`/`Sequence`/`Parallel` subtrees using ONLY
  `U_tree = {wake, inject, skill, stop, remind, nothing}` (zero new BT node dialects),
  verified by `validate_tree_invariants`. Unbound `achieve g` statements map cleanly to
  local `achieve` holes.
- Exporter (`export_cdl`): renders Harness skills + custom BT subtrees (and preserved CDL
  declarations) back into valid, readable `.cdl` with lossless round-trip across CDL-Core.
- Optional Bounded Closed-World Pre-Verifier (`verify_closed_world` / `plan_closed_world`):
  opt-in forward simulation & Iterative Widening (IW) verifier for finite-entity domains
  with deterministic `eff:` models (e.g. Blocks World, NAMO). Never alters open-world
  default execution.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import itertools
import json
from pathlib import Path
import re
from typing import Any

from harness.sdk import atomic_write
from harness_agent.memory.learning import (
    CDL_FRONTMATTER_KEYS,
    _slug,
    parse_skill_md,
    skill_md,
    validate_cdl_metadata,
)
from harness_agent.tree.reactions import (
    Tree,
    validate_tree_invariants,
)
from harness_agent.memory.state import read as read_json, save as save_json
from harness_agent.tree.tree_git import CANONICAL_CONTROL_NODES, SEED_NODE_NAMES, T_MIN_HARD_NODES

# Built-in primitive types always recognized by CDL-Core static validation.
BUILTIN_TYPES = frozenset({
    "object",
    "bool",
    "boolean",
    "int",
    "int32",
    "int64",
    "float",
    "float32",
    "float64",
    "str",
    "string",
    "any",
    "number",
})

BUILTIN_TYPE_CONSTRUCTORS = frozenset({"vector", "list", "set", "tuple", "dict", "map"})

CDL_DECLS_FILENAME = "cdl-declarations.json"
CDL_SOURCE_FENCE = "cdl-ast"
MAX_BATCH_OPS = 24


# ---------------------------------------------------------------------------
# Diagnostics & AST Dataclasses
# ---------------------------------------------------------------------------

@dataclass
class SourceSpan:
    line: int = 1
    column: int = 1


@dataclass
class CdlDiagnostic:
    code: str
    message: str
    line: int = 1
    column: int = 1
    severity: str = "error"  # "error" | "warning"

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "line": self.line,
            "column": self.column,
            "message": self.message,
        }

    def format(self, filename: str = "<cdl>") -> str:
        return f"{filename}:{self.line}:{self.column} [{self.code}] {self.message}"


class CdlSyntaxError(ValueError):
    def __init__(self, message: str, *, line: int = 1, column: int = 1, code: str = "E_SYNTAX"):
        super().__init__(f"line {line}, col {column}: {message}")
        self.raw_message = message
        self.line = line
        self.column = column
        self.code = code


@dataclass
class ParamDecl:
    name: str
    type_name: str
    span: SourceSpan = field(default_factory=SourceSpan)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "type": self.type_name}


@dataclass
class TypedefDecl:
    name: str
    base_type: str = "object"
    span: SourceSpan = field(default_factory=SourceSpan)

    def to_dict(self) -> dict[str, Any]:
        return {"kind": "typedef", "name": self.name, "base_type": self.base_type}


@dataclass
class FeatureDecl:
    name: str
    params: list[ParamDecl] = field(default_factory=list)
    return_type: str = "bool"
    expr: str | None = None
    span: SourceSpan = field(default_factory=SourceSpan)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": "feature",
            "name": self.name,
            "params": [p.to_dict() for p in self.params],
            "return_type": self.return_type,
            **({"expr": self.expr} if self.expr is not None else {}),
        }


@dataclass
class ControllerDecl:
    name: str
    params: list[ParamDecl] = field(default_factory=list)
    return_type: str | None = None
    span: SourceSpan = field(default_factory=SourceSpan)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": "controller",
            "name": self.name,
            "params": [p.to_dict() for p in self.params],
            **({"return_type": self.return_type} if self.return_type else {}),
        }


@dataclass
class GeneratorDecl:
    name: str
    params: list[ParamDecl] = field(default_factory=list)
    outputs: list[ParamDecl] = field(default_factory=list)
    certifies: list[str] = field(default_factory=list)
    span: SourceSpan = field(default_factory=SourceSpan)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": "generator",
            "name": self.name,
            "params": [p.to_dict() for p in self.params],
            "outputs": [o.to_dict() for o in self.outputs],
            **({"certifies": list(self.certifies)} if self.certifies else {}),
        }


# -- Expressions --

@dataclass
class Expr:
    span: SourceSpan = field(default_factory=SourceSpan, kw_only=True)

    def to_cdl(self) -> str:
        raise NotImplementedError


@dataclass
class LiteralExpr(Expr):
    value: Any

    def to_cdl(self) -> str:
        if isinstance(self.value, bool):
            return "true" if self.value else "false"
        if self.value is None:
            return "none"
        if isinstance(self.value, str):
            return json.dumps(self.value, ensure_ascii=False)
        return repr(self.value)


@dataclass
class VarExpr(Expr):
    name: str

    def to_cdl(self) -> str:
        return self.name


@dataclass
class CallExpr(Expr):
    name: str
    args: list[Expr] = field(default_factory=list)

    def to_cdl(self) -> str:
        return f"{self.name}({', '.join(a.to_cdl() for a in self.args)})"


@dataclass
class UnaryExpr(Expr):
    op: str  # "not" | "-"
    operand: Expr

    def to_cdl(self) -> str:
        if self.op == "not":
            inner = self.operand.to_cdl()
            if isinstance(self.operand, BinaryExpr):
                return f"not ({inner})"
            return f"not {inner}"
        return f"-{self.operand.to_cdl()}"


@dataclass
class BinaryExpr(Expr):
    op: str  # "and"|"or"|"=="|"!="|"<"|"<="|">"|">="|"+"|"-"|"*"|"/"
    left: Expr
    right: Expr

    def to_cdl(self) -> str:
        lhs = self.left.to_cdl()
        rhs = self.right.to_cdl()
        if self.op == "and":
            if isinstance(self.left, BinaryExpr) and self.left.op == "or":
                lhs = f"({lhs})"
            if isinstance(self.right, BinaryExpr) and self.right.op == "or":
                rhs = f"({rhs})"
        return f"{lhs} {self.op} {rhs}"


@dataclass
class QuantifierExpr(Expr):
    quantifier: str  # "forall" | "exists"
    var: str
    type_name: str
    body: Expr

    def to_cdl(self) -> str:
        return f"{self.quantifier} {self.var}: {self.type_name}: {self.body.to_cdl()}"


@dataclass
class ListExpr(Expr):
    items: list[Expr] = field(default_factory=list)
    is_tuple: bool = False

    def to_cdl(self) -> str:
        inner = ", ".join(i.to_cdl() for i in self.items)
        return f"({inner})" if self.is_tuple else f"[{inner}]"


# -- Statements (body & eff) --

@dataclass
class Stmt:
    span: SourceSpan = field(default_factory=SourceSpan, kw_only=True)


@dataclass
class LetStmt(Stmt):
    var: str
    expr: Expr
    type_name: str | None = None


@dataclass
class BindStmt(Stmt):
    bindings: list[ParamDecl]
    where: Expr | None = None


@dataclass
class AssertStmt(Stmt):
    condition: Expr


@dataclass
class DoStmt(Stmt):
    controller: str
    args: list[Expr] = field(default_factory=list)


@dataclass
class AchieveStmt(Stmt):
    goal: Expr
    once: bool = False


@dataclass
class CommitStmt(Stmt):
    pass


@dataclass
class PassStmt(Stmt):
    pass


@dataclass
class SequentialStmt(Stmt):
    body: list[Stmt] = field(default_factory=list)


@dataclass
class UnorderedStmt(Stmt):
    body: list[Stmt] = field(default_factory=list)


@dataclass
class PromotableStmt(Stmt):
    left: list[Stmt] = field(default_factory=list)
    middle: list[Stmt] = field(default_factory=list)
    right: list[Stmt] = field(default_factory=list)


@dataclass
class ForeachStmt(Stmt):
    var: str
    type_name: str
    body: list[Stmt] = field(default_factory=list)


@dataclass
class IfStmt(Stmt):
    condition: Expr
    then_body: list[Stmt] = field(default_factory=list)
    else_body: list[Stmt] = field(default_factory=list)


@dataclass
class WhileStmt(Stmt):
    """Parsed explicitly so `validate_cdl()` rejects non-data-oblivious `while` loops
    with exact line/column diagnostics (WAFR 2024 Appendix D.1)."""

    condition: Expr
    body: list[Stmt] = field(default_factory=list)


@dataclass
class EffectAssignStmt(Stmt):
    target: CallExpr | VarExpr
    value: Expr


@dataclass
class BehaviorDecl:
    name: str
    kind: str = "behavior"  # "behavior" | "action"
    params: list[ParamDecl] = field(default_factory=list)
    goal: Expr | None = None
    body: list[Stmt] = field(default_factory=list)
    effects: list[Stmt] = field(default_factory=list)
    doc: str = ""
    commit_policy: str | None = None
    when: dict[str, Any] | None = None
    span: SourceSpan = field(default_factory=SourceSpan)

    def has_commit(self) -> bool:
        def _walk(stmts: list[Stmt]) -> bool:
            for st in stmts:
                if isinstance(st, CommitStmt):
                    return True
                if isinstance(st, (SequentialStmt, UnorderedStmt, ForeachStmt, WhileStmt)):
                    if _walk(st.body):
                        return True
                elif isinstance(st, PromotableStmt):
                    if _walk(st.left) or _walk(st.middle) or _walk(st.right):
                        return True
                elif isinstance(st, IfStmt):
                    if _walk(st.then_body) or _walk(st.else_body):
                        return True
            return False

        return _walk(self.body)


@dataclass
class CdlProgram:
    domain: str = "cdl_domain"
    typedefs: list[TypedefDecl] = field(default_factory=list)
    features: list[FeatureDecl] = field(default_factory=list)
    controllers: list[ControllerDecl] = field(default_factory=list)
    generators: list[GeneratorDecl] = field(default_factory=list)
    behaviors: list[BehaviorDecl] = field(default_factory=list)
    objects: dict[str, list[str]] = field(default_factory=dict)  # type_name -> [entity_name]
    init: list[EffectAssignStmt] = field(default_factory=list)
    goal: Expr | None = None

    def to_summary(self) -> dict[str, Any]:
        return {
            "domain": self.domain,
            "typedefs": [t.name for t in self.typedefs],
            "features": [f.name for f in self.features],
            "controllers": [c.name for c in self.controllers],
            "generators": [g.name for g in self.generators],
            "behaviors": [b.name for b in self.behaviors],
            "objects": {k: list(v) for k, v in self.objects.items()},
            "init_count": len(self.init),
            "goal": self.goal.to_cdl() if self.goal is not None else None,
        }


@dataclass
class ValidationResult:
    ok: bool
    errors: list[CdlDiagnostic] = field(default_factory=list)
    warnings: list[CdlDiagnostic] = field(default_factory=list)
    program: CdlProgram | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "errors": [e.to_dict() for e in self.errors],
            "warnings": [w.to_dict() for w in self.warnings],
            "summary": self.program.to_summary() if self.program is not None else None,
        }


# ---------------------------------------------------------------------------
# Expression Tokenizer & Recursive-Descent Parser
# ---------------------------------------------------------------------------

_EXPR_TOKEN_RE = re.compile(
    r"""
    (?P<WS>[ \t]+)
    | (?P<STRING>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')
    | (?P<NUMBER>-?\d+\.\d+|-?\d+)
    | (?P<OP>==|!=|<=|>=|&&|\|\||->|:=|<-|[()\[\],:+\-*/<>!=])
    | (?P<IDENT>[A-Za-z_][A-Za-z0-9_.-]*)
    """,
    re.VERBOSE,
)

_KEYWORDS_EXPR = frozenset({"and", "or", "not", "true", "false", "True", "False", "none", "null", "None", "forall", "exists"})


@dataclass
class _Tok:
    kind: str
    text: str
    col: int


def _tokenize_expr(text: str, *, line: int = 1, col_offset: int = 1) -> list[_Tok]:
    tokens: list[_Tok] = []
    pos = 0
    n = len(text)
    while pos < n:
        # Handle unary minus vs binary minus cleanly: let number match unsigned, unary handles '-'
        ch = text[pos]
        if ch in " \t":
            pos += 1
            continue
        if ch == "#":
            break
        if ch in ('"', "'"):
            m = _EXPR_TOKEN_RE.match(text, pos)
            if not m or m.lastgroup != "STRING":
                raise CdlSyntaxError("unterminated string literal", line=line, column=col_offset + pos)
            tokens.append(_Tok("STRING", m.group(0), col_offset + pos))
            pos = m.end()
            continue
        if ch.isdigit():
            m = re.match(r"\d+(?:\.\d+)?", text[pos:])
            assert m is not None
            tokens.append(_Tok("NUMBER", m.group(0), col_offset + pos))
            pos += m.end()
            continue
        two = text[pos:pos + 2]
        if two in ("==", "!=", "<=", ">=", "&&", "||", "->", ":=", "<-"):
            tokens.append(_Tok("OP", two, col_offset + pos))
            pos += 2
            continue
        if ch in "()[],:+-*/<>!=":
            tokens.append(_Tok("OP", ch, col_offset + pos))
            pos += 1
            continue
        m_id = re.match(r"[A-Za-z_][A-Za-z0-9_.]*", text[pos:])
        if m_id:
            ident = m_id.group(0)
            # Do not swallow trailing dot if not followed by ident char
            ident = ident.rstrip(".")
            kind = "KW" if ident in _KEYWORDS_EXPR else "IDENT"
            tokens.append(_Tok(kind, ident, col_offset + pos))
            pos += len(ident)
            continue
        raise CdlSyntaxError(f"unexpected character {ch!r} in expression", line=line, column=col_offset + pos)
    tokens.append(_Tok("EOF", "", col_offset + n))
    return tokens


class _ExprParser:
    def __init__(self, tokens: list[_Tok], *, line: int = 1):
        self.tokens = tokens
        self.pos = 0
        self.line = line

    def peek(self, offset: int = 0) -> _Tok:
        idx = self.pos + offset
        if idx >= len(self.tokens):
            return self.tokens[-1]
        return self.tokens[idx]

    def consume(self) -> _Tok:
        tok = self.peek()
        if self.pos < len(self.tokens) - 1:
            self.pos += 1
        return tok

    def expect(self, text: str) -> _Tok:
        tok = self.peek()
        if tok.text != text:
            raise CdlSyntaxError(
                f"expected {text!r}, got {tok.text or 'end of expression'!r}",
                line=self.line,
                column=tok.col,
            )
        return self.consume()

    def parse(self) -> Expr:
        expr = self._parse_or()
        if self.peek().kind != "EOF":
            tok = self.peek()
            raise CdlSyntaxError(
                f"unexpected token {tok.text!r} in expression",
                line=self.line,
                column=tok.col,
            )
        return expr

    def _parse_or(self) -> Expr:
        left = self._parse_and()
        while self.peek().text in ("or", "||"):
            op_tok = self.consume()
            right = self._parse_and()
            left = BinaryExpr("or", left, right, span=SourceSpan(self.line, op_tok.col))
        return left

    def _parse_and(self) -> Expr:
        left = self._parse_not()
        while self.peek().text in ("and", "&&"):
            op_tok = self.consume()
            right = self._parse_not()
            left = BinaryExpr("and", left, right, span=SourceSpan(self.line, op_tok.col))
        return left

    def _parse_not(self) -> Expr:
        tok = self.peek()
        if tok.text in ("not", "!"):
            self.consume()
            operand = self._parse_not()
            return UnaryExpr("not", operand, span=SourceSpan(self.line, tok.col))
        if tok.text in ("forall", "exists"):
            return self._parse_quantifier()
        return self._parse_compare()

    def _parse_quantifier(self) -> Expr:
        qtok = self.consume()
        vtok = self.peek()
        if vtok.kind != "IDENT":
            raise CdlSyntaxError(
                f"expected variable name after {qtok.text!r}",
                line=self.line,
                column=vtok.col,
            )
        self.consume()
        self.expect(":")
        tname = self._parse_type_name()
        self.expect(":")
        body = self._parse_or()
        return QuantifierExpr(
            quantifier=qtok.text,
            var=vtok.text,
            type_name=tname,
            body=body,
            span=SourceSpan(self.line, qtok.col),
        )

    def _parse_type_name(self) -> str:
        tok = self.peek()
        if tok.kind not in ("IDENT", "KW"):
            raise CdlSyntaxError(
                f"expected type name, got {tok.text or 'end'!r}",
                line=self.line,
                column=tok.col,
            )
        base = self.consume().text
        if self.peek().text == "[":
            parts = [base, self.consume().text]
            depth = 1
            while depth > 0:
                nt = self.peek()
                if nt.kind == "EOF":
                    raise CdlSyntaxError("unclosed '[' in type expression", line=self.line, column=nt.col)
                self.consume()
                if nt.text == "[":
                    depth += 1
                elif nt.text == "]":
                    depth -= 1
                parts.append(nt.text)
            return "".join(parts).replace(",", ", ")
        return base

    def _parse_compare(self) -> Expr:
        left = self._parse_add()
        if self.peek().text in ("==", "!=", "<", "<=", ">", ">="):
            op_tok = self.consume()
            right = self._parse_add()
            return BinaryExpr(op_tok.text, left, right, span=SourceSpan(self.line, op_tok.col))
        return left

    def _parse_add(self) -> Expr:
        left = self._parse_mul()
        while self.peek().text in ("+", "-"):
            op_tok = self.consume()
            right = self._parse_mul()
            left = BinaryExpr(op_tok.text, left, right, span=SourceSpan(self.line, op_tok.col))
        return left

    def _parse_mul(self) -> Expr:
        left = self._parse_unary()
        while self.peek().text in ("*", "/"):
            op_tok = self.consume()
            right = self._parse_unary()
            left = BinaryExpr(op_tok.text, left, right, span=SourceSpan(self.line, op_tok.col))
        return left

    def _parse_unary(self) -> Expr:
        tok = self.peek()
        if tok.text == "-":
            self.consume()
            inner = self._parse_unary()
            if isinstance(inner, LiteralExpr) and isinstance(inner.value, (int, float)) and not isinstance(inner.value, bool):
                return LiteralExpr(-inner.value, span=SourceSpan(self.line, tok.col))
            return UnaryExpr("-", inner, span=SourceSpan(self.line, tok.col))
        return self._parse_primary()

    def _parse_primary(self) -> Expr:
        tok = self.peek()
        if tok.kind == "NUMBER":
            self.consume()
            val: Any = float(tok.text) if "." in tok.text else int(tok.text)
            return LiteralExpr(val, span=SourceSpan(self.line, tok.col))
        if tok.kind == "STRING":
            self.consume()
            if tok.text.startswith('"'):
                try:
                    val = json.loads(tok.text)
                except ValueError:
                    val = tok.text[1:-1]
            else:
                val = tok.text[1:-1].replace("\\'", "'")
            return LiteralExpr(val, span=SourceSpan(self.line, tok.col))
        if tok.kind == "KW":
            low = tok.text.lower()
            if low == "true":
                self.consume()
                return LiteralExpr(True, span=SourceSpan(self.line, tok.col))
            if low == "false":
                self.consume()
                return LiteralExpr(False, span=SourceSpan(self.line, tok.col))
            if low in ("none", "null"):
                self.consume()
                return LiteralExpr(None, span=SourceSpan(self.line, tok.col))
            raise CdlSyntaxError(f"unexpected keyword {tok.text!r} in expression", line=self.line, column=tok.col)
        if tok.kind == "IDENT":
            self.consume()
            if self.peek().text == "(":
                self.consume()
                args: list[Expr] = []
                if self.peek().text != ")":
                    args.append(self._parse_or())
                    while self.peek().text == ",":
                        self.consume()
                        if self.peek().text == ")":
                            break
                        args.append(self._parse_or())
                self.expect(")")
                return CallExpr(tok.text, args, span=SourceSpan(self.line, tok.col))
            return VarExpr(tok.text, span=SourceSpan(self.line, tok.col))
        if tok.text == "(":
            self.consume()
            if self.peek().text == ")":
                self.consume()
                return ListExpr([], is_tuple=True, span=SourceSpan(self.line, tok.col))
            first = self._parse_or()
            if self.peek().text == ",":
                items = [first]
                while self.peek().text == ",":
                    self.consume()
                    if self.peek().text == ")":
                        break
                    items.append(self._parse_or())
                self.expect(")")
                return ListExpr(items, is_tuple=True, span=SourceSpan(self.line, tok.col))
            self.expect(")")
            return first
        if tok.text == "[":
            self.consume()
            items = []
            if self.peek().text != "]":
                items.append(self._parse_or())
                while self.peek().text == ",":
                    self.consume()
                    if self.peek().text == "]":
                        break
                    items.append(self._parse_or())
            self.expect("]")
            return ListExpr(items, is_tuple=False, span=SourceSpan(self.line, tok.col))
        raise CdlSyntaxError(
            f"expected expression, got {tok.text or 'end of line'!r}",
            line=self.line,
            column=tok.col,
        )


def parse_cdl_expr(text: str, *, line: int = 1, col_offset: int = 1) -> Expr:
    raw = text.strip()
    if not raw:
        raise CdlSyntaxError("empty expression", line=line, column=col_offset)
    tokens = _tokenize_expr(raw, line=line, col_offset=col_offset)
    return _ExprParser(tokens, line=line).parse()


# ---------------------------------------------------------------------------
# Line-Oriented Indentation Parser for CDL-Core (WAFR 2024 Appendices C & D)
# ---------------------------------------------------------------------------

def _strip_comment(line: str) -> str:
    in_quote: str | None = None
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if in_quote:
            if ch == "\\" and in_quote == '"':
                escaped = True
            elif ch == in_quote:
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
        elif ch == "#":
            return line[:idx].rstrip()
    return line.rstrip()


def _split_top_level(text: str, sep: str = ",") -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    in_quote: str | None = None
    escaped = False
    for ch in text:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if in_quote:
            buf.append(ch)
            if ch == "\\" and in_quote == '"':
                escaped = True
            elif ch == in_quote:
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
            buf.append(ch)
        elif ch in "([{":
            depth += 1
            buf.append(ch)
        elif ch in ")]}":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif ch == sep and depth == 0:
            part = "".join(buf).strip()
            if part:
                parts.append(part)
            buf = []
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _parse_param_list(raw: str, *, line: int, col: int = 1) -> list[ParamDecl]:
    inner = raw.strip()
    if not inner:
        return []
    out: list[ParamDecl] = []
    for part in _split_top_level(inner, ","):
        if ":" in part:
            p_name, p_type = part.split(":", 1)
            name = p_name.strip()
            tname = p_type.strip()
        else:
            name = part.strip()
            tname = "object"
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise CdlSyntaxError(f"invalid parameter name {name!r}", line=line, column=col)
        if not tname:
            raise CdlSyntaxError(f"missing type for parameter {name!r}", line=line, column=col)
        out.append(ParamDecl(name=name, type_name=tname, span=SourceSpan(line, col)))
    return out


def _split_header_parens(text: str, *, line: int, col: int = 1) -> tuple[str, str, str]:
    """Parse `name(params) rest` -> `(name, params_inner, rest)`."""
    idx = text.find("(")
    if idx < 0:
        raise CdlSyntaxError(f"expected '(' in declaration {text!r}", line=line, column=col)
    name = text[:idx].strip()
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", name):
        raise CdlSyntaxError(f"invalid identifier {name!r}", line=line, column=col)
    depth = 0
    end_idx = -1
    for i in range(idx, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                end_idx = i
                break
    if end_idx < 0:
        raise CdlSyntaxError("unclosed '(' in declaration header", line=line, column=col + idx)
    return name, text[idx + 1:end_idx].strip(), text[end_idx + 1:].strip()


@dataclass
class _LogicalLine:
    line: int
    indent: int
    text: str


def _preprocess_lines(source: str) -> list[_LogicalLine]:
    raw_lines = source.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[_LogicalLine] = []
    i = 0
    n = len(raw_lines)
    while i < n:
        raw = raw_lines[i]
        cleaned = _strip_comment(raw)
        if not cleaned.strip():
            i += 1
            continue
        expanded = cleaned.replace("\t", "    ")
        indent = len(expanded) - len(expanded.lstrip(" "))
        text = expanded.strip()
        start_line = i + 1
        # Join bracket-continued lines cleanly
        def _bracket_balance(s: str) -> int:
            bal = 0
            q: str | None = None
            esc = False
            for c in s:
                if esc:
                    esc = False
                    continue
                if q:
                    if c == "\\" and q == '"':
                        esc = True
                    elif c == q:
                        q = None
                    continue
                if c in ('"', "'"):
                    q = c
                elif c in "([{":
                    bal += 1
                elif c in ")]}":
                    bal -= 1
            return bal

        while _bracket_balance(text) > 0 and i + 1 < n:
            i += 1
            nxt = _strip_comment(raw_lines[i]).strip()
            if nxt:
                text = f"{text} {nxt}"
        out.append(_LogicalLine(line=start_line, indent=indent, text=text))
        i += 1
    return out


class _CdlParser:
    def __init__(self, lines: list[_LogicalLine]):
        self.lines = lines
        self.pos = 0

    def peek(self) -> _LogicalLine | None:
        return self.lines[self.pos] if self.pos < len(self.lines) else None

    def consume(self) -> _LogicalLine:
        item = self.lines[self.pos]
        self.pos += 1
        return item

    def parse_program(self) -> CdlProgram:
        prog = CdlProgram()
        while self.peek() is not None:
            cur = self.peek()
            assert cur is not None
            if cur.indent != 0:
                raise CdlSyntaxError(
                    f"unexpected indentation ({cur.indent} spaces) at top level",
                    line=cur.line,
                    column=cur.indent + 1,
                )
            text = cur.text
            if text.startswith("domain ") or text.startswith("problem "):
                self.consume()
                _, rest = text.split(None, 1)
                rest = rest.strip().rstrip(":")
                if (rest.startswith('"') and rest.endswith('"')) or (rest.startswith("'") and rest.endswith("'")):
                    rest = rest[1:-1]
                prog.domain = rest.strip() or prog.domain
                continue
            if text.startswith("typedef "):
                prog.typedefs.append(self._parse_typedef())
                continue
            if text.startswith("feature ") or text.startswith("state_feature "):
                prog.features.append(self._parse_feature())
                continue
            if text.startswith("controller "):
                prog.controllers.append(self._parse_controller())
                continue
            if text.startswith("generator "):
                prog.generators.append(self._parse_generator())
                continue
            if text.startswith("behavior ") or text.startswith("action "):
                prog.behaviors.append(self._parse_behavior())
                continue
            if text == "objects:" or text.startswith("objects:"):
                self._parse_objects(prog)
                continue
            if text == "init:" or text.startswith("init:"):
                self._parse_init(prog)
                continue
            if text.startswith("goal:"):
                self.consume()
                g_raw = text[len("goal:"):].strip()
                if g_raw:
                    prog.goal = parse_cdl_expr(g_raw, line=cur.line, col_offset=cur.indent + 6)
                else:
                    sub = self._read_expr_block(cur.indent)
                    prog.goal = sub
                continue
            raise CdlSyntaxError(
                f"unexpected top-level declaration: {text!r}",
                line=cur.line,
                column=cur.indent + 1,
            )
        return prog

    def _parse_typedef(self) -> TypedefDecl:
        cur = self.consume()
        rest = cur.text[len("typedef "):].strip()
        if ":" in rest:
            name_raw, base_raw = rest.split(":", 1)
            name = name_raw.strip()
            base = base_raw.strip() or "object"
        else:
            name = rest.strip()
            base = "object"
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise CdlSyntaxError(f"invalid typedef name {name!r}", line=cur.line, column=cur.indent + 9)
        return TypedefDecl(name=name, base_type=base, span=SourceSpan(cur.line, cur.indent + 1))

    def _parse_feature(self) -> FeatureDecl:
        cur = self.consume()
        kw = "state_feature " if cur.text.startswith("state_feature ") else "feature "
        rest = cur.text[len(kw):].strip()
        expr_str: str | None = None
        if "(" in rest:
            name, params_raw, tail = _split_header_parens(rest, line=cur.line, col=cur.indent + len(kw) + 1)
            params = _parse_param_list(params_raw, line=cur.line, col=cur.indent + len(kw) + 1)
            ret = "bool"
            if tail.startswith("->"):
                tail_after = tail[2:].strip()
                if ":" in tail_after:
                    ret_part, expr_part = tail_after.split(":", 1)
                    ret = ret_part.strip() or "bool"
                    expr_str = expr_part.strip() or None
                else:
                    ret = tail_after.strip() or "bool"
            elif tail.startswith(":"):
                expr_str = tail[1:].strip() or None
            elif tail:
                raise CdlSyntaxError(f"unexpected trailing tokens in feature: {tail!r}", line=cur.line, column=cur.indent + 1)
        else:
            # 0-arity feature: `feature hand_empty -> bool` or `feature hand_empty: bool`
            params = []
            if "->" in rest:
                name_part, ret_part = rest.split("->", 1)
                name = name_part.strip()
                ret = ret_part.strip().rstrip(":") or "bool"
            elif ":" in rest:
                name_part, ret_part = rest.split(":", 1)
                name = name_part.strip()
                ret = ret_part.strip() or "bool"
            else:
                name = rest.strip()
                ret = "bool"
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", name):
                raise CdlSyntaxError(f"invalid feature name {name!r}", line=cur.line, column=cur.indent + 1)
        # Consume optional indented body (e.g. derived feature expression)
        if self.peek() is not None and self.peek().indent > cur.indent:
            body_lines: list[str] = []
            while self.peek() is not None and self.peek().indent > cur.indent:
                bl = self.consume().text
                if bl.startswith("return "):
                    bl = bl[len("return "):].strip()
                body_lines.append(bl)
            if body_lines and expr_str is None:
                expr_str = " and ".join(body_lines)
        return FeatureDecl(
            name=name,
            params=params,
            return_type=ret,
            expr=expr_str,
            span=SourceSpan(cur.line, cur.indent + 1),
        )

    def _parse_controller(self) -> ControllerDecl:
        cur = self.consume()
        rest = cur.text[len("controller "):].strip()
        name, params_raw, tail = _split_header_parens(rest, line=cur.line, col=cur.indent + 12)
        params = _parse_param_list(params_raw, line=cur.line, col=cur.indent + 12)
        ret: str | None = None
        if tail.startswith("->"):
            ret = tail[2:].strip().rstrip(":") or None
        elif tail and tail != ":":
            raise CdlSyntaxError(f"unexpected trailing tokens in controller: {tail!r}", line=cur.line, column=cur.indent + 1)
        # Skip optional indented stub (`pass`)
        while self.peek() is not None and self.peek().indent > cur.indent:
            self.consume()
        return ControllerDecl(name=name, params=params, return_type=ret, span=SourceSpan(cur.line, cur.indent + 1))

    def _parse_generator(self) -> GeneratorDecl:
        cur = self.consume()
        rest = cur.text[len("generator "):].strip()
        name, params_raw, tail = _split_header_parens(rest, line=cur.line, col=cur.indent + 11)
        params = _parse_param_list(params_raw, line=cur.line, col=cur.indent + 11)
        outputs: list[ParamDecl] = []
        certifies: list[str] = []
        tail_clean = tail.rstrip(":").strip()
        if tail_clean.startswith("->"):
            out_raw = tail_clean[2:].strip()
            if out_raw.startswith("(") and out_raw.endswith(")"):
                out_raw = out_raw[1:-1].strip()
            outputs = _parse_param_list(out_raw, line=cur.line, col=cur.indent + 11)
        elif tail_clean:
            raise CdlSyntaxError(f"unexpected trailing tokens in generator: {tail!r}", line=cur.line, column=cur.indent + 1)
        while self.peek() is not None and self.peek().indent > cur.indent:
            sub = self.consume()
            st = sub.text
            if st.startswith("in:"):
                in_raw = st[3:].strip()
                if in_raw:
                    params = _parse_param_list(in_raw, line=sub.line, col=sub.indent + 1)
            elif st.startswith("out:"):
                out_raw = st[4:].strip()
                if out_raw:
                    outputs = _parse_param_list(out_raw, line=sub.line, col=sub.indent + 1)
            elif st.startswith("certifies:") or st.startswith("where:"):
                val = st.split(":", 1)[1].strip()
                if val:
                    certifies.append(val)
                while self.peek() is not None and self.peek().indent > sub.indent:
                    certifies.append(self.consume().text)
            elif st != "pass":
                certifies.append(st)
        return GeneratorDecl(
            name=name,
            params=params,
            outputs=outputs,
            certifies=certifies,
            span=SourceSpan(cur.line, cur.indent + 1),
        )

    def _parse_objects(self, prog: CdlProgram) -> None:
        cur = self.consume()
        inline = cur.text[len("objects:"):].strip()
        entries: list[tuple[int, str]] = []
        if inline:
            entries.append((cur.line, inline))
        while self.peek() is not None and self.peek().indent > cur.indent:
            sub = self.consume()
            entries.append((sub.line, sub.text))
        for ln, text in entries:
            if ":" not in text:
                raise CdlSyntaxError(f"expected '<names>: <Type>' in objects block, got {text!r}", line=ln)
            names_raw, type_raw = text.split(":", 1)
            tname = type_raw.strip()
            if not tname:
                raise CdlSyntaxError("missing type in objects declaration", line=ln)
            bucket = prog.objects.setdefault(tname, [])
            for nm in _split_top_level(names_raw, ","):
                nm = nm.strip()
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", nm):
                    raise CdlSyntaxError(f"invalid object name {nm!r}", line=ln)
                if nm not in bucket:
                    bucket.append(nm)

    def _parse_init(self, prog: CdlProgram) -> None:
        cur = self.consume()
        inline = cur.text[len("init:"):].strip()
        if inline:
            prog.init.append(self._parse_effect_line(inline, line=cur.line, col=cur.indent + 1))
        while self.peek() is not None and self.peek().indent > cur.indent:
            sub = self.consume()
            prog.init.append(self._parse_effect_line(sub.text, line=sub.line, col=sub.indent + 1))

    def _read_expr_block(self, parent_indent: int) -> Expr:
        parts: list[Expr] = []
        while self.peek() is not None and self.peek().indent > parent_indent:
            sub = self.consume()
            parts.append(parse_cdl_expr(sub.text, line=sub.line, col_offset=sub.indent + 1))
        if not parts:
            raise CdlSyntaxError("expected indented expression block", line=self.lines[self.pos - 1].line)
        cur = parts[0]
        for nxt in parts[1:]:
            cur = BinaryExpr("and", cur, nxt, span=nxt.span)
        return cur

    def _parse_behavior(self) -> BehaviorDecl:
        cur = self.consume()
        kind = "action" if cur.text.startswith("action ") else "behavior"
        rest = cur.text[len(kind) + 1:].strip()
        if rest.endswith(":"):
            rest = rest[:-1].strip()
        name, params_raw, tail = _split_header_parens(rest, line=cur.line, col=cur.indent + len(kind) + 2)
        if tail and tail != ":":
            raise CdlSyntaxError(f"unexpected trailing tokens in {kind} header: {tail!r}", line=cur.line, column=cur.indent + 1)
        params = _parse_param_list(params_raw, line=cur.line, col=cur.indent + len(kind) + 2)
        decl = BehaviorDecl(name=name, kind=kind, params=params, span=SourceSpan(cur.line, cur.indent + 1))

        if self.peek() is None or self.peek().indent <= cur.indent:
            raise CdlSyntaxError(f"{kind} {name!r} requires an indented block", line=cur.line, column=cur.indent + 1)

        block_indent = self.peek().indent
        while self.peek() is not None and self.peek().indent >= block_indent:
            sub = self.peek()
            assert sub is not None
            if sub.indent > block_indent:
                raise CdlSyntaxError(
                    f"unexpected indentation inside {kind} {name!r}",
                    line=sub.line,
                    column=sub.indent + 1,
                )
            st = sub.text
            if st.startswith("goal:"):
                self.consume()
                g_raw = st[len("goal:"):].strip()
                if g_raw:
                    decl.goal = parse_cdl_expr(g_raw, line=sub.line, col_offset=sub.indent + 6)
                else:
                    decl.goal = self._read_expr_block(sub.indent)
                continue
            if st.startswith("doc:") or st.startswith("description:"):
                self.consume()
                raw_doc = st.split(":", 1)[1].strip()
                if (raw_doc.startswith('"') and raw_doc.endswith('"')) or (raw_doc.startswith("'") and raw_doc.endswith("'")):
                    try:
                        raw_doc = json.loads(raw_doc) if raw_doc.startswith('"') else raw_doc[1:-1]
                    except ValueError:
                        raw_doc = raw_doc[1:-1]
                decl.doc = str(raw_doc)
                continue
            if st.startswith("commit_policy:"):
                self.consume()
                cp = st[len("commit_policy:"):].strip().lower()
                if cp not in ("soft", "manual"):
                    raise CdlSyntaxError(
                        f"commit_policy must be 'soft' or 'manual', got {cp!r}",
                        line=sub.line,
                        column=sub.indent + 1,
                    )
                decl.commit_policy = cp
                continue
            if st.startswith("when:"):
                self.consume()
                w_raw = st[len("when:"):].strip()
                try:
                    w_obj = json.loads(w_raw)
                except ValueError as exc:
                    raise CdlSyntaxError(f"when: must be a valid JSON condition object ({exc})", line=sub.line, column=sub.indent + 6) from None
                if not isinstance(w_obj, dict):
                    raise CdlSyntaxError("when: must be a JSON object", line=sub.line, column=sub.indent + 6)
                decl.when = w_obj
                continue
            if st.startswith("pre:"):
                self.consume()
                p_raw = st[len("pre:"):].strip()
                if p_raw:
                    decl.body.insert(0, AssertStmt(parse_cdl_expr(p_raw, line=sub.line, col_offset=sub.indent + 5), span=SourceSpan(sub.line, sub.indent + 1)))
                else:
                    pre_stmts: list[Stmt] = []
                    while self.peek() is not None and self.peek().indent > sub.indent:
                        pl = self.consume()
                        pre_stmts.append(AssertStmt(parse_cdl_expr(pl.text, line=pl.line, col_offset=pl.indent + 1), span=SourceSpan(pl.line, pl.indent + 1)))
                    decl.body = pre_stmts + decl.body
                continue
            if st == "body:" or st.startswith("body:"):
                self.consume()
                inline = st[len("body:"):].strip()
                if inline:
                    decl.body.append(self._parse_stmt_inline(inline, line=sub.line, indent=sub.indent))
                else:
                    decl.body.extend(self._parse_stmt_block(sub.indent))
                continue
            if st == "eff:" or st.startswith("eff:"):
                self.consume()
                inline = st[len("eff:"):].strip()
                if inline:
                    decl.effects.append(self._parse_effect_line(inline, line=sub.line, col=sub.indent + 5))
                else:
                    decl.effects.extend(self._parse_effect_block(sub.indent))
                continue
            raise CdlSyntaxError(
                f"unexpected section {st!r} in {kind} {name!r} (expected goal:, body:, eff:, pre:, doc:, commit_policy:, or when:)",
                line=sub.line,
                column=sub.indent + 1,
            )
        return decl

    def _parse_stmt_block(self, parent_indent: int) -> list[Stmt]:
        if self.peek() is None or self.peek().indent <= parent_indent:
            return []
        block_indent = self.peek().indent
        stmts: list[Stmt] = []
        while self.peek() is not None and self.peek().indent >= block_indent:
            cur = self.peek()
            assert cur is not None
            if cur.indent > block_indent:
                raise CdlSyntaxError(
                    f"unexpected indentation ({cur.indent} vs {block_indent})",
                    line=cur.line,
                    column=cur.indent + 1,
                )
            stmts.append(self._parse_stmt())
        return stmts

    def _parse_stmt_inline(self, text: str, *, line: int, indent: int) -> Stmt:
        saved = self.lines
        saved_pos = self.pos
        try:
            self.lines = [_LogicalLine(line=line, indent=indent, text=text)]
            self.pos = 0
            return self._parse_stmt()
        finally:
            self.lines = saved
            self.pos = saved_pos

    def _parse_stmt(self) -> Stmt:
        cur = self.consume()
        st = cur.text
        span = SourceSpan(cur.line, cur.indent + 1)

        if st == "commit" or st == "commit()":
            return CommitStmt(span=span)
        if st in ("pass", "noop"):
            return PassStmt(span=span)
        if st == "sequential:":
            body = self._parse_stmt_block(cur.indent)
            if not body:
                raise CdlSyntaxError("empty 'sequential:' block", line=cur.line, column=cur.indent + 1)
            return SequentialStmt(body=body, span=span)
        if st == "unordered:":
            body = self._parse_stmt_block(cur.indent)
            if not body:
                raise CdlSyntaxError("empty 'unordered:' block", line=cur.line, column=cur.indent + 1)
            return UnorderedStmt(body=body, span=span)
        if st == "promotable:":
            return self._parse_promotable(cur)
        if st.startswith("foreach ") or st.startswith("forall "):
            if not st.endswith(":"):
                raise CdlSyntaxError("foreach header must end with ':'", line=cur.line, column=cur.indent + 1)
            kw_len = len("foreach ") if st.startswith("foreach ") else len("forall ")
            hdr = st[kw_len:-1].strip()
            if ":" in hdr:
                v_raw, t_raw = hdr.split(":", 1)
            elif " in " in hdr:
                v_raw, t_raw = hdr.split(" in ", 1)
            else:
                raise CdlSyntaxError(
                    f"expected 'foreach <var>: <Type>:', got {st!r}",
                    line=cur.line,
                    column=cur.indent + 1,
                )
            var = v_raw.strip()
            tname = t_raw.strip()
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", var):
                raise CdlSyntaxError(f"invalid foreach variable {var!r}", line=cur.line, column=cur.indent + 1)
            body = self._parse_stmt_block(cur.indent)
            if not body:
                raise CdlSyntaxError("empty 'foreach' block", line=cur.line, column=cur.indent + 1)
            return ForeachStmt(var=var, type_name=tname, body=body, span=span)
        if st.startswith("while "):
            if not st.endswith(":"):
                raise CdlSyntaxError("while header must end with ':'", line=cur.line, column=cur.indent + 1)
            cond_raw = st[len("while "):-1].strip()
            cond = parse_cdl_expr(cond_raw, line=cur.line, col_offset=cur.indent + 7)
            body = self._parse_stmt_block(cur.indent)
            return WhileStmt(condition=cond, body=body, span=span)
        if st.startswith("if "):
            if not st.endswith(":"):
                raise CdlSyntaxError("if header must end with ':'", line=cur.line, column=cur.indent + 1)
            cond = parse_cdl_expr(st[3:-1].strip(), line=cur.line, col_offset=cur.indent + 4)
            then_body = self._parse_stmt_block(cur.indent)
            else_body: list[Stmt] = []
            nxt = self.peek()
            if nxt is not None and nxt.indent == cur.indent and nxt.text == "else:":
                self.consume()
                else_body = self._parse_stmt_block(cur.indent)
            return IfStmt(condition=cond, then_body=then_body, else_body=else_body, span=span)
        if st.startswith("let "):
            rest = st[4:].strip()
            if "=" not in rest:
                raise CdlSyntaxError(f"expected 'let <var> = <expr>', got {st!r}", line=cur.line, column=cur.indent + 1)
            lhs, rhs = rest.split("=", 1)
            lhs = lhs.strip()
            tname: str | None = None
            if ":" in lhs:
                v_raw, t_raw = lhs.split(":", 1)
                var = v_raw.strip()
                tname = t_raw.strip() or None
            else:
                var = lhs
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", var):
                raise CdlSyntaxError(f"invalid let variable {var!r}", line=cur.line, column=cur.indent + 5)
            expr = parse_cdl_expr(rhs.strip(), line=cur.line, col_offset=cur.indent + 1)
            return LetStmt(var=var, expr=expr, type_name=tname, span=span)
        if st.startswith("bind "):
            rest = st[5:].strip()
            where_expr: Expr | None = None
            m_where = re.search(r"\bwhere\b", rest)
            if m_where:
                bind_part = rest[:m_where.start()].strip()
                where_raw = rest[m_where.end():].strip()
                where_expr = parse_cdl_expr(where_raw, line=cur.line, col_offset=cur.indent + 6 + m_where.end())
            else:
                bind_part = rest
            bindings = _parse_param_list(bind_part, line=cur.line, col=cur.indent + 6)
            if not bindings:
                raise CdlSyntaxError("bind requires at least one '<var>: <Type>' binding", line=cur.line, column=cur.indent + 1)
            return BindStmt(bindings=bindings, where=where_expr, span=span)
        if st.startswith("assert "):
            cond = parse_cdl_expr(st[7:].strip(), line=cur.line, col_offset=cur.indent + 8)
            return AssertStmt(condition=cond, span=span)
        if st.startswith("do "):
            call_expr = parse_cdl_expr(st[3:].strip(), line=cur.line, col_offset=cur.indent + 4)
            if not isinstance(call_expr, CallExpr):
                raise CdlSyntaxError(
                    f"'do' requires a controller call like 'do ctrl(args...)', got {st!r}",
                    line=cur.line,
                    column=cur.indent + 4,
                )
            return DoStmt(controller=call_expr.name, args=call_expr.args, span=span)
        if st.startswith("achieve_once "):
            g_expr = parse_cdl_expr(st[len("achieve_once "):].strip(), line=cur.line, col_offset=cur.indent + 14)
            return AchieveStmt(goal=g_expr, once=True, span=span)
        if st.startswith("achieve "):
            g_expr = parse_cdl_expr(st[len("achieve "):].strip(), line=cur.line, col_offset=cur.indent + 9)
            return AchieveStmt(goal=g_expr, once=False, span=span)
        raise CdlSyntaxError(f"unrecognized CDL statement: {st!r}", line=cur.line, column=cur.indent + 1)

    def _parse_promotable(self, cur: _LogicalLine) -> PromotableStmt:
        span = SourceSpan(cur.line, cur.indent + 1)
        if self.peek() is None or self.peek().indent <= cur.indent:
            raise CdlSyntaxError("empty 'promotable:' block", line=cur.line, column=cur.indent + 1)
        block_indent = self.peek().indent
        # Support either explicit <L, M, R> sub-blocks (`left:`/`middle:`/`right:`) or bare statements -> `middle`.
        if self.peek().text in ("left:", "middle:", "right:"):
            left: list[Stmt] = []
            middle: list[Stmt] = []
            right: list[Stmt] = []
            while self.peek() is not None and self.peek().indent == block_indent and self.peek().text in ("left:", "middle:", "right:"):
                sec = self.consume()
                sub_stmts = self._parse_stmt_block(sec.indent)
                if sec.text == "left:":
                    left.extend(sub_stmts)
                elif sec.text == "middle:":
                    middle.extend(sub_stmts)
                else:
                    right.extend(sub_stmts)
            if not (left or middle or right):
                raise CdlSyntaxError("empty 'promotable:' block", line=cur.line, column=cur.indent + 1)
            return PromotableStmt(left=left, middle=middle, right=right, span=span)
        middle = self._parse_stmt_block(cur.indent)
        return PromotableStmt(left=[], middle=middle, right=[], span=span)

    def _parse_effect_block(self, parent_indent: int) -> list[Stmt]:
        if self.peek() is None or self.peek().indent <= parent_indent:
            return []
        block_indent = self.peek().indent
        stmts: list[Stmt] = []
        while self.peek() is not None and self.peek().indent >= block_indent:
            cur = self.peek()
            assert cur is not None
            if cur.indent > block_indent:
                raise CdlSyntaxError("unexpected indentation in eff: block", line=cur.line, column=cur.indent + 1)
            stmts.append(self._parse_effect_stmt())
        return stmts

    def _parse_effect_stmt(self) -> Stmt:
        cur = self.consume()
        st = cur.text
        span = SourceSpan(cur.line, cur.indent + 1)
        if st in ("pass", "noop"):
            return PassStmt(span=span)
        if st.startswith("while "):
            if not st.endswith(":"):
                raise CdlSyntaxError("while header must end with ':'", line=cur.line, column=cur.indent + 1)
            cond = parse_cdl_expr(st[6:-1].strip(), line=cur.line, col_offset=cur.indent + 7)
            body = self._parse_effect_block(cur.indent)
            return WhileStmt(condition=cond, body=body, span=span)
        if st.startswith("foreach ") or st.startswith("forall "):
            if not st.endswith(":"):
                raise CdlSyntaxError("foreach in eff: must end with ':'", line=cur.line, column=cur.indent + 1)
            kw_len = len("foreach ") if st.startswith("foreach ") else len("forall ")
            hdr = st[kw_len:-1].strip()
            if ":" in hdr:
                v_raw, t_raw = hdr.split(":", 1)
            elif " in " in hdr:
                v_raw, t_raw = hdr.split(" in ", 1)
            else:
                raise CdlSyntaxError(f"expected 'foreach <var>: <Type>:' in eff:, got {st!r}", line=cur.line, column=cur.indent + 1)
            body = self._parse_effect_block(cur.indent)
            return ForeachStmt(var=v_raw.strip(), type_name=t_raw.strip(), body=body, span=span)
        if st.startswith("if "):
            if not st.endswith(":"):
                raise CdlSyntaxError("if in eff: must end with ':'", line=cur.line, column=cur.indent + 1)
            cond = parse_cdl_expr(st[3:-1].strip(), line=cur.line, col_offset=cur.indent + 4)
            then_body = self._parse_effect_block(cur.indent)
            else_body: list[Stmt] = []
            nxt = self.peek()
            if nxt is not None and nxt.indent == cur.indent and nxt.text == "else:":
                self.consume()
                else_body = self._parse_effect_block(cur.indent)
            return IfStmt(condition=cond, then_body=then_body, else_body=else_body, span=span)
        return self._parse_effect_line(st, line=cur.line, col=cur.indent + 1)

    def _parse_effect_line(self, st: str, *, line: int, col: int) -> EffectAssignStmt:
        span = SourceSpan(line, col)
        # Support `f(x) = val`, `f(x) <- val`, `f(x) := val`, `not f(x)`, `f(x)`
        m_assign = None
        # Find top-level `=`, `<-`, or `:=` (not `==`, `!=`, `<=`, `>=`)
        depth = 0
        q: str | None = None
        esc = False
        idx = 0
        while idx < len(st):
            ch = st[idx]
            if esc:
                esc = False
                idx += 1
                continue
            if q:
                if ch == "\\" and q == '"':
                    esc = True
                elif ch == q:
                    q = None
                idx += 1
                continue
            if ch in ('"', "'"):
                q = ch
            elif ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth = max(0, depth - 1)
            elif depth == 0:
                two = st[idx:idx + 2]
                if two in ("==", "!=", "<=", ">="):
                    idx += 2
                    continue
                if two in ("<-", ":="):
                    m_assign = (idx, idx + 2)
                    break
                if ch == "=":
                    m_assign = (idx, idx + 1)
                    break
            idx += 1

        if m_assign is not None:
            lhs_raw = st[:m_assign[0]].strip()
            rhs_raw = st[m_assign[1]:].strip()
            lhs = parse_cdl_expr(lhs_raw, line=line, col_offset=col)
            rhs = parse_cdl_expr(rhs_raw, line=line, col_offset=col + m_assign[1])
            if not isinstance(lhs, (CallExpr, VarExpr)):
                raise CdlSyntaxError(f"invalid effect target {lhs_raw!r}", line=line, column=col)
            return EffectAssignStmt(target=lhs, value=rhs, span=span)

        expr = parse_cdl_expr(st, line=line, col_offset=col)
        if isinstance(expr, UnaryExpr) and expr.op == "not" and isinstance(expr.operand, (CallExpr, VarExpr)):
            return EffectAssignStmt(target=expr.operand, value=LiteralExpr(False, span=span), span=span)
        if isinstance(expr, (CallExpr, VarExpr)):
            return EffectAssignStmt(target=expr, value=LiteralExpr(True, span=span), span=span)
        raise CdlSyntaxError(f"invalid effect statement {st!r}", line=line, column=col)


def parse_cdl(source: str) -> CdlProgram:
    """Parse CDL-Core source text into a `CdlProgram` AST (raises `CdlSyntaxError` on syntax errors)."""
    lines = _preprocess_lines(source)
    return _CdlParser(lines).parse_program()


# ---------------------------------------------------------------------------
# Static Validator (`validate_cdl`) — WAFR 2024 Appendix D.1
# ---------------------------------------------------------------------------

def _goal_signature(expr: Expr | None) -> tuple[str, int] | None:
    """Return canonical `(head_lower, arity)` for a goal expression."""
    if expr is None:
        return None
    if isinstance(expr, CallExpr):
        return (expr.name.lower(), len(expr.args))
    if isinstance(expr, VarExpr):
        return (expr.name.lower(), 0)
    if isinstance(expr, UnaryExpr) and expr.op == "not":
        inner = _goal_signature(expr.operand)
        if inner is not None:
            return (f"not:{inner[0]}", inner[1])
    if isinstance(expr, BinaryExpr) and expr.op == "==":
        return _goal_signature(expr.left)
    return None


def _base_type_name(type_expr: str) -> str:
    raw = str(type_expr or "").strip()
    if "[" in raw:
        return raw.split("[", 1)[0].strip()
    return raw


def _is_valid_type(type_expr: str, known_types: set[str]) -> bool:
    raw = str(type_expr or "").strip()
    if not raw:
        return False
    if raw in known_types or raw.lower() in BUILTIN_TYPES:
        return True
    if "[" in raw and raw.endswith("]"):
        ctor = raw.split("[", 1)[0].strip().lower()
        if ctor not in BUILTIN_TYPE_CONSTRUCTORS:
            return False
        inner = raw[raw.index("[") + 1:-1].strip()
        for part in _split_top_level(inner, ","):
            if re.fullmatch(r"\d+", part.strip()):
                continue
            if not _is_valid_type(part.strip(), known_types):
                return False
        return True
    return False


def validate_cdl(source_or_program: str | CdlProgram) -> ValidationResult:
    """Parse (if string) and statically validate a CDL-Core program.

    Enforces WAFR 2024 Appendix D.1 rules:
    1. Rejects non-data-oblivious `while` loops (`E_NON_DATA_OBLIVIOUS_WHILE`).
    2. Rejects direct and indirect self-recursive `behavior` cycles (`E_RECURSIVE_BEHAVIOR`).
    3. Validates declared types, features, controllers, duplicate declarations, and arities.
    """
    if isinstance(source_or_program, str):
        try:
            prog = parse_cdl(source_or_program)
        except CdlSyntaxError as exc:
            return ValidationResult(
                ok=False,
                errors=[CdlDiagnostic(exc.code, exc.raw_message, exc.line, exc.column, "error")],
                warnings=[],
                program=None,
            )
    else:
        prog = source_or_program

    errors: list[CdlDiagnostic] = []
    warnings: list[CdlDiagnostic] = []

    def err(code: str, msg: str, span: SourceSpan) -> None:
        errors.append(CdlDiagnostic(code, msg, span.line, span.column, "error"))

    def warn(code: str, msg: str, span: SourceSpan) -> None:
        warnings.append(CdlDiagnostic(code, msg, span.line, span.column, "warning"))

    # 1. Check duplicate declarations & collect symbol tables
    known_types: set[str] = set(BUILTIN_TYPES)
    seen_typedefs: set[str] = set()
    for td in prog.typedefs:
        if td.name in seen_typedefs:
            err("E_DUPLICATE_DECL", f"duplicate typedef {td.name!r}", td.span)
        seen_typedefs.add(td.name)
        known_types.add(td.name)

    for td in prog.typedefs:
        if td.base_type and not _is_valid_type(td.base_type, known_types):
            err("E_UNKNOWN_TYPE", f"typedef {td.name!r} references unknown base type {td.base_type!r}", td.span)

    features: dict[str, FeatureDecl] = {}
    for feat in prog.features:
        if feat.name in features:
            err("E_DUPLICATE_DECL", f"duplicate feature {feat.name!r}", feat.span)
        features[feat.name] = feat
        for p in feat.params:
            if not _is_valid_type(p.type_name, known_types):
                err("E_UNKNOWN_TYPE", f"feature {feat.name!r} parameter {p.name!r} uses unknown type {p.type_name!r}", p.span)
        if not _is_valid_type(feat.return_type, known_types):
            err("E_UNKNOWN_TYPE", f"feature {feat.name!r} uses unknown return type {feat.return_type!r}", feat.span)

    controllers: dict[str, ControllerDecl] = {}
    for ctrl in prog.controllers:
        if ctrl.name in controllers:
            err("E_DUPLICATE_DECL", f"duplicate controller {ctrl.name!r}", ctrl.span)
        controllers[ctrl.name] = ctrl
        for p in ctrl.params:
            if not _is_valid_type(p.type_name, known_types):
                err("E_UNKNOWN_TYPE", f"controller {ctrl.name!r} parameter {p.name!r} uses unknown type {p.type_name!r}", p.span)

    generators: dict[str, GeneratorDecl] = {}
    for gen in prog.generators:
        if gen.name in generators:
            err("E_DUPLICATE_DECL", f"duplicate generator {gen.name!r}", gen.span)
        generators[gen.name] = gen
        for p in [*gen.params, *gen.outputs]:
            if not _is_valid_type(p.type_name, known_types):
                err("E_UNKNOWN_TYPE", f"generator {gen.name!r} parameter {p.name!r} uses unknown type {p.type_name!r}", p.span)

    for tname in prog.objects:
        if not _is_valid_type(tname, known_types):
            err("E_UNKNOWN_TYPE", f"objects block references unknown type {tname!r}", SourceSpan(1, 1))

    behaviors: dict[str, BehaviorDecl] = {}
    for beh in prog.behaviors:
        if beh.name in behaviors:
            err("E_DUPLICATE_DECL", f"duplicate behavior {beh.name!r}", beh.span)
        behaviors[beh.name] = beh
        for p in beh.params:
            if not _is_valid_type(p.type_name, known_types):
                err("E_UNKNOWN_TYPE", f"behavior {beh.name!r} parameter {p.name!r} uses unknown type {p.type_name!r}", p.span)

    # Helper to validate expressions (features, arities, quantifiers)
    check_features = bool(features)

    def _validate_expr(expr: Expr | None, *, allow_undeclared_goal_head: bool = False) -> None:
        if expr is None:
            return
        if isinstance(expr, CallExpr):
            if check_features and expr.name not in features:
                # Allow generator names or explicit undeclared goal predicate if allowed
                if expr.name not in generators and not allow_undeclared_goal_head:
                    err("E_UNKNOWN_FEATURE", f"undeclared feature {expr.name!r}", expr.span)
            elif expr.name in features:
                expected_n = len(features[expr.name].params)
                if len(expr.args) != expected_n:
                    err(
                        "E_ARITY_MISMATCH",
                        f"feature {expr.name!r} expects {expected_n} argument(s), got {len(expr.args)}",
                        expr.span,
                    )
            for a in expr.args:
                _validate_expr(a)
        elif isinstance(expr, UnaryExpr):
            _validate_expr(expr.operand, allow_undeclared_goal_head=allow_undeclared_goal_head)
        elif isinstance(expr, BinaryExpr):
            _validate_expr(expr.left, allow_undeclared_goal_head=allow_undeclared_goal_head)
            _validate_expr(expr.right)
        elif isinstance(expr, QuantifierExpr):
            if not _is_valid_type(expr.type_name, known_types):
                err("E_UNKNOWN_TYPE", f"quantifier {expr.quantifier} uses unknown type {expr.type_name!r}", expr.span)
            _validate_expr(expr.body)
        elif isinstance(expr, ListExpr):
            for it in expr.items:
                _validate_expr(it)

    for init_eff in prog.init:
        _validate_expr(init_eff.target)
        _validate_expr(init_eff.value)
    if prog.goal is not None:
        _validate_expr(prog.goal, allow_undeclared_goal_head=True)

    # 2. Walk every behavior body & eff: check while loops, controllers, types, achieve graph
    goal_to_behaviors: dict[tuple[str, int], list[str]] = {}
    for beh in prog.behaviors:
        sig = _goal_signature(beh.goal)
        if sig is not None:
            goal_to_behaviors.setdefault(sig, []).append(beh.name)

    call_graph: dict[str, list[tuple[str, SourceSpan]]] = {b.name: [] for b in prog.behaviors}

    def _validate_stmts(beh: BehaviorDecl, stmts: list[Stmt], *, in_eff: bool = False) -> None:
        for st in stmts:
            if isinstance(st, WhileStmt):
                err(
                    "E_NON_DATA_OBLIVIOUS_WHILE",
                    "CDL Appendix D.1 forbids 'while' loops (not data-oblivious / finite-unrollable); "
                    "use bounded 'foreach' or acyclic 'achieve' subgoals",
                    st.span,
                )
                _validate_expr(st.condition)
                _validate_stmts(beh, st.body, in_eff=in_eff)
            elif isinstance(st, LetStmt):
                if st.type_name and not _is_valid_type(st.type_name, known_types):
                    err("E_UNKNOWN_TYPE", f"let variable {st.var!r} uses unknown type {st.type_name!r}", st.span)
                _validate_expr(st.expr)
            elif isinstance(st, BindStmt):
                for b in st.bindings:
                    if not _is_valid_type(b.type_name, known_types):
                        err("E_UNKNOWN_TYPE", f"bind variable {b.name!r} uses unknown type {b.type_name!r}", b.span)
                _validate_expr(st.where)
            elif isinstance(st, AssertStmt):
                _validate_expr(st.condition)
            elif isinstance(st, DoStmt):
                if st.controller not in controllers:
                    err("E_UNKNOWN_CONTROLLER", f"undeclared controller {st.controller!r} in 'do' statement", st.span)
                else:
                    expected_n = len(controllers[st.controller].params)
                    if len(st.args) != expected_n:
                        err(
                            "E_ARITY_MISMATCH",
                            f"controller {st.controller!r} expects {expected_n} argument(s), got {len(st.args)}",
                            st.span,
                        )
                for a in st.args:
                    _validate_expr(a)
            elif isinstance(st, AchieveStmt):
                _validate_expr(st.goal, allow_undeclared_goal_head=True)
                gsig = _goal_signature(st.goal)
                matched_targets: list[str] = []
                if gsig is not None and gsig in goal_to_behaviors:
                    matched_targets.extend(goal_to_behaviors[gsig])
                # Also allow direct behavior-name achieve reference for cycle detection
                if isinstance(st.goal, CallExpr) and st.goal.name in behaviors and st.goal.name not in matched_targets:
                    matched_targets.append(st.goal.name)
                for tgt in matched_targets:
                    call_graph[beh.name].append((tgt, st.span))
            elif isinstance(st, (SequentialStmt, UnorderedStmt)):
                _validate_stmts(beh, st.body, in_eff=in_eff)
            elif isinstance(st, PromotableStmt):
                _validate_stmts(beh, st.left, in_eff=in_eff)
                _validate_stmts(beh, st.middle, in_eff=in_eff)
                _validate_stmts(beh, st.right, in_eff=in_eff)
            elif isinstance(st, ForeachStmt):
                if not _is_valid_type(st.type_name, known_types):
                    err("E_UNKNOWN_TYPE", f"foreach uses unknown type {st.type_name!r}", st.span)
                _validate_stmts(beh, st.body, in_eff=in_eff)
            elif isinstance(st, IfStmt):
                _validate_expr(st.condition)
                _validate_stmts(beh, st.then_body, in_eff=in_eff)
                _validate_stmts(beh, st.else_body, in_eff=in_eff)
            elif isinstance(st, EffectAssignStmt):
                _validate_expr(st.target)
                _validate_expr(st.value)

    for beh in prog.behaviors:
        _validate_expr(beh.goal, allow_undeclared_goal_head=True)
        _validate_stmts(beh, beh.body, in_eff=False)
        _validate_stmts(beh, beh.effects, in_eff=True)

    # 3. Cycle detection in achieve call graph (direct AND indirect self-recursion -> E_RECURSIVE_BEHAVIOR)
    # Use DFS 3-color traversal; report each unique cycle deterministically.
    color: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    reported_cycles: set[tuple[str, ...]] = set()

    def _dfs(node: str, stack: list[str]) -> None:
        color[node] = 1
        stack.append(node)
        for nxt, edge_span in call_graph.get(node, ()):
            if color.get(nxt, 0) == 1:
                cycle_start = stack.index(nxt)
                cycle_nodes = stack[cycle_start:] + [nxt]
                # Canonicalize cycle key to avoid duplicate reports for same cycle
                ring = cycle_nodes[:-1]
                min_idx = ring.index(min(ring))
                key = tuple(ring[min_idx:] + ring[:min_idx])
                if key not in reported_cycles:
                    reported_cycles.add(key)
                    kind_label = "direct" if len(ring) == 1 else "indirect"
                    err(
                        "E_RECURSIVE_BEHAVIOR",
                        f"CDL Appendix D.1 forbids {kind_label} recursive behavior cycle: {' -> '.join(cycle_nodes)}",
                        edge_span,
                    )
            elif color.get(nxt, 0) == 0:
                _dfs(nxt, stack)
        stack.pop()
        color[node] = 2

    for bname in call_graph:
        if color.get(bname, 0) == 0:
            _dfs(bname, [])

    return ValidationResult(ok=not errors, errors=errors, warnings=warnings, program=prog)


# ---------------------------------------------------------------------------
# CDL Formatter (AST -> Canonical Readable `.cdl` Text)
# ---------------------------------------------------------------------------

def _fmt_params(params: list[ParamDecl]) -> str:
    return ", ".join(f"{p.name}: {p.type_name}" for p in params)


def _fmt_stmt(stmt: Stmt, indent: int = 0) -> list[str]:
    pad = " " * indent
    if isinstance(stmt, LetStmt):
        tpart = f": {stmt.type_name}" if stmt.type_name else ""
        return [f"{pad}let {stmt.var}{tpart} = {stmt.expr.to_cdl()}"]
    if isinstance(stmt, BindStmt):
        bpart = _fmt_params(stmt.bindings)
        if stmt.where is not None:
            return [f"{pad}bind {bpart} where {stmt.where.to_cdl()}"]
        return [f"{pad}bind {bpart}"]
    if isinstance(stmt, AssertStmt):
        return [f"{pad}assert {stmt.condition.to_cdl()}"]
    if isinstance(stmt, DoStmt):
        args_s = ", ".join(a.to_cdl() for a in stmt.args)
        return [f"{pad}do {stmt.controller}({args_s})"]
    if isinstance(stmt, AchieveStmt):
        kw = "achieve_once" if stmt.once else "achieve"
        return [f"{pad}{kw} {stmt.goal.to_cdl()}"]
    if isinstance(stmt, CommitStmt):
        return [f"{pad}commit"]
    if isinstance(stmt, PassStmt):
        return [f"{pad}pass"]
    if isinstance(stmt, SequentialStmt):
        lines = [f"{pad}sequential:"]
        for ch in stmt.body:
            lines.extend(_fmt_stmt(ch, indent + 4))
        return lines
    if isinstance(stmt, UnorderedStmt):
        lines = [f"{pad}unordered:"]
        for ch in stmt.body:
            lines.extend(_fmt_stmt(ch, indent + 4))
        return lines
    if isinstance(stmt, PromotableStmt):
        lines = [f"{pad}promotable:"]
        if stmt.left or stmt.right:
            if stmt.left:
                lines.append(f"{pad}    left:")
                for ch in stmt.left:
                    lines.extend(_fmt_stmt(ch, indent + 8))
            if stmt.middle:
                lines.append(f"{pad}    middle:")
                for ch in stmt.middle:
                    lines.extend(_fmt_stmt(ch, indent + 8))
            if stmt.right:
                lines.append(f"{pad}    right:")
                for ch in stmt.right:
                    lines.extend(_fmt_stmt(ch, indent + 8))
        else:
            for ch in stmt.middle:
                lines.extend(_fmt_stmt(ch, indent + 4))
        return lines
    if isinstance(stmt, ForeachStmt):
        lines = [f"{pad}foreach {stmt.var}: {stmt.type_name}:"]
        for ch in stmt.body:
            lines.extend(_fmt_stmt(ch, indent + 4))
        return lines
    if isinstance(stmt, IfStmt):
        lines = [f"{pad}if {stmt.condition.to_cdl()}:"]
        for ch in stmt.then_body:
            lines.extend(_fmt_stmt(ch, indent + 4))
        if stmt.else_body:
            lines.append(f"{pad}else:")
            for ch in stmt.else_body:
                lines.extend(_fmt_stmt(ch, indent + 4))
        return lines
    if isinstance(stmt, WhileStmt):
        lines = [f"{pad}while {stmt.condition.to_cdl()}:"]
        for ch in stmt.body:
            lines.extend(_fmt_stmt(ch, indent + 4))
        return lines
    if isinstance(stmt, EffectAssignStmt):
        return [f"{pad}{stmt.target.to_cdl()} = {stmt.value.to_cdl()}"]
    raise ValueError(f"unsupported statement type: {type(stmt).__name__}")


def format_cdl(program: CdlProgram) -> str:
    """Render a `CdlProgram` AST into canonical, readable `.cdl` source text."""
    lines: list[str] = []
    if program.domain:
        lines.append(f'domain "{program.domain}"')
        lines.append("")

    for td in program.typedefs:
        lines.append(f"typedef {td.name}: {td.base_type}")
    if program.typedefs:
        lines.append("")

    for feat in program.features:
        if feat.params:
            sig = f"feature {feat.name}({_fmt_params(feat.params)}) -> {feat.return_type}"
        else:
            sig = f"feature {feat.name}() -> {feat.return_type}"
        if feat.expr is not None:
            sig = f"{sig}: {feat.expr}"
        lines.append(sig)
    if program.features:
        lines.append("")

    for ctrl in program.controllers:
        ret = f" -> {ctrl.return_type}" if ctrl.return_type else ""
        lines.append(f"controller {ctrl.name}({_fmt_params(ctrl.params)}){ret}")
    if program.controllers:
        lines.append("")

    for gen in program.generators:
        out_part = f" -> ({_fmt_params(gen.outputs)})" if gen.outputs else ""
        if gen.certifies:
            lines.append(f"generator {gen.name}({_fmt_params(gen.params)}){out_part}:")
            lines.append("    certifies:")
            for c in gen.certifies:
                lines.append(f"        {c}")
        else:
            lines.append(f"generator {gen.name}({_fmt_params(gen.params)}){out_part}")
    if program.generators:
        lines.append("")

    for beh in program.behaviors:
        lines.append(f"{beh.kind} {beh.name}({_fmt_params(beh.params)}):")
        if beh.doc:
            lines.append(f"    doc: {json.dumps(beh.doc, ensure_ascii=False)}")
        if beh.commit_policy:
            lines.append(f"    commit_policy: {beh.commit_policy}")
        if beh.when is not None:
            lines.append(f"    when: {json.dumps(beh.when, ensure_ascii=False, sort_keys=True)}")
        if beh.goal is not None:
            lines.append(f"    goal: {beh.goal.to_cdl()}")
        if beh.body:
            lines.append("    body:")
            for st in beh.body:
                lines.extend(_fmt_stmt(st, 8))
        if beh.effects:
            lines.append("    eff:")
            for ef in beh.effects:
                lines.extend(_fmt_stmt(ef, 8))
        lines.append("")

    if program.objects:
        lines.append("objects:")
        for tname, names in program.objects.items():
            lines.append(f"    {', '.join(names)}: {tname}")
        lines.append("")

    if program.init:
        lines.append("init:")
        for ef in program.init:
            lines.extend(_fmt_stmt(ef, 4))
        lines.append("")

    if program.goal is not None:
        lines.append(f"goal: {program.goal.to_cdl()}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# Importer (`.cdl` -> The Harness Skills + Standard BT Subtree)
# ---------------------------------------------------------------------------

def _assert_expr_to_check_spec(expr: Expr) -> dict[str, Any]:
    """Convert a leading CDL `assert` expression into a valid Phase 1 read-only `observe` check."""
    if isinstance(expr, CallExpr):
        args_map = {f"arg{i}": a.to_cdl() for i, a in enumerate(expr.args)}
        return {
            "kind": "observe",
            "verb": expr.name,
            **({"args": args_map} if args_map else {}),
            "expect": {expr.name: True},
        }
    if isinstance(expr, UnaryExpr) and expr.op == "not" and isinstance(expr.operand, CallExpr):
        inner = expr.operand
        args_map = {f"arg{i}": a.to_cdl() for i, a in enumerate(inner.args)}
        return {
            "kind": "observe",
            "verb": inner.name,
            **({"args": args_map} if args_map else {}),
            "expect": {inner.name: False},
        }
    if isinstance(expr, BinaryExpr) and expr.op == "==" and isinstance(expr.left, CallExpr):
        inner = expr.left
        args_map = {f"arg{i}": a.to_cdl() for i, a in enumerate(inner.args)}
        rhs_val: Any = expr.right.value if isinstance(expr.right, LiteralExpr) else expr.right.to_cdl()
        return {
            "kind": "observe",
            "verb": inner.name,
            **({"args": args_map} if args_map else {}),
            "expect": {inner.name: rhs_val},
        }
    return {
        "kind": "observe",
        "verb": "cdl_assert",
        "args": {"expr": expr.to_cdl()},
        "expect": {"ok": True},
    }


def _effect_stmts_to_strings(effects: list[Stmt]) -> list[str]:
    out: list[str] = []
    for ef in effects:
        if isinstance(ef, EffectAssignStmt):
            out.append(f"{ef.target.to_cdl()} = {ef.value.to_cdl()}")
        elif isinstance(ef, ForeachStmt):
            for line in _fmt_stmt(ef, 0):
                out.append(line)
        elif isinstance(ef, IfStmt):
            for line in _fmt_stmt(ef, 0):
                out.append(line)
    return out


def _compile_stmt_list_to_steps(
    stmts: list[Stmt],
    *,
    controllers: dict[str, ControllerDecl],
    bound_goals: set[tuple[str, int]],
    unbound_holes: list[dict[str, Any]],
    behavior_name: str,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for st in stmts:
        if isinstance(st, DoStmt):
            ctrl_slug = _slug(st.controller)
            ctrl_decl = controllers.get(st.controller)
            args_dict: dict[str, Any] = {}
            for idx, a in enumerate(st.args):
                pname = ctrl_decl.params[idx].name if (ctrl_decl and idx < len(ctrl_decl.params)) else f"arg{idx}"
                args_dict[pname] = a.value if isinstance(a, LiteralExpr) else f"${a.to_cdl()}"
            step: dict[str, Any] = {"skill": ctrl_slug}
            if args_dict:
                step["args"] = args_dict
            items.append(step)
        elif isinstance(st, AchieveStmt):
            goal_str = st.goal.to_cdl()
            gsig = _goal_signature(st.goal)
            is_bound = gsig in bound_goals if gsig is not None else False
            if not is_bound:
                unbound_holes.append({
                    "behavior": behavior_name,
                    "goal": goal_str,
                    "line": st.span.line,
                })
            items.append({"achieve": {"goal": goal_str}})
        elif isinstance(st, SequentialStmt):
            sub = _compile_stmt_list_to_steps(
                st.body,
                controllers=controllers,
                bound_goals=bound_goals,
                unbound_holes=unbound_holes,
                behavior_name=behavior_name,
            )
            if sub:
                items.append({"sequential": sub})
        elif isinstance(st, UnorderedStmt):
            sub = _compile_stmt_list_to_steps(
                st.body,
                controllers=controllers,
                bound_goals=bound_goals,
                unbound_holes=unbound_holes,
                behavior_name=behavior_name,
            )
            if sub:
                items.append({"unordered": sub})
        elif isinstance(st, PromotableStmt):
            left = _compile_stmt_list_to_steps(
                st.left,
                controllers=controllers,
                bound_goals=bound_goals,
                unbound_holes=unbound_holes,
                behavior_name=behavior_name,
            )
            mid = _compile_stmt_list_to_steps(
                st.middle,
                controllers=controllers,
                bound_goals=bound_goals,
                unbound_holes=unbound_holes,
                behavior_name=behavior_name,
            )
            right = _compile_stmt_list_to_steps(
                st.right,
                controllers=controllers,
                bound_goals=bound_goals,
                unbound_holes=unbound_holes,
                behavior_name=behavior_name,
            )
            if left or mid or right:
                items.append({"promotable": {"left": left, "middle": mid, "right": right}})
        elif isinstance(st, ForeachStmt):
            # Per WAFR 2024 Sec 2.3 & App A, `foreach` is unordered iteration over finite entities.
            sub = _compile_stmt_list_to_steps(
                st.body,
                controllers=controllers,
                bound_goals=bound_goals,
                unbound_holes=unbound_holes,
                behavior_name=behavior_name,
            )
            if sub:
                items.append({"unordered": sub})
        elif isinstance(st, IfStmt):
            sub = _compile_stmt_list_to_steps(
                st.then_body + st.else_body,
                controllers=controllers,
                bound_goals=bound_goals,
                unbound_holes=unbound_holes,
                behavior_name=behavior_name,
            )
            if sub:
                items.append({"sequential": sub})
        # LetStmt, BindStmt, AssertStmt, CommitStmt, PassStmt do not emit separate step items
        # (opening asserts go to `assert_pre`; full CDL body is preserved cleanly in SKILL.md body).
    return items


def _make_skeleton_program(name: str, params: list[ParamDecl], *, kind: str, goal: str | None = None) -> tuple[str, str]:
    """Generate a loader-gate-compliant stdlib `program.py` + `test.py` skeleton."""
    pnames = [p.name for p in params]
    doc = f"CDL {kind} skeleton for {name}" + (f" (goal: {goal})" if goal else "")
    code = (
        f'"""{doc}."""\n\n'
        f"def main(event=None, **args):\n"
        f"    return {{\n"
        f"        'ok': True,\n"
        f"        'skill': {name!r},\n"
        f"        'kind': {kind!r},\n"
        f"        'params': {pnames!r},\n"
        f"        'args': dict(args),\n"
        f"    }}\n"
    )
    test = (
        f"res = main(event={{'kind': 'cdl.goal'}})\n"
        f"assert isinstance(res, dict) and res.get('ok') is True\n"
        f"assert res.get('skill') == {name!r}\n"
    )
    return code, test


def _behavior_cdl_block(beh: BehaviorDecl) -> str:
    mini = CdlProgram(domain="", behaviors=[beh])
    return format_cdl(mini).strip()


def _extract_embedded_cdl_behavior(body_text: str) -> BehaviorDecl | None:
    """Extract a canonical ` ```cdl ` behavior block from a `SKILL.md` body if present."""
    m = re.search(r"```cdl\s*\n(.*?)```", body_text or "", re.S)
    if not m:
        return None
    try:
        sub_prog = parse_cdl(m.group(1))
    except CdlSyntaxError:
        return None
    return sub_prog.behaviors[0] if sub_prog.behaviors else None


@dataclass
class CompiledSkillSpec:
    name: str
    description: str
    body: str
    cdl_meta: dict[str, Any]
    code: str | None = None
    test: str | None = None
    kind: str = "behavior"  # "behavior" | "controller"

    def render_skill_md(self) -> str:
        return skill_md(
            self.name,
            self.description,
            self.body,
            achieves=self.cdl_meta.get("achieves"),
            params=self.cdl_meta.get("params"),
            assert_pre=self.cdl_meta.get("assert_pre"),
            effects=self.cdl_meta.get("effects"),
            check=self.cdl_meta.get("check"),
            commit_policy=self.cdl_meta.get("commit_policy"),
            steps=self.cdl_meta.get("steps"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "description": self.description,
            "cdl": deepcopy(self.cdl_meta),
            "has_program": bool(self.code),
        }


@dataclass
class CdlCompileResult:
    domain: str
    skills: list[CompiledSkillSpec]
    bt_ops: list[dict[str, Any]]
    unbound_achieve_holes: list[dict[str, Any]]
    declarations: dict[str, Any]
    program: CdlProgram

    def to_dict(self) -> dict[str, Any]:
        return {
            "domain": self.domain,
            "skills": [s.to_dict() for s in self.skills],
            "bt_ops": deepcopy(self.bt_ops),
            "unbound_achieve_holes": deepcopy(self.unbound_achieve_holes),
            "declarations": deepcopy(self.declarations),
        }


def _declarations_payload(program: CdlProgram) -> dict[str, Any]:
    return {
        "domain": program.domain,
        "typedefs": [t.to_dict() for t in program.typedefs],
        "features": [f.to_dict() for f in program.features],
        "controllers": [c.to_dict() for c in program.controllers],
        "generators": [g.to_dict() for g in program.generators],
        "behavior_order": [b.name for b in program.behaviors],
        "objects": {k: list(v) for k, v in program.objects.items()},
        "init": [f"{ef.target.to_cdl()} = {ef.value.to_cdl()}" for ef in program.init],
        "goal": program.goal.to_cdl() if program.goal is not None else None,
    }


def compile_cdl_to_harness(
    source_or_program: str | CdlProgram,
    *,
    domain: str | None = None,
    parent: str = "awake_own",
    before: str | None = "paced_own",
    generate_programs: bool = True,
) -> CdlCompileResult:
    """Validate and compile a CDL-Core program into Harness Skill specs and Standard BT ops
    using ONLY `U_tree = {wake, inject, skill, stop, remind, nothing}` and standard composites
    (`selector`, `sequence`, `parallel`)."""
    val = validate_cdl(source_or_program)
    if not val.ok or val.program is None:
        msgs = "; ".join(e.format() for e in val.errors)
        raise ValueError(f"CDL validation failed: {msgs}")
    prog = val.program
    eff_domain = domain or prog.domain or "cdl_domain"
    domain_slug = _slug(eff_domain)

    controllers = {c.name: c for c in prog.controllers}
    bound_goals: set[tuple[str, int]] = set()
    for beh in prog.behaviors:
        gsig = _goal_signature(beh.goal)
        if gsig is not None:
            bound_goals.add(gsig)

    compiled_skills: list[CompiledSkillSpec] = []
    seen_skill_names: set[str] = set()
    unbound_holes: list[dict[str, Any]] = []

    # 1. Compile opaque controllers into executable skill skeletons (no preconditions/effects on controller itself)
    for ctrl in prog.controllers:
        cname = _slug(ctrl.name)
        if cname in seen_skill_names:
            continue
        seen_skill_names.add(cname)
        params_map = {p.name: p.type_name for p in ctrl.params}
        meta = validate_cdl_metadata({"params": params_map} if params_map else {})
        code, test = _make_skeleton_program(cname, ctrl.params, kind="controller") if generate_programs else (None, None)
        body = (
            f"# {ctrl.name}\n\n"
            f"CDL opaque controller primitive imported from domain `{eff_domain}`.\n\n"
            f"```cdl\ncontroller {ctrl.name}({_fmt_params(ctrl.params)})\n```"
        )
        compiled_skills.append(
            CompiledSkillSpec(
                name=cname,
                description=f"CDL controller {ctrl.name}",
                body=body,
                cdl_meta=meta,
                code=code,
                test=test,
                kind="controller",
            )
        )

    # 2. Compile behaviors/actions into CDL-annotated SKILL.md specs + skeletons
    behavior_by_goal: dict[str, list[tuple[BehaviorDecl, str]]] = {}
    for beh in prog.behaviors:
        bname = _slug(beh.name)
        if bname in seen_skill_names:
            bname = _slug(f"{domain_slug}_{beh.name}")
        seen_skill_names.add(bname)

        # Leading assertions before first action/subgoal -> `assert_pre`
        leading_asserts: list[dict[str, Any]] = []
        for st in beh.body:
            if isinstance(st, AssertStmt):
                leading_asserts.append(_assert_expr_to_check_spec(st.condition))
            elif isinstance(st, (LetStmt, BindStmt)):
                continue
            else:
                break

        step_items = _compile_stmt_list_to_steps(
            beh.body,
            controllers=controllers,
            bound_goals=bound_goals,
            unbound_holes=unbound_holes,
            behavior_name=beh.name,
        )
        steps_spec: dict[str, Any] | None = None
        if len(step_items) == 1 and any(k in step_items[0] for k in ("sequential", "unordered", "promotable")):
            steps_spec = step_items[0]
        elif step_items:
            steps_spec = {"sequential": step_items}

        raw_cdl: dict[str, Any] = {}
        if beh.goal is not None:
            raw_cdl["achieves"] = beh.goal.to_cdl()
        if beh.params:
            raw_cdl["params"] = {p.name: p.type_name for p in beh.params}
        if leading_asserts:
            raw_cdl["assert_pre"] = leading_asserts
        eff_strings = _effect_stmts_to_strings(beh.effects)
        if eff_strings:
            raw_cdl["effects"] = eff_strings
        if beh.commit_policy:
            raw_cdl["commit_policy"] = beh.commit_policy
        elif beh.has_commit():
            raw_cdl["commit_policy"] = "soft"
        if steps_spec is not None:
            raw_cdl["steps"] = steps_spec

        cdl_meta = validate_cdl_metadata(raw_cdl)
        desc = beh.doc or (
            f"CDL {beh.kind} {beh.name}: achieve {cdl_meta['achieves']}"
            if cdl_meta.get("achieves")
            else f"CDL {beh.kind} {beh.name}"
        )
        body = (
            f"# {beh.name}\n\n"
            f"{desc}\n\n"
            f"```cdl\n{_behavior_cdl_block(beh)}\n```"
        )
        code, test = (
            _make_skeleton_program(bname, beh.params, kind=beh.kind, goal=cdl_meta.get("achieves"))
            if generate_programs
            else (None, None)
        )
        compiled_skills.append(
            CompiledSkillSpec(
                name=bname,
                description=desc[:200],
                body=body,
                cdl_meta=cdl_meta,
                code=code,
                test=test,
                kind=beh.kind,
            )
        )

        goal_key = _goal_signature(beh.goal)[0] if _goal_signature(beh.goal) else bname
        behavior_by_goal.setdefault(goal_key, []).append((beh, bname))

    # 3. Compile Standard Growing Behavior Tree ops (strictly U_tree + Selector/Sequence/Parallel)
    bt_ops: list[dict[str, Any]] = []
    if prog.behaviors:
        root_node = f"cdl_{domain_slug}"
        bt_ops.append({
            "op": "add",
            "name": root_node,
            "kind": "selector",
            "parent": parent,
            **({"before": before} if before else {}),
            "when": {"event": "cdl.goal", "match": {"domain": eff_domain}},
            "about": f"CDL domain {eff_domain} goal dispatcher",
        })
        for goal_head, group in behavior_by_goal.items():
            goal_slug = _slug(goal_head)
            if len(group) > 1:
                sel_name = f"cdl_{domain_slug}_goal_{goal_slug}"[:76]
                bt_ops.append({
                    "op": "add",
                    "name": sel_name,
                    "kind": "selector",
                    "parent": root_node,
                    "when": {"event": "cdl.goal", "match": {"goal": goal_head}},
                    "about": f"CDL goal selector for {goal_head}",
                })
                leaf_parent = sel_name
            else:
                leaf_parent = root_node
            for idx, (beh, bname) in enumerate(group):
                leaf_name = f"cdl_{domain_slug}_{bname}"[:78]
                # Choose explicit behavior `when` if declared, else goal-scoped event condition
                if beh.when is not None:
                    leaf_when = deepcopy(beh.when)
                elif len(group) > 1:
                    leaf_when = {"event": "cdl.goal", "match": {"goal": goal_head, "behavior": beh.name}}
                else:
                    leaf_when = {"event": "cdl.goal", "match": {"goal": goal_head}}
                # Determine composite vs leaf: if behavior body is a single top-level `unordered`
                # or `sequential` of bound controllers only AND no achieve holes, still expose the
                # behavior skill as a clean executable leaf so Phase 2 `steps` runtime executes it!
                # Also allow structural composite representation when behavior has `when` or multi-rule selector.
                leaf_do = {"skill": bname} if generate_programs else {"inject": {"text": f"Run CDL behavior {bname}"}}
                bt_ops.append({
                    "op": "add",
                    "name": leaf_name,
                    "kind": "leaf",
                    "parent": leaf_parent,
                    "order": float((idx + 1) * 100),
                    "when": leaf_when,
                    "do": leaf_do,
                    "about": f"{beh.name} -> {beh.goal.to_cdl() if beh.goal else bname}"[:120],
                })

    return CdlCompileResult(
        domain=eff_domain,
        skills=compiled_skills,
        bt_ops=bt_ops,
        unbound_achieve_holes=unbound_holes,
        declarations=_declarations_payload(prog),
        program=prog,
    )


def _apply_bt_ops_atomic(
    tree: Tree,
    ops: list[dict[str, Any]],
    *,
    authority: str = "owner",
    skills: dict[str, Any] | None = None,
    origin: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Apply compiled BT ops via `Tree.evolve(op='batch')` (chunked safely if > MAX_BATCH_OPS)
    and verify `validate_tree_invariants` on the resulting tree."""
    if not ops:
        return []
    # Remove any pre-existing top-level CDL domain root before re-importing cleanly
    first_root = ops[0].get("name")
    eff_ops = list(ops)
    if first_root and tree.node(str(first_root)) is not None:
        eff_ops = [{"op": "remove", "name": str(first_root)}, *eff_ops]

    results: list[dict[str, Any]] = []
    # Chunk into <= MAX_BATCH_OPS batches while keeping parent-before-child order
    for start in range(0, len(eff_ops), MAX_BATCH_OPS):
        chunk = eff_ops[start:start + MAX_BATCH_OPS]
        res = tree.evolve(
            authority=authority,
            op="batch",
            ops=chunk,
            skills=skills,
            origin=origin,
        )
        results.append(res)
    validate_tree_invariants(tree._raw_nodes_map(), authority=authority)
    return results


def import_cdl(
    source_or_path: str | Path,
    *,
    life: Any = None,
    identity: Any = None,
    output_dir: str | Path | None = None,
    dry_run: bool = False,
    generate_programs: bool = True,
    mount_bt: bool = True,
    authority: str = "owner",
    parent: str = "awake_own",
    before: str | None = "paced_own",
    domain: str | None = None,
) -> dict[str, Any]:
    """Import a `.cdl` source string or file path into The Harness (a `Life`, an `Identity`,
    or a standalone `output_dir`).

    Validates via `validate_cdl` before writing anything. Writes Phase 1–3 `SKILL.md` files,
    optional `program.py`/`test.py` skeletons, `cdl-declarations.json`, and mounts the
    compiled Standard BT subtree via atomic `tree.evolve(op="batch")` passing
    `validate_tree_invariants`.
    """
    source_text: str
    source_label = "<string>"
    if isinstance(source_or_path, Path) or (
        isinstance(source_or_path, str)
        and "\n" not in source_or_path
        and Path(source_or_path).is_file()
    ):
        p = Path(source_or_path)
        source_text = p.read_text(encoding="utf-8")
        source_label = str(p)
        if domain is None:
            domain = p.stem
    else:
        source_text = str(source_or_path)

    val = validate_cdl(source_text)
    if not val.ok:
        return {
            "ok": False,
            "source": source_label,
            "errors": [e.to_dict() for e in val.errors],
            "warnings": [w.to_dict() for w in val.warnings],
        }

    compiled = compile_cdl_to_harness(
        val.program,
        domain=domain or (val.program.domain if val.program else None),
        parent=parent,
        before=before,
        generate_programs=generate_programs,
    )

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "source": source_label,
            **compiled.to_dict(),
        }

    written_skills: list[str] = []
    bt_applied: list[str] = []

    if output_dir is not None and life is None and identity is None:
        out_root = Path(output_dir)
        skills_dir = out_root / "skills"
        skills_dir.mkdir(parents=True, exist_ok=True)
        for spec in compiled.skills:
            sdir = skills_dir / spec.name
            sdir.mkdir(parents=True, exist_ok=True)
            atomic_write(sdir / "SKILL.md", spec.render_skill_md())
            if spec.code and spec.test:
                atomic_write(sdir / "program.py", spec.code)
                atomic_write(sdir / "test.py", spec.test)
            written_skills.append(spec.name)
        save_json(out_root / CDL_DECLS_FILENAME, compiled.declarations)
        save_json(out_root / "tree-ops.json", compiled.bt_ops)
        return {
            "ok": True,
            "source": source_label,
            "output_dir": str(out_root),
            "domain": compiled.domain,
            "skills": written_skills,
            "bt_ops": compiled.bt_ops,
            "unbound_achieve_holes": compiled.unbound_achieve_holes,
        }

    target_identity = life.identity if life is not None else identity
    if target_identity is None:
        raise ValueError("import_cdl requires `life`, `identity`, `output_dir`, or `dry_run=True`")

    skills_map_for_bt: dict[str, Any] = {}
    if life is not None:
        for spec in compiled.skills:
            proposal: dict[str, Any] = {
                "name": spec.name,
                "description": spec.description,
                "body": spec.body,
                **spec.cdl_meta,
            }
            if spec.code and spec.test:
                proposal["code"] = spec.code
                proposal["test"] = spec.test
            res = life.learning.learn_skill("main", proposal)
            if not res.get("learned"):
                raise RuntimeError(f"failed to import CDL skill {spec.name!r}: {res}")
            written_skills.append(spec.name)
        skills_map_for_bt = {r["name"]: r for r in life.learning.skills()}
        tree = life.tree
    else:
        skills_root = target_identity.directory / "skills"
        skills_root.mkdir(parents=True, exist_ok=True)
        for spec in compiled.skills:
            sdir = skills_root / spec.name
            sdir.mkdir(parents=True, exist_ok=True)
            atomic_write(sdir / "SKILL.md", spec.render_skill_md())
            if spec.code and spec.test:
                atomic_write(sdir / "program.py", spec.code)
                atomic_write(sdir / "test.py", spec.test)
            save_json(
                sdir / "origin.json",
                {
                    "source": "cdl_import",
                    "domain": compiled.domain,
                    "kind": "program" if (spec.code and spec.test) else "behavior",
                    "evidence": "own_test" if (spec.code and spec.test) else "provisional",
                },
            )
            written_skills.append(spec.name)
            skills_map_for_bt[spec.name] = {
                "name": spec.name,
                "kind": "program" if (spec.code and spec.test) else "behavior",
                "instructions_only": not (spec.code and spec.test),
                "evidence": "own_test" if (spec.code and spec.test) else "provisional",
                "archived": False,
                **spec.cdl_meta,
            }
        tree = Tree(target_identity)

    # Persist domain declarations alongside the identity for lossless export & closed-world checks
    decls_path = target_identity.directory / CDL_DECLS_FILENAME
    existing_decls = read_json(decls_path, {}, recover=True)
    if not isinstance(existing_decls, dict):
        existing_decls = {}
    domains_map = dict(existing_decls.get("domains") or {})
    domains_map[compiled.domain] = compiled.declarations
    save_json(decls_path, {"active_domain": compiled.domain, "domains": domains_map})

    if mount_bt and compiled.bt_ops:
        batch_results = _apply_bt_ops_atomic(
            tree,
            compiled.bt_ops,
            authority=authority,
            skills=skills_map_for_bt,
            origin={"by": authority, "source": "cdl_import", "domain": compiled.domain},
        )
        for br in batch_results:
            bt_applied.extend(br.get("applied") or ())

    return {
        "ok": True,
        "source": source_label,
        "domain": compiled.domain,
        "skills": written_skills,
        "bt_applied": bt_applied,
        "bt_node_count": len(compiled.bt_ops),
        "unbound_achieve_holes": compiled.unbound_achieve_holes,
    }


# ---------------------------------------------------------------------------
# Exporter (The Harness Skills + Custom BT -> Valid `.cdl`)
# ---------------------------------------------------------------------------

def _steps_to_cdl_stmts(steps: dict[str, Any] | list[Any] | None) -> list[Stmt]:
    if not steps:
        return []
    if isinstance(steps, list):
        out: list[Stmt] = []
        for item in steps:
            out.extend(_steps_to_cdl_stmts(item))
        return out
    if not isinstance(steps, dict):
        return []
    if "sequential" in steps:
        children: list[Stmt] = []
        for item in steps["sequential"]:
            children.extend(_steps_to_cdl_stmts(item))
        return [SequentialStmt(body=children)] if children else []
    if "unordered" in steps:
        children = []
        for item in steps["unordered"]:
            children.extend(_steps_to_cdl_stmts(item))
        return [UnorderedStmt(body=children)] if children else []
    if "promotable" in steps:
        prom = steps["promotable"]
        if isinstance(prom, dict):
            left: list[Stmt] = []
            mid: list[Stmt] = []
            right: list[Stmt] = []
            for item in prom.get("left") or ():
                left.extend(_steps_to_cdl_stmts(item))
            for item in prom.get("middle") or ():
                mid.extend(_steps_to_cdl_stmts(item))
            for item in prom.get("right") or ():
                right.extend(_steps_to_cdl_stmts(item))
            return [PromotableStmt(left=left, middle=mid, right=right)]
        if isinstance(prom, list):
            mid = []
            for item in prom:
                mid.extend(_steps_to_cdl_stmts(item))
            return [PromotableStmt(middle=mid)]
    if "skill" in steps:
        sname = str(steps["skill"]).strip()
        args_map = steps.get("args") if isinstance(steps.get("args"), dict) else {}
        arg_exprs: list[Expr] = []
        for val in args_map.values():
            if isinstance(val, str) and val.startswith("$"):
                try:
                    arg_exprs.append(parse_cdl_expr(val[1:]))
                except CdlSyntaxError:
                    arg_exprs.append(LiteralExpr(val))
            elif isinstance(val, (bool, int, float, str)) or val is None:
                arg_exprs.append(LiteralExpr(val))
            else:
                arg_exprs.append(LiteralExpr(str(val)))
        return [DoStmt(controller=sname, args=arg_exprs)]
    if "achieve" in steps:
        ach = steps["achieve"]
        goal_str = str(ach.get("goal") if isinstance(ach, dict) else ach or "").strip()
        if goal_str:
            try:
                gexpr = parse_cdl_expr(goal_str)
            except CdlSyntaxError:
                gexpr = CallExpr(_slug(goal_str), [])
            return [AchieveStmt(goal=gexpr)]
    return []


def _synthesize_behavior_from_skill(parsed: dict[str, Any]) -> tuple[BehaviorDecl, list[ControllerDecl], list[FeatureDecl]]:
    """Synthesize a clean `BehaviorDecl` (plus any referenced controllers/features) from a
    native Harness `SKILL.md` that was not originally imported from `.cdl`."""
    name = _slug(parsed["name"])
    params_raw = parsed.get("params") if isinstance(parsed.get("params"), dict) else {}
    params = [ParamDecl(name=str(k), type_name=str(v) if isinstance(v, str) and v.strip() else "object") for k, v in params_raw.items()]

    goal_expr: Expr | None = None
    achieves_raw = str(parsed.get("achieves") or "").strip()
    if achieves_raw:
        try:
            goal_expr = parse_cdl_expr(achieves_raw)
        except CdlSyntaxError:
            goal_expr = CallExpr(_slug(achieves_raw), [])

    body: list[Stmt] = []
    extra_features: list[FeatureDecl] = []
    extra_controllers: list[ControllerDecl] = []

    # assert_pre -> assert statements
    for pre in parsed.get("assert_pre") or ():
        if not isinstance(pre, dict):
            continue
        if pre.get("kind") == "observe":
            verb = str(pre.get("verb") or "").strip()
            p_args = pre.get("args") if isinstance(pre.get("args"), dict) else {}
            if verb == "cdl_assert" and isinstance(p_args.get("expr"), str):
                try:
                    body.append(AssertStmt(parse_cdl_expr(p_args["expr"])))
                    continue
                except CdlSyntaxError:
                    pass
            if verb:
                call_args: list[Expr] = []
                for av in p_args.values():
                    if isinstance(av, str):
                        try:
                            call_args.append(parse_cdl_expr(av.lstrip("$")))
                        except CdlSyntaxError:
                            call_args.append(LiteralExpr(av))
                    else:
                        call_args.append(LiteralExpr(av))
                call = CallExpr(verb, call_args)
                exp = pre.get("expect")
                if isinstance(exp, dict) and verb in exp and exp[verb] is False:
                    body.append(AssertStmt(UnaryExpr("not", call)))
                elif isinstance(exp, dict) and verb in exp and exp[verb] is not True:
                    body.append(AssertStmt(BinaryExpr("==", call, LiteralExpr(exp[verb]))))
                else:
                    body.append(AssertStmt(call))
                extra_features.append(
                    FeatureDecl(
                        name=verb,
                        params=[ParamDecl(name=f"a{i}", type_name="object") for i in range(len(call_args))],
                        return_type="bool",
                    )
                )

    # steps -> body statements
    step_stmts = _steps_to_cdl_stmts(parsed.get("steps"))
    if step_stmts:
        body.extend(step_stmts)
        # Collect controller stubs for every `do` in steps
        def _collect_do(stmts_in: list[Stmt]) -> None:
            for st in stmts_in:
                if isinstance(st, DoStmt):
                    extra_controllers.append(
                        ControllerDecl(
                            name=st.controller,
                            params=[ParamDecl(name=f"a{i}", type_name="object") for i in range(len(st.args))],
                        )
                    )
                elif isinstance(st, (SequentialStmt, UnorderedStmt, ForeachStmt)):
                    _collect_do(st.body)
                elif isinstance(st, PromotableStmt):
                    _collect_do(st.left + st.middle + st.right)

        _collect_do(step_stmts)
    else:
        # Leaf skill invokes its own controller primitive
        ctrl_name = f"{name}_exec"
        extra_controllers.append(ControllerDecl(name=ctrl_name, params=list(params)))
        body.append(DoStmt(controller=ctrl_name, args=[VarExpr(p.name) for p in params]))

    commit_policy = parsed.get("commit_policy")
    if commit_policy == "soft" and not any(isinstance(s, CommitStmt) for s in body):
        body.append(CommitStmt())

    effects: list[Stmt] = []
    for raw_eff in parsed.get("effects") or ():
        try:
            eff_prog = parse_cdl(f"behavior _tmp():\n    eff:\n        {raw_eff}\n")
            if eff_prog.behaviors and eff_prog.behaviors[0].effects:
                effects.extend(eff_prog.behaviors[0].effects)
        except CdlSyntaxError:
            pass

    beh = BehaviorDecl(
        name=name,
        kind="behavior",
        params=params,
        goal=goal_expr,
        body=body,
        effects=effects,
        doc=str(parsed.get("description") or "").strip(),
        commit_policy=str(commit_policy) if commit_policy else None,
    )
    return beh, extra_controllers, extra_features


def _load_declarations_into_program(decls: dict[str, Any], prog: CdlProgram) -> None:
    if not isinstance(decls, dict):
        return
    if decls.get("domain"):
        prog.domain = str(decls["domain"])
    for td in decls.get("typedefs") or ():
        if isinstance(td, dict) and td.get("name"):
            prog.typedefs.append(TypedefDecl(name=str(td["name"]), base_type=str(td.get("base_type") or "object")))
    for feat in decls.get("features") or ():
        if isinstance(feat, dict) and feat.get("name"):
            params = [ParamDecl(name=str(p["name"]), type_name=str(p.get("type") or "object")) for p in feat.get("params") or ()]
            prog.features.append(
                FeatureDecl(
                    name=str(feat["name"]),
                    params=params,
                    return_type=str(feat.get("return_type") or "bool"),
                    expr=feat.get("expr"),
                )
            )
    for ctrl in decls.get("controllers") or ():
        if isinstance(ctrl, dict) and ctrl.get("name"):
            params = [ParamDecl(name=str(p["name"]), type_name=str(p.get("type") or "object")) for p in ctrl.get("params") or ()]
            prog.controllers.append(
                ControllerDecl(name=str(ctrl["name"]), params=params, return_type=ctrl.get("return_type"))
            )
    for gen in decls.get("generators") or ():
        if isinstance(gen, dict) and gen.get("name"):
            params = [ParamDecl(name=str(p["name"]), type_name=str(p.get("type") or "object")) for p in gen.get("params") or ()]
            outputs = [ParamDecl(name=str(p["name"]), type_name=str(p.get("type") or "object")) for p in gen.get("outputs") or ()]
            prog.generators.append(
                GeneratorDecl(
                    name=str(gen["name"]),
                    params=params,
                    outputs=outputs,
                    certifies=list(gen.get("certifies") or ()),
                )
            )
    raw_objs = decls.get("objects")
    if isinstance(raw_objs, dict):
        for tname, names in raw_objs.items():
            if isinstance(names, list):
                prog.objects[str(tname)] = [str(x) for x in names]
    for init_str in decls.get("init") or ():
        try:
            sub = parse_cdl(f"init:\n    {init_str}\n")
            prog.init.extend(sub.init)
        except CdlSyntaxError:
            pass
    if decls.get("goal"):
        try:
            prog.goal = parse_cdl_expr(str(decls["goal"]))
        except CdlSyntaxError:
            pass


def _collect_custom_bt_behaviors(tree: Tree, existing_behavior_names: set[str], existing_controllers: dict[str, ControllerDecl]) -> list[BehaviorDecl]:
    """Export non-CDL-imported custom soft BT subtrees (`Selector`/`Sequence`/`Parallel` +
    `skill` leaves) into clean CDL behaviors."""
    nodes = tree._raw_nodes_map()
    children_by_parent: dict[str, list[dict[str, Any]]] = {}
    for nd in nodes.values():
        p = nd.get("parent")
        if p is not None:
            children_by_parent.setdefault(str(p), []).append(nd)
    for kids in children_by_parent.values():
        kids.sort(key=lambda n: (float(n.get("order") or 0.0), str(n.get("name") or "")))

    behaviors: list[BehaviorDecl] = []
    reserved = set(T_MIN_HARD_NODES) | set(SEED_NODE_NAMES) | set(CANONICAL_CONTROL_NODES)

    def _is_cdl_origin(nd: dict[str, Any]) -> bool:
        return (nd.get("origin") or {}).get("source") == "cdl_import"

    def _node_to_stmt(nd: dict[str, Any]) -> Stmt | None:
        kind = str(nd.get("kind") or "leaf")
        do = nd.get("do")
        if kind == "leaf":
            if isinstance(do, dict) and isinstance(do.get("skill"), str):
                sname = _slug(do["skill"])
                if sname.startswith("builtin"):
                    return None
                if sname not in existing_controllers:
                    existing_controllers[sname] = ControllerDecl(name=sname, params=[])
                return DoStmt(controller=sname, args=[])
            return None
        kids = [c for c in children_by_parent.get(nd["name"], ()) if c.get("enabled", True)]
        sub_stmts = [s for c in kids if (s := _node_to_stmt(c)) is not None]
        if not sub_stmts:
            return None
        if kind == "sequence":
            return SequentialStmt(body=sub_stmts)
        if kind == "parallel":
            return UnorderedStmt(body=sub_stmts)
        return SequentialStmt(body=sub_stmts)

    for name, nd in sorted(nodes.items()):
        if name in reserved or not nd.get("enabled", True):
            continue
        if _is_cdl_origin(nd):
            continue
        parent = str(nd.get("parent") or "")
        # Only export top-level custom nodes whose parent is a canonical control node
        if parent not in reserved:
            continue
        if name in existing_behavior_names:
            continue
        stmt = _node_to_stmt(nd)
        if stmt is None:
            continue
        bname = _slug(f"bt_{name}")
        if bname in existing_behavior_names:
            continue
        existing_behavior_names.add(bname)
        behaviors.append(
            BehaviorDecl(
                name=bname,
                kind="behavior",
                params=[],
                goal=CallExpr(f"bt_rule_{_slug(name)}", []),
                body=[stmt],
                doc=str(nd.get("about") or f"Exported BT subtree {name}"),
                when=deepcopy(nd.get("when")) if isinstance(nd.get("when"), dict) else None,
            )
        )
    return behaviors


def export_cdl(
    *,
    life: Any = None,
    identity: Any = None,
    source_dir: str | Path | None = None,
    domain: str | None = None,
    include_bt: bool = True,
) -> str:
    """Export an identity's (or directory's) Harness skills and custom BT subtrees into valid,
    readable `.cdl` text.

    Preserves CDL-Core constructs losslessly on round-trip (`parse -> import -> export -> parse`)
    and synthesizes valid `.cdl` for native Harness skills & custom BT subtrees as well.
    """
    if source_dir is not None and life is None and identity is None:
        base_dir = Path(source_dir)
        skills_root = base_dir / "skills"
        decls_path = base_dir / CDL_DECLS_FILENAME
        tree: Tree | None = None
    else:
        target_identity = life.identity if life is not None else identity
        if target_identity is None:
            raise ValueError("export_cdl requires `life`, `identity`, or `source_dir`")
        base_dir = target_identity.directory
        skills_root = base_dir / "skills"
        decls_path = base_dir / CDL_DECLS_FILENAME
        tree = life.tree if life is not None else (Tree(target_identity) if include_bt else None)

    prog = CdlProgram(domain=domain or "harness_exported")

    # 1. Load preserved CDL domain declarations if available
    raw_decls = read_json(decls_path, {}, recover=True)
    behavior_order: list[str] = []
    if isinstance(raw_decls, dict):
        if "domains" in raw_decls and isinstance(raw_decls["domains"], dict):
            chosen_domain = domain or raw_decls.get("active_domain")
            if chosen_domain and chosen_domain in raw_decls["domains"]:
                chosen_payload = raw_decls["domains"][chosen_domain]
                _load_declarations_into_program(chosen_payload, prog)
                behavior_order = list(chosen_payload.get("behavior_order") or ())
            elif len(raw_decls["domains"]) == 1:
                only_decl = next(iter(raw_decls["domains"].values()))
                _load_declarations_into_program(only_decl, prog)
                behavior_order = list(only_decl.get("behavior_order") or ())
        elif raw_decls.get("domain") or raw_decls.get("typedefs") or raw_decls.get("features"):
            _load_declarations_into_program(raw_decls, prog)
            behavior_order = list(raw_decls.get("behavior_order") or ())

    if domain:
        prog.domain = domain

    known_controllers = {c.name: c for c in prog.controllers}
    known_features = {f.name: f for f in prog.features}
    known_types = set(BUILTIN_TYPES) | {t.name for t in prog.typedefs}
    seen_behaviors: set[str] = set()

    # 2. Scan skills/<name>/SKILL.md
    if skills_root.is_dir():
        for folder in sorted(skills_root.iterdir()):
            md_path = folder / "SKILL.md"
            if not folder.is_dir() or not md_path.is_file():
                continue
            try:
                parsed = parse_skill_md(md_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue

            # Skip pure controller skeleton skills (already represented as `controller` decls)
            body_text = str(parsed.get("body") or "")
            m_ctrl = re.search(r"```cdl\s*\n\s*controller\s+([^\n]+)\n```", body_text)
            if m_ctrl and not parsed.get("achieves") and not parsed.get("steps"):
                try:
                    cprog = parse_cdl(f"controller {m_ctrl.group(1).strip()}\n")
                    for cdecl in cprog.controllers:
                        if cdecl.name not in known_controllers:
                            known_controllers[cdecl.name] = cdecl
                            prog.controllers.append(cdecl)
                except CdlSyntaxError:
                    pass
                continue

            # Prefer embedded CDL behavior AST synced with live SKILL.md frontmatter edits
            embedded = _extract_embedded_cdl_behavior(body_text)
            if embedded is not None:
                # Sync live frontmatter updates (`achieves`, `commit_policy`, `description`, `effects`)
                if parsed.get("achieves"):
                    try:
                        embedded.goal = parse_cdl_expr(str(parsed["achieves"]))
                    except CdlSyntaxError:
                        pass
                if parsed.get("commit_policy"):
                    cp = str(parsed["commit_policy"])
                    if embedded.commit_policy is not None or not (cp == "soft" and embedded.has_commit()):
                        embedded.commit_policy = cp
                if embedded.name not in seen_behaviors:
                    seen_behaviors.add(embedded.name)
                    prog.behaviors.append(embedded)
                continue

            # Native Harness skill (only include if it has CDL metadata or steps)
            has_cdl = any(k in parsed for k in CDL_FRONTMATTER_KEYS)
            if not has_cdl:
                continue
            beh, extra_ctrls, extra_feats = _synthesize_behavior_from_skill(parsed)
            if beh.name not in seen_behaviors:
                seen_behaviors.add(beh.name)
                prog.behaviors.append(beh)
            for c in extra_ctrls:
                if c.name not in known_controllers:
                    known_controllers[c.name] = c
                    prog.controllers.append(c)
            for f in extra_feats:
                if f.name not in known_features:
                    known_features[f.name] = f
                    prog.features.append(f)

    # 3. Export custom non-CDL BT subtrees
    if include_bt and tree is not None:
        bt_behaviors = _collect_custom_bt_behaviors(tree, seen_behaviors, known_controllers)
        for c in known_controllers.values():
            if c not in prog.controllers:
                prog.controllers.append(c)
        prog.behaviors.extend(bt_behaviors)

    # 4. Ensure every parameter/feature/goal type or feature referenced by synthesized behaviors is declared
    def _ensure_feature(expr: Expr | None) -> None:
        if expr is None:
            return
        if isinstance(expr, CallExpr):
            if expr.name not in known_features and expr.name not in {g.name for g in prog.generators}:
                fdecl = FeatureDecl(
                    name=expr.name,
                    params=[ParamDecl(name=f"a{i}", type_name="object") for i in range(len(expr.args))],
                    return_type="bool",
                )
                known_features[expr.name] = fdecl
                prog.features.append(fdecl)
            for a in expr.args:
                _ensure_feature(a)
        elif isinstance(expr, UnaryExpr):
            _ensure_feature(expr.operand)
        elif isinstance(expr, BinaryExpr):
            _ensure_feature(expr.left)
            _ensure_feature(expr.right)
        elif isinstance(expr, QuantifierExpr):
            _ensure_feature(expr.body)

    def _ensure_type(tname: str) -> None:
        base = _base_type_name(tname)
        if base and base not in known_types and base.lower() not in BUILTIN_TYPES and base.lower() not in BUILTIN_TYPE_CONSTRUCTORS:
            known_types.add(base)
            prog.typedefs.append(TypedefDecl(name=base, base_type="object"))

    for beh in prog.behaviors:
        for p in beh.params:
            _ensure_type(p.type_name)
        _ensure_feature(beh.goal)
        for ef in beh.effects:
            if isinstance(ef, EffectAssignStmt):
                _ensure_feature(ef.target)
                _ensure_feature(ef.value)

    if behavior_order:
        order_index = {name: idx for idx, name in enumerate(behavior_order)}
        prog.behaviors.sort(key=lambda b: (order_index.get(b.name, len(order_index)), b.name))

    return format_cdl(prog)


# ---------------------------------------------------------------------------
# Optional Bounded Closed-World Symbolic Pre-Verifier (Crow-IW / Proposition 1)
# ---------------------------------------------------------------------------

@dataclass
class ClosedWorldResult:
    ok: bool
    goal_satisfied: bool
    plan: list[dict[str, Any]] = field(default_factory=list)
    final_state: dict[str, Any] = field(default_factory=dict)
    trace: list[dict[str, Any]] = field(default_factory=list)
    failures: list[dict[str, Any]] = field(default_factory=list)
    nodes_explored: int = 0
    width_used: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "goal_satisfied": self.goal_satisfied,
            "plan": deepcopy(self.plan),
            "final_state": deepcopy(self.final_state),
            "trace": deepcopy(self.trace),
            "failures": deepcopy(self.failures),
            "nodes_explored": self.nodes_explored,
            "width_used": self.width_used,
        }


def _atom_key(name: str, args: tuple[Any, ...]) -> str:
    if not args:
        return f"{name}()"
    return f"{name}({', '.join(str(a) for a in args)})"


def _normalize_initial_state(
    program: CdlProgram,
    initial_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    state: dict[str, Any] = {}
    for ef in program.init:
        val = _eval_expr(ef.value, state, {}, program.objects, program)
        if isinstance(ef.target, CallExpr):
            args = tuple(_eval_expr(a, state, {}, program.objects, program) for a in ef.target.args)
            state[_atom_key(ef.target.name, args)] = val
        elif isinstance(ef.target, VarExpr):
            state[_atom_key(ef.target.name, ())] = val
    if initial_state:
        for k, v in initial_state.items():
            # Normalize `pred(a, b)` whitespace cleanly
            try:
                ex = parse_cdl_expr(k)
                if isinstance(ex, CallExpr):
                    args = tuple(a.value if isinstance(a, LiteralExpr) else a.to_cdl() for a in ex.args)
                    state[_atom_key(ex.name, args)] = v
                    continue
                if isinstance(ex, VarExpr):
                    state[_atom_key(ex.name, ())] = v
                    continue
            except CdlSyntaxError:
                pass
            state[str(k)] = v
    return state


def _entities_of_type(
    type_name: str,
    objects: dict[str, list[str]],
    program: CdlProgram,
) -> list[str]:
    """Return all finite entities belonging to `type_name` (including subtypes via `typedef`)."""
    subtypes: set[str] = {type_name}
    changed = True
    while changed:
        changed = False
        for td in program.typedefs:
            if td.base_type in subtypes and td.name not in subtypes:
                subtypes.add(td.name)
                changed = True
    out: list[str] = []
    seen: set[str] = set()
    for t in subtypes:
        for ent in objects.get(t, ()):
            if ent not in seen:
                seen.add(ent)
                out.append(ent)
    return out


def _eval_expr(
    expr: Expr,
    state: dict[str, Any],
    env: dict[str, Any],
    objects: dict[str, list[str]],
    program: CdlProgram,
) -> Any:
    if isinstance(expr, LiteralExpr):
        return expr.value
    if isinstance(expr, VarExpr):
        if expr.name in env:
            return env[expr.name]
        key0 = _atom_key(expr.name, ())
        if key0 in state:
            return state[key0]
        # Bare entity name literal in closed-world (e.g. `a`, `table`, `pose_goal`)
        return expr.name
    if isinstance(expr, CallExpr):
        args = tuple(_eval_expr(a, state, env, objects, program) for a in expr.args)
        key = _atom_key(expr.name, args)
        if key in state:
            return state[key]
        # Closed-world assumption: unspecified boolean features default to False
        fdecl = next((f for f in program.features if f.name == expr.name), None)
        if fdecl is not None and fdecl.expr is not None:
            sub_env = dict(env)
            for p, val in zip(fdecl.params, args):
                sub_env[p.name] = val
            return _eval_expr(parse_cdl_expr(fdecl.expr), state, sub_env, objects, program)
        if fdecl is not None and fdecl.return_type.lower() in ("bool", "boolean"):
            return False
        return False
    if isinstance(expr, UnaryExpr):
        val = _eval_expr(expr.operand, state, env, objects, program)
        if expr.op == "not":
            return not bool(val)
        return -val
    if isinstance(expr, BinaryExpr):
        if expr.op == "and":
            return bool(_eval_expr(expr.left, state, env, objects, program)) and bool(
                _eval_expr(expr.right, state, env, objects, program)
            )
        if expr.op == "or":
            return bool(_eval_expr(expr.left, state, env, objects, program)) or bool(
                _eval_expr(expr.right, state, env, objects, program)
            )
        lhs = _eval_expr(expr.left, state, env, objects, program)
        rhs = _eval_expr(expr.right, state, env, objects, program)
        if expr.op == "==":
            return lhs == rhs
        if expr.op == "!=":
            return lhs != rhs
        if expr.op == "<":
            return lhs < rhs
        if expr.op == "<=":
            return lhs <= rhs
        if expr.op == ">":
            return lhs > rhs
        if expr.op == ">=":
            return lhs >= rhs
        if expr.op == "+":
            return lhs + rhs
        if expr.op == "-":
            return lhs - rhs
        if expr.op == "*":
            return lhs * rhs
        if expr.op == "/":
            return lhs / rhs
    if isinstance(expr, QuantifierExpr):
        ents = _entities_of_type(expr.type_name, objects, program)
        if expr.quantifier == "forall":
            for e in ents:
                sub_env = {**env, expr.var: e}
                if not bool(_eval_expr(expr.body, state, sub_env, objects, program)):
                    return False
            return True
        for e in ents:
            sub_env = {**env, expr.var: e}
            if bool(_eval_expr(expr.body, state, sub_env, objects, program)):
                return True
        return False
    if isinstance(expr, ListExpr):
        vals = [_eval_expr(i, state, env, objects, program) for i in expr.items]
        return tuple(vals) if expr.is_tuple else vals
    return False


def _apply_effects(
    effects: list[Stmt],
    state: dict[str, Any],
    env: dict[str, Any],
    objects: dict[str, list[str]],
    program: CdlProgram,
) -> dict[str, Any]:
    """Deterministically apply a CDL `eff:` block to symbolic state `s_hat`."""
    # Evaluate all assignments against the pre-effect snapshot (simultaneous STRIPS/CDL update)
    updates: dict[str, Any] = {}

    def _collect(stmts: list[Stmt], cur_env: dict[str, Any]) -> None:
        for st in stmts:
            if isinstance(st, EffectAssignStmt):
                val = _eval_expr(st.value, state, cur_env, objects, program)
                if isinstance(st.target, CallExpr):
                    args = tuple(_eval_expr(a, state, cur_env, objects, program) for a in st.target.args)
                    updates[_atom_key(st.target.name, args)] = val
                elif isinstance(st.target, VarExpr):
                    updates[_atom_key(st.target.name, ())] = val
            elif isinstance(st, ForeachStmt):
                for e in _entities_of_type(st.type_name, objects, program):
                    _collect(st.body, {**cur_env, st.var: e})
            elif isinstance(st, IfStmt):
                if bool(_eval_expr(st.condition, state, cur_env, objects, program)):
                    _collect(st.then_body, cur_env)
                elif st.else_body:
                    _collect(st.else_body, cur_env)

    _collect(effects, env)
    next_state = dict(state)
    next_state.update(updates)
    return next_state


def _unify_goal(goal_pattern: Expr, target_goal: Expr, target_env: dict[str, Any], state: dict[str, Any], objects: dict[str, list[str]], program: CdlProgram, param_names: set[str]) -> dict[str, Any] | None:
    """Unify a behavior's declared `goal` pattern with a grounded `achieve` target goal."""
    if isinstance(goal_pattern, UnaryExpr) and goal_pattern.op == "not" and isinstance(target_goal, UnaryExpr) and target_goal.op == "not":
        return _unify_goal(goal_pattern.operand, target_goal.operand, target_env, state, objects, program, param_names)
    if isinstance(goal_pattern, CallExpr) and isinstance(target_goal, CallExpr):
        if goal_pattern.name != target_goal.name or len(goal_pattern.args) != len(target_goal.args):
            return None
        bindings: dict[str, Any] = {}
        for pa, ta in zip(goal_pattern.args, target_goal.args):
            tval = _eval_expr(ta, state, target_env, objects, program)
            if isinstance(pa, VarExpr) and pa.name in param_names:
                if pa.name in bindings and bindings[pa.name] != tval:
                    return None
                bindings[pa.name] = tval
            else:
                pval = _eval_expr(pa, state, bindings, objects, program)
                if pval != tval:
                    return None
        return bindings
    if isinstance(goal_pattern, VarExpr) and isinstance(target_goal, VarExpr):
        return {} if goal_pattern.name == target_goal.name else None
    if isinstance(goal_pattern, BinaryExpr) and goal_pattern.op == "==" and isinstance(target_goal, BinaryExpr) and target_goal.op == "==":
        left_b = _unify_goal(goal_pattern.left, target_goal.left, target_env, state, objects, program, param_names)
        if left_b is None:
            return None
        t_rhs = _eval_expr(target_goal.right, state, target_env, objects, program)
        if isinstance(goal_pattern.right, VarExpr) and goal_pattern.right.name in param_names:
            if goal_pattern.right.name in left_b and left_b[goal_pattern.right.name] != t_rhs:
                return None
            left_b[goal_pattern.right.name] = t_rhs
            return left_b
        p_rhs = _eval_expr(goal_pattern.right, state, left_b, objects, program)
        return left_b if p_rhs == t_rhs else None
    return None


def _simulate_behavior(
    program: CdlProgram,
    beh: BehaviorDecl,
    bindings: dict[str, Any],
    state: dict[str, Any],
    objects: dict[str, list[str]],
    *,
    depth: int,
    max_depth: int,
    budget: list[int],
) -> tuple[bool, dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Simulate one grounded behavior invocation on `state`.
    Returns `(ok, new_state, plan_steps, trace, failures)`."""
    if depth > max_depth:
        return (
            False,
            state,
            [],
            [],
            [{"code": "E_DEPTH_LIMIT", "behavior": beh.name, "message": f"exceeded max_depth={max_depth}"}],
        )
    if budget[0] <= 0:
        return (
            False,
            state,
            [],
            [],
            [{"code": "E_NODE_BUDGET", "behavior": beh.name, "message": "exceeded search node budget"}],
        )
    budget[0] -= 1

    env = dict(bindings)
    cur_state = dict(state)
    plan_steps: list[dict[str, Any]] = []
    trace: list[dict[str, Any]] = [{"event": "enter_behavior", "behavior": beh.name, "bindings": dict(env)}]
    failures: list[dict[str, Any]] = []

    def _exec_stmts(stmts: list[Stmt], s_in: dict[str, Any], e_in: dict[str, Any]) -> tuple[bool, dict[str, Any], dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        s_cur = dict(s_in)
        e_cur = dict(e_in)
        p_acc: list[dict[str, Any]] = []
        t_acc: list[dict[str, Any]] = []
        f_acc: list[dict[str, Any]] = []

        for idx, st in enumerate(stmts):
            if isinstance(st, PassStmt):
                continue
            if isinstance(st, CommitStmt):
                t_acc.append({"event": "commit", "behavior": beh.name})
                continue
            if isinstance(st, LetStmt):
                e_cur[st.var] = _eval_expr(st.expr, s_cur, e_cur, objects, program)
                continue
            if isinstance(st, AssertStmt):
                ok_assert = bool(_eval_expr(st.condition, s_cur, e_cur, objects, program))
                t_acc.append({
                    "event": "assert",
                    "behavior": beh.name,
                    "expr": st.condition.to_cdl(),
                    "ok": ok_assert,
                })
                if not ok_assert:
                    f_acc.append({
                        "code": "E_ASSERT_FAILED",
                        "behavior": beh.name,
                        "expr": st.condition.to_cdl(),
                        "line": st.span.line,
                        "bindings": dict(e_cur),
                        "message": f"assertion failed in {beh.name}: {st.condition.to_cdl()}",
                    })
                    return False, s_cur, e_cur, p_acc, t_acc, f_acc
                continue
            if isinstance(st, BindStmt):
                # Enumerate finite Cartesian product over declared entity types for `bind ... where`
                domains_list = [_entities_of_type(b.type_name, objects, program) for b in st.bindings]
                rest_stmts = stmts[idx + 1:]
                matched_any = False
                last_fail: list[dict[str, Any]] = []
                for combo in itertools.product(*domains_list):
                    cand_env = dict(e_cur)
                    for b, val in zip(st.bindings, combo):
                        cand_env[b.name] = val
                    if st.where is not None and not bool(_eval_expr(st.where, s_cur, cand_env, objects, program)):
                        continue
                    matched_any = True
                    ok_rest, s_r, e_r, p_r, t_r, f_r = _exec_stmts(rest_stmts, s_cur, cand_env)
                    if ok_rest:
                        return True, s_r, e_r, p_acc + p_r, t_acc + t_r, f_acc
                    last_fail = f_r
                if not matched_any:
                    f_acc.append({
                        "code": "E_BIND_UNSAT",
                        "behavior": beh.name,
                        "line": st.span.line,
                        "message": f"no entity assignment satisfies bind in {beh.name}",
                    })
                else:
                    f_acc.extend(last_fail)
                return False, s_cur, e_cur, p_acc, t_acc, f_acc
            if isinstance(st, DoStmt):
                eval_args = [_eval_expr(a, s_cur, e_cur, objects, program) for a in st.args]
                step_rec = {"controller": st.controller, "args": eval_args, "behavior": beh.name}
                p_acc.append(step_rec)
                t_acc.append({"event": "do", **step_rec})
                continue
            if isinstance(st, AchieveStmt):
                # Already satisfied in current state?
                if bool(_eval_expr(st.goal, s_cur, e_cur, objects, program)):
                    t_acc.append({"event": "achieve_already_satisfied", "goal": st.goal.to_cdl()})
                    continue
                # Find matching behaviors whose goal unifies with `st.goal`
                candidates: list[tuple[BehaviorDecl, dict[str, Any]]] = []
                for cand in program.behaviors:
                    if cand.goal is None:
                        continue
                    pnames = {p.name for p in cand.params}
                    ub = _unify_goal(cand.goal, st.goal, e_cur, s_cur, objects, program, pnames)
                    if ub is None:
                        continue
                    # Fill any free behavior parameters not bound by goal via finite objects
                    missing = [p for p in cand.params if p.name not in ub]
                    if not missing:
                        candidates.append((cand, ub))
                    else:
                        doms = [_entities_of_type(p.type_name, objects, program) for p in missing]
                        for combo in itertools.product(*doms):
                            full_b = dict(ub)
                            for p, v in zip(missing, combo):
                                full_b[p.name] = v
                            candidates.append((cand, full_b))
                if not candidates:
                    f_acc.append({
                        "code": "E_UNBOUND_ACHIEVE",
                        "behavior": beh.name,
                        "goal": st.goal.to_cdl(),
                        "line": st.span.line,
                        "message": f"no closed-world behavior achieves {st.goal.to_cdl()}",
                    })
                    return False, s_cur, e_cur, p_acc, t_acc, f_acc
                achieved_ok = False
                cand_failures: list[dict[str, Any]] = []
                for cand, cb in candidates:
                    ok_c, s_c, p_c, t_c, f_c = _simulate_behavior(
                        program,
                        cand,
                        cb,
                        s_cur,
                        objects,
                        depth=depth + 1,
                        max_depth=max_depth,
                        budget=budget,
                    )
                    if ok_c and bool(_eval_expr(st.goal, s_c, e_cur, objects, program)):
                        s_cur = s_c
                        p_acc.extend(p_c)
                        t_acc.extend(t_c)
                        achieved_ok = True
                        break
                    cand_failures.extend(f_c)
                if not achieved_ok:
                    f_acc.append({
                        "code": "E_ACHIEVE_FAILED",
                        "behavior": beh.name,
                        "goal": st.goal.to_cdl(),
                        "line": st.span.line,
                        "message": f"failed to achieve subgoal {st.goal.to_cdl()} in {beh.name}",
                        "causes": cand_failures[:5],
                    })
                    return False, s_cur, e_cur, p_acc, t_acc, f_acc
                continue
            if isinstance(st, SequentialStmt):
                ok_s, s_cur, e_cur, p_s, t_s, f_s = _exec_stmts(st.body, s_cur, e_cur)
                p_acc.extend(p_s)
                t_acc.extend(t_s)
                if not ok_s:
                    f_acc.extend(f_s)
                    return False, s_cur, e_cur, p_acc, t_acc, f_acc
                continue
            if isinstance(st, UnorderedStmt):
                # Try bounded permutations (cap at 24 permutations for <=4 items, else original + reverse)
                perms = (
                    list(itertools.permutations(st.body))
                    if len(st.body) <= 4
                    else [tuple(st.body), tuple(reversed(st.body))]
                )
                ok_u = False
                last_fu: list[dict[str, Any]] = []
                for perm in perms:
                    ok_p, s_p, e_p, p_p, t_p, f_p = _exec_stmts(list(perm), s_cur, e_cur)
                    if ok_p:
                        s_cur, e_cur = s_p, e_p
                        p_acc.extend(p_p)
                        t_acc.extend(t_p)
                        ok_u = True
                        break
                    last_fu = f_p
                if not ok_u:
                    f_acc.extend(last_fu)
                    return False, s_cur, e_cur, p_acc, t_acc, f_acc
                continue
            if isinstance(st, PromotableStmt):
                # <L, M, R>: run L, then bounded orderings of M, then R
                if st.left:
                    ok_l, s_cur, e_cur, p_l, t_l, f_l = _exec_stmts(st.left, s_cur, e_cur)
                    p_acc.extend(p_l)
                    t_acc.extend(t_l)
                    if not ok_l:
                        f_acc.extend(f_l)
                        return False, s_cur, e_cur, p_acc, t_acc, f_acc
                if st.middle:
                    ok_m, s_cur, e_cur, p_m, t_m, f_m = _exec_stmts(
                        [UnorderedStmt(body=st.middle, span=st.span)], s_cur, e_cur
                    )
                    p_acc.extend(p_m)
                    t_acc.extend(t_m)
                    if not ok_m:
                        f_acc.extend(f_m)
                        return False, s_cur, e_cur, p_acc, t_acc, f_acc
                if st.right:
                    ok_r, s_cur, e_cur, p_r, t_r, f_r = _exec_stmts(st.right, s_cur, e_cur)
                    p_acc.extend(p_r)
                    t_acc.extend(t_r)
                    if not ok_r:
                        f_acc.extend(f_r)
                        return False, s_cur, e_cur, p_acc, t_acc, f_acc
                continue
            if isinstance(st, ForeachStmt):
                ents = _entities_of_type(st.type_name, objects, program)
                for e in ents:
                    ok_f, s_cur, _, p_f, t_f, f_f = _exec_stmts(st.body, s_cur, {**e_cur, st.var: e})
                    p_acc.extend(p_f)
                    t_acc.extend(t_f)
                    if not ok_f:
                        f_acc.extend(f_f)
                        return False, s_cur, e_cur, p_acc, t_acc, f_acc
                continue
            if isinstance(st, IfStmt):
                branch = st.then_body if bool(_eval_expr(st.condition, s_cur, e_cur, objects, program)) else st.else_body
                if branch:
                    ok_i, s_cur, e_cur, p_i, t_i, f_i = _exec_stmts(branch, s_cur, e_cur)
                    p_acc.extend(p_i)
                    t_acc.extend(t_i)
                    if not ok_i:
                        f_acc.extend(f_i)
                        return False, s_cur, e_cur, p_acc, t_acc, f_acc
                continue

        return True, s_cur, e_cur, p_acc, t_acc, f_acc

    ok_body, cur_state, env, b_plan, b_trace, b_fail = _exec_stmts(beh.body, cur_state, env)
    plan_steps.extend(b_plan)
    trace.extend(b_trace)
    failures.extend(b_fail)
    if not ok_body:
        return False, cur_state, plan_steps, trace, failures

    if beh.effects:
        cur_state = _apply_effects(beh.effects, cur_state, env, objects, program)
        trace.append({"event": "apply_eff", "behavior": beh.name, "bindings": dict(env)})

    if beh.goal is not None:
        goal_ok = bool(_eval_expr(beh.goal, cur_state, env, objects, program))
        trace.append({"event": "check_goal", "behavior": beh.name, "goal": beh.goal.to_cdl(), "ok": goal_ok})
        if not goal_ok:
            failures.append({
                "code": "E_GOAL_NOT_ACHIEVED",
                "behavior": beh.name,
                "goal": beh.goal.to_cdl(),
                "bindings": dict(env),
                "message": f"behavior {beh.name!r} completed but goal {beh.goal.to_cdl()!r} is false in final state",
            })
            return False, cur_state, plan_steps, trace, failures

    return True, cur_state, plan_steps, trace, failures


def _state_true_atoms(state: dict[str, Any]) -> tuple[tuple[str, Any], ...]:
    return tuple(sorted((k, v) for k, v in state.items() if v is not False and v is not None))


def plan_closed_world(
    source_or_program: str | CdlProgram,
    goal: str | Expr | None = None,
    *,
    initial_state: dict[str, Any] | None = None,
    objects: dict[str, list[str]] | None = None,
    max_width: int = 2,
    max_depth: int = 8,
    max_nodes: int = 2000,
) -> ClosedWorldResult:
    """Optional bounded Crow-IW (Iterative Widening) closed-world planner & soundness pre-verifier.

    Searches over grounded behavior applications with novelty width `w = 1..max_width` and
    verifies every `assert` precondition and final `goal` via Proposition 1 forward simulation.
    """
    val = validate_cdl(source_or_program)
    if not val.ok or val.program is None:
        return ClosedWorldResult(
            ok=False,
            goal_satisfied=False,
            failures=[e.to_dict() for e in val.errors],
        )
    prog = val.program
    eff_objects = {k: list(v) for k, v in (objects if objects is not None else prog.objects).items()}
    state0 = _normalize_initial_state(prog, initial_state)
    goal_expr = parse_cdl_expr(goal) if isinstance(goal, str) else (goal if goal is not None else prog.goal)
    if goal_expr is None:
        return ClosedWorldResult(
            ok=False,
            goal_satisfied=False,
            final_state=state0,
            failures=[{"code": "E_MISSING_GOAL", "message": "closed-world planning requires a goal expression"}],
        )

    if bool(_eval_expr(goal_expr, state0, {}, eff_objects, prog)):
        return ClosedWorldResult(ok=True, goal_satisfied=True, plan=[], final_state=state0, nodes_explored=1, width_used=0)

    # Pre-enumerate grounded candidate behavior applications (primitive or composite with effects)
    grounded_actions: list[tuple[BehaviorDecl, dict[str, Any]]] = []
    for beh in prog.behaviors:
        if not beh.params:
            grounded_actions.append((beh, {}))
            continue
        doms = [_entities_of_type(p.type_name, eff_objects, prog) for p in beh.params]
        if any(not d for d in doms):
            continue
        for combo in itertools.product(*doms):
            grounded_actions.append((beh, {p.name: v for p, v in zip(beh.params, combo)}))

    total_explored = 0
    for width in range(1, max(1, max_width) + 1):
        seen_tuples: set[tuple[Any, ...]] = set()
        # Seed novelty table with initial state's atom combinations up to `width`
        atoms0 = _state_true_atoms(state0)
        for k in range(1, min(width, len(atoms0)) + 1):
            for tup in itertools.combinations(atoms0, k):
                seen_tuples.add(tup)

        frontier: list[tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], int]] = [
            (state0, [], [], 0)
        ]
        explored_this_width = 0

        while frontier and explored_this_width < max_nodes:
            cur_s, cur_plan, cur_trace, depth = frontier.pop(0)
            if depth >= max_depth:
                continue
            for beh, bmap in grounded_actions:
                if explored_this_width >= max_nodes:
                    break
                explored_this_width += 1
                total_explored += 1
                sub_budget = [max(32, max_nodes // 4)]
                ok_step, nxt_s, step_plan, step_trace, _ = _simulate_behavior(
                    prog,
                    beh,
                    bmap,
                    cur_s,
                    eff_objects,
                    depth=0,
                    max_depth=max_depth,
                    budget=sub_budget,
                )
                if not ok_step:
                    continue
                new_plan = cur_plan + (step_plan or [{"behavior": beh.name, "bindings": dict(bmap)}])
                new_trace = cur_trace + step_trace
                if bool(_eval_expr(goal_expr, nxt_s, {}, eff_objects, prog)):
                    return ClosedWorldResult(
                        ok=True,
                        goal_satisfied=True,
                        plan=new_plan,
                        final_state=nxt_s,
                        trace=new_trace,
                        nodes_explored=total_explored,
                        width_used=width,
                    )
                # IW(width) novelty test
                atoms_n = _state_true_atoms(nxt_s)
                is_novel = False
                for k in range(1, min(width, len(atoms_n)) + 1):
                    for tup in itertools.combinations(atoms_n, k):
                        if tup not in seen_tuples:
                            is_novel = True
                            seen_tuples.add(tup)
                if is_novel:
                    frontier.append((nxt_s, new_plan, new_trace, depth + 1))

    return ClosedWorldResult(
        ok=False,
        goal_satisfied=False,
        final_state=state0,
        failures=[{
            "code": "E_NO_SOUND_PLAN",
            "goal": goal_expr.to_cdl(),
            "message": f"no sound closed-world plan found for {goal_expr.to_cdl()!r} within max_width={max_width}, max_depth={max_depth}, max_nodes={max_nodes}",
        }],
        nodes_explored=total_explored,
        width_used=max_width,
    )


def verify_closed_world(
    source_or_program: str | CdlProgram,
    *,
    goal: str | Expr | None = None,
    initial_state: dict[str, Any] | None = None,
    objects: dict[str, list[str]] | None = None,
    behavior: str | None = None,
    bindings: dict[str, Any] | None = None,
    plan: list[tuple[str, dict[str, Any]]] | None = None,
    max_width: int = 2,
    max_depth: int = 8,
    max_nodes: int = 2000,
) -> ClosedWorldResult:
    """Opt-in bounded closed-world symbolic pre-verifier (WAFR 2024 Proposition 1).

    Supports three modes:
    1. Explicit `plan` (`[(behavior_name, bindings_dict), ...]`): simulates every step in order,
       verifying all `assert` preconditions, per-behavior `goal`, and optional final `goal`.
    2. Single `behavior` (+ optional `bindings`): simulates the behavior (including recursive
       acyclic `achieve` expansion, `bind ... where`, `foreach`, `unordered`, `promotable`).
    3. Goal-directed (`goal` or program `goal:`): runs bounded Crow-IW (`plan_closed_world`).
    """
    val = validate_cdl(source_or_program)
    if not val.ok or val.program is None:
        return ClosedWorldResult(
            ok=False,
            goal_satisfied=False,
            failures=[e.to_dict() for e in val.errors],
        )
    prog = val.program
    eff_objects = {k: list(v) for k, v in (objects if objects is not None else prog.objects).items()}
    state = _normalize_initial_state(prog, initial_state)
    beh_map = {b.name: b for b in prog.behaviors}
    goal_expr = parse_cdl_expr(goal) if isinstance(goal, str) else (goal if goal is not None else prog.goal)

    if plan is not None:
        cur_state = dict(state)
        all_steps: list[dict[str, Any]] = []
        all_trace: list[dict[str, Any]] = []
        budget = [max_nodes]
        for idx, (bname, bargs) in enumerate(plan):
            beh = beh_map.get(bname)
            if beh is None:
                return ClosedWorldResult(
                    ok=False,
                    goal_satisfied=False,
                    plan=all_steps,
                    final_state=cur_state,
                    trace=all_trace,
                    failures=[{"code": "E_UNKNOWN_BEHAVIOR", "step": idx, "message": f"unknown behavior {bname!r}"}],
                    nodes_explored=max_nodes - budget[0],
                )
            ok_s, cur_state, s_plan, s_trace, s_fail = _simulate_behavior(
                prog, beh, dict(bargs or {}), cur_state, eff_objects, depth=0, max_depth=max_depth, budget=budget
            )
            all_steps.extend(s_plan)
            all_trace.extend(s_trace)
            if not ok_s:
                return ClosedWorldResult(
                    ok=False,
                    goal_satisfied=False,
                    plan=all_steps,
                    final_state=cur_state,
                    trace=all_trace,
                    failures=s_fail,
                    nodes_explored=max_nodes - budget[0],
                )
        g_ok = bool(_eval_expr(goal_expr, cur_state, {}, eff_objects, prog)) if goal_expr is not None else True
        fails = []
        if not g_ok and goal_expr is not None:
            fails.append({
                "code": "E_GOAL_NOT_ACHIEVED",
                "goal": goal_expr.to_cdl(),
                "message": f"plan completed all steps but final goal {goal_expr.to_cdl()!r} is false",
            })
        return ClosedWorldResult(
            ok=g_ok,
            goal_satisfied=g_ok,
            plan=all_steps,
            final_state=cur_state,
            trace=all_trace,
            failures=fails,
            nodes_explored=max_nodes - budget[0],
        )

    if behavior is not None:
        beh = beh_map.get(behavior)
        if beh is None:
            return ClosedWorldResult(
                ok=False,
                goal_satisfied=False,
                final_state=state,
                failures=[{"code": "E_UNKNOWN_BEHAVIOR", "message": f"unknown behavior {behavior!r}"}],
            )
        budget = [max_nodes]
        ok_b, final_s, b_plan, b_trace, b_fail = _simulate_behavior(
            prog, beh, dict(bindings or {}), state, eff_objects, depth=0, max_depth=max_depth, budget=budget
        )
        g_ok = ok_b and (bool(_eval_expr(goal_expr, final_s, {}, eff_objects, prog)) if goal_expr is not None else True)
        if ok_b and not g_ok and goal_expr is not None:
            b_fail.append({
                "code": "E_GOAL_NOT_ACHIEVED",
                "goal": goal_expr.to_cdl(),
                "message": f"behavior {behavior!r} succeeded but target goal {goal_expr.to_cdl()!r} is false",
            })
        return ClosedWorldResult(
            ok=g_ok,
            goal_satisfied=g_ok,
            plan=b_plan,
            final_state=final_s,
            trace=b_trace,
            failures=b_fail,
            nodes_explored=max_nodes - budget[0],
        )

    return plan_closed_world(
        prog,
        goal=goal_expr,
        initial_state=initial_state,
        objects=eff_objects,
        max_width=max_width,
        max_depth=max_depth,
        max_nodes=max_nodes,
    )
