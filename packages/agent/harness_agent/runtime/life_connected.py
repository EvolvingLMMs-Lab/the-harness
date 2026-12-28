"""What is connected to an agent's world, and what is outside it: the accounts and servers that places connect (`places.places`), each with an object in the App (`harness_agent.app.connected`).

In: what a place tells is an external event for its object, as the declaration of its package says (`places.channels`): a message that a participant sent, a change of one, news of what is there, that the
account is in a group now or no longer, that it is connected or why it is not, and what there is and can be done. Nothing is left out here because of who it is from; the object decides that. Only the account's own
messages are none.

Out: a message, whatever a declared program asks for, and that something is to be connected, disconnected or removed. The accounts, their secrets and their files are here and in places.json, and never in the world.

What was connected before there were objects for it gets one once, with what its file said of who comes in, and what was said by way of it goes on there (`adopt`)."""

from __future__ import annotations

import base64
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from harness.sdk import Problem, connectors, mcp_directory
from harness_agent.world import blocks
from harness_agent.app import APP, COMPONENTS, NOT_SENT, SENT, ObjectStore, exchanged, natives
from harness_agent.app.admission import GROUPS, PEOPLE
from harness_agent.app.attachments import stored
from harness_agent.app.chat import NAME as CHAT
from harness_agent.app.connected import (ACT, CONNECT, CONNECTED, CONNECTING, DECLARED, DISCONNECT, DISCONNECTED, DONE, JOINED, NEWS, NOT_CONNECTED, NOT_JOINED, SETTINGS, STATE, WAITING,
                                         message_called, thing_name)
from harness_agent.app.consent import CONSENTING
from harness_agent.app.conversations import CHANGED, EDITED, KEPT, MESSAGE, REACTION, WITHDRAWN
from harness_agent.app.group_chat import NAME as GROUP_CHAT
from harness_agent.app.installing import ADOPTED, INSTALL, REMOVE, SAME
from harness_agent.memory.state import read
from harness_agent.places import channels, places as places_module
from harness_agent.runtime import contents
from harness_agent.runtime.life_calendar import PERSON
from harness_agent.runtime.life_chat import parts
from harness_agent.runtime.world_exchange import PLATFORM
from harness_agent.runtime.world_outside import INTERRUPTED, EVERY, Held, NotDone, Request
from harness_agent.world import Occurred, WorldError
from harness_agent.world.programs import VALUE_SIZE

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

SERVER = "mcp-"  # what installs a server of tools of this host begins with, and then its name
TO_ENTER = "waiting"  # the state, for a frontend, of what a participant connected while the world is stopped: it has no object yet
AT_MOST, WORDS_SHOWN = 5, 500  # of what somebody said who waits, and the characters of each
SIZE_SAID = "The file {name} has {size} and was left where it is."


