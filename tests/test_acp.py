"""The acp package: The Harness as an Agent Client Protocol agent (packages/acp), driven
over pipes by a small test client, with a fake session host whose conversations play
scripted trace records."""

import itertools
import json
import os
import queue
import sys
import threading
import unittest

import helpers  # noqa: F401  (the repository on sys.path)

sys.path.insert(0, str(helpers.ROOT / "packages" / "acp"))

from harness_acp.agent import Agent, INVALID_REQUEST, METHOD_NOT_FOUND, prompt_text  # noqa: E402

TIMEOUT = 5.0


class FakeConversation:
    """A host conversation whose records are what the test (or the fake host) feeds it."""

    def __init__(self, host, run, session="s1", agent="main"):
        self.host = host
        self.run = run
        self.session = session
        self.agent = agent
        self.feed = queue.Queue()
        self.messages = []
        self.closed = threading.Event()
        self.cancelled = threading.Event()

    def play(self, *records):
        for record in records:
            self.feed.put(record)

    def describe(self):
        return {"id": self.session, "agents": [{"id": self.agent, "run": self.run, "status": "RUNNING"}]}

    def records(self, after=-1, stop=None):
        while True:
            if stop is not None and stop.is_set():
                return
            try:
                record = self.feed.get(timeout=0.02)
            except queue.Empty:
                continue
            if record is None:
                return
            yield record

    def send_message(self, text):
        self.messages.append(text)
        # As the host: what is left of an earlier turn comes before the message's record.
        self.play(*self.host.before_message.get(len(self.messages), ()), {"event": "user_message", "text": text})
        script = self.host.on_message.get(len(self.messages))
        if script:
            self.play(*script)

    def cancel(self):
        self.cancelled.set()
        if self.host.before_message:
            return  # the turn ends later: its last records come with before_message
        self.play({"event": "turn_result", "reason": "interrupted"}, {"event": "state", "status": "IDLE",
                                                                      "reason": "interrupted"})

    def close(self):
        self.closed.set()
        self.feed.put(None)


class FakeHost:
    """The session host's client: post starts a conversation that plays `script`;
    approve records the answer and plays `on_approve[accept]`."""

    def __init__(self, script=(), on_approve=None, on_message=None, agents=None, setting="ask", selected=None,
                 before_message=None):
        self.script = list(script)
        # {n: the records of a cancelled turn that are written only before message n's}.
        self.before_message = before_message or {}
        # session.environment and the last conversation's choice, as the host offers them.
        self.setting, self.selected = setting, selected
        self.on_approve = on_approve or {}
        self.on_message = on_message or {}
        # The session's agents as the host lists them (beyond the main one).
        self.agents = list(agents or [])
        self.posts = []
        self.approvals = []
        self.approved = threading.Event()
        self.conversations = {}
        self.main = None

    def post(self, path, body, timeout=None):
        self.posts.append((path, body))
        run = f"r{len(self.posts)}"
        self.main = self.conversations[run] = FakeConversation(self, run)
        self.main.play(*self.script)
        return {"run": run}

    def task(self, text, workspace="auto", confirmation=None, runtime=None, timeout=600, *, folder=None):
        """As Host.task: POST /api/app/conversations, the conversation it started."""
        return self.conversation(self.post("/api/tasks", {"text": text, "workspace": workspace,
                                                          **({"folder": folder} if folder else {})})["run"])

    def get(self, path):
        """As Host.get: what a new conversation may work in (GET /api/app/environments)."""
        assert path == "/api/app/environments", path
        return {"options": [{"value": "none"}, {"value": "project", "folder": True}, {"value": "browser"}],
                "selected": self.selected, "folder": "/last/project", "setting": self.setting}

    def conversation(self, identifier):
        if identifier not in self.conversations:
            session, _, agent = identifier.partition("/")
            self.conversations[identifier] = FakeConversation(self, identifier, session, agent or "main")
        return self.conversations[identifier]

    def session(self, identifier, lines=40):
        row = {"id": identifier, "agents": [{"id": "main", "run": self.main.run if self.main else None,
                                             "status": "RUNNING"}, *self.agents]}
        return type("Session", (), {"row": row})()

    def approve(self, identifier, accept=True, reason="", agent=None, remember=None, *, request_id=None):
        self.approvals.append({"session": identifier, "accept": accept, "reason": reason, "agent": agent,
                               "remember": remember, "request_id": request_id})
        self.approved.set()
        self.main.play(*self.on_approve.get(bool(accept), ()))
        return agent


