"""Persistent agents; the core task engine does not import this package."""

from __future__ import annotations

import importlib
import importlib.abc
import importlib.machinery
import sys
from types import ModuleType

_LEGACY_MODULE_MAP: dict[str, str] = {
    # tree
    "reactions": "harness_agent.tree.reactions",
    "tree_git": "harness_agent.tree.tree_git",
    "policy_compiler": "harness_agent.tree.policy_compiler",
    "cdl_codec": "harness_agent.tree.cdl_codec",
    "migration": "harness_agent.tree.migration",
    # runtime
    "life": "harness_agent.runtime.life",
    "session": "harness_agent.runtime.session",
    "worker": "harness_agent.runtime.worker",
    "maintenance": "harness_agent.runtime.maintenance",
    "recover": "harness_agent.runtime.recover",
    "scope": "harness_agent.runtime.scope",
    # memory
    "state": "harness_agent.memory.state",
    "experience": "harness_agent.memory.experience",
    "learning": "harness_agent.memory.learning",
    "sources": "harness_agent.memory.sources",
    "task_board": "harness_agent.memory.task_board",
    # places (`places` itself is a subpackage whose __init__ delegates to places.places)
    "chats": "harness_agent.places.chats",
    "commons": "harness_agent.places.commons",
    "channels": "harness_agent.places.channels",
    "feeds": "harness_agent.places.feeds",
    "calendar": "harness_agent.places.calendar",
    "showcase": "harness_agent.places.showcase",
    # safety
    "approvals": "harness_agent.safety.approvals",
    "keys": "harness_agent.safety.keys",
    "contribute": "harness_agent.safety.contribute",
    # identity
    "presets": "harness_agent.identity.presets",
    "cards": "harness_agent.identity.cards",
    "take": "harness_agent.identity.take",
    "commands": "harness_agent.identity.commands",
    "titles": "harness_agent.identity.titles",
}


class _LegacyModuleAliasLoader(importlib.abc.Loader):
    """Return the canonical subpackage module object for a legacy flat alias."""

    def __init__(self, target: str) -> None:
        self._target = target

    def create_module(self, spec: importlib.machinery.ModuleSpec) -> ModuleType:
        return importlib.import_module(self._target)

    def exec_module(self, module: ModuleType) -> None:
        # Target module was already executed by importlib.import_module().
        return None


class _LegacyModuleAliasFinder(importlib.abc.MetaPathFinder):
    """Map legacy `harness_agent.<mod>` imports onto canonical subpackage modules."""

    _HARNESS_AGENT_ALIAS_FINDER = True

    def find_spec(self, fullname: str, path=None, target=None):
        prefix = f"{__name__}."
        if not fullname.startswith(prefix):
            return None
        short = fullname[len(prefix):]
        if "." in short:
            return None
        canonical = _LEGACY_MODULE_MAP.get(short)
        if canonical is None:
            return None
        return importlib.machinery.ModuleSpec(fullname, _LegacyModuleAliasLoader(canonical))


def _install_legacy_alias_finder() -> None:
    if not any(getattr(finder, "_HARNESS_AGENT_ALIAS_FINDER", False) for finder in sys.meta_path):
        sys.meta_path.append(_LegacyModuleAliasFinder())


_install_legacy_alias_finder()


def __getattr__(name: str) -> ModuleType:
    canonical = _LEGACY_MODULE_MAP.get(name)
    if canonical is not None:
        module = importlib.import_module(canonical)
        sys.modules[f"{__name__}.{name}"] = module
        globals()[name] = module
        return module
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