class LifeConnected:
    SERVER, TO_ENTER = SERVER, TO_ENTER

    def __init__(self, life: Life) -> None:
        self._life = life
        self.kinds: dict[str, dict[str, Any]] = {}  # by the name of a connection: what the channel of its package declares
        self._offered: list[dict[str, Any]] | None = None
        for kind, performer, repeatable in ((MESSAGE, self._send, False), (ACT, self._act, False), (CONNECT, self._connect, True), (DISCONNECT, self._disconnect, True), (SETTINGS, self._settle, True)):
            life.register_outside(EVERY, kind, performer, repeatable=repeatable)
        life.register_outside(APP, REMOVE, self._forget)

    # What the world has.

    def names(self) -> list[str]:
        """The names of the connections."""
        with self._life._world_lock:
            return [] if self._life.world is None else list(self._app().get("connections", []))

    def _app(self) -> dict[str, Any]:
        return self._life.world.content(self._life.world.resolve(f"/{APP}"))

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

    def waiting(self) -> dict[str, dict[str, Any]]:
        """By the name of the connection: what a participant has connected while the world is stopped, which enters when it goes on. Nothing opens its place until then."""
        found = {}
        for one in self._life.entering():
            value = one["value"]
            if value.get("component") == APP and value.get("kind") == INSTALL:
                content = value.get("content") or {}
                if name := content.get("name") or str(content.get("connection") or "").rpartition("/")[2]:
                    found[name] = content | {"time": one["time"]}
        return found

    def take_back(self, name: str) -> bool:
        """A connection that waits to enter and has no object is not to be: it does not enter, and nothing of it is left outside the world. Whether there was one."""
        life = self._life
        with life._world_lock:
            if name in self.names() or name not in self.waiting():
                return False
            life.not_entering(lambda value: value.get("component") == APP and value.get("kind") == INSTALL and (value.get("content") or {}).get("name") == name)
        self._forget_place(name)
        return True

    @staticmethod
    def waits(occurred: Occurred) -> dict[str, str]:
        """For the result that a frontend is given: `waits`, why, if an event has not entered yet."""
        return {"waits": occurred.reason} if isinstance(occurred, Held) else {}

    def rows(self) -> list[dict[str, Any]]:
        """The connections as the frontends show them. One that waits to enter (`waiting`) is among them, in the state `TO_ENTER`. `asking`: who waits to be let in, `{request, name, group, said, words, time}`: how
        much was said, and the last of it, which only who decides on it is shown. `declaration`: what the package declares now, None if it is not installed."""
        life, listed = self._life, []
        waiting = self.waiting()
        found, _ = channels.kinds() if self.names() or waiting else ({}, {})
        with life._world_lock:
            there = self.names()
            for name in there:
                own, place = self.content(name), life.places.get(name)
                declaration = found.get(own["what"]) if not own["what"].startswith(SERVER) else {"name": channels.words(own["title"])}
                asking = [self.content(f"{name}/{request}") | {"request": request} for what in (PEOPLE, GROUPS) for request in own["asking"][what].values()]
                listed.append({
                    "account": name, "object": f"/{APP}/{name}", "kind": own["what"], "title": own["title"], "name": (declaration or {}).get("name") or channels.words(own["title"]),
                    "identity": life.identity.id, "state": own["state"], "reason": own.get("reason") or (None if place is None else getattr(place, "_told", None)), "since": own["since"],
                    "online": bool(getattr(place, "online", False)), "values": own["settings"], "called": own.get("account"), "speaks": bool(own["declared"].get("messages")), "admission": own["admission"],
                    "people": [{"participant": _participant_in(name, one), "name": self._title(name, one)} for one in own["admitted"][PEOPLE]],
                    "groups": [{"group": one, "hears": row.get("hears", "all"), "name": self._title(name, one)} for one, row in own["admitted"][GROUPS].items()],
                    "asking": [{"request": one["request"], "name": one["title"], "group": one.get("group"), "said": one["said"], "words": self._words(f"{name}/{one['request']}"), "time": one["time"]} for one in asking], "declaration": declaration})
        for name, one in waiting.items():
            if name in there or "what" not in one:
                continue
            title = one.get("title") or one["what"]
            declaration = found.get(one["what"]) if not one["what"].startswith(SERVER) else {"name": channels.words(title)}
            listed.append({
                "account": name, "object": f"/{APP}/{name}", "kind": one["what"], "title": title, "name": (declaration or {}).get("name") or channels.words(title), "identity": life.identity.id,
                "state": TO_ENTER, "reason": life.why_waiting(), "since": one["time"], "online": False, "values": one.get("settings") or {}, "called": None,
                "speaks": bool((one.get("declared") or {}).get("messages")), "admission": one.get("admission") or {}, "people": [], "groups": [], "asking": [], "declaration": declaration})
        return listed

    def _words(self, request: str) -> list[dict[str, Any]]:
        """The last of what was said by who waits: `{name, text}`."""
        world = self._life.world
        held = [world.content(one)["said"] for _, one in sorted(world.components(world.resolve(f"/{APP}/{request}")), key=lambda one: int(one[0].rpartition("-")[2]))][-2:]
        return [{"name": ((one["content"].get("entry") or {}).get("data") or {}).get("name") or one["sender"].get("account"), "text": blocks.text_of(one["content"])[:WORDS_SHOWN]}
                for said in held for one in said][-AT_MOST:]

    def _title(self, name: str, one: str) -> str:
        """What somebody or a group is called there, as far as it is known here."""
        for path, own in self.conversations(name):
            if one in (own.get("whose") or {}).values() or own.get("id") == one:
                return own["name"]
        return one.partition(":")[2] or one

    def conversations(self, name: str) -> Iterator[tuple[str, dict[str, Any]]]:
        """The things of a connection in which something is said, with their contents."""
        world, ahead = self._life.world, [f"/{APP}/{name}"]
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
            return [exchanged(name, STATE, content={"state": NOT_CONNECTED, "reason": str(account.get("reason") or account.get("error") or "the login is refused")})]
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
        if hasattr(place, "declaration"):
            return place.declaration()
        return channels.for_the_world(self.kinds[name], place.vocabulary())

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
        life, name, what, settings = self._life, request.value["component"], request.content["what"], request.content.get("settings") or {}
        row = next((row for row in places_module.load(life.identity) if row["id"] == name), None)
        try:
            row = self._server_row(name, what, settings, row) if what.startswith(SERVER) else self._channel_row(name, what, settings, row)
        except Problem as problem:
            raise NotDone(": ".join(filter(None, (problem.reason, problem.fix)))) from None
        places_module.put(life.identity, {part: one for part, one in row.items() if part != "disconnected"})
        self.start_again(name)
        return SENT, {}  # that it is there, or why not, is told by what is there now

    def _channel_row(self, name: str, what: str, settings: dict[str, Any], row: dict[str, Any] | None) -> dict[str, Any]:
        declaration = channels._declaration(what)
        given = {part: one for part, one in settings.items() if part in {field["id"] for field in declaration["fields"] if field["kind"] != "secret"}}
        values, _ = channels._values(declaration, given, complete=False)
        values = {field["id"]: field["default"] for field in declaration["fields"] if field["default"] not in (None, "") and field["kind"] != "secret"} | values
        kept = (row or {}).get("secrets") or {}
        if missing := channels.lacking(declaration, values, kept):
            raise NotDone(f"a participant has to give: {', '.join(missing)}")
        row = row or channels.row_of(self._life, name, declaration, values, kept)
        channels.write_config(self._life, row, values)
        return row

    def _disconnect(self, request: Request) -> tuple[str, dict[str, Any]]:
        name = request.value["component"]
        self._stop(name)
        self._cut(name)
        return SENT, {}

    def _cut(self, name: str) -> None:
        row = next((row for row in places_module.load(self._life.identity) if row["id"] == name), None)
        if row is not None and row["kind"] == "mcp":
            self._forget_server(row)
            places_module.put(self._life.identity, row | {"disconnected": True})
        else:
            channels.cut(self._life, name)

    def _forget(self, request: Request) -> tuple[str, dict[str, Any]]:
        """A connection was removed."""
        self._forget_place(request.content["name"])
        return SENT, {}

    def _forget_place(self, name: str) -> None:
        self._stop(name)
        row = next((row for row in places_module.load(self._life.identity) if row["id"] == name), None)
        if row is not None and row["kind"] == "mcp":
            self._forget_server(row)
            places_module.remove(self._life.identity, name)
        else:
            channels.forget(self._life, name)

    def _settle(self, request: Request) -> tuple[str, dict[str, Any]]:
        channels.settle(self._life, request.value["component"], request.content["settings"])
        return SENT, {}

    def start_again(self, name: str) -> None:
        self._stop(name)
        row = next(row for row in places_module.load(self._life.identity) if row["id"] == name)
        self._life._open_place(row)

    def _stop(self, name: str) -> None:
        if (place := self._life.places.pop(name, None)) is not None:
            place.close()
        self.kinds.pop(name, None)

    def opens(self, row: dict[str, Any]) -> None:
        """A place is about to be opened. What it tells is as its package declares."""
        if row.get("channel"):
            if (declared := channels.declared(row["channel"])) is not None:
                self.kinds[row["id"]] = declared
        elif row["kind"] == "mcp":
            self.kinds[row["id"]] = {"kind": "mcp", "login": {"online": None, "verb": None}, "messages": None, "notifications": None, "groups": None, "things": {"resource": {"in": None}}, "programs": {}}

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

    # Servers of tools.

    def servers(self) -> list[dict[str, Any]]:
        """The servers that can be connected: those of the host, and the ones it offers. Each with `what`, `title`, `inputs`."""
        found = [{"what": SERVER + row["name"], "title": row["title"], "about": row["target"], "inputs": []} for row in connectors.mcp_servers()]
        there = {one["what"] for one in found}
        return found + [{"what": SERVER + entry["name"], "title": entry["title"], "about": entry["about"], "about_zh": entry.get("about_zh"), "inputs": entry["inputs"]}
                        for entry in mcp_directory.entries() if SERVER + entry["name"] not in there]

    def _server(self, what: str) -> dict[str, Any]:
        found = next((one for one in self.servers() if one["what"] == what), None)
        if found is None:
            raise Problem(f"no server is called {what.removeprefix(SERVER)!r}", "the-harness mcp list shows the ones there are", code="no_mcp_server")
        return found

    def _server_row(self, name: str, what: str, settings: dict[str, Any], row: dict[str, Any] | None) -> dict[str, Any]:
        """What places.json has of a server. One that this host has not yet is added to it, if it needs nothing that only a participant has."""
        there = {one["name"] for one in connectors.mcp_servers()}
        if row is not None and row.get("server") in there:
            return row
        found, server = self._server(what), what.removeprefix(SERVER)
        added = server not in there
        if added:
            if missing := [str(one.get("label") or one["name"]) for one in found["inputs"] if not one.get("optional") and one["name"] not in settings]:
                raise NotDone(f"a participant has to give: {', '.join(missing)}")
            server = mcp_directory.install(server, values=settings)["name"]
        return {"id": name, "kind": "mcp", "title": found["title"], "server": server} | ({"added": True} if added else {})

    @staticmethod
    def _forget_server(row: dict[str, Any]) -> None:
        """The host does not keep a server that was added to it for this."""
        if row.get("added") and row["server"] in {one["name"] for one in connectors.mcp_servers()}:
            connectors.mcp_remove(row["server"])

    def add_server(self, event: Callable[..., Occurred], body: dict[str, Any]) -> dict[str, Any]:
        """The person connects a server, with the `values` of what it needs. Nothing of these enters the world."""
        again, what = body.get("account"), str(body.get("kind"))
        name = again or self.free_name(what)
        old = next((row for row in places_module.load(self._life.identity) if row["id"] == name), None)
        try:
            row = self._server_row(name, what, dict(body.get("values") or {}), old)
        except NotDone as error:
            raise Problem(str(error), "give a value for it", code="field_required") from None
        places_module.put(self._life.identity, row)
        became = event(APP, INSTALL, content={"connection": f"/{APP}/{again}"} if again else {"what": what, "name": name, "title": row["title"], "declared": {"things": {}, "programs": {}}})
        if not self.enters(became):
            if not again:
                self._forget_server(row)
                places_module.remove(self._life.identity, name)
            raise Problem(f"it was not connected: {became.reason}", code="not_entered")
        return {"account": name, "kind": what} | self.waits(became)

    # What can be installed.

    def offers(self) -> list[dict[str, Any]]:
        """The works of the showcase for what comes with the app: the channels of the packages, and the servers. None if they cannot be read now."""
        try:
            return self._works()
        except (OSError, ValueError) as error:
            self._life._world_warning(f"what can be installed is not in the showcase: {error}")
            return []

    def _works(self) -> list[dict[str, Any]]:
        works = []
        for kind, one in channels.kinds()[0].items():
            fields = one["fields"]
            works.append({"title": one["name"]["en"], "kind": "connection", "body": one["about"]["en"], "publisher": {"platform": "package", "account": one["package"]}, "installs": {
                "what": kind, "title": one["name"]["en"], "declared": channels.for_the_world(one), "needs": [field["label"]["en"] for field in fields if field["kind"] == "secret" and field["required"]],
                "settings": [{"name": field["id"], "label": field["label"]["en"], "required": field["required"]} for field in fields if field["kind"] != "secret"]}})
        for one in self.servers():
            works.append({"title": one["title"], "kind": "connection", "body": one["about"] or one["title"], "publisher": {"platform": "mcp", "account": one["what"].removeprefix(SERVER)}, "installs": {
                "what": one["what"], "title": one["title"], "declared": {}, "needs": [str(row.get("label") or row["name"]) for row in one["inputs"] if row.get("secret") and not row.get("optional")],
                "settings": [{"name": row["name"], "label": str(row.get("label") or row["name"]), "required": not row.get("optional")} for row in one["inputs"] if not row.get("secret")]}})
        return works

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

    def adopt(self) -> None:
        """What is connected and has no object gets one, and so does every platform that something was said by before, as one that is disconnected."""
        life = self._life
        names, rows = set(self.names()), {row["id"]: row for row in places_module.load(life.identity) if row.get("channel") or row["kind"] == "mcp"}
        said, waiting = self._said_before(), self.waiting()
        for name in [*rows, *(name for name in said if name not in rows)]:
            if name in names or name in waiting:  # the latter gets its object when what a participant connected enters, just after this
                continue
            row = rows.get(name) or {}
            declaration = channels.declared(row.get("channel") or name)
            content = {"name": name, "what": row.get("channel") or (SERVER + row["server"] if row.get("server") else name), "title": row.get("title") or name.title(), "settings": {part: "allowlist" if one == "off" else one for part, one in (row.get("values") or {}).items()},
                       "declared": channels.for_the_world(declaration) if declaration else _anything(), "state": CONNECTING if row and not row.get("disconnected") else DISCONNECTED, "connected_by": PERSON, CONSENTING: [PERSON],
                       "went_on": [one | {"in": self._where(declaration, one)} for one in said.get(name, ())]}
            if declaration and row:
                config = read(life.identity.directory / row["config"], {}) if row.get("config") else {}
                ways, lists = channels.before(declaration, row.get("values"), config, row.get("owner"))
                content |= {"admission": ways, "admitted": lists, "rules": _rules_before(row.get("values") or {}, declaration)}
            elif not row:
                content |= {"admission": {PEOPLE: "ask first", GROUPS: "ask first"}, "admitted": {PEOPLE: [one["person"]["account"] for one in said[name] if "person" in one], GROUPS: [
                    {"group": one["group"]} for one in said[name] if "group" in one]}}
            became = life._world_event(exchanged(APP, ADOPTED, content=content))
            if not became.entered:
                life._world_warning(f"{name} has no object in the App: {became.reason}")

    def _said_before(self) -> dict[str, list[dict[str, Any]]]:
        """By the platform: the conversations and groups of platforms that an earlier version had in the chat and the group chat."""
        from harness_agent.runtime.group_platforms import platform_of

        world, found = self._life.world, {}
        for component in (CHAT, GROUP_CHAT):
            for name, held in world.components(world.resolve(f"/{APP}/{component}")):
                own = world.content(held)
                if ":" not in name or (who := own.get("participant") or own.get("group") or {}).get("platform") in (None, PLATFORM) or component == GROUP_CHAT and platform_of(who).here:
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

    def bring_over(self, conversations: Iterable[dict[str, Any]]) -> None:
        """What was said in private by way of platforms, in files of an earlier version, comes into the objects of these."""
        for one in conversations:
            who = one["participant"]
            if who["platform"] not in self.names():
                declaration = channels.declared(who["platform"])
                became = self._life._world_event(exchanged(APP, ADOPTED, content={
                    "name": who["platform"], "what": who["platform"], "title": who["platform"].title(), "declared": channels.for_the_world(declaration) if declaration else _anything(), "state": DISCONNECTED,
                    "connected_by": PERSON, CONSENTING: [PERSON], "admission": {PEOPLE: "ask first", GROUPS: "ask first"}, "admitted": {PEOPLE: [who["account"]]}}))
                if not became.entered:
                    raise WorldError(became.reason)
            named = next((name for message in reversed(one["messages"]) if (name := ((message["content"].get("entry") or {}).get("data") or {}).get("name"))), None)
            layers = self._where(self.kinds.get(who["platform"]) or channels.declared((self.content(who["platform"]) or {}).get("what") or ""), {"person": who, "title": named})
            self._keep(who["platform"], {"in": layers, "person": who}, one["messages"])

    def _keep(self, name: str, where: dict[str, Any], messages: list[dict[str, Any]], fields: dict[str, Any] | None = None) -> None:
        path = "/".join((f"/{APP}/{name}", *map(thing_name, where["in"])))
        here = [message_called(own["content"]) or (own["time"], blocks.text_of(own["content"])) for _, own in self._life.world_chat.latest(path)]
        new = [one for one in messages if (message_called(one["content"]) or (one["time"], blocks.text_of(one["content"]))) not in here]
        for [part] in parts([where | {"messages": new, "fields": fields or {}}]):
            became = self._life._world_event(exchanged(name, KEPT, content=part))
            if not became.entered:
                raise WorldError(became.reason)

    def bring_from(self, aside: Path) -> None:
        """Create the connections of a world that was put aside in this one, with what was decided on them and what is in them."""
        if not (aside / "app.db").is_file():
            return
        store = ObjectStore(aside / "app.db", natives())
        try:
            for name, held in list(store.components(store.top)):
                own = store.content(held)
                if "declared" not in own or name in self.names():
                    continue
                admitted = {PEOPLE: [{"name": one.partition(":")[2]} | row for one, row in own["admitted"][PEOPLE].items()], GROUPS: [{"group": one} | row for one, row in own["admitted"][GROUPS].items()]}
                became = self._life._world_event(exchanged(APP, ADOPTED, content={part: own[part] for part in (
                    "what", "title", "settings", "declared", "connected_by", CONSENTING, "state", "account", "rules", "requests", "last_request", "time", "since", "news", "last_news", "reason")} | {
                    "name": name, "admission": {part: own["admission"][part] for part in (PEOPLE, GROUPS)}, "admitted": admitted}))
                if not became.entered:
                    raise WorldError(became.reason)
                self._bring_things(store, name, held, [])
        finally:
            store.close()

    def _bring_things(self, store: ObjectStore, name: str, held: str, layers: list[dict[str, Any]]) -> None:
        for step, thing in list(store.components(held)):
            if ":" not in step:
                continue
            own = store.content(thing)
            here = [*layers, {"kind": own["kind"], "id": own["id"], "name": own["name"]}]
            events = {number: event for event, number in own.get("events", ())}
            messages = []
            for number, message in sorted(((one, key) for one, key in store.components(thing) if one.isdecimal()), key=lambda one: int(one[0])):
                said = self._life.world_chat._as_it_was(store.content(message), events.get(number), dict(store.components(message)), store)
                messages.append(said | {"state": NOT_SENT, "reason": INTERRUPTED} if said["state"] == WAITING else said)
            fields = {part: own[part] for part in ("state", "news", "last_news", "wrote", "result") if part in own}
            where = {"person": own["participant"]} if PEOPLE in (own.get("whose") or {}) else {"group": own["whose"][GROUPS]} if own.get("whose") else {}
            self._keep(name, {"in": here} | where, messages, fields)
            self._bring_things(store, name, thing, here)


