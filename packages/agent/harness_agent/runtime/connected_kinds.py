"""The kinds of what can be connected: an account by way of the channel of a package (`Channels`), and a server of tools (`Servers`). `LifeConnected` asks the same things of each, and says in one place
which of them something is of. What only one of them has, it does behind these.

`what` is what installs it, and what the object of the connection has as that; `row` is what places.json has of one."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from harness.sdk import Problem, connectors, mcp_directory
from harness_agent.app import APP
from harness_agent.app.admission import GROUPS, PEOPLE
from harness_agent.app.installing import INSTALL
from harness_agent.memory.state import read
from harness_agent.places import channels, places
from harness_agent.runtime.world_outside import NotDone
from harness_agent.world import Occurred

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

SERVER = "mcp-"  # what installs a server of tools of this host begins with, and then its name


class Channels:
    """The accounts on platforms. What a package declares of its channel is in `places.channels`."""

    def __init__(self, life: Life) -> None:
        self._life = life

    def what(self, row: dict[str, Any]) -> str | None:
        """None: it is a place that is no connection."""
        return row.get("channel")

    def works(self) -> list[dict[str, Any]]:
        """What can be installed, as works of the showcase."""
        return [{"title": one["name"]["en"], "kind": "connection", "body": one["about"]["en"], "by": {"platform": "package", "account": one["package"]}, "installs": {
            "what": kind, "title": one["name"]["en"], "declared": channels.for_the_world(one), "needs": [field["label"]["en"] for field in one["fields"] if field["kind"] == "secret" and field["required"]],
            "settings": [{"name": field["id"], "label": field["label"]["en"], "required": field["required"]} for field in one["fields"] if field["kind"] != "secret"]}}
            for kind, one in channels.kinds()[0].items()]

    def shown(self, those: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any] | None]:
        """The declarations that the frontends draw connections by, as they are now; None if nothing declares it any more. `those` are the contents of the objects by name."""
        found = channels.kinds()[0] if those else {}  # all packages are read for it: once
        return {name: found.get(own["what"]) for name, own in those.items()}

    def add(self, event: Callable[..., Occurred], body: dict[str, Any]) -> dict[str, Any]:
        """A person connects one."""
        return channels.add(self._life, event, body)

    def row(self, name: str, what: str, settings: dict[str, Any], row: dict[str, Any] | None) -> dict[str, Any]:
        """What places.json is to have of one that is to be connected with these settings. `NotDone` if a participant has to give something."""
        declaration = channels._declaration(what)
        given = {part: one for part, one in settings.items() if part in {field["id"] for field in declaration["fields"] if field["kind"] != "secret"}}
        values, _ = channels._values(declaration, given, complete=False)
        values = {field["id"]: field["default"] for field in declaration["fields"] if field["default"] not in (None, "") and field["kind"] != "secret"} | values
        kept = (row or {}).get("secrets") or {}
        if missing := channels.lacking(declaration, values, kept):
            raise _lacks(missing)
        row = row or channels.row_of(self._life, name, declaration, values, kept)
        channels.write_config(self._life, row, values)
        return row

    def settle(self, name: str, settings: dict[str, Any]) -> None:
        channels.settle(self._life, name, settings)

    def cut(self, row: dict[str, Any]) -> None:
        """Nothing connects it any more, and what it needed is not kept. It can be connected again."""
        channels.cut(self._life, row["id"])

    def forget(self, row: dict[str, Any]) -> None:
        """Nothing of it is left outside the world."""
        channels.forget(self._life, row["id"])

    def declared(self, row: dict[str, Any]) -> dict[str, Any] | None:
        """How to read what the place of one tells; None if nothing says it."""
        return channels.declared(row["channel"]) if row.get("channel") else None

    def declaration(self, place: Any, declared: dict[str, Any]) -> dict[str, Any]:
        """What its object is told that there is, now that it is there."""
        return channels.for_the_world(declared, place.vocabulary())

    def before(self, name: str, row: dict[str, Any]) -> dict[str, Any]:
        """What the object of one that an earlier version had connected begins with. Without a `row` that is known of no more than its name."""
        declaration = channels.declared(row.get("channel") or name)
        found = {"what": row.get("channel") or name, "settings": {part: "allowlist" if one == "off" else one for part, one in (row.get("values") or {}).items()},
                 "declared": channels.for_the_world(declaration) if declaration else _anything()}
        if declaration and row:
            config = read(self._life.identity.directory / row["config"], {}) if row.get("config") else {}
            ways, lists = channels.before(declaration, row.get("values"), config, row.get("owner"))
            found |= {"admission": ways, "admitted": lists, "rules": _rules_before(row.get("values") or {}, declaration)}
        elif not row:
            found |= {"admission": {PEOPLE: "ask first", GROUPS: "ask first"}}
        return found


class Servers:
    """The servers of tools (`harness_agent.places.servers`), which are those of the host. One that the host does not have yet is added to it for this, and is not kept there without it."""

    NOTHING = {"things": {}, "programs": {}}  # it says itself what there is, once it is there

    def __init__(self, life: Life) -> None:
        self._life = life

    def what(self, row: dict[str, Any]) -> str:
        return SERVER + row["server"]

    @staticmethod
    def all() -> list[dict[str, Any]]:
        """Those that can be connected: those of the host, and the ones it offers. Each with `what`, `title`, `inputs`."""
        found = [{"what": SERVER + row["name"], "title": row["title"], "about": row["target"], "inputs": []} for row in connectors.mcp_servers()]
        there = {one["what"] for one in found}
        return found + [{"what": SERVER + entry["name"], "title": entry["title"], "about": entry["about"], "about_zh": entry.get("about_zh"), "inputs": entry["inputs"]}
                        for entry in mcp_directory.entries() if SERVER + entry["name"] not in there]

    @staticmethod
    def kinds() -> list[dict[str, Any]]:
        """The same, each declared as a kind of channel is (`channels.kinds`): what it asks for are its fields."""
        return [{"kind": one["what"], "name": channels.words(one["title"]), "about": channels.words({"en": one["about"] or "", "zh": one.get("about_zh") or one["about"] or ""}), "fields": [
            {"id": row["name"], "label": channels.words({"en": str(row.get("label") or row["name"]), "zh": str(row.get("label_zh") or row.get("label") or row["name"])}),
             "kind": "secret" if row.get("secret") else "text", "required": not row.get("optional"), "at_first": False} for row in one["inputs"]]} for one in Servers.all()]

    def works(self) -> list[dict[str, Any]]:
        return [{"title": one["title"], "kind": "connection", "body": one["about"] or one["title"], "by": {"platform": "mcp", "account": one["what"].removeprefix(SERVER)}, "installs": {
            "what": one["what"], "title": one["title"], "declared": {}, "needs": [str(row.get("label") or row["name"]) for row in one["inputs"] if row.get("secret") and not row.get("optional")],
            "settings": [{"name": row["name"], "label": str(row.get("label") or row["name"]), "required": not row.get("optional")} for row in one["inputs"] if not row.get("secret")]}}
            for one in self.all()]

    def shown(self, those: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        asked = {one["kind"]: one["fields"] for one in self.kinds()} if those else {}
        return {name: {"name": channels.words(own["title"]), "fields": asked.get(own["what"], [])} for name, own in those.items()}

    def add(self, event: Callable[..., Occurred], body: dict[str, Any]) -> dict[str, Any]:
        """With the `values` of what it needs. Nothing of these enters the world."""
        identity, again, what = self._life.identity, body.get("account"), str(body.get("kind") or "")
        name = again or self._life.connected.free_name(what)
        old = places.found(identity, name)
        try:
            row = self.row(name, what or self.what(old or {"server": ""}), dict(body.get("values") or {}), old)
        except NotDone as error:
            raise Problem(str(error), "give a value for it", code="field_required") from None
        places.put(identity, row)
        became = event(APP, INSTALL, content={"connection": f"/{APP}/{again}"} if again else {"what": what, "name": name, "title": row["title"], "declared": self.NOTHING})
        if not self._life.connected.enters(became):
            if not again:
                self.forget(row)
            raise Problem(f"it was not connected: {became.reason}", code="not_entered")
        return {"account": name, "kind": self.what(row)}

    def row(self, name: str, what: str, settings: dict[str, Any], row: dict[str, Any] | None) -> dict[str, Any]:
        there = {one["name"] for one in connectors.mcp_servers()}
        if row is not None and row.get("server") in there:
            return row
        if (found := next((one for one in self.all() if one["what"] == what), None)) is None:
            raise Problem(f"no server is called {what.removeprefix(SERVER)!r}", "the-harness mcp list shows the ones there are", code="no_mcp_server")
        server = what.removeprefix(SERVER)
        added = server not in there
        if added:
            if missing := [str(one.get("label") or one["name"]) for one in found["inputs"] if not one.get("optional") and one["name"] not in settings]:
                raise _lacks(missing)
            server = mcp_directory.install(server, values=settings)["name"]
        return {"id": name, "kind": "mcp", "title": found["title"], "server": server} | ({"added": True} if added else {})

    def settle(self, name: str, _settings: dict[str, Any]) -> None:
        raise NotDone(f"{name} has no settings")

    def cut(self, row: dict[str, Any]) -> None:
        self._not_kept(row)
        places.put(self._life.identity, row | {"disconnected": True})

    def forget(self, row: dict[str, Any]) -> None:
        self._not_kept(row)
        places.remove(self._life.identity, row["id"])

    @staticmethod
    def _not_kept(row: dict[str, Any]) -> None:
        if row.get("added") and row["server"] in {one["name"] for one in connectors.mcp_servers()}:
            connectors.mcp_remove(row["server"])

    def declared(self, _row: dict[str, Any]) -> dict[str, Any]:
        return channels.silent("mcp", "resource")

    def declaration(self, place: Any, _declared: dict[str, Any]) -> dict[str, Any]:
        return place.declaration()

    def before(self, _name: str, row: dict[str, Any]) -> dict[str, Any]:
        return {"what": self.what(row), "settings": {}, "declared": self.NOTHING}


def _anything() -> dict[str, Any]:
    """What there is where no package says it."""
    return {"things": {channels.THING: {"in": None}}, "programs": {}, "messages": {"send": True, "reply": True, "private": channels.PRIVATE, "kind": channels.THING}}


def _lacks(missing: list[str]) -> NotDone:
    return NotDone(f"a participant has to give: {', '.join(missing)}")


def _rules_before(values: dict[str, Any], declaration: dict[str, Any]) -> dict[str, str]:
    """What a setting of an earlier version said of programs, by `before` of each of them in the declaration: which value of which field lets the Agent call it."""
    found = {}
    for verb, one in declaration["programs"].items():
        if isinstance(rule := one.get("before"), dict):
            kind = next((name for name, thing in declaration["things"].items() if verb in thing["programs"]), "")
            name = verb.partition(".")[2]
            found[f"{kind}/{name}" if kind else name] = "agent" if values.get(rule["field"]) in rule["values"] else "nobody"
    return found


__all__ = ["SERVER", "Channels", "Servers"]
