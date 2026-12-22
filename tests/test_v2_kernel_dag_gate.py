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

Two rules cover both tiers of wave3_contracts.md section 6: the world kernel above and the agent
kernel (`AMS`, `SDH`, `BTSG`, `GCC`, checked as their files land, with their own DAG edges):

* rule A (static): a `harness_agent` submodule is imported by its full path, never as
  `from <package> import <submodule>`, which runs the package's lazy `__getattr__` and can load the
  legacy `places.places` and `memory.state` without any import naming them;
* rule B (runtime): each module, imported alone in a fresh isolated interpreter, loads neither the
  legacy places / `memory.state` / chats / seed objects nor any concrete world object; a world kernel
  module loads no agent-tier package at all.

Every rule is also run against synthetic violating sources, so the gate is shown to fail when it should.
"""

from __future__ import annotations

import ast
import itertools
import json
import re
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Mapping, Sequence
from pathlib import Path

from harness.sdk import hidden_window_kwargs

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
# Two tiers (wave3_contracts.md section 1.1 / 6): the world kernel and the agent kernel
# ---------------------------------------------------------------------------

AGENT_ROOT = REPO / "packages" / "agent"
WORLD_LAYER: dict[str, str] = {key: f"{PACKAGE}.{mod}" for key, mod in KERNEL.items()}
AGENT_LAYER: dict[str, str] = {
    "AMS": "harness_agent.memory.atomic_memory",
    "SDH": "harness_agent.tree.subjective_drive",
    "BTSG": "harness_agent.tree.skill_growth",
    "GCC": "harness_agent.runtime.goal_context_compiler",
}
LAYERS = {"world": WORLD_LAYER, "agent": AGENT_LAYER}
GATED = {**WORLD_LAYER, **AGENT_LAYER}
GATED_KEY = {dotted: key for key, dotted in GATED.items()}
# The 7-module Hasse DAG: GCC -> BTSG -> {SDH, AMS}, SDH -> OBF, AMS -> ETG, OBF -> ETG -> SUB (+ read-only GCC/AMS uses).
ALLOWED_AGENT_EDGES = {("GCC", "BTSG"), ("GCC", "AMS"), ("GCC", "ETG"), ("GCC", "SUB"), ("BTSG", "SDH"),
                       ("BTSG", "AMS"), ("SDH", "OBF"), ("AMS", "ETG"), ("AMS", "SUB")}
# Concrete world objects and the chat/legacy places no kernel module may reach, statically or at runtime.
CONCRETE_LEAVES = frozenset({"app_object", "browser_object", "terminal_object", "moments", "chats", "seed_objects"})
RUNTIME_FORBIDDEN_EXACT = frozenset({
    "harness_agent.places.places", "harness_agent.memory.state", "harness_agent.places.chats",
    "harness_agent.places.seed_objects",
})
RUNTIME_FORBIDDEN_PREFIXES = ("benches.browser", "harness_browser")
WORLD_RUNTIME_FORBIDDEN_PREFIXES = ("harness_agent.memory", "harness_agent.tree", "harness_agent.runtime",
                                    "harness_agent.identity", "harness_agent.safety")


def module_file(dotted: str, root: Path = AGENT_ROOT) -> Path:
    return root / Path(*dotted.split(".")).with_suffix(".py")


def present(layer: Mapping[str, str], root: Path = AGENT_ROOT) -> dict[str, str]:
    """The layer's modules whose files exist on this branch (the rest are not written yet)."""
    return {key: dotted for key, dotted in layer.items() if module_file(dotted, root).is_file()}


def is_package(dotted: str, root: Path = AGENT_ROOT) -> bool:
    return (root / Path(*dotted.split(".")) / "__init__.py").is_file()


def is_submodule(dotted: str, root: Path = AGENT_ROOT) -> bool:
    return module_file(dotted, root).is_file() or is_package(dotted, root)


def package_submodule_imports(source: str, module: str, root: Path = AGENT_ROOT) -> list[str]:
    """Rule A: `from <package> import <submodule>` runs the package's `__getattr__` before it finds the submodule.

    `harness_agent.places.__getattr__` imports the legacy `places.places` (and with it `memory.state`) for any
    name outside its submodule list, so such an import loads more than the AST says. Import the submodule by
    its full path: `from harness_agent.places.objective_broadcast import X` or `import harness_agent.places.x`.
    """
    package = module.rsplit(".", 1)[0]
    out = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.ImportFrom):
            continue
        if node.level:
            base = package.split(".")
            base = base[: len(base) - (node.level - 1)] if node.level > 1 else base
            target = ".".join(base + ([node.module] if node.module else []))
        else:
            target = node.module or ""
        if not target.startswith("harness_agent") or not is_package(target, root):
            continue
        for alias in node.names:
            if is_submodule(f"{target}.{alias.name}", root):
                out.append(f"{module}:{node.lineno}: `from {target} import {alias.name}` loads the package's "
                           f"lazy attributes; import `{target}.{alias.name}` by its full path")
    return out


