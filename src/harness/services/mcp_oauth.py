"""Signing in to an MCP server that asks for it: the authorization of the Model Context
Protocol (OAuth 2.1 with PKCE, MCP 2025-06-18), standard library only.

A server that wants a sign-in answers 401 with WWW-Authenticate naming its protected
resource metadata (RFC 9728), which names its authorization server; that server's metadata
(RFC 8414, or OpenID Connect's) gives the endpoints. The harness registers itself there as
a client (RFC 7591), sends the user's browser to the authorization endpoint with a PKCE
challenge, a state and the resource (RFC 8707), takes the code at a loopback address
(RFC 8252) and trades it for tokens. The client, the token endpoint and the tokens are kept
with the credentials (HARNESS_MCP_<NAME>_OAUTH), renewed with the refresh token when they
expire, and never listed or put in a connection's configuration.

An authorization server that registers no clients by itself, such as Google's, is one of
PROVIDERS: the harness signs in there as the client registered for it by hand, whose id and
secret are read from the environment or the credentials ([keys]), and asks for the scope the
server it runs needs (provider_plan).
"""

import base64
import hashlib
import hmac
import html
import http.server
import json
import os
import secrets
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .mcp import PROTOCOL_VERSION, McpError

CLIENT_NAME = "The Harness"
# A token is renewed this many seconds before it expires.
EARLY = 60
_locks = {}
_guard = threading.Lock()
# Authorization servers that register no clients by themselves: their endpoints, and the names
# of the environment variables (or [keys]) that hold the client registered there for the harness.
PROVIDERS = {
    "google": {"title": "Google", "issuer": "https://accounts.google.com",
               "authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth",
               "token_endpoint": "https://oauth2.googleapis.com/token",
               "client_id": "HARNESS_GOOGLE_CLIENT_ID", "client_secret": "HARNESS_GOOGLE_CLIENT_SECRET",
               "console": "https://console.cloud.google.com/auth/clients",
               # Google gives a refresh token to an offline request only, and again only on consent.
               "params": {"access_type": "offline", "prompt": "consent"}},
}


def key(name: str) -> str:
    """The credential a server's sign-in is kept under."""
    return f"HARNESS_MCP_{name.upper().replace('-', '_')}_OAUTH"


