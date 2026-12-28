"""Standard-library Discord REST API client and safe 2,000-character message chunker."""

from __future__ import annotations

import asyncio
from http.client import HTTPException
import json
import re
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from agent_space.space import Failed, Refused, Uncertain
from harness.sdk import space_media as media

DEFAULT_API_BASE = "https://discord.com/api/v10"
TIMEOUT = 20.0
MAX_MESSAGE_LEN = 2000
_FENCE_RE = re.compile(r"^```([^\n]*)$")


def normalize_api_base(api_base: str | None) -> str:
    """Validate and normalize a Discord REST API base URL."""
    base = (api_base or DEFAULT_API_BASE).strip().rstrip("/")
    if not (base.startswith("https://") or base.startswith("http://")):
        raise ValueError("api_base must start with https:// or http://")
    return base


def normalize_gateway_url(gateway_url: str | None) -> str:
    """Validate and normalize an optional Discord Gateway WebSocket URL."""
    url = (gateway_url or "").strip()
    if not url:
        return ""
    if not (url.startswith("wss://") or url.startswith("ws://")):
        raise ValueError("gateway_url must start with wss:// or ws://")
    return url


def chunk_message(text: str, limit: int = MAX_MESSAGE_LEN) -> list[str]:
    """Split text into chunks of at most `limit` characters without breaking fenced code blocks."""
    if limit < 20:
        raise ValueError("limit must be at least 20")
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    remaining = text
    open_fence: str | None = None

    while remaining:
        prefix = f"```{open_fence}\n" if open_fence is not None else ""
        budget = limit - len(prefix) - 4  # reserve "\n```" in case a fence stays open
        if budget < 1:
            budget = max(1, limit - len(prefix))

        if len(remaining) <= limit - len(prefix):
            piece = remaining
            remaining = ""
        else:
            window = remaining[:budget]
            split_at = window.rfind("\n")
            if split_at <= 0:
                split_at = window.rfind(" ")
            if split_at <= 0:
                split_at = budget
            piece = remaining[:split_at]
            remaining = remaining[split_at:]

        # Track fenced code block state across lines in this piece.
        fence_state = open_fence
        for line in piece.splitlines():
            match = _FENCE_RE.match(line.strip())
            if match:
                if fence_state is None:
                    fence_state = match.group(1)
                else:
                    fence_state = None

        full_piece = prefix + piece
        if fence_state is not None and remaining:
            # Inside a code block every line is content: the line break at the split is the one that closing
            # the fence here and opening it again there writes, and the empty lines around it stay.
            full_piece += "\n```"
            remaining = remaining.removeprefix("\n")
        else:
            remaining = remaining.lstrip("\n")
        chunks.append(full_piece)
        open_fence = fence_state

    return chunks


