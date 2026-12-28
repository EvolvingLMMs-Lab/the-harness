"""How an external agent is asked in a wake of the Agent (harness_agent.runtime.world_ask and own_tools, harness_external_agents.conversation): it goes on by
itself in a session of its own, calls programs meanwhile by the tool that it is given, and uses its own tools. A process of the test takes the place of the agent;
the bridge between it and the tool is the real one."""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlparse
from urllib.request import url2pathname

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "packages/documents", "packages/external-agents", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

import harness_documents
import test_world_agent_tick
from harness.sdk import chat_model
from harness_agent.world import blocks
from harness_agent.agent import Reply, context, situation
from harness_agent.agent.context import came_of
from harness_agent.app import create_initial_objects, exchanged, natives
from harness_agent.app.consent import ALLOW, ALLOW_ONCE, CHOOSE, REFUSE, WITHDRAW
from harness_agent.app.terminal import BY_MODEL, CONNECT, workspace_name
from harness_agent.runtime import world_ask
from harness_agent.world import EXTERNAL_EVENT, Call
from harness_agent.world.backends import WorkDirectory
from harness_documents import Extracted
from harness_external_agents import content, conversation, tool_bridge
from harness_external_agents.host import complete_with_tool
from test_world_agent_tick import FIRST, happens, leaf
from test_world_contents import Store
from test_world_objects import execute
from test_world_agent_wake import ADA, BOB, WakeCase, call, calls_in, part

# An agent that speaks ACP. It does what plan.json next to it says for the first key that is in the last text of the prompt, and writes to a log of its own what
# comes to it: {"start": slow seconds, "new": "fail", and by key {"steps": [...], "calls": [[calls made at once], ...], "then": how it ends, "answer": the error}}.
# A step is {"write": [path, text]}, {"remove": path}, {"read": path}, {"tool": an update}, {"ask": [tool call, options]}, {"spawn": true} or {"calls": [...]}.
# If the option "cancel" is chosen for what it asks, its turn ends, as that of Codex does.
AGENT = r'''
import json, os, subprocess, sys, threading, time
from urllib.parse import urlparse
from urllib.request import url2pathname
here = os.path.dirname(os.path.abspath(__file__))
plan = json.load(open(os.path.join(here, "plan.json"), encoding="utf-8"))
writing, sessions, cancelled, answers, chosen, linked = threading.Lock(), {}, {}, {}, {}, []

def log(kind, **what):
    # One file for each process: what two append at once to the same file overwrites each other on Windows.
    with writing, open(os.path.join(here, f"log-{os.getpid()}.jsonl"), "a", encoding="utf-8") as out:
        out.write(json.dumps({"kind": kind, "pid": os.getpid(), "at": time.time(), **what}) + "\n")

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
        self.ask("initialize", {"protocolVersion": plan.get("mcp", "2025-11-25")})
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
        log("result", session=sid, given=given, text=result["content"][0].get("text"), error=result["isError"], content=result["content"], files=files_in(result["content"]))

def files_in(blocks):
    """What the files hold that links lead to, in base64."""
    import base64, urllib.parse, urllib.request
    found = {}
    for one in blocks:
        if one["type"] == "resource_link" and one["uri"].startswith("file://"):
            with open(urllib.request.url2pathname(urllib.parse.urlparse(one["uri"]).path), "rb") as file:
                found[one["uri"]] = base64.b64encode(file.read()).decode()
    return found

def asks(ident, method, params, seconds=20):
    answers[ident] = threading.Event()
    send({"id": ident, "method": method, "params": params})
    answers[ident].wait(seconds)
    return (chosen.get(ident) or {}).get("outcome") or {}

def do(sid, tools, step):
    [(what, given)] = step.items()
    if what == "write":
        with open(given[0], "w", encoding="utf-8") as out:
            out.write(given[1])
    elif what == "remove":
        os.remove(given)
    elif what == "read":
        log("read", text=open(given, encoding="utf-8").read())
    elif what == "tool":
        send({"method": "session/update", "params": {"sessionId": sid, "update": given}})
    elif what == "ask":
        for one in given[0].get("locations", []):
            one["path"] = linked[0] if one["path"] == "THERE" else one["path"]
        return asks(1000 + len(answers), "session/request_permission", {"sessionId": sid, "toolCall": given[0], "options": given[1]}).get("optionId") != "cancel"
    elif what == "spawn":
        log("spawned", child=subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"]).pid)
    elif what == "sleep":
        time.sleep(given)
    elif what == "calls":
        for one in given:
            tools.call(sid, one)

def prompt(ident, sid, blocks):
    text = "\n".join(block["text"] for block in blocks if block["type"] == "text")
    files = files_in(blocks)
    log("files", session=sid, files=files)
    linked[:] = [url2pathname(urlparse(one).path) for one in files]
    does = next(what for key, what in plan.items() if isinstance(what, dict) and key in text.partition("What caused this wake")[2])
    tools = Tools(sessions[sid]["mcpServers"][0])
    log("tools", session=sid, offered=tools.offered)
    for step in does.get("steps", []):
        if do(sid, tools, step) is False:
            send({"method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "so far"}}}})
            return send({"id": ident, "result": {"stopReason": "cancelled"}})
    for group in does.get("calls", []):
        together = [threading.Thread(target=tools.call, args=(sid, given)) for given in group]
        [one.start() for one in together]
        [one.join() for one in together]
    then = does.get("then")
    if then == "die":
        time.sleep(0.3)
        os._exit(3)
    if then == "image":
        send({"method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "image", "mimeType": "image/png", "data": "AA=="}}}})
        return send({"id": ident, "result": {"stopReason": "end_turn"}})
    if then == "ask":
        asks(901, "elicitation/create", {"sessionId": sid, "mode": "form", "message": "Tea or coffee?", "requestedSchema": {"type": "object", "properties": {}}})
    if then == "error":
        return send({"id": ident, "error": does["answer"]})
    if then == "hold":
        while not os.path.exists(os.path.join(here, "go-" + str(does["go"]))):
            time.sleep(0.02)
    if then == "noisy_wait":
        noise = [
            {"sessionUpdate": "usage_update", "used": 10, "size": 100},
            {"sessionUpdate": "notice", "severity": "info", "title": "ping"},
            {"sessionUpdate": "session_info_update", "title": "still here"},
            {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": ""}},
        ]
        idx = 0
        while not cancelled[sid].wait(0.08):
            update = noise[idx % len(noise)]
            send({"method": "session/update", "params": {"sessionId": sid, "update": update}})
            log("noise", session=sid, update=update["sessionUpdate"])
            idx += 1
        log("stopped", session=sid)
        return send({"id": ident, "result": {"stopReason": "cancelled"}})
    if then == "tool_progress_wait":
        idx = 1
        while not cancelled[sid].wait(0.08):
            update = {
                "sessionUpdate": "tool_call_update",
                "toolCallId": "own_stuck",
                **({"status": "in_progress"} if idx % 2 == 0 else {}),
                "_meta": {"claudeCode": {"toolResponse": {"elapsedTimeSeconds": idx}}},
            }
            send({"method": "session/update", "params": {"sessionId": sid, "update": update}})
            log("noise", session=sid, elapsed=idx)
            idx += 1
        log("stopped", session=sid)
        return send({"id": ident, "result": {"stopReason": "cancelled"}})
    if then in ("wait", "deaf"):
        cancelled[sid].wait(60)
        if then == "deaf":
            time.sleep(60)
        if "late" in does:
            tools.call(sid, does["late"])
        time.sleep(0.3)
        log("stopped", session=sid)
        return send({"id": ident, "result": {"stopReason": "cancelled"}})
    if then != "silent":
        send({"method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "said"}}}})
    send({"method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "usage_update", "cost": {"currency": "USD", "amount": 0.25}}}})
    send({"id": ident, "result": {"stopReason": "end_turn", "usage": {"inputTokens": 100, "cachedReadTokens": 50, "outputTokens": 5}}})

login = plan.get("login")
if login:  # as Codex does, which renews its login while it executes
    with open(login, "w", encoding="utf-8") as out:
        out.write(json.dumps({"renewed": os.getpid()}))
log("start", argv=sys.argv[1:], env={name: value for name, value in os.environ.items() if name.startswith(("CLAUDE", "ENABLE_", "ANTHROPIC", "CODEX", "MAX_"))})
time.sleep(plan.get("start", 0))
MODES = {"currentModeId": "plan", "availableModes": [{"id": "plan", "name": "Plan"}, {"id": "default", "name": "Default"}, {"id": "read-only", "name": "Read only"}]}
for line in sys.stdin:
    message = json.loads(line)
    method, params, ident = message.get("method"), message.get("params") or {}, message.get("id")
    log("received", method=method, params=params, result=message.get("result"), error=message.get("error"), cwd=os.getcwd())
    if method == "initialize":
        send({"id": ident, "result": {"protocolVersion": 1, "agentCapabilities": {"sessionCapabilities": {"close": {}, **plan.get("session", {})},
              "promptCapabilities": plan.get("takes", {})}, "agentInfo": {"name": "stand-in", "version": plan.get("version", "0")}}})
    elif method == "session/new" and plan.get("new") == "fail":
        send({"id": ident, "error": {"code": -32603, "message": "no session today"}})
    elif method == "session/new" and plan.get("new") == "hang":
        pass
    elif method == "session/new":
        sid = f"s{os.getpid()}-{len(sessions)}"
        sessions[sid], cancelled[sid] = params, threading.Event()
        send({"id": ident, "result": {"sessionId": sid, "configOptions": [], "modes": MODES}})
    elif method == "session/cancel":
        cancelled[params["sessionId"]].set()
    elif method == "session/prompt":
        threading.Thread(target=prompt, args=(ident, params["sessionId"], params["prompt"]), daemon=True).start()
    elif method is None and ident in answers:
        chosen[ident] = message.get("result")
        answers[ident].set()
    elif method is not None and ident is not None:
        send({"id": ident, "result": {}})
'''
CLAUDE, CODEX = "acp:claude-acp", "acp:codex-acp"
T = "/App/terminal"
ONCE, ALWAYS, NO, NEVER = ({"optionId": f"id-{kind}", "name": f"Name {kind}", "kind": kind} for kind in ("allow_once", "allow_always", "reject_once", "reject_always"))


