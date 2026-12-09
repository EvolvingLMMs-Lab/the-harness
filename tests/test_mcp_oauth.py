"""Signing in to an MCP server that asks for it (services/mcp_oauth.py, host/connectors.py):
discovery from the 401, a client registered for the harness, the browser's sign-in with PKCE
taken at a loopback address, the tokens kept with the credentials and renewed."""
import base64
import contextlib
import hashlib
import http.server
import io
import json
import os
import secrets
import threading
import time
from unittest import TestCase, mock
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import urlopen

import helpers  # noqa: F401  (source paths)

from harness import cli
from harness.host import connectors
from harness.problems import Problem
from harness.services import mcp_oauth


class Server:
    """An MCP server at /mcp whose authorization server is at /auth (a path, so discovery
    goes by RFC 8414's path-aware address): it registers clients, signs every one in at
    once (the user said yes) and checks PKCE, the redirect and the resource. With `issued`
    (client id, secret) it is a provider such as Google: it registers no clients, knows only
    that one, takes any loopback port, wants access_type=offline and no resource, and gives an
    ID token with the account's address."""

    def __init__(self, *, expires_in=3600, register=True, issued=None):
        self.expires_in, self.register, self.issued = expires_in, register, issued
        self.clients, self.codes, self.access, self.refresh = {}, {}, {}, {}
        self.grants = []
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _json(self, value, status=200, headers=()):
                body = json.dumps(value).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                for name, text in headers:
                    self.send_header(name, text)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                parts = urlparse(self.path)
                query = {k: v[0] for k, v in parse_qs(parts.query).items()}
                if parts.path == "/.well-known/oauth-protected-resource/mcp":
                    return self._json({"resource": server.url, "authorization_servers": [server.base + "/auth"],
                                       "scopes_supported": ["notes.read"]})
                if parts.path == "/.well-known/oauth-authorization-server/auth":
                    found = {"issuer": server.base + "/auth", "authorization_endpoint": server.base + "/auth/authorize",
                             "token_endpoint": server.base + "/auth/token", "code_challenge_methods_supported": ["S256"]}
                    if server.register:
                        found["registration_endpoint"] = server.base + "/auth/register"
                    return self._json(found)
                if parts.path == "/auth/authorize":
                    client = server.clients.get(query.get("client_id"))
                    if server.issued:
                        if query.get("client_id") != server.issued[0] or "resource" in query \
                                or query.get("access_type") != "offline" \
                                or not query.get("redirect_uri", "").startswith("http://127.0.0.1:") \
                                or query.get("code_challenge_method") != "S256":
                            return self._json({"error": "invalid_request"}, 400)
                    elif not client or query.get("redirect_uri") not in client or query.get("resource") != server.url \
                            or query.get("code_challenge_method") != "S256":
                        return self._json({"error": "invalid_request"}, 400)
                    code = secrets.token_urlsafe(8)
                    server.codes[code] = (query["client_id"], query["code_challenge"], query["redirect_uri"])
                    self.send_response(302)
                    self.send_header("Location", query["redirect_uri"] + "?" + urlencode({"code": code, "state": query["state"]}))
                    self.end_headers()
                    return None
                return self._json({"error": "not_found"}, 404)

            def do_POST(self):  # noqa: N802
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                parts = urlparse(self.path)
                if parts.path == "/auth/register":
                    asked = json.loads(body)
                    client_id = f"client-{len(server.clients) + 1}"
                    server.clients[client_id] = asked["redirect_uris"]
                    return self._json({"client_id": client_id, "token_endpoint_auth_method": "none"}, 201)
                if parts.path == "/auth/token":
                    form = {k: v[0] for k, v in parse_qs(body.decode()).items()}
                    server.grants.append(form["grant_type"])
                    if server.issued:
                        if (form.get("client_id"), form.get("client_secret")) != server.issued or "resource" in form:
                            return self._json({"error": "invalid_client"}, 401)
                    elif form.get("resource") != server.url:
                        return self._json({"error": "invalid_target"}, 400)
                    if form["grant_type"] == "authorization_code":
                        client, challenge, redirect = server.codes.pop(form.get("code"), (None, None, None))
                        verified = base64.urlsafe_b64encode(hashlib.sha256(form.get("code_verifier", "").encode()).digest())
                        if client != form.get("client_id") or redirect != form.get("redirect_uri") \
                                or verified.rstrip(b"=").decode() != challenge:
                            return self._json({"error": "invalid_grant"}, 400)
                    elif form.get("refresh_token") not in server.refresh:
                        return self._json({"error": "invalid_grant", "error_description": "refresh token revoked"}, 400)
                    access, refresh = secrets.token_urlsafe(12), secrets.token_urlsafe(12)
                    server.access[access] = time.time() + server.expires_in
                    server.refresh[refresh] = True
                    answer = {"access_token": access, "token_type": "Bearer", "expires_in": server.expires_in,
                              "refresh_token": refresh}
                    if server.issued and form["grant_type"] == "authorization_code":
                        claims = base64.urlsafe_b64encode(json.dumps({"email": "me@example.com"}).encode()).rstrip(b"=")
                        answer["id_token"] = "e30." + claims.decode() + ".signature"
                    return self._json(answer)
                if parts.path == "/mcp":
                    token = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
                    if server.access.get(token, 0) < time.time():
                        return self._json({"error": "unauthorized"}, 401, [(
                            "WWW-Authenticate", f'Bearer resource_metadata="{server.base}/.well-known/oauth-protected-'
                                                f'resource/mcp", scope="notes.read"')])
                    message = json.loads(body)
                    if "id" not in message:
                        self.send_response(202)
                        self.end_headers()
                        return None
                    result = {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {"name": "n", "version": "1"}}
                    if message["method"] == "tools/list":
                        result = {"tools": [{"name": "search_notes", "description": "Search the notes", "inputSchema": {}}]}
                    return self._json({"jsonrpc": "2.0", "id": message["id"], "result": result})
                return self._json({"error": "not_found"}, 404)

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.url = self.base + "/mcp"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def browse(url):
    """What the user's browser does: follow the authorization redirect to the loopback."""
    with urlopen(url, timeout=10) as answer:
        return answer.read().decode()