def _kept(credentials, name) -> dict:
    try:
        found = json.loads(credentials.secret(key(name)) or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def _keep(credentials, name, value) -> None:
    credentials.keep(key(name), json.dumps(value) if value else None)


def _lock(name) -> threading.Lock:
    with _guard:
        return _locks.setdefault(name, threading.Lock())


def _headers(extra=None) -> dict:
    return {"user-agent": "the-harness", "Accept": "application/json", **(extra or {})}


def _require_http_url(url, label: str = "OAuth URL") -> str:
    """Validate that an OAuth discovery/endpoint URL uses http:// or https:// with a host."""
    clean = str(url or "").strip()
    parts = urlparse(clean)
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        raise McpError(f"invalid {label}: must be an http:// or https:// URL")
    return clean


class _HttpOnlyRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _require_http_url(newurl, "OAuth redirect URL")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = build_opener(_HttpOnlyRedirectHandler())


def _urlopen(request, *, timeout):
    _require_http_url(request.full_url)
    return _OPENER.open(request, timeout=timeout)


def _get_json(url, timeout) -> dict:
    clean = _require_http_url(url, "OAuth metadata URL")
    with _urlopen(Request(clean, headers=_headers({"MCP-Protocol-Version": PROTOCOL_VERSION})), timeout=timeout) as answer:
        found = json.loads(answer.read())
    if not isinstance(found, dict):
        raise ValueError(f"{clean} gave no JSON object")
    return found


def _post(url, body: bytes, content_type, timeout, extra=None) -> dict:
    clean = _require_http_url(url, "OAuth endpoint URL")
    request = Request(clean, data=body, method="POST", headers=_headers({"Content-Type": content_type, **(extra or {})}))
    try:
        with _urlopen(request, timeout=timeout) as answer:
            return json.loads(answer.read() or b"{}")
    except HTTPError as error:
        with error:
            text = error.read().decode("utf-8", errors="replace")
        try:
            found = json.loads(text)
        except ValueError:
            found = {}
        reason = found.get("error_description") or found.get("error") or text.strip()[:200] or error.reason
        raise McpError(f"HTTP {error.code} from {clean}: {reason}") from None


def _www_authenticate(text: str) -> dict:
    """The parameters of a Bearer challenge: {"resource_metadata": ..., "scope": ...}."""
    found, rest = {}, text.partition(" ")[2] if text.lower().startswith("bearer") else text
    for part in _split(rest):
        name, _, value = part.partition("=")
        if name.strip() and value:
            found[name.strip().lower()] = value.strip().strip('"')
    return found


def _split(text):
    """The comma-separated parts of a challenge, commas in quotes kept."""
    part, quoted = "", False
    for char in text:
        if char == '"':
            quoted = not quoted
        if char == "," and not quoted:
            yield part
            part = ""
        else:
            part += char
    if part.strip():
        yield part


def _challenge(url, timeout):
    """What the server asks of a client without a token: the parameters of its 401's
    Bearer challenge, None when it answers without one."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                       "params": {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                  "clientInfo": {"name": "the-harness", "version": "1"}}}).encode()
    request = Request(_require_http_url(url, "MCP server URL"), data=body, method="POST", headers=_headers({
        "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": PROTOCOL_VERSION}))
    try:
        with _urlopen(request, timeout=timeout):
            return None
    except HTTPError as error:
        with error:
            if error.code != 401:
                return None
            return _www_authenticate(error.headers.get("WWW-Authenticate") or "")


def _origin(url) -> str:
    parts = urlparse(url)
    return f"{parts.scheme}://{parts.netloc}"


def _resource_metadata(url, hint, timeout) -> dict:
    """The server's protected resource metadata: where its 401 said, else at its well-known
    address (with its path, then without); {} when it has none (servers of 2025-03-26)."""
    path = urlparse(url).path.rstrip("/")
    for candidate in [hint] + ([f"{_origin(url)}/.well-known/oauth-protected-resource{path}"] if path else []) \
            + [f"{_origin(url)}/.well-known/oauth-protected-resource"]:
        if not candidate:
            continue
        try:
            return _get_json(candidate, timeout)
        except (McpError, HTTPError, URLError, OSError, ValueError):
            continue
    return {}


def _server_metadata(issuer, timeout) -> dict:
    """The authorization server's metadata (RFC 8414, else OpenID Connect discovery); the
    default endpoints of the 2025-03-26 specification when it publishes none."""
    origin, path = _origin(issuer), urlparse(issuer).path.rstrip("/")
    candidates = ([f"{origin}/.well-known/oauth-authorization-server{path}", f"{origin}/.well-known/openid-configuration{path}",
                   f"{issuer.rstrip('/')}/.well-known/openid-configuration"] if path else
                  [f"{origin}/.well-known/oauth-authorization-server", f"{origin}/.well-known/openid-configuration"])
    for candidate in candidates:
        try:
            found = _get_json(candidate, timeout)
        except (McpError, HTTPError, URLError, OSError, ValueError):
            continue
        if found.get("authorization_endpoint") and found.get("token_endpoint"):
            return found
    return {"issuer": origin, "authorization_endpoint": f"{origin}/authorize", "token_endpoint": f"{origin}/token",
            "registration_endpoint": f"{origin}/register"}


def discover(url, timeout=15.0) -> dict | None:
    """How to sign in to the MCP server at `url`: {resource, issuer, authorization_endpoint,
    token_endpoint, registration_endpoint, scope}; None when it lets a client in without."""
    challenge = _challenge(url, timeout)
    if challenge is None:
        return None
    resource = _resource_metadata(url, challenge.get("resource_metadata"), timeout)
    issuer = (resource.get("authorization_servers") or [None])[0] or _origin(url)
    found = _server_metadata(issuer, timeout)
    methods = found.get("code_challenge_methods_supported")
    if methods and "S256" not in methods:
        raise McpError(f"the authorization server of {url} does not take PKCE with S256, which sign-in needs")
    auth_endpoint = _require_http_url(found["authorization_endpoint"], "authorization_endpoint")
    token_endpoint = _require_http_url(found["token_endpoint"], "token_endpoint")
    reg_endpoint = (
        _require_http_url(found["registration_endpoint"], "registration_endpoint")
        if found.get("registration_endpoint")
        else None
    )
    return {"resource": resource.get("resource") or url, "issuer": found.get("issuer") or issuer,
            "authorization_endpoint": auth_endpoint, "token_endpoint": token_endpoint,
            "registration_endpoint": reg_endpoint,
            "scope": challenge.get("scope") or " ".join(resource.get("scopes_supported") or [])}


def provider_plan(provider, scope, credentials) -> dict:
    """How to sign in at `provider` (one of PROVIDERS) as the client registered there for the
    harness, asking for `scope`: the plan SignIn takes. A McpError says what is not set."""
    found = PROVIDERS.get(provider)
    if found is None:
        raise McpError(f"no sign-in provider called {provider!r}")
    client = {field: os.environ.get(found[field]) or credentials.secret(found[field])
              for field in ("client_id", "client_secret")}
    if not client["client_id"]:
        raise McpError(f"no {found['title']} client is set: set {found['client_id']} and {found['client_secret']} "
                       f"to the OAuth client (Desktop app) registered for The Harness ({found['console']})")
    return {"issuer": found["issuer"], "authorization_endpoint": found["authorization_endpoint"],
            "token_endpoint": found["token_endpoint"], "registration_endpoint": None, "resource": None,
            "scope": scope or "", "params": dict(found.get("params") or {}),
            "client": {**client, "auth_method": "client_secret_post"}}


def _claims(token) -> dict:
    """The claims of an OpenID Connect ID token, read without checking its signature: it came
    from the token endpoint over TLS (OpenID Connect Core 3.1.3.7)."""
    try:
        payload = str(token).split(".")[1]
        found = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError, TypeError):
        return {}
    return found if isinstance(found, dict) else {}


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _token_request(kept, fields, timeout=30.0) -> dict:
    """POST `fields` to the token endpoint as the client the server registered (or the
    one registered for the harness by hand), for the resource when there is one."""
    client = kept["client"]
    fields = {**fields, "client_id": client["client_id"]}
    if kept.get("resource"):
        fields["resource"] = kept["resource"]
    extra = {}
    if client.get("client_secret"):
        if client.get("auth_method") == "client_secret_basic":
            pair = f"{client['client_id']}:{client['client_secret']}".encode()
            extra["Authorization"] = "Basic " + base64.b64encode(pair).decode()
        else:
            fields["client_secret"] = client["client_secret"]
    return _post(kept["token_endpoint"], urlencode(fields).encode(), "application/x-www-form-urlencoded", timeout, extra)


def _with_tokens(kept, answer) -> dict:
    if not answer.get("access_token"):
        raise McpError("the authorization server gave no access token")
    expires = answer.get("expires_in")
    return {**kept, "access_token": answer["access_token"],
            "refresh_token": answer.get("refresh_token") or kept.get("refresh_token"),
            "expires_at": time.time() + float(expires) if expires else None,
            "scope": answer.get("scope") or kept.get("scope"),
            # who signed in, when an ID token came with the tokens (scope "openid email")
            "account": _claims(answer.get("id_token")).get("email") or kept.get("account")}


class SignIn:
    """One sign-in under way: a loopback server waits for the browser's redirect. `url` is
    where to send the browser; wait() says whether it signed in, `error` why not."""

    def __init__(self, name, url, credentials, *, timeout=600.0, plan=None):
        self.name, self.credentials, self.error = name, credentials, ""
        self.plan = plan or discover(url)
        if self.plan is None:
            raise McpError(f"{name} lets a client in without signing in")
        endpoint = _require_http_url(self.plan.get("authorization_endpoint"), "authorization_endpoint")
        token_endpoint = _require_http_url(self.plan.get("token_endpoint"), "token_endpoint")
        before = _kept(credentials, name)
        self._done = threading.Event()
        self._server = self._listen(before.get("client", {}).get("redirect_uri"))
        try:
            redirect = f"http://127.0.0.1:{self._server.server_address[1]}/callback"
            if self.plan.get("client"):    # registered by hand: any loopback port is its redirect (RFC 8252)
                client = {**self.plan["client"], "redirect_uri": redirect}
            elif before.get("client", {}).get("redirect_uri") == redirect and before.get("issuer") == self.plan["issuer"]:
                client = before["client"]
            else:
                client = self._register(redirect)
            self._kept = {"client": client, "issuer": self.plan["issuer"], "resource": self.plan.get("resource"),
                          "token_endpoint": token_endpoint}
            self._verifier = secrets.token_urlsafe(48)
            self._state = secrets.token_urlsafe(24)
            query = {"response_type": "code", "client_id": client["client_id"], "redirect_uri": redirect,
                     "code_challenge": _b64(hashlib.sha256(self._verifier.encode()).digest()),
                     "code_challenge_method": "S256", "state": self._state, **(self.plan.get("params") or {})}
            if self.plan.get("resource"):
                query["resource"] = self.plan["resource"]
            if self.plan.get("scope"):
                query["scope"] = self.plan["scope"]
            self.url = endpoint + ("&" if "?" in endpoint else "?") + urlencode(query)
            self._deadline = time.monotonic() + timeout
            threading.Thread(target=self._serve, name=f"mcp-sign-in-{name}", daemon=True).start()
        except BaseException:
            self._server.server_close()
            raise

    def _listen(self, redirect):
        sign_in = self

        class Callback(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802 - the http.server name
                parts = urlparse(self.path)
                if parts.path != "/callback":
                    self.send_error(404)
                    return
                ok = sign_in._callback({k: v[0] for k, v in parse_qs(parts.query).items()})
                safe_name = html.escape(str(sign_in.name), quote=True)
                safe_error = html.escape(str(sign_in.error), quote=True)
                page = (f"<!doctype html><meta charset=utf-8><title>{html.escape(CLIENT_NAME, quote=True)}</title>"
                        f"<p>{'Signed in to ' + safe_name + '.' if ok else 'Sign-in failed: ' + safe_error}</p>"
                        "<p>You can close this tab.</p>").encode()
                self.send_response(200 if ok else 400)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Security-Policy", "default-src 'none'")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Length", str(len(page)))
                self.end_headers()
                self.wfile.write(page)

            def log_message(self, *args):
                pass

        port = urlparse(redirect).port if redirect else 0
        try:
            return http.server.HTTPServer(("127.0.0.1", port or 0), Callback)
        except OSError:  # the port registered before is taken: a new client for a new one
            return http.server.HTTPServer(("127.0.0.1", 0), Callback)

    def _register(self, redirect) -> dict:
        if not self.plan.get("registration_endpoint"):
            raise McpError(f"{self.name}: its authorization server registers no clients by itself, so it takes a "
                           "client registered for it by hand")
        answer = _post(self.plan["registration_endpoint"], json.dumps({
            "client_name": CLIENT_NAME, "redirect_uris": [redirect], "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"], "token_endpoint_auth_method": "none"}).encode(), "application/json", 30.0)
        if not answer.get("client_id"):
            raise McpError(f"{self.name}: its authorization server registered no client")
        return {"client_id": answer["client_id"], "client_secret": answer.get("client_secret"),
                "auth_method": answer.get("token_endpoint_auth_method") or "none", "redirect_uri": redirect}

    def _callback(self, query) -> bool:
        if not hmac.compare_digest(str(query.get("state") or ""), self._state):
            self.error = "the answer is not to this sign-in"
            return False
        try:
            if query.get("error"):
                raise McpError(query.get("error_description") or query["error"])
            answer = _token_request(self._kept, {"grant_type": "authorization_code", "code": query.get("code", ""),
                                                 "redirect_uri": self._kept["client"]["redirect_uri"],
                                                 "code_verifier": self._verifier})
            _keep(self.credentials, self.name, _with_tokens(self._kept, answer))
        except (McpError, URLError, OSError, ValueError) as error:
            self.error = str(error)
            return False
        finally:
            self._done.set()
        return True

    def _serve(self):
        self._server.timeout = 0.5
        while not self._done.is_set() and time.monotonic() < self._deadline:
            self._server.handle_request()
        if not self._done.is_set():
            self.error = self.error or "the sign-in was not finished in time"
            self._done.set()
        self._server.server_close()

    @property
    def finished(self) -> bool:
        return self._done.is_set()

    def wait(self, timeout=None) -> bool:
        """Whether it signed in, once the browser came back (or the time ran out)."""
        self._done.wait(timeout)
        return self._done.is_set() and not self.error

    def cancel(self):
        if not self._done.is_set():
            self.error = "the sign-in was cancelled"
            self._done.set()


class Bearer:
    """The Authorization header of a signed-in server for every request, its token renewed
    with the refresh token before it expires (or when the server refuses it: renew=True)."""

    def __init__(self, name, credentials):
        self.name, self.credentials = name, credentials

    def __call__(self, renew=False) -> dict:
        with _lock(self.name):
            kept = _kept(self.credentials, self.name)
            if not kept.get("access_token"):
                raise McpError(f"{self.name}: not signed in; sign in to it again")
            if renew or (kept.get("expires_at") and kept["expires_at"] - EARLY < time.time()):
                kept = self._renew(kept)
            return {"Authorization": f"Bearer {kept['access_token']}"}

    def _renew(self, kept) -> dict:
        if not kept.get("refresh_token"):
            raise McpError(f"{self.name}: its sign-in expired; sign in to it again")
        try:
            fresh = _with_tokens(kept, _token_request(kept, {"grant_type": "refresh_token",
                                                             "refresh_token": kept["refresh_token"]}))
        except McpError as error:
            _keep(self.credentials, self.name, {**kept, "access_token": None, "refresh_token": None})
            raise McpError(f"{self.name}: its sign-in could not be renewed ({error}); sign in to it again") from None
        _keep(self.credentials, self.name, fresh)
        return fresh


def state(name, credentials) -> dict:
    """{signed_in, expires_at, account} of a server's sign-in (no token in it); `account`:
    who signed in, when the authorization server said."""
    kept = _kept(credentials, name)
    return {"signed_in": bool(kept.get("access_token") or kept.get("refresh_token")), "expires_at": kept.get("expires_at"),
            "account": kept.get("account")}


def sign_out(name, credentials, everything=False) -> None:
    """Forget a server's tokens; with `everything`, the client registered for it too (the
    server is gone), else that stays for the next sign-in."""
    kept = _kept(credentials, name)
    _keep(credentials, name, None if everything else {k: v for k, v in kept.items()
                                                       if k in ("client", "issuer", "resource", "token_endpoint")})