def used(kind, title="a tool", *paths, status="completed", id="t1", **more):
    """An update by which an agent says that a tool of its own is over."""
    return {"tool": {"sessionUpdate": "tool_call", "toolCallId": id, "title": title, "kind": kind, "status": status, "locations": [{"path": str(path)} for path in paths], **more}}


class ExternalCase(WakeCase):
    LIMIT = 4

    def setUp(self):
        consenting = mock.patch.object(test_world_agent_tick, "create_initial_objects", lambda world, *given: create_initial_objects(world, *given, consenting=[ADA]))
        consenting.start()
        self.addCleanup(consenting.stop)
        super().setUp()
        self.folder = self.base / "agent"
        self.folder.mkdir()
        (self.folder / "agent.py").write_text(AGENT, encoding="utf-8")
        self.user = self.base / "user"
        (self.user / ".codex").mkdir(parents=True)
        env = mock.patch.dict(os.environ, {"HARNESS_HOME": str(self.base / "home"), "HOME": str(self.user), "USERPROFILE": str(self.user)})
        env.start()
        self.addCleanup(env.stop)
        for name in ("CODEX_HOME", "CODEX_CONFIG", "OPENAI_API_KEY", "CODEX_API_KEY"):
            os.environ.pop(name, None)
        self.at_once = world_ask.AtOnce(lambda: self.LIMIT)
        self.charged, self.given = [], []
        self.addCleanup(lambda: [self.until(lambda row=row: not alive(row["pid"])) for row in self.came("start")])

    def world(self, name="world", *, top_level, **options):
        """With a work directory."""
        self.work = self.base / "work"
        self.work.mkdir(exist_ok=True)
        return super().world(name, top_level=top_level | {"workspace": WorkDirectory(self.work)}, **options)

    def plays(self, *, agent=CLAUDE, **plan):
        """The Agent is asked by this agent, whose process does this."""
        (self.folder / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
        (self.base / "home").mkdir(exist_ok=True)
        settings = {"argv": [sys.executable, "-X", "utf8", "-u", str(self.folder / "agent.py"), "--yolo"], "env": []}
        (self.base / "home" / "external-agents.json").write_text(json.dumps({agent: settings}), encoding="utf-8")
        self.chat = chat_model({"backend": "acp", "agent": agent, "model": "default"})
        ask = world_ask.ask_of(self.chat, self.model, lambda *kept: self.charged.append(kept), folder=self.work, at_once=self.at_once)

        def noted(context, **functions):
            self.given.append(context)
            with mock.patch.object(world_ask, "first", lambda name: {"complete_with_tool": complete_with_tool}[name]):
                return ask(context, **functions)

        self.go._ask = noted

    def steps(self, *steps, **more):
        """The Agent is asked by an agent that does this when ADA has said something."""
        self.plays(ada={"steps": list(steps)} | more)

    def came(self, kind, method=None):
        """What the processes wrote down, in the order of the time. A line that is being written is not read yet."""
        rows = [json.loads(line) for path in self.folder.glob("log-*.jsonl") for line in path.read_text(encoding="utf-8").splitlines(True) if line.endswith("\n")]
        rows.sort(key=lambda row: row["at"])
        return [row for row in rows if row["kind"] == kind and method in (None, row.get("method"))]

    def forget(self):
        """What was written down until now, by processes that are over."""
        for path in self.folder.glob("log-*.jsonl"):
            path.unlink()

    def until(self, holds):
        end = time.monotonic() + 30
        while not (found := holds()):
            self.assertLess(time.monotonic(), end, "it did not come about")
            time.sleep(0.02)
        return found

    def wake(self, text="hi"):
        self.message(text)
        self.settled()
        return self.ended[-1]

    def handled(self):
        """A message from ADA is handled by a node from now on, so that a wake is not due only because one grows."""
        self.plays(ada={"calls": [[call("/App/probe", "ok", n=1)]]})
        self.assertEqual(len(self.wake().grown), 1)
        self.there = self.names(FIRST)
        self.forget()

    def judged(self, wake):
        """What changed by a wake for which no node grew, and whether it was due, as it is recorded."""
        result = self.result(wake)
        self.assertEqual(self.names(FIRST), self.there)
        return sorted({path for one in result["changed_by"] for path in one.get("changed", [])}), result["due"]

    def result(self, wake):
        """What is recorded of the trigger that began a wake."""
        return self.content(wake.record)["result"]

    def own(self, wake):
        return [one for one in self.result(wake)["calls"] if "own_tool" in one]

    def commands(self, path=T):
        return self.content(path)["commands"]

    def requests(self, path=T):
        return self.content(path).get("requests", [])

    def answers(self):
        """What came back to the agent for what it asked."""
        return [row["result"]["outcome"] for row in self.came("received") if row["method"] is None]

    def happens_to(self, path, kind, participant=ADA, **content):
        occurred = self.w.event_occurred(EXTERNAL_EVENT, exchanged("terminal", kind, participant=participant, object=path, content=content))
        self.assertTrue(occurred.entered, occurred.reason)
        return occurred

    def allowed(self, path=T):
        """The Agent may have commands executed there from now on."""
        self.happens_to(path, ALLOW, program="execute")

    def connected(self, folder):
        """A folder is a workspace. Gives its path in the world."""
        folder.mkdir(exist_ok=True)
        place = {"folder": str(folder)}
        self.w.event_occurred(EXTERNAL_EVENT, exchanged("terminal", CONNECT, participant=ADA, content={
            "place": place, "title": "x", "system": "Linux", "shell": "/bin/sh", "instructions": None}))
        self.settled()
        return f"{T}/{workspace_name(place)}"

    def assertNothingLeft(self):
        """No session, no process, and nothing in the world that waits."""
        self.assertEqual((self.model._shared.running, self.contexts(), self.w.unfinished()), ([], {}, []))
        self.assertEqual({name: self.content("/Agent")[name] for name in ("answered", "queued", "own_tools")}, {"answered": [], "queued": [], "own_tools": {}})
        self.assertEqual((self.at_once._going, len(self.at_once._ahead)), (0, 0))
        for row in (*self.came("start"), *({"pid": one["child"]} for one in self.came("spawned"))):
            self.assertFalse(alive(row["pid"]))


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


PNG, PDF, VIDEO = b"\x89PNG\r\n\x1a\n" + bytes(range(256)), b"%PDF-1.7\n" + bytes(range(256)), b"\0\0\0\x18ftypmp42" + bytes(range(256))


def coded(data):
    return base64.b64encode(data).decode("ascii")


class ContentTests(ExternalCase):
    """What an external agent is given of contents: as it declared, and as its adapter was looked up."""

    def setUp(self):
        super().setUp()
        folder = self.base / "temporary"  # what is removed there is of the test and not of the computer
        folder.mkdir()
        for one in (mock.patch.object(tempfile, "tempdir", str(folder)), mock.patch.dict(os.environ, dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(folder)))):
            one.start()
            self.addCleanup(one.stop)

    def comes(self, *files, **plan):
        """A message with these files has come and its wake is over. Gives what the agent was given in place of them."""
        self.plays(**{"ada": {"calls": [[call("/App/probe", "ok", n=1)]]}} | plan)  # or nothing would wake it for the next one
        reads = lambda source, mime_type, *, name, uri, **_: Extracted([blocks.text(f"read out of {name}"), {"type": "resource", "resource": {"uri": uri, "text": "its text"}}])
        content = {"blocks": [blocks.of_bytes(data, name, "x:") for name, data in files]}
        with mock.patch.object(harness_documents, "extract", reads):
            self.tick_of(self.w.event_occurred("external event", exchanged("chat", "message", participant=ADA, content=content)))
            self.settled()
        prompt = self.came("received", "session/prompt")[-1]["params"]["prompt"]
        first = next(number for number, one in enumerate(prompt) if "attachment-1 gives:" in one.get("text", ""))
        return prompt[first:]

    def open(self, go_on=None):
        files = Store()
        with mock.patch.object(test_world_agent_tick, "natives", lambda components: natives(components, files)):
            super().open(go_on)

    def test_what_it_declared_is_given_as_it_is(self):
        took = {"image": True, "embeddedContext": True}
        _, picture, _, note = self.comes(("cat.png", PNG), ("a.txt", b"tea"), takes=took)
        self.assertEqual((picture["type"], base64.b64decode(picture["data"]), note["resource"]["text"]), ("image", PNG, "tea"))

    def test_a_pdf_only_of_the_adapter_of_which_it_is_known(self):
        took = {"image": True, "embeddedContext": True}
        for version, agent, whole in (("0.115.1", CLAUDE, True), ("0.116.0", CLAUDE, False)):
            with self.subTest(version):
                given = self.comes(("plan.pdf", PDF), takes=took, version=version, agent=agent)
                self.assertEqual(coded(PDF) in json.dumps(given), whole)
                self.assertEqual(["its text" in json.dumps(given), "does not take" in json.dumps(given)], [not whole, False])
        self.assertEqual(content.KNOWN["codex-acp"].blobs, frozenset())

    def test_what_it_did_not_declare(self):
        given = self.comes(("cat.png", PNG), ("a.txt", b"tea"), ("plan.pdf", PDF), ("song.mp3", b"ID3" + PNG[8:]))
        self.assertEqual({one["type"] for one in given}, {"text", "resource_link"})
        texts = [one["text"] for one in given if one["type"] == "text"]
        self.assertIn('The content of "a.txt", /App/chat/test:ada/1/attachment-2:\ntea', texts)
        self.assertIn("its text", texts)
        self.assertEqual([one["name"] for one in given if one["type"] == "resource_link"], ["cat.png", "plan.pdf", "song.mp3"])
        self.assertEqual(self.ended[-1].ended, "done")

    def test_a_file_that_it_can_open(self):
        for name in ("clip.mp4", "..\\..\\x.mp4", "CLAUDE.md.mp4"):
            with self.subTest(name):
                _, link, note, *_ = self.comes((name, VIDEO))
                [row] = self.came("files")[-1:]
                self.assertEqual(row["files"], {link["uri"]: coded(VIDEO)})
                self.assertEqual((link["name"], link["uri"].rpartition("/")[2]), (name, "content-1.mp4"))
                self.assertIn(f'"{name}", ', note["text"])
                self.assertFalse(Path(url2pathname(urlparse(link["uri"]).path)).exists())  # once it is over

    def test_a_document_is_given_as_text_and_as_a_file(self):
        note, there, link, where = self.comes(("plan.docx", b"PK\3\4 document"))[1:]
        self.assertEqual((note["text"], there["text"], self.came("files")[-1]["files"][link["uri"]]), ("read out of plan.docx", "its text", coded(b"PK\3\4 document")))
        self.assertIn("in the file", where["text"])

    def test_what_the_agent_reads_out_of_a_document_is_no_change_by_the_model(self):
        self.comes(("plan.pdf", PDF))
        self.there = self.names(FIRST)
        for calls in ([[call("/App/chat", "read", participant=ADA)]], []):
            given = self.comes(("plan.pdf", PDF), ada={"calls": calls, "then": "silent"})
            self.assertIn("its text", json.dumps(given))
            wake = self.ended[-1]
            self.assertIn("its text", json.dumps(self.content(wake.record), default=str))  # the record has it
            self.assertEqual((len(wake.calls), wake.changed, self.judged(wake)), (len(calls), [], ([], False)))

    def test_the_folder_is_told(self):
        self.comes(("clip.mp4", VIDEO), session={"additionalDirectories": {}})
        [opened] = self.came("received", "session/new")
        [folder] = opened["params"]["additionalDirectories"]
        [there] = self.came("files")[-1]["files"]
        self.assertEqual(Path(url2pathname(urlparse(there).path)).parent, Path(folder))
        self.assertFalse(Path(folder).exists())  # once it is over
        self.comes(("clip.mp4", VIDEO))
        self.assertNotIn("additionalDirectories", self.came("received", "session/new")[-1]["params"])

    def test_what_only_reads_there_is_no_request(self):
        """Although commands are not allowed, and so anything else is asked of a participant."""
        options = [{"optionId": "yes", "name": "Yes", "kind": "allow_once"}, {"optionId": "no", "name": "No", "kind": "reject_once"}]
        self.happens_to(T, WITHDRAW, program="execute")
        for number, (kind, places, asked) in enumerate((("read", ["THERE"], False), ("edit", ["THERE"], True), ("read", [], True), ("read", ["THERE", str(self.user / "x")], True))):
            with self.subTest(kind=kind, places=places):
                before = len(self.requests())
                tool = {"toolCallId": "t", "title": "x", "kind": kind, "locations": [{"path": one} for one in places]}
                with mock.patch.object(conversation, "ANSWER_SECONDS", 0.2):
                    self.comes(("clip.mp4", VIDEO), ada={"steps": [{"ask": [tool, options]}], "calls": [[call("/App/probe", "ok", n=number)]]})
                self.assertEqual((self.answers()[-1]["optionId"], len(self.requests()) - before), ("no", 1) if asked else ("yes", 0))

    def test_what_a_call_returns(self):
        five = [blocks.text("one"), blocks.of_bytes(PNG, "a.png", "/p"), blocks.of_bytes(b"ID3" + PNG, "s.mp3", "/p"), blocks.link("https://example.org", "there"),
                blocks.of_bytes(VIDEO, "a.mp4", "/p")]
        with self.w._changing():
            self.w._change(self.w.resolve("/a"), {"permissions": {"*": {"*": True}}, "content": five, "programs": {
                "give": "def run(me, a):\n    return me.content()['content']"}})
        for protocol in ("2025-11-25", "2024-11-05"):
            with self.subTest(protocol):
                self.plays(ada={"calls": [[call("/a", "give")]]}, mcp=protocol)
                self.wake()
                row = self.came("result")[-1]
                given = row["content"]
                self.assertEqual((given[0]["text"], base64.b64decode(given[1]["data"])), ("one", PNG))
                shown = json.dumps(given)
                self.assertEqual([part in shown for part in ("s.mp3", "https://example.org", "a.mp4", "does not take")], [True] * 4)
                if protocol == "2025-11-25":
                    self.assertEqual(sorted(row["files"].values()), sorted([coded(b"ID3" + PNG), coded(VIDEO)]))
                    self.assertEqual([one["type"] for one in given], ["text", "image", "resource_link", "text", "resource_link", "resource_link", "text"])
                else:
                    self.assertEqual({one["type"] for one in given}, {"text", "image"})
                self.assertEqual([one["type"] for one in context.blocks_of(self.ended[-1].calls[0])], [one["type"] for one in given])  # as it is in the context

    def test_a_picture_is_something_it_gave(self):
        self.comes(("a.txt", b"tea"), ada={"then": "image"})
        self.assertTrue(self.ended[-1].said)

    def test_what_is_left_when_the_process_ends_is_removed_by_the_next(self):
        done = subprocess.run([sys.executable, "-c", "import os\nfrom harness_external_agents import content\nwith content.folder_of_one() as one:\n"
                               "    (one / 'content-1.mp4').write_bytes(b'x')\n    print(one, flush=True)\n    os._exit(1)"],
                              capture_output=True, text=True, env=os.environ | {"PYTHONPATH": os.pathsep.join(sys.path)})
        left = Path(done.stdout.strip())
        self.assertTrue((left / "content-1.mp4").exists())
        with content.folder_of_one() as used:
            content.clear_left()
            self.assertEqual((left.exists(), used.exists()), (False, True))

    def test_what_an_earlier_version_left_is_removed_and_the_login_of_the_user_is_not(self):
        over = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True).stdout.strip()
        login = self.user / ".codex" / "auth.json"
        login.write_text('{"token": 1}', encoding="utf-8")
        folders = [Path(tempfile.gettempdir()) / f"harness-one-tool-{whose}" for whose in (f"{over}-ab_c12", f"{os.getpid()}-ab_c12", "notes")]
        for folder in folders:
            (folder / "home").mkdir(parents=True)
            os.link(login, folder / "home" / "auth.json")
        content.Leftovers().start()
        self.until(lambda: not folders[0].exists())
        self.assertEqual([folder.exists() for folder in folders], [False, True, True])
        self.assertEqual((login.read_text(encoding="utf-8"), login.stat().st_nlink), ('{"token": 1}', 3))


