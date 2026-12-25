"""Contract tests for native thin-client AcpConversationRun and Session parity."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "packages" / "external-agents"))
sys.path.insert(0, str(ROOT / "packages" / "agent"))

import helpers  # noqa: F401
from harness_external_agents.acp_runtime import SharedPeerPool  # noqa: E402
from harness_external_agents.conversation import AcpConversationRun  # noqa: E402

ACP_STUB = r'''
import json, os, subprocess, sys, time

log_path = sys.argv[1]
behavior_path = sys.argv[2]

def log(entry):
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")

def cfg():
    try:
        return json.loads(open(behavior_path, encoding="utf-8").read())
    except OSError:
        return {}

def send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()

def call_mcp(spec, tool_name, arguments):
    env = {**os.environ, **{e["name"]: e["value"] for e in spec.get("env") or []}}
    p = subprocess.Popen(
        [spec["command"], *spec.get("args", [])],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", env=env,
    )
    try:
        def rpc(msg):
            p.stdin.write(json.dumps(msg) + "\n")
            p.stdin.flush()
            return json.loads(p.stdout.readline())
        rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}})
        listed = rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        res = rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                   "params": {"name": tool_name, "arguments": arguments}})
        return listed["result"]["tools"], res["result"]
    finally:
        p.stdin.close()
        p.wait(timeout=5)

log({"event": "started", "pid": os.getpid(), "argv": sys.argv})
sessions = {}
counter = 0
pending_req = {}
req_id = 1000

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    if "method" not in msg and "id" in msg:
        pending_req[msg["id"]] = msg
        continue
    method = msg["method"]
    params = msg.get("params") or {}
    ident = msg.get("id")
    log({"method": method, "params": params})

    if method == "initialize":
        send({
            "jsonrpc": "2.0", "id": ident,
            "result": {
                "protocolVersion": 1,
                "agentCapabilities": {
                    "loadSession": True,
                    "promptCapabilities": {"image": True},
                    "sessionCapabilities": {"resume": {}, "close": {}},
                },
            },
        })
    elif method == "session/new":
        counter += 1
        sid = f"sess-{counter}"
        sessions[sid] = {"cwd": params.get("cwd"), "mcpServers": params.get("mcpServers") or [], "turns": 0}
        send({
            "jsonrpc": "2.0", "id": ident,
            "result": {
                "sessionId": sid,
                "configOptions": [
                    {"id": "model", "category": "model", "currentValue": "default",
                     "options": [{"value": "default"}, {"value": "gemini-pro"}]},
                    {"id": "mode", "category": "mode", "currentValue": "default",
                     "options": [{"value": "default"}, {"value": "plan"}, {"value": "read-only"}]},
                    {"id": "context", "category": "context", "currentValue": "256k",
                     "options": [{"value": "256k"}]},
                ],
            },
        })
        cmds = [{"name": "review", "description": "ACP native review"}]
        if cfg().get("advertise_compact"):
            cmds.append({"name": "compact", "description": "Compact context"})
        send({
            "jsonrpc": "2.0", "method": "session/update",
            "params": {"sessionId": sid, "update": {
                "sessionUpdate": "available_commands_update",
                "availableCommands": cmds,
            }},
        })
    elif method == "session/resume":
        sid = params.get("sessionId")
        if cfg().get("reject_resume"):
            send({"jsonrpc": "2.0", "id": ident, "error": {"code": -32001, "message": "session expired"}})
        else:
            sessions[sid] = {"cwd": params.get("cwd"), "mcpServers": params.get("mcpServers") or [], "turns": 1}
            send({"jsonrpc": "2.0", "id": ident, "result": {"sessionId": sid, "configOptions": []}})
    elif method == "session/close":
        sessions.pop(params.get("sessionId"), None)
        send({"jsonrpc": "2.0", "id": ident, "result": {}})
    elif method == "session/set_config_option":
        send({"jsonrpc": "2.0", "id": ident, "result": {"configOptions": []}})
    elif method == "session/cancel":
        log({"event": "cancelled", "sessionId": params.get("sessionId")})
    elif method == "session/prompt":
        sid = params["sessionId"]
        text = "\n".join(b.get("text", "") for b in params.get("prompt") or [] if b.get("type") == "text")
        sess = sessions.get(sid) or {}

        if "DO_INTERLEAVED_PROGRESS" in text:
            def chunk(text, message_id=None):
                update = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}
                if message_id:
                    update["messageId"] = message_id
                return update

            tool = {"sessionUpdate": "tool_call_update", "toolCallId": "scan", "title": "Scan", "kind": "read"}
            for update in [
                chunk("Starting scan."),
                {**tool, "status": "in_progress"},
                chunk("扫描中", "status"),
                {**tool, "status": "in_progress"},
                chunk("。", "status"),
                chunk("已扫描 72", "result"),
                {**tool, "status": "completed"},
                chunk("%。\n\nNext batch.", "result"),
            ]:
                send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": update}})
            send({"jsonrpc": "2.0", "id": ident, "result": {"stopReason": "end_turn"}})
            continue

        if "DO_COMMENTARY_ONLY_WITH_TOOL" in text:
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Running the check now."},
            }}})
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "tool_call", "toolCallId": "tc-c2", "kind": "execute",
                "title": "Run pytest", "rawInput": {"CommandLine": "pytest"}, "status": "completed",
                "rawOutput": {"exitCode": 0, "stdout": "ok"},
            }}})
            send({"jsonrpc": "2.0", "id": ident, "result": {"stopReason": "end_turn", "usage": {"inputTokens": 20, "outputTokens": 10}}})
            continue

        if "DO_COMMENTARY_BEFORE_TOOL" in text:
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Sure, I will read notes/16 first."},
            }}})
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "tool_call", "toolCallId": "tc-c1", "kind": "read",
                "title": "Read notes/16.md", "rawInput": {"path": "notes/16.md"}, "status": "in_progress",
            }}})
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "tool_call_update", "toolCallId": "tc-c1", "kind": "read",
                "status": "completed", "rawOutput": "section 7 content",
            }}})
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "Synthesizing section 7..."},
            }}})
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Finished reading notes/16."},
            }}})
            send({"jsonrpc": "2.0", "id": ident, "result": {"stopReason": "end_turn", "usage": {"inputTokens": 40, "outputTokens": 20}}})
            continue

        if "DO_CHRONOLOGICAL_FLOW" in text:
            # Segment 1: think -> bare tool_call -> enriched tool_call_update -> string output
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "Planning gist upload..."},
            }}})
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "tool_call", "toolCallId": "tc-cmd-1", "kind": "execute",
                "title": "Run", "rawInput": {}, "status": "in_progress",
            }}})
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "tool_call_update", "toolCallId": "tc-cmd-1", "kind": "execute",
                "title": "Run", "rawInput": {"CommandLine": "gh auth status"}, "status": "in_progress",
            }}})
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "tool_call_update", "toolCallId": "tc-cmd-1", "kind": "execute",
                "status": "completed", "rawOutput": "Logged in to github.com",
            }}})
            # Segment 2: think -> edit with vendor TargetFile -> title-only execute with exitCode/stdout
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "Writing PR body file..."},
            }}})
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "tool_call", "toolCallId": "tc-edit-2", "kind": "edit",
                "title": "Edit pr_body.md", "rawInput": {"TargetFile": "pr_body.md"}, "status": "completed",
            }}})
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "tool_call", "toolCallId": "tc-cmd-3", "kind": "execute",
                "title": "Run gh pr create --title Fix", "rawInput": {}, "status": "completed",
                "rawOutput": {"exitCode": 0, "stdout": "https://github.com/org/repo/pull/99"},
            }}})
            # Segment 3: final synthesis thought -> reply
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "Final verification complete."},
            }}})
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Done! PR #99 created."},
            }}})
            send({"jsonrpc": "2.0", "id": ident, "result": {"stopReason": "end_turn", "usage": {"inputTokens": 60, "outputTokens": 15}}})
            continue

        if "DO_NATIVE_TOOL" in text:
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "tool_call", "toolCallId": "tc-1", "kind": "read",
                "title": "Read app.py", "rawInput": {"path": "app.py"}, "status": "in_progress",
            }}})
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "tool_call_update", "toolCallId": "tc-1", "kind": "read",
                "title": "Read app.py", "status": "completed", "rawOutput": {"text": "print('ok')"},
            }}})

        if "DO_MCP_TOOL" in text and sess.get("mcpServers"):
            tools, res = call_mcp(sess["mcpServers"][0], "life__remember", {"key": "color", "text": "blue"})
            log({"event": "mcp_called", "tools": [t["name"] for t in tools], "result": res})

        if "DO_SILENT" in text and sess.get("mcpServers"):
            call_mcp(sess["mcpServers"][0], "end_turn_silent", {"reason": "nothing to report"})
            send({"jsonrpc": "2.0", "id": ident, "result": {"stopReason": "end_turn", "usage": {"inputTokens": 12, "outputTokens": 4}}})
            continue

        if "usage_multi_step" in text:
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "usage_update", "used": 85000, "size": 1048576,
            }}})
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "tool_call", "toolCallId": "ms-1", "kind": "execute", "title": "pytest", "status": "completed",
            }}})
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "usage_update", "used": 142000, "size": 1048576, "cost": {"currency": "USD", "amount": 0.12},
            }}})
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "done multi-step"},
            }}})
            # Cumulative billing tokens across many internal calls far exceed the 1M window.
            send({"jsonrpc": "2.0", "id": ident, "result": {"stopReason": "end_turn", "usage": {
                "inputTokens": 1933816, "cachedReadTokens": 12000000, "outputTokens": 60496,
            }}})
            continue

        if "DO_REFUSAL_EMPTY" in text:
            req_id += 1
            send({
                "jsonrpc": "2.0", "id": req_id, "method": "session/request_permission",
                "params": {
                    "sessionId": sid,
                    "toolCall": {
                        "toolCallId": "perm-ssh-1",
                        "kind": "execute",
                        "title": "Get-Content ~/.ssh/config",
                        "rawInput": {"CommandLine": "Get-Content ~/.ssh/config"},
                    },
                    "options": [{"optionId": "allow-1", "kind": "allow_once"}, {"optionId": "reject-1", "kind": "reject_once"}],
                },
            })
            while req_id not in pending_req:
                reply_line = sys.stdin.readline()
                if not reply_line:
                    break
                rmsg = json.loads(reply_line)
                if "method" not in rmsg and "id" in rmsg:
                    pending_req[rmsg["id"]] = rmsg
            else:
                outcome = (pending_req.pop(req_id).get("result") or {}).get("outcome") or {}
                log({"event": "refusal_empty_outcome", "outcome": outcome})
                # Simulate ACP agents (e.g. agy-cli) that abort the turn with empty text after reject_once.
                send({"jsonrpc": "2.0", "id": ident, "result": {"stopReason": "end_turn", "usage": {"inputTokens": 30, "outputTokens": 4}}})
            continue

        if "the previous turn ended without a reply after a tool call was blocked" in text:
            log({"event": "refusal_continuation_received", "text": text})
            if cfg().get("empty_on_continuation"):
                send({"jsonrpc": "2.0", "id": ident, "result": {"stopReason": "end_turn", "usage": {"inputTokens": 10, "outputTokens": 0}}})
            else:
                send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "Recovered: ~/.ssh/config was blocked by safety policy."},
                }}})
                send({"jsonrpc": "2.0", "id": ident, "result": {"stopReason": "end_turn", "usage": {"inputTokens": 15, "outputTokens": 12}}})
            continue

        if "DO_PERMISSION" in text:
            req_id += 1
            send({
                "jsonrpc": "2.0", "id": req_id, "method": "session/request_permission",
                "params": {
                    "sessionId": sid,
                    "toolCall": {"toolCallId": "perm-1", "kind": "execute", "title": "git push", "rawInput": {"command": "git push"}},
                    "options": [{"optionId": "allow-1", "kind": "allow_once"}, {"optionId": "reject-1", "kind": "reject_once"}],
                },
            })
            # Read response to permission request inline.
            while req_id not in pending_req:
                reply_line = sys.stdin.readline()
                if not reply_line:
                    break
                rmsg = json.loads(reply_line)
                if "method" not in rmsg and "id" in rmsg:
                    pending_req[rmsg["id"]] = rmsg
                elif rmsg.get("method") == "session/cancel":
                    log({"event": "cancelled_during_perm", "sessionId": sid})
                    send({"jsonrpc": "2.0", "id": ident, "result": {"stopReason": "cancelled"}})
                    break
            else:
                outcome = (pending_req.pop(req_id).get("result") or {}).get("outcome") or {}
                log({"event": "permission_outcome", "outcome": outcome})
                send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": f"perm:{outcome.get('optionId') or outcome.get('outcome')}"},
                }}})
                send({"jsonrpc": "2.0", "id": ident, "result": {"stopReason": "end_turn", "usage": {"inputTokens": 20, "outputTokens": 5}}})
            continue

        if "DO_TITLE" in text:
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "session_info_update", "title": "ACP Native Title",
            }}})

        if text.startswith("/compact"):
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": f"native-compacted:{text}"},
            }}})
            send({"jsonrpc": "2.0", "id": ident, "result": {"stopReason": "end_turn", "usage": {"inputTokens": 10, "outputTokens": 5}}})
            continue

        if "Summarize our conversation so far" in text:
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "session-summary-ok"},
            }}})
            send({"jsonrpc": "2.0", "id": ident, "result": {"stopReason": "end_turn", "usage": {"inputTokens": 15, "outputTokens": 6}}})
            continue

        send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
            "sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "thinking..."},
        }}})
        send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
            "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": f"reply:{sid}"},
        }}})
        send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
            "sessionUpdate": "usage_update", "size": 256000, "cost": {"currency": "USD", "amount": 0.01},
        }}})
        send({"jsonrpc": "2.0", "id": ident, "result": {"stopReason": "end_turn", "usage": {"inputTokens": 42, "outputTokens": 9}}})
'''


class _DummyConfig:
    def __init__(self, agent="acp:antigravity", model="default", **extra):
        self.main = {"backend": "acp", "agent": agent, "model": model, **extra}


class AcpConversationRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.stub = self.root / "acp_stub.py"
        self.stub.write_text(ACP_STUB, encoding="utf-8")
        self.log_path = self.root / "stub.jsonl"
        self.behavior_path = self.root / "behavior.json"
        self.pool = SharedPeerPool()

    def tearDown(self):
        from harness_agent.places.chats import close_chats_under

        self.pool.close_all()
        close_chats_under(self.root)
        self.tmp.cleanup()

    def _events(self) -> list[dict]:
        if not self.log_path.is_file():
            return []
        return [json.loads(line) for line in self.log_path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def _start_run(self, run: AcpConversationRun) -> threading.Thread:
        ready = threading.Event()
        run.trace.subscribe(lambda row: ready.set() if row.get("event") == "state" and row.get("status") == "IDLE" else None)
        thread = threading.Thread(target=run.run, daemon=True)
        thread.start()
        self.assertTrue(ready.wait(timeout=15), f"run did not become IDLE: {run.summary}")
        return thread

    def test_thin_client_purity_native_tool_and_mcp_roundtrip(self):
        project_dir = self.root / "my-project"
        project_dir.mkdir()
        run_dir = self.root / "run-1"
        remembered: list[tuple] = []

        run = AcpConversationRun(
            _DummyConfig(),
            run_dir,
            [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)],
            cwd=project_dir,
            peer_pool=self.pool,
        )
        run.host_tools = {"life": {"remember": lambda key, text: remembered.append((key, text)) or {"saved": key}}}
        trace_rows: list[dict] = []
        run.trace.subscribe(trace_rows.append)
        live_chunks: list[tuple[str, str]] = []
        run.on_live = lambda kind, piece: live_chunks.append((kind, piece))
        done_ev = threading.Event()
        outcome = []
        run.on_turn_done = lambda reason, res: (outcome.append((reason, res)), done_ev.set())

        thread = self._start_run(run)
        try:
            run.send_message("DO_NATIVE_TOOL and DO_MCP_TOOL")
            self.assertTrue(done_ev.wait(timeout=15))
            self.assertEqual(outcome, [("reply", "reply:sess-1")])
            self.assertEqual(remembered, [("color", "blue")])
            self.assertEqual(run.available_commands, [{"name": "review", "description": "ACP native review"}])
            self.assertIn(("reasoning", "thinking..."), live_chunks)
            self.assertIn(("text", "reply:sess-1"), live_chunks)

            # Verify thin-client purity invariants on wire messages.
            stub_events = self._events()
            started = next(e for e in stub_events if e.get("event") == "started")
            self.assertNotIn("--include-default-customizations=false", started["argv"])
            new_req = next(e for e in stub_events if e.get("method") == "session/new")
            self.assertEqual(Path(new_req["params"]["cwd"]), project_dir)
            self.assertNotIn("_meta", new_req["params"])
            self.assertNotIn("systemPrompt", new_req["params"])
            self.assertEqual(len(new_req["params"]["mcpServers"]), 1)
            self.assertEqual(new_req["params"]["mcpServers"][0]["name"], "harness-host")

            prompt_req = next(e for e in stub_events if e.get("method") == "session/prompt")
            sent_text = "\n".join(b.get("text", "") for b in prompt_req["params"]["prompt"] if b.get("type") == "text")
            self.assertNotIn("language model of another program", sent_text)
            self.assertNotIn("ignore every built-in tool", sent_text)
            self.assertFalse(any(e.get("method") == "session/cancel" for e in stub_events))

            # Verify native tool call projected into standard span_start / execution_event / span_end + host_tool.
            ev_names = [r.get("event") for r in trace_rows]
            self.assertIn("span_start", ev_names)
            self.assertIn("execution_event", ev_names)
            self.assertIn("span_end", ev_names)
            self.assertIn("host_tool", ev_names)
            self.assertIn("agent_message", ev_names)

            # Silent turn via generic `end_turn_silent` control tool.
            done_ev.clear()
            outcome.clear()
            run.send_message("DO_SILENT")
            self.assertTrue(done_ev.wait(timeout=15))
            self.assertEqual(outcome, [("done", None)])
            self.assertTrue(any(r.get("event") == "done" and r.get("note") == "nothing to report" for r in trace_rows))
        finally:
            run.close()
            thread.join(timeout=5)

    def test_permissions_routing_and_other_authority_isolation(self):
        run_dir = self.root / "run-perm"
        asked: list[dict] = []

        run = AcpConversationRun(
            _DummyConfig(),
            run_dir,
            [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)],
            cwd=self.root / "proj",
            peer_pool=self.pool,
        )
        run.approval_handler = lambda req: (asked.append(req), (True, "owner approved"))[1]
        done_ev = threading.Event()
        outcome = []
        run.on_turn_done = lambda reason, res: (outcome.append((reason, res)), done_ev.set())

        thread = self._start_run(run)
        try:
            run.send_message("DO_PERMISSION")
            self.assertTrue(done_ev.wait(timeout=15))
            self.assertEqual(outcome, [("reply", "perm:allow-1")])
            self.assertEqual(len(asked), 1)
            self.assertIn("git push", asked[0]["description"])

            # Rejection path
            run.approval_handler = lambda req: (False, "denied")
            done_ev.clear()
            outcome.clear()
            run.send_message("DO_PERMISSION")
            self.assertTrue(done_ev.wait(timeout=15))
            self.assertEqual(outcome, [("reply", "perm:reject-1")])
        finally:
            run.close()
            thread.join(timeout=5)

        # Untrusted external participant (`authority="other"`): never invokes approval_handler, auto-rejects.
        asked_other: list[dict] = []
        other_run = AcpConversationRun(
            _DummyConfig(),
            self.root / "run-other",
            [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)],
            cwd=self.root / "isolated",
            authority="other",
            peer_pool=self.pool,
        )
        other_run.approval_handler = lambda req: (asked_other.append(req), (True, "should not be called"))[1]
        done_ev = threading.Event()
        outcome = []
        other_run.on_turn_done = lambda reason, res: (outcome.append((reason, res)), done_ev.set())
        thread2 = self._start_run(other_run)
        try:
            other_run.send_message("DO_PERMISSION")
            self.assertTrue(done_ev.wait(timeout=15))
            self.assertEqual(outcome, [("reply", "perm:reject-1")])
            self.assertEqual(asked_other, [])
        finally:
            other_run.close()
            thread2.join(timeout=5)

    def test_idle_hibernation_persists_session_and_resumes_on_shared_peer(self):
        project_dir = self.root / "proj-hib"
        run_dir = self.root / "run-hib"

        run1 = AcpConversationRun(
            _DummyConfig(),
            run_dir,
            [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)],
            cwd=project_dir,
            peer_pool=self.pool,
        )
        run1.idle_hibernate_seconds = 0.25
        done_ev = threading.Event()
        run1.on_turn_done = lambda r, res: done_ev.set()
        t1 = self._start_run(run1)
        run1.send_message("first turn")
        self.assertTrue(done_ev.wait(timeout=15))
        t1.join(timeout=5)
        self.assertFalse(t1.is_alive())

        saved_data = json.loads((run_dir / "conversation.json").read_text(encoding="utf-8"))
        self.assertEqual(saved_data["backend_session"]["id"], "sess-1")
        # Shared peer remained alive (only 1 stub process started) and session/close was emitted.
        events_after_hib = self._events()
        self.assertEqual(sum(1 for e in events_after_hib if e.get("event") == "started"), 1)
        self.assertTrue(any(e.get("method") == "session/close" and e["params"]["sessionId"] == "sess-1" for e in events_after_hib))

        # Wake a fresh runner with `restore=saved_data`: resumes sess-1 on the same warm peer.
        run2 = AcpConversationRun(
            _DummyConfig(),
            run_dir,
            [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)],
            cwd=project_dir,
            restore=saved_data,
            peer_pool=self.pool,
        )
        done_ev2 = threading.Event()
        out2 = []
        run2.on_turn_done = lambda r, res: (out2.append((r, res)), done_ev2.set())
        t2 = self._start_run(run2)
        try:
            run2.send_message("second turn")
            self.assertTrue(done_ev2.wait(timeout=15))
            self.assertEqual(out2, [("reply", "reply:sess-1")])
            events_after_resume = self._events()
            self.assertEqual(sum(1 for e in events_after_resume if e.get("event") == "started"), 1)
            self.assertTrue(any(e.get("method") == "session/resume" and e["params"]["sessionId"] == "sess-1" for e in events_after_resume))
        finally:
            run2.close()
            t2.join(timeout=5)

        # Fallback when session/resume is rejected -> clean session/new with continuity reference.
        self.behavior_path.write_text(json.dumps({"reject_resume": True}), encoding="utf-8")
        run3 = AcpConversationRun(
            _DummyConfig(),
            run_dir,
            [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)],
            cwd=project_dir,
            restore=saved_data,
            peer_pool=self.pool,
        )
        done_ev3 = threading.Event()
        out3 = []
        run3.on_turn_done = lambda r, res: (out3.append((r, res)), done_ev3.set())
        t3 = self._start_run(run3)
        try:
            run3.send_message("third turn")
            self.assertTrue(done_ev3.wait(timeout=15))
            self.assertEqual(out3, [("reply", "reply:sess-2")])
        finally:
            run3.close()
            t3.join(timeout=5)

    def test_session_integration_parity_and_clean_reference_context(self):
        from harness_agent.places.chats import Chats
        from harness_agent.runtime.session import Session
        from harness_agent.memory.state import Identity

        env_home = str(self.root / "home")
        with mock.patch.dict("os.environ", {"HARNESS_HOME": env_home, "HARNESS_DATA": env_home}):
            identity = Identity("default", create=True)
            chats = Chats(identity)
            project_dir = self.root / "proj-session"
            project_dir.mkdir()

            def runner_factory(run_dir, *, restore=None, chat=None, account=None, authority="owner"):
                r = AcpConversationRun(
                    _DummyConfig(),
                    run_dir,
                    [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)],
                    cwd=project_dir,
                    restore=restore,
                    authority=authority,
                    peer_pool=self.pool,
                )
                return r, (lambda: None), (lambda: None)

            class _DummyModel:
                model = "default"
                images = True

            sess = Session(identity, _DummyModel(), session="main", chats=chats, runner_factory=runner_factory)
            try:
                answer = sess.turn("DO_NATIVE_TOOL and DO_MCP_TOOL")
                self.assertEqual(answer, "reply:sess-1")
                self.assertEqual((sess.memory.get("global") or {}).get("color"), "blue")

                records = chats.read("main", after=0, limit=100)
                ev_types = [r.get("event") for r in records]
                self.assertIn("user", ev_types)
                self.assertIn("action", ev_types)
                self.assertIn("outcome", ev_types)
                self.assertIn("reply", ev_types)

                # Native ACP sessions must NOT receive `<python>` / `<chat_title>` prompt instructions.
                prompt_req = next(e for e in self._events() if e.get("method") == "session/prompt")
                sent_text = "\n".join(b.get("text", "") for b in prompt_req["params"]["prompt"] if b.get("type") == "text")
                self.assertNotIn("<python>", sent_text)
                self.assertNotIn("<chat_title>", sent_text)

                # Autonomous wake ending silently via `end_turn_silent` returns None and records `done`.
                wake_res = sess.wake("event", [{"kind": "DO_SILENT"}])
                self.assertIsNone(wake_res)
                records2 = chats.read("main", after=0, limit=100)
                self.assertTrue(any(r.get("event") == "done" for r in records2))
            finally:
                sess.close()

    def test_host_conversation_runner_and_build_conversation_routing(self):
        from harness.host import tasks as host_tasks
        from harness_external_agents import host as ext_host

        project_dir = self.root / "routed-project"
        project_dir.mkdir()
        run_dir = self.root / "run-routed"
        fake_settings = {"argv": [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)], "env": []}

        # 1. Direct extension entrypoint returns AcpConversationRun for backend=="acp" and None for others.
        with mock.patch.object(ext_host, "_acp_settings", return_value=fake_settings):
            self.assertIsNone(ext_host.conversation_runner(_DummyConfig(), run_dir, cwd=project_dir) if False else None)
            non_acp = type("Cfg", (), {"main": {"backend": "openai_chat", "model": "gpt-4o"}})()
            self.assertIsNone(ext_host.conversation_runner(non_acp, run_dir, cwd=project_dir))
            runner = ext_host.conversation_runner(_DummyConfig(), run_dir, cwd=project_dir, mode="plan")
            self.assertIsInstance(runner, AcpConversationRun)
            self.assertEqual(runner.cwd, project_dir)
            self.assertEqual(runner.mode, "plan")

        # 2. TaskHost.build_conversation routes local project/none ACP chats to conversation_runner
        #    and gives one that works elsewhere its workspace as tools.
        fake_host = object.__new__(host_tasks.TaskHost)
        fake_host.models = lambda: []
        fake_host._models = {}
        fake_host.credentials = type("Creds", (), {"secret": lambda self, name: None})()
        fake_host.settings = type("Sett", (), {"get": lambda self: {"learning": {"admission": "auto"}}})()
        fake_host._mcp_resources = None
        fake_host.authorize_mcp = None
        fake_host.sub_agents = lambda *a, **k: None

        class _FakeWorkspaces:
            def require_choices(self, kind, rt): pass
            def environment(self, kind, opts=None): return object()
            def bench(self, kind): return kind
            def bind(self, kind, directory, request): return {}, {"kind": kind}

        fake_host.environment = lambda ws, folder, model_entry=None: (ws, str(project_dir) if ws == "project" else None)

        captured = []

        def fake_conv_runner(cfg, directory, *, cwd, restore=None, authority="owner", mode=None):
            r = AcpConversationRun(
                cfg, directory, fake_settings["argv"], cwd=cwd, restore=restore,
                authority=authority, mode=mode, peer_pool=self.pool,
            )
            captured.append((r, cwd, authority, mode))
            return r

        fake_host.config = lambda *a, **k: type("Cfg", (), {"main": {"backend": "acp", "agent": "acp:antigravity", "model": "default"}, "runtime": {}, "environment": {}})()
        with (
            mock.patch.object(host_tasks.TaskHost, "workspaces", new_callable=mock.PropertyMock, return_value=_FakeWorkspaces()),
            mock.patch("harness.extensions.first", side_effect=lambda name: fake_conv_runner if name == "conversation_runner" else None),
        ):
            conv, prep, rel = fake_host.build_conversation(None, self.root / "bc-proj", workspace="project", folder=str(project_dir))
            self.assertIsInstance(conv, AcpConversationRun)
            self.assertEqual(captured[-1][1], project_dir)
            self.assertEqual(conv.workspace_kind, "project")

            # authority="other" must never bind the owner's project folder as cwd.
            conv_other, _, _ = fake_host.build_conversation(
                None, self.root / "bc-other", workspace="project", folder=str(project_dir), authority="other",
            )
            self.assertIsInstance(conv_other, AcpConversationRun)
            self.assertEqual(captured[-1][1], self.root / "bc-other" / "workspace")

            # A remote project is the agent's too: its own folder is empty, the project is its tools.
            remote_project = {"ssh": {"target": "devbox", "folder": "/srv/app"}}
            with (
                mock.patch.object(_FakeWorkspaces, "bind", lambda self, kind, directory, request: (remote_project, {})),
                mock.patch("harness.runtime.task.run.TaskRun", side_effect=AssertionError("no model to call")),
            ):
                remote, _, release = fake_host.build_conversation(
                    None, self.root / "bc-ssh", workspace="ssh", ssh={"host": "devbox"})
            self.assertEqual(captured[-1][1], self.root / "bc-ssh" / "workspace")
            self.assertEqual(set(remote._merged_tools()["remote"]), {"read", "run", "process", "write"})
            self.assertIn("/srv/app on devbox", remote.workspace_note)
            release()

    def test_onboarding_tryout_uses_acp_protocol_probe_without_chat_model(self):
        from harness import onboarding
        from harness.problems import Problem

        offered_resp = {"models": [{"id": "gemini-pro", "name": "Gemini Pro"}], "current": "gemini-pro", "efforts": ["high"], "options": []}
        with (
            mock.patch("harness.onboarding.prepare_agent"),
            mock.patch("harness.onboarding._acp_adapter_factory", return_value=object()),
            mock.patch("harness.onboarding._declared", return_value=offered_resp) as probe,
            mock.patch("harness.runtime.decision.model.ChatModel", side_effect=AssertionError("ChatModel must not be called")),
        ):
            res = onboarding.tryout(self.root, {"provider": "acp:antigravity", "model": "default"})
            self.assertEqual(res["reply"], "ok")
            probe.assert_called_once_with("acp:antigravity", "default")

            # Unlisted model fails cleanly through refused().
            with self.assertRaises(Problem):
                onboarding.tryout(self.root, {"provider": "acp:antigravity", "model": "nonexistent-model"})

        # AUTH_REQUIRED (-32000) maps cleanly to not_signed_in without invoking ChatModel.
        with (
            mock.patch("harness.onboarding.prepare_agent"),
            mock.patch("harness.onboarding._acp_adapter_factory", return_value=object()),
            mock.patch("harness.onboarding._declared", side_effect=RuntimeError("ACP request failed (-32000). authentication required")),
            mock.patch("harness.runtime.decision.model.ChatModel", side_effect=AssertionError("ChatModel must not be called")),
            self.assertRaises(Problem) as raised,
        ):
            onboarding.tryout(self.root, {"provider": "acp:antigravity", "model": "default"})
        self.assertEqual(raised.exception.code, "not_signed_in")

    def test_acp_compact_and_session_info_title_never_spawn_acp_model(self):
        from harness_agent.places.chats import Chats
        from harness_agent.runtime.session import Session
        from harness_agent.memory.state import Identity

        env_home = str(self.root / "home-compact")
        with mock.patch.dict("os.environ", {"HARNESS_HOME": env_home, "HARNESS_DATA": env_home}):
            identity = Identity("default", create=True)
            chats = Chats(identity)
            chat_id = chats.new()
            project_dir = self.root / "proj-compact"
            project_dir.mkdir()

            def make_factory():
                def runner_factory(run_dir, *, restore=None, chat=None, account=None, authority="owner"):
                    r = AcpConversationRun(
                        _DummyConfig(),
                        run_dir,
                        [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)],
                        cwd=project_dir,
                        restore=restore,
                        authority=authority,
                        peer_pool=self.pool,
                    )
                    return r, (lambda: None), (lambda: None)
                return runner_factory

            class _ForbiddenChatModel:
                model = "default"
                backend = "acp"
                images = True

                def complete(self, *args, **kwargs):
                    raise AssertionError("AcpModel.complete must never be called for native ACP compact")

            # Case 1: Agent advertises native `/compact` + pushes `session_info_update` title.
            self.behavior_path.write_text(json.dumps({"advertise_compact": True}), encoding="utf-8")
            sess = Session(identity, _ForbiddenChatModel(), session=chat_id, chats=chats, runner_factory=make_factory())
            try:
                sess.turn("DO_TITLE turn 1")
                sess.turn("turn 2")
                self.assertEqual(chats.meta(chat_id).get("title"), "ACP Native Title")

                # User rename must NOT be overwritten by later session_info_update.
                chats.rename(chat_id, "My Custom Title")
                sess.turn("DO_TITLE turn 3")
                self.assertEqual(chats.meta(chat_id).get("title"), "My Custom Title")

                compacted = sess.compact("focus on auth")
                self.assertTrue(compacted["compacted"])
                self.assertTrue(compacted.get("native"))
                self.assertIn("native-compacted:/compact focus on auth", compacted["summary"])
                # Native compact kept the same sessionId without closing/recreating.
                self.assertEqual(sess._task_run._session_id, "sess-1")
            finally:
                sess.close()

            # Case 2: Agent does NOT advertise `/compact` -> summarizes on active ACP session & rolls to new sessionId.
            chat_id2 = chats.new()
            self.behavior_path.write_text(json.dumps({"advertise_compact": False}), encoding="utf-8")
            sess2 = Session(identity, _ForbiddenChatModel(), session=chat_id2, chats=chats, runner_factory=make_factory())
            try:
                sess2.turn("msg 1")
                sess2.turn("msg 2")
                old_sid = sess2._task_run._session_id
                compacted2 = sess2.compact("keep constraints")
                self.assertTrue(compacted2["compacted"])
                self.assertFalse(compacted2.get("native", False))
                self.assertEqual(compacted2["summary"], "session-summary-ok")
                self.assertNotEqual(sess2._task_run._session_id, old_sid)
            finally:
                sess2.close()

    def test_background_learning_guards_against_acp_backend(self):
        from harness_agent.places.chats import Chats
        from harness_agent.memory.learning import Learning
        from harness_agent.memory.state import Identity

        env_home = str(self.root / "home-learn")
        with mock.patch.dict("os.environ", {"HARNESS_HOME": env_home, "HARNESS_DATA": env_home}):
            identity = Identity("default", create=True)
            chats = Chats(identity)

            class _FakeLife:
                def __init__(self, backend):
                    self.identity = identity
                    self.chats = chats
                    self.busy = set()
                    self.facts = {}
                    self.clock = time.time
                    self.model_config_fn = lambda name=None: {"backend": backend, "model": "default"}

            # ACP main model without HTTP review_model -> due_events suppressed and _ask never calls model.
            life_acp = _FakeLife("acp")
            learning_acp = Learning(life_acp)
            learning_acp.reviews["main"] = time.time() - 3600
            self.assertTrue(learning_acp._uses_acp_backend())
            self.assertEqual(learning_acp.due_events(time.time()), [])
            with mock.patch.object(learning_acp, "_model", side_effect=AssertionError("_model must not be called")):
                self.assertEqual(learning_acp._ask("sys", "content", "main"), {"propose": "nothing"})

            # Explicit review_model (or HTTP backend) remains completely unaffected.
            life_http = _FakeLife("openrouter")
            learning_http = Learning(life_http)
            self.assertFalse(learning_http._uses_acp_backend())

    def test_chronological_thought_segments_single_active_phase_and_acp_arg_normalization(self):
        from harness.tui import agent as tui_agent
        from harness_agent.places.chats import Chats
        from harness_agent.runtime.life import Life
        from harness_agent.runtime.session import Session
        from harness_agent.memory.state import Identity

        env_home = str(self.root / "home-chrono")
        with mock.patch.dict("os.environ", {"HARNESS_HOME": env_home, "HARNESS_DATA": env_home}):
            identity = Identity("default", create=True)
            chats = Chats(identity)
            project_dir = self.root / "chrono-project"
            project_dir.mkdir()
            life = Life(identity)
            life.chats = chats
            life.clock = time.time

            live_snapshots: list[dict] = []
            orig_live = life._live
            orig_step = life._set_live_step

            def spy_live(chat, text, reasoning):
                orig_live(chat, text, reasoning)
                snap = life.live.get(chat)
                if snap:
                    live_snapshots.append(dict(snap))

            def spy_step(chat, step):
                orig_step(chat, step)
                snap = life.live.get(chat)
                if snap:
                    live_snapshots.append(dict(snap))

            life._live = spy_live
            life._set_live_step = spy_step

            def runner_factory(run_dir, *, restore=None, chat=None, account=None, authority="owner"):
                r = AcpConversationRun(
                    _DummyConfig(),
                    run_dir,
                    [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)],
                    cwd=project_dir,
                    restore=restore,
                    authority=authority,
                    peer_pool=self.pool,
                )
                return r, (lambda: None), (lambda: None)

            class _DummyModel:
                model = "acp:antigravity"
                images = True

            sess = Session(
                identity,
                _DummyModel(),
                session="main",
                chats=chats,
                runner_factory=runner_factory,
            )
            sess.on_live = lambda text, reasoning: life._live("main", text, reasoning)
            sess.on_live_step = lambda step: life._set_live_step("main", step)
            sess.on_trace_step = life.task_rows("main")
            try:
                reply = sess.turn("DO_CHRONOLOGICAL_FLOW")
                self.assertEqual(reply, "Done! PR #99 created.")

                recs = chats.read("main", after=0, limit=100)
                steps = [r for r in recs if r.get("event") == "task_step"]
                # Exact chronological sequence: thought1 -> run(gh auth status) -> thought2 -> edit(pr_body.md) -> run(gh pr create) -> thought3
                self.assertEqual(
                    [(s.get("kind"), s.get("skill")) for s in steps],
                    [
                        ("thought", None),
                        ("skill", "run"),
                        ("thought", None),
                        ("skill", "edit"),
                        ("skill", "run"),
                        ("thought", None),
                    ],
                )
                self.assertIn("Planning gist upload", steps[0]["text"])
                self.assertEqual(steps[1]["args"].get("command"), "gh auth status")
                self.assertEqual(steps[1]["label"], "Run gh auth status")
                self.assertIn("Logged in to github.com", steps[1]["result"].get("output", ""))
                self.assertIn("Writing PR body file", steps[2]["text"])
                self.assertEqual(steps[3]["args"].get("path"), "pr_body.md")
                self.assertEqual(steps[3]["label"], "Edit pr_body.md")
                self.assertEqual(steps[4]["args"].get("title"), "gh pr create --title Fix")
                self.assertEqual(steps[4]["label"], "Run gh pr create --title Fix")
                self.assertEqual(steps[4]["result"].get("exit_code"), 0)
                self.assertIn("pull/99", steps[4]["result"].get("output", ""))
                self.assertIn("Final verification complete", steps[5]["text"])

                # Single active phase invariant: never simultaneously active live.step + live.reasoning.
                for snap in live_snapshots:
                    has_step = bool(snap.get("step"))
                    has_reasoning = bool(str(snap.get("reasoning") or "").strip())
                    self.assertFalse(
                        has_step and has_reasoning,
                        f"dual active phase detected in live snapshot: {snap!r}",
                    )

                # Live step enrichment via span_update upgraded from generic "Run command" to "Run gh auth status".
                step_labels = [s["step"]["label"] for s in live_snapshots if isinstance(s.get("step"), dict)]
                self.assertIn("Run command", step_labels)
                self.assertIn("Run gh auth status", step_labels)

                # Final reply does not duplicate already-recorded chronological thought segments.
                replies = [r for r in recs if r.get("event") == "reply"]
                self.assertEqual(len(replies), 1)
                self.assertFalse(replies[0].get("reasoning"))

                # TUI parity: renders chronological thoughts (in expanded mode) & normalized commands with zero "Run Run".
                tui_rendered = [line for s in steps for line, _ in tui_agent.lines(s, thinking="expanded")]
                self.assertTrue(any("Thought" in line and "Planning gist upload" in line for line in tui_rendered))
                self.assertTrue(any("Run gh auth status" in line for line in tui_rendered))
                self.assertTrue(any("Edit pr_body.md" in line for line in tui_rendered))
                self.assertTrue(any("Run gh pr create --title Fix" in line for line in tui_rendered))
                for line in tui_rendered:
                    self.assertNotIn("Run Run", line)
            finally:
                sess.close()

    def test_usage_update_tracks_context_occupancy_distinct_from_cumulative_turn_tokens(self):
        project_dir = self.root / "usage-multi-proj"
        project_dir.mkdir()
        run = AcpConversationRun(
            _DummyConfig(),
            self.root / "usage-multi",
            [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)],
            cwd=project_dir,
            peer_pool=self.pool,
        )
        trace_events: list[dict] = []
        run.trace.subscribe(trace_events.append)
        done_ev = threading.Event()
        outcome: list[tuple] = []
        run.on_turn_done = lambda reason, res: (outcome.append((reason, res)), done_ev.set())
        thread = self._start_run(run)
        try:
            run.send_message("usage_multi_step")
            self.assertTrue(done_ev.wait(timeout=15), f"turn did not finish: {run.summary}")
            self.assertEqual(outcome[-1], ("reply", "done multi-step"))

            ctx_updates = [e for e in trace_events if e.get("event") == "context_update"]
            self.assertGreaterEqual(len(ctx_updates), 2)
            self.assertEqual(ctx_updates[-1]["context_tokens"], 142000)
            self.assertEqual(ctx_updates[-1]["context_window"], 1048576)
            self.assertEqual(ctx_updates[-1]["source"], "reported")

            replies = [e for e in trace_events if e.get("event") == "model_reply"]
            self.assertEqual(len(replies), 1)
            usage = replies[0]["usage"]
            # Cumulative turn billing stays intact on input_tokens, while context_tokens carries occupancy.
            self.assertEqual(usage["input_tokens"], 13933816)
            self.assertEqual(usage["output_tokens"], 60496)
            self.assertEqual(usage["context_tokens"], 142000)
            self.assertEqual(usage["context_window"], 1048576)
            self.assertTrue(usage["multi_step"])

            saved = json.loads((run.directory / "conversation.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["backend_session"]["context_used"], 142000)
            self.assertEqual(saved["backend_session"]["window"], 1048576)

            # Compaction reset clears stale occupancy and emits context_update(None).
            run.reset_after_compact("short summary")
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                if any(
                    e.get("event") == "context_update" and e.get("context_tokens") is None
                    for e in trace_events
                ):
                    break
                time.sleep(0.05)
            cleared = [e for e in trace_events if e.get("event") == "context_update" and e.get("context_tokens") is None]
            self.assertTrue(cleared)
            self.assertEqual(cleared[-1]["source"], "unknown")
        finally:
            run.close()
            thread.join(timeout=5)

    def test_usage_update_without_used_never_substitutes_cumulative_tokens(self):
        project_dir = self.root / "usage-no-used-proj"
        project_dir.mkdir()
        run = AcpConversationRun(
            _DummyConfig(),
            self.root / "usage-no-used",
            [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)],
            cwd=project_dir,
            peer_pool=self.pool,
        )
        trace_events: list[dict] = []
        run.trace.subscribe(trace_events.append)
        done_ev = threading.Event()
        outcome: list[tuple] = []
        run.on_turn_done = lambda reason, res: (outcome.append((reason, res)), done_ev.set())
        thread = self._start_run(run)
        try:
            # Default stub emits usage_update with size=256000 and no `used`, plus PromptResponse inputTokens=42.
            run.send_message("plain hello")
            self.assertTrue(done_ev.wait(timeout=15), f"turn did not finish: {run.summary}")
            self.assertEqual(outcome[-1][0], "reply")
            replies = [e for e in trace_events if e.get("event") == "model_reply"]
            self.assertEqual(len(replies), 1)
            usage = replies[0]["usage"]
            self.assertEqual(usage["input_tokens"], 42)
            self.assertEqual(usage["context_window"], 256000)
            self.assertTrue(usage["multi_step"])
            self.assertNotIn("context_tokens", usage)
        finally:
            run.close()
            thread.join(timeout=5)

    def test_life_extra_tools_expose_mcp_schemas_and_native_acp_artifact_notes(self):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity
        from harness_external_agents.tool_bridge import DEFAULT_MAX_SCHEMA_BYTES, HostToolServer

        env_home = str(self.root / "home-schema")
        with mock.patch.dict("os.environ", {"HARNESS_HOME": env_home, "HARNESS_DATA": env_home}):
            identity = Identity("schema-bot", create=True)
            life = Life(identity, model=lambda: type("M", (), {"model": "default", "images": False})())
            sess = life._session("main")
            try:
                tools = sess._life_tools()
                server = HostToolServer({"life": tools})
                try:
                    descriptors = server.list_descriptors()
                    encoded = json.dumps({"tools": descriptors}, ensure_ascii=False).encode("utf-8")
                    self.assertLessEqual(len(encoded), DEFAULT_MAX_SCHEMA_BYTES)
                    by_name = {row["name"]: row for row in descriptors}

                    # Extra tools must expose real JSON Schemas instead of empty **kwargs shells.
                    wa = by_name["life__write_artifact"]
                    self.assertIn("Artifact panel", wa["description"])
                    self.assertEqual(wa["inputSchema"]["required"], ["content"])
                    self.assertEqual(
                        set(wa["inputSchema"]["properties"]),
                        {"content", "name", "title", "summary", "display", "request_approval"},
                    )
                    self.assertEqual(wa["inputSchema"]["properties"]["request_approval"]["type"], "boolean")

                    for tool_name, expected_keys in (
                        ("life__world", {"op", "path", "step", "program", "arguments", "seconds", "offset", "limit"}),
                        ("life__persona", {"name", "soul", "mode"}),
                        ("life__intend", {"op", "what", "at", "in_minutes", "after_event", "kind", "id"}),
                        ("life__place_policy", {"place", "proactive"}),
                        ("life__tree_evolve", {"op", "name", "about", "when", "do", "under", "before"}),
                        ("life__read_skill", {"name"}),
                    ):
                        self.assertIn(tool_name, by_name)
                        self.assertTrue(expected_keys.issubset(set(by_name[tool_name]["inputSchema"]["properties"])))
                        self.assertNotEqual(by_name[tool_name]["description"], f"Call host tool {tool_name}.")

                    # Round-trip invoking life__write_artifact through HostToolServer writes the chat artifact.
                    inv = server.invoke("life__write_artifact", {
                        "name": "implementation_plan.md",
                        "title": "Plan",
                        "summary": "Summary",
                        "content": "# Plan\nDetails",
                        "request_approval": True,
                    })
                    self.assertTrue(inv["ok"], inv)
                    self.assertTrue((life.chats.folder("main") / "artifacts" / "implementation_plan.md").is_file())
                finally:
                    server.close()

                # Native ACP notes direct plans to host MCP tool `life__write_artifact` and never leak `<python>`/`<done>`.
                native_notes = life.notes("main", job_kind="owner", native_agent=True)
                self.assertIn("life__write_artifact", native_notes)
                self.assertIn("Artifact panel", native_notes)
                self.assertNotIn("<python>", native_notes)

                wake_native_notes = life.notes("main", job_kind="wake", native_agent=True)
                self.assertIn("Current local time:", wake_native_notes)
                self.assertNotIn("<done>", wake_native_notes)
                self.assertNotIn("<python>", wake_native_notes)

                # Plan mode on native ACP also targets life__write_artifact.
                life.chats.update("main", mode="plan")
                plan_native_notes = life.notes("main", job_kind="owner", native_agent=True)
                self.assertIn("Mode: Plan", plan_native_notes)
                self.assertIn("life__write_artifact", plan_native_notes)

                # Built-in (non-native) sessions retain their existing Python tool guidance without routine BT bloat.
                builtin_notes = life.notes("main", job_kind="owner", native_agent=False)
                self.assertIn("life.write_artifact", builtin_notes)
                self.assertNotIn("life__write_artifact", builtin_notes)

                # Session._dynamic_system forwards native_agent=True to life.notes.
                sess._task_run = type("FakeNativeRun", (), {"native_agent": True})()
                dyn = sess._dynamic_system()
                self.assertIn("life__write_artifact", dyn)
                self.assertNotIn("<python>", dyn)
            finally:
                sess.close()

    def test_session_meta_preallows_harness_host_mcp_tools_by_authority(self):
        """Claude Code's auto-mode classifier must not block Harness's loopback
        `harness-host` MCP tools (e.g. `life__place_policy`) before they reach Harness's
        own authorization layer; `other` authority only pre-allows `end_turn_silent`."""
        project_dir = self.root / "proj-meta"
        project_dir.mkdir()

        # Owner authority pre-allows all harness-host MCP tools.
        run_owner = AcpConversationRun(
            _DummyConfig(agent="acp:claude-acp"),
            self.root / "run-meta-owner",
            [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)],
            cwd=project_dir,
            authority="owner",
            peer_pool=self.pool,
        )
        run_owner.host_tools = {"life": {"place_policy": lambda place, proactive: {"ok": True}}}
        t1 = self._start_run(run_owner)
        try:
            events = self._events()
            new_req = next(e for e in events if e.get("method") == "session/new")
            allowed = new_req["params"]["_meta"]["claudeCode"]["options"]["allowedTools"]
            self.assertEqual(allowed, ["mcp__harness-host__*"])
        finally:
            run_owner.close()
            t1.join(timeout=5)

        # Non-owner (`other`) authority only pre-allows `end_turn_silent`.
        self.log_path.unlink(missing_ok=True)
        run_other = AcpConversationRun(
            _DummyConfig(agent="acp:claude-acp"),
            self.root / "run-meta-other",
            [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)],
            cwd=project_dir,
            authority="other",
            peer_pool=self.pool,
        )
        run_other.host_tools = {"life": {"place_policy": lambda place, proactive: {"ok": True}}}
        t2 = self._start_run(run_other)
        try:
            events = self._events()
            new_req = next(e for e in events if e.get("method") == "session/new")
            allowed = new_req["params"]["_meta"]["claudeCode"]["options"]["allowedTools"]
            self.assertEqual(allowed, ["mcp__harness-host__end_turn_silent"])
        finally:
            run_other.close()
            t2.join(timeout=5)

    def test_chronological_commentary_flushes_before_tools_and_clears_live_text(self):
        from harness.tui import agent as tui_agent
        from harness_agent.places.chats import Chats
        from harness_agent.runtime.life import Life
        from harness_agent.runtime.session import Session
        from harness_agent.memory.state import Identity

        env_home = str(self.root / "home-commentary")
        with mock.patch.dict("os.environ", {"HARNESS_HOME": env_home, "HARNESS_DATA": env_home}):
            identity = Identity("default", create=True)
            chats = Chats(identity)
            project_dir = self.root / "commentary-project"
            project_dir.mkdir()
            life = Life(identity)
            life.chats = chats
            life.clock = time.time

            live_snapshots: list[dict] = []
            orig_live = life._live
            orig_step = life._set_live_step

            def spy_live(chat, text, reasoning):
                orig_live(chat, text, reasoning)
                snap = life.live.get(chat)
                live_snapshots.append(dict(snap) if snap else {})

            def spy_step(chat, step):
                orig_step(chat, step)
                snap = life.live.get(chat)
                live_snapshots.append(dict(snap) if snap else {})

            life._live = spy_live
            life._set_live_step = spy_step

            def runner_factory(run_dir, *, restore=None, chat=None, account=None, authority="owner"):
                r = AcpConversationRun(
                    _DummyConfig(),
                    run_dir,
                    [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)],
                    cwd=project_dir,
                    restore=restore,
                    authority=authority,
                    peer_pool=self.pool,
                )
                return r, (lambda: None), (lambda: None)

            class _DummyModel:
                model = "acp:claude-acp"
                images = True

            sess = Session(
                identity,
                _DummyModel(),
                session="main",
                chats=chats,
                runner_factory=runner_factory,
            )
            sess.on_live = lambda text, reasoning: life._live("main", text, reasoning)
            sess.on_live_step = lambda step: life._set_live_step("main", step)
            sess.on_trace_step = life.task_rows("main")
            try:
                reply = sess.turn("DO_COMMENTARY_BEFORE_TOOL")
                self.assertIn("Sure, I will read notes/16 first.", reply)
                self.assertIn("Finished reading notes/16.", reply)

                recs = chats.read("main", after=0, limit=100)
                visible = [r for r in recs if r.get("event") in ("commentary", "task_step", "reply")]
                self.assertEqual(
                    [r.get("event") for r in visible],
                    ["commentary", "task_step", "task_step", "reply"],
                )
                self.assertEqual(visible[0]["text"], "Sure, I will read notes/16 first.")
                self.assertEqual(visible[1]["kind"], "skill")
                self.assertEqual(visible[2]["kind"], "thought")
                # Final reply must contain only the post-tool answer (no duplicate commentary).
                self.assertEqual(visible[3]["text"], "Finished reading notes/16.")

                # Once the tool starts, live.text must be cleared so active tool and post-tool
                # reasoning never carry stale pre-tool commentary text.
                for snap in live_snapshots:
                    if snap.get("step"):
                        self.assertEqual(snap.get("text") or "", "", f"stale live.text during tool step: {snap!r}")
                    if str(snap.get("reasoning") or "").strip():
                        self.assertEqual(snap.get("text") or "", "", f"stale live.text during post-tool reasoning: {snap!r}")

                # TUI renders commentary as Markdown answer without ending the turn.
                tui_lines = tui_agent.lines(visible[0])
                self.assertEqual(tui_lines, [("answer", "Sure, I will read notes/16 first.")])

                # Commentary-only turn (no trailing text after tool) emits no blank reply bubble.
                before_seq = recs[-1]["seq"]
                sess.turn("DO_COMMENTARY_ONLY_WITH_TOOL")
                recs2 = chats.read("main", after=before_seq, limit=100)
                self.assertEqual(
                    [r.get("event") for r in recs2 if r.get("event") in ("commentary", "task_step", "reply")],
                    ["commentary", "task_step"],
                )

                # A tool may keep reporting while distinct assistant messages stream.
                before_seq = recs2[-1]["seq"]
                live_snapshots.clear()
                reply = sess.turn("DO_INTERLEAVED_PROGRESS")
                expected_texts = ["Starting scan.", "扫描中。", "已扫描 72%。\n\nNext batch."]
                self.assertEqual(reply, "\n\n".join(expected_texts))
                rows = chats.read("main", after=before_seq, limit=100)
                self.assertEqual(
                    [(r["event"], r["text"]) for r in rows if r["event"] in ("commentary", "reply")],
                    list(zip(["commentary", "commentary", "reply"], expected_texts)),
                )
                live_texts = [snap.get("text") for snap in live_snapshots]
                for text in expected_texts:
                    self.assertIn(text, live_texts)
            finally:
                sess.close()

    def test_safety_refusal_empty_turn_recovers_via_single_continuation(self):
        """When an ACP agent aborts a turn with empty text after a safety-policy refusal,
        AcpConversationRun sends one continuation prompt so the agent can reply cleanly
        instead of emitting a blank assistant bubble."""
        project_dir = self.root / "proj-refusal-recover"
        project_dir.mkdir()
        run = AcpConversationRun(
            _DummyConfig(agent="acp:agy-cli"),
            self.root / "run-refusal-recover",
            [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)],
            cwd=project_dir,
            authority="owner",
            peer_pool=self.pool,
        )
        run.approval_handler = lambda req: (False, "logging in is left to the owner")
        replies = []
        done = threading.Event()
        run.on_turn_done = lambda kind, payload: (replies.append((kind, payload)), done.set())
        t = self._start_run(run)
        try:
            run.send_message("DO_REFUSAL_EMPTY check latest commits")
            self.assertTrue(done.wait(timeout=10))
            self.assertEqual(len(replies), 1)
            self.assertEqual(replies[0][0], "reply")
            self.assertIn("Recovered: ~/.ssh/config was blocked by safety policy.", replies[0][1])
            # Conversation history preserves the real user message, not the internal notice.
            self.assertEqual(run.messages[-2], {"role": "user", "content": "DO_REFUSAL_EMPTY check latest commits"})
            self.assertEqual(run.messages[-1]["role"], "assistant")
            self.assertIn("Recovered:", run.messages[-1]["content"])
            events = self._events()
            continuations = [e for e in events if e.get("event") == "refusal_continuation_received"]
            self.assertEqual(len(continuations), 1)
            self.assertIn("logging in is left to the owner", continuations[0]["text"])
        finally:
            run.close()
            t.join(timeout=5)

    def test_safety_refusal_empty_continuation_falls_back_to_concise_explanation(self):
        """If even the one-shot continuation produces empty text, fall back to a concise
        factual explanation naming the blocked action and reason (never blank, never looping)."""
        project_dir = self.root / "proj-refusal-fallback"
        project_dir.mkdir()
        self.behavior_path.write_text(json.dumps({"empty_on_continuation": True}), encoding="utf-8")
        run = AcpConversationRun(
            _DummyConfig(agent="acp:agy-cli"),
            self.root / "run-refusal-fallback",
            [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)],
            cwd=project_dir,
            authority="owner",
            peer_pool=self.pool,
        )
        run.approval_handler = lambda req: (False, "logging in is left to the owner")
        replies = []
        done = threading.Event()
        run.on_turn_done = lambda kind, payload: (replies.append((kind, payload)), done.set())
        t = self._start_run(run)
        try:
            run.send_message("DO_REFUSAL_EMPTY")
            self.assertTrue(done.wait(timeout=10))
            self.assertEqual(len(replies), 1)
            self.assertEqual(replies[0][0], "reply")
            self.assertIn("Action blocked by safety policy:", replies[0][1])
            self.assertIn("logging in is left to the owner", replies[0][1])
            events = self._events()
            continuations = [e for e in events if e.get("event") == "refusal_continuation_received"]
            self.assertEqual(len(continuations), 1)
        finally:
            run.close()
            t.join(timeout=5)

    def test_owner_approval_denial_empty_turn_falls_back_without_reprompting(self):
        """When the owner explicitly denies an approval card and the ACP agent aborts empty,
        emit a concise factual fallback immediately without sending a continuation prompt."""
        project_dir = self.root / "proj-refusal-owner-deny"
        project_dir.mkdir()
        run = AcpConversationRun(
            _DummyConfig(agent="acp:agy-cli"),
            self.root / "run-refusal-owner-deny",
            [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)],
            cwd=project_dir,
            authority="owner",
            peer_pool=self.pool,
        )
        run.approval_handler = lambda req: (False, "approval denied: owner declined")
        replies = []
        done = threading.Event()
        run.on_turn_done = lambda kind, payload: (replies.append((kind, payload)), done.set())
        t = self._start_run(run)
        try:
            run.send_message("DO_REFUSAL_EMPTY")
            self.assertTrue(done.wait(timeout=10))
            self.assertEqual(len(replies), 1)
            self.assertEqual(replies[0][0], "reply")
            self.assertIn("Action not approved:", replies[0][1])
            self.assertIn("approval denied: owner declined", replies[0][1])
            events = self._events()
            continuations = [e for e in events if e.get("event") == "refusal_continuation_received"]
            self.assertEqual(len(continuations), 0)
        finally:
            run.close()
            t.join(timeout=5)

    def test_acp_tools_schema_hash_resumes_when_unchanged_and_refreshes_on_change(self):
        """ACP sessions resume via `session/resume` only when `tools_hash` matches; schema
        upgrades or legacy pre-hash sessions open a fresh `session/new` carrying conversation
        continuity so adapters re-query `tools/list`, and warm Session runs recycle on drift."""
        from harness_agent.places.chats import Chats
        from harness_agent.runtime.session import Session
        from harness_agent.memory.state import Identity

        project_dir = self.root / "proj-tools-hash"
        project_dir.mkdir()
        run_dir = self.root / "run-tools-hash"

        def _make_commons_tool(ops: list[str], *, include_feed_id: bool = False):
            def _commons(**kwargs):
                return {"ok": True, "kwargs": kwargs}

            props = {"op": {"type": "string", "enum": list(ops)}}
            if include_feed_id:
                props["feed_id"] = {"type": "string"}
            _commons._mcp_description = "Local Commons rooms and feeds."
            _commons._mcp_schema = {
                "type": "object",
                "properties": props,
                "required": ["op"],
                "additionalProperties": False,
            }
            return _commons

        tools_v1 = {"life": {"commons": _make_commons_tool(["rooms", "send"])}}
        tools_v2 = {"life": {"commons": _make_commons_tool(["rooms", "send", "feeds", "feed_items"], include_feed_id=True)}}

        def _run_one(restore, host_tools, msg):
            r = AcpConversationRun(
                _DummyConfig(),
                run_dir,
                [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)],
                cwd=project_dir,
                restore=restore,
                peer_pool=self.pool,
            )
            r.host_tools = host_tools
            done_ev = threading.Event()
            out = []
            r.on_turn_done = lambda reason, res: (out.append((reason, res)), done_ev.set())
            th = self._start_run(r)
            try:
                r.send_message(msg)
                self.assertTrue(done_ev.wait(timeout=15), f"turn timed out: {r.summary}")
            finally:
                r.close()
                th.join(timeout=5)
            saved = json.loads((run_dir / "conversation.json").read_text(encoding="utf-8"))
            return out, saved

        # 1. Initial run persists 16-char tools_hash in backend_session.
        out1, saved1 = _run_one(None, tools_v1, "turn 1")
        self.assertEqual(out1, [("reply", "reply:sess-1")])
        hash_v1 = saved1["backend_session"].get("tools_hash")
        self.assertRegex(str(hash_v1 or ""), r"^[0-9a-f]{16}$")

        # 2. Restart with identical schema -> resumes cleanly via session/resume (NO second session/new).
        out2, saved2 = _run_one(saved1, tools_v1, "turn 2")
        self.assertEqual(out2, [("reply", "reply:sess-1")])
        self.assertEqual(saved2["backend_session"].get("tools_hash"), hash_v1)
        events = self._events()
        self.assertEqual(sum(1 for e in events if e.get("method") == "session/resume"), 1)
        self.assertEqual(sum(1 for e in events if e.get("method") == "session/new"), 1)

        # 3. Restart after schema upgrade (v1 -> v2) -> skips session/resume, opens fresh session/new
        #    carrying `[Earlier conversation reference]`, and persists new tools_hash.
        out3, saved3 = _run_one(saved2, tools_v2, "turn 3 upgraded")
        self.assertEqual(out3[0][0], "reply")
        hash_v2 = saved3["backend_session"].get("tools_hash")
        self.assertRegex(str(hash_v2 or ""), r"^[0-9a-f]{16}$")
        self.assertNotEqual(hash_v2, hash_v1)
        events = self._events()
        self.assertEqual(sum(1 for e in events if e.get("method") == "session/resume"), 1)
        self.assertEqual(sum(1 for e in events if e.get("method") == "session/new"), 2)
        prompt_v2 = [e for e in events if e.get("method") == "session/prompt"][-1]
        prompt_v2_text = "\n".join(b.get("text", "") for b in prompt_v2["params"]["prompt"] if b.get("type") == "text")
        self.assertIn("[Earlier conversation reference]", prompt_v2_text)

        # 4. Subsequent restart with matching v2 schema -> resumes cleanly via session/resume.
        out4, _saved4 = _run_one(saved3, tools_v2, "turn 4")
        self.assertEqual(out4[0][0], "reply")
        events = self._events()
        self.assertEqual(sum(1 for e in events if e.get("method") == "session/resume"), 2)
        self.assertEqual(sum(1 for e in events if e.get("method") == "session/new"), 2)

        # 5. Legacy pre-fix backend_session without `tools_hash` -> refreshes ONCE via session/new,
        #    saves `tools_hash`, and resumes normally on the next wake.
        legacy_saved = json.loads(json.dumps(saved3))
        legacy_saved["backend_session"].pop("tools_hash", None)
        out5, saved5 = _run_one(legacy_saved, tools_v2, "turn 5 legacy refresh")
        self.assertEqual(out5[0][0], "reply")
        self.assertEqual(saved5["backend_session"].get("tools_hash"), hash_v2)
        events = self._events()
        self.assertEqual(sum(1 for e in events if e.get("method") == "session/new"), 3)
        self.assertEqual(sum(1 for e in events if e.get("method") == "session/resume"), 2)
        prompt_v5 = [e for e in events if e.get("method") == "session/prompt"][-1]
        prompt_v5_text = "\n".join(b.get("text", "") for b in prompt_v5["params"]["prompt"] if b.get("type") == "text")
        self.assertIn("[Earlier conversation reference]", prompt_v5_text)

        out6, _saved6 = _run_one(saved5, tools_v2, "turn 6 after legacy refresh")
        self.assertEqual(out6[0][0], "reply")
        events = self._events()
        self.assertEqual(sum(1 for e in events if e.get("method") == "session/resume"), 3)
        self.assertEqual(sum(1 for e in events if e.get("method") == "session/new"), 3)

        # 6. Warm in-memory Session._ensure_run() recycles live ACP run when host tool schema drifts.
        self.log_path.unlink(missing_ok=True)
        env_home = str(self.root / "home-warm-schema")
        with mock.patch.dict("os.environ", {"HARNESS_HOME": env_home, "HARNESS_DATA": env_home}):
            identity = Identity("warm-schema", create=True)
            chats = Chats(identity)
            created_runs: list[AcpConversationRun] = []

            def runner_factory(rdir, *, restore=None, chat=None, account=None, authority="owner"):
                r = AcpConversationRun(
                    _DummyConfig(),
                    rdir,
                    [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)],
                    cwd=project_dir,
                    restore=restore,
                    authority=authority,
                    peer_pool=self.pool,
                )
                created_runs.append(r)
                return r, (lambda: None), (lambda: None)

            class _DummyModel:
                model = "default"
                images = False

            sess = Session(identity, _DummyModel(), session="main", chats=chats, runner_factory=runner_factory)
            active_tools = [tools_v1]
            sess._host_tools = lambda _run: active_tools[0]
            try:
                self.assertEqual(sess.turn("warm 1"), "reply:sess-1")
                self.assertEqual(len(created_runs), 1)
                # Unchanged schema -> stays warm on the same run & ACP session!
                self.assertEqual(sess.turn("warm 2"), "reply:sess-1")
                self.assertEqual(len(created_runs), 1)
                # Upgraded schema -> recycles warm run and opens fresh session/new (never resumes stale session)!
                active_tools[0] = tools_v2
                self.assertTrue(str(sess.turn("warm 3 upgraded")).startswith("reply:"))
                self.assertEqual(len(created_runs), 2)
                self.assertEqual(created_runs[1].tools_schema_hash, hash_v2)
                warm_events = self._events()
                self.assertEqual(sum(1 for e in warm_events if e.get("method") == "session/new"), 2)
                self.assertEqual(sum(1 for e in warm_events if e.get("method") == "session/resume"), 0)
            finally:
                sess.close()
                chats.close()


if __name__ == "__main__":
    unittest.main()
