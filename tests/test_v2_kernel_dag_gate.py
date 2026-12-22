"""Ghost Bot v2 Wave 1 Tier-1 gate: the world kernel's import DAG and anti-cheat rules, read from the AST.

The three world kernel modules are `SharedSubstrate` (SUB, `world_substrate.py`),
`EventTopologyGraph` (ETG, `event_topology.py`) and `ObjectiveBroadcastField` (OBF,
`objective_broadcast.py`). Whichever of them exists on the branch is checked:

* imports form a DAG that follows OBF -> ETG -> SUB (no reverse edge, no cycle);
* a kernel module imports only the standard library, `harness.sdk`, the world primitives
  `world_kernel` / `open_objects`, and kernel peers along an allowed edge; nothing reachable from
  it touches agent state (memory, dynamics, tree, session, life, identity, preferences) or a
  concrete world object (browser, workspace, chats, moments);
* anti-cheat 1: no fixed-period wake-up (`time.sleep`, `asyncio.sleep`, timers, schedulers,
  `while True` loops);
* anti-cheat 3: no read of an agent preference, reward or personality field.

Every rule is also run against synthetic violating sources, so the gate is shown to fail when it should.
"""

from __future__ import annotations

import ast
import itertools
import re
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PLACES = REPO / "packages" / "agent" / "harness_agent" / "places"
PACKAGE = "harness_agent.places"

KERNEL: dict[str, str] = {"SUB": "world_substrate", "ETG": "event_topology", "OBF": "objective_broadcast"}
MODULE_TO_KERNEL = {f"{PACKAGE}.{mod}": key for key, mod in KERNEL.items()}
# OBF -> ETG -> SUB, plus the contract's direct OBF -> SUB use of `WorldObjectSpec` (wave1_contracts.md section 1).
ALLOWED_KERNEL_EDGES = {("OBF", "ETG"), ("ETG", "SUB"), ("OBF", "SUB")}
WORLD_PRIMITIVES = {f"{PACKAGE}.world_kernel", f"{PACKAGE}.open_objects"}
ALLOWED_PROJECT_PREFIXES = ("harness.sdk",)
FORBIDDEN_SEGMENTS = {
    "memory", "dynamics", "tree", "session", "sessions", "identity", "persona", "preferences", "reward", "rewards",
    "browser", "workspace", "chats", "moments", "skills", "learning", "cognition",
}
FORBIDDEN_PREFIXES = ("life",)  # life, life_core, life_runtime, ...
FORBIDDEN_CALLS = {
    "time.sleep", "asyncio.sleep", "threading.Timer", "sched.scheduler", "signal.alarm", "signal.setitimer",
}
FORBIDDEN_MODULES = {"sched", "asyncio"}
# Anti-cheat 3 matches whole words of an identifier (split on `_`, punctuation and camelCase), never
# substrings: `personal_root` is a path, not a persona, and `file_extension` holds no tension.
AGENT_STATE_WORDS = frozenset({
    "prefer", "prefers", "preferred", "preference", "preferences",
    "persona", "personas", "personality", "personalities",
    "reward", "rewards", "mood", "moods",
    "satiate", "satiated", "satiation", "satiety",
    "homeostat", "homeostasis", "homeostatic",
    "subjective", "tension", "tensions",
})
AGENT_STATE_PHRASES = frozenset({("slow", "weight"), ("w", "i")})
_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")


def identifier_words(name: str) -> list[str]:
    """`agent_personaTraits` -> ['agent', 'persona', 'traits']; `HTTPServer2` -> ['http', 'server', '2']."""
    return [w.lower() for w in _WORD.findall(name)]


def names_agent_state(name: str) -> bool:
    words = identifier_words(name)
    return any(w in AGENT_STATE_WORDS for w in words) or bool(set(itertools.pairwise(words)) & AGENT_STATE_PHRASES)


# ---------------------------------------------------------------------------
# AST readers
# ---------------------------------------------------------------------------