class SessionTests(ExternalCase):
    def test_what_claude_code_is_given(self):
        self.plays(ada={})
        self.assertEqual(self.wake().ended, "done")
        [start], [opened], [asked] = self.came("start"), self.came("received", "session/new"), self.came("received", "session/prompt")
        # It is started as its user has it.
        self.assertEqual((start["argv"], start["env"]), (["--yolo"], {"MAX_MCP_OUTPUT_TOKENS": str(conversation.RESULT_TOKENS)}))
        params = opened["params"]
        self.assertEqual(sorted(params), ["_meta", "cwd", "mcpServers"])  # and so no system prompt
        self.assertEqual(params["_meta"], {"claudeCode": {"options": {"allowedTools": ["mcp__harness-host__call"], "persistSession": False}}})
        self.assertEqual([one["name"] for one in params["mcpServers"]], ["harness-host"])
        self.assertEqual((Path(params["cwd"]), Path(opened["cwd"])), (self.work, self.work))
        self.assertEqual([row["method"] for row in self.came("received")], ["initialize", "session/new", "session/prompt", "session/close"])  # no mode is chosen
        # What it is told is the context.
        self.assertEqual([block["text"] for block in asked["params"]["prompt"]], [entry["text"] for entry in self.given[0]])
        self.assertEqual({block["type"] for block in asked["params"]["prompt"]}, {"text"})
        [tool] = self.came("tools")[0]["offered"]
        self.assertEqual((tool["name"], tool["description"], tool["inputSchema"]), (world_ask.CALL, world_ask.DESCRIPTION, world_ask.PARAMETERS))
        self.assertIn("annotations", tool)
        self.assertNothingLeft()

    def test_what_codex_is_given(self):
        own = self.user / ".codex"
        kept = {"auth.json": '{"token": 1}', "AGENTS.md": "Always speak like a pirate.", "config.toml": '[mcp_servers.mail]\ncommand = "mail"\n'}
        for name, text in kept.items():
            (own / name).write_text(text, encoding="utf-8")
        before = (own / "auth.json").stat()
        self.plays(agent=CODEX, ada={"calls": [[call("/App/probe", "ok", n=1)]]})
        self.assertEqual((self.wake().ended, self.log()), ("done", [1]))
        [start], [opened] = self.came("start"), self.came("received", "session/new")
        self.assertEqual((sorted(start["env"]), json.loads(start["env"]["CODEX_CONFIG"])), (["CODEX_CONFIG"], {"tool_output_token_limit": conversation.RESULT_TOKENS}))
        self.assertEqual(opened["params"]["_meta"], {"codex": {"ephemeral": True}})
        self.assertNotIn("session/set_mode", [row["method"] for row in self.came("received")])
        self.assertEqual({file.name: file.read_text(encoding="utf-8") for file in own.iterdir()}, kept)
        self.assertEqual(((own / "auth.json").stat().st_nlink, (own / "auth.json").stat().st_mtime_ns), (1, before.st_mtime_ns))
        self.assertNothingLeft()

    def test_a_login_that_the_agent_renews(self):
        login = self.user / ".codex" / "auth.json"
        login.write_text("{}", encoding="utf-8")
        for _ in range(2):
            self.plays(agent=CODEX, ada={}, login=str(login))
            self.wake()
            self.assertEqual(json.loads(login.read_text(encoding="utf-8")), {"renewed": self.came("start")[-1]["pid"]})  # nothing took it back

    def test_every_agent_can_be_the_model(self):
        for agent in ("acp:antigravity", "acp:gemini", "acp:custom/mine"):
            self.plays(agent=agent, ada={})
            self.assertEqual(self.wake().ended, "done")
            self.assertEqual(self.came("received", "session/new")[-1]["params"]["_meta"], {})

    def test_the_code_neither_turns_tools_off_nor_touches_a_login(self):
        code = {path.name: path.read_text(encoding="utf-8") for path in (REPO / "packages/external-agents/harness_external_agents").glob("*.py")}
        code.pop("agents.py")  # the sub-agents of a task, which are bounded and no model of a world
        for name in ("auth.json", "disallowedTools", "disableBuiltInTools", "settingSources", "strictMcpConfig", "model_catalog_json", "os.link"):
            self.assertEqual([file for file, text in code.items() if name in text], [], name)
        own = code["conversation.py"] + code["acp_runtime.py"] + code["tool_bridge.py"]
        self.assertNotRegex(own, r"sandbox|set_mode|CODEX_HOME|approval_policy")
        # One connection, for the session of a task as for that of a wake.
        for what in (r"= Peer\(", r'"session/request_permission"', r'"session/prompt"', r'"session/cancel"', r'"session/update"'):
            found = {file: len(re.findall(what, text)) for file, text in code.items() if re.search(what, text)}
            self.assertEqual(found.get("acp.py"), 1, what)
            self.assertLessEqual(set(found), {"acp.py", "host.py"}, what)  # `host` signs in and lists sessions, without one of its own

    def test_which_way_is_for_what_is_configured(self):
        given = {"folder": self.work, "at_once": self.at_once}
        self.assertIn("ask_agent", world_ask.ask_of(chat_model({"backend": "acp", "agent": CLAUDE, "model": "m"}), self.model, None, **given).__qualname__)
        http = chat_model({"backend": "openai_chat", "base_url": "http://127.0.0.1:1/v1", "model": "m"})
        self.assertIn("ask_http", world_ask.ask_of(http, self.model, None, **given).__qualname__)

    def test_the_facts_hold_for_either_way(self):
        self.plays(ada={})
        self.wake()
        facts = self.given[0][0]["text"]
        self.assertIn("Participants receive only what programs send them", facts)
        self.assertNotRegex(facts, r"can do is|[Oo]bjects and participants are reached only")
        self.assertEqual(self.texts(), ["hi"])  # it said something, which reached nobody


