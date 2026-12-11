"""Daily digest skill mixin demonstrating the public package contract."""

from __future__ import annotations

from pathlib import Path

from .program import build_digest


class DigestSkill:
    """Summarizes local Markdown/JSON logs and RSS/Atom feeds into a Markdown digest."""

    def summarize_digest(
        self,
        paths: str | Path | list[str | Path] | tuple[str | Path, ...],
        *,
        title: str = "Daily Digest",
        date_label: str | None = None,
        max_items: int = 30,
    ) -> str:
        """Build a deterministic Markdown digest from one or more local paths."""
        return build_digest(paths, title=title, date_label=date_label, max_items=max_items)
