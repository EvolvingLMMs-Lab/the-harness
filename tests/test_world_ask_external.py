"""How an external agent is asked in a wake of the Agent (harness_agent.runtime.world_ask, harness_external_agents.conversation): it goes on by
itself in a session of its own, and calls programs meanwhile by the one tool it has. A process of the test takes the place of the agent;
the bridge between it and the tool is the real one."""

from __future__ import annotations

import functools
import json
import os
import sys
import time
import tomllib
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "packages/external-agents", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness.sdk import chat_model
from harness_agent.agent import context
from harness_agent.agent.context import came_of
from harness_agent.runtime import world_ask
from harness_agent.world import Call
from harness_external_agents import conversation, restricted, tool_bridge
from harness_external_agents.acp_runtime import SharedPeerPool
from harness_external_agents.host import complete_with_tool
from test_world_agent_wake import ADA, BOB, WakeCase, call, calls_in

# An agent that speaks ACP. It does what plan.json next to it says for the first key that is in the last text of the prompt, and writes to log.jsonl what
# comes to it: {"start": slow seconds, "new": "fail", and by key {"calls": [[calls made at once], ...], "then": how it ends}}.
AGENT = r'''
import json, os, subprocess, sys, threading, time
here = os.path.dirname(os.path.abspath(__file__))
plan = json.load(open(os.path.join(here, "plan.json"), encoding="utf-8"))
writing, sessions, cancelled, answers = threading.Lock(), {}, {}, {}

def log(kind, **what):
    with writing, open(os.path.join(here, "log.jsonl"), "a", encoding="utf-8") as out:
        out.write(json.dumps({"kind": kind, "pid": os.getpid(), **what}) + "\n")

def send(message):
    with writing:
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        sys.stdout.flush()

class Tools:
    """What a client of MCP does with the server of a session."""
    def __init__(self, server):
        env = {**os.environ, **{one["name"]: one["value"] for one in server["env"]}}
        self.process = subprocess.Popen([server["command"], *server["args"]], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.lock, self.number, self.waiting = threading.Lock(), 0, {}
        threading.Thread(target=self.read, daemon=True).start()
        self.ask("initialize", {"protocolVersion": "2025-11-25"})
        self.offered = self.ask("tools/list", {})["tools"]
    def read(self):
        for line in self.process.stdout:
            message = json.loads(line)
            event, box = self.waiting.pop(message["id"])
            box.append(message)
            event.set()
    def ask(self, method, params):
        event, box = threading.Event(), []
        with self.lock:
            self.number += 1
            self.waiting[self.number] = event, box
            self.process.stdin.write((json.dumps({"jsonrpc": "2.0", "id": self.number, "method": method, "params": params}) + "\n").encode())
            self.process.stdin.flush()
        event.wait(30)
        return box[0]["result"]
    def call(self, sid, given):
        result = self.ask("tools/call", {"name": self.offered[0]["name"], "arguments": given})
        log("result", session=sid, given=given, text=result["content"][0]["text"], error=result["isError"])

def prompt(ident, sid, blocks):
    text = "\n".join(block["text"] for block in blocks)
    does = next(what for key, what in plan.items() if isinstance(what, dict) and key in text.partition("What caused this wake")[2])
    tools = Tools(sessions[sid]["mcpServers"][0])
    log("tools", session=sid, offered=tools.offered)
    for group in does.get("calls", []):
        together = [threading.Thread(target=tools.call, args=(sid, given)) for given in group]
        [one.start() for one in together]
        [one.join() for one in together]
    then = does.get("then")
    if then == "die":
        os._exit(3)
    if then == "permission":
        answers[900] = threading.Event()
        send({"id": 900, "method": "session/request_permission", "params": {"sessionId": sid, "toolCall": {"toolCallId": "t", "title": "Bash"},
              "options": [{"optionId": "yes", "kind": "allow_once"}, {"optionId": "no", "kind": "reject_once"}]}})
        answers[900].wait(20)
    if then == "ask":
        answers[901] = threading.Event()
        send({"id": 901, "method": "elicitation/create", "params": {"sessionId": sid, "mode": "form", "message": "Tea or coffee?",
              "requestedSchema": {"type": "object", "properties": {}}}})
        answers[901].wait(20)
    if then in ("wait", "deaf"):
        cancelled[sid].wait(60)
        if then == "deaf":
            time.sleep(60)
        tools.call(sid, does["late"])
        time.sleep(0.3)
        log("stopped", session=sid)
        return send({"id": ident, "result": {"stopReason": "cancelled"}})
    send({"method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "said"}}}})
    send({"method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "usage_update", "cost": {"currency": "USD", "amount": 0.25}}}})
    send({"id": ident, "result": {"stopReason": "end_turn", "usage": {"inputTokens": 100, "cachedReadTokens": 50, "outputTokens": 5}}})

home = os.environ.get("CODEX_HOME")
log("start", argv=sys.argv[1:], env={name: os.environ.get(name) for name in ("ENABLE_CLAUDEAI_MCP_SERVERS", "ANTHROPIC_MODEL", "CODEX_HOME",
    "CLAUDE_CODE_DISABLE_CLAUDE_MDS", "MAX_MCP_OUTPUT_TOKENS")},
    home={name: open(os.path.join(home, name), encoding="utf-8").read() for name in os.listdir(home)} if home else None)
time.sleep(plan.get("start", 0))
for line in sys.stdin:
    message = json.loads(line)
    method, params, ident = message.get("method"), message.get("params") or {}, message.get("id")
    log("received", method=method, params=params, result=message.get("result"), error=message.get("error"),
        there=os.listdir(params["cwd"]) if method == "session/new" else None)
    if method == "initialize":
        send({"id": ident, "result": {"protocolVersion": 1, "agentCapabilities": {"sessionCapabilities": {"close": {}}}}})
    elif method == "session/new" and plan.get("new") == "fail":
        send({"id": ident, "error": {"code": -32603, "message": "no session today"}})
    elif method == "session/new":
        sid = f"s{os.getpid()}-{len(sessions)}"
        sessions[sid], cancelled[sid] = params, threading.Event()
        send({"id": ident, "result": {"sessionId": sid, "configOptions": []}})
    elif method == "session/cancel":
        cancelled[params["sessionId"]].set()
    elif method == "session/prompt":
        threading.Thread(target=prompt, args=(ident, params["sessionId"], params["prompt"]), daemon=True).start()
    elif method is None and ident in answers:
        answers[ident].set()
    elif method is not None and ident is not None:
        send({"id": ident, "result": {}})
'''
# What `codex debug models` says, and that it does not say it.
MODELS = """
import json, os, sys
assert sys.argv[1:] == ["debug", "models"]
with open(os.path.join(os.environ["CODEX_HOME"], "config.toml"), encoding="utf-8") as config:
    assert "model_catalog_json" not in config.read()
if os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), "no-models")):
    sys.exit("not today")
print(json.dumps({"models": [{"slug": "gpt", "context_window": 272000, "tool_mode": "code_mode_only", "shell_type": "unified_exec",
    "apply_patch_tool_type": "freeform", "experimental_supported_tools": ["clock", "request_user_input_async"], "supports_search_tool": True}]}))
"""
CLAUDE, CODEX = "acp:claude-acp", "acp:codex-acp"


