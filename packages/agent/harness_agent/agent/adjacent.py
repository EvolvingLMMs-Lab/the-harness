"""Which programs the objects at a location have, as whoever is to call them is told: a line on each program and on each argument."""

from __future__ import annotations

from typing import Any

from harness_agent.app.component import takes
from harness_agent.world.parameters import A_PATH, COUNTED, up_to

LISTED = 50  # objects at once, if the caller does not say
LISTED_AT_MOST = 200


def programs_of(me: Any, path: str, said: set[str], only: tuple[str, ...] = ()) -> dict[str, str | None]:
    """The programs of the object at a path, each as `name(argument, argument?)`, `?` after one that can be left out, and a line on each
    argument; None if nothing says what it takes. What is in `said` was said of a program before and is not said again. `only`: those with these names."""
    programs: dict[str, str | None] = {}
    for program, given in me.programs(path, parameters=True).items():
        if only and program not in only:
            continue
        if given is None:
            programs[program] = None
            continue
        call = f"{program}({', '.join(one if about['required'] else f'{one}?' for one, about in given.items())})"
        whole = "\n".join([call, *(f"{one}: {about['about']}" for one, about in given.items())])
        programs[program] = call if whole in said else whole
        said.add(whole)
    return programs


def there(me: Any, location: str, offset: int = 0, limit: int = LISTED) -> tuple[list[str], int]:
    """The names of the objects that are at a location, and how many there are in all."""
    names = me.components(location)
    # A file can be gone that another program removed just now.
    return [name for name in names[offset:offset + limit] if me.path(f"{location.rstrip('/')}/{name}") is not None], len(names)


@takes(optional={"path": ("of another location, to list what is there", A_PATH),
                 "offset": ("how many objects to leave out, counted from the first", COUNTED),
                 "limit": (f"how many at most, up to {LISTED_AT_MOST}; {LISTED} if not given", up_to(LISTED_AT_MOST))})
def adjacent_objects(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """The objects at the current location by their names, with their programs (`programs_of`). `next` is the offset for those that follow, None if
    none do."""
    if unknown := set(arguments) - set(adjacent_objects.parameters):
        raise ValueError(f"adjacent objects are not listed by {', '.join(sorted(unknown))}")
    offset, limit = arguments.get("offset", 0), arguments.get("limit", LISTED)
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= LISTED_AT_MOST:
        raise ValueError(f"the offset is 0 or more, and the limit a number from 1 to {LISTED_AT_MOST}")
    location = me.location()
    listed = me.given_path(arguments["path"]) if "path" in arguments else location
    if listed is None:
        raise ValueError(f"there is no object {arguments['path']!r}")
    names, count = there(me, listed, offset, limit)
    said: set[str] = set()
    objects = [{"name": name, "programs": programs_of(me, f"{listed.rstrip('/')}/{name}", said)} for name in names]
    return {"location": location, "path": listed, "objects": objects, "next": offset + limit if offset + limit < count else None}
