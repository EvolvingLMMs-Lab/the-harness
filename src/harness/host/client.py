"""A conversation run elsewhere, driven from here (after OpenHands' RemoteConversation).

RemoteConversation talks to the session host (host/http.py) with the calls of a
local TaskRun (runtime/task/run.py): send_message, pause, resume, confirm,
close, and the trace records as they are written. So a script or a terminal on a
laptop drives an episode that runs where the worker and the models are, over an ssh
tunnel to the server's port. It is also how every frontend drives a session of the
session host (host/): `run` is then the session's id, or "<session>/<agent>".
"""

from http.client import IncompleteRead
import json
import time
from urllib.error import HTTPError
from urllib.parse import quote

from ..core.http import open_url, read_sse, request_json
from ..problems import Problem
from ..settings import ChoiceRequired


class RemoteError(Problem):
    """The server refused a request: its reason, and the fix and the log when it gave them."""


class HostGone(RemoteError):
    """The server stopped answering: no connection for GONE_SECONDS in a row."""


def is_auth_or_validation_error(error: BaseException) -> bool:
    """True when `error` is an explicit server refusal (400/401/403/409/410) that must
    never be swallowed into a legacy route or local-file fallback."""
    return isinstance(error, RemoteError) and getattr(error, "status", None) in (400, 401, 403, 409, 410)


# How long the records stream tries again, waiting longer each time (RETRY_SECONDS up to
# RETRY_LIMIT), before it says the server is gone.
GONE_SECONDS = 15.0
RETRY_SECONDS = 0.1
RETRY_LIMIT = 2.0


class RemoteConversation:
    """The conversation `run` on the GUI server at `url` (http://host:port), with the
    session key `token`. `status` is the last status its records reported."""

    def __init__(self, url: str, token: str, run: str, timeout: float = 60.0, session: str | None = None):
        self.url = url.rstrip("/")
        self.token = token
        self.run = run
        self.timeout = timeout
        self.status = None
        self.agent = None
        # The session the conversation is an agent of (when the server said).
        self.session = session

    @classmethod
    def start(cls, url: str, token: str, **request) -> "RemoteConversation":
        """Start a conversation on the server: experiment, task, seed, model, endpoint,
        instruction, confirmation, sets (host/http.py start_conversation)."""
        answer = _call(url.rstrip("/"), token, "/api/conversations", request, timeout=600)
        return cls(url, token, answer["run"], session=answer.get("session"))

    def describe(self) -> dict:
        """The session this conversation belongs to, as the server lists it (its status,
        what it waits for, its agents); refreshes `status`."""
        row = _get(self.url, self.token, f"/api/sessions/show?id={quote(self.run)}&lines=0", self.timeout)
        selected = row.get("selected_agent")
        if selected is None:  # Hosts from before the session details named the selected agent.
            selected = next((item["id"] for item in row["agents"] if item["run"] == self.run),
                            self.run.partition("/")[2] or "main")
        self.agent = next((item for item in row["agents"] if item["id"] == selected), None)
        self.session = row["id"]
        if self.agent is not None:
            self.status = self.agent["status"]
        return row

    def memory(self) -> list[dict]:
        """What it remembers: this run's entries (what it saw and where) and its library's,
        in one format (runtime/task/context.py rows), as every frontend shows them."""
        return _get(self.url, self.token, f"/api/library?run={quote(self.run)}", self.timeout)["entries"]

    def _post(self, route: str, **body):
        return _call(self.url, self.token, f"/api/conversations/{route}", {"run": self.run, **body}, self.timeout)

    def send_message(self, text: str, files=()) -> None:
        """A message from the user: for the model's next call while a turn runs, else it starts
        the conversation's next turn; `files`: paths it attaches."""
        self._post("message", text=text, **({"files": [str(path) for path in files]} if files else {}))

    def steer(self, text: str, files=()) -> None:
        """Redirect an active turn of an external session that supports steering."""
        self._post("steer", text=text, files=[str(path) for path in files])

    def cancel(self) -> None:
        """End the turn that runs; the conversation waits for the next message."""
        self._post("cancel")

    def set_config(self, identifier: str, value) -> dict:
        """Select an advertised session configuration value."""
        return self._post("config", id=identifier, value=value)

    def answer(self, request_id: str, content: dict | None) -> None:
        """Answer the current external form, or decline it with None."""
        self._post("answer", request_id=request_id, content=content)

    def diff(self) -> dict:
        """Review the working changes in a Git-backed external session."""
        return self._post("diff")

    def merge(self) -> dict:
        """Fast-forward the original branch to a closed session's committed work."""
        return self._post("merge")

    def discard(self) -> dict:
        """Remove a closed session's managed worktree."""
        return self._post("discard")

    def terminal_input(self, text: str) -> None:
        """Send terminal input to a session started with an interactive PTY."""
        self._post("terminal", text=text)

    def terminal_resize(self, columns: int, rows: int) -> None:
        """Match a hosted PTY to the attached terminal's character dimensions."""
        self._post("terminal/resize", columns=columns, rows=rows)

    def handoff(self, agent: str, context: str, *, folder=None, isolation=None):
        """Start another agent with the context chosen by the user."""
        answer = self._post("handoff", agent=agent, context=context, folder=str(folder) if folder else None,
                            isolation=isolation)
        return RemoteConversation(self.url, self.token, answer["run"], self.timeout)

    def enable_agents(self) -> None:
        """Switch sub-agents on for this conversation (off unless session.agents is on): their
        calls load before its next program."""
        self._post("agents")

    def pause(self) -> None:
        """Pause at the next execution step."""
        self._post("pause")

    def resume(self) -> None:
        """Go on after a pause."""
        self._post("resume")

    def confirm(self, accept: bool, reason: str = "", remember: str | None = None,
                *, request_id: str | None = None) -> None:
        """Approve or reject the program waiting for confirmation, or the step waiting for
        physical input (remember: once, app, session, always)."""
        self._post("confirm", accept=bool(accept), reason=reason, **({"remember": remember} if remember else {}),
                   **({"request_id": request_id} if request_id else {}))

    def set_model(self, model: str | None = None, reasoning_effort: str | None = None) -> dict:
        """Another main model (an id of its provider) or reasoning effort from its next call on."""
        answer = self._post("model", **({"model": model} if model else {}),
                            **({"reasoning_effort": reasoning_effort} if reasoning_effort is not None else {}))
        return {"model": answer.get("model"), "reasoning_effort": answer.get("reasoning_effort")}

    def close(self) -> None:
        """End the conversation."""
        self._post("close")

    def records(self, after: int = -1, stop=None):
        """The trace records after seq `after`, then each new one as it is written, until
        the conversation's last record (a generator; a dropped connection is resumed; a
        turn's end is its turn_result record, after which the conversation waits). With
        `stop` (a threading.Event), it ends once the event is set, within the server's
        keep-alive interval. When the server stops answering, it tries again, waiting longer
        each time, and raises HostGone after GONE_SECONDS of failures without records or keep-alives."""
        failing, delay = None, RETRY_SECONDS
        while True:
            if stop is not None and stop.is_set():
                return
            reason = "the records stream ended before its end event"
            try:
                with open_url(
                    f"{self.url}/api/stream?run={quote(self.run)}",
                    timeout=self.timeout,
                    headers=_auth_headers(self.token, extra_headers={"Last-Event-ID": str(after)}),
                ) as response:
                    for event, data in read_sse(response):
                        if stop is not None and stop.is_set():
                            return
                        # Headers alone do not prove a working stream. Records and
                        # keep-alive comments do, including on an otherwise quiet turn.
                        if event in (None, "record", "end"):
                            failing, delay = None, RETRY_SECONDS
                        if event == "end":
                            return
                        if event == "record":
                            record = json.loads(data)
                            after = record["seq"]
                            if record["event"] == "state":
                                self.status = record["status"]
                            yield record
            except HTTPError as error:
                raise _refused(error) from None
            except (OSError, IncompleteRead) as error:  # Timeouts, truncated bodies and connection failures.
                reason = getattr(error, "reason", None) or error
            if stop is not None and stop.is_set():
                return
            now = time.monotonic()
            if failing is None:
                failing = now
            if now - failing >= GONE_SECONDS:
                raise HostGone(f"the session host at {self.url} does not answer ({reason})",
                               "the-harness host shows whether it runs; the-harness --continue goes on with this "
                               "conversation", code="host_gone") from None
            if stop is not None:
                if stop.wait(delay):
                    return
            else:
                time.sleep(delay)
            delay = min(delay * 2, RETRY_LIMIT)