def runtime_loaded_modules(dotted: str, extra_paths: Sequence[Path] = ()) -> list[str]:
    """Import one module alone in a fresh isolated interpreter and return every module it loaded."""
    paths = [str(p) for p in (*extra_paths, REPO / "src", AGENT_ROOT)]
    script = ("import importlib, json, sys\n"
              f"sys.path[:0] = {paths!r}\n"
              f"importlib.import_module({dotted!r})\n"
              "print(json.dumps(sorted(sys.modules)))\n")
    proc = subprocess.run([sys.executable, "-I", "-c", script], capture_output=True, text=True, timeout=120,
                          check=False, **hidden_window_kwargs())
    if proc.returncode != 0:
        raise AssertionError(f"importing {dotted} failed:\n{proc.stderr[-2000:]}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


def runtime_leaks(loaded: Sequence[str], *, world: bool) -> list[str]:
    """Rule B: modules a gated module must never pull in at runtime, whatever its imports look like."""
    agent_tier = set(AGENT_LAYER.values())
    out = []
    for name in loaded:
        if (name in RUNTIME_FORBIDDEN_EXACT or name.startswith(RUNTIME_FORBIDDEN_PREFIXES)
                or name.rsplit(".", 1)[-1] in CONCRETE_LEAVES - {"chats", "seed_objects"}
                or (world and (name in agent_tier or name.startswith(WORLD_RUNTIME_FORBIDDEN_PREFIXES)))):
            out.append(name)
    return out


def agent_import_violations(source: str, module: str) -> tuple[list[str], set[tuple[str, str]]]:
    """(violations, gated edges) for an agent-tier module: no concrete world object, only DAG edges."""
    me = GATED_KEY[module]
    problems: list[str] = []
    edges: set[tuple[str, str]] = set()
    for name in sorted(resolve_imports(ast.parse(source), module)):
        if any(seg in CONCRETE_LEAVES or seg == "browser" for seg in name.split(".")) or name.startswith(
                RUNTIME_FORBIDDEN_PREFIXES):
            problems.append(f"{me}: imports {name!r} (a concrete world object or chat surface)")
            continue
        if name.split(".")[0] in FORBIDDEN_MODULES:
            problems.append(f"{me}: imports {name!r} (scheduler / event-loop timers)")
            continue
        target = GATED_KEY.get(name)
        if target and target != me:
            edges.add((me, target))
            if (me, target) not in ALLOWED_AGENT_EDGES:
                problems.append(f"{me}: kernel edge {me} -> {target} is not in the 7-module DAG")
    return problems, edges


# BTSG learns over ports: it must not reach the tree's own reaction/evolution/settlement machinery or
# the world loop directly (their closure pulls in places.chats), contract §1.1 / §4.
AGENT_FORBIDDEN_IMPORTS = {
    "BTSG": ("harness_agent.tree.reactions", "harness_agent.tree.evolution", "harness_agent.tree.settlement",
             "harness_agent.runtime.world_loop"),
}
# Names in the compiler that hold the scan patterns themselves; their pieces are not instructions.
SCRIPT_PATTERN_NAMES = ("_SCRIPT", "_REPORT", "_QTY")


def forbidden_agent_imports(source: str, module: str) -> list[str]:
    me = GATED_KEY[module]
    banned = AGENT_FORBIDDEN_IMPORTS.get(me, ())
    return [f"{me}: imports {name!r} directly (use a duck-typed port)"
            for name in sorted(resolve_imports(ast.parse(source), module))
            if any(name == b or name.startswith(b + ".") for b in banned)]


# The integration slice's composition root wires the seven modules together. It sits above them: none of
# them may import it, and it takes every object as an argument instead of importing a concrete one.
COMPOSITION_ROOT = "harness_agent.runtime.agent_kernel"


def composition_root_imports(source: str, module: str) -> list[str]:
    return [f"{GATED_KEY.get(module, module)}: imports the composition root {name!r}"
            for name in sorted(resolve_imports(ast.parse(source), module))
            if name == COMPOSITION_ROOT or name.startswith(COMPOSITION_ROOT + ".")]


def script_literal_violations(source: str, label: str) -> list[str]:
    """Anti-cheat #2 on the kernel's own text: no string literal prescribes behaviour to the model."""
    from harness_agent.runtime.goal_context_compiler import _SCRIPT, _matches

    tree = ast.parse(source)
    skip: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id.startswith(SCRIPT_PATTERN_NAMES) for t in node.targets):
            skip.update(id(n) for n in ast.walk(node.value))
    return [f"{label}: line {node.lineno} reads as a behaviour script: {node.value[:60]!r}"
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip
            and _matches(_SCRIPT, node.value)]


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


