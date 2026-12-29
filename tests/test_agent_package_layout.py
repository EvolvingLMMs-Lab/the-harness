"""Contract tests locking the modular subpackage layout of `packages/agent/harness_agent/`.

Verifies:
1. Root `packages/agent/harness_agent/` contains ONLY the thin package entrypoints
   (`__init__.py`, `cli.py`, `frontends.py`, `host.py`, `sdk.py`) and the cohesive
   subpackages of `EXPECTED_SUBPACKAGES`.
2. Zero non-canonical flat `harness_agent.<moved>` imports remain inside
   `packages/agent/` or `packages/app/`.
3. All `packages/agent/package.toml` command/host entrypoints and `harness_agent.sdk` load cleanly.
4. `harness.packages.archive.files(Path("packages/agent"))` recursively includes every
   subpackage Python file.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path
import sys
import tomllib
from types import ModuleType
import unittest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "app"),
    str(_ROOT / "packages" / "documents"),
    str(_ROOT / "packages" / "external-agents"),
    str(_ROOT / "packages" / "workspace"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

_AGENT_PKG_DIR = _ROOT / "packages" / "agent"
_AGENT_CODE_DIR = _AGENT_PKG_DIR / "harness_agent"
_APP_CODE_DIR = _ROOT / "packages" / "app" / "harness_app"

EXPECTED_ROOT_FILES = frozenset({"__init__.py", "cli.py", "frontends.py", "host.py", "sdk.py"})

LIFE_MIXIN_MODULES: dict[str, str] = {
    "life_world": "_LifeWorldMixin",
}
EXPECTED_SUBPACKAGES: dict[str, frozenset[str]] = {
    "runtime": frozenset(
        {"life", "recover", "earlier_files", "world_ask", "own_tools", "world_exchange", "world_outside", "life_calendar", "life_feeds", "world_moments", "life_showcase", "life_tasks", "life_terminal", "world_showcase", "world_tasks", "world_chat", "life_chat", "life_consent", "life_group_chat", "contents", "life_connected", "connected_kinds", "life_component", "unopened_world", "who", "life_steps"}
        | set(LIFE_MIXIN_MODULES)
    ),
    "memory": frozenset({"activity", "earlier_world", "state"}),
    "places": frozenset({
        "places", "chats", "commons", "channels", "feeds", "showcase",
        "moments", "servers",
    }),
    "safety": frozenset({"keys"}),
    "world": frozenset({"blocks", "objects", "backends", "parameters", "programs", "events", "sandbox", "model", "signals", "distances", "arrivals", "kept", "layout", "upgrade"}),
    "app": frozenset({"attachments", "consent", "storage", "component", "exchange", "participants", "initial_state", "chat", "browser", "terminal", "group_chat", "moments", "calendar", "showcase", "connected", "admission", "installing", "conversations", "given", "upgrade"}),
    "agent": frozenset({"initial", "situation", "thresholds", "nodes", "behavior_tree", "blackboard", "memory", "context", "adjacent", "callers", "tick", "wake", "executions", "fitting", "growth", "records", "accessories", "permission", "upgrade"}),
    "identity": frozenset({"presets", "cards", "take", "look", "creation", "pinyin"}),
}

SUBPKG_ONLY_MODULES: frozenset[str] = frozenset({
    "moments", "blocks", "contents", "look", "creation", "pinyin",
    "objects", "backends", "parameters", "programs", "events", "sandbox", "model", "signals", "distances", "arrivals", "kept", "layout", "upgrade",
    "storage", "component", "exchange", "participants", "initial_state", "chat", "browser", "terminal", "group_chat",
    "earlier_world", "earlier_files", "world_ask", "own_tools", "world_exchange", "world_outside", "life_calendar", "life_feeds", "world_moments", "life_showcase", "life_tasks", "life_terminal", "world_showcase", "world_tasks", "world_chat", "life_chat", "life_group_chat", "connected_kinds", "life_component", "unopened_world", "who", "activity", "life_steps",
}) | set(LIFE_MIXIN_MODULES)

MOVED_TO_SUBPKG: dict[str, str] = {
    mod: subpkg
    for subpkg, mods in EXPECTED_SUBPACKAGES.items()
    for mod in mods
    if mod not in SUBPKG_ONLY_MODULES and subpkg not in ("app", "agent")  # which are new; `app` has names that `places` has too
}


class TestAgentPackageLayout(unittest.TestCase):
    def test_root_contains_only_thin_entrypoints_and_the_subpackages(self) -> None:
        root_py = {p.name for p in _AGENT_CODE_DIR.iterdir() if p.is_file() and p.suffix == ".py"}
        root_dirs = {
            p.name
            for p in _AGENT_CODE_DIR.iterdir()
            if p.is_dir() and not p.name.startswith("__") and not p.name.startswith(".")
        }
        self.assertEqual(
            root_py,
            EXPECTED_ROOT_FILES,
            f"Root harness_agent/ must stay thin; unexpected or missing files: {root_py ^ EXPECTED_ROOT_FILES}",
        )
        self.assertEqual(
            root_dirs,
            frozenset(EXPECTED_SUBPACKAGES),
            f"Root harness_agent/ must expose exactly these subpackages; diff: {root_dirs ^ set(EXPECTED_SUBPACKAGES)}",
        )
        for subpkg, expected_mods in EXPECTED_SUBPACKAGES.items():
            sub_dir = _AGENT_CODE_DIR / subpkg
            self.assertTrue((sub_dir / "__init__.py").is_file(), f"Missing {subpkg}/__init__.py")
            actual_mods = {
                p.stem for p in sub_dir.iterdir() if p.is_file() and p.suffix == ".py" and p.name != "__init__.py"
            }
            self.assertEqual(
                actual_mods,
                expected_mods,
                f"Subpackage {subpkg}/ module mismatch: {actual_mods ^ expected_mods}",
            )

    def test_no_non_canonical_flat_imports_in_agent_or_app(self) -> None:
        violations: list[str] = []
        places_submods = EXPECTED_SUBPACKAGES["places"]

        for base_dir in (_AGENT_CODE_DIR, _APP_CODE_DIR):
            for path in sorted(base_dir.rglob("*.py")):
                rel = path.relative_to(_ROOT).as_posix()
                if rel in {
                    "packages/agent/harness_agent/__init__.py",
                    "packages/agent/harness_agent/places/__init__.py",
                }:
                    continue
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
                for node in ast.walk(tree):
                    if isinstance(node, ast.ImportFrom):
                        if node.level > 0 and base_dir == _AGENT_CODE_DIR:
                            violations.append(f"{rel}:{node.lineno}: relative import not allowed (use canonical harness_agent.<subpkg>.<mod>)")
                            continue
                        if node.level == 0 and node.module == "harness_agent":
                            for alias in node.names:
                                if alias.name in MOVED_TO_SUBPKG:
                                    violations.append(
                                        f"{rel}:{node.lineno}: non-canonical `from harness_agent import {alias.name}`"
                                    )
                        elif node.level == 0 and node.module and node.module.startswith("harness_agent."):
                            parts = node.module.split(".")
                            first = parts[1]
                            if first in MOVED_TO_SUBPKG:
                                if first == "places":
                                    if len(parts) >= 3 and parts[2] in places_submods:
                                        continue
                                    if len(parts) == 2 and all(alias.name in places_submods for alias in node.names):
                                        continue
                                violations.append(
                                    f"{rel}:{node.lineno}: non-canonical `from {node.module} import ...`"
                                )
                    elif isinstance(node, ast.Import):
                        for alias in node.names:
                            if alias.name.startswith("harness_agent."):
                                parts = alias.name.split(".")
                                first = parts[1]
                                if first in MOVED_TO_SUBPKG:
                                    if first == "places" and len(parts) >= 3 and parts[2] in places_submods:
                                        continue
                                    violations.append(f"{rel}:{node.lineno}: non-canonical `import {alias.name}`")

        self.assertEqual(violations, [], "Non-canonical flat harness_agent imports found:\n" + "\n".join(violations))

    def test_package_toml_entrypoints_and_sdk_load_cleanly(self) -> None:
        manifest = tomllib.loads((_AGENT_PKG_DIR / "package.toml").read_text(encoding="utf-8"))
        provides = manifest.get("provides") or {}
        commands = provides.get("commands") or {}
        self.assertTrue(commands, "package.toml must declare command entrypoints")

        for cmd_name, spec in commands.items():
            mod_name, _, attr_name = spec.partition(":")
            mod = importlib.import_module(mod_name)
            self.assertTrue(
                hasattr(mod, attr_name) and callable(getattr(mod, attr_name)),
                f"Command entrypoint {cmd_name} -> {spec} is not callable",
            )

        host_mod_name = provides.get("host")
        self.assertEqual(host_mod_name, "harness_agent.host")
        host_mod = importlib.import_module(host_mod_name)
        self.assertIsInstance(host_mod, ModuleType)

        sdk_mod = importlib.import_module("harness_agent.sdk")
        self.assertIsInstance(sdk_mod, ModuleType)

    def test_package_archive_files_includes_all_subpackage_modules(self) -> None:
        from harness.packages import archive

        archived = {p.relative_to(_AGENT_PKG_DIR).as_posix() for p in archive.files(_AGENT_PKG_DIR)}
        for root_file in EXPECTED_ROOT_FILES:
            self.assertIn(f"harness_agent/{root_file}", archived)
        for subpkg, mods in EXPECTED_SUBPACKAGES.items():
            self.assertIn(f"harness_agent/{subpkg}/__init__.py", archived)
            for mod in mods:
                self.assertIn(f"harness_agent/{subpkg}/{mod}.py", archived)
        self.assertIn("harness_agent/identity/pinyin.LICENSE", archived)  # what the table is given under goes where it goes

    def test_life_runtime_decomposition_and_mro_hygiene(self) -> None:
        from harness_agent.runtime import life as life_mod

        life_py = _AGENT_CODE_DIR / "runtime" / "life.py"
        line_count = len(life_py.read_text(encoding="utf-8").splitlines())
        self.assertLess(
            line_count,
            1000,
            f"runtime/life.py grew back to {line_count} lines; keep domain logic in runtime/life_*.py mixins",
        )

        mixin_classes = []
        for mod_stem, cls_name in LIFE_MIXIN_MODULES.items():
            mod_path = _AGENT_CODE_DIR / "runtime" / f"{mod_stem}.py"
            self.assertTrue(mod_path.is_file(), f"Missing runtime mixin module: {mod_path}")
            mod = importlib.import_module(f"harness_agent.runtime.{mod_stem}")
            mixin_cls = getattr(mod, cls_name, None)
            self.assertIsNotNone(mixin_cls, f"Missing {cls_name} in harness_agent.runtime.{mod_stem}")
            self.assertIn(
                mixin_cls,
                life_mod.Life.__mro__,
                f"Life does not inherit {cls_name} from runtime/{mod_stem}.py",
            )
            mixin_classes.append(mixin_cls)

        # Ensure zero duplicate or accidentally shadowed methods/attributes across Life and its mixins.
        owners: dict[str, str] = {}
        conflicts: list[str] = []
        for cls in [life_mod.Life, *mixin_classes]:
            for attr_name in cls.__dict__:
                if attr_name.startswith("__") and attr_name.endswith("__") and attr_name != "__init__":
                    continue
                if attr_name in owners:
                    conflicts.append(f"{attr_name}: defined in both {owners[attr_name]} and {cls.__name__}")
                else:
                    owners[attr_name] = cls.__name__
        self.assertEqual(conflicts, [], "Life mixin MRO shadowing/duplicate definitions:\n" + "\n".join(conflicts))

    def test_nothing_imports_what_is_gone(self) -> None:
        """Every import of the package, also one inside a function, names a module and a name that are there."""
        missing = []
        for path in (*_AGENT_CODE_DIR.rglob("*.py"), *_APP_CODE_DIR.rglob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                named = [(node.module, alias.name) for alias in node.names] if isinstance(node, ast.ImportFrom) and not node.level else \
                    [(alias.name, None) for alias in node.names] if isinstance(node, ast.Import) else []
                for module, name in named:
                    if not (module or "").startswith("harness"):
                        continue
                    try:
                        if name is not None and not hasattr(importlib.import_module(module), name):
                            importlib.import_module(f"{module}.{name}")
                        elif name is None:
                            importlib.import_module(module)
                    except ImportError as error:
                        missing.append(f"{path.relative_to(_ROOT).as_posix()}:{node.lineno}: {error}")
        self.assertEqual(missing, [])

    def test_the_model_executes_only_in_a_wake(self) -> None:
        """What has a model execute is asked for in `runtime/world_ask.py` and done by `world/model.py`. The one is used only by the function that
        a life gives to `agent/executions.py`, whose `_ask_and_call` calls it (the tests of the lives look at the stack of each execution)."""
        asking, using = set(), set()
        for path in _AGENT_CODE_DIR.rglob("*.py"):
            name, tree = path.relative_to(_AGENT_CODE_DIR).as_posix(), ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "complete" \
                        or isinstance(node, ast.Constant) and node.value in ("complete_with_tool", "conversation_runner"):
                    asking.add(name)
                if isinstance(node, ast.Name) and node.id == "ask_of" and isinstance(node.ctx, ast.Load):
                    using.add(name)
        self.assertEqual((asking, using), ({"runtime/world_ask.py", "world/model.py"}, {"runtime/life_world.py"}))


if __name__ == "__main__":
    unittest.main()