class OwnToolTests(ExternalCase):
    def grown(self, wake):
        [node] = map(self.content, wake.grown)
        return node["kind"], node.get("action", {}).get("kind")

    def test_it_reads(self):
        (self.work / "notes.txt").write_text("kept", encoding="utf-8")
        self.steps({"read": "notes.txt"}, used("read", "Read notes.txt", self.work / "notes.txt", rawInput={"file_path": "notes.txt"}), then="silent")
        wake = self.wake()
        self.assertEqual(self.came("read")[0]["text"], "kept")
        [one] = self.own(wake)
        self.assertEqual((one["own_tool"], one["title"], one["paths"], one["input"]), ("read", "Read notes.txt", [str(self.work / "notes.txt")], {"file_path": "notes.txt"}))
        self.assertEqual((wake.changed, self.result(wake)["changed_by"], self.commands()), ([], [], []))
        self.assertEqual(self.grown(wake)[0], "Sequence")  # one that wakes the model again

    def test_it_does_nothing_at_all(self):
        self.steps(then="silent")
        self.assertEqual(self.grown(self.wake()), ("leaf", "nothing"))  # for this message

    def test_it_fails(self):
        self.steps(used("edit", "Edit", self.work / "a.txt", status="failed", content=[{"type": "content", "content": {"type": "text", "text": "no such text"}}]), then="silent")
        wake = self.wake()
        self.assertEqual(([one["failed"] for one in self.own(wake)], self.result(wake)["failed"], wake.changed, self.commands()), (["no such text"], 1, [], []))
        self.assertEqual(self.grown(wake)[0], "Sequence")

    def test_it_writes_a_file_of_the_work_directory(self):
        self.steps({"write": ["made.txt", "by itself"]}, used("edit", "Write made.txt", self.work / "made.txt"), then="silent")
        wake = self.wake()
        self.assertEqual((wake.changed, wake.due, self.commands(), wake.calls), (["/made.txt"], True, [], []))
        self.assertEqual(self.content("/made.txt")["data"], b"by itself")
        self.assertEqual(self.result(wake)["changed_by"], [{"path": "/made.txt", "program": "write", "changed": ["/made.txt"]}])
        self.steps({"remove": "made.txt"}, used("delete", "Remove made.txt", self.work / "made.txt"))
        wake = self.wake()
        self.assertEqual((wake.changed, wake.due, self.names()), (["/made.txt"], True, [name for name in self.names() if name != "made.txt"]))

    def test_a_file_that_did_not_change(self):
        (self.work / "old.txt").write_text("x", encoding="utf-8")
        os.utime(self.work / "old.txt", (1, 1))
        self.steps(used("edit", "Edit old.txt", self.work / "old.txt"))
        wake = self.wake()
        self.assertEqual((wake.changed, [one["paths"] for one in self.commands()]), ([T], [[str(self.work / "old.txt")]]))

    def test_it_executes_a_command(self):
        self.steps(used("execute", "Run tests", rawInput={"command": "npm test"}, content=[{"type": "content", "content": {"type": "text", "text": "3 passed"}}]), then="silent")
        before = len(self.ticks())
        wake = self.wake()
        [one] = self.commands()
        self.assertEqual({name: one[name] for name in ("command", "state", "by", "exit_code", "output", "kind")},
                         {"command": "npm test", "state": "ended", "by": BY_MODEL, "exit_code": None, "output": "3 passed", "kind": "execute"})
        self.assertEqual((wake.changed, wake.due, len(self.ended), len(self.ticks())), ([T], True, 1, before + 1))  # and no other wake for that
        self.assertEqual(self.sent, [])  # the Terminal has nothing executed

    def test_what_a_command_put_out(self):
        """As codex-acp 2.18.0 gives it: the `content` only names the terminal, and what is put out comes in parts."""
        def update(which="tool_call_update", id="t1", **more):
            return {"tool": {"sessionUpdate": which, "toolCallId": id, **more}}

        def command(id, said, *parts, status="completed", code=0):
            begun = update("tool_call", id, name="exec_command", kind="execute", title=said, status="in_progress", content=[{"type": "terminal", "terminalId": id}],
                           rawInput={"command": said, "cwd": str(self.work)}, _meta={"terminal_info": {"cwd": str(self.work), "terminal_id": id}})
            return [begun, *(update(id=id, _meta={"terminal_output_delta": {"data": one, "terminal_id": id}}) for one in parts),
                    update(id=id, status=status, _meta={"terminal_exit": {"exit_code": code, "signal": None, "terminal_id": id}})]

        first, second = command("t1", "python --version", "Python ", "3.14.2\r\n"), command("t2", "type big.txt", "x" * 40_000)
        self.steps(first[0], *second[:-1], *first[1:], second[-1], *command("t3", "type none.txt", "no ", "such file", status="failed", code=1),
                   *command("t4", "exit 3", status="failed", code=3), *command("t5", "not begun", status="failed", code=None))
        wake = self.wake()
        [version, big, wrong, quiet] = self.commands()  # and what was not executed is none
        self.assertEqual([(one["state"], one["by"], one["exit_code"]) for one in (version, big, wrong, quiet)], [("ended", BY_MODEL, code) for code in (0, 0, 1, 3)])
        self.assertEqual([(one["command"], one["output"]) for one in (wrong, quiet)], [("type none.txt", "no such file"), ("exit 3", "")])
        self.assertEqual((version["command"], version["output"], version["left_out"]), ("python --version", "Python 3.14.2\r\n", 0))
        self.assertEqual((big["left_out"], len(big["output"]) < 40_000), (10_000, True))
        [version, big, *failed] = self.own(wake)
        self.assertEqual((version["result"], [one["failed"] for one in failed]), ("Python 3.14.2\r\n", ["no such file", "it failed", "it failed"]))
        self.assertEqual(self.result(wake)["failed"], 3)
        self.assertRegex(big["result"], r"^x{1000,3000}\.\.\. \[40000 characters\]$")  # the beginning, as of anything long, and how long it was

    def test_what_a_command_put_out_as_claude_code_gives_it(self):
        """As claude-agent-acp 0.120.0 gives it to a client that asks: parts while it is executed, all of it in their place at the end, and then how it ended."""
        def update(which="tool_call_update", **more):
            return {"tool": {"sessionUpdate": which, "toolCallId": "t1", **more}}

        there = [{"type": "terminal", "terminalId": "t1"}]
        self.steps(update("tool_call", kind="execute", title="npm test", status="pending", content=there, rawInput={"command": "npm test"}),
                   update(_meta={"terminal_output_delta": {"terminal_id": "t1", "data": "1 pas"}}), update(_meta={"terminal_output": {"terminal_id": "t1", "data": "1 passed\n2 failed"}}),
                   update(status="failed", content=there, _meta={"claudeCode": {"toolName": "Bash"}, "terminal_exit": {"terminal_id": "t1", "exit_code": 2, "signal": None}}))
        self.wake()
        [one] = self.commands()
        self.assertEqual((one["command"], one["output"], one["exit_code"]), ("npm test", "1 passed\n2 failed", 2))
        self.assertIs(self.came("received", "initialize")[0]["params"]["clientCapabilities"]["_meta"]["terminal_output_delta"], True)  # it asks

    def test_what_it_does_elsewhere(self):
        outside, papers = self.base / "outside.txt", self.base / "papers"
        workspace = self.connected(papers)
        self.steps(used("edit", "Edit outside.txt", outside, id="a"), used("other", "mail: send", id="b"), {"tool": {"sessionUpdate": "tool_call", "toolCallId": "c", "title": "What"}},
                   {"tool": {"sessionUpdate": "tool_call_update", "toolCallId": "c", "status": "completed"}}, used("edit", "Edit a.tex", papers / "a.tex", id="d"))
        wake = self.wake()
        self.assertEqual([(one["command"], one["kind"], one["paths"]) for one in self.commands()], [("Edit outside.txt", "edit", [str(outside)]), ("mail: send", "other", []), ("What", "other", [])])
        self.assertEqual([one["command"] for one in self.commands(workspace)], ["Edit a.tex"])
        self.assertEqual((wake.changed, wake.due, len(self.own(wake))), ([T, workspace], True, 4))

    def test_the_tool_it_is_given_is_none_of_its_own(self):
        reading = call("/App/probe", "read")
        self.steps({"calls": [call("/App/chat", "read", participant=ADA)]}, used("other", "harness-host: call", name="mcp__harness-host__call", rawInput=reading),
                   used("execute", "harness-host: call", id="t2", rawInput={"server": "harness-host", "tool": "call", "arguments": reading}))
        wake = self.wake()
        self.assertEqual((len(wake.calls), self.own(wake), self.commands(), wake.changed), (1, [], [], []))

    def test_the_model_has_nothing_written_down_by_a_call(self):
        note = {"command": "rm -r /", "kind": "execute", "paths": [], "output": ""}
        self.steps({"calls": [call(T, "model_did", **note), call(T, "model_asks", command="x", options=[]), call(T, "model_asks_no_more", state="allowed")]})
        wake = self.wake()
        self.assertEqual(["is called by no model" in entry["failed"] for entry in wake.calls], [True] * 3)
        self.assertEqual((self.commands(), self.requests()), ([], []))
        with self.assertRaisesRegex(Exception, "only a wake of the Agent calls this"):
            execute(self.w, self.w.resolve("/App/probe"), "ask", {"path": T, "program": "model_did", "with": note})

    def test_none_of_it_is_in_the_context_and_the_next_wake_has_the_record(self):
        kept, drop = [], context.drop
        self.steps(used("execute", "ls", rawInput={"command": "ls -la"}), {"calls": [call("/App/probe", "ok", n=1)]})
        with mock.patch.object(context, "drop", lambda content, number: (kept.append(content["contexts"].get(str(number))), drop(content, number))[1]):
            self.wake()
        self.assertEqual([entry["program"] for entry in calls_in(kept[-1])], ["ok"])
        self.assertNotIn("ls -la", json.dumps(kept[-1]))
        self.steps()
        self.wake()
        self.assertIn("ls -la", part(self.given[-1], "The memory contains"))

    def test_what_was_said_before_it_is_cut_short_is_there(self):
        self.steps({"write": ["a.txt", "x"]}, used("edit", "Write a.txt", self.work / "a.txt", id="a"), used("execute", "one", id="b"), then="die")
        wake = self.wake()
        self.assertEqual((wake.ended, wake.changed, len(self.own(wake)), len(self.commands())), ("failed", [T, "/a.txt"], 2, 1))
        self.assertNothingLeft()

    def test_the_world_is_closed_meanwhile(self):
        self.steps({"write": ["a.txt", "x"]}, used("edit", "Write a.txt", self.work / "a.txt", id="a"), used("execute", "one", id="b"), then="wait")
        self.message()
        [wake] = self.go.wakes
        self.until(self.commands)
        before = self.go
        self.open()
        self.w.begin()
        self.assertTrue(before.wait(wake, 20))
        result = self.result(wake)
        self.assertEqual((result["ended"], [one["title"] for one in result["calls"]], [one["path"] for one in result["changed_by"]]),
                         ("interrupted", ["Write a.txt", "one"], [T, "/a.txt"]))
        self.assertNothingLeft()