class ExternalCase(WakeCase):
    def setUp(self):
        super().setUp()
        self.folder = self.base / "agent"
        self.folder.mkdir()
        (self.folder / "agent.py").write_text(AGENT, encoding="utf-8")
        self.user = self.base / "user"
        (self.user / ".codex").mkdir(parents=True)
        (self.folder / "codex.py").write_text(MODELS, encoding="utf-8")
        found = mock.patch.object(restricted, "codex_command", lambda _argv, _env: [sys.executable, str(self.folder / "codex.py")])
        found.start()
        self.addCleanup(found.stop)
        env = mock.patch.dict(os.environ, {"HARNESS_HOME": str(self.base / "home"), "HOME": str(self.user), "USERPROFILE": str(self.user)})
        env.start()
        self.addCleanup(env.stop)
        for name in ("CODEX_HOME", "OPENAI_API_KEY", "CODEX_API_KEY"):
            os.environ.pop(name, None)
        self.pool = SharedPeerPool()
        self.addCleanup(self.pool.close_all)
        self.charged, self.given = [], []

    def plays(self, *, agent=CLAUDE, **plan):
        """The Agent is asked by this agent, whose process does this."""
        (self.folder / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
        (self.base / "home").mkdir(exist_ok=True)
        settings = {"argv": [sys.executable, "-X", "utf8", "-u", str(self.folder / "agent.py"), "--yolo"], "env": []}
        (self.base / "home" / "external-agents.json").write_text(json.dumps({agent: settings}), encoding="utf-8")
        self.chat = chat_model({"backend": "acp", "agent": agent, "model": "default"})
        ask = world_ask.ask_of(self.chat, self.model, lambda *kept: self.charged.append(kept))
        hook = functools.partial(complete_with_tool, peer_pool=self.pool)

        def noted(context, **functions):
            self.given.append(context)
            with mock.patch.object(world_ask, "first", lambda name: {"complete_with_tool": hook}[name]):
                return ask(context, **functions)

        self.go._ask = noted

    def came(self, kind, method=None):
        """What the process wrote down."""
        path = self.folder / "log.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []
        return [row for row in rows if row["kind"] == kind and method in (None, row.get("method"))]

    def until(self, holds):
        end = time.monotonic() + 30
        while not (found := holds()):
            self.assertLess(time.monotonic(), end, "it did not come about")
            time.sleep(0.02)
        return found

    def wake(self):
        self.message()
        self.settled()
        return self.ended[-1]

    def assertNothingLeft(self, processes=0):
        """No session, and so many processes that wait for the next wake."""
        kept = list(self.pool._peers.values())
        self.assertEqual((len(kept), self.pool._borrowed, [one._handlers for one in kept]), (processes, {}, [{}] * processes))
        self.assertEqual((self.model._shared.running, self.contexts(), self.w.unfinished()), ([], {}, []))
        for row in self.came("start") if not processes else ():
            self.until(lambda row=row: not alive(row["pid"]))


def alive(pid):
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True
    import ctypes

    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return False
    try:
        return kernel.WaitForSingleObject(handle, 0) != 0
    finally:
        kernel.CloseHandle(handle)


class SessionTests(ExternalCase):
    def test_what_claude_code_is_given(self):
        self.plays(ada={})
        self.assertEqual(self.wake().ended, "done")
        [start], [opened], [asked] = self.came("start"), self.came("received", "session/new"), self.came("received", "session/prompt")
        self.assertEqual((start["argv"], start["env"]["ENABLE_CLAUDEAI_MCP_SERVERS"], start["env"]["CLAUDE_CODE_DISABLE_CLAUDE_MDS"]), ([], "false", "1"))
        params = opened["params"]
        self.assertEqual(sorted(params), ["_meta", "cwd", "mcpServers"])  # and so no system prompt
        self.assertEqual(sorted(params["_meta"]), ["claudeCode", "disableBuiltInTools"])
        self.assertEqual(params["_meta"]["claudeCode"]["options"], {
            "allowedTools": ["mcp__harness-host__call"], "tools": [], "disallowedTools": list(tool_bridge.SHARED_ROOM_DISALLOWED_BUILTIN_TOOLS),
            "allowDangerouslySkipPermissions": False, "strictMcpConfig": True, "settingSources": [], "plugins": [], "persistSession": False})
        self.assertEqual([one["name"] for one in params["mcpServers"]], ["harness-host"])
        self.assertEqual((opened["there"], Path(params["cwd"]).exists()), ([], False))
        # What it is told is the context.
        self.assertEqual([block["text"] for block in asked["params"]["prompt"]], [entry["text"] for entry in self.given[0]])
        self.assertEqual({block["type"] for block in asked["params"]["prompt"]}, {"text"})
        [tool] = self.came("tools")[0]["offered"]
        self.assertEqual((tool["name"], tool["description"], tool["inputSchema"]), (world_ask.CALL, world_ask.DESCRIPTION, world_ask.PARAMETERS))
        self.assertIn("annotations", tool)

    def test_what_codex_is_given(self):
        own = self.user / ".codex"
        (own / "auth.json").write_text('{"token": 1}', encoding="utf-8")
        (own / "AGENTS.md").write_text("Always speak like a pirate.", encoding="utf-8")
        (own / "config.toml").write_text('model = "gpt"\ndeveloper_instructions = "x"\n[mcp_servers.mail]\ncommand = "mail"\n[features]\nshell_tool = true\n'
                                         '[model_providers.mine]\nbase_url = "https://example.com"\n', encoding="utf-8")
        self.plays(agent=CODEX, ada={"calls": [[call("/App/probe", "ok", n=1)]]})
        self.assertEqual((self.wake().ended, self.log()), ("done", [1]))
        [start], [opened] = self.came("start"), self.came("received", "session/new")
        home = Path(start["env"]["CODEX_HOME"])
        self.assertNotEqual(home, own)
        self.assertEqual((sorted(start["home"]), start["home"]["auth.json"], home.exists()),
                         (["auth.json", "config.toml", "models.json"], '{"token": 1}', False))
        config = tomllib.loads(start["home"]["config.toml"])
        for name in ("apps", "plugins", "computer_use", "browser_use", "shell_tool", "unified_exec", "multi_agent", "multi_agent_v2",
                     "skill_mcp_dependency_install", "skill_search", "standalone_web_search", *restricted.CODEX_ALSO_DISABLED):
            self.assertIs(config["features"][name], False, name)
        self.assertEqual((config["mcp_servers"], config["web_search"], config["sandbox_mode"], config["project_doc_max_bytes"], config["agents"]),
                         ({}, "disabled", "read-only", 0, {"enabled": False}))
        self.assertEqual(config["tools"], {"experimental_request_user_input": {"enabled": False}, "update_plan": {"enabled": False}})
        self.assertEqual({config[name] for name in restricted.CODEX_NOT_TOLD}, {False})
        self.assertEqual(Path(config["model_catalog_json"]), home / "models.json")
        [model] = json.loads(start["home"]["models.json"])["models"]
        self.assertEqual(model, {"slug": "gpt", "context_window": 272000} | restricted.CODEX_MODEL_TOOLS)
        self.assertEqual((model["tool_mode"], model["experimental_supported_tools"], model["apply_patch_tool_type"]), ("direct", [], None))
        self.assertEqual((config["model"], list(config["model_providers"]), "developer_instructions" in config), ("gpt", ["mine"], False))
        self.assertEqual((sorted(opened["params"]), opened["params"]["_meta"]), (["_meta", "cwd", "mcpServers"], {"disableBuiltInTools": True}))
        self.assertEqual((own / "auth.json").read_text(encoding="utf-8"), '{"token": 1}')
        self.assertNothingLeft()

    def test_codex_whose_sign_in_cannot_go_with_it(self):
        self.plays(agent=CODEX, ada={})
        wake = self.wake()
        self.assertEqual((wake.ended, self.came("start")), ("failed", []))
        self.assertIn("keyring", wake.reason)
        self.assertNothingLeft()

    def test_codex_that_does_not_say_its_models(self):
        (self.user / ".codex" / "auth.json").write_text("{}", encoding="utf-8")
        (self.folder / "no-models").touch()
        self.plays(agent=CODEX, ada={})
        wake = self.wake()
        self.assertEqual((wake.ended, self.came("start")), ("failed", []))
        self.assertIn("own tools cannot be turned off: not today", wake.reason)
        self.assertNothingLeft()

    def test_an_agent_whose_own_tools_stay(self):
        for agent in ("acp:antigravity", "acp:gemini", "acp:custom/claude"):
            self.plays(agent=agent, ada={})
            [woken] = self.message().result["triggered"]
            self.settled()
            self.assertEqual((woken["result"], self.came("start"), self.ended), ("failure", [], []))
            self.assertIn("no reliable way to turn its own tools off", woken["reason"])

    def test_which_way_is_for_what_is_configured(self):
        self.assertIn("ask_agent", world_ask.ask_of(chat_model({"backend": "acp", "agent": CLAUDE, "model": "m"}), self.model, None).__qualname__)
        http = chat_model({"backend": "openai_chat", "base_url": "http://127.0.0.1:1/v1", "model": "m"})
        self.assertIn("ask_http", world_ask.ask_of(http, self.model, None).__qualname__)


class CallTests(ExternalCase):
    def test_calls_while_it_executes(self):
        calls = [call("/App/probe", "ok", n=1), call("/App/probe", "fail", n=2), call("/App/chat", "send", participant=ADA, content={"text": "hello"})]
        self.plays(ada={"calls": [[one] for one in calls]})
        used, take = [], self.model._take
        self.model._take = lambda execution, usage, finished: (used.append((usage, finished)), take(execution, usage, finished))[1]
        contexts, drop = [], context.drop
        with mock.patch.object(context, "drop", lambda content, number: (contexts.append(content["contexts"].get(str(number))), drop(content, number))[1]):
            wake = self.wake()
        self.assertEqual((self.log(), self.texts()), ([1], ["hi", "hello"]))
        entries = calls_in(contexts[-1])
        self.assertEqual([{name: entry[name] for name in ("path", "program", "arguments")} for entry in entries], calls)
        self.assertEqual([row["text"] for row in self.came("result")], [came_of(entry) for entry in entries])
        self.assertEqual((wake.calls, len(self.given)), (entries, 1))
        made = [one for one in self.w.executions(wake.execution.number) if isinstance(one.cause, Call) and one.cause.number == wake.execution.number]
        self.assertEqual([(one.path, one.program, one.cause.object) for one in made if one.program in ("ok", "send")],
                         [("/App/probe", "ok", self.agent), ("/App/chat", "send", self.agent)])
        # What it used, and that it is over.
        usage, finished = used[-1]
        self.assertEqual((usage["cost_usd"], usage["input_tokens"], usage["output_tokens"], finished), (0.25, 150, 5, True))
        [(chat, charged)] = self.charged
        self.assertEqual((chat, charged["cost_usd"], charged["output_tokens"]), (self.chat, 0.25, 5))
        self.until(lambda: self.came("received", "session/close"))
        self.assertEqual((wake.ended, self.came("received", "session/close")[0]["params"]["sessionId"]), ("done", self.came("result")[0]["session"]))
        self.assertNothingLeft(processes=1)
        self.assertEqual(self.wake().ended, "done")  # in the same process, and a session of its own
        self.assertEqual((len(self.came("start")), len(self.came("received", "session/new"))), (1, 2))

    def test_calls_at_once(self):
        self.plays(ada={"calls": [[call("/App/probe", "ok", n=1), call("/App/probe", "ok", n=2)]]})
        wake = self.wake()
        self.assertEqual((sorted(self.log()), len(wake.calls), wake.ended), ([1, 2], 2, "done"))

    def test_a_tool_call_that_is_none(self):
        self.plays(ada={"calls": [[{"program": "ok", "failed": "x", "more": 1}]]})
        [entry] = self.wake().calls
        self.assertEqual((entry["path"], "a path is text" in entry["failed"]), (None, True))

    def test_two_wakes_at_once(self):
        self.plays(ada={"calls": [[call("/App/probe", "ok", n="ada")]] * 2}, bob={"calls": [[call("/App/probe", "ok", n="bob")]] * 2})
        self.message("one")
        self.message("two", BOB)
        self.settled()
        prompts = {row["params"]["sessionId"]: str(row["params"]["prompt"]) for row in self.came("received", "session/prompt")}
        causes = [text.partition("What caused this wake")[2] for text in prompts.values()]
        self.assertEqual(sorted(("test:ada" in text, "test:bob" in text) for text in causes), [(False, True), (True, False)])
        self.assertEqual(sorted([entry["arguments"]["n"] for entry in wake.calls] for wake in self.ended), [["ada"] * 2, ["bob"] * 2])
        self.assertEqual(sorted(self.log()), ["ada", "ada", "bob", "bob"])
        self.assertNothingLeft(processes=1)

    def test_it_may_ask_for_no_permission(self):
        self.plays(ada={"then": "permission"})
        self.assertEqual(self.wake().ended, "done")
        [answer] = [row for row in self.came("received") if row["method"] is None]
        self.assertEqual(answer["result"], {"outcome": {"outcome": "selected", "optionId": "no"}})


    def test_it_may_ask_nobody(self):
        self.plays(ada={"then": "ask"})
        self.assertEqual(self.wake().ended, "done")
        self.assertNotIn("elicitation", self.came("received", "initialize")[0]["params"]["clientCapabilities"])
        [answer] = [row for row in self.came("received") if row["method"] is None]
        self.assertEqual((answer["result"], answer["error"]["message"]), (None, "Not supported: this question has reached no participant"))


class EndTests(ExternalCase):
    def test_who_causes_the_wake_does_not_wait_for_the_process(self):
        self.plays(start=3, ada={})
        started = time.monotonic()
        self.assertEqual(self.message().result["triggered"][0]["result"], "success")
        self.assertLess(time.monotonic() - started, 2.5)
        self.assertEqual((len(self.go.wakes), self.came("received")), (1, []))
        self.settled()
        self.assertEqual(self.ended[-1].ended, "done")

    def test_it_is_stopped(self):
        for stop, why in ((self.go.stop, "stopped"), (lambda wake: self.model.stop(wake.model_execution), "stopped"), (lambda _wake: self.model.pause(), "paused")):
            (self.folder / "log.jsonl").unlink(missing_ok=True)
            self.pool.close_all()
            self.plays(ada={"calls": [[call("/App/probe", "ok", n=1)]], "then": "wait", "late": call("/App/probe", "ok", n=2)})
            before = len(self.log())
            self.message()
            [wake] = self.go.wakes
            self.until(lambda: self.came("result"))
            stop(wake)
            self.settled()
            self.assertTrue(self.came("stopped"))  # it was waited for
            self.assertEqual(len(self.came("received", "session/cancel")), 1)
            late = self.came("result")[-1]
            self.assertIn(f"to stop: {why}", json.loads(late["text"])["failed"])
            self.assertEqual((wake.ended, wake.reason, len(wake.calls), self.log()[before:]), ("stopped", why, 1, [1]))
            self.assertNothingLeft(processes=1)
        self.assertEqual(len(self.charged), 3)

    def test_it_does_not_say_that_it_stopped(self):
        self.plays(ada={"calls": [[call("/App/probe", "ok", n=1)]], "then": "deaf"})
        with mock.patch.object(conversation, "CANCEL_SECONDS", 0.5):
            self.message()
            [wake] = self.go.wakes
            self.until(lambda: self.came("result"))
            self.go.stop(wake)
            self.settled()
        self.assertEqual(wake.ended, "stopped")
        self.assertNothingLeft()

    def test_the_quota_runs_out_meanwhile(self):
        self.model.change(limit=30)
        self.plays(ada={"calls": [[call("/App/probe", "ok", n=1)]], "then": "wait", "late": call("/App/probe", "ok", n=2)})
        self.message()
        [wake] = self.go.wakes
        self.until(lambda: self.came("result"))
        self.model.report(self.model.begin(None), {"cost_usd": 50.0}, finished=True)
        self.settled()
        self.assertEqual((wake.ended, wake.reason, self.log()), ("stopped", "quota", [1]))

    def test_no_process_without_quota(self):
        self.plays(ada={})
        self.model.change(limit=6)
        self.model.report(self.model.begin(None), {"cost_usd": 50.0}, finished=True)
        self.assertEqual(self.message().result["triggered"][0]["result"], "failure")
        self.assertEqual((self.came("start"), self.ended, self.charged), ([], [], []))
        self.assertNothingLeft()

    def test_the_process_dies(self):
        self.plays(ada={"calls": [[call("/App/probe", "ok", n=1)]], "then": "die"})
        wake = self.wake()
        [record] = self.w.executions(wake.execution.number - 1, limit=1)
        self.assertEqual((record.result["ended"], len(record.result["calls"])), ("failed", 1))
        self.assertIn("disconnected", record.result["reason"])
        self.assertNothingLeft()

    def test_no_session_is_opened(self):
        self.plays(new="fail", ada={})
        wake = self.wake()
        self.assertEqual((wake.ended, self.charged), ("failed", []))
        self.assertIn("no session today", wake.reason)
        self.assertNothingLeft()

    def test_what_a_call_returns_is_not_cut_again(self):
        self.assertLessEqual(context.LONGEST, tool_bridge.MAX_RESULT_CHARS)
        most = tool_bridge.MAX_RESULT_CHARS
        server = tool_bridge.HostToolServer({"call": lambda size: "x" * size})
        self.addCleanup(server.close)
        [name] = [one["name"] for one in server.list_descriptors()]
        self.assertEqual(server.invoke(name, {"size": most})["text"], "x" * most)
        cut = server.invoke(name, {"size": most + 1})["text"]
        self.assertEqual((len(cut), cut.endswith(f"x\n[... output truncated: {most + 1} characters ...]")), (most, True))


del WakeCase, ExternalCase
if __name__ == "__main__":
    unittest.main()
