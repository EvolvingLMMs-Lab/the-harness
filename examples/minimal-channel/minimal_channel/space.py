"""Minimal declarative chat channel built on the Agent Space Protocol (ASP).

Use this module as a clean starting point for Telegram, Discord, Slack, Feishu,
or any custom chat integration. Replace `receive_inbound(...)` and `_deliver(...)`
with your target service's transport client.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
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
        "echo.chat": {"line": "An entered group or direct chat."},
        "echo.message": {"line": "A message inside a chat."},
    },
    "verbs": {
        "echo.send": {"line": "Send a message to a chat.", "object": "echo.chat", "params": TEXT_PARAM,
                      "effect": "send", "default": {"end": "refused"}, "stale": "allow"},
        "echo.reply": {"line": "Reply to a message.", "object": "echo.message", "params": TEXT_PARAM,
                       "effect": "change", "default": {"end": "refused"}, "stale": "allow"},
        "echo.owner_code": {"line": "Generate a one-time owner binding code.", "effect": "change",
                            "default": {"end": "done"}, "stale": "allow"},
        "echo.pair": {"line": "Approve a pairing code.",
                      "params": {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]},
                      "effect": "change", "default": {"end": "refused"}, "stale": "allow"},
        "echo.unpair": {"line": "Revoke a paired user.",
                        "params": {"type": "object", "properties": {"user": {"type": "string"}}, "required": ["user"]},
                        "effect": "change", "default": {"end": "refused"}, "stale": "allow"},
        "echo.groups": {"line": "List available groups.", "effect": "read",
                        "default": {"end": "done"}, "stale": "allow"},
        "echo.enter_group": {"line": "Enter a group with mode mention or all.",
                             "params": {"type": "object", "properties": {
                                 "group": {"type": "string"}, "mode": {"enum": ["mention", "all"]}},
                                 "required": ["group"]},
                             "effect": "change", "default": {"end": "refused"}, "stale": "allow"},
        "echo.leave_group": {"line": "Leave a group.",
                             "params": {"type": "object", "properties": {"group": {"type": "string"}},
                                        "required": ["group"]},
                             "effect": "change", "default": {"end": "refused"}, "stale": "allow"},
    },
    "events": {
        "echo.online": {"line": "Channel online status changed.", "perceived": "all"},
        "echo.message": {"line": "Inbound message arrived.", "perceived": "all"},
        "echo.sent": {"line": "Outbound message sent.", "perceived": "all"},
        "echo.owner_bound": {"line": "Owner bound via one-time code.", "perceived": "all"},
        "echo.pairing_requested": {"line": "Stranger requested pairing.", "perceived": "all"},
        "echo.paired": {"line": "Pairing approved or revoked.", "perceived": "all"},
    },
}


class EchoSpace:
    """In-memory starter channel implementing the full declarative channel contract."""

    def __init__(self, *, prefix: str = "[echo]", owner_identity: str | None = None, token: str | None = None):
        self.prefix = prefix
        self.owner_identity = owner_identity
        self.token = token
        self.owner_user: str | None = None
        self.owner_codes: set[str] = set()
        self.pending_pairings: dict[str, str] = {}
        self.paired_users: set[str] = set()
        self.groups: dict[str, str] = {}
        self.messages: dict[str, dict[str, Any]] = {}
        self.sent_log: list[dict[str, Any]] = []
        self._seq = 0

        self.space = Space(
            capabilities={
                "state": "external",
                "lifetime": "lasting",
                "participants": {
                    "roles": {
                        "owner": {"line": "Account owner: all verbs.", "verbs": ["*"], "consent": True},
                        "member": {"line": "Agent in chats: send and reply.", "verbs": ["echo.send", "echo.reply"]},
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
            "echo.owner_code": self._owner_code,
            "echo.pair": self._pair,
            "echo.unpair": self._unpair,
            "echo.groups": self._groups,
            "echo.enter_group": self._enter_group,
            "echo.leave_group": self._leave_group,
        })

    def _admit(self, request: dict[str, Any]) -> str:
        if request["role"] == "owner" and self.owner_identity and request.get("participant") != self.owner_identity:
            raise Refused("forbidden", "only the bound identity may take the owner role")
        return request["role"]

    def _chats(self) -> list[dict[str, Any]]:
        chats = [{"id": f"group:{g}", "type": "echo.chat", "kind": "group", "group": g, "mode": mode}
                 for g, mode in sorted(self.groups.items())]
        users = ([self.owner_user] if self.owner_user else []) + sorted(self.paired_users)
        chats += [{"id": f"private:{u}", "type": "echo.chat", "kind": "private", "user": u,
                   "owner": u == self.owner_user} for u in dict.fromkeys(users)]
        return chats

    def _observe(self, ctx) -> dict[str, Any]:
        account = {"id": "account", "type": "echo.account", "online": True, "confirmed": now()}
        things = [account, *self._chats(), *self.messages.values()]
        out: dict[str, Any] = {"structure": {"things": things}, "confirmed": account["confirmed"]}
        if "text" in ctx.forms:
            lines = [f"[{m['chat']}] {m['from']}: {m['text']}" for m in self.messages.values()]
            out["forms"] = {"text": {"media": "text/plain", "data": "\n".join(lines) or "(no messages)"}}
        return out

    def receive_inbound(self, *, chat: str, user: str, text: str, named: bool = False) -> dict[str, Any] | None:
        """Simulate an inbound message from the external chat platform."""
        if chat.startswith("private:") and text.strip() in self.owner_codes:
            self.owner_codes.discard(text.strip())
            self.owner_user = user
            self.space.emit("echo.owner_bound", {"user": user}, things=[chat], source="outside")
            return None
        if chat.startswith("private:") and user != self.owner_user and user not in self.paired_users:
            code = f"PAIR-{secrets.token_hex(2).upper()}"
            self.pending_pairings[code] = user
            self.space.emit("echo.pairing_requested", {"user": user, "code": code}, things=[chat], source="outside")
            return None
        if chat.startswith("group:"):
            group = chat.split(":", 1)[1]
            if group not in self.groups:
                return None
            addressed = named or self.groups[group] == "all"
        else:
            addressed = True
        self._seq += 1
        msg_id = f"msg:{self._seq}"
        record = {"id": msg_id, "type": "echo.message", "chat": chat, "from": user,
                  "text": text, "named": named, "addressed": addressed, "time": now()}
        self.messages[msg_id] = record
        self.space.emit("echo.message", {**record, "message": msg_id, "owner": user == self.owner_user},
                        things=[msg_id, chat], source="outside")
        return record

    async def _send(self, ctx):
        chat = ctx.object or ""
        if chat not in {c["id"] for c in self._chats()}:
            raise Refused("echo.unknown_chat", f"{chat} is not an active chat")
        return self._deliver(ctx, chat, ctx.args["text"])

    async def _reply(self, ctx):
        msg = self.messages.get(ctx.object or "")
        if msg is None:
            raise Refused("echo.unknown_message", f"unknown message {ctx.object}")
        return self._deliver(ctx, msg["chat"], ctx.args["text"], reply_to=msg["id"])

    def _deliver(self, ctx, chat: str, text: str, reply_to: str | None = None) -> dict[str, Any]:
        self._seq += 1
        rendered = f"{self.prefix} {text}".strip() if self.prefix else text
        entry = {"message_id": str(self._seq), "chat": chat, "text": rendered, "reply_to": reply_to}
        self.sent_log.append(entry)
        ctx.emit("echo.sent", entry, things=[chat])
        return {"result": entry}

    async def _owner_code(self, ctx):
        code = f"OWN-{secrets.token_hex(3).upper()}"
        self.owner_codes.add(code)
        return {"result": {"code": code}}

    async def _pair(self, ctx):
        code = ctx.args["code"]
        user = self.pending_pairings.pop(code, None)
        if not user:
            raise Refused("echo.unknown_code", f"unknown pairing code {code}")
        self.paired_users.add(user)
        ctx.emit("echo.paired", {"user": user, "paired": True}, things=[f"private:{user}"])
        return {"result": {"user": user}}

    async def _unpair(self, ctx):
        user = ctx.args["user"]
        if user not in self.paired_users:
            raise Refused("echo.not_paired", f"{user} is not paired")
        self.paired_users.discard(user)
        ctx.emit("echo.paired", {"user": user, "paired": False}, things=[f"private:{user}"])
        return {"result": {"user": user}}

    async def _groups(self, ctx):
        return {"result": {"groups": [{"group": g, "mode": m} for g, m in sorted(self.groups.items())]}}

    async def _enter_group(self, ctx):
        group = ctx.args["group"]
        mode = ctx.args.get("mode", "mention")
        self.groups[group] = mode
        return {"result": {"group": group, "mode": mode}}

    async def _leave_group(self, ctx):
        group = ctx.args["group"]
        self.groups.pop(group, None)
        return {"result": {"group": group}}

    async def serve(self, listen: str, ready=None) -> None:
        listener = await self.space.listen(listen)
        self.space.emit("echo.online", {"online": True}, things=["account"], source="outside")
        if ready:
            ready(listener.address)
        await self.space.wait_closed()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="minimal-channel", description="Minimal ASP chat channel starter")
    parser.add_argument("--config", help="Optional account config JSON path")
    parser.add_argument("--prefix", default="[echo]", help="Prefix prepended to outgoing replies")
    parser.add_argument("--listen", default="ws://127.0.0.1:0")
    parser.add_argument("--owner", help="Bound owner identity key")
    args = parser.parse_args(argv)

    channel = EchoSpace(prefix=args.prefix, owner_identity=args.owner, token=os.environ.get("HARNESS_ECHO_TOKEN"))

    def ready(address: str) -> None:
        if address != "stdio":
            print(json.dumps({"space": address}), flush=True)

    asyncio.run(channel.serve(args.listen, ready))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
