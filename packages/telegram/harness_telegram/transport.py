"""Standard-library HTTPS Bot API client for the Telegram channel."""

from __future__ import annotations

import asyncio
from http.client import HTTPException
import json
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from agent_space.space import Failed, Refused, Uncertain
from harness.sdk import space_media as media

DEFAULT_API_BASE = "https://api.telegram.org"
TIMEOUT = 20.0


def normalize_api_base(api_base: str | None) -> str:
    """Validate and normalize a Telegram Bot API base URL."""
    base = (api_base or DEFAULT_API_BASE).strip().rstrip("/")
    if not (base.startswith("https://") or base.startswith("http://")):
        raise ValueError("api_base must start with https:// or http://")
    return base


class TelegramAPI:
    """Telegram Bot API transport over stdlib urllib.

    The bot token lives only in memory on this client, is never written to
    configuration files, and is redacted from any error messages.
    """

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
        """Strip the bot token from error strings and URLs."""
        if not self.token:
            return text
        return text.replace(self.token, "[redacted]").replace(quote(self.token, safe=""), "[redacted]")

    async def _http(
        self,
        method: str,
        endpoint: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        timeout: float | None = None,
        files: dict[str, media.File] | None = None,
    ) -> Any:
        effective_timeout = self._timeout if timeout is None else timeout

        def fetch() -> Any:
            url = f"{self.api_base}/bot{self.token}/{endpoint.lstrip('/')}"
            if params:
                url += "?" + urlencode(params)
            headers = {"Content-Type": "application/json"} if body is not None else {}
            data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
            if files:
                headers["Content-Type"], data = media.multipart(body or {}, files)
            request = Request(url, method=method, headers=headers, data=data)
            try:
                response = urlopen(request, timeout=effective_timeout)
            except HTTPError as error:
                with error:
                    try:
                        payload = json.load(error)
                    except (ValueError, UnicodeError):
                        raise OSError(self.redact(f"Telegram HTTP {error.code} without a JSON receipt")) from None
                if isinstance(payload, dict) and "ok" in payload:
                    return payload
                raise OSError(self.redact(f"Telegram HTTP {error.code} without a valid receipt"))
            with response:
                return json.load(response)

        return await asyncio.to_thread(fetch)

    async def request(
        self,
        method: str,
        endpoint: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        timeout: float | None = None,
        is_send: bool = False,
        files: dict[str, media.File] | None = None,
    ) -> Any:
        """Execute a Telegram Bot API call and return `result` or raise an ASP outcome."""
        if not self.token:
            raise Refused("telegram.auth_failed", "HARNESS_TELEGRAM_TOKEN is not set")
        try:
            payload = await self._request_json(
                method,
                endpoint,
                params=params,
                body=body,
                timeout=timeout,
                **({"files": files} if files else {}),
            )
            if not isinstance(payload, dict) or not isinstance(payload.get("ok"), bool):
                raise ValueError("invalid Telegram Bot API receipt")
        except (OSError, ValueError, HTTPException, TimeoutError) as error:
            detail = self.redact(str(error) or type(error).__name__)
            if is_send:
                raise Uncertain(
                    "telegram.delivery_unknown",
                    f"no valid receipt from Telegram: {detail}",
                    known={"handed_to_http": True},
                    unconfirmed=["delivered"],
                ) from None
            raise Failed("telegram.transport", detail) from None

        if not payload["ok"]:
            code = payload.get("error_code")
            description = self.redact(str(payload.get("description") or "Telegram API rejected the request"))
            data = {"error_code": code}
            parameters = payload.get("parameters")
            wait = parameters.get("retry_after") if isinstance(parameters, dict) else None
            if isinstance(wait, (int, float)) and not isinstance(wait, bool) and wait > 0:  # flood control: how many seconds before the next request
                data["retry_after"] = wait
            raise Failed("telegram.api_error", description, data=data)
        return payload.get("result")

    async def get_me(self) -> dict[str, Any]:
        """Verify the bot token and return basic bot info."""
        result = await self.request("GET", "getMe")
        if not isinstance(result, dict) or result.get("id") is None:
            raise Failed("telegram.api_error", "getMe receipt did not include a bot id")
        return result

    async def get_updates(
        self,
        *,
        offset: int | None = None,
        timeout: int = 25,
        allowed_updates: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Long-poll for new updates from Telegram."""
        body: dict[str, Any] = {"timeout": int(timeout)}
        if offset is not None:
            body["offset"] = int(offset)
        if allowed_updates is not None:
            body["allowed_updates"] = list(allowed_updates)
        result = await self.request(
            "POST",
            "getUpdates",
            body=body,
            timeout=max(self._timeout, float(timeout) + 10.0),
        )
        if not isinstance(result, list):
            raise Failed("telegram.api_error", "getUpdates receipt was not a list")
        return [item for item in result if isinstance(item, dict)]

    async def send_message(
        self,
        chat_id: int | str,
        text: str,
        *,
        reply_to_message_id: int | None = None,
    ) -> dict[str, Any]:
        """Send a text message to a Telegram chat."""
        body: dict[str, Any] = {"chat_id": chat_id, "text": text}
        if reply_to_message_id is not None:
            body["reply_to_message_id"] = int(reply_to_message_id)
        return self._receipt(await self.request("POST", "sendMessage", body=body, is_send=True))

    async def send_file(self, chat_id: int | str, file: media.File, *, reply_to_message_id: int | None = None) -> dict[str, Any]:
        """Send a file: a picture, a sound and a film as such, and everything else as a document."""
        field = {"image/jpeg": "photo", "image/png": "photo", "audio/mpeg": "audio", "audio/mp4": "audio", "audio/ogg": "voice", "video/mp4": "video"}.get(file.mime_type, "document")
        body: dict[str, Any] = {"chat_id": chat_id}
        if reply_to_message_id is not None:
            body["reply_to_message_id"] = int(reply_to_message_id)
        return self._receipt(await self.request("POST", f"send{field.capitalize()}", body=body, files={field: file}, timeout=120.0, is_send=True))

    async def get_file(self, file_id: str) -> bytes:
        """What a file holds that somebody sent."""
        found = await self.request("POST", "getFile", body={"file_id": file_id})
        path = found.get("file_path") if isinstance(found, dict) else None
        if not path:
            raise Failed("telegram.api_error", "Telegram did not say where the file is")
        return await media.fetch(f"{self.api_base}/file/bot{self.token}/{quote(str(path))}")

    @staticmethod
    def _receipt(result: Any) -> dict[str, Any]:
        if not isinstance(result, dict) or result.get("message_id") is None:
            raise Uncertain(
                "telegram.delivery_unknown",
                "Telegram accepted the request without a message_id",
                known={"accepted": True},
                unconfirmed=["delivered"],
            )
        return result