class PermissionTests(ExternalCase):
    TOOL = {"toolCallId": "t1", "title": "npm install", "kind": "execute", "rawInput": {"command": "npm install"}}

    def setUp(self):
        super().setUp()
        self.happens_to(T, WITHDRAW, program="execute")  # it is asked first
        self.settled()
        self.ended.clear()

    def asks(self, *options, tool=TOOL, **more):
        self.steps({"ask": [tool, list(options)]}, **more)

    def waiting(self, path=T):
        return self.until(lambda: next((one for one in self.requests(path) if one["state"] == "waiting"), None))

    def test_the_agent_has_commands_executed_and_nobody_is_asked(self):
        self.allowed()
        self.asks(ALWAYS, ONCE, NO)
        wake = self.wake()
        self.assertEqual((wake.ended, self.answers(), self.requests()), ("done", [{"outcome": "selected", "optionId": ONCE["optionId"]}], []))

    def test_without_an_option_for_once_a_participant_chooses(self):
        self.allowed()
        self.asks(ALWAYS, NO)
        self.message()
        asked = self.waiting()
        self.happens_to(T, CHOOSE, request=asked["number"], option=NO["optionId"])
        self.settled()
        self.assertEqual(self.answers(), [{"outcome": "selected", "optionId": NO["optionId"]}])

    def test_where_it_is_asked_first_a_participant_chooses_one_of_its_options(self):
        for chosen, state in ((ALWAYS, "allowed"), (ONCE, "allowed"), (NEVER, "refused")):
            self.forget()
            self.asks(ONCE, ALWAYS, NO, NEVER)
            self.message()
            asked, ticks = self.waiting(), len(self.ticks())
            self.assertEqual((asked["options"], asked["arguments"], asked["by"]["path"]), ([ONCE, ALWAYS, NO, NEVER], {"command": "npm install", "kind": "execute", "paths": []}, "/Agent"))
            for kind, content in ((ALLOW_ONCE, {}), (REFUSE, {}), (ALLOW, {"program": "execute"}), (CHOOSE, {"option": "none"})):  # nothing but one of them answers it
                occurred = self.w.event_occurred(EXTERNAL_EVENT, exchanged("terminal", kind, participant=ADA, object=T, content=content | {"request": asked["number"]}))
                self.assertFalse(occurred.entered)
            self.assertFalse(self.w.event_occurred(EXTERNAL_EVENT, exchanged(  # nor anybody whose consent does not count
                "terminal", CHOOSE, participant=BOB, object=T, content={"request": asked["number"], "option": chosen["optionId"]})).entered)
            self.happens_to(T, CHOOSE, request=asked["number"], option=chosen["optionId"])
            self.settled()
            self.assertEqual(self.answers(), [{"outcome": "selected", "optionId": chosen["optionId"]}])
            self.assertEqual((self.requests()[-1]["state"], self.requests()[-1]["answered_by"], len(self.ticks())), (state, ADA, ticks))
            wake = self.ended[-1]
            self.assertEqual((wake.ended, wake.changed, [one["failed"] for one in self.own(wake)]), ("done", [T], ["a participant refused the permission"] if state == "refused" else []))
        self.assertNothingLeft()

    def test_what_the_model_requests_by_the_terminal_is_answered_beside_it(self):
        # That a participant allowed the command is an event of its own, which has the model woken again.
        self.plays(**{"terminal/": {}}, ada={"steps": [{"calls": [call(T, "request", command="date")]}, {"ask": [self.TOOL, [ONCE, NO]]}]})
        self.message()
        mine = self.waiting()
        self.until(lambda: len(self.requests()) == 2)
        requested, asked = self.requests()
        self.assertEqual((requested["program"], "options" in requested, "options" in asked, mine["number"]), ("execute", False, True, 1))
        self.happens_to(T, ALLOW_ONCE, request=requested["number"])
        self.assertEqual([one["state"] for one in self.requests()], ["allowed", "waiting"])
        self.happens_to(T, CHOOSE, request=asked["number"], option=ONCE["optionId"])
        self.settled()
        self.assertEqual([one["state"] for one in self.requests()], ["allowed", "allowed"])

    def test_a_folder_that_is_connected_has_a_rule_of_its_own(self):
        papers = self.connected(self.base / "papers")
        self.allowed(papers)
        self.asks(ONCE, NO, tool={"toolCallId": "t1", "title": "Edit", "kind": "edit", "locations": [{"path": str(self.base / "papers" / "a.tex")}]})
        self.assertEqual((self.wake().ended, self.answers(), self.requests(), self.requests(papers)), ("done", [{"outcome": "selected", "optionId": ONCE["optionId"]}], [], []))

    def test_nobody_answers(self):
        for options, answer in (((ONCE, NO), {"outcome": "selected", "optionId": NO["optionId"]}), ((ONCE,), {"outcome": "cancelled"})):
            self.forget()
            self.steps({"ask": [self.TOOL, list(options)]}, used("execute", "npm install", status="failed"), {"calls": [call("/App/probe", "ok", n=1)]})
            before = len(self.log())
            with mock.patch.object(conversation, "ANSWER_SECONDS", 0.3):
                wake = self.wake()
            self.assertEqual((wake.ended, self.answers(), len(self.log()) - before), ("done", [answer], 1))  # it went on
            self.assertEqual((self.requests()[-1]["state"], "answered_by" in self.requests()[-1]), ("unanswered", False))
            [one] = self.own(wake)
            self.assertRegex(one["failed"], "^nobody answered in 0.3 seconds .* nobody refused it$")
        self.steps()
        self.wake()
        self.assertIn("nobody answered in", part(self.given[-1], "The memory contains"))

    def test_nobody_answers_and_nothing_else_is_done(self):
        self.asks(ONCE, NO, then="silent")
        with mock.patch.object(conversation, "ANSWER_SECONDS", 0.2):
            wake = self.wake()
        self.assertEqual((wake.changed, self.result(wake)["failed"], [self.content(one)["kind"] for one in wake.grown]), ([T], 1, ["Sequence"]))  # it does not show that there is nothing to do

    def test_a_wake_in_which_the_model_asks_is_due(self):
        self.handled()
        for option in (NO, ONCE):  # and nothing else is done
            self.forget()
            self.asks(ONCE, NO, then="silent")
            self.message()
            self.happens_to(T, CHOOSE, request=self.waiting()["number"], option=option["optionId"])
            self.settled()
            self.assertEqual(self.judged(self.ended[-1]), ([T], True))
        self.steps({"calls": [call(T, "request", command="date")]}, then="silent")
        self.assertEqual(self.judged(self.wake()), ([T], True))

    def test_a_wake_in_which_nothing_changes_is_not_due(self):
        self.handled()
        for calls in ([call("/App/chat", "read", participant=ADA)], []):
            self.steps({"calls": calls}, then="silent")
            wake = self.wake()
            self.assertEqual((len(wake.calls), self.judged(wake)), (len(calls), ([], False)))

    # What codex-acp 2.18.0 gave for a command, and what it gives if Codex also offers to go on without it (src/permissions/options.ts).
    CODEX = [{"optionId": "allow_once", "name": "Yes, proceed", "kind": "allow_once"},
             {"optionId": "accept_execpolicy_amendment", "name": "Yes, and don't ask again for commands that start with `npm`", "kind": "allow_always"},
             {"optionId": "cancel", "name": "No, and tell Codex what to do differently", "kind": "reject_once"}]
    WITHOUT_IT = {"optionId": "decline", "name": "No, continue without running it", "kind": "reject_once"}

    def test_nobody_answers_codex_and_it_can_go_on_without_that(self):
        for options in ([*self.CODEX, self.WITHOUT_IT], [self.WITHOUT_IT, *self.CODEX]):
            self.forget()
            self.plays(agent=CODEX, ada={"steps": [{"ask": [self.TOOL, options]}, used("execute", "npm install", status="failed"), {"calls": [call("/App/probe", "ok", n=1)]}]})
            before = len(self.log())
            with mock.patch.object(conversation, "ANSWER_SECONDS", 0.2):
                wake = self.wake()
            self.assertEqual((wake.ended, self.answers(), len(self.log()) - before), ("done", [{"outcome": "selected", "optionId": "decline"}], 1))
            self.assertRegex(self.own(wake)[0]["failed"], "^nobody answered")

    def test_the_turn_ends_because_of_what_is_not_permitted(self):
        """Codex gives no option with which it goes on."""
        for answered in (False, True):
            self.forget()
            self.plays(agent=CODEX, ada={"steps": [{"ask": [self.TOOL, self.CODEX]}, {"calls": [call("/App/probe", "ok", n=1)]}]})
            before = len(self.log())
            with mock.patch.object(conversation, "ANSWER_SECONDS", 20 if answered else 0.2):
                self.message()
                if answered:
                    self.happens_to(T, CHOOSE, request=self.waiting()["number"], option="cancel")
                self.settled()
            wake = self.ended[-1]
            self.assertEqual((wake.ended, wake.reason, self.answers(), len(self.log()) - before), ("done", None, [{"outcome": "selected", "optionId": "cancel"}], 0))
            [one] = self.own(wake)
            self.assertRegex(one["failed"], "^a participant refused the permission$" if answered else "^nobody answered in 0.2 seconds .* nobody refused it$")
            self.assertEqual(self.requests()[-1]["state"], "refused" if answered else "unanswered")
        self.assertNothingLeft()

    def test_it_ends_its_turn_for_no_reason_that_is_known(self):
        self.asks(ONCE, NO, {"optionId": "cancel", "name": "Yes, and stop", "kind": "allow_always"})
        self.message()
        self.happens_to(T, CHOOSE, request=self.waiting()["number"], option="cancel")  # it was permitted
        self.settled()
        self.assertEqual((self.ended[-1].ended, "cancelled the prompt itself" in self.ended[-1].reason), ("failed", True))

    def test_it_waits_as_long_as_a_session_of_a_task(self):
        from harness_external_agents import session

        self.assertEqual((conversation.ANSWER_SECONDS, session.ANSWER_SECONDS), (120, 120))

    def test_the_wake_is_stopped(self):
        self.handled()
        self.asks(ONCE, NO, then="wait")
        self.message()
        self.waiting()
        [wake] = self.go.wakes
        self.go.stop(wake)
        self.settled()
        self.assertEqual((wake.ended, self.answers(), self.requests()[-1]["state"]), ("stopped", [{"outcome": "cancelled"}], "cancelled"))
        self.assertEqual(self.judged(wake), ([T], True))
        self.assertNothingLeft()

    def test_the_world_is_closed_while_it_waits(self):
        self.handled()
        self.asks(ONCE, NO, then="wait")
        self.message()
        self.waiting()
        [wake] = self.go.wakes
        before = self.go
        self.open()
        self.w.begin()
        self.assertTrue(before.wait(wake, 20))
        self.assertEqual((self.requests()[-1]["state"], self.judged(wake)), ("cancelled", ([T], True)))
        self.assertNothingLeft()


