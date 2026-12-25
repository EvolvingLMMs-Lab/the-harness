"""An agent that works on its own (Claude Code, Codex, any other that speaks ACP): it is never
called as a model, its tasks are sessions of its own, and the environment it lacks reaches it as
tools whose steps pass the same rules as everyone's."""

import json
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

import helpers

sys.path.insert(0, str(helpers.ROOT / "packages" / "external-agents"))
from harness.host.environment_tools import DesktopTools, RemoteTools
from harness.host.tasks import TaskHost, TaskServer
from harness.runtime.decision.model import AgentChoice, ChatModel, chat_model
from harness_external_agents.acp import AcpSession

ROLE = {"backend": "acp", "agent": "acp:claude-acp", "model": "default"}

# An ACP agent that calls the first tool its client's MCP server lists, and answers with the result.
AGENT = r"""
import json, os, subprocess, sys

def send(**message):
    print(json.dumps(dict(jsonrpc="2.0", **message)), flush=True)

servers = []
for line in sys.stdin:
    message = json.loads(line)
    method, params = message.get("method"), message.get("params") or {}
    if method == "initialize":
        send(id=message["id"], result={"protocolVersion": 1, "agentCapabilities": {}})
    elif method == "session/new":
        servers = params["mcpServers"]
        send(id=message["id"], result={"sessionId": "s1"})
    elif method == "session/prompt":
        said = " | ".join(block["text"] for block in params["prompt"])
        if servers:
            spec = servers[0]
            environment = {**os.environ, **{row["name"]: row["value"] for row in spec["env"]}}
            bridge = subprocess.Popen([spec["command"], *spec["args"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      text=True, encoding="utf-8", env=environment)
            calls = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
                     {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                      "params": {"name": "remote__write", "arguments": {"path": "a.txt", "text": "hi"}}}]
            out, _ = bridge.communicate("\n".join(json.dumps(row) for row in calls) + "\n")
            said += " | " + json.loads(out.splitlines()[1])["result"]["content"][0]["text"]
        send(method="session/update", params={"sessionId": "s1", "update": {
            "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": said}}})
        send(id=message["id"], result={"stopReason": "end_turn"})
"""


def wait_for(condition, seconds=15):
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        time.sleep(0.02)


class FakeEnvironment:
    """A worker that answers each tick with the next of `receipts` (then: executed)."""

    approval_key = "key"

    def __init__(self, *receipts):
        self.receipts, self.calls, self.closed = list(receipts), [], False

    def reset(self, task, seed):
        return SimpleNamespace(episode_id="e", step=0)

    def call(self, name, /, **arguments):
        self.calls.append((name, arguments))
        if name == "profile":
            return {"physical": True}
        if name == "process":
            return {"ready": True, "exit_code": 0}
        if name != "tick":
            return {}
        return self.receipts.pop(0) if self.receipts else {
            "executed": True, "state": {"step": arguments["step"] + 1}, "result": {"process_id": "p1", "ready": False}}

    def sensitive_approval(self, op, /, *, approval_key, **arguments):
        self.calls.append((op, arguments))
        return {"executed": True, "state": {"step": arguments["step"] + 1}}

    def close(self):
        self.closed = True

    def named(self, name):
        return [arguments for found, arguments in self.calls if found == name]


def held(**request):
    return {"executed": False, "state": {"step": 0}, "approval": {"id": "r1", **request},
            "shield": {"reasons": [{"reason": "it waits for the user"}]}}


