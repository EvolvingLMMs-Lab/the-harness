"""Contract tests locking the modular subpackage layout of `packages/agent/harness_agent/`.

Verifies:
1. Root `packages/agent/harness_agent/` contains ONLY the thin package entrypoints
   (`__init__.py`, `cli.py`, `frontends.py`, `host.py`, `sdk.py`) and the cohesive
   subpackages of `EXPECTED_SUBPACKAGES`.
2. Zero non-canonical flat `harness_agent.<moved>` imports remain inside
   `packages/agent/` or `packages/app/`.
3. Every legacy flat alias (`import harness_agent.<old>` and `from harness_agent import <old>`)
   resolves to the exact same `ModuleType` object (`is`) as its canonical
   `harness_agent.<subpkg>.<old>` module in `sys.modules`, preventing double-module state splits.
   For `harness_agent.places` (subpackage + module name), attribute delegation resolves to the
   exact canonical objects on `harness_agent.places.places`.
4. All `packages/agent/package.toml` command/host entrypoints and `harness_agent.sdk` load cleanly.
5. `harness.packages.archive.files(Path("packages/agent"))` recursively includes every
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
# Of the way an agent worked before its world had it: nothing calls them.
EARLIER_LIFE_MODULES = frozenset({"life_context", "life_skills", "life_commons", "life_chats", "life_tree"})

EXPECTED_SUBPACKAGES: dict[str, frozenset[str]] = {
    "tree": frozenset({"reactions", "tree_git", "dynamics", "evolution", "policy_compiler", "cdl_codec", "migration", "share"}),
    "runtime": frozenset(
        {"life", "session", "worker", "maintenance", "recover", "scope", "world_ask", "world_exchange", "world_outside", "life_calendar", "life_feeds", "world_moments", "life_showcase", "life_tasks", "world_showcase", "life_chat", "life_group_chat", "group_platforms"}
        | set(LIFE_MIXIN_MODULES) | EARLIER_LIFE_MODULES
    ),
    "memory": frozenset({"activity", "state", "experience", "learning", "sources", "task_board"}),
    "places": frozenset({
        "places", "chats", "commons", "channels", "feeds", "showcase",
        "moments",
    }),
    "safety": frozenset({"approvals", "keys", "contribute", "novelty"}),
    "world": frozenset({"objects", "backends", "programs", "events", "sandbox", "model", "signals", "distances", "arrivals"}),
    "app": frozenset({"storage", "component", "exchange", "initial_state", "chat", "browser", "terminal", "group_chat", "moments", "calendar", "showcase"}),
    "agent": frozenset({"initial", "situation", "thresholds", "nodes", "behavior_tree", "blackboard", "memory", "context", "callers", "tick", "wake", "executions", "growth", "records"}),
    "identity": frozenset({"presets", "cards", "take", "commands", "titles", "optimize"}),
}

SUBPKG_ONLY_MODULES: frozenset[str] = frozenset({
    "dynamics", "evolution", "novelty", "optimize", "share",
    "moments",
    "objects", "backends", "programs", "events", "sandbox", "model", "signals", "distances", "arrivals",
    "storage", "component", "exchange", "initial_state", "chat", "browser", "terminal", "group_chat",
    "world_ask", "world_exchange", "world_outside", "life_calendar", "life_feeds", "world_moments", "life_showcase", "life_tasks", "world_showcase", "life_chat", "life_group_chat", "group_platforms", "activity",
}) | set(LIFE_MIXIN_MODULES) | EARLIER_LIFE_MODULES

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

    def test_legacy_aliases_resolve_to_identical_canonical_module_objects(self) -> None:
        import harness_agent

        for mod_name, subpkg in sorted(MOVED_TO_SUBPKG.items()):
            canonical_name = f"harness_agent.{subpkg}.{mod_name}"
            canonical_mod = importlib.import_module(canonical_name)
            self.assertIsInstance(canonical_mod, ModuleType)

            if mod_name == "places":
                # `harness_agent.places` is a real subpackage; verify legacy attribute access
                # delegates to the exact canonical `harness_agent.places.places` objects.
                places_pkg = importlib.import_module("harness_agent.places")
                self.assertIsInstance(places_pkg, ModuleType)
                self.assertIs(places_pkg.FolderPlace, canonical_mod.FolderPlace)
                self.assertIs(places_pkg.SpacePlace, canonical_mod.SpacePlace)
                self.assertIs(places_pkg.Place, canonical_mod.Place)
                self.assertIs(places_pkg.load, canonical_mod.load)
                self.assertIs(places_pkg.add, canonical_mod.add)
                self.assertIs(places_pkg.places, canonical_mod)
                continue

            legacy_name = f"harness_agent.{mod_name}"
            # 1. `import harness_agent.<old>` via importlib.import_module
            imported_legacy = importlib.import_module(legacy_name)
            self.assertIs(
                imported_legacy,
                canonical_mod,
                f"import_module({legacy_name!r}) did not return canonical {canonical_name!r}",
            )
            self.assertIs(
                sys.modules[legacy_name],
                sys.modules[canonical_name],
                f"sys.modules[{legacy_name!r}] is not identical to sys.modules[{canonical_name!r}]",
            )
            # 2. `from harness_agent import <old>` via package attribute / __getattr__
            attr_legacy = getattr(harness_agent, mod_name)
            self.assertIs(
                attr_legacy,
                canonical_mod,
                f"getattr(harness_agent, {mod_name!r}) did not return canonical {canonical_name!r}",
            )

    def test_legacy_first_import_order_resolves_to_same_canonical_object(self) -> None:
        import subprocess

        code = (
            "import sys\n"
            "import harness_agent.life as legacy_life\n"
            "from harness_agent import reactions as legacy_reactions\n"
            "from harness_agent.places import FolderPlace as legacy_fp\n"
            "import harness_agent.runtime.life as canon_life\n"
            "import harness_agent.tree.reactions as canon_reactions\n"
            "import harness_agent.places.places as canon_places\n"
            "assert legacy_life is canon_life\n"
            "assert sys.modules['harness_agent.life'] is sys.modules['harness_agent.runtime.life']\n"
            "assert legacy_reactions is canon_reactions\n"
            "assert sys.modules['harness_agent.reactions'] is sys.modules['harness_agent.tree.reactions']\n"
            "assert legacy_fp is canon_places.FolderPlace\n"
            "assert canon_life.__name__ == 'harness_agent.runtime.life'\n"
            "assert canon_reactions.__name__ == 'harness_agent.tree.reactions'\n"
        )
        env = dict(__import__("os").environ)
        env["PYTHONPATH"] = __import__("os").pathsep.join([
            str(_ROOT / "src"),
            str(_ROOT / "packages" / "agent"),
            str(_ROOT / "packages" / "external-agents"),
            str(_ROOT / "packages" / "workspace"),
        ])
        proc = subprocess.run(
            [sys.executable, "-c", code],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"Legacy-first import check failed:\n{proc.stdout}\n{proc.stderr}")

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

    def test_the_life_imports_nothing_of_the_way_an_agent_worked_before(self) -> None:
        import subprocess

        code = ("import sys\nimport harness_agent.host, harness_agent.cli, harness_agent.runtime.life\n"
                "print(sorted(name for name in sys.modules if name.startswith('harness_agent.runtime.') or name.startswith('harness_agent.tree.')))")
        env = dict(__import__("os").environ)
        env["PYTHONPATH"] = __import__("os").pathsep.join(str(_ROOT / sub) for sub in ("src", "packages/agent", "packages/external-agents", "packages/workspace"))
        proc = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True)
        loaded = {name.rpartition(".")[2] for name in ast.literal_eval(proc.stdout)}
        self.assertEqual(loaded & (EARLIER_LIFE_MODULES | EXPECTED_SUBPACKAGES["tree"] | {"session", "maintenance", "worker"}), set())


if __name__ == "__main__":
    unittest.main()