class TwoTierGateTests(unittest.TestCase):
    """Rules A and B on every gated module present on this branch, both tiers."""

    def test_covered_modules(self) -> None:
        # The world kernel is all here; agent-tier modules join the gate as their files land.
        self.assertEqual(sorted(present(WORLD_LAYER)), ["ETG", "OBF", "SUB"])
        self.assertLessEqual(set(present(AGENT_LAYER)), set(AGENT_LAYER))

    def test_rule_a_submodules_are_imported_by_full_path(self) -> None:
        problems = []
        for dotted in present(GATED).values():
            problems += package_submodule_imports(module_file(dotted).read_text(encoding="utf-8"), dotted)
        self.assertEqual(problems, [])

    def test_rule_b_runtime_imports_stay_inside_the_kernel(self) -> None:
        for layer, modules in LAYERS.items():
            for key, dotted in present(modules).items():
                with self.subTest(module=key):
                    loaded = runtime_loaded_modules(dotted)
                    self.assertIn(dotted, loaded)
                    self.assertEqual(runtime_leaks(loaded, world=layer == "world"), [])

    def test_all_four_agent_modules_are_present(self) -> None:
        self.assertEqual(sorted(present(AGENT_LAYER)), ["AMS", "BTSG", "GCC", "SDH"])

    def test_btsg_reaches_the_tree_only_through_ports(self) -> None:
        problems = []
        for key, dotted in present(AGENT_LAYER).items():
            problems += forbidden_agent_imports(module_file(dotted).read_text(encoding="utf-8"), dotted)
        self.assertEqual(problems, [])

    def test_no_kernel_string_reads_as_a_behaviour_script(self) -> None:
        problems = []
        for key, dotted in present(GATED).items():
            problems += script_literal_violations(module_file(dotted).read_text(encoding="utf-8"), key)
        self.assertEqual(problems, [])

    def test_agent_tier_follows_the_dag_and_has_no_timers(self) -> None:
        problems: list[str] = []
        edges: set[tuple[str, str]] = set()
        for key, dotted in present(AGENT_LAYER).items():
            src = module_file(dotted).read_text(encoding="utf-8")
            found, found_edges = agent_import_violations(src, dotted)
            problems += found + timer_violations(src, key)
            edges |= found_edges
        self.assertEqual(problems, [])
        self.assertIsNone(find_cycle(edges | ALLOWED_KERNEL_EDGES))


