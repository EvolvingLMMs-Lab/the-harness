"""Minimal skill mixin demonstrating the public package contract."""

from __future__ import annotations


class HelloSkill:
    """Adds a deterministic `greet(name)` helper to any embodiment."""

    def greet(self, name: str = "world") -> str:
        clean = (name or "").strip() or "world"
        return f"Hello, {clean}!"
