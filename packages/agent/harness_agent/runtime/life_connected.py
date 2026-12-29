"""What is connected to an agent's world, and what is outside it: the accounts and servers that places connect (`places.places`), each with an object in the App (`harness_agent.app.connected`).
What of this an account on a platform and a server of tools each do in their way is in `connected_kinds`.

In: what a place tells is an external event for its object, as the declaration of its package says (`places.channels`): a message that a participant sent, a change of one, news of what is there, that the
account is in a group now or no longer, that it is connected or why it is not, and what there is and can be done. Nothing is left out here because of who it is from; the object decides that. Only the account's own
messages are none.

Out: a message, whatever a declared program asks for, and that something is to be connected, disconnected or removed. The accounts, their secrets and their files are here and in places.json, and never in the world.

What was connected before there were objects for it gets one once, with what its file said of who comes in, and what was said by way of it goes on there (`adopt`)."""

from __future__ import annotations

import base64
from collections.abc import Callable, Iterable, Iterator
from typing import TYPE_CHECKING, Any

from harness.sdk import Problem
from harness_agent.world import blocks
from harness_agent.app import APP, COMPONENTS, NOT_SENT, SENT, exchanged
from harness_agent.app.admission import GROUPS, PEOPLE
from harness_agent.app.attachments import stored
from harness_agent.app.chat import NAME as CHAT
from harness_agent.app.connected import (ACT, CONNECT, CONNECTED, CONNECTING, DECLARED, DISCONNECT, DISCONNECTED, DONE, JOINED, NEWS, NOT_CONNECTED, NOT_JOINED, SETTINGS, STATE, WAITING,
                                         message_called, thing_name)
from harness_agent.app.consent import CONSENTING
from harness_agent.app.conversations import CHANGED, EDITED, KEPT, MESSAGE, REACTION, WITHDRAWN
from harness_agent.app.group_chat import NAME as GROUP_CHAT
from harness_agent.app.installing import ADOPTED, REMOVE, SAME
from harness_agent.places import channels, places as places_module
from harness_agent.runtime import contents
from harness_agent.runtime.connected_kinds import SERVER, Channels, Servers
from harness_agent.runtime.life_chat import as_it_was, parts
from harness_agent.runtime.life_component import LifeComponent
from harness_agent.runtime.life_group_chat import slug_of
from harness_agent.runtime.unopened_world import Kept, UnopenedWorld
from harness_agent.runtime.who import PERSON, PLATFORM
from harness_agent.runtime.world_outside import INTERRUPTED, EVERY, Held, NotDone, Request
from harness_agent.world import Occurred, WorldError
from harness_agent.world.programs import VALUE_SIZE

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

AT_MOST, WORDS_SHOWN = 5, 500  # of what somebody said who waits, and the characters of each
SIZE_SAID = "The file {name} has {size} and was left where it is."