class EnvironmentToolTests(unittest.TestCase):
    def desktop(self, environment, accepted=True):
        asked = []
        released = []
        tools = DesktopTools(lambda: (environment, lambda: released.append(True)), identify={"session": "run"},
                             approve=lambda request: asked.append(request["id"]) or (accepted, "not now"))
        return tools, asked, released

    def test_a_step_of_the_real_mouse_waits_for_a_yes_and_is_sent_again(self):
        environment = FakeEnvironment(held(actions=["pointer"], app="mail"))
        tools, asked, released = self.desktop(environment)
        self.assertEqual(environment.calls, [])  # nothing starts before the first call
        self.assertTrue(tools.act(action="click", x=1, y=2)["ok"])
        self.assertEqual(asked, ["r1"])
        self.assertEqual([row["op"] for row in environment.named("physical")], ["identify", "answer"])
        self.assertTrue(environment.named("physical")[1]["accept"])
        self.assertEqual(len(environment.named("tick")), 2)
        tools.close()
        self.assertTrue(environment.closed and released)

    def test_a_no_leaves_the_step_undone(self):
        environment = FakeEnvironment(held(actions=["pointer"], app="mail"))
        tools, _asked, _released = self.desktop(environment, accepted=False)
        with self.assertRaisesRegex(PermissionError, "not now"):
            tools.act(action="click", x=1, y=2)
        self.assertFalse(environment.named("physical")[1]["accept"])
        self.assertEqual(len(environment.named("tick")), 1)

    def test_a_sensitive_step_is_taken_again_as_the_one_the_worker_refused(self):
        environment = FakeEnvironment(held(retry="host_tick", sensitive="payment"))
        tools, _asked, _released = self.desktop(environment)
        tools.act(action="click", id="e1")
        refused, retried = environment.named("tick")[0], environment.named("retry")[0]
        self.assertEqual(len(environment.named("tick")), 1)
        self.assertEqual(retried["request_id"], "r1")
        self.assertEqual({key: retried[key] for key in ("action_id", "execution_id", "command")},
                         {key: refused[key] for key in ("action_id", "execution_id", "command")})

    def test_a_refused_step_is_an_error_with_its_reason(self):
        environment = FakeEnvironment({"executed": False, "state": {"step": 0},
                                       "shield": {"reasons": [{"reason": "the user is typing"}]}})
        tools, asked, _released = self.desktop(environment)
        with self.assertRaisesRegex(ValueError, "the user is typing"):
            tools.act(action="type", value="hi")
        self.assertEqual(asked, [])

    def test_a_remote_command_is_judged_before_it_runs_and_followed_to_its_end(self):
        environment, judged = FakeEnvironment(), []
        tools = RemoteTools(lambda: (environment, lambda: None),
                            approve=lambda request: judged.append(request) or (request["input"]["command"] != "no", ""))
        result = tools.run("ls", cwd="src")
        self.assertEqual((result["exit_code"], result["process_id"]), (0, "p1"))
        self.assertEqual(judged[0]["input"], {"command": "ls", "cwd": "src"})
        ticks = len(environment.named("tick"))
        with self.assertRaises(PermissionError):
            tools.run("no")
        self.assertEqual(len(environment.named("tick")), ticks)


class AgentIsNoModelTests(unittest.TestCase):
    def test_an_agent_is_named_where_a_model_is_but_never_called(self):
        choice = chat_model(ROLE)
        self.assertIsInstance(choice, AgentChoice)
        self.assertTrue(choice.plan)
        with self.assertRaisesRegex(ValueError, "claude-acp works on its own"):
            choice.complete("system", [])
        with self.assertRaisesRegex(ValueError, "claude-acp works on its own"):
            ChatModel(ROLE)


class AgentTaskTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        environment = mock.patch.dict(os.environ, {"HARNESS_HOME": str(self.root / "home"),
                                                   "HARNESS_DATA": str(self.root / "home")})
        environment.start()
        self.addCleanup(environment.stop)

    def session(self, **tools):
        with mock.patch("harness_external_agents.acp.home", return_value=self.root):
            session = AcpSession(self.root / "run", "acp:test", self.root, [sys.executable, "-u", "-c", AGENT],
                                 None, None, dict(os.environ))
            session.host_tools.update(tools)
            session.workspace_note = "You work on devbox."
            session.start("write it", ())
            self.addCleanup(session.close)
            return session

    @staticmethod
    def answer(session):
        rows = [json.loads(line) for line in (session.directory / "events.jsonl").read_text("utf-8").splitlines()]
        return next((row["text"] for row in rows if row["event"] == "agent_message"), None)

    def test_the_agent_is_told_where_it_works_and_calls_the_workspace_itself(self):
        written, released = [], []
        session = self.session(remote={"write": lambda path, text: written.append((path, text)) or {"ok": True}})
        session.release_tools = lambda: released.append(True)
        wait_for(lambda: self.answer(session) or session.ended)
        self.assertEqual(written, [("a.txt", "hi")])
        said = self.answer(session)
        self.assertTrue(said.startswith("You work on devbox. | write it"), said)
        self.assertIn('"ok": true', said)
        session.close()
        self.assertEqual(released, [True])

    def test_a_step_that_needs_the_user_is_put_to_them_in_the_session(self):
        answers = []

        def write(path, text):
            answers.append(session.ask({"kind": "edit", "title": f"Write {path}", "input": {"path": path}}))
            return {"allowed": answers[-1][0]}

        session = self.session(remote={"write": write})
        wait_for(lambda: session.approval_id)
        session.confirm(False, request_id=session.approval_id)
        wait_for(lambda: self.answer(session))
        self.assertEqual(answers, [(False, "")])
        self.assertIn('"allowed": false', self.answer(session))

    def test_a_message_sent_while_it_connects_is_its_first(self):
        with mock.patch("harness_external_agents.acp.home", return_value=self.root):
            session = AcpSession(self.root / "run", "acp:test", self.root, [sys.executable, "-u", "-c", AGENT],
                                 None, None, dict(os.environ))
            self.addCleanup(session.close)
            session.start("", ())  # continued: it opens without a message of its own
            session.send_message("go on")
            wait_for(lambda: self.answer(session))
        self.assertEqual(self.answer(session), "go on")

    def host(self):
        app = TaskHost(self.root / "data")
        server = TaskServer(("127.0.0.1", 0), app, token="test")
        self.addCleanup(server.server_close)
        (self.root / "data" / "models.json").write_text(json.dumps([
            {"provider": "acp:test", "model": "default", "name": "Test Agent"}]), encoding="utf-8")
        return app, server, app.models()[0]["id"]

    def test_a_task_with_an_agent_is_the_agents_own_session(self):
        app, server, entry = self.host()
        started = []

        def adapter(name, directory, *, cwd, isolation, model, effort, **_):
            started.append((name, Path(cwd), model))
            return AcpSession(directory, name, cwd, [sys.executable, "-u", "-c", AGENT], model, effort, dict(os.environ))

        package = SimpleNamespace(session_adapter=adapter)
        with mock.patch("harness.extensions.modules", return_value=[package]), \
                mock.patch("harness_external_agents.acp.home", return_value=self.root), \
                mock.patch.object(app, "_has_browser_provider", return_value=False), \
                mock.patch("harness.runtime.task.run.TaskRun", side_effect=AssertionError("no model to call")):
            run = app.start(server, "say hello", workspace="none", model_entry=entry)
            session = server.conversations[run]
            wait_for(lambda: self.answer(session) or session.ended)
        self.assertEqual(self.answer(session), "say hello")
        name, cwd, model = started[0]
        self.assertEqual((name, model), ("acp:test", None))
        self.assertTrue(cwd.is_dir())
        session.close()

    def test_what_only_a_model_can_take_is_refused_with_what_to_do(self):
        app, server, entry = self.host()
        for given, named in (({"library": {"path": "x"}}, "a learning library"), ({"budget": {"max_cost_usd": 1}}, "a budget"),
                             ({"runtime": {"learn": 5}}, "the option learn")):
            with self.assertRaisesRegex(ValueError, f"Test Agent works on its own and takes no {named}"):
                app.start(server, "x", workspace="none", model_entry=entry, **given)

    def test_its_steps_pass_the_rules_of_every_agent(self):
        app, server, _entry = self.host()
        asked = []
        adapter = SimpleNamespace(directory=self.root, host_tools={}, session_metadata={},
                                  ask=lambda request: asked.append(request["title"]) or (False, "no"))
        made = {}

        def tools(*_args, approve, **_options):
            made["approve"] = approve
            return None, ""

        with mock.patch.object(app, "agent_tools", tools), mock.patch.object(app, "_has_browser_provider", return_value=False), \
                mock.patch.object(type(app), "workspaces", new_callable=mock.PropertyMock) as workspaces:
            workspaces.return_value.bind.return_value = ({}, {})

            def judged(command, kind="ssh", **place):
                app._place_agent(server, adapter, "run", {"kind": kind, **place})
                return made["approve"]({"kind": "execute", "title": command, "input": {"command": command}})[0]

            # Work that stays in the project it was given is done; what goes out of it or cannot be undone waits for the user.
            self.assertTrue(judged("make"))
            self.assertEqual(asked, [])
            waits = ["git push origin x", "rm -rf build", "npm publish"]
            for command in waits:
                self.assertFalse(judged(command), command)
            self.assertFalse(judged("make", asks=True))
            self.assertEqual(asked, [*waits, "make"])
            # The real mouse and keyboard stay the user's to give.
            app._place_agent(server, adapter, "run", {"kind": "desktop"})
            made["approve"]({"id": "r", "title": "click", "kind": "other", "actions": ["pointer"], "app": "mail"})
            self.assertEqual(asked[-1], "click")


if __name__ == "__main__":
    unittest.main()
