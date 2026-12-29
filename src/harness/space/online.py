"""Whether an account on a platform is online, for the packages whose spaces are such accounts.

It is told by the event that the package declares as `online` of its `login`, when it is another than before: `online`, who the account is there, and if it is not online the
`reason`. `login` is false in it if the platform does not let the account in: then the login has to be another, and to wait does not help. Without it the account is cut off for a while.

Standard library only."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any


class Online:
    """True while the account is online. `event` is the type of the event, `who` gives what the account is known by at that time, and `things` are what it is about."""

    def __init__(self, space: Any, event: str, who: Callable[[], dict[str, Any]], things: Iterable[str] = ("account",)) -> None:
        self._space, self._event, self._who, self._things = space, event, who, list(things)
        self._told: tuple[bool, str | None, bool] | None = None  # nothing was said until now

    def __bool__(self) -> bool:
        return self._told is not None and self._told[0]

    @property
    def reason(self) -> str | None:
        return None if self._told is None else self._told[1]

    @property
    def refused(self) -> bool:
        return self._told is not None and self._told[2]

    def is_now(self, online: bool, reason: str | None = None, refused: bool = False) -> None:
        """`refused`: the platform does not let the account in. That it is not online, with no reason, says nothing new of one that was not."""
        now = (bool(online), reason, refused)
        if now == self._told or not online and reason is None and not self:
            return
        self._told = now
        self._space.emit(self._event, {**self.shown(), **self._who()}, things=self._things, source="outside")

    def shown(self) -> dict[str, Any]:
        """The same for the object of the account in what the space gives to observe."""
        return {"online": bool(self), **({"login": False} if self.refused else {}), **({"reason": self.reason} if self.reason else {})}
