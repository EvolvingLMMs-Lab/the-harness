"""Shared HTTP requests, cancellation and event-stream decoding."""

import json
from http.client import HTTPConnection, HTTPSConnection
import socket
import threading
from urllib.request import HTTPHandler, HTTPSHandler, Request, build_opener, urlopen


class Preempted(BaseException):
    """The caller cancelled the request. This must bypass provider retry handling."""


class RequestCancellation:
    """Cancel the current HTTP exchange and wake a retry wait."""

    def __init__(self):
        self.event = threading.Event()
        self._lock = threading.Lock()
        self._socket = None

    def check(self):
        if self.event.is_set():
            raise Preempted()

    def bind(self, sock):
        with self._lock:
            self._socket = sock
            self.check()

    def cancel(self):
        with self._lock:
            self.event.set()
            if self._socket is not None:
                try:
                    self._socket.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass  # The exchange already closed.

    def opener(self):
        # Bind before writing the request, including when urlopen handles a proxy or redirect.
        # Closing the response from another thread can block on its buffered reader.
        cancellation = self

        class Connection:
            def connect(self):
                cancellation.check()
                super().connect()
                try:
                    cancellation.bind(self.sock)
                except Preempted:
                    self.close()
                    raise

        class HTTP(Connection, HTTPConnection):
            pass

        class HTTPS(Connection, HTTPSConnection):
            pass

        class HttpHandler(HTTPHandler):
            def http_open(self, request):
                return self.do_open(HTTP, request)

        class HttpsHandler(HTTPSHandler):
            def https_open(self, request):
                return self.do_open(HTTPS, request, context=self._context)

        return build_opener(HttpHandler(), HttpsHandler()).open


def open_url(url, body=None, headers=None, timeout=60.0, *, method=None, cancellation=None):
    """The open response (a context manager) to a request to `url`: a POST of `body` as
    JSON (no NaN; numpy values as lists), a GET without one (or explicit `method` such as
    PATCH/PUT/DELETE). urllib's HTTPError and URLError go to the caller, which says what failed."""
    data = None if body is None else json.dumps(body, allow_nan=False, default=_jsonable).encode()
    headers = {"user-agent": "the-harness", **({} if data is None else {"content-type": "application/json"}),
               **(headers or {})}
    effective_method = str(method).upper() if method else ("GET" if data is None else "POST")
    opener = urlopen if cancellation is None else cancellation.opener()
    return opener(Request(url, data=data, headers=headers, method=effective_method), timeout=timeout)


def request_json(url, method="GET", body=None, headers=None, timeout=60.0, *, cancellation=None):
    """Send an HTTP JSON request with `method` and parse the JSON response."""
    kwargs = {"method": method}
    if cancellation:
        kwargs["cancellation"] = cancellation
    with open_url(url, body, headers, timeout, **kwargs) as response:
        raw = response.read()
        return json.loads(raw) if raw else {}


def post_json(url, body, headers=None, timeout=60.0, *, cancellation=None):
    """POST `body` as JSON to `url` and return the JSON answer."""
    return request_json(url, "POST", body, headers, timeout, cancellation=cancellation)


def read_sse(lines):
    """The events of a text/event-stream as they come, as (event, data): data is the
    event's data lines joined, event its event field ("message" without one). `lines` is
    a response or any iterable of byte lines. A comment (": keep-alive") comes as (None,
    its text), so a reader hears that the stream is alive."""
    event, data = None, []
    for raw in lines:
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if not line:
            if data:
                yield event or "message", "\n".join(data)
            event, data = None, []
        elif line.startswith(":"):
            yield None, line[1:].strip()
        else:
            name, _, value = line.partition(":")
            value = value[1:] if value.startswith(" ") else value
            if name == "data":
                data.append(value)
            elif name == "event":
                event = value
    if data:
        yield event or "message", "\n".join(data)


def _jsonable(value):
    """numpy arrays and scalars (a program's positions, say) as JSON values."""
    if hasattr(value, "tolist"):
        return value.tolist()
    raise TypeError(f"{type(value).__name__} is not JSON serializable")


def redact(text, secret):
    if secret and secret in text:
        return text.replace(secret, "[redacted]")
    return text
