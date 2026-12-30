"""Containment tree invariants, path resolution, adjacent objects, single-step moves, and distance."""

from __future__ import annotations

from collections import deque
import re
from typing import Mapping

from harness_agent.world.errors import ContainmentError, InvalidMoveError, ObjectNotFoundError, PathError
from harness_agent.world.object import TOP_LEVEL, WorldObjectRecord, validate_object_name

_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def validate_containment_tree(objects: Mapping[str, WorldObjectRecord]) -> None:
    """Verify that objects form a valid single-parent tree rooted at top level."""
    seen_siblings: set[tuple[str | None, str]] = set()

    for obj_id, record in objects.items():
        if record.object_id != obj_id:
            raise ContainmentError(f"Record key {obj_id!r} mismatches object_id {record.object_id!r}")
        validate_object_name(record.name)
        if record.parent_id is not None and record.parent_id not in objects:
            raise ContainmentError(
                f"Object {obj_id!r} references missing parent {record.parent_id!r}"
            )
        sibling_key = (record.parent_id, record.name)
        if sibling_key in seen_siblings:
            raise ContainmentError(
                f"Duplicate object name {record.name!r} under parent {record.parent_id!r}"
            )
        seen_siblings.add(sibling_key)

        loc = record.content.current_location
        if loc is not None and loc not in objects:
            raise ContainmentError(
                f"Object {obj_id!r} has current_location {loc!r} pointing outside this world"
            )

    # Verify acyclicity for every object.
    for obj_id in objects:
        visited: set[str] = set()
        cursor: str | None = obj_id
        while cursor is not None:
            if cursor in visited:
                raise ContainmentError(f"Containment cycle detected involving {cursor!r}")
            visited.add(cursor)
            parent = objects[cursor].parent_id
            if parent is not None and parent not in objects:
                raise ContainmentError(f"Missing parent {parent!r} for object {cursor!r}")
            cursor = parent


def canonical_path(objects: Mapping[str, WorldObjectRecord], object_id: str | None) -> str:
    """Return the canonical absolute path from top level to object_id."""
    if object_id is None:
        return TOP_LEVEL
    if object_id not in objects:
        raise ObjectNotFoundError(f"Object {object_id!r} does not exist")

    segments: list[str] = []
    visited: set[str] = set()
    cursor: str | None = object_id
    while cursor is not None:
        if cursor in visited:
            raise ContainmentError(f"Containment cycle detected at {cursor!r}")
        visited.add(cursor)
        record = objects.get(cursor)
        if record is None:
            raise ContainmentError(f"Broken containment chain at {cursor!r}")
        segments.append(record.name)
        cursor = record.parent_id
    segments.reverse()
    return "/" + "/".join(segments)


def children_of(
    objects: Mapping[str, WorldObjectRecord],
    location_id: str | None,
) -> list[WorldObjectRecord]:
    """Return objects directly contained by location_id (or top level when None), sorted by name."""
    if location_id is not None and location_id not in objects:
        raise ObjectNotFoundError(f"Location {location_id!r} does not exist")
    return sorted(
        (rec for rec in objects.values() if rec.parent_id == location_id),
        key=lambda rec: rec.name,
    )


def subtree_ids(objects: Mapping[str, WorldObjectRecord], root_id: str) -> set[str]:
    """Return root_id and all of its direct and indirect contained descendants."""
    if root_id not in objects:
        raise ObjectNotFoundError(f"Object {root_id!r} does not exist")
    result: set[str] = set()
    queue: deque[str] = deque([root_id])
    while queue:
        current = queue.popleft()
        if current in result:
            continue
        result.add(current)
        for rec in objects.values():
            if rec.parent_id == current and rec.object_id not in result:
                queue.append(rec.object_id)
    return result


def check_removable(objects: Mapping[str, WorldObjectRecord], root_id: str) -> set[str]:
    """Validate that removing root_id and its subtree leaves no external current_location dangling.

    External link objects targeting removed objects are intentionally untouched (rule 3.3);
    subsequent moves through those links fail with InvalidMoveError.
    """
    to_remove = subtree_ids(objects, root_id)
    for obj_id, rec in objects.items():
        if obj_id in to_remove:
            continue
        if rec.content.current_location in to_remove:
            raise ContainmentError(
                f"Cannot remove {canonical_path(objects, root_id)!r}: object "
                f"{canonical_path(objects, obj_id)!r} is currently located inside its subtree"
            )
    return to_remove