class DiscordAPI:
    """Discord REST API transport over stdlib urllib."""

    def __init__(
        self,
        token: str,
        api_base: str = DEFAULT_API_BASE,
        *,
        request_json=None,
        timeout: float = TIMEOUT,
    ):
        self.token = token.strip()
        self.api_base = normalize_api_base(api_base)
        self._request_json = request_json or self._http
        self._timeout = timeout

    def redact(self, text: str) -> str:
        """Strip the bot token from error strings."""
        if not self.token:
            return text
        return text.replace(self.token, "[redacted]").replace(quote(self.token, safe=""), "[redacted]")

    async def _http(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        timeout: float | None = None,
        file: media.File | None = None,
    ) -> Any:
        effective_timeout = self._timeout if timeout is None else timeout

        def fetch() -> Any:
            url = f"{self.api_base}/{path.lstrip('/')}"
            headers = {
                "Authorization": f"Bot {self.token}",
                "User-Agent": "DiscordBot (https://github.com/EvolvingLMMs-Lab/the-harness, 0.1.0)",
            }
            if body is not None:
                headers["Content-Type"] = "application/json"
            data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
            if file is not None:
                headers["Content-Type"], data = media.multipart({"payload_json": json.dumps(body or {})}, {"files[0]": file})
            request = Request(url, method=method, headers=headers, data=data)
            try:
                response = urlopen(request, timeout=effective_timeout)
            except HTTPError as error:
                with error:
                    raw = error.read()
                    if not raw:
                        return {"_http_error": error.code, "message": f"HTTP {error.code}"}
                    try:
                        payload = json.loads(raw.decode("utf-8"))
                    except (ValueError, UnicodeDecodeError):
                        raise OSError(self.redact(f"Discord HTTP {error.code} without JSON receipt")) from None
                    if isinstance(payload, dict):
                        payload["_http_error"] = error.code
                        return payload
                    raise OSError(self.redact(f"Discord HTTP {error.code} invalid JSON receipt"))
            with response:
                raw = response.read()
                if not raw:
                    return {}
                return json.loads(raw.decode("utf-8"))

        return await asyncio.to_thread(fetch)

    async def request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        timeout: float | None = None,
        is_send: bool = False,
        file: media.File | None = None,
    ) -> Any:
        """Execute a Discord REST API call and return parsed JSON or raise an ASP outcome."""
        if not self.token:
            raise Refused("discord.auth_failed", "HARNESS_DISCORD_TOKEN is not set")
        try:
            payload = await self._request_json(method, path, body=body, timeout=timeout, **({"file": file} if file is not None else {}))
        except (OSError, ValueError, HTTPException, TimeoutError) as error:
            detail = self.redact(str(error) or type(error).__name__)
            if is_send:
                raise Uncertain(
                    "discord.delivery_unknown",
                    f"no valid receipt from Discord: {detail}",
                    known={"handed_to_http": True},
                    unconfirmed=["delivered"],
                ) from None
            raise Failed("discord.transport", detail) from None

        if isinstance(payload, dict) and "_http_error" in payload:
            code = payload.get("code") or payload["_http_error"]
            msg = self.redact(str(payload.get("message") or f"Discord HTTP {payload['_http_error']}"))
            raise Failed("discord.api_error", msg, data={"code": code})
        return payload

    async def get_gateway_bot(self) -> str:
        """Fetch the Gateway WebSocket URL from `/gateway/bot`."""
        data = await self.request("GET", "/gateway/bot")
        url = data.get("url") if isinstance(data, dict) else None
        if not isinstance(url, str) or not url:
            raise Failed("discord.api_error", "gateway/bot response missing url")
        return url

    async def create_dm(self, recipient_id: str) -> str:
        """Open or fetch a DM channel with a user and return its channel_id."""
        data = await self.request("POST", "/users/@me/channels", body={"recipient_id": str(recipient_id)})
        cid = data.get("id") if isinstance(data, dict) else None
        if not cid:
            raise Failed("discord.api_error", "create_dm response missing channel id")
        return str(cid)

    async def send_message(
        self,
        channel_id: str,
        content: str,
        *,
        reply_to_message_id: str | None = None,
    ) -> dict[str, Any]:
        """Send a message to a Discord channel."""
        return await self._post(channel_id, {"content": content}, reply_to_message_id)

    async def send_file(self, channel_id: str, file: media.File, *, reply_to_message_id: str | None = None) -> dict[str, Any]:
        """Send a message that is a file."""
        return await self._post(channel_id, {}, reply_to_message_id, file)

    async def _post(self, channel_id: str, body: dict[str, Any], reply_to_message_id: str | None, file: media.File | None = None) -> dict[str, Any]:
        if reply_to_message_id is not None:
            body["message_reference"] = {"message_id": str(reply_to_message_id), "fail_if_not_exists": False}
        data = await self.request("POST", f"/channels/{quote(str(channel_id), safe='')}/messages",
                                  body=body, is_send=True, **({"file": file, "timeout": 120.0} if file is not None else {}))
        if not isinstance(data, dict) or not data.get("id"):
            raise Uncertain(
                "discord.delivery_unknown",
                "Discord accepted the request without a message id",
                known={"accepted": True},
                unconfirmed=["delivered"],
            )
        return data

    async def add_reaction(self, channel_id: str, message_id: str, emoji: str) -> None:
        """Add an emoji reaction to a message."""
        encoded = quote(emoji, safe="")
        await self.request(
            "PUT",
            f"/channels/{quote(str(channel_id), safe='')}/messages/{quote(str(message_id), safe='')}"
            f"/reactions/{encoded}/@me",
        )
