"""Minimal declarative chat channel built on the Agent Space Protocol (ASP).

Use this module as a clean starting point for Telegram, Discord, Slack, Feishu,
or any custom chat integration. Replace `receive_inbound(...)` and `_deliver(...)`
with your target service's transport client. Hand on whatever arrives and send wherever you are
asked to: who comes in is decided by the agent's App, in the object of the account.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from typing import Any

from agent_space.space import Refused, Space
from agent_space.util import now

TEXT_PARAM = {
    "type": "object",
    "properties": {"text": {"type": "string", "minLength": 1, "maxLength": 4000}},
    "required": ["text"],
    "additionalProperties": False,
}

VOCABULARY = {
    "namespaces": {"echo": {"version": "0.1.0", "line": "Minimal starter echo channel"}},
    "types": {
        "echo.account": {"line": "Channel account status."},
        "echo.chat": {"line": "A group or direct chat in which something was said."},
        "echo.message": {"line": "A message inside a chat."},
    },
    "verbs": {
        "echo.send": {"line": "Send a message to a chat.", "object": "echo.chat", "params": TEXT_PARAM,
                      "effect": "send", "default": {"end": "refused"}, "stale": "allow"},
        "echo.reply": {"line": "Reply to a message.", "object": "echo.message", "params": TEXT_PARAM,
                       "effect": "change", "default": {"end": "refused"}, "stale": "allow"},
        "echo.groups": {"line": "List available groups.", "effect": "read",
                        "default": {"end": "done"}, "stale": "allow"},
    },
    "events": {
        "echo.online": {"line": "Channel online status changed.", "perceived": "all"},
        "echo.message": {"line": "Inbound message arrived.", "perceived": "all"},
        "echo.sent": {"line": "Outbound message sent.", "perceived": "all"},
    },
}


class EchoSpace:
    """In-memory starter channel implementing the full declarative channel contract."""

    def __init__(self, *, prefix: str = "[echo]", owner_identity: str | None = None, token: str | None = None):
        self.prefix = prefix
        self.owner_identity = owner_identity
        self.token = token
        self.groups = ["dev"]  # those the account is in on the service
        self.chats: dict[str, str] = {}
        self.messages: dict[str, dict[str, Any]] = {}
        self.sent_log: list[dict[str, Any]] = []
        self._seq = 0

        self.space = Space(
            capabilities={
                "state": "external",
                "lifetime": "lasting",
                "participants": {
                    "roles": {
                        "owner": {"line": "The host that has the account: all verbs.", "verbs": ["*"], "consent": True},
                        "member": {"line": "Agent in chats: send and reply.", "verbs": ["echo.send", "echo.reply", "echo.groups"]},
                        "guest": {"line": "Read-only observer.", "verbs": []},
                    },
                    "default_role": "member",
                    "outside": True,
                },
                "forms": ["text"],
            },
            vocabulary=VOCABULARY,
        )
        h = self.space.handlers
        h.admit = self._admit
        h.observe = self._observe
        h.verbs.update({
            "echo.send": self._send,
            "echo.reply": self._reply,
            "echo.groups": self._groups,
        })

    def _admit(self, request: dict[str, Any]) -> str:
        if request["role"] == "owner" and self.owner_identity and request.get("participant") != self.owner_identity:
            raise Refused("forbidden", "only the bound identity may take the owner role")
        return request["role"]

    def _chats(self) -> list[dict[str, Any]]:
        return [{"id": chat, "type": "echo.chat", "kind": chat.partition(":")[0], "name": name} for chat, name in sorted(self.chats.items())]

    def _observe(self, ctx) -> dict[str, Any]:
        account = {"id": "account", "type": "echo.account", "online": True, "confirmed": now()}
        things = [account, *self._chats(), *self.messages.values()]
        out: dict[str, Any] = {"structure": {"things": things}, "confirmed": account["confirmed"]}
        if "text" in ctx.forms:
            lines = [f"[{m['chat']}] {m['from']}: {m['text']}" for m in self.messages.values()]
            out["forms"] = {"text": {"media": "text/plain", "data": "\n".join(lines) or "(no messages)"}}
        return out

    def receive_inbound(self, *, chat: str, user: str, text: str, named: bool = False) -> dict[str, Any]:
        """Simulate an inbound message from the external chat platform."""
        self._seq += 1
        msg_id = f"msg:{self._seq}"
        self.chats[chat] = chat.partition(":")[2]
        record = {"id": msg_id, "type": "echo.message", "chat": chat, "from": f"echo:{user}", "name": user,
                  "text": text, "addressed": named or chat.startswith("private:"), "time": now()}
        self.messages[msg_id] = record
        self.space.emit("echo.message", {**record, "message": msg_id}, things=[msg_id, chat], source="outside")
        return record

    async def _send(self, ctx):
        chat = ctx.object or ""
        if not chat.startswith(("private:", "group:")):
            raise Refused("echo.unknown_chat", f"{chat} is not a chat")
        return self._deliver(ctx, chat, ctx.args["text"])

    async def _reply(self, ctx):
        msg = self.messages.get(ctx.object or "")
        if msg is None:
            raise Refused("echo.unknown_message", f"unknown message {ctx.object}")
        return self._deliver(ctx, msg["chat"], ctx.args["text"], reply_to=msg["id"])

    def _deliver(self, ctx, chat: str, text: str, reply_to: str | None = None) -> dict[str, Any]:
        self._seq += 1
        rendered = f"{self.prefix} {text}".strip() if self.prefix else text
        entry = {"message": f"msg:{self._seq}", "chat": chat, "text": rendered, "reply_to": reply_to}
        self.sent_log.append(entry)
        ctx.emit("echo.sent", entry, things=[chat])
        return {"result": entry}

    async def _groups(self, ctx):
        return {"result": {"groups": [{"group": group, "name": group} for group in self.groups]}}

    async def serve(self, listen: str, ready=None) -> None:
        listener = await self.space.listen(listen)
        self.space.emit("echo.online", {"online": True, "user": "echo"}, things=["account"], source="outside")
        if ready:
            ready(listener.address)
        await self.space.wait_closed()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="minimal-channel", description="Minimal ASP chat channel starter")
    parser.add_argument("--config", help="Optional account config JSON path")
    parser.add_argument("--prefix", default="[echo]", help="Prefix prepended to outgoing replies")
    parser.add_argument("--listen", default="ws://127.0.0.1:0")
    parser.add_argument("--owner", help="The identity that may take the owner role")
    args = parser.parse_args(argv)

    channel = EchoSpace(prefix=args.prefix, owner_identity=args.owner, token=os.environ.get("HARNESS_ECHO_TOKEN"))

    def ready(address: str) -> None:
        if address != "stdio":
            print(json.dumps({"space": address}), flush=True)

    asyncio.run(channel.serve(args.listen, ready))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