def resolve_path(
    objects: Mapping[str, WorldObjectRecord],
    path: str,
    *,
    from_location: str | None = None,
) -> str | None:
    """Resolve an absolute or relative path strictly within this world's containment tree.

    Links are NOT implicitly traversed during path resolution; links are objects themselves.
    """
    if not isinstance(path, str) or not path:
        raise PathError("Path must be a non-empty string")
    if "\\" in path or "://" in path or _WINDOWS_DRIVE_RE.match(path):
        raise PathError(f"External or non-world path is forbidden: {path!r}")
    for ch in path:
        if ord(ch) < 32 or ord(ch) == 127:
            raise PathError(f"Path contains control character: {path!r}")
    if "//" in path:
        raise PathError(f"Empty path segment in {path!r}")

    if path.startswith("/"):
        current: str | None = None
        remainder = path[1:]
    else:
        if from_location is not None and from_location not in objects:
            raise PathError(f"Starting location {from_location!r} does not exist")
        current = from_location
        remainder = path

    if remainder.endswith("/"):
        remainder = remainder[:-1]
    if not remainder:
        return current

    for segment in remainder.split("/"):
        if not segment:
            raise PathError(f"Empty path segment in {path!r}")
        if segment == ".":
            continue
        if segment == "..":
            if current is None:
                raise PathError(f"Path {path!r} traverses above top level")
            current = objects[current].parent_id
            continue
        match: str | None = None
        for rec in objects.values():
            if rec.parent_id == current and rec.name == segment:
                match = rec.object_id
                break
        if match is None:
            base_label = canonical_path(objects, current)
            raise PathError(f"Path segment {segment!r} not found under {base_label!r} (path={path!r})")
        current = match

    return current


def next_step_location(
    objects: Mapping[str, WorldObjectRecord],
    current_location: str | None,
    target: str,
) -> str | None:
    """Compute the destination of a single legal move step from current_location.

    Rule 4.6:
    - Move to the container of current_location ("..", or explicit parent identifier/top-level when parent is None).
    - Move to a direct child (adjacent object) by name or object_id; if that adjacent object is a link,
      move directly to its link_target in one step.
    """
    if current_location is not None and current_location not in objects:
        raise InvalidMoveError(f"Current location {current_location!r} does not exist")
    if not isinstance(target, str) or not target:
        raise InvalidMoveError("Move target must be a non-empty string")

    if target == "..":
        if current_location is None:
            raise InvalidMoveError("Cannot move up from top level")
        return objects[current_location].parent_id

    if current_location is not None:
        parent_id = objects[current_location].parent_id
        if parent_id is None and target == TOP_LEVEL:
            return None
        if parent_id is not None and target == parent_id:
            return parent_id

    if "/" in target or "\\" in target:
        raise InvalidMoveError(
            f"Multi-segment or path-based jump {target!r} is forbidden; move one step at a time"
        )

    for child in children_of(objects, current_location):
        if child.name == target or child.object_id == target:
            if child.content.link_target is not None:
                dest = child.content.link_target
                if dest not in objects:
                    raise InvalidMoveError(
                        f"Link {child.name!r} points to missing object {dest!r}"
                    )
                return dest
            return child.object_id

    raise InvalidMoveError(
        f"Target {target!r} is not an adjacent object or parent of {canonical_path(objects, current_location)!r}"
    )


def step_neighbors(
    objects: Mapping[str, WorldObjectRecord],
    location_id: str | None,
) -> list[str | None]:
    """Return all locations reachable in exactly one legal move step from location_id."""
    if location_id is not None and location_id not in objects:
        raise ObjectNotFoundError(f"Location {location_id!r} does not exist")

    neighbors: list[str | None] = []
    if location_id is not None:
        neighbors.append(objects[location_id].parent_id)

    for child in children_of(objects, location_id):
        if child.content.link_target is not None:
            if child.content.link_target in objects:
                neighbors.append(child.content.link_target)
        else:
            neighbors.append(child.object_id)
    return neighbors


def distance(
    objects: Mapping[str, WorldObjectRecord],
    from_loc: str | None,
    to_loc: str | None,
) -> int:
    """Return the minimum number of single-step moves from from_loc to to_loc (rule 4.7)."""
    if from_loc is not None and from_loc not in objects:
        raise ObjectNotFoundError(f"Source location {from_loc!r} does not exist")
    if to_loc is not None and to_loc not in objects:
        raise ObjectNotFoundError(f"Target location {to_loc!r} does not exist")
    if from_loc == to_loc:
        return 0

    visited: set[str | None] = {from_loc}
    queue: deque[tuple[str | None, int]] = deque([(from_loc, 0)])
    while queue:
        current, steps = queue.popleft()
        for nxt in step_neighbors(objects, current):
            if nxt == to_loc:
                return steps + 1
            if nxt not in visited:
                visited.add(nxt)
                queue.append((nxt, steps + 1))

    raise PathError(
        f"Location {canonical_path(objects, to_loc)!r} is unreachable from "
        f"{canonical_path(objects, from_loc)!r}"
    )