def _participant_in(platform: str, name: str) -> dict[str, str]:
    from urllib.parse import unquote

    return {"platform": platform, "account": unquote(name.partition(":")[2])}


def _anything() -> dict[str, Any]:
    """What there is where no package says it."""
    return {"things": {channels.THING: {"in": None}}, "programs": {}, "messages": {"send": True, "reply": True, "private": channels.PRIVATE, "kind": channels.THING}}


def _rules_before(values: dict[str, Any], declaration: dict[str, Any]) -> dict[str, str]:
    """What a setting of an earlier version said of programs, by `before` of each of them in the declaration: which value of which field lets the Agent call it."""
    found = {}
    for verb, one in declaration["programs"].items():
        if isinstance(rule := one.get("before"), dict):
            kind = next((name for name, thing in declaration["things"].items() if verb in thing["programs"]), "")
            name = verb.partition(".")[2]
            found[f"{kind}/{name}" if kind else name] = "agent" if values.get(rule["field"]) in rule["values"] else "nobody"
    return found


def _shortened(result: Any) -> Any:
    """A result as one value of the world can hold it."""
    from harness_agent.world.programs import copied, shortened, size_of

    try:
        return copied(result) if size_of(result) < VALUE_SIZE // 2 else shortened(result)
    except (ValueError, RecursionError):
        return str(result)[:100_000]