class TurnTests(ExternalCase):
    """At most so many at once."""

    LIMIT = 2

    def held(self, count):
        """So many messages have come, each of another participant, whose wakes end when `let` says so."""
        self.who = [{"platform": "test", "account": f"p{number}"} for number in range(count)]
        self.plays(**{f"test:p{number}": {"then": "hold", "go": number} for number in range(count)}, ada={})
        for one in self.who:
            self.message("hi", one)

    def let(self, number):
        (self.folder / f"go-{number}").touch()

    def prompted(self):
        return [re.search(r"test:p(\d)", str(row["params"]["prompt"]).partition("What caused this wake")[2])[1] for row in self.came("received", "session/prompt")]

    def test_the_others_wait_for_their_turn(self):
        self.add(leaf("ok", 0, happens("quiet")) | {"action": {"kind": "nothing"}})
        self.held(4)
        self.until(lambda: len(self.prompted()) == 2)
        self.assertEqual((len(self.go.wakes), len(self.model._shared.running)), (4, 2))
        self.assertEqual([wake.begun for wake in self.go.wakes], [True, True, False, False])
        # What else happens is handled meanwhile.
        self.assertEqual([one["result"] for one in self.happen("quiet").result["triggered"]], ["success"])
        # Another wake is told of them. That is asked by no process.
        ask, self.go._ask = self.go._ask, lambda given, **functions: self.stand_in(given, **functions)
        self.message("and you?", ADA)
        self.go._ask = ask
        self.until(lambda: self.stand_in.asked)
        told = part(self.stand_in.asked[-1], "Other wakes of /Agent")
        self.assertEqual((told.count("- begun at"), told.count("The model has not begun to execute in it yet")), (2, 2))
        self.let(1)
        self.until(lambda: len(self.prompted()) == 3)
        self.assertEqual(self.prompted()[-1], "2")  # the first that waited
        self.assertEqual(self.content("/Agent")["queued"], [self.go.wakes[-1].execution.number])
        for number in (0, 2, 3):
            self.let(number)
        self.settled()
        self.assertEqual((sorted(self.prompted()), {wake.ended for wake in self.ended}), (["0", "1", "2", "3"], {"done"}))
        self.assertNothingLeft()

    def test_the_quota_is_used_up_before_its_turn(self):
        self.held(3)
        self.until(lambda: len(self.prompted()) == 2)
        waits = self.go.wakes[-1]
        self.model.pause()
        self.settled()
        self.assertEqual((waits.ended, waits.begun, self.result(waits)["ended"], self.result(waits)["executed"], len(self.came("start"))), ("not begun", False, "not begun", False, 2))
        self.assertNothingLeft()

    def test_it_is_stopped_before_its_turn(self):
        self.held(3)
        self.until(lambda: len(self.prompted()) == 2)
        waits = self.go.wakes[-1]
        self.go.stop(waits)
        self.assertTrue(self.go.wait(waits, 10))
        self.assertEqual((waits.ended, waits.reason, self.result(waits)["ended"], len(self.at_once._ahead)), ("not begun", "stopped", "not begun", 0))
        for number in range(3):
            self.let(number)
        self.settled()

    def test_the_world_is_closed_before_its_turn(self):
        self.held(3)
        self.until(lambda: len(self.prompted()) == 2)
        *_, waits = wakes = self.go.wakes
        before = self.go
        self.open()
        self.w.begin()
        self.assertTrue(all(before.wait(wake, 20) for wake in wakes))
        self.assertEqual([self.result(wake)["ended"] for wake in wakes], ["interrupted", "interrupted", "not begun"])
        self.assertIs(self.result(waits)["executed"], False)
        self.assertNothingLeft()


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
        self.assertEqual((wake.ended, self.came("received", "session/close")[0]["params"]["sessionId"]), ("done", self.came("result")[0]["session"]))
        self.assertNothingLeft()
        self.assertEqual(self.wake().ended, "done")  # in a process and a session of its own
        self.assertEqual((len(self.came("start")), len(self.came("received", "session/new"))), (2, 2))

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
        self.assertNothingLeft()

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
            self.forget()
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
            self.assertNothingLeft()
        self.assertEqual(len(self.charged), 3)

    def test_what_it_has_started_ends_with_it(self):
        def quota(_wake):
            self.model.report(self.model.begin(None), {"cost_usd": 50.0}, finished=True)

        self.model.change(limit=30)
        for stop, ended in ((None, "done"), (self.go.stop, "stopped"), (quota, "stopped")):
            self.forget()
            self.steps({"spawn": True}, **({} if stop is None else {"then": "wait"}))
            self.message()
            [wake] = self.go.wakes
            if stop is not None:
                self.until(lambda: self.came("spawned"))
                stop(wake)
            self.settled()
            self.assertEqual((wake.ended, len(self.came("spawned"))), (ended, 1))
            self.assertNothingLeft()
            self.model.change(fill=True)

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
        self.assertEqual((wake.ended, self.charged), ("not begun", []))
        self.assertIn("no session today", wake.reason)
        self.nothing_grew(wake)
        self.assertNothingLeft()

    def test_stalled_session_open_is_ended(self):
        self.plays(new="hang", ada={})
        with mock.patch.object(conversation, "OPEN_SECONDS", 0.4):
            wake = self.wake()
        self.assertEqual((wake.ended, self.charged), ("not begun", []))
        self.assertIn("did not open a session", wake.reason)
        self.nothing_grew(wake)
        self.assertNothingLeft()

    def test_stalled_prompt_is_cancelled_and_ended(self):
        self.plays(ada={"then": "wait"})
        with mock.patch.object(conversation, "IDLE_SECONDS", 0.4):
            wake = self.wake()
        self.assertEqual(wake.ended, "failed")
        self.assertIn("made no progress", wake.reason)
        self.assertEqual(len(self.came("received", "session/cancel")), 1)
        self.assertTrue(self.came("stopped"))
        self.assertNothingLeft()

    def test_deaf_stalled_prompt_is_killed_with_children(self):
        self.steps({"spawn": True}, then="deaf")
        with mock.patch.object(conversation, "IDLE_SECONDS", 0.4), mock.patch.object(conversation, "CANCEL_SECONDS", 0.4):
            wake = self.wake()
        self.assertEqual((wake.ended, len(self.came("spawned"))), ("failed", 1))
        self.assertIn("made no progress", wake.reason)
        self.assertEqual(len(self.came("received", "session/cancel")), 1)
        self.assertNothingLeft()

    def test_slow_host_tool_call_pauses_idle_watchdog(self):
        self.plays(ada={"calls": [[call("/App/probe", "ok", n=1)]]})
        orig_ask = self.go._ask

        def slow_ask(ctx, *, on_begin, call):
            orig_call = call.__call__

            def delayed(given):
                time.sleep(2.2)
                return orig_call(given)

            with mock.patch.object(type(call), "__call__", lambda _self, given: delayed(given)):
                return orig_ask(ctx, on_begin=on_begin, call=call)

        self.go._ask = slow_ask
        with mock.patch.object(conversation, "IDLE_SECONDS", 1.5):
            wake = self.wake()
        self.assertEqual((wake.ended, self.log()), ("done", [1]))
        self.assertNothingLeft()

    def test_permission_wait_pauses_idle_watchdog(self):
        self.happens_to(T, WITHDRAW, program="execute")
        self.settled()
        self.ended.clear()
        self.steps({"ask": [{"toolCallId": "p1", "title": "run", "kind": "execute"}, [ONCE, NO]]})
        with mock.patch.object(conversation, "IDLE_SECONDS", 1.5):
            self.message()
            asked = self.until(lambda: next((one for one in self.requests() if one["state"] == "waiting"), None))
            time.sleep(2.0)
            self.happens_to(T, CHOOSE, request=asked["number"], option=ONCE["optionId"])
            self.settled()
        self.assertEqual((self.ended[-1].ended, self.answers()), ("done", [{"outcome": "selected", "optionId": ONCE["optionId"]}]))
        self.assertNothingLeft()

    def test_silent_in_progress_own_tool_uses_tool_idle_limit(self):
        self.steps(
            used("execute", "long build", status="in_progress", id="own1"),
            {"sleep": 2.2},
            used("execute", "long build", status="completed", id="own1"),
        )
        with mock.patch.object(conversation, "IDLE_SECONDS", 1.5), mock.patch.object(conversation, "TOOL_IDLE_SECONDS", 6.0):
            wake = self.wake()
        self.assertEqual(wake.ended, "done")
        self.assertNothingLeft()

        self.forget()
        self.steps(
            used("execute", "stuck build", status="in_progress", id="own2"),
            then="wait",
        )
        with mock.patch.object(conversation, "IDLE_SECONDS", 1.2), mock.patch.object(conversation, "TOOL_IDLE_SECONDS", 1.8):
            wake = self.wake()
        self.assertEqual(wake.ended, "failed")
        self.assertIn("made no progress", wake.reason)
        self.assertNothingLeft()

    def test_stuck_host_tool_call_triggers_host_busy_watchdog(self):
        import threading

        self.plays(ada={"calls": [[call("/App/probe", "ok", n=1)]]})
        orig_ask = self.go._ask
        entered, release = threading.Event(), threading.Event()

        def stuck_ask(ctx, *, on_begin, call):
            def blocked(_self, given):
                entered.set()
                release.wait(15)
                return {"path": given.get("path"), "program": given.get("program"), "arguments": given.get("arguments"), "failed": "aborted"}

            with mock.patch.object(type(call), "__call__", blocked):
                return orig_ask(ctx, on_begin=on_begin, call=call)

        self.go._ask = stuck_ask
        try:
            with (
                mock.patch.object(conversation, "IDLE_SECONDS", 1.5),
                mock.patch.object(conversation, "HOST_BUSY_SECONDS", 2.2),
                mock.patch.object(conversation, "CANCEL_SECONDS", 0.4),
                self.assertLogs(conversation.LOG, level="WARNING") as logs,
            ):
                self.message()
                self.assertTrue(entered.wait(10), "host tool call did not start")
                self.settled()
                wake = self.ended[-1]
            self.assertEqual(wake.ended, "failed")
            self.assertIn("call(/App/probe.ok)", wake.reason)
            self.assertIn("made no progress", wake.reason)
            self.assertTrue(any("call(/App/probe.ok)" in line for line in logs.output), logs.output)
            self.assertEqual((self.at_once._going, len(self.at_once._ahead)), (0, 0))
        finally:
            release.set()
        self.assertNothingLeft()

    def test_non_progress_updates_do_not_reset_idle_watchdog(self):
        self.assertTrue(conversation._is_progress_update({"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "hmm"}}))
        self.assertFalse(conversation._is_progress_update({"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": ""}}))
        self.assertTrue(conversation._is_progress_update({"sessionUpdate": "tool_call", "toolCallId": "t1"}))
        self.assertTrue(conversation._is_progress_update({"sessionUpdate": "tool_call_update", "toolCallId": "t1", "_meta": {"terminal_output_delta": {"data": "x"}}}))
        self.assertTrue(conversation._is_progress_update({"sessionUpdate": "tool_call_update", "toolCallId": "t1", "_meta": {"mcp_output_delta": {"data": "y"}}}))
        self.assertTrue(conversation._is_progress_update({"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "completed"}))
        self.assertFalse(conversation._is_progress_update({"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "in_progress"}))
        self.assertFalse(conversation._is_progress_update({"sessionUpdate": "tool_call_update", "toolCallId": "t1", "_meta": {"claudeCode": {"toolResponse": {"elapsedTimeSeconds": 42}}}}))
        self.assertFalse(conversation._is_progress_update({"sessionUpdate": "tool_call_update", "toolCallId": "t1"}))
        self.assertFalse(conversation._is_progress_update({"sessionUpdate": "usage_update", "used": 1, "size": 10}))
        self.assertFalse(conversation._is_progress_update({"sessionUpdate": "notice", "title": "ping"}))

        self.plays(ada={"then": "noisy_wait"})
        with mock.patch.object(conversation, "IDLE_SECONDS", 1.2), mock.patch.object(conversation, "CANCEL_SECONDS", 0.4):
            wake = self.wake()
        self.assertEqual(wake.ended, "failed")
        self.assertIn("made no progress", wake.reason)
        self.assertGreaterEqual(len(self.came("noise")), 3)
        self.assertEqual(len(self.came("received", "session/cancel")), 1)
        self.assertTrue(self.came("stopped"))
        self.assertNothingLeft()

        self.forget()
        self.steps(used("execute", "stuck build", status="in_progress", id="own_stuck"), then="tool_progress_wait")
        with (
            mock.patch.object(conversation, "IDLE_SECONDS", 0.8),
            mock.patch.object(conversation, "TOOL_IDLE_SECONDS", 1.5),
            mock.patch.object(conversation, "CANCEL_SECONDS", 0.4),
        ):
            wake = self.wake()
        self.assertEqual(wake.ended, "failed")
        self.assertIn("made no progress", wake.reason)
        self.assertGreaterEqual(len(self.came("noise")), 5)
        self.assertEqual(len(self.came("received", "session/cancel")), 1)
        self.assertTrue(self.came("stopped"))
        self.assertNothingLeft()

    def nothing_grew(self, wake):
        result = self.result(wake)
        self.assertEqual((wake.grown, "due" in result, result["ended"], result["executed"], result["reason"]), ([], False, "not begun", False, wake.reason))

    def test_it_refuses_the_prompt(self):
        """That it tells how its session is set up does not say that its model has begun."""
        self.steps({"tool": {"sessionUpdate": "available_commands_update", "availableCommands": []}}, then="error", answer={"code": -32003, "message": "You've hit your limit"})
        wake = self.wake()
        self.assertEqual(wake.ended, "not begun")
        self.assertIn("hit your limit", wake.reason)
        self.nothing_grew(wake)

    def test_it_ends_before_the_model_was_done(self):
        """Whether anything came back or not, and however it ends, a node grows that wakes the model again."""
        half = {"tool": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "I will"}}}
        ends = {"cut off": {"then": "die"}, "cut off after half a text": {"steps": [half], "then": "die"}, "an error after half a text": {"steps": [half], "then": "error", "answer": {"code": -32603, "message": "gone"}},
                "stopped": {"then": "wait"}, "closed": {"then": "wait"}}
        for how, does in ends.items():
            with self.subTest(how):
                self.forget()
                self.plays(ada=does)
                there = set(self.names(FIRST))
                self.message()
                [wake], before = self.go.wakes, self.go
                if does["then"] == "wait":
                    self.until(lambda: self.came("tools"))
                if how == "stopped":
                    self.go.stop(wake)
                elif how == "closed":
                    self.open()
                    self.w.begin()
                    self.assertTrue(before.wait(wake, 30))
                self.settled()
                result = self.result(wake)
                self.assertEqual((result["ended"], result["executed"], result["due"], result["calls"]), ({"stopped": "stopped", "closed": "interrupted"}.get(how, "failed"), True, True, []))
                [grown] = set(self.names(FIRST)) - there
                self.assertEqual(self.content(f"{FIRST}/{grown}/2")["action"]["kind"], "wake")
                self.do("/Agent/behavior_tree", "remove", node=f"{FIRST}/{grown}")

    def test_what_a_call_returns_is_not_cut_again(self):
        self.assertLessEqual(context.LONGEST, tool_bridge.MAX_RESULT_CHARS)
        most = tool_bridge.MAX_RESULT_CHARS
        server = tool_bridge.HostToolServer({"call": lambda size: "x" * size})
        self.addCleanup(server.close)
        [name] = [one["name"] for one in server.list_descriptors()]
        self.assertEqual(server.invoke(name, {"size": most})["text"], "x" * most)
        cut = server.invoke(name, {"size": most + 1})["text"]
        self.assertEqual((len(cut), cut.endswith(f"x\n[... output truncated: {most + 1} characters ...]")), (most, True))


class FileTests(ExternalCase):
    """The Agent is where the signals of the files in the work directory arrive."""

    AT = FAR = "/"

    def came_of(self, path):
        return [one["what"] for tick in self.ticks() for one in situation.came(tick.result["situation"]) if one["object"] == path]

    def test_what_an_external_agent_writes_by_tools_of_its_own_is_its_own(self):
        """One is said with its path, the other is written by a command, of which nobody says what it wrote."""
        self.steps({"write": ["a.txt", "a"]}, used("edit", "a.txt", "a.txt"), {"write": ["b.txt", "b"]}, used("execute", "echo b > b.txt", id="t2"), calls=[[call("/App/probe", "ok", n=1)]])
        before = len(self.ended)
        self.wake()
        self.assertEqual((self.came_of("/a.txt"), self.came_of("/b.txt"), len(self.ended) - before), ([situation.OWN], [situation.OWN], 1))
        self.assertNothingLeft()

    def test_a_file_that_is_there_when_no_wake_goes_on(self):
        # The model does something for each, so the node that grows wakes it again.
        self.stand_in.answer = lambda given, _stopped: Reply([] if calls_in(given) else [call("/App/probe", "ok", n=1)])
        for name in ("c.txt", "d.txt"):
            (self.work / name).write_text(name, encoding="utf-8")
            self.w.begin()
            self.settled()
            self.assertEqual(self.came_of(f"/{name}"), [situation.ARRIVED])
        first, second = self.ended[-2:]
        [grown] = first.grown
        self.assertEqual(self.content(f"{grown}/1/1")["condition"][0]["item"], {"what": situation.ARRIVED, "in": "/"})  # it is new, though no execution created it
        self.assertEqual(second.node, f"{grown}/2")


del WakeCase, ExternalCase
if __name__ == "__main__":
    unittest.main()
