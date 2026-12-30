"""Connected places, chats, local Commons, external channels, feeds, calendar, and showcase."""

from __future__ import annotations

import importlib

_SUBMODULES = frozenset({
    "places",
    "chats",
    "commons",
    "channels",
    "feeds",
    "calendar",
    "showcase",
    "world_engine",
    "world_kernel",
    "open_objects",
    "seed_objects",
})

# Unified v2 world symbols, imported lazily from their defining modules.
_V2_EXPORTS = {
    "WorldKernel": "world_kernel",
    "Entity": "world_kernel",
    "OpenObjectRegistry": "open_objects",
    "OpenObjectSpec": "open_objects",
    "ActionSpec": "open_objects",
}


def __getattr__(name: str):
    if name in _SUBMODULES:
        return importlib.import_module(f"{__name__}.{name}")
    if name in _V2_EXPORTS:
        return getattr(importlib.import_module(f"{__name__}.{_V2_EXPORTS[name]}"), name)
    # Preserve legacy `from harness_agent.places import ...` / `harness_agent.places.<attr>`
    # by delegating to the canonical `harness_agent.places.places` module object.
    module = importlib.import_module(f"{__name__}.places")
    return getattr(module, name)