class CompositionRootTests(unittest.TestCase):
    """The integration wiring (contract §6, A3) depends on the kernel; the kernel never depends on it."""

    def test_no_kernel_module_imports_the_composition_root(self) -> None:
        problems = []
        for dotted in present(GATED).values():
            problems += composition_root_imports(module_file(dotted).read_text(encoding="utf-8"), dotted)
        self.assertEqual(problems, [])

    def test_composition_root_loads_no_concrete_object_and_has_no_timers(self) -> None:
        src = module_file(COMPOSITION_ROOT).read_text(encoding="utf-8")
        self.assertEqual(timer_violations(src, "agent_kernel") + script_literal_violations(src, "agent_kernel"), [])
        loaded = runtime_loaded_modules(COMPOSITION_ROOT)
        self.assertIn(COMPOSITION_ROOT, loaded)
        self.assertEqual(runtime_leaks(loaded, world=False), [])
        # It wires the modules it is given; it imports none of them itself.
        self.assertEqual([m for m in loaded if m in set(GATED.values())], [])

    def test_probe_catches_a_kernel_module_importing_it(self) -> None:
        bad = "from harness_agent.runtime.agent_kernel import AgentKernel\n"
        self.assertTrue(composition_root_imports(bad, AGENT_LAYER["BTSG"]))
        self.assertEqual(composition_root_imports("import json\n", AGENT_LAYER["BTSG"]), [])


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

    def test_btsg_port_rule(self) -> None:
        btsg = AGENT_LAYER["BTSG"]
        self.assertEqual(forbidden_agent_imports("from harness_agent.tree.subjective_drive import CHANNELS\n", btsg), [])
        for src in ("from harness_agent.tree.reactions import Reaction\n", "import harness_agent.tree.settlement\n",
                    "from ..runtime.world_loop import WorldLoop\n", "from .evolution import evolve\n"):
            with self.subTest(src=src):
                self.assertNotEqual(forbidden_agent_imports(src, btsg), [])
        self.assertEqual(forbidden_agent_imports("from harness_agent.tree.reactions import Reaction\n",
                                                 AGENT_LAYER["SDH"]), [])

    def test_script_literal_rule(self) -> None:
        self.assertEqual(script_literal_violations('PROMPT = "Answer briefly and cite sources."\n', "ok"), [])
        self.assertEqual(script_literal_violations('_SCRIPT = re.compile(r"send two short messages")\n', "ok"), [])
        for src in ('PROMPT = "Always send two short messages, like WeChat."\n',
                    'def f():\n    return {"description": "Reply in a few short messages."}\n',
                    'NOTE = "每天发一条动态"\n'):
            with self.subTest(src=src):
                self.assertNotEqual(script_literal_violations(src, "bad"), [])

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


    def test_rule_a_flags_package_spelling_only(self) -> None:
        for src in ("from harness_agent.places import objective_broadcast\n",
                    "from harness_agent.places import event_topology, world_substrate\n",
                    "from harness_agent.memory import state\n", "from harness_agent import places\n",
                    "from . import event_topology\n"):
            with self.subTest(src=src):
                self.assertNotEqual(package_submodule_imports(src, self.OBF), [])
        for src in ("from harness_agent.places.objective_broadcast import CHANNELS\n",
                    "import harness_agent.places.event_topology\n", "from .event_topology import TopologyPort\n",
                    "from harness_agent.places import WorldKernel\n",  # a symbol, not a submodule
                    "from harness.sdk import atomic_write\n", "import json\n"):
            with self.subTest(src=src):
                self.assertEqual(package_submodule_imports(src, self.OBF), [])

    def test_rule_b_sees_what_the_ast_cannot(self) -> None:
        # The package spelling of an allowed module drags in the legacy places and agent memory at runtime.
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "probe_package_spelling.py").write_text(
                "from harness_agent.places import objective_broadcast\n", encoding="utf-8")
            Path(tmp, "probe_full_path.py").write_text(
                "from harness_agent.places.objective_broadcast import CHANNELS\n", encoding="utf-8")
            Path(tmp, "probe_concrete.py").write_text(
                "import harness_agent.places.seed_objects\n", encoding="utf-8")
            Path(tmp, "probe_agent_tier.py").write_text("import harness_agent.tree.dynamics\n", encoding="utf-8")
            dirty = runtime_leaks(runtime_loaded_modules("probe_package_spelling", [Path(tmp)]), world=True)
            self.assertIn("harness_agent.places.places", dirty)
            self.assertIn("harness_agent.memory.state", dirty)
            self.assertEqual(runtime_leaks(runtime_loaded_modules("probe_full_path", [Path(tmp)]), world=True), [])
            self.assertIn("harness_agent.places.seed_objects",
                          runtime_leaks(runtime_loaded_modules("probe_concrete", [Path(tmp)]), world=False))
            tree_loaded = runtime_loaded_modules("probe_agent_tier", [Path(tmp)])
            self.assertEqual(runtime_leaks(tree_loaded, world=False), [])  # fine for the agent tier
            self.assertIn("harness_agent.tree.dynamics", runtime_leaks(tree_loaded, world=True))  # not for the world

    def test_agent_tier_rules(self) -> None:
        sdh, btsg, gcc = AGENT_LAYER["SDH"], AGENT_LAYER["BTSG"], AGENT_LAYER["GCC"]
        clean = ("from harness_agent.places.objective_broadcast import CHANNELS\n"
                 "from harness_agent.tree.dynamics import CognitiveDynamics\n")
        self.assertEqual(agent_import_violations(clean, sdh), ([], {("SDH", "OBF")}))
        for module, src, why in (
            (sdh, "from harness_agent.places.browser_object import BrowserWorldObject\n", "concrete"),
            (gcc, "import harness_agent.places.terminal_object\n", "concrete"),
            (btsg, "from harness_agent.places.chats import ChatStore\n", "concrete"),
            (gcc, "from harness_agent.places.seed_objects import seed\n", "concrete"),
            (sdh, "import sched\n", "scheduler"),
            (sdh, "from harness_agent.tree.skill_growth import BehaviorTreeAndSkillGrowth\n", "not in the 7-module DAG"),
            (btsg, "from harness_agent.runtime.goal_context_compiler import compile_context\n", "not in the"),
        ):
            with self.subTest(src=src):
                problems, _ = agent_import_violations(src, module)
                self.assertTrue(problems and why in problems[0], problems)
        # The world kernel never reaches up into the agent tier.
        for dotted in AGENT_LAYER.values():
            with self.subTest(world_imports=dotted):
                problems, _ = import_violations(f"import {dotted}\n", self.OBF)
                self.assertNotEqual(problems, [])
        self.assertEqual(find_cycle({("GCC", "BTSG"), ("BTSG", "SDH"), ("SDH", "GCC")}), ["BTSG", "SDH", "GCC", "BTSG"])


if __name__ == "__main__":
    unittest.main()