def resolve_imports(tree: ast.AST, module: str) -> set[str]:
    """Absolute dotted names imported by a module (relative imports resolved against ``module``)."""
    package = module.rsplit(".", 1)[0]
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package.split(".")
                base = base[: len(base) - (node.level - 1)] if node.level > 1 else base
                prefix = ".".join(base + ([node.module] if node.module else []))
            else:
                prefix = node.module or ""
            # `from p import x` may name a submodule `p.x` or a symbol of `p`: record both readings, and let the
            # checks skip `p.x` when `p` is itself a module they accept.
            out.add(prefix)
            out.update(f"{prefix}.{alias.name}" for alias in node.names)
    return out


def is_stdlib(name: str) -> bool:
    return name.split(".")[0] in sys.stdlib_module_names or name == "__future__"


def forbidden_reason(name: str) -> str | None:
    for seg in name.split("."):
        if seg in FORBIDDEN_SEGMENTS or seg.startswith(FORBIDDEN_PREFIXES):
            return f"imports {name!r} (agent state or a concrete world object)"
    if name.split(".")[0] in FORBIDDEN_MODULES:
        return f"imports {name!r} (scheduler / event-loop timers)"
    return None


def import_violations(source: str, module: str) -> tuple[list[str], set[tuple[str, str]]]:
    """(violations, kernel edges) for one module's imports."""
    me = MODULE_TO_KERNEL[module]
    problems: list[str] = []
    edges: set[tuple[str, str]] = set()
    for name in sorted(resolve_imports(ast.parse(source), module)):
        reason = forbidden_reason(name)
        if reason:
            problems.append(f"{me}: {reason}")
            continue
        if name in MODULE_TO_KERNEL:
            target = MODULE_TO_KERNEL[name]
            if target != me:
                edges.add((me, target))
                if (me, target) not in ALLOWED_KERNEL_EDGES:
                    problems.append(f"{me}: kernel edge {me} -> {target} is not allowed (OBF -> ETG -> SUB)")
            continue
        if name == PACKAGE or is_stdlib(name) or name in WORLD_PRIMITIVES or name.startswith(ALLOWED_PROJECT_PREFIXES):
            continue
        if name.rsplit(".", 1)[0] in WORLD_PRIMITIVES | set(MODULE_TO_KERNEL):  # a symbol: `from .x import Name`
            continue
        problems.append(f"{me}: imports {name!r}, outside the world-kernel allowlist")
    return problems, edges


def find_cycle(edges: set[tuple[str, str]]) -> list[str] | None:
    graph: dict[str, set[str]] = {}
    for a, b in edges:
        graph.setdefault(a, set()).add(b)
    state: dict[str, int] = {}
    path: list[str] = []

    def visit(n: str) -> list[str] | None:
        state[n] = 1
        path.append(n)
        for m in sorted(graph.get(n, ())):
            if state.get(m) == 1:
                return path[path.index(m):] + [m]
            if m not in state and (cycle := visit(m)):
                return cycle
        state[n] = 2
        path.pop()
        return None

    for n in sorted(graph):
        if n not in state and (cycle := visit(n)):
            return cycle
    return None


def call_name(node: ast.Call, aliases: dict[str, str]) -> str:
    parts: list[str] = []
    target = node.func
    while isinstance(target, ast.Attribute):
        parts.append(target.attr)
        target = target.value
    if isinstance(target, ast.Name):
        parts.append(aliases.get(target.id, target.id))
    return ".".join(reversed(parts))


