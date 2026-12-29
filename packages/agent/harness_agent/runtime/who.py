"""Who the participants on this host are, and what the frontends call them.

A participant is `{"platform": PLATFORM, "account": account}`: an agent has the id of its identity as the account, and the person at the desktop app, the terminal chat or the
command line has `USER`, which no identity can have as its id. What the Agent of a world does there is of an object, `AGENT_ITSELF`."""

from __future__ import annotations

from typing import Any

from harness_agent.app import AGENT, APP, participant_name

PLATFORM = "harness"
COMMONS = "commons"  # the platform of the groups on this host, and the place by which their events come
USER = "@user"
PERSON = {"platform": PLATFORM, "account": USER}
AGENT_ITSELF = {"object": f"/{AGENT}"}

_CALLED = {participant_name(PERSON): "owner", f"/{AGENT}": "agent", f"/{APP}": "app"}


def called(who: dict[str, str] | None) -> Any:
    """What the frontends call who made something: the person, the Agent and the App by these words, and everybody else by the name of the participant or the path of the object."""
    if who is None:
        return None
    name = who["object"] if "object" in who else participant_name(who)
    return _CALLED.get(name, name)


__all__ = ["AGENT_ITSELF", "COMMONS", "PERSON", "PLATFORM", "USER", "called"]
