"""Scope hierarchy SSOT for multi-chat / multi-workspace identities.

One identity owns a single scope tree:

    private domain:
        ("identity",)                                    # main chat (root, autonomous)
        ("identity", "place:<place_id>")                 # canonical resident place chat (autonomous)
        ("identity", "place:<place_id>", "thread:<id>")  # user-started thread under a place (reactive-only)
        ("identity", "thread:<id>")                      # standalone user-started thread (reactive-only)

    external domain (strict L4 isolation; disjoint from private):
        ("external", "place:<place_id>", "thing:<t>")    # shared multi-participant channel/group

Two unified axioms (zero `if chat == "main"` special cases):
1. One-way downward read visibility:
   `viewer` may read `target` iff both share the same domain AND `viewer.path` is a prefix of `target.path`.
2. Local write ownership:
   Each scope writes only inside its own workspace (`actor_folder`). Writing into another
   registered FolderPlace outside `actor.place` is refused at L4 — delegate to the owning
   `place:<id>` scope via shared memory, intentions, or calendar instead.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .chats import MAIN

# Shell command prefixes that are strictly read-only inspection (allowed downward via Axiom 1).
_READONLY_CMD_HEADS = frozenset({
    "ls", "dir", "cat", "type", "head", "tail", "less", "more", "wc", "stat", "file",
    "pwd", "rg", "grep", "egrep", "fgrep", "find", "fd", "tree", "which", "where", "readlink",
    "realpath", "du", "df", "Get-ChildItem", "Get-Content", "Select-String", "get-childitem",
    "get-content", "select-string",
})
_READONLY_GIT_SUBS = frozenset({
    "status", "log", "diff", "show", "branch", "rev-parse", "ls-files", "ls-tree",
    "describe", "tag", "shortlog", "blame", "grep", "remote", "config",
})
_WRITE_SHELL_TOKENS = (">", ">>", "tee ", "sed -i", "rm ", "rmdir ", "del ", "mv ", "cp ", "mkdir ", "touch ", "chmod ", "chown ")


@dataclass(frozen=True)
class Scope:
    chat_id: str
    domain: str               # "private" | "external"
    path: tuple[str, ...]
    kind: str                 # "main" | "place" | "new" | "earlier"
    place: str | None
    autonomous: bool          # False for user-created `new` / `earlier` threads
    shared: bool = False

    @property
    def label(self) -> str:
        return "/".join(self.path)


def scope_of(chat_id: str, meta: dict | None) -> Scope:
    """Derive the canonical Scope for `chat_id` from its persisted chat metadata."""
    info = meta if isinstance(meta, dict) else {}
    kind = str(info.get("kind") or ("main" if chat_id == MAIN else "new"))
    place = str(info.get("place") or "").strip() or None
    thing = str(info.get("thing") or "").strip() or None
    is_shared = bool(thing and not thing.startswith("private:"))
    if is_shared:
        return Scope(
            chat_id=chat_id,
            domain="external",
            path=("external", f"place:{place or 'unknown'}", f"thing:{thing}"),
            kind=kind,
            place=place,
            autonomous=(kind == "place"),
            shared=True,
        )
    if chat_id == MAIN or kind == "main":
        return Scope(
            chat_id=chat_id,
            domain="private",
            path=("identity",),
            kind="main",
            place=place,
            autonomous=True,
            shared=False,
        )
    if kind == "place" and place:
        return Scope(
            chat_id=chat_id,
            domain="private",
            path=("identity", f"place:{place}"),
            kind="place",
            place=place,
            autonomous=True,
            shared=False,
        )
    # User-started `new` (or read-only `earlier`) thread: strictly reactive-only.
    path = ("identity", f"place:{place}", f"thread:{chat_id}") if place else ("identity", f"thread:{chat_id}")
    return Scope(
        chat_id=chat_id,
        domain="private",
        path=path,
        kind=kind,
        place=place,
        autonomous=False,
        shared=False,
    )


def place_scope(place_id: str) -> Scope:
    """Canonical scope node for a registered private place."""
    return Scope(
        chat_id=f"place-{place_id}",
        domain="private",
        path=("identity", f"place:{place_id}"),
        kind="place",
        place=place_id,
        autonomous=True,
        shared=False,
    )


def can_read_scope(viewer: Scope, target: Scope) -> bool:
    """Axiom 1: strict one-way downward read visibility along the scope tree."""
    if viewer.domain != target.domain:
        return False
    if len(viewer.path) > len(target.path):
        return False
    return target.path[:len(viewer.path)] == viewer.path


def can_read_place(viewer: Scope, place_id: str) -> bool:
    """Whether `viewer` has downward read visibility into registered place `place_id`."""
    return can_read_scope(viewer, place_scope(place_id))


def parent_scope_chat(scope: Scope, find_place_chat: Callable[[str], str | None]) -> str | None:
    """Resolve the immediate parent chat ID in the private scope tree, or None for root/external."""
    if scope.domain != "private" or len(scope.path) <= 1:
        return None
    parent_path = scope.path[:-1]
    if parent_path == ("identity",):
        return MAIN
    if len(parent_path) == 2 and parent_path[1].startswith("place:"):
        pid = parent_path[1].split(":", 1)[1]
        return find_place_chat(pid) or MAIN
    return MAIN


def _norm_dir(path: str | Path) -> str:
    return os.path.normcase(os.path.realpath(os.path.expanduser(str(path)))).rstrip(os.sep)


def _is_within(resolved: str, root: str) -> bool:
    return bool(root) and (resolved == root or resolved.startswith(root + os.sep))


def can_write_folder(
    actor: Scope,
    target_path: str | Path,
    *,
    actor_folder: str | Path | None,
    registered_places: dict[str, str | Path],
) -> tuple[bool, str | None]:
    """Axiom 2: write ownership is local to `actor`'s own workspace.

    Returns `(True, None)` when allowed, or `(False, owner_place_id)` when `target_path`
    falls inside a registered FolderPlace owned by a different scope.
    """
    if not target_path:
        return True, None
    raw = os.path.expanduser(str(target_path))
    if not os.path.isabs(raw):
        if not actor_folder:
            return True, None
        raw = os.path.join(str(actor_folder), raw)
    resolved = _norm_dir(raw)
    if actor_folder and _is_within(resolved, _norm_dir(actor_folder)):
        return True, None
    # Match longest registered place root first (handles nested folders cleanly).
    ranked = sorted(
        ((pid, _norm_dir(folder)) for pid, folder in registered_places.items() if folder),
        key=lambda item: len(item[1]),
        reverse=True,
    )
    for pid, norm_root in ranked:
        if _is_within(resolved, norm_root):
            if actor.place == pid:
                return True, None
            return False, pid
    return True, None


def is_readonly_shell_command(command: str) -> bool:
    """Conservative check: True only when every simple segment in `command` is clearly read-only."""
    text = str(command or "").strip()
    if not text:
        return False
    low = text.lower()
    if any(tok in low for tok in _WRITE_SHELL_TOKENS):
        return False
    segments = [seg.strip() for seg in re.split(r"\s*(?:&&|\|\||;|\|)\s*", text) if seg.strip()]
    if not segments:
        return False
    for seg in segments:
        parts = seg.split()
        if not parts:
            continue
        head = parts[0].strip("\"'")
        head_low = head.lower()
        if head_low in ("cd", "set-location", "pushd", "popd"):
            continue
        if head in _READONLY_CMD_HEADS or head_low in _READONLY_CMD_HEADS:
            continue
        if head_low == "git":
            sub = ""
            idx = 1
            while idx < len(parts):
                tok = parts[idx]
                if tok in ("-C", "-c", "--git-dir", "--work-tree", "--namespace"):
                    idx += 2
                    continue
                if tok.startswith("-"):
                    idx += 1
                    continue
                sub = tok.lower()
                break
            if sub in _READONLY_GIT_SUBS:
                continue
            return False
        return False
    return True


def find_command_foreign_place(
    actor: Scope,
    command: str,
    *,
    actor_folder: str | Path | None,
    registered_places: dict[str, str | Path],
) -> str | None:
    """Detect whether a mutating shell command targets another registered FolderPlace's path.

    Returns the owning `place_id` if a foreign place directory is referenced by a non-read-only
    command, else None.
    """
    text = str(command or "").strip()
    if not text or is_readonly_shell_command(text):
        return None
    norm_cmd = text.replace("\\", "/").lower()
    actor_norm = _norm_dir(actor_folder).replace("\\", "/").lower() if actor_folder else ""
    ranked = sorted(
        ((pid, _norm_dir(folder)) for pid, folder in registered_places.items() if folder),
        key=lambda item: len(item[1]),
        reverse=True,
    )
    for pid, norm_root in ranked:
        if actor.place == pid:
            continue
        needle = norm_root.replace("\\", "/").lower()
        if not needle or (actor_norm and needle == actor_norm):
            continue
        if needle in norm_cmd:
            return pid
    return None