def timer_violations(source: str, label: str) -> list[str]:
    """Anti-cheat 1: fixed-period wake-ups."""
    tree = ast.parse(source)
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                aliases[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for a in node.names:
                aliases[a.asname or a.name] = f"{node.module}.{a.name}"
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and call_name(node, aliases) in FORBIDDEN_CALLS:
            out.append(f"{label}:{node.lineno}: calls {call_name(node, aliases)} (fixed-period wake-up)")
        if isinstance(node, ast.While) and isinstance(node.test, ast.Constant) and node.test.value:
            out.append(f"{label}:{node.lineno}: `while True` loop (a kernel never polls on its own)")
    return out


def agent_state_violations(source: str, label: str) -> list[str]:
    """Anti-cheat 3: names, attributes, parameters and keys that read agent preference state (docstrings excluded)."""
    out = []
    for node in ast.walk(ast.parse(source)):
        names: list[tuple[str, int]] = []
        if isinstance(node, ast.Name):
            names.append((node.id, node.lineno))
        elif isinstance(node, ast.Attribute):
            names.append((node.attr, node.lineno))
        elif isinstance(node, ast.arg):
            names.append((node.arg, node.lineno))
        elif isinstance(node, ast.keyword) and node.arg:
            names.append((node.arg, getattr(node.value, "lineno", 0)))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.append((node.name, node.lineno))
        elif isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
            names.append((node.slice.value, node.lineno))
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in {"get", "pop", "setdefault"}
              and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
            names.append((node.args[0].value, node.lineno))
        out.extend(f"{label}:{line}: reads {name!r} (agent preference / reward state)"
                   for name, line in names if names_agent_state(name))
    return out


def project_closure_violations(start_module: str, source: str, root: Path = REPO / "packages" / "agent") -> list[str]:
    """Follow imports into `harness_agent` modules reachable from a kernel module; none may touch agent state."""
    seen: set[str] = set()
    pending = [(start_module, source)]
    problems: list[str] = []
    while pending:
        mod, src = pending.pop()
        for name in sorted(resolve_imports(ast.parse(src), mod)):
            if not name.startswith("harness_agent.") or name in seen:
                continue
            seen.add(name)
            reason = forbidden_reason(name)
            if reason:
                problems.append(f"{start_module} -> ... -> {mod}: {reason}")
                continue
            path = root / Path(*name.split(".")).with_suffix(".py")
            if path.is_file():
                pending.append((name, path.read_text(encoding="utf-8")))
    return problems


def kernel_sources() -> dict[str, str]:
    return {key: (PLACES / f"{mod}.py").read_text(encoding="utf-8")
            for key, mod in KERNEL.items() if (PLACES / f"{mod}.py").is_file()}


# ---------------------------------------------------------------------------
# The gate on this branch
# ---------------------------------------------------------------------------


class WorldKernelGateTests(unittest.TestCase):
    def test_objective_broadcast_is_present(self) -> None:
        self.assertIn("OBF", kernel_sources())

    def test_kernel_import_graph_is_an_acyclic_obf_etg_sub_chain(self) -> None:
        sources = kernel_sources()
        all_edges: set[tuple[str, str]] = set()
        problems: list[str] = []
        for key, src in sources.items():
            found, edges = import_violations(src, f"{PACKAGE}.{KERNEL[key]}")
            problems += found
            all_edges |= edges
        self.assertEqual(problems, [])
        self.assertIsNone(find_cycle(all_edges))
        self.assertLessEqual(all_edges, ALLOWED_KERNEL_EDGES)

    def test_nothing_reachable_from_the_kernel_touches_agent_state(self) -> None:
        problems = []
        for key, src in kernel_sources().items():
            problems += project_closure_violations(f"{PACKAGE}.{KERNEL[key]}", src)
        self.assertEqual(problems, [])

    def test_no_fixed_period_wake_up_and_no_agent_preference_reads(self) -> None:
        problems = []
        for key, src in kernel_sources().items():
            problems += timer_violations(src, KERNEL[key])
            problems += agent_state_violations(src, KERNEL[key])
        self.assertEqual(problems, [])


class GateCatchesViolationsTests(unittest.TestCase):
    """Negative probes: each rule fails on a source that breaks it, and stays quiet on a clean one."""

    OBF = f"{PACKAGE}.objective_broadcast"
    SUB = f"{PACKAGE}.world_substrate"

    def test_import_rules(self) -> None:
        clean = "from __future__ import annotations\nimport json\nfrom .event_topology import TopologyPort\nfrom harness.sdk import atomic_write\n"
        self.assertEqual(import_violations(clean, self.OBF), ([], {("OBF", "ETG")}))
        cases = {
            "from harness_agent.memory.state import MemoryStore\n": "agent state",
            "from ..tree import dynamics\n": "agent state",
            "import harness_agent.life_core\n": "agent state",
            "from harness_agent.places import moments\n": "concrete world object",
            "from harness_browser.benches.browser import runtime\n": "concrete world object",
            "from harness_agent.runtime.world_runtime import WorldV2Runtime\n": "outside the world-kernel allowlist",
            "import numpy\n": "outside the world-kernel allowlist",
            "import sched\n": "scheduler",
        }
        for src, why in cases.items():
            with self.subTest(src=src):
                problems, _ = import_violations(src, self.OBF)
                self.assertTrue(problems and why in problems[0], problems)
        reverse, edges = import_violations("from .objective_broadcast import ObjectiveBroadcastField\n", self.SUB)
        self.assertEqual(edges, {("SUB", "OBF")})
        self.assertIn("not allowed", reverse[0])

    def test_cycle_detection(self) -> None:
        self.assertIsNone(find_cycle({("OBF", "ETG"), ("ETG", "SUB"), ("OBF", "SUB")}))
        self.assertEqual(find_cycle({("OBF", "ETG"), ("ETG", "SUB"), ("SUB", "OBF")}), ["ETG", "SUB", "OBF", "ETG"])

    def test_timer_rules(self) -> None:
        self.assertEqual(timer_violations("import time\nnow = time.time()\nwhile now < 3:\n    now += 1\n", "ok"), [])
        for src in ("import time\nwhile True:\n    time.sleep(3600)\n",
                    "from time import sleep as nap\nnap(60)\n",
                    "import threading\nthreading.Timer(30, print).start()\n",
                    "import asyncio as aio\nasync def f():\n    await aio.sleep(5)\n",
                    "while 1:\n    pass\n"):
            with self.subTest(src=src):
                self.assertNotEqual(timer_violations(src, "bad"), [])

    def test_agent_preference_rules(self) -> None:
        clean = '"""Never reads agent preferences or rewards (docstrings are prose)."""\nx = state.get("kappa_ext")\n'
        self.assertEqual(agent_state_violations(clean, "ok"), [])
        for src in ("score = agent.preferences['terminal']\n", "w = cfg.get('personality')\n",
                    "def f(reward):\n    return reward\n", "m = self.mood\n", "w_i = weights\n",
                    "field(slow_weight=0.5)\n", "p = agent_persona\n", "t = self.personaTraits\n",
                    "def f(preference_weight):\n    return preference_weight\n", "x = d['moodLevel']\n",
                    "class RewardModel:\n    pass\n", "y = cfg.get('homeostatic-set-point')\n"):
            with self.subTest(src=src):
                self.assertNotEqual(agent_state_violations(src, "bad"), [])

    def test_agent_preference_rules_match_whole_words_not_substrings(self) -> None:
        # Path and file names that merely contain a forbidden word as a substring are not agent state
        # (W1A's `personal_root` directory boundary tripped the earlier substring match).
        for src in ("def __init__(self, personal_root):\n    self._personal_root = personal_root\n",
                    "r = self.personal_root\n", "x = obj.personalRoot\n", "e = path.file_extension\n",
                    "def f(*, intension, item_count):\n    return intension\n", "s = d['personalization']\n",
                    "k = window_index\n", "a = raw_input\n"):
            with self.subTest(src=src):
                self.assertEqual(agent_state_violations(src, "ok"), [])
        self.assertEqual(identifier_words("agent_personaTraits"), ["agent", "persona", "traits"])
        self.assertEqual(identifier_words("_personal_root"), ["personal", "root"])
        self.assertEqual(identifier_words("HTTPServer2"), ["http", "server", "2"])

    def test_closure_follows_project_imports(self) -> None:
        # The real world primitives are clean, so a kernel module that composes them stays clean.
        src = "from harness_agent.places.world_kernel import WorldKernel\nfrom harness_agent.places.open_objects import OpenObjectRegistry\n"
        self.assertEqual(project_closure_violations(self.SUB, src), [])
        self.assertNotEqual(project_closure_violations(self.SUB, "from harness_agent.memory import state\n"), [])
        # Two hops away: a clean-looking primitive that itself reaches into agent memory.
        with tempfile.TemporaryDirectory() as tmp:
            places = Path(tmp) / "harness_agent" / "places"
            places.mkdir(parents=True)
            (places / "helper.py").write_text("from harness_agent.memory.state import MemoryStore\n", encoding="utf-8")
            problems = project_closure_violations(self.SUB, "from harness_agent.places.helper import thing\n", root=Path(tmp))
            self.assertTrue(any("harness_agent.places.helper" in p and "memory" in p for p in problems), problems)


if __name__ == "__main__":
    unittest.main()