def _refused(error: HTTPError, payload: dict | None = None) -> RemoteError:
    """The server's refusal as it said it: supports both §1.5 nested
    {"ok": false, "error": {"code", "message", "next_action", ...}} and legacy flat
    {"error", "fix", "code", "log"} envelopes."""
    if payload is None:
        try:
            payload = json.loads(error.read())
        except ValueError:
            payload = {}
    if not isinstance(payload, dict):
        payload = {}
    if isinstance(payload.get("error"), dict):
        nested = payload["error"]
        normalized = {
            "error": nested.get("message") or str(error),
            "code": nested.get("code") or "",
            "fix": nested.get("next_action") or payload.get("fix") or "",
            "log": payload.get("log") or "",
        }
        remote = RemoteError.of(normalized, str(error))
        remote.status = error.code
        remote.details = dict(nested)
        return remote
    remote = RemoteError.of(payload, str(error))
    remote.status = error.code
    return remote


def _auth_headers(token: str, *, bearer: bool = True, extra_headers: dict | None = None) -> dict:
    hdrs: dict[str, str] = {}
    if token:
        hdrs["X-Session-API-Key"] = token
        if bearer:
            hdrs["Authorization"] = f"Bearer {token}"
    if extra_headers:
        hdrs.update(extra_headers)
    return hdrs


def _request(
    url: str,
    token: str,
    method: str,
    path: str,
    body: dict | None = None,
    timeout: float = 60.0,
    *,
    bearer: bool = True,
    extra_headers: dict | None = None,
) -> dict:
    try:
        return request_json(
            url + path,
            method,
            body,
            _auth_headers(token, bearer=bearer, extra_headers=extra_headers),
            timeout,
        )
    except HTTPError as error:
        try:
            payload = json.loads(error.read())
        except ValueError:
            payload = {}
        finally:
            error.close()
        if error.code == 409 and isinstance(payload, dict) and isinstance(payload.get("choice_required"), dict):
            raise ChoiceRequired(payload["choice_required"]) from None
        raise _refused(error, payload) from None


def _get(
    url: str,
    token: str,
    path: str,
    timeout: float,
    *,
    extra_headers: dict | None = None,
) -> dict:
    return json.loads(_fetch(url, token, path, timeout, extra_headers=extra_headers))


def _fetch(
    url: str,
    token: str,
    path: str,
    timeout: float,
    *,
    extra_headers: dict | None = None,
) -> bytes:
    try:
        with open_url(
            url + path,
            headers=_auth_headers(token, extra_headers=extra_headers),
            timeout=timeout,
        ) as response:
            return response.read()
    except HTTPError as error:
        raise _refused(error) from None


def _call(
    url: str,
    token: str,
    path: str,
    body: dict,
    timeout: float,
    *,
    extra_headers: dict | None = None,
) -> dict:
    return _request(url, token, "POST", path, body, timeout, extra_headers=extra_headers)
