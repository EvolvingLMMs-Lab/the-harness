"""The environments of this computer as tools of an agent that works on its own.

An external agent (Claude Code, Codex and the others that speak ACP) runs its own turns with
its own prompt, sign-in and tools. What it lacks is the environment its conversation works in:
a browser, this computer's desktop, a project on another machine, a space. Each class here gives
one of them as a few plain functions, which the agent calls as MCP tools. Nothing starts until
the first call, and close() gives the environment back.

The environment's own safety stays where it is. A step its worker holds for the user (the real
mouse and keyboard, a sensitive control) is put to `approve(request) -> (accepted, reason)` and
sent again only after a yes. Standard library only.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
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


def _tool(function: Callable, description: str, properties: dict | None = None, required=()) -> Callable:
    """`function` as an MCP tool: its description and the schema of its arguments."""
    def call(*positional, **arguments):
        return function(*positional, **arguments)

    call._mcp_description = description
    call._mcp_schema = {"type": "object", "properties": properties or {}, "additionalProperties": False,
                        **({"required": list(required)} if required else {})}
    return call


class EnvironmentTools:
    """One environment, taken with `acquire() -> (env, release)` at the first call. `identify`:
    whose input steps these are, for a worker with a physical-input policy."""

    def __init__(self, acquire: Callable[[], tuple[Any, Callable[[], None]]], *, read_only: bool = False,
                 approve: Callable[[dict], tuple[bool, str]] | None = None, identify: dict | None = None):
        self._acquire = acquire
        self._read_only = bool(read_only)
        self._approve = approve
        self._identify = identify
        self._lock = threading.RLock()     # the lease: never held while the user is asked
        self._acting = threading.Lock()    # one step at a time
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
                if self._identify is not None and env.call("profile").get("physical"):
                    env.call("physical", op="identify", episode_id=obs.episode_id, **self._identify)
            except Exception:
                for undo in (env.close, release):
                    try:
                        undo()
                    except Exception:
                        pass
                raise
            self._env = env
            self._release = release
            self._episode_id = obs.episode_id
            self._step = int(getattr(obs, "step", 0) or 0)
            return self._env, self._episode_id

    def _ask(self, request: dict) -> None:
        """Put `request` to the user; a PermissionError when the answer is no."""
        accepted, reason = self._approve(request) if self._approve is not None else (False, "nobody is there to ask")
        if not accepted:
            raise PermissionError(f"not allowed: {reason}" if reason else "not allowed")

    def _tick(self, command: dict[str, Any]) -> dict[str, Any]:
        with self._acting:
            env, episode = self._ensure()

            def send():
                action = secrets.token_hex(8)
                sent = {"episode_id": episode, "step": self._step, "command": command,
                        "action_id": action, "execution_id": action}
                return sent, self._took(env.call("tick", **sent))

            sent, receipt = send()
            while receipt.get("executed") is False and isinstance(receipt.get("approval"), dict):
                request = receipt["approval"]
                # The worker takes a sensitive step again only as the one it refused.
                sensitive = request.get("retry") == "host_tick"
                try:
                    self._ask(request)
                except PermissionError:
                    if not sensitive:
                        env.call("physical", op="answer", episode_id=episode, id=request["id"], accept=False,
                                 remember="once")
                    raise
                if sensitive:
                    receipt = self._took(env.sensitive_approval(
                        "retry", approval_key=env.approval_key, **{**sent, "step": self._step},
                        request_id=request["id"]))
                else:
                    env.call("physical", op="answer", episode_id=episode, id=request["id"], accept=True,
                             remember="once")
                    sent, receipt = send()
            if receipt.get("executed") is False:
                reasons = (receipt.get("shield") or {}).get("reasons") or []
                said = "; ".join(str(row.get("reason") or row.get("check") or row) for row in reasons
                                 if isinstance(row, dict))
                raise ValueError(f"refused: {said or 'the step was not executed'}")
            return receipt

    def _took(self, receipt) -> dict:
        receipt = receipt if isinstance(receipt, dict) else {}
        if receipt.get("error"):
            raise RuntimeError(str(receipt["error"]))
        state = receipt.get("state") or {}
        self._step = int(state["step"]) if isinstance(state.get("step"), int) else self._step + 1
        return receipt

    def close(self) -> dict[str, Any]:
        """Give the environment back."""
        with self._lock:
            env, release = self._env, self._release
            self._env = None
            self._release = None
            self._episode_id = None
            self._step = 0
        for undo in (getattr(env, "close", None), release):
            if undo is not None:
                try:
                    undo()
                except Exception:
                    pass
        return {"ok": True, "closed": env is not None}


class ScreenTools(EnvironmentTools):
    """What every environment with a screen has: a picture, its elements and input."""

    name = "screen"
    actions = "click, set_value, select, toggle, type, key, scroll, wait"

    def look(self) -> dict[str, Any]:
        """The screen now, as an image."""
        with self._lock:
            env, ep = self._ensure()
            data = env.call("observe", episode_id=ep, cameras=["screen"])
        state = (data.get("state") if isinstance(data, dict) else None) or {}
        images = (data.get("images") if isinstance(data, dict) else None) or {}
        parsed = _parse_data_url(images.get("screen") or "")
        if parsed is None:
            raise RuntimeError("no picture of the screen is available")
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

    def elements(self, role: str | None = None, text: str | None = None, limit: int = 80) -> dict[str, Any]:
        """The controls on the screen with the ids act() takes."""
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
        to_x: int | None = None,
        to_y: int | None = None,
    ) -> dict[str, Any]:
        """One input step: an element action by id, or click/type/key/scroll/drag/wait."""
        if self._read_only:
            raise ValueError("input is off in read-only plan mode")
        act_name = str(action or "click").strip().lower()
        if id:
            cmd: dict[str, Any] = {"type": "act", "element": str(id), "action": act_name}
            if value is not None:
                cmd["value"] = value
        elif act_name == "click":
            if x is None or y is None:
                raise ValueError("click requires either element id or (x, y) coordinates")
            cmd = {"type": "click", "x": int(x), "y": int(y), "button": "left", "count": 1}
        elif act_name == "drag":
            if None in (x, y, to_x, to_y):
                raise ValueError("drag requires (x, y) and (to_x, to_y)")
            cmd = {"type": "drag", "x": int(x), "y": int(y), "to_x": int(to_x), "to_y": int(to_y)}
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
            raise ValueError(f"unsupported action without element id: {act_name!r}")
        receipt = self._tick(cmd)
        state = receipt.get("state") if isinstance(receipt, dict) else {}
        state = state if isinstance(state, dict) else {}
        return {
            "ok": True,
            "action": act_name,
            "url": str(state.get("url") or ""),
            "title": str(state.get("active_window") or ""),
        }

    def tools(self) -> dict[str, Callable]:
        """{name: function} as HostToolServer and TaskRun take them."""
        text, number = {"type": "string"}, {"type": "integer"}
        out = {
            "look": _tool(self.look, f"A screenshot of the {self.name}."),
            "elements": _tool(self.elements, f"The controls in the {self.name}, with the ids {self.namespace}__act takes.",
                              {"role": {**text, "description": "Only this role, e.g. button, link, textbox."},
                               "text": {**text, "description": "Only elements whose name or value contains this."},
                               "limit": number}),
            "close": _tool(self.close, f"Give the {self.name} back."),
        }
        if not self._read_only:
            out["act"] = _tool(
                self.act, f"One input step in the {self.name}: an element by id, or a point of the screenshot.",
                {"action": {**text, "description": self.actions},
                 "id": {**text, "description": f"An id of {self.namespace}__elements."},
                 "value": {**text, "description": "Text for set_value, select or type."},
                 "x": number, "y": number,
                 "keys": {"type": "array", "items": text, "description": "Keys pressed together, for key."},
                 "direction": {**text, "description": "up, down, left or right, for scroll."},
                 "amount": {**number, "description": "Scroll ticks, or milliseconds for wait."},
                 **self.more_input})
        return out


class BrowserTools(ScreenTools):
    """A background browser."""

    namespace = "browser"
    name = "background browser"
    more_input: dict = {}

    def __init__(self, acquire, *, on_preview: Callable[[dict[str, Any]], Any] | None = None, **options):
        super().__init__(acquire, **options)
        self._on_preview = on_preview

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

    def read(self, offset: int = 0, limit: int = 12000) -> dict[str, Any]:
        """Read visible text and links from the current page in the background browser."""
        with self._lock:
            env, ep = self._ensure()
            res = env.call("page_text", episode_id=ep, offset=max(0, int(offset or 0)), limit=max(1, min(int(limit or 12000), 40000)))
        return dict(res) if isinstance(res, dict) else {"text": str(res or "")}

    def tools(self) -> dict[str, Callable]:
        return {
            "open": _tool(self.open, "Open an http(s) URL in the background browser.",
                          {"url": {"type": "string"},
                           "preview": {"type": "boolean", "description": "Also show it in the app's side panel."}},
                          ("url",)),
            "read": _tool(self.read, "The visible text and links of the page in the background browser.",
                          {"offset": {"type": "integer"}, "limit": {"type": "integer"}}),
            **super().tools(),
        }


class DesktopTools(ScreenTools):
    """The desktop and the applications of this computer, or a display of its own."""

    namespace = "desktop"
    name = "desktop"
    actions = ScreenTools.actions + ", drag"
    more_input = {"to_x": {"type": "integer"}, "to_y": {"type": "integer"}}

    def windows(self) -> dict[str, Any]:
        with self._lock:
            env, episode = self._ensure()
            return dict(env.call("windows", episode_id=episode))

    def use_window(self, window: str) -> dict[str, Any]:
        return {"ok": True, "state": self._tick({"type": "use_window", "window": str(window)}).get("state")}

    def launch(self, app: str, args: list[str] | None = None) -> dict[str, Any]:
        return {"ok": True, "state": self._tick({"type": "launch", "app": str(app), "args": list(args or ())}).get("state")}

    def tools(self) -> dict[str, Callable]:
        out = {"windows": _tool(self.windows, "The open windows with their ids."), **super().tools()}
        if not self._read_only:
            out["use_window"] = _tool(self.use_window, "Work in this window from now on.",
                                      {"window": {"type": "string", "description": "An id of desktop__windows."}},
                                      ("window",))
            out["launch"] = _tool(self.launch, "Start an application and work in its window.",
                                  {"app": {"type": "string"}, "args": {"type": "array", "items": {"type": "string"}}},
                                  ("app",))
        return out


# A foreground command is waited for this long (the tool bridge ends a call after 300 s).
WAIT_SECONDS = 240


class RemoteTools(EnvironmentTools):
    """A project folder on another machine, over SSH."""

    namespace = "remote"

    def run(self, command: str, cwd: str = ".", timeout: int = 600) -> dict[str, Any]:
        self._ask({"kind": "execute", "title": "Run shell command", "input": {"command": command, "cwd": cwd}})
        result = self._tick({"type": "start", "command": command, "cwd": cwd,
                             "timeout": max(1, min(int(timeout), 3600))})["result"]
        waited = time.monotonic() + min(int(timeout), WAIT_SECONDS)
        while result.get("process_id") and not result.get("ready") and time.monotonic() < waited:
            time.sleep(0.2)
            result = self._of("process", result["process_id"])
        return self._with_output(result)

    def _of(self, call: str, process_id: str) -> dict[str, Any]:
        with self._acting:
            env, episode = self._ensure()
            return {**env.call(call, episode_id=episode, process_id=process_id), "process_id": process_id}

    def _with_output(self, result: dict) -> dict[str, Any]:
        if not result.get("process_id"):
            return dict(result)
        return {**result, "output": self._tick({"type": "output", "process_id": result["process_id"]})["result"]}

    def process(self, process_id: str, cancel: bool = False) -> dict[str, Any]:
        if cancel:
            self._of("cancel", process_id)
        return self._with_output(self._of("process", process_id))

    def read(self, path: str, offset: int = 0, limit: int = 48000) -> dict[str, Any]:
        self._ask({"kind": "read", "title": f"Read {path}", "input": {"path": path}})
        return dict(self._tick({"type": "read", "path": path, "offset": int(offset), "limit": int(limit)})["result"])

    def write(self, path: str, text: str, expected: str | None = None) -> dict[str, Any]:
        self._ask({"kind": "edit", "title": f"Write {path}", "input": {"path": path}})
        return dict(self._tick({"type": "write", "path": path, "text": text, "expected": expected})["result"])

    def tools(self) -> dict[str, Callable]:
        text, number = {"type": "string"}, {"type": "integer"}
        out = {"read": _tool(self.read, "Read a text file of the remote project, with its sha256.",
                             {"path": text, "offset": number, "limit": number}, ("path",))}
        if not self._read_only:
            out["run"] = _tool(self.run, "Run a shell command on the remote machine. One that takes longer than "
                                         f"{WAIT_SECONDS} s goes on; remote__process follows it.",
                               {"command": text, "cwd": text, "timeout": {**number, "description": "Seconds."}},
                               ("command",))
            out["process"] = _tool(self.process, "The status and output of a remote command, or cancel it.",
                                   {"process_id": text, "cancel": {"type": "boolean"}}, ("process_id",))
            out["write"] = _tool(self.write, "Write a text file of the remote project.",
                                 {"path": text, "text": text,
                                  "expected": {**text, "description": "The file's sha256 from remote__read; "
                                                                      "leave out for a new file."}},
                                 ("path", "text"))
        return out


class SpaceTools(EnvironmentTools):
    """A space entered by its address, acted in through its vocabulary."""

    namespace = "space"

    def look(self) -> dict[str, Any]:
        with self._lock:
            env, _ = self._ensure()
            return {"seen": env.participant.observe(["text"], timeout=env.timeout), "verbs": env.verbs()}

    def act(self, verb: str, args: dict | None = None, object: str | None = None) -> Any:
        self._ask({"kind": verb.rsplit(".", 1)[-1], "title": verb, "target": object or "", "input": dict(args or {})})
        with self._acting:
            env, _ = self._ensure()
            return env.act(verb, dict(args or {}), object=object)

    def tools(self) -> dict[str, Callable]:
        out = {"look": _tool(self.look, "What is in the space now, and its verbs.")}
        if not self._read_only:
            out["act"] = _tool(self.act, "One action in the space.",
                               {"verb": {"type": "string", "description": "A verb of space__look."},
                                "args": {"type": "object"},
                                "object": {"type": "string", "description": "The thing it is done to."}}, ("verb",))
        return out