def run(*words):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = cli.main(list(words))
    return status, out.getvalue(), err.getvalue()


class SignInTests(TestCase):
    def setUp(self):
        import tempfile

        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": self.folder.name, "HARNESS_DATA": self.folder.name})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self.folder.cleanup)

    def serve(self, **options):
        server = Server(**options)
        self.addCleanup(server.close)
        return server

    def credentials(self):
        from harness.paths import data
        from harness.settings import Credentials

        return Credentials(data())

    def test_a_server_that_asks_is_signed_in_to_in_the_browser_and_then_used(self):
        server = self.serve()
        row = connectors.mcp_add("notes", url=server.url)
        self.assertEqual(row["auth"], {"kind": "oauth", "signed_in": False, "expires_at": None, "account": None,
                                       "waiting": False, "error": ""})
        with self.assertRaises(Problem) as refused:
            connectors.mcp_test("notes")
        self.assertEqual(refused.exception.code, "mcp_signin")
        begun = connectors.mcp_sign_in("notes")
        query = {k: v[0] for k, v in parse_qs(urlparse(begun["url"]).query).items()}
        self.assertEqual((query["resource"], query["scope"], query["code_challenge_method"]), (server.url, "notes.read", "S256"))
        self.assertTrue(connectors.mcp_servers()[0]["auth"]["waiting"])
        self.assertIn("Signed in to notes.", browse(begun["url"]))
        self.assertTrue(connectors.mcp_signed_in("notes", timeout=5))
        self.assertTrue(connectors.mcp_servers()[0]["auth"]["signed_in"])
        self.assertEqual(connectors.mcp_test("notes")["tools"], [{"name": "search_notes", "description": "Search the notes"}])
        # The token is kept with the credentials, never listed or put in a conversation's configuration.
        kept = json.loads(self.credentials().secret(mcp_oauth.key("notes")))
        self.assertNotIn(kept["access_token"], json.dumps(connectors.mcp_servers()))
        from harness.paths import data
        from harness.services.connectors import configured_servers
        from harness.settings import Settings

        config = configured_servers(Settings(data()).get(), self.credentials())["notes"]
        self.assertNotIn(kept["access_token"], json.dumps(config))
        self.assertEqual(config["oauth"], str(self.credentials().directory))
        # Signing out forgets it; signing in again registers no second client for the same loopback.
        connectors.mcp_sign_out("notes")
        self.assertFalse(connectors.mcp_servers()[0]["auth"]["signed_in"])
        browse(connectors.mcp_sign_in("notes")["url"])
        self.assertTrue(connectors.mcp_signed_in("notes", timeout=5))
        self.assertEqual(len(server.clients), 1)
        connectors.mcp_remove("notes")
        self.assertIsNone(self.credentials().secret(mcp_oauth.key("notes")))

    def test_an_expired_or_refused_token_is_renewed_and_a_revoked_one_asks_for_a_sign_in(self):
        server = self.serve(expires_in=1)          # under a minute: renewed before every use
        connectors.mcp_add("notes", url=server.url)
        browse(connectors.mcp_sign_in("notes")["url"])
        connectors.mcp_signed_in("notes", timeout=5)
        connectors.mcp_test("notes")
        self.assertIn("refresh_token", server.grants)
        server.expires_in = 3600
        bearer = mcp_oauth.Bearer("notes", self.credentials())
        bearer(renew=True)
        server.access.clear()                       # the server forgets the token: a 401, renewed once
        from harness.services.mcp import McpClient, McpError

        self.assertEqual(McpClient(server.url, auth=bearer).tools()[0]["name"], "search_notes")
        server.access.clear()
        server.refresh.clear()                      # and the refresh token too: sign in again
        with self.assertRaises(McpError) as refused:
            McpClient(server.url, auth=bearer).tools()
        self.assertIn("sign in to it again", str(refused.exception))
        self.assertFalse(mcp_oauth.state("notes", self.credentials())["signed_in"])

    def test_what_cannot_sign_in_says_why(self):
        server = self.serve()
        connectors.mcp_add("notes", url=server.url)
        begun = connectors.mcp_sign_in("notes")
        port = urlparse(parse_qs(urlparse(begun["url"]).query)["redirect_uri"][0]).port
        self.assertIn("not to this sign-in", urlopen_error(f"http://127.0.0.1:{port}/callback?code=x&state=forged"))
        self.assertFalse(connectors.mcp_signed_in("notes", timeout=0.2))   # still waiting for the real one
        closed = self.serve(register=False)
        connectors.mcp_add("closed", url=closed.url)
        with self.assertRaises(Problem) as refused:
            connectors.mcp_sign_in("closed")
        self.assertIn("registers no clients by itself", refused.exception.reason)
        connectors.mcp_add("local", command="notes-server")
        with self.assertRaises(Problem) as refused:
            connectors.mcp_sign_in("local")
        self.assertEqual(refused.exception.code, "mcp_signin")

    def test_the_command_line_signs_in_in_the_browser_and_out(self):
        server = self.serve()
        status, out, _ = run("mcp", "add", "notes", server.url)
        self.assertIn("it asks for a sign-in: the-harness mcp login notes", out)
        with mock.patch("webbrowser.open", side_effect=lambda url: threading.Thread(target=browse, args=(url,)).start()):
            status, out, err = run("mcp", "login", "notes")
        self.assertEqual(status, 0, err)
        self.assertIn("Signed in to notes: 1 tool", out)
        status, out, _ = run("mcp", "logout", "notes")
        self.assertEqual(out.strip(), "Signed out of notes")

    def provider(self, server):
        """Google as `server` (its endpoints), with the client registered for the harness set."""
        google = {**mcp_oauth.PROVIDERS["google"], "authorization_endpoint": server.base + "/auth/authorize",
                  "token_endpoint": server.base + "/auth/token"}
        for patch in (mock.patch.dict(mcp_oauth.PROVIDERS, {"google": google}),
                      mock.patch.dict(os.environ, {"HARNESS_GOOGLE_CLIENT_ID": server.issued[0],
                                                   "HARNESS_GOOGLE_CLIENT_SECRET": server.issued[1]})):
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_server_of_the_harness_signs_in_at_google_as_the_client_registered_for_it(self):
        with self.assertRaises(mcp_oauth.McpError) as refused:     # no client set: says which keys to set
            mcp_oauth.provider_plan("google", "openid email", self.credentials())
        self.assertIn("HARNESS_GOOGLE_CLIENT_ID", str(refused.exception))
        server = self.serve(issued=("cid.apps", "s3cret"))
        self.provider(server)
        row = connectors.mcp_add("gmail", builtin="mail", args=["gmail"], provider="google",
                                 scope="openid email https://mail.google.com/", title="Gmail")
        self.assertEqual((row["state"], row["target"], row["builtin"]), ("sign_in", "gmail", "mail"))
        begun = connectors.mcp_sign_in("gmail")
        query = {k: v[0] for k, v in parse_qs(urlparse(begun["url"]).query).items()}
        self.assertEqual((query["client_id"], query["scope"], query["access_type"], query["prompt"]),
                         ("cid.apps", "openid email https://mail.google.com/", "offline", "consent"))
        self.assertNotIn("resource", query)
        self.assertIn("Signed in to gmail.", browse(begun["url"]))
        self.assertTrue(connectors.mcp_signed_in("gmail", timeout=5))
        self.assertEqual(server.clients, {})                        # nothing was registered
        row = connectors.mcp_servers()[0]
        self.assertEqual((row["auth"]["account"], row["target"]), ("me@example.com", "me@example.com"))
        # Its process reads its own sign-in: where it is kept, never the token, and run by this Python.
        import sys

        from harness.paths import data
        from harness.services.connectors import configured_servers
        from harness.settings import Settings

        config = configured_servers(Settings(data()).get(), self.credentials())["gmail"]
        self.assertEqual((config["command"], config["args"]), (sys.executable, ["-m", "harness.services.mail", "gmail"]))
        self.assertEqual(config["env"], {"HARNESS_MCP_NAME": "gmail", "HARNESS_MCP_CREDENTIALS": str(self.credentials().directory)})
        kept = json.loads(self.credentials().secret(mcp_oauth.key("gmail")))
        self.assertNotIn(kept["access_token"], json.dumps(config))
        # It is renewed with the client's secret; a new title keeps the sign-in.
        mcp_oauth.Bearer("gmail", self.credentials())(renew=True)
        self.assertEqual(server.grants, ["authorization_code", "refresh_token"])
        connectors.mcp_update("gmail", title="Work mail")
        self.assertTrue(connectors.mcp_servers()[0]["auth"]["signed_in"])

    def test_a_challenge_is_read_with_commas_in_its_quotes(self):
        self.assertEqual(mcp_oauth._www_authenticate('Bearer realm="a, b", resource_metadata="https://x/.well-known/p", '
                                                     'scope="read write"'),
                         {"realm": "a, b", "resource_metadata": "https://x/.well-known/p", "scope": "read write"})

    def test_callback_escapes_html_error_and_sets_csp(self):
        server = self.serve()
        sign_in = mcp_oauth.SignIn("<b>notes</b>", server.url, self.credentials(), timeout=10.0)
        self.addCleanup(sign_in.cancel)
        port = sign_in._server.server_address[1]
        xss = '<img src=x onerror=alert(1)>'
        callback_url = f"http://127.0.0.1:{port}/callback?" + urlencode(
            {"state": sign_in._state, "error": "access_denied", "error_description": xss}
        )
        from urllib.error import HTTPError

        with self.assertRaises(HTTPError) as ctx:
            urlopen(callback_url, timeout=5)
        with ctx.exception as err:
            body = err.read().decode("utf-8")
            self.assertEqual(err.headers.get("Content-Security-Policy"), "default-src 'none'")
            self.assertEqual(err.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertNotIn("<img", body)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", body)

    def test_non_http_oauth_endpoint_schemes_are_rejected_and_register_failure_closes_socket(self):
        from harness.services.mcp import McpError

        for bad_url in ("file:///etc/passwd", "javascript:alert(1)", "ftp://example.com/meta"):
            with self.assertRaises(McpError):
                mcp_oauth._get_json(bad_url, 2.0)
            with self.assertRaises(McpError):
                mcp_oauth._post(bad_url, b"{}", "application/json", 2.0)
            with self.assertRaises(McpError):
                mcp_oauth.SignIn(
                    "bad",
                    "https://example.com/mcp",
                    self.credentials(),
                    plan={
                        "issuer": "https://example.com",
                        "authorization_endpoint": bad_url,
                        "token_endpoint": "https://example.com/token",
                        "client": {"client_id": "cid", "auth_method": "none"},
                    },
                )

        # Failed registration must close the bound loopback socket cleanly
        closed = []
        orig_listen = mcp_oauth.SignIn._listen

        def tracking_listen(self_obj, redirect):
            srv = orig_listen(self_obj, redirect)
            orig_close = srv.server_close

            def wrapped_close():
                closed.append(True)
                orig_close()

            srv.server_close = wrapped_close
            return srv

        with mock.patch.object(mcp_oauth.SignIn, "_listen", tracking_listen):
            with self.assertRaises(McpError):
                mcp_oauth.SignIn(
                    "no-reg",
                    "https://example.com/mcp",
                    self.credentials(),
                    plan={
                        "issuer": "https://example.com",
                        "authorization_endpoint": "https://example.com/auth",
                        "token_endpoint": "https://example.com/token",
                        "registration_endpoint": None,
                    },
                )
        self.assertEqual(closed, [True])


def urlopen_error(url):
    from urllib.error import HTTPError

    try:
        return browse(url)
    except HTTPError as error:
        with error:
            return error.read().decode()