class Client:
    """A test ACP client: runs the agent's stdio loop on pipes, sends requests, collects
    the agent's notifications and answers its permission requests with `permission`."""

    def __init__(self, host, permission="allow_once", **options):
        self.agent = Agent(host, log=lambda message: None, poll=0.02, **options)
        self.permission = permission
        agent_in, to_agent = os.pipe()
        from_agent, agent_out = os.pipe()
        self.writer = os.fdopen(to_agent, "w", encoding="utf-8", newline="\n")
        self.reader = os.fdopen(from_agent, "r", encoding="utf-8")
        reader = os.fdopen(agent_in, "r", encoding="utf-8")
        writer = os.fdopen(agent_out, "w", encoding="utf-8", newline="\n")

        def serve():
            try:
                self.agent.serve(reader, writer)
            finally:
                writer.close()
                reader.close()

        self.serving = threading.Thread(target=serve, daemon=True)
        self.serving.start()
        self.inbox = queue.Queue()
        self.reading = threading.Thread(target=self._read, daemon=True)
        self.reading.start()
        self.ids = itertools.count(1)
        self.updates = []
        self.permissions = []
        self.responses = {}

    def _read(self):
        for line in self.reader:
            self.inbox.put(json.loads(line))
        self.inbox.put(None)

    def send(self, message):
        self.writer.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        self.writer.flush()

    def start(self, method, params):
        identifier = next(self.ids)
        self.send({"id": identifier, "method": method, "params": params})
        return identifier

    def call(self, method, params):
        return self.wait(self.start(method, params))

    def wait(self, identifier):
        """Read until the response to `identifier`; notifications and requests on the way
        are kept and answered."""
        while identifier not in self.responses:
            self.step()
        return self.responses.pop(identifier)

    def until(self, condition):
        while not condition():
            self.step()

    def step(self):
        message = self.inbox.get(timeout=TIMEOUT)
        if message is None:
            raise AssertionError("the agent closed its output")
        if message.get("method") == "session/update":
            self.updates.append(message["params"])
        elif message.get("method") == "session/request_permission":
            self.permissions.append(message["params"])
            outcome = ({"outcome": "cancelled"} if self.permission is None else
                       {"outcome": "selected", "optionId": self.permission})
            self.send({"id": message["id"], "result": {"outcome": outcome}})
        elif "id" in message and "method" not in message:
            self.responses[message["id"]] = message
        else:
            raise AssertionError(f"unexpected message {message}")

    def kinds(self):
        return [update["update"]["sessionUpdate"] for update in self.updates]

    def close(self):
        self.writer.close()
        self.serving.join(TIMEOUT)
        self.reading.join(TIMEOUT)
        self.reader.close()


def program(span="p1", code="print(1)", stdout="1\n", status="ok"):
    """The records of one program the agent writes and runs."""
    return [{"event": "model_reply", "text": f"<python>{code}</python>",
             "presentation": {"kind": "python", "thought": "Count first.", "body": code}},
            {"event": "span_start", "id": span, "lane": "program", "name": "program 1"},
            {"event": "span_end", "id": span, "status": status},
            {"event": "cell", "code": code, "result": {"status": status, "seconds": 0.2, "stdout": stdout,
                                                       "error": None if status == "ok" else "it failed"}}]


def answer(text="Done.", reason="answer"):
    return [{"event": "agent_message", "text": text}, {"event": "turn_result", "reason": reason},
            {"event": "state", "status": "IDLE", "reason": reason}]


