"""Lazy-acquired background browser bridge for resident & ACP conversations.

Exposes the minimal `browser__*` host-tool set backed by Harness's native `packages/browser`
worker pool (shared Chrome pool, `BrowserShield`, `max_side`, `locale`). Nothing starts until
the agent invokes a browser tool; the lease is released automatically on `close()` or session
hibernation. Standard library only.
"""

from __future__ import annotations

import json
import threading
from typing import Any, Callable
from urllib.parse import urlsplit


def validate_http_url(raw_url: str) -> str:
    """Validate an http(s) URL (matching BrowserShield's URL check)."""
    url = str(raw_url or "").strip()
    try:
        target = urlsplit(url) if 0 < len(url) <= 8192 else None
        valid = (
            target is not None
            and target.scheme in ("http", "https")
            and bool(target.hostname)
            and target.username is None
            and target.password is None
            and not any(ch.isspace() or ord(ch) < 32 for ch in url)
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("browser requires a valid http(s) URL (at most 8192 characters, no credentials)")
    return url


def _parse_data_url(url: str) -> tuple[str, str] | None:
    """Split a `data:<mime>;base64,<payload>` URL into `(mime, base64_data)`."""
    if not isinstance(url, str) or not url.startswith("data:") or ";base64," not in url:
        return None
    header, b64 = url.split(";base64,", 1)
    mime = header[5:].strip().lower()
    if not mime or not b64:
        return None
    return mime, b64


class BrowserBridge:
    """Per-session lazy bridge to a Harness background browser environment."""

    def __init__(
        self,
        acquire: Callable[[], tuple[Any, Callable[[], None]]],
        *,
        on_preview: Callable[[dict[str, Any]], Any] | None = None,
        read_only: bool = False,
    ):
        self._acquire = acquire
        self._on_preview = on_preview
        self._read_only = bool(read_only)
        self._lock = threading.RLock()
        self._env: Any = None
        self._release: Callable[[], None] | None = None
        self._episode_id: str | None = None
        self._step: int = 0

    @property
    def active(self) -> bool:
        with self._lock:
            return self._env is not None

    def _ensure(self):
        with self._lock:
            if self._env is not None and self._episode_id is not None:
                return self._env, self._episode_id
            env, release = self._acquire()
            try:
                obs = env.reset("free", 0)
            except Exception:
                try:
                    env.close()
                except Exception:
                    pass
                try:
                    release()
                except Exception:
                    pass
                raise
            self._env = env
            self._release = release
            self._episode_id = obs.episode_id
            self._step = int(getattr(obs, "step", 0) or 0)
            return self._env, self._episode_id

    def _tick(self, command: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            env, ep = self._ensure()
            receipt = env.call("tick", episode_id=ep, step=self._step, command=command)
            if isinstance(receipt, dict):
                if receipt.get("rejected"):
                    reason = receipt.get("reason") or receipt.get("rejected")
                    raise ValueError(f"browser action rejected: {reason}")
                if receipt.get("error"):
                    raise RuntimeError(str(receipt["error"]))
                state = receipt.get("state") or {}
                if isinstance(state, dict) and isinstance(state.get("step"), int):
                    self._step = int(state["step"])
                else:
                    self._step += 1
                return receipt
            self._step += 1
            return {"state": {}}

    def open(self, url: str, preview: bool = False) -> dict[str, Any]:
        """Open an http(s) URL in the isolated background browser. Set preview=True to also show it in the app side panel."""
        clean_url = validate_http_url(url)
        receipt = self._tick({"type": "navigate", "url": clean_url})
        state = receipt.get("state") if isinstance(receipt, dict) else {}
        state = state if isinstance(state, dict) else {}
        cur_url = str(state.get("url") or clean_url)
        title = str(state.get("active_window") or "").strip()
        if preview and callable(self._on_preview):
            try:
                self._on_preview({"url": cur_url, "title": title})
            except Exception:
                pass
        return {
            "ok": True,
            "url": cur_url,
            "title": title,
            "screen": state.get("screen"),
            "preview_opened": bool(preview and callable(self._on_preview)),
        }

    def look(self) -> dict[str, Any]:
        """Capture the current background browser viewport screenshot and return it as a multimodal image."""
        with self._lock:
            env, ep = self._ensure()
            data = env.call("observe", episode_id=ep, cameras=["screen"])
        state = (data.get("state") if isinstance(data, dict) else None) or {}
        images = (data.get("images") if isinstance(data, dict) else None) or {}
        parsed = _parse_data_url(images.get("screen") or "")
        if parsed is None:
            raise RuntimeError("browser screenshot unavailable")
        mime, b64 = parsed
        meta = {
            "ok": True,
            "url": str(state.get("url") or ""),
            "title": str(state.get("active_window") or ""),
            "screen": state.get("screen"),
        }
        return {
            **meta,
            "_mcp_content": [
                {"type": "text", "text": json.dumps(meta, ensure_ascii=False)},
                {"type": "image", "data": b64, "mimeType": mime},
            ],
        }

    def read(self, offset: int = 0, limit: int = 12000) -> dict[str, Any]:
        """Read visible text and links from the current page in the background browser."""
        with self._lock:
            env, ep = self._ensure()
            res = env.call("page_text", episode_id=ep, offset=max(0, int(offset or 0)), limit=max(1, min(int(limit or 12000), 40000)))
        return dict(res) if isinstance(res, dict) else {"text": str(res or "")}

    def elements(self, role: str | None = None, text: str | None = None, limit: int = 80) -> dict[str, Any]:
        """List interactive DOM controls on the current page with stable element IDs for browser__act."""
        with self._lock:
            env, ep = self._ensure()
            lim = max(1, min(int(limit or 80), 200))
            res = env.call("elements", episode_id=ep, window=None, role=role or None, text=text or None, limit=lim)
        if not isinstance(res, dict):
            return {"elements": [], "outline": "", "more": 0}
        return {
            "outline": res.get("outline") or "",
            "more": int(res.get("more") or 0),
            "elements": list(res.get("elements") or [])[:lim],
        }

    def act(
        self,
        action: str = "click",
        id: str | None = None,
        value: str | None = None,
        x: int | None = None,
        y: int | None = None,
        keys: list[str] | None = None,
        direction: str | None = None,
        amount: int | None = None,
    ) -> dict[str, Any]:
        """Interact with the current page: DOM element action by id, or click/type/key/scroll/wait."""
        if self._read_only:
            raise ValueError("browser__act is disabled in read-only plan mode")
        act_name = str(action or "click").strip().lower()
        if id:
            cmd: dict[str, Any] = {"type": "act", "element": str(id), "action": act_name}
            if value is not None:
                cmd["value"] = value
        elif act_name == "click":
            if x is None or y is None:
                raise ValueError("click requires either element id or (x, y) coordinates")
            cmd = {"type": "click", "x": int(x), "y": int(y), "button": "left", "count": 1}
        elif act_name == "type":
            if value is None:
                raise ValueError("type requires value")
            cmd = {"type": "type", "text": str(value)}
        elif act_name == "key":
            if not keys:
                raise ValueError("key requires a non-empty keys list")
            cmd = {"type": "key", "keys": [str(k) for k in keys]}
        elif act_name == "scroll":
            cmd = {"type": "scroll", "direction": str(direction or "down"), "amount": int(amount or 5)}
            if x is not None and y is not None:
                cmd["x"], cmd["y"] = int(x), int(y)
        elif act_name == "wait":
            cmd = {"type": "wait", "ms": max(50, min(int(amount or 500), 10000))}
        else:
            raise ValueError(f"unsupported browser action without element id: {act_name!r}")
        receipt = self._tick(cmd)
        state = receipt.get("state") if isinstance(receipt, dict) else {}
        state = state if isinstance(state, dict) else {}
        return {
            "ok": True,
            "action": act_name,
            "url": str(state.get("url") or ""),
            "title": str(state.get("active_window") or ""),
        }

    def close(self) -> dict[str, Any]:
        """Close and release this conversation's background browser lease."""
        with self._lock:
            env, release = self._env, self._release
            self._env = None
            self._release = None
            self._episode_id = None
            self._step = 0
        if env is not None:
            try:
                env.close()
            except Exception:
                pass
        if release is not None:
            try:
                release()
            except Exception:
                pass
        return {"ok": True, "closed": env is not None}

    def tools(self) -> dict[str, Callable]:
        """Return the compact `browser` host-tool mapping ready for `HostToolServer` / `TaskRun`."""
        def _open(url: str, preview: bool = False):
            return self.open(url=url, preview=bool(preview))

        _open._mcp_description = (
            "Open an http(s) URL in the isolated background browser. Set preview=True to also show it in the app side panel."
        )
        _open._mcp_schema = {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Valid http:// or https:// URL."},
                "preview": {"type": "boolean", "description": "Also open in the app's side-panel browser preview."},
            },
            "required": ["url"],
            "additionalProperties": False,
        }

        def _look():
            return self.look()

        _look._mcp_description = "Capture a screenshot of the current background browser viewport and return it as an image."
        _look._mcp_schema = {"type": "object", "properties": {}, "additionalProperties": False}

        def _read(offset: int = 0, limit: int = 12000):
            return self.read(offset=offset, limit=limit)

        _read._mcp_description = "Read visible text and links from the current page in the background browser."
        _read._mcp_schema = {
            "type": "object",
            "properties": {
                "offset": {"type": "integer", "description": "Character offset for pagination."},
                "limit": {"type": "integer", "description": "Max characters to return (default 12000)."},
            },
            "additionalProperties": False,
        }

        def _elements(role: str | None = None, text: str | None = None, limit: int = 80):
            return self.elements(role=role, text=text, limit=limit)

        _elements._mcp_description = "List interactive DOM elements on the current page with IDs for browser__act."
        _elements._mcp_schema = {
            "type": "object",
            "properties": {
                "role": {"type": "string", "description": "Optional ARIA role filter (e.g. button, link, textbox)."},
                "text": {"type": "string", "description": "Optional substring filter on element name/value."},
                "limit": {"type": "integer", "description": "Max elements to return (default 80)."},
            },
            "additionalProperties": False,
        }

        def _act(
            action: str = "click",
            id: str | None = None,
            value: str | None = None,
            x: int | None = None,
            y: int | None = None,
            keys: list[str] | None = None,
            direction: str | None = None,
            amount: int | None = None,
        ):
            return self.act(action=action, id=id, value=value, x=x, y=y, keys=keys, direction=direction, amount=amount)

        _act._mcp_description = (
            "Interact with the current page via DOM element id (click/set_value/select/toggle) or click/type/key/scroll/wait."
        )
        _act._mcp_schema = {
            "type": "object",
            "properties": {
                "action": {"type": "string", "description": "Action: click, set_value, select, toggle, type, key, scroll, wait."},
                "id": {"type": "string", "description": "Element ID from browser__elements."},
                "value": {"type": "string", "description": "Text/value for set_value, select, or type."},
                "x": {"type": "integer", "description": "X coordinate for click/scroll."},
                "y": {"type": "integer", "description": "Y coordinate for click/scroll."},
                "keys": {"type": "array", "items": {"type": "string"}, "description": "Key sequence for action='key'."},
                "direction": {"type": "string", "description": "Scroll direction: up, down, left, right."},
                "amount": {"type": "integer", "description": "Scroll ticks or wait milliseconds."},
            },
            "additionalProperties": False,
        }

        def _close():
            return self.close()

        _close._mcp_description = "Close and release the background browser for this conversation."
        _close._mcp_schema = {"type": "object", "properties": {}, "additionalProperties": False}

        out: dict[str, Callable] = {
            "open": _open,
            "look": _look,
            "read": _read,
            "elements": _elements,
            "close": _close,
        }
        if not self._read_only:
            out["act"] = _act
        return out