class LifeConnected(LifeComponent):
    KEEPS = "connections"

    def __init__(self, life: Life) -> None:
        super().__init__(life)
        self._channels, self._servers = Channels(life), Servers(life)
        self.kinds: dict[str, dict[str, Any]] = {}  # by the name of a connection: what the channel of its package declares
        self._offered: list[dict[str, Any]] | None = None
        for kind, performer, repeatable in ((MESSAGE, self._send, False), (ACT, self._act, False), (CONNECT, self._connect, True), (DISCONNECT, self._disconnect, True), (SETTINGS, self._settle, True)):
            life.register_outside(EVERY, kind, performer, repeatable=repeatable)
        life.register_outside(APP, REMOVE, self._forget)

    # Which kind something is of.

    def _of(self, what: str) -> Channels | Servers:
        return self._servers if what.startswith(SERVER) else self._channels

    def _of_row(self, row: dict[str, Any]) -> Channels | Servers:
        return self._servers if row.get("kind") == "mcp" else self._channels

    # What the world has.

    def names(self) -> list[str]:
        """The names of the connections."""
        with self._life.seeing_world() as world:
            return [] if world is None else list(self._app().get("connections", []))

    def _app(self) -> dict[str, Any]:
        world = self._life.world_seen
        return world.content(world.resolve(f"/{APP}"))

    def content(self, name: str) -> dict[str, Any] | None:
        return self._life._content_there(f"/{APP}/{name}")

    def state(self, name: str) -> str | None:
        return (self.content(name) or {}).get("state")

    def free_name(self, kind: str) -> str:
        """The name of a new connection: no object of the App has it, and no place."""
        taken = {row["id"] for row in places_module.load(self._life.identity)} | {component.name for component in COMPONENTS} | set(self.names()) | set(self._life.places)
        return kind if kind not in taken else next(f"{kind}-{number}" for number in range(2, 1000) if f"{kind}-{number}" not in taken)

    @staticmethod
    def enters(occurred: Occurred) -> bool:
        """Whether an event has entered, or will when the world goes on."""
        return occurred.entered or isinstance(occurred, Held)

    def rows(self) -> list[dict[str, Any]]:
        """The connections as the frontends show them. `asking`: who waits to be let in, `{request, name, group, said, words, time}`: how
        much was said, and the last of it, which only who decides on it is shown. `declaration`: what the package declares now, None if it is not installed."""
        life, listed = self._life, []
        there = {name: own for name in self.names() if (own := self.content(name)) is not None}
        now = {name: one for kind in (self._channels, self._servers) for name, one in kind.shown({name: own for name, own in there.items() if self._of(own["what"]) is kind}).items()}
        with life._world_lock:
            for name in self.names():
                own, place, declaration = self.content(name), life.places.get(name), now.get(name)
                asking = [self.content(f"{name}/{request}") | {"request": request} for what in (PEOPLE, GROUPS) for request in own["asking"][what].values()]
                listed.append({
                    "account": name, "object": f"/{APP}/{name}", "kind": own["what"], "title": own["title"], "name": (declaration or {}).get("name") or channels.words(own["title"]),
                    "identity": life.identity.id, "state": own["state"], "reason": own.get("reason") or (None if place is None else getattr(place, "_told", None)), "since": own["since"],
                    "online": bool(getattr(place, "online", False)), "values": own["settings"], "called": own.get("account"), "speaks": bool(own["declared"].get("messages")), "admission": own["admission"],
                    "people": [{"participant": _participant_in(name, one), "name": self._title(name, one)} for one in own["admitted"][PEOPLE]],
                    "groups": [{"group": one, "hears": row.get("hears", "all"), "name": self._title(name, one)} for one, row in own["admitted"][GROUPS].items()],
                    "asking": [{"request": one["request"], "name": one["title"], "group": one.get("group"), "said": one["said"], "words": self._words(f"{name}/{one['request']}"), "time": one["time"]} for one in asking], "declaration": declaration})
        return listed

    def _words(self, request: str) -> list[dict[str, Any]]:
        """The last of what was said by who waits: `{name, text}`."""
        world = self._life.world
        held = [world.content(one)["said"] for _, one in sorted(world.components(world.resolve(f"/{APP}/{request}")), key=lambda one: int(one[0].rpartition("-")[2]))][-2:]
        return [{"name": ((one["content"].get("entry") or {}).get("data") or {}).get("name") or one["by"].get("account"), "text": blocks.text_of(one["content"])[:WORDS_SHOWN]}
                for said in held for one in said][-AT_MOST:]

    def _title(self, name: str, one: str) -> str:
        """What somebody or a group is called there, as far as it is known here."""
        for path, own in self.conversations(name):
            if one in (own.get("whose") or {}).values() or own.get("id") == one:
                return own["name"]
        return one.partition(":")[2] or one

    def conversations(self, name: str) -> Iterator[tuple[str, dict[str, Any]]]:
        """The things of a connection in which something is said, with their contents."""
        world, ahead = self._life.world_seen, [f"/{APP}/{name}"]
        while ahead:
            path = ahead.pop(0)
            for step, held in world.components(world.resolve(path)):
                if ":" in step:
                    own = world.content(held)
                    if own.get("messages") or "whose" in own and own.get("before") is None:
                        yield f"{path}/{step}", own
                    ahead.append(f"{path}/{step}")

    # In.

    def handed_over(self, place: str | None, entry: dict[str, Any]) -> tuple:
        """The item for the loop of the life for what a place told."""
        if place not in self.kinds:
            return "event", place, entry
        return "world_event", lambda: self._occurs(place, entry), lambda occurred: None

    def _occurs(self, name: str, entry: dict[str, Any]) -> Occurred:
        """In the thread of the loop: what a place told occurs in the world. Of what became another and is not here, and of what comes when it is disconnected, nothing is said."""
        became = Occurred(False, "it is nothing for the world")
        for value in self._as_events(name, entry):
            became = self._life._world_event(value)
            if not (became.entered or isinstance(became, Held) or value["kind"] == CHANGED or self.state(name) in (None, DISCONNECTED) or self._life.closing.is_set()):
                self._life._world_warning(f"what came from {name} is not in the world: {value['kind']}: {became.reason}")
        self._life.chats.notify()
        return became

    def _as_events(self, name: str, entry: dict[str, Any]) -> list[dict[str, Any]]:
        """The external events for what a place told; none if it is nothing that its package declares, or something of the account's own."""
        declared, type, data = self.kinds[name], entry.get("type"), entry.get("data") if isinstance(entry.get("data"), dict) else {}
        online = declared["login"]["online"]
        if type == "place.online":
            return self._space_there(name) if online else self._is_there(name, data)
        if type == "place.declared":
            return [exchanged(name, DECLARED, content=self._declaration(name))]
        if type == "place.news":
            return [exchanged(name, NEWS, content={"in": [], "news": data})]
        if type == "place.offline" or type is not None and type == online and not data.get("online", True):
            reason = str(data.get("reason") or "the connection was cut")
            if data.get("login") is False or self.state(name) == CONNECTING and data.get("reason"):
                return [exchanged(name, STATE, content={"state": NOT_CONNECTED, "reason": reason})]
            return []
        if type is not None and type == online:
            return self._is_there(name, data)
        if self._life._own(name, entry):
            return []
        return [value for value in [self._told(name, declared, type, entry, data)] if value is not None]

    def _space_there(self, name: str) -> list[dict[str, Any]]:
        """The space of an account is there, and may have said before that the account is, or is not."""
        account = getattr(self._life.places.get(name), "account", dict)()
        if account.get("online"):
            return self._is_there(name, account)
        if account.get("login") is False:
            return [exchanged(name, STATE, content={"state": NOT_CONNECTED, "reason": str(account.get("reason") or "the login is refused")})]
        return []

    def _is_there(self, name: str, data: dict[str, Any]) -> list[dict[str, Any]]:
        """The account is there. If it is one that was disconnected, this goes on as that one."""
        account = next((str(data[one]) for one in ("account", "user", "login") if data.get(one)), None)
        if account is not None and (before := self._same(name, account)) is not None:
            self._goes_on_as(name, before)
            return []
        return [exchanged(name, DECLARED, content=self._declaration(name)), exchanged(name, STATE, content={"state": CONNECTED, "account": account})]

    def _declaration(self, name: str) -> dict[str, Any]:
        place = self._life.places[name]
        return self._of_row(place.row).declaration(place, self.kinds[name])

    def _told(self, name: str, declared: dict[str, Any], type: str | None, entry: dict[str, Any], data: dict[str, Any]) -> dict[str, Any] | None:
        messages, notifications = declared["messages"] or {}, declared["notifications"] or {}
        layers = self._layers(declared, data)
        if type is None or type not in (messages.get("event"), messages.get("changed"), notifications.get("event"), (declared["groups"] or {}).get("member")):
            return None
        by = self._participant(name, declared, data)
        private = bool(layers) and messages.get("private") and len(layers) == 1 and layers[0]["id"].startswith(messages["private"]) and layers[0]["id"] != messages["private"]
        # In a private conversation it is who said it, if that one did, and else whom its name says.
        person = (by if type != messages.get("changed") else None) or (private and {"platform": name, "account": layers[0]["id"].removeprefix(messages["private"])}) if private else None
        where = {"in": layers} | ({"person": person} if person else {"group": self._group(declared, layers)} if layers else {})
        if type == (declared["groups"] or {}).get("member"):
            return exchanged(name, JOINED if data["member"] else NOT_JOINED, content=where) if layers and not private and isinstance(data.get("member"), bool) else None
        id = data["message"] if isinstance(data.get("message"), str) and data["message"] else None
        if type == messages.get("changed"):
            change = {part: data[part] for part in ("change", "text", "reaction", "removed") if part in data}
            if not layers or id is None or change.get("change") not in (EDITED, WITHDRAWN, REACTION):
                return None
            return exchanged(name, CHANGED, participant=by, content={"in": layers, "message": id} | change)
        if type == notifications.get("event") and data.get("what") not in notifications["said"]:
            text = next((" ".join(one.split()) for one in (data.get("text"), data.get("title")) if isinstance(one, str) and one.strip()), None)
            news = {"id": id, "text": text, "url": data.get("url"), "title": data.get("title"), "body": data.get("body"), "data": {part: one for part, one in data.items() if part not in (
                "text", "title", "url", "body", "in", "message", "addressed", "named", "group_name")}}
            return exchanged(name, NEWS, content=where | {"news": {part: one for part, one in news.items() if one not in (None, {}, "")}}) if text else None
        if by is None or not layers:
            return None
        content = self._taken_in(name, data)
        rest = {part: one for part, one in data.items() if part not in ("text", "blocks", "in")}
        return exchanged(name, MESSAGE, participant=by, id=id, content=where | {
            "title": str((data.get("name") if private else data.get("group_name")) or layers[-1].get("name") or by["account"]), "addressed": data.get("addressed") is not False,
            "message": content | {"entry": {part: one for part, one in entry.items() if part != "data"} | {"data": rest}}})

    @staticmethod
    def _layers(declared: dict[str, Any], data: dict[str, Any]) -> list[dict[str, Any]]:
        """Where something is, from the outermost."""
        if isinstance(data.get("in"), list):
            return [one for one in data["in"] if isinstance(one, dict)]
        chat, private = data.get("chat"), (declared["messages"] or {}).get("private") or channels.PRIVATE
        if not isinstance(chat, str) or not chat or chat == private:
            return []
        name = data.get("name") if chat.startswith(private) else data.get("group_name")
        return [{"kind": channels.spoken_in(declared), "id": chat, "name": str(name or chat)}]

    @staticmethod
    def _group(declared: dict[str, Any], layers: list[dict[str, Any]]) -> str:
        """Which of the things that something is in is let in, or is not."""
        return next((one["id"] for one in layers if (declared["things"].get(one["kind"]) or {}).get("admits")), layers[-1]["id"])

    @staticmethod
    def _participant(name: str, declared: dict[str, Any], data: dict[str, Any]) -> dict[str, str] | None:
        account = data["from"].removeprefix(f"{declared['kind']}:") if isinstance(data.get("from"), str) else ""
        if (declared["messages"] or {}).get("any_case"):
            account = account.lower()
        return {"platform": name, "account": account} if account else None

    def _taken_in(self, name: str, data: dict[str, Any]) -> dict[str, Any]:
        """The content of a message that a place told, with what is no text in the store of the App."""
        given = data["blocks"] if isinstance(data.get("blocks"), list) else [blocks.text(data["text"])] if isinstance(data.get("text"), str) and data["text"] else []

        def kept(block: dict[str, Any]) -> list[dict[str, Any]]:
            if block["type"] == "text" or (found := blocks.bytes_of(block)) is None:
                return [block]
            try:
                row = self._life.chats.keep(blocks.name_of(block), blocks.mime_type_of(block), found)
            except Problem:  # it is too large
                return [blocks.text(SIZE_SAID.format(name=blocks.name_of(block), size=blocks.size_said(len(found))))]
            return [stored(row["id"], row["name"], row["type"], row["size"])]

        return {blocks.BLOCKS: blocks.replaced([one for one in given if blocks.is_block(one)], kept)}

    def located(self, value: Any) -> Any:
        """The value of an external event as it can enter: one that says of a message that it changed, and names it as its platform does, with the path
        of that message. A `WorldError` if that is not here. When the event occurs, and not when it came: the message can be one that came
        just before. With the lock of the world."""
        if not isinstance(value, dict) or value.get("kind") != CHANGED or value.get("component") not in self.names() or value.get("object"):
            return value
        content = value.get("content") or {}
        try:
            path = "/".join((f"/{APP}/{value['component']}", *map(thing_name, content.get("in") or ())))
        except ValueError as error:
            raise WorldError(str(error)) from None
        for message, own in self._life.world_chat.latest(path):
            if message_called(own["content"]) == content.get("message") or (own["content"].get("entry") or {}).get("data", {}).get("message") == content.get("message"):
                return value | {"object": message}
        raise WorldError(f"the message that the platform calls {content.get('message')!r} is not here")

    # Out: the performers.

    def _place(self, request: Request) -> Any:
        name = request.value["component"]
        if name in {component.name for component in COMPONENTS}:
            raise NotDone(f"nothing here sends what {name} asks for: {request.value['kind']}")
        if (place := self._life.places.get(name)) is None:
            raise NotDone(f"{name} is not connected here")
        return place

    @staticmethod
    def _reason(outcome: dict[str, Any]) -> str:
        reason = outcome.get("reason")
        said = (reason.get("code"), reason.get("text")) if isinstance(reason, dict) else (reason,)
        return ": ".join(str(part) for part in (outcome.get("end"), *said) if part)

    def _send(self, request: Request) -> tuple[str, dict[str, Any]]:
        """Have the platform send a message. One that has only answers gets it as the answer to the last message there."""
        place, given = self._place(request), request.content
        names = (self.kinds.get(request.value["component"]) or {}).get("messages") or {}
        args = self._args(request.value["component"], given["message"], bool(names.get("media")))
        if given.get("reply_to") is not None and names.get("reply"):
            verb, object = names["reply"], given["reply_to"]
        elif names.get("send"):
            verb, object = names["send"], given["to"]
        elif names.get("reply") and given.get("last") is not None:
            verb, object = names["reply"], given["last"]
        else:
            raise NotDone(f"{request.value['component']} sends no message there")
        request.begin()  # it is not known whether a platform tells two apart
        outcome = place.act(verb, args, object)
        if outcome.get("end") != "done":
            raise NotDone(self._reason(outcome))
        called = outcome["result"].get("message") if isinstance(outcome.get("result"), dict) else None
        return SENT, {"message": {"id": called}} if isinstance(called, str) and called else {}

    def _args(self, name: str, content: dict[str, Any], media: bool) -> dict[str, Any]:
        """What the verb that sends a message is given: its words as `text`, and if there is something else and the platform takes that, all of it as `blocks`."""
        if not media or not any(block["type"] != "text" and contents.file_of(self._life, block.get("uri", "")) is not None for block in content[blocks.BLOCKS]):
            return contents.only_text(self._life, content, name)
        given = []
        for block in content[blocks.BLOCKS]:
            if block["type"] != "resource_link" or (file := contents.file_of(self._life, block["uri"])) is None:
                given.append(block if block["type"] == "text" else blocks.text(contents.link_said(block)))
            elif file["data"] is None:
                raise NotDone(contents.GONE.format(name=file["name"]))
            else:
                given.append({"type": "resource", "resource": {"uri": block["uri"], "mimeType": file["mimeType"], "blob": base64.b64encode(file["data"]).decode("ascii")},
                              "_meta": {blocks.META: {"name": file["name"]}}})
        return {name: value for name, value in content.items() if name != blocks.BLOCKS} | {
            "text": "\n".join(block["text"] for block in given if block["type"] == "text"), "blocks": given}

    def _act(self, request: Request) -> tuple[str, dict[str, Any]]:
        place, given = self._place(request), request.content
        request.begin()
        outcome = place.act(given["verb"], given["arguments"], given["object"])
        if outcome.get("end") != "done":
            raise NotDone(self._reason(outcome))
        return DONE, {"number": given["number"], "result": _shortened(outcome.get("result")), "name": next((str(one) for one in given["arguments"].values() if isinstance(one, str)), None)}

    def _connect(self, request: Request) -> tuple[str, dict[str, Any]]:
        """Something is to be connected. If a participant gave what it needs that is there already (`channels.add`)."""
        identity, name, what = self._life.identity, request.value["component"], request.content["what"]
        try:
            row = self._of(what).row(name, what, request.content.get("settings") or {}, places_module.found(identity, name))
        except Problem as problem:
            raise NotDone(": ".join(filter(None, (problem.reason, problem.fix)))) from None
        places_module.put(identity, {part: one for part, one in row.items() if part != "disconnected"})
        self.start_again(name)
        return SENT, {}  # that it is there, or why not, is told by what is there now

    def _disconnect(self, request: Request) -> tuple[str, dict[str, Any]]:
        self._ends(request.value["component"], lambda kind, row: kind.cut(row))
        return SENT, {}

    def _forget(self, request: Request) -> tuple[str, dict[str, Any]]:
        """A connection was removed."""
        self._ends(request.content["name"], lambda kind, row: kind.forget(row))
        return SENT, {}

    def _ends(self, name: str, ending: Callable[[Channels | Servers, dict[str, Any]], None]) -> None:
        self._stop(name)
        if (row := places_module.found(self._life.identity, name)) is not None:
            ending(self._of_row(row), row)

    def _settle(self, request: Request) -> tuple[str, dict[str, Any]]:
        name = request.value["component"]
        self._of(self.content(name)["what"]).settle(name, request.content["settings"])
        return SENT, {}

    def start_again(self, name: str) -> None:
        self._stop(name)
        self._life._open_place(places_module.found(self._life.identity, name))

    def _stop(self, name: str) -> None:
        if (place := self._life.places.pop(name, None)) is not None:
            place.close()
        self.kinds.pop(name, None)

    def opens(self, row: dict[str, Any]) -> None:
        """A place is about to be opened. What it tells is as its package declares, or as every one of its kind."""
        if (declared := self._of_row(row).declared(row)) is not None:
            self.kinds[row["id"]] = declared

    # The same account again.

    def _same(self, name: str, account: str) -> str | None:
        """The name of a connection to the same account which was disconnected. CHOICE, REPLACEABLE: one of an earlier version, of which nobody knows the account, is taken for the same."""
        own = self.content(name) or {}
        there = {other: self.content(other) for other in self.names() if other != name}
        accounts = {other: one.get("account") for other, one in there.items() if one["state"] == DISCONNECTED and one["what"] == own.get("what")}
        return next((other for known in (account, None) for other, one in accounts.items() if one == known), None)

    def _goes_on_as(self, name: str, before: str) -> None:
        """An account that was disconnected is connected anew: its object is the one it had, and there is no other."""
        rows = places_module.load(self._life.identity)
        row = next((row for row in rows if row["id"] == name), {})
        places_module.store(self._life.identity, [row | {"id": before} for row in rows if row["id"] == name] + [row for row in rows if row["id"] not in (name, before)])
        became = self._life._world_event(exchanged(APP, SAME, content={"connection": f"/{APP}/{before}", "instead_of": f"/{APP}/{name}", "settings": row.get("values") or {}}))
        if not became.entered:
            self._life._world_warning(f"{name} is the account of {before} and does not go on as that: {became.reason}")

    # What can be connected.

    @staticmethod
    def server_kinds() -> list[dict[str, Any]]:
        """The servers of tools that can be connected, each declared as a kind of channel is (`channels.kinds`)."""
        return Servers.kinds()

    def add(self, event: Callable[..., Occurred], body: dict[str, Any]) -> dict[str, Any]:
        """The person connects something: one of a `kind`, with the `values` of what it needs, or with `account` one that is there already again. `event` as in `Exchange`."""
        what = str(body.get("kind") or (self.content(str(body.get("account") or "")) or {}).get("what") or "")
        return self._of(what).add(event, body)

    def offers(self) -> list[dict[str, Any]]:
        """The works of the showcase for what comes with the app: the channels of the packages, and the servers. None if they cannot be read now."""
        try:
            return [*self._channels.works(), *self._servers.works()]
        except (OSError, ValueError) as error:
            self._life._world_warning(f"what can be installed is not in the showcase: {error}")
            return []

    def offer(self) -> None:
        """What can be installed now is in the showcase as it is, once for each time that it is another."""
        if (works := self.offers()) == self._offered or not works:
            return
        from harness_agent.app.showcase import NAME, OFFERED

        world = self._life.world
        own = world.content(world.resolve(f"/{APP}/{NAME}"))
        there = [world.content(world.resolve(f"/{APP}/{NAME}/{own['offers'][what]}")) for what in own.get("offered", ()) if what in own.get("offers", {})]
        if len(there) != len(works) or any(own.get(field) != value for own, work in zip(there, works) for field, value in work.items()):
            became = self._life._world_event(exchanged(NAME, OFFERED, content={"works": works}))
            if not became.entered:
                self._life._world_warning(f"what can be installed is not in the showcase: {became.reason}")
                return
        self._offered = works

    # What was connected before.

    def world_will_go_on(self) -> None:
        self._adopt()  # before whatever comes for what is connected
        self.offer()

    def _adopt(self) -> None:
        """What is connected and has no object gets one, and so does every platform that something was said by before, as one that is disconnected."""
        names, said = set(self.names()), self._said_before()
        rows = {row["id"]: row for row in places_module.load(self._life.identity) if self._of_row(row).what(row) is not None}
        for name in [*rows, *(name for name in said if name not in rows)]:
            if name in names:
                continue
            row = rows.get(name) or {}
            before, declaration = self._of_row(row).before(name, row), self._of_row(row).declared(row | {"channel": row.get("channel") or name})
            went_on = [one | {"in": self._where(declaration, one)} for one in said.get(name, ())]
            if not row:
                before["admitted"] = {PEOPLE: [one["person"]["account"] for one in said[name] if "person" in one], GROUPS: [{"group": one["group"]} for one in said[name] if "group" in one]}
            try:
                self._must_occur(APP, ADOPTED, content={
                    "name": name, "title": row.get("title") or name.title(), "state": CONNECTING if row and not row.get("disconnected") else DISCONNECTED, "connected_by": PERSON, CONSENTING: [PERSON],
                    "went_on": went_on} | before)
            except WorldError as error:
                self._life._world_warning(f"{name} has no object in the App: {error}")

    def _said_before(self) -> dict[str, list[dict[str, Any]]]:
        """By the platform: the conversations and groups of platforms that an earlier version had in the chat and the group chat."""
        world, found = self._life.world, {}
        for component in (CHAT, GROUP_CHAT):
            for name, held in world.components(world.resolve(f"/{APP}/{component}")):
                own = world.content(held)
                if ":" not in name or (who := own.get("participant") or own.get("group") or {}).get("platform") in (None, PLATFORM) or component == GROUP_CHAT and slug_of(who) is not None:
                    continue
                last = next((one["content"] for _, one in self._life.world_chat.latest(f"/{APP}/{component}/{name}")), {})
                title = ((last.get("entry") or {}).get("data") or {}).get("name" if component == CHAT else "group_name")
                found.setdefault(who["platform"], []).append({"before": f"/{APP}/{component}/{name}", "title": title} | ({"person": who} if component == CHAT else {"group": who["group"]}))
        return found

    @staticmethod
    def _where(declaration: dict[str, Any] | None, one: dict[str, Any]) -> list[dict[str, Any]]:
        messages = (declaration or {}).get("messages") or {}
        private = messages.get("private") or channels.PRIVATE
        id = f"{private}{one['person']['account']}" if "person" in one else one["group"]
        if "group" in one and id.startswith(private):  # which an earlier version took for a group
            one["person"] = {"platform": one["before"].split("/")[3].partition(":")[0], "account": id.removeprefix(private)}
            del one["group"]
        kind = channels.spoken_in(declaration) if declaration else channels.THING
        return [{"kind": kind, "id": id, "name": str(one.pop("title", None) or id.partition(":")[2] or id)}]

    def goes_on_there(self, conversations: Iterable[dict[str, Any]]) -> None:
        """What was said in private by way of platforms, in files of an earlier version, comes into the objects of these."""
        for one in conversations:
            who = one["participant"]
            if who["platform"] not in self.names():
                self._must_occur(APP, ADOPTED, content={"name": who["platform"], "title": who["platform"].title(), "state": DISCONNECTED, "connected_by": PERSON, CONSENTING: [PERSON],
                                                       "admitted": {PEOPLE: [who["account"]]}} | self._channels.before(who["platform"], {}))
            named = next((name for message in reversed(one["messages"]) if (name := ((message["content"].get("entry") or {}).get("data") or {}).get("name"))), None)
            layers = self._where(self.kinds.get(who["platform"]) or channels.declared((self.content(who["platform"]) or {}).get("what") or ""), {"person": who, "title": named})
            self._keep(who["platform"], {"in": layers, "person": who}, one["messages"])

    def _keep(self, name: str, where: dict[str, Any], messages: list[dict[str, Any]], fields: dict[str, Any] | None = None) -> None:
        path = "/".join((f"/{APP}/{name}", *map(thing_name, where["in"])))
        here = [message_called(own["content"]) or (own["time"], blocks.text_of(own["content"])) for _, own in self._life.world_chat.latest(path)]
        new = [one for one in messages if (message_called(one["content"]) or (one["time"], blocks.text_of(one["content"]))) not in here]
        for [part] in parts([where | {"messages": new, "fields": fields or {}}]):
            self._must_occur(name, KEPT, content=part)

    def bring_from(self, before: UnopenedWorld) -> None:
        """The connections are here as they were there, with what was decided on them and what is in them."""
        for name, held in [] if (app := before.app()) is None else app.components():
            own = held.content()
            if "declared" not in own or name in self.names():
                continue
            admitted = {PEOPLE: [{"name": one.partition(":")[2]} | row for one, row in own["admitted"][PEOPLE].items()], GROUPS: [{"group": one} | row for one, row in own["admitted"][GROUPS].items()]}
            self._must_occur(APP, ADOPTED, content={part: own[part] for part in (
                "what", "title", "settings", "declared", "connected_by", CONSENTING, "state", "account", "rules", "requests", "last_request", "time", "since", "news", "last_news", "reason")} | {
                "name": name, "admission": {part: own["admission"][part] for part in (PEOPLE, GROUPS)}, "admitted": admitted})
            self._bring_things(name, held, [])

    def _bring_things(self, name: str, held: Kept, layers: list[dict[str, Any]]) -> None:
        for step, thing in held.components():
            if ":" not in step:
                continue
            own = thing.content()
            here = [*layers, {"kind": own["kind"], "id": own["id"], "name": own["name"]}]
            events = {number: event for event, number in own.get("events", ())}
            messages = []
            for number, message in thing.numbered():
                said = as_it_was(message, events.get(number))
                messages.append(said | {"state": NOT_SENT, "reason": INTERRUPTED} if said["state"] == WAITING else said)
            fields = {part: own[part] for part in ("state", "news", "last_news", "wrote", "result") if part in own}
            where = {"person": own["participant"]} if PEOPLE in (own.get("whose") or {}) else {"group": own["whose"][GROUPS]} if own.get("whose") else {}
            self._keep(name, {"in": here} | where, messages, fields)
            self._bring_things(name, thing, here)


def _participant_in(platform: str, name: str) -> dict[str, str]:
    from urllib.parse import unquote

    return {"platform": platform, "account": unquote(name.partition(":")[2])}


def _shortened(result: Any) -> Any:
    """A result as one value of the world can hold it."""
    from harness_agent.world.programs import copied, shortened, size_of

    try:
        return copied(result) if size_of(result) < VALUE_SIZE // 2 else shortened(result)
    except (ValueError, RecursionError):
        return str(result)[:100_000]