class AcpTest(unittest.TestCase):
    def client(self, host, **options):
        client = Client(host, **options)
        self.addCleanup(client.close)
        return client

    def session(self, client):
        return client.call("session/new", {"cwd": "/work", "mcpServers": []})["result"]["sessionId"]

    def test_initialize(self):
        client = self.client(FakeHost())
        result = client.call("initialize", {"protocolVersion": 1, "clientCapabilities": {}})["result"]
        self.assertEqual(result["protocolVersion"], 1)
        self.assertEqual(result["authMethods"], [])
        self.assertFalse(result["agentCapabilities"]["loadSession"])
        self.assertEqual(result["agentCapabilities"]["promptCapabilities"],
                         {"image": False, "audio": False, "embeddedContext": False})

    def test_initialize_names_the_version_of_the_package(self):
        """agentInfo.version is the version package.toml states (what the-harness list shows)."""
        import tomllib

        with open(helpers.ROOT / "packages" / "acp" / "package.toml", "rb") as file:
            version = tomllib.load(file)["package"]["version"]
        client = self.client(FakeHost())
        result = client.call("initialize", {"protocolVersion": 1, "clientCapabilities": {}})["result"]
        self.assertEqual(result["agentInfo"], {"name": "harness-acp", "title": "The Harness", "version": version})

    def test_new_session_starts_nothing(self):
        host = FakeHost()
        client = self.client(host)
        first, second = self.session(client), self.session(client)
        self.assertTrue(first and second and first != second)
        self.assertEqual(host.posts, [])

    def test_prompt_streams_message_and_program(self):
        host = FakeHost([{"event": "state", "status": "RUNNING"}, *program(), *answer("There is 1 file.")],
                        on_message={1: [{"event": "state", "status": "RUNNING"}, *answer("Still 1.")]})
        client = self.client(host)
        session = self.session(client)
        response = client.call("session/prompt", {"sessionId": session,
                                                  "prompt": [{"type": "text", "text": "count the files"}]})
        self.assertEqual(response["result"], {"stopReason": "end_turn"})
        self.assertEqual(host.posts, [("/api/tasks", {"text": "count the files", "workspace": "auto", "folder": "/work"})])
        self.assertEqual(client.kinds(), ["agent_thought_chunk", "tool_call", "tool_call_update", "tool_call_update",
                                          "agent_message_chunk"])
        updates = [item["update"] for item in client.updates]
        self.assertTrue(all(item["sessionId"] == session for item in client.updates))
        call = updates[1]
        self.assertEqual((call["kind"], call["status"], call["rawInput"]), ("execute", "in_progress",
                                                                           {"code": "print(1)"}))
        self.assertEqual(updates[3]["toolCallId"], call["toolCallId"])
        self.assertEqual(updates[3]["status"], "completed")
        self.assertIn("1", updates[3]["content"][0]["content"]["text"])
        self.assertEqual(updates[4]["content"], {"type": "text", "text": "There is 1 file."})
        # A later prompt is a message to the same conversation.
        response = client.call("session/prompt", {"sessionId": session,
                                                  "prompt": [{"type": "text", "text": "and now?"}]})
        self.assertEqual(response["result"], {"stopReason": "end_turn"})
        self.assertEqual(len(host.posts), 1)
        self.assertEqual(host.main.messages, ["and now?"])
        self.assertEqual(client.updates[-1]["update"]["content"]["text"], "Still 1.")

    def test_failed_program_and_error_end(self):
        host = FakeHost([*program(status="error"), {"event": "error", "message": "the model is gone"},
                         {"event": "state", "status": "ERROR"}])
        client = self.client(host)
        session = self.session(client)
        response = client.call("session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": "go"}]})
        self.assertEqual(response["result"], {"stopReason": "refusal"})
        statuses = [item["update"].get("status") for item in client.updates
                    if item["update"]["sessionUpdate"] == "tool_call_update"]
        self.assertEqual(statuses, ["failed", "failed"])

    def confirmation(self, permission):
        code = "click(10, 20)"
        host = FakeHost([{"event": "model_reply", "text": f"<python>{code}</python>",
                          "presentation": {"kind": "python", "thought": "", "body": code}},
                         {"event": "confirmation_request", "id": "program-1", "code": code},
                         {"event": "state", "status": "WAITING_FOR_CONFIRMATION"}],
                        on_approve={True: [{"event": "confirmation", "accepted": True, "reason": ""},
                                           {"event": "state", "status": "RUNNING"},
                                           *program(code=code)[1:], *answer("Clicked.")],
                                    False: [{"event": "confirmation", "accepted": False, "reason": "no"},
                                            {"event": "state", "status": "RUNNING"}, *answer("I did not click.")]})
        client = self.client(host, permission=permission)
        session = self.session(client)
        response = client.call("session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": "click"}]})
        self.assertEqual(response["result"], {"stopReason": "end_turn"})
        self.assertEqual(len(client.permissions), 1)
        asked = client.permissions[0]
        self.assertEqual(asked["sessionId"], session)
        self.assertEqual(asked["toolCall"]["kind"], "execute")
        self.assertEqual([option["optionId"] for option in asked["options"]], ["allow_once", "reject_once"])
        self.assertEqual(len(host.approvals), 1)
        return host, client, asked

    def test_permission_allowed(self):
        host, client, asked = self.confirmation("allow_once")
        self.assertEqual(host.approvals[0], {"session": "s1", "accept": True, "reason": "", "agent": "main",
                                             "remember": "once", "request_id": "program-1"})
        # The approved program runs in the tool call the user approved.
        tool = asked["toolCall"]["toolCallId"]
        ran = [item["update"] for item in client.updates if item["update"].get("toolCallId") == tool]
        self.assertEqual([item.get("status") for item in ran], ["pending", "in_progress", "completed", "completed"])
        self.assertEqual(client.updates[-1]["update"]["content"]["text"], "Clicked.")

    def test_permission_rejected(self):
        host, client, asked = self.confirmation("reject_once")
        self.assertFalse(host.approvals[0]["accept"])
        self.assertEqual(host.approvals[0]["remember"], "once")
        tool = asked["toolCall"]["toolCallId"]
        self.assertEqual([item["update"]["status"] for item in client.updates
                          if item["update"].get("toolCallId") == tool], ["pending", "failed"])

    def test_permission_cancelled_by_client_is_no_approval(self):
        host, _, _ = self.confirmation(None)
        self.assertFalse(host.approvals[0]["accept"])

    def test_physical_input_permission(self):
        request = {"id": "q1", "app": "notepad", "window": "Untitled - Notepad", "actions": ["keyboard"],
                   "why": "type the note"}
        host = FakeHost([{"event": "physical_request", **request},
                         {"event": "state", "status": "WAITING_FOR_CONFIRMATION", "reason": "physical",
                          "request": request}],
                        on_approve={False: [{"event": "physical_answer", "id": "q1", "accepted": False},
                                            {"event": "state", "status": "RUNNING"}, *answer("Not typed.")]})
        client = self.client(host, permission="reject_once")
        session = self.session(client)
        response = client.call("session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": "type"}]})
        self.assertEqual(response["result"], {"stopReason": "end_turn"})
        self.assertEqual(client.permissions[0]["toolCall"]["kind"], "other")
        self.assertIn("Notepad", client.permissions[0]["toolCall"]["title"])
        self.assertEqual(host.approvals, [{"session": "s1", "accept": False, "reason": "the user rejected it in the "
                                           "editor", "agent": "main", "remember": "once", "request_id": "q1"}])

    def test_sub_agent_waiting(self):
        host = FakeHost([{"event": "state", "status": "RUNNING"}],
                        agents=[{"id": "e1", "run": "s1/e1", "status": "WAITING_FOR_CONFIRMATION",
                                 "approval_id": "current"}],
                        on_approve={True: answer("The sub-agent did it.")})
        sub = host.conversation("s1/e1")
        sub.play({"event": "confirmation_request", "id": "stale", "code": "delete()"},
                 {"event": "state", "status": "WAITING_FOR_CONFIRMATION"},
                 {"event": "confirmation_request", "id": "current", "code": "save()"},
                 {"event": "state", "status": "WAITING_FOR_CONFIRMATION"})
        client = self.client(host)
        session = self.session(client)
        response = client.call("session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": "go"}]})
        self.assertEqual(response["result"], {"stopReason": "end_turn"})
        self.assertIn("e1", client.permissions[0]["toolCall"]["title"])
        self.assertEqual(host.approvals[0]["agent"], "e1")
        self.assertEqual(host.approvals[0]["request_id"], "current")
        self.assertEqual(len(client.permissions), 1)
        self.assertTrue(host.approvals[0]["accept"])

    def test_cancel(self):
        host = FakeHost([{"event": "state", "status": "RUNNING"},
                         {"event": "model_reply", "text": "<python>wait()</python>",
                          "presentation": {"kind": "python", "thought": "", "body": "wait()"}},
                         {"event": "span_start", "id": "p1", "lane": "program", "name": "program 1"}],
                        on_message={1: [{"event": "state", "status": "RUNNING"}, *answer("The same one.")]})
        client = self.client(host)
        session = self.session(client)
        identifier = client.start("session/prompt", {"sessionId": session,
                                                     "prompt": [{"type": "text", "text": "wait forever"}]})
        client.until(lambda: "tool_call" in client.kinds())
        client.send({"method": "session/cancel", "params": {"sessionId": session}})
        response = client.wait(identifier)
        self.assertEqual(response["result"], {"stopReason": "cancelled"})
        # The turn was ended, not the conversation: the next prompt is a message to it.
        self.assertTrue(host.main.cancelled.wait(TIMEOUT))
        self.assertFalse(host.main.closed.is_set())
        response = client.call("session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": "again"}]})
        self.assertEqual(response["result"], {"stopReason": "end_turn"})
        self.assertEqual((len(host.posts), host.main.messages), (1, ["again"]))

    def test_a_turn_of_an_agent_of_another_harness_ends_the_prompt(self):
        """A conversation whose model is an agent of another harness (provider acp:...)
        writes no turn_result: its turn ends with external_turn_end, which carries the
        stop reason of ACP itself, and the conversation then waits for a message."""
        def turn(text, stop_reason="end_turn"):
            return [{"event": "state", "status": "RUNNING", "reason": "message"},
                    *([{"event": "agent_message", "text": text}] if text else []),
                    {"event": "external_turn_end", "stop_reason": stop_reason},
                    {"event": "state", "status": "IDLE", "reason": "message"}]

        host = FakeHost(turn("ORCHID"), on_message={1: turn("TULIP"), 2: turn("", "max_tokens"),
                                                    3: turn("", "refusal"), 4: turn("", "something_new")})
        client = self.client(host)
        session = self.session(client)
        reasons = [client.call("session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": text}]})
                   .get("result") for text in ("one", "two", "three", "four", "five")]
        self.assertEqual(reasons, [{"stopReason": reason} for reason in ("end_turn", "end_turn", "max_tokens",
                                                                         "refusal", "end_turn")])
        self.assertEqual((len(host.posts), host.main.messages), (1, ["two", "three", "four", "five"]))
        self.assertEqual([item["update"]["content"]["text"] for item in client.updates], ["ORCHID", "TULIP"])
        self.assertFalse(host.main.closed.is_set())

    def test_a_conversation_that_answered_and_waits_ends_the_prompt(self):
        """A conversation that goes idle after its answer, with no record of the turn's
        end (a cloud agent's), ends the prompt as the-harness run takes it; one that is
        idle before any answer (connected and ready) does not."""
        host = FakeHost([{"event": "state", "status": "IDLE", "reason": "message"},
                         {"event": "model_reply", "ahead": "set_aside", "think": True, "text": "Connected."}])
        client = self.client(host)
        session = self.session(client)
        identifier = client.start("session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": "hi"}]})
        client.until(lambda: "agent_thought_chunk" in client.kinds())
        self.assertFalse(client.agent.sessions[session].turn.done.is_set())
        host.main.play({"event": "state", "status": "RUNNING"}, {"event": "agent_message", "text": "Hello."},
                       {"event": "state", "status": "IDLE", "reason": "message"})
        self.assertEqual(client.wait(identifier)["result"], {"stopReason": "end_turn"})
        self.assertEqual(client.kinds(), ["agent_thought_chunk", "agent_message_chunk"])

    def test_what_is_left_of_a_cancelled_turn_does_not_end_the_next_prompt(self):
        """session/cancel answers the prompt at once; the cancelled turn's last records
        (what it had said, its end, the wait that follows) may be read only when the next
        prompt is open already. They are that turn's: the next prompt ends with its own."""
        for left in ([{"event": "turn_result", "reason": "interrupted"},
                      {"event": "state", "status": "IDLE", "reason": "interrupted"}],
                     [{"event": "agent_message", "text": "Half an ans"},
                      {"event": "external_turn_end", "stop_reason": "cancelled"},
                      {"event": "state", "status": "IDLE", "reason": "message"}]):
            with self.subTest(left=left[0]["event"]):
                host = FakeHost([{"event": "state", "status": "RUNNING"},
                                 {"event": "model_reply", "ahead": "set_aside", "think": True, "text": "Working."}],
                                before_message={1: left},
                                on_message={1: [{"event": "state", "status": "RUNNING"}, *answer("Whole.")]})
                client = Client(host)
                try:
                    session = self.session(client)
                    first = client.start("session/prompt", {"sessionId": session,
                                                            "prompt": [{"type": "text", "text": "long work"}]})
                    client.until(lambda: "agent_thought_chunk" in client.kinds())
                    client.send({"method": "session/cancel", "params": {"sessionId": session}})
                    self.assertEqual(client.wait(first)["result"], {"stopReason": "cancelled"})
                    response = client.call("session/prompt", {"sessionId": session,
                                                              "prompt": [{"type": "text", "text": "again"}]})
                finally:
                    client.close()
                self.assertEqual(response.get("result"), {"stopReason": "end_turn"})
                self.assertEqual(client.updates[-1]["update"]["content"]["text"], "Whole.")

    def test_unknown_method_and_session(self):
        client = self.client(FakeHost())
        response = client.call("session/load", {"sessionId": "x", "cwd": "/", "mcpServers": []})
        self.assertEqual(response["error"]["code"], METHOD_NOT_FOUND)
        response = client.call("session/prompt", {"sessionId": "nope", "prompt": [{"type": "text", "text": "hi"}]})
        self.assertEqual(response["error"]["code"], -32602)

    def test_a_method_that_is_no_string_is_an_invalid_request_and_the_connection_goes_on(self):
        """JSON-RPC 2.0: a request's method is a string. Any other value is answered with
        -32600 under the request's id, and so is a response whose id cannot be one of the
        agent's own; the messages that follow are still answered."""
        client = self.client(FakeHost())
        for identifier, method in enumerate(([], {}, 7, True), 100):
            client.send({"id": identifier, "method": method})
            self.assertEqual(client.wait(identifier)["error"]["code"], INVALID_REQUEST, method)
        client.send({"id": [], "result": {}})
        client.send({"id": {}, "error": {"code": -32000, "message": "no"}})
        client.send({"id": True, "result": {}})
        result = client.call("initialize", {"protocolVersion": 1, "clientCapabilities": {}})["result"]
        self.assertEqual(result["protocolVersion"], 1)
        self.assertTrue(client.serving.is_alive())

    def test_a_session_works_in_the_editors_folder(self):
        """session/new names the editor's folder (cwd). A workspace that works in a folder
        is bound to it, whether --workspace names the kind or session.environment does;
        where the setting asks, nobody can be asked and the folder alone names the
        workspace, as it does for the-harness run --folder. A kind that takes no folder
        is given none."""
        cases = [("auto", "ask", None, ("auto", "/work")),
                 ("auto", "ask", "none", ("auto", "/work")),
                 ("auto", "last", None, ("auto", "/work")),
                 ("auto", "last", "project", ("project", "/work")),
                 ("auto", "last", "none", ("auto", None)),
                 ("auto", "project", None, ("project", "/work")),
                 ("auto", "none", "project", ("auto", None)),
                 ("project", "ask", None, ("project", "/work")),
                 ("project", "none", None, ("project", "/work")),
                 ("none", "ask", None, ("none", None)),
                 ("browser", "project", "project", ("browser", None))]
        for workspace, setting, selected, (kind, folder) in cases:
            with self.subTest(workspace=workspace, setting=setting, selected=selected):
                host = FakeHost(answer(), setting=setting, selected=selected)
                client = Client(host, workspace=workspace)
                try:
                    response = client.call("session/prompt", {"sessionId": self.session(client),
                                                              "prompt": [{"type": "text", "text": "hi"}]})
                finally:
                    client.close()
                self.assertEqual(response.get("result"), {"stopReason": "end_turn"})
                self.assertEqual(host.posts, [("/api/tasks", {"text": "hi", "workspace": kind,
                                                              **({"folder": folder} if folder else {})})])

    def test_prompt_text(self):
        self.assertEqual(prompt_text([{"type": "text", "text": "open"}, {"type": "image", "data": "..."},
                                      {"type": "resource_link", "uri": "file:///a.txt", "name": "a.txt"}]),
                         "open\nfile:///a.txt")


if __name__ == "__main__":
    unittest.main()
