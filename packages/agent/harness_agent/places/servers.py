"""A server of tools, which speaks the Model Context Protocol, connected for an identity: a place like the space of a package (places.py), so what its object in the world is told is the
same (`harness_agent.app.connected`). The server itself, where it is and what it needs, is one of those of the host (`harness mcp`).

What it says of itself is the declaration: its tools are programs, `resource` gets one of its resources, which is a thing of its own then, and `prompt` one of its prompts. A resource or a prompt that changed
is told as news. It says of no participant, so nobody comes in by it. That a tool says it only reads counts for nothing: the server says that itself.

What it asks of this side, to have a model write something or somebody answer, is refused by the session (`harness.services.mcp`)."""
import threading
from pathlib import Path

from harness.sdk import McpError, McpSessionGone, Problem, connectors

from harness_agent.places.channels import taken
from harness_agent.places.places import RETRY_MAX, RETRY_SECONDS, Place
from harness_agent.world.parameters import ANY_TEXT, A_TEXT, named

TOOL = "tool."
OWN = {  # what a server can do besides its tools, by the capability it says it has: the verb, the method, what it takes
    "resources": {"server.resources": ("resources/list", "The resources that the server has.", {}),
                  "server.resource": ("resources/read", "Get one of them.", {"uri": {"required": True, "about": "text: the uri of the resource", "schema": A_TEXT | {"format": "uri"}}})},
    "prompts": {"server.prompts": ("prompts/list", "The prompts that the server has.", {}),
                "server.prompt": ("prompts/get", "Get one of them.", {"name": {"required": True, "about": "text", "schema": A_TEXT}, "arguments": {"required": False, "about": "named texts", "schema": named(ANY_TEXT)}})}}


class ServerPlace(Place):
    def __init__(self, row, tell, *, folder=None, client=None, retry=RETRY_SECONDS):
        super().__init__(row, tell)
        self._made = client or (lambda: connectors.mcp_client(row["server"], log=Path(folder or ".") / "logs" / f"place-{self.id}.log"))
        self._client, self._tools, self._stop, self._wait = None, [], threading.Event(), retry
        self._told = None

    def start(self) -> None:
        threading.Thread(target=self._connect, name=f"place-{self.id}", daemon=True).start()

    def _connect(self) -> None:
        while not self._stop.is_set():
            client = None
            try:
                client = self._made()
                tools = client.tools()
                client.on_notification = self._notified
                self._client, self._tools = client, tools
                if self._stop.is_set():
                    client.stop()
                    return
                self.online, self._told = True, None
                self.tell(self.id, {"type": "place.online", "source": "place", "data": {"online": True, "user": str((client.server.get("serverInfo") or {}).get("name") or "") or None}})
                return
            except Exception as error:  # noqa: BLE001  whatever keeps it from being there is the reason
                if client is not None:
                    client.stop()
                refused = isinstance(error, Problem) and error.code == "mcp_signin" or "HTTP 401" in str(error) or "HTTP 403" in str(error)
                reason = f"{error.reason}: {error.fix}" if isinstance(error, Problem) and error.fix else " ".join(str(error).split())[:400]
                if reason != self._told:
                    self._told = reason
                    self.tell(self.id, {"type": "place.offline", "source": "place", "data": {"reason": reason, **({"login": False} if refused else {})}})
            if self._stop.wait(self._wait):
                return
            self._wait = min(self._wait * 2, RETRY_MAX)

    def _notified(self, method, params) -> None:
        if method == "notifications/tools/list_changed":
            try:
                self._tools = self._client.tools()
            except (McpError, McpSessionGone, OSError):
                return
            self.tell(self.id, {"type": "place.declared", "source": "place", "data": {}})
        elif method in ("notifications/resources/updated", "notifications/resources/list_changed", "notifications/prompts/list_changed"):
            what = method.removeprefix("notifications/")
            self.tell(self.id, {"type": "place.news", "source": "place", "data": {"text": f"{what} {params['uri']}" if params.get("uri") else what, **({"url": params["uri"]} if params.get("uri") else {})}})

    def declaration(self) -> dict:
        """What the object of the connection is told that there is."""
        server = self._client.server if self._client is not None else {}
        programs = {one["name"]: {"verb": TOOL + one["name"], "effect": "change", "about": str(one.get("description") or one.get("title") or ""), "takes": taken(one.get("inputSchema"))}
                    for one in self._tools if isinstance(one, dict) and one.get("name")}
        for capability, verbs in OWN.items():
            for verb, (_, line, takes) in verbs.items() if capability in (server.get("capabilities") or {}) else ():
                name = verb.partition(".")[2]
                programs[name if name not in programs else verb.replace(".", "_")] = {"verb": verb, "effect": "read", "about": line, "takes": takes} | ({"gives": "resource"} if name == "resource" else {})
        return {"things": {"resource": {"in": None}}, "programs": {"": programs}} | ({"description": str(server["instructions"])} if server.get("instructions") else {})

    def act(self, verb, args=None, object=None) -> dict:
        client = self._client
        if client is None or not self.online:
            return {"end": "refused", "reason": {"code": "closed", "text": f"the server is not connected: {self._told or 'it is being connected'}"}}
        try:
            if verb.startswith(TOOL):
                return _outcome(client.call_result(verb.removeprefix(TOOL), args or {}))
            method = next(how[0] for verbs in OWN.values() for name, how in verbs.items() if name == verb)
            found = client.request(method, args or {})
            return {"end": "done", "result": _contents(found) if verb == "server.resource" else found}
        except (McpError, McpSessionGone, OSError) as error:
            return {"end": "failed", "reason": {"code": "server", "text": " ".join(str(error).split())[:1000] or type(error).__name__}}

    def close(self) -> None:
        self._stop.set()
        client, self._client = self._client, None
        if client is not None:
            client.stop()
        super().close()


def _outcome(result) -> dict:
    content = [one for one in result.get("content") or () if isinstance(one, dict)]
    if result.get("isError"):
        return {"end": "failed", "reason": {"code": "tool", "text": "\n".join(str(one["text"]) for one in content if one.get("type") == "text") or "the tool failed"}}
    if result.get("structuredContent") is None:
        return {"end": "done", "result": content}
    others = [one for one in content if one.get("type") != "text"]
    return {"end": "done", "result": {"structured": result["structuredContent"]} | ({"content": others} if others else {})}


def _contents(result) -> list:
    return [{"type": "resource", "resource": one} for one in result.get("contents") or () if isinstance(one, dict)]
