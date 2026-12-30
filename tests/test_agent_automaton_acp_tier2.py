"""Regression and contract tests for Agent Automaton Alignment PR 3 (Tier 2A + Tier 2B):

1. Tier 2A — ACP `session/request_permission` 0-LLM Behavior Tree Guard:
   - `Life._mediate_approval`: BT `stop` refuses matching ACP permission requests BEFORE
     `allow` or owner `approvals.ask(...)`, emits internal `action.refused` (`own=True`,
     zero `unhandled_world` wake), and NEVER weakens or overrides L4 `refuse`.
   - `harness-host` MCP bridge tools are exempt from `_mediate_approval` double-guarding.
   - `AcpSession._permission` and standalone `AcpConversationRun._resolve_permission`
     consult `action_guard`, emit `action_refused`, and reject immediately; when both
     `approval_handler` and `action_guard` are attached via `Life`, BT guard runs ONCE.

2. Tier 2B — Session-Isolated 0-LLM Pre-Tool Hooks across Claude, Codex, Gemini/AGY, Cursor:
   - Real loopback `BTHookServer` + real subprocess CLI `python -m harness_external_agents.bt_hook`:
     allow/deny protocol per vendor, ZERO `updatedInput`/`additionalContext` injection,
     `mcp__harness-host__*` bypass, auth enforcement (`403`), and all 3 fail-open modes
     (unreachable server, timeout, server `action_guard` exception) with non-silent audit logs.
   - Strict session isolation: byte-for-byte invariance of `~/.claude`, `~/.codex`,
     `~/.gemini`, `~/.cursor` (even when `cwd == ~`); clean `git status --porcelain` in both
     normal git repos and git worktrees during active session AND after teardown; lossless
     non-destructive merge & byte-for-byte restore of pre-existing workspace hook configs.
   - Startup self-check (`GET /health`) and visible `bt_hook.status` trace events in
     `AcpConversationRun` (active, failed, restricted-room skip, Claude `_meta.claudeCode.options.settings`).
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "packages" / "external-agents"))
sys.path.insert(0, str(ROOT / "packages" / "agent"))

import helpers  # noqa: F401
from harness.sdk import TaskConfig, Trace  # noqa: E402
from harness_external_agents.acp import AcpSession  # noqa: E402
from harness_external_agents.acp_runtime import SharedPeerPool  # noqa: E402
from harness_external_agents.bt_hook import (  # noqa: E402
    BTHookServer,
    BTHookSessionConfig,
    HARNESS_BT_HOOK_ID_KEY,
    detect_hook_vendor,
    extract_hook_call,
    is_harness_host_tool,
)
from harness_external_agents.conversation import AcpConversationRun  # noqa: E402
from test_agent_life import NoTasks, Recorder  # noqa: E402


class _Clock:
    def __init__(self, start: float = 1_796_400_000.0):
        self.now = float(start)

    def __call__(self) -> float:
        return self.now


def _git(cwd: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=True,
    )
    return res.stdout


def _run_hook_cli(
    vendor: str,
    payload: dict,
    *,
    url: str | None = None,
    token: str | None = None,
    timeout: str = "2.0",
    fallback_log: Path | None = None,
) -> subprocess.CompletedProcess:
    pkg_dir = str(ROOT / "packages" / "external-agents")
    existing_pp = os.environ.get("PYTHONPATH", "")
    pp = os.pathsep.join([pkg_dir, existing_pp]) if existing_pp else pkg_dir
    env = {
        **os.environ,
        "PYTHONPATH": pp,
        "HARNESS_BT_HOOK_TIMEOUT": str(timeout),
    }
    if url is not None:
        env["HARNESS_BT_HOOK_URL"] = url
    else:
        env.pop("HARNESS_BT_HOOK_URL", None)
    if token is not None:
        env["HARNESS_BT_HOOK_TOKEN"] = token
    else:
        env.pop("HARNESS_BT_HOOK_TOKEN", None)
    if fallback_log is not None:
        env["HARNESS_BT_HOOK_FALLBACK_LOG"] = str(fallback_log)
    else:
        env.pop("HARNESS_BT_HOOK_FALLBACK_LOG", None)

    return subprocess.run(
        [sys.executable, "-m", "harness_external_agents.bt_hook", "--vendor", vendor],
        input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        capture_output=True,
        env=env,
        timeout=10,
    )


class Tier2AAcpPermissionGuardTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(
            os.environ,
            {"HARNESS_HOME": self.folder.name, "HARNESS_DATA": self.folder.name},
        )
        self.env.start()
        from harness_agent.memory.state import Identity

        self.identity = Identity("default")

    def tearDown(self):
        self.env.stop()
        self.folder.cleanup()

    def _life(self):
        from harness_agent.runtime.life import Life

        return Life(
            self.identity,
            model=lambda: Recorder([]),
            tasks=lambda row: NoTasks(),
            clock=_Clock(),
        )

    def test_mediate_approval_bt_stop_blocks_before_allow_and_owner_card_with_internal_event(self):
        life = self._life()
        try:
            life.levels["main"] = "owner"
            home_row = life._home_place_row()

            # Add BT stop guard on `bash` (lowercase) — must match ACP tool `"Bash"` too
            res = life.tree_evolve("main", {
                "op": "add",
                "name": "guard_stop_bash_rm",
                "parent": "root",
                "when": {"action": "bash", "match": {"command": {"contains": "rm -rf"}}},
                "do": {"stop": True, "remind": "never run recursive rm"},
                "about": "block rm -rf in bash",
            })
            self.assertIn("added", res, res)

            # Also add BT stop guard on `edit` (canonical verb)
            res2 = life.tree_evolve("main", {
                "op": "add",
                "name": "guard_stop_edit_lock",
                "parent": "root",
                "when": {"action": "edit"},
                "do": {"stop": True, "remind": "edits frozen"},
            })
            self.assertIn("added", res2, res2)

            ws_dir = Path(home_row["folder"])
            ws_dir.mkdir(parents=True, exist_ok=True)
            req_bash = {
                "id": "perm-1",
                "kind": "run",
                "tool": "Bash",
                "target": "rm -rf ./tmp",
                "input": {"command": "rm -rf ./tmp", "cwd": str(ws_dir)},
            }
            req_edit = {
                "id": "perm-2",
                "kind": "edit",
                "tool": "Edit",
                "target": str(ws_dir / "note.txt"),
                "input": {"path": str(ws_dir / "note.txt")},
            }
            req_safe = {
                "id": "perm-3",
                "kind": "run",
                "tool": "Bash",
                "target": "git status",
                "input": {"command": "git status", "cwd": str(ws_dir)},
            }

            with (
                mock.patch.object(life.approvals, "ask", side_effect=AssertionError("must not pop approval card")) as ask_spy,
                mock.patch.object(life, "_emit_internal_event", wraps=life._emit_internal_event) as emit_spy,
            ):
                ok1, reason1 = life._mediate_approval("main", home_row, req_bash)
                ok2, reason2 = life._mediate_approval("main", home_row, req_edit)
                ok3, _reason3 = life._mediate_approval("main", home_row, req_safe)

            self.assertFalse(ok1)
            self.assertIn("blocked by Behavior Tree", reason1)
            self.assertIn("guard_stop_bash_rm", reason1)

            self.assertFalse(ok2)
            self.assertIn("blocked by Behavior Tree", reason2)
            self.assertIn("guard_stop_edit_lock", reason2)

            self.assertTrue(ok3, "non-matching safe bash command must remain allowed")
            self.assertEqual(ask_spy.call_count, 0)

            refused_events = [c for c in emit_spy.call_args_list if len(c.args) >= 2 and c.args[1] == "action.refused"]
            self.assertEqual(len(refused_events), 2)
            for call in refused_events:
                self.assertEqual(call.kwargs.get("own"), True)
                self.assertEqual(call.args[2].get("source"), "acp_permission")
            # Drain queued internal `action.refused` events and verify zero `unhandled_world` wake
            queued = []
            while not life.inbox.empty():
                queued.append(life.inbox.get_nowait())
            queued_refused = [
                ev for tag, _target, ev in queued
                if tag == "internal_event" and isinstance(ev, dict) and ev.get("kind") == "action.refused"
            ]
            self.assertEqual(len(queued_refused), 2, queued)
            for ev in queued_refused:
                self.assertEqual(ev.get("scope"), "internal")
                self.assertIs(ev.get("own"), True)
                with mock.patch.object(life, "_submit") as submit_spy:
                    routed = life._handle_internal_event("main", ev)
                self.assertIsNone(routed)
                submit_spy.assert_not_called()
        finally:
            life.close()

    def test_mediate_approval_l4_refuse_always_wins_over_bt_and_host_bridge_exempt(self):
        life = self._life()
        try:
            home_row = life._home_place_row()
            life.levels["main"] = "own"
            outside_file = str(Path(self.folder.name) / "outside_secret.txt")
            del_outside = {
                "id": "perm-l4",
                "kind": "delete",
                "tool": "Bash",
                "effect": "delete",
                "target": f"rm {outside_file}",
                "input": {"command": f"rm -f {outside_file}"},
            }
            with mock.patch.object(life, "_check_action_stop", wraps=life._check_action_stop) as bt_spy:
                ok_ext, reason_ext = life._mediate_approval("main", home_row, del_outside)
                self.assertFalse(ok_ext, "L4 must refuse autonomous delete outside personal workspace")
                self.assertNotIn("blocked by Behavior Tree", reason_ext)
                # L4 refused BEFORE BT was even consulted
                self.assertEqual(bt_spy.call_count, 0)

                # Host bridge tools must early-return and NEVER double-trigger BT guard in _mediate_approval
                bridge_req = {
                    "id": "perm-bridge",
                    "kind": "tool",
                    "tool": "mcp__harness-host__life__remember",
                    "target": "mcp__harness-host__life__remember",
                }
                ok_bridge, reason_bridge = life._mediate_approval("main", home_row, bridge_req)
                self.assertTrue(ok_bridge)
                self.assertEqual(reason_bridge, "host bridge tool")
                self.assertEqual(bt_spy.call_count, 0)
        finally:
            life.close()

    def test_standalone_acp_session_permission_action_guard_rejects_before_offer(self):
        run_dir = Path(self.folder.name) / "acp-sess"
        cwd = Path(self.folder.name) / "acp-cwd"
        cwd.mkdir(parents=True, exist_ok=True)
        sess = AcpSession(run_dir, "claude-acp", cwd, ["fake-acp"])
        sess.external_id = "ext-1"
        sess.active = object()
        replies: list[tuple] = []
        sess.peer = mock.MagicMock()
        sess.peer.reply.side_effect = lambda ident, **kw: replies.append((ident, kw))
        events: list[dict] = []
        sess.trace.subscribe(lambda ev: events.append(dict(ev)))

        sess.action_guard = lambda tool_name, args: {
            "end": "refused",
            "node": "guard_stop_bash",
            "reason": "blocked by Behavior Tree node guard_stop_bash: no shell",
        }
        with mock.patch.object(sess, "offer", side_effect=AssertionError("offer must not be called")) as offer_spy:
            sess._permission(
                42,
                {
                    "sessionId": "ext-1",
                    "toolCall": {
                        "toolCallId": "tc-1",
                        "title": "Bash",
                        "kind": "execute",
                        "rawInput": {"command": "echo hi"},
                    },
                    "options": [
                        {"kind": "allow_once", "optionId": "opt-allow"},
                        {"kind": "reject_once", "optionId": "opt-reject"},
                    ],
                },
            )

        self.assertEqual(offer_spy.call_count, 0)
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0][0], 42)
        self.assertEqual(replies[0][1]["result"]["outcome"], {"outcome": "selected", "optionId": "opt-reject"})
        refused_trace = [e for e in events if e.get("event") == "action_refused"]
        self.assertEqual(len(refused_trace), 1)
        self.assertEqual(refused_trace[0].get("node"), "guard_stop_bash")

    def test_acp_conversation_run_resolve_permission_no_duplicate_guard_with_life_and_works_standalone(self):
        # (a) Standalone AcpConversationRun without approval_handler uses action_guard directly
        run_dir = Path(self.folder.name) / "conv-standalone"
        cwd = Path(self.folder.name) / "work"
        cwd.mkdir(parents=True, exist_ok=True)
        cfg = TaskConfig(
            path=run_dir / "chat.toml",
            task="chat",
            seeds=[0],
            embodiment="none",
            system_prompt="",
            base_prompt="",
            main={"agent": "claude-acp", "model": "claude-acp"},
            verifier={},
            runtime={},
            environment={},
            max_model_calls=10,
            max_wall_seconds=60,
        )
        run = AcpConversationRun(cfg, run_dir, ["fake"], cwd=cwd)
        replies: list[tuple] = []
        run._reply_permission = lambda ident, opt: replies.append((ident, opt))
        events: list[dict] = []
        run.trace.subscribe(lambda ev: events.append(dict(ev)))
        run.action_guard = lambda tool, args: {
            "end": "refused",
            "node": "guard_no_bash",
            "reason": "blocked by Behavior Tree node guard_no_bash: denied",
        }
        run._resolve_permission(
            7,
            {
                "toolCall": {"toolCallId": "tc-7", "title": "Bash", "kind": "execute", "rawInput": {"command": "ls"}},
                "options": [
                    {"kind": "allow_once", "optionId": "allow-1"},
                    {"kind": "reject_once", "optionId": "reject-1"},
                ],
            },
        )
        self.assertEqual(replies, [(7, "reject-1")])
        self.assertTrue(any(e.get("event") == "action_refused" and e.get("node") == "guard_no_bash" for e in events))

        # (b) Wired through Life (BOTH approval_handler AND action_guard set): BT guard runs ONCE
        life = self._life()
        try:
            life.levels["main"] = "owner"
            home_row = life._home_place_row()
            life.tree_evolve("main", {
                "op": "add",
                "name": "guard_once_bash",
                "parent": "root",
                "when": {"action": "bash"},
                "do": {"stop": True, "remind": "once only"},
            })
            sess = life._session("main")
            run2_dir = Path(self.folder.name) / "conv-wired"
            run2 = AcpConversationRun(cfg, run2_dir, ["fake"], cwd=Path(home_row["folder"]))
            run2.approval_handler = sess.approval_handler
            run2.action_guard = sess._make_action_guard()
            replies2: list[tuple] = []
            run2._reply_permission = lambda ident, opt: replies2.append((ident, opt))

            with mock.patch.object(life, "_emit_internal_event", wraps=life._emit_internal_event) as emit_spy:
                run2._resolve_permission(
                    8,
                    {
                        "toolCall": {
                            "toolCallId": "tc-8",
                            "title": "Bash",
                            "kind": "execute",
                            "rawInput": {"command": "echo hi", "cwd": home_row["folder"]},
                        },
                        "options": [
                            {"kind": "allow_once", "optionId": "allow-8"},
                            {"kind": "reject_once", "optionId": "reject-8"},
                        ],
                    },
                )
            self.assertEqual(replies2, [(8, "reject-8")])
            refused = [c for c in emit_spy.call_args_list if len(c.args) >= 2 and c.args[1] == "action.refused"]
            self.assertEqual(len(refused), 1, f"expected exactly 1 action.refused event, got {len(refused)}")
        finally:
            life.close()


class Tier2BBTHookProtocolAndFailOpenTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)

    def tearDown(self):
        self.folder.cleanup()

    def test_all_four_vendors_allow_deny_no_injection_and_host_bridge_bypass(self):
        events: list[tuple[str, dict]] = []
        guard_calls: list[tuple[str, dict]] = []

        def guard(tool_name: str, args: dict):
            guard_calls.append((tool_name, dict(args)))
            cmd = str(args.get("command") or "")
            if "FORBIDDEN" in cmd or tool_name.lower() == "forbidden_tool":
                return {
                    "end": "refused",
                    "node": "guard_no_forbidden",
                    "reason": "blocked by Behavior Tree node guard_no_forbidden: forbidden",
                }
            return None

        server = BTHookServer(guard, on_event=lambda k, p: events.append((k, p)))
        try:
            # Startup self-check succeeds
            health = server.self_check(timeout=1.5)
            self.assertTrue(health["ok"], health)
            self.assertEqual(health["mode"], "bt_0llm")

            # Wrong bearer token returns HTTP 403
            bad_req = urllib.request.Request(
                server.check_url,
                method="POST",
                data=b"{}",
                headers={"Authorization": "Bearer wrong-token", "Content-Type": "application/json"},
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.build_opener(urllib.request.ProxyHandler({})).open(bad_req, timeout=2.0)
            self.assertEqual(ctx.exception.code, 403)
            ctx.exception.close()

            for vendor in ("claude", "codex", "gemini", "agy", "cursor"):
                # 1. Allowed call: zero input rewriting / zero prompt injection
                allow_payload = (
                    {"command": "git status", "cwd": self.folder.name}
                    if vendor == "cursor"
                    else {"tool_name": "Bash", "tool_input": {"command": "git status"}, "cwd": self.folder.name}
                )
                res_allow = _run_hook_cli(vendor, allow_payload, url=server.check_url, token=server.token)
                self.assertEqual(res_allow.returncode, 0, f"{vendor} allow stderr={res_allow.stderr!r}")
                out_str = res_allow.stdout.decode("utf-8").strip()
                self.assertNotIn("updatedInput", out_str)
                self.assertNotIn("additionalContext", out_str)
                self.assertNotIn("systemMessage", out_str)
                self.assertNotIn("hookSpecificOutput", out_str)
                self.assertNotIn("overwrite", out_str)
                self.assertNotIn("injectSteps", out_str)
                if vendor in ("claude", "codex"):
                    self.assertEqual(out_str, "")
                elif vendor in ("gemini", "agy"):
                    self.assertEqual(json.loads(out_str), {"decision": "allow"})
                elif vendor == "cursor":
                    self.assertEqual(json.loads(out_str), {"permission": "allow"})

                # 2. Denied call: exact vendor deny contract
                deny_payload = (
                    {"command": "echo FORBIDDEN", "cwd": self.folder.name}
                    if vendor == "cursor"
                    else {"tool_name": "Bash", "tool_input": {"command": "echo FORBIDDEN"}, "cwd": self.folder.name}
                )
                res_deny = _run_hook_cli(vendor, deny_payload, url=server.check_url, token=server.token)
                out_deny = res_deny.stdout.decode("utf-8").strip()
                err_deny = res_deny.stderr.decode("utf-8").strip()
                if vendor in ("claude", "codex"):
                    self.assertEqual(res_deny.returncode, 2, f"{vendor} expected exit 2, got {res_deny.returncode}")
                    self.assertIn("guard_no_forbidden", err_deny)
                    self.assertEqual(out_deny, "")
                elif vendor in ("gemini", "agy"):
                    self.assertEqual(res_deny.returncode, 0)
                    parsed = json.loads(out_deny)
                    self.assertEqual(parsed.get("decision"), "deny")
                    self.assertIn("guard_no_forbidden", parsed.get("reason", ""))
                elif vendor == "cursor":
                    self.assertEqual(res_deny.returncode, 0)
                    parsed = json.loads(out_deny)
                    self.assertEqual(parsed.get("permission"), "deny")
                    self.assertIn("guard_no_forbidden", parsed.get("userMessage", ""))
                    self.assertIn("guard_no_forbidden", parsed.get("agentMessage", ""))

            # 3. Host-bridge MCP tool bypassed cleanly (zero guard_calls added)
            before_calls = len(guard_calls)
            for bridge_tool in ("mcp__harness-host__life__remember", "end_turn_silent"):
                self.assertTrue(is_harness_host_tool(bridge_tool))
                res_b = _run_hook_cli(
                    "agy",
                    {"tool_name": bridge_tool, "tool_input": {"key": "k", "text": "v"}},
                    url=server.check_url,
                    token=server.token,
                )
                self.assertEqual(res_b.returncode, 0)
                self.assertEqual(json.loads(res_b.stdout.decode("utf-8")), {"decision": "allow"})
            self.assertEqual(len(guard_calls), before_calls, "host-bridge tools must not invoke action_guard")

            allowed_evs = [e for e in events if e[0] == "bt_hook.allowed"]
            refused_evs = [e for e in events if e[0] == "bt_hook.refused"]
            self.assertEqual(len(allowed_evs), 5)
            self.assertEqual(len(refused_evs), 5)
        finally:
            server.close()

    def test_agy_toolcall_payload_extraction_and_host_bridge_exempt(self):
        # 1. Antigravity PreToolUse camelCase protojson with nested toolCall
        agy_payload = {
            "toolCall": {
                "id": "toolu_01",
                "name": "search_web",
                "args": {"query": "harness automaton"},
            },
            "stepIdx": 19,
            "hookEventName": "PreToolUse",
            "cwd": self.folder.name,
        }
        tool_name, tool_input, cwd = extract_hook_call(agy_payload, vendor="agy")
        self.assertEqual(tool_name, "search_web")
        self.assertEqual(tool_input, {"query": "harness automaton"})
        self.assertEqual(cwd, self.folder.name)

        # workspacePaths fallback when cwd is omitted
        tool2, args2, cwd2 = extract_hook_call(
            {
                "toolCall": {"id": "toolu_02", "name": "run_command", "args": {"CommandLine": "npm test"}},
                "workspacePaths": ["/ws/antigravity"],
                "hookEventName": "PreToolUse",
            },
            vendor="agy",
        )
        self.assertEqual(tool2, "run_command")
        self.assertEqual(args2, {"CommandLine": "npm test"})
        self.assertEqual(cwd2, "/ws/antigravity")

        # 2. Host-bridge exemption includes Antigravity MCP naming prefixes
        for bridge_name in (
            "mcp_harness-host_life__showcase",
            "default_api:mcp_harness-host_life__showcase",
            "default_api:harness-host:life__remember",
            "default_api:end_turn_silent",
        ):
            self.assertTrue(is_harness_host_tool(bridge_name), f"expected exempt: {bridge_name}")
        for non_bridge in ("search_web", "run_command", "default_api:run_command", "mcp_other-server_read"):
            self.assertFalse(is_harness_host_tool(non_bridge), f"must not be exempt: {non_bridge}")

        # 3. End-to-end CLI `--vendor agy` with nested toolCall: deny, allow, and host-bridge bypass
        guard_calls: list[tuple[str, dict]] = []

        def guard(name: str, args: dict):
            guard_calls.append((name, dict(args)))
            if name == "search_web":
                return {
                    "end": "refused",
                    "node": "guard_no_search_web",
                    "reason": "blocked by Behavior Tree node guard_no_search_web: offline mode",
                }
            return None

        server = BTHookServer(guard)
        try:
            res_deny = _run_hook_cli("agy", agy_payload, url=server.check_url, token=server.token)
            self.assertEqual(res_deny.returncode, 0, res_deny.stderr)
            deny_out = res_deny.stdout.decode("utf-8").strip()
            self.assertNotIn("overwrite", deny_out)
            self.assertNotIn("injectSteps", deny_out)
            deny_json = json.loads(deny_out)
            self.assertEqual(deny_json.get("decision"), "deny")
            self.assertIn("guard_no_search_web", deny_json.get("reason", ""))
            self.assertEqual(guard_calls[-1][0], "search_web")
            self.assertEqual(guard_calls[-1][1].get("query"), "harness automaton")

            allow_payload = {
                "toolCall": {
                    "id": "toolu_03",
                    "name": "run_command",
                    "args": {"CommandLine": "git status"},
                },
                "stepIdx": 20,
                "hookEventName": "PreToolUse",
                "cwd": self.folder.name,
            }
            res_allow = _run_hook_cli("agy", allow_payload, url=server.check_url, token=server.token)
            self.assertEqual(res_allow.returncode, 0, res_allow.stderr)
            allow_out = res_allow.stdout.decode("utf-8").strip()
            self.assertNotIn("overwrite", allow_out)
            self.assertNotIn("injectSteps", allow_out)
            self.assertEqual(json.loads(allow_out), {"decision": "allow"})
            self.assertEqual(guard_calls[-1][0], "run_command")
            self.assertEqual(guard_calls[-1][1].get("CommandLine"), "git status")

            before = len(guard_calls)
            for bridge_name in (
                "mcp_harness-host_life__showcase",
                "default_api:mcp_harness-host_life__showcase",
            ):
                bridge_payload = {
                    "toolCall": {"id": "toolu_04", "name": bridge_name, "args": {"op": "list"}},
                    "stepIdx": 21,
                    "hookEventName": "PreToolUse",
                    "cwd": self.folder.name,
                }
                res_b = _run_hook_cli("agy", bridge_payload, url=server.check_url, token=server.token)
                self.assertEqual(res_b.returncode, 0)
                self.assertEqual(json.loads(res_b.stdout.decode("utf-8")), {"decision": "allow"})
            self.assertEqual(len(guard_calls), before, "Antigravity host-bridge MCP tools must bypass action_guard")
        finally:
            server.close()

    def test_fail_open_on_unreachable_server_timeout_and_guard_exception(self):
        fallback_log = Path(self.folder.name) / "bt-hook-fallback.jsonl"

        # (a) Unreachable / dead server -> fail-open + fallback log written for every vendor
        dead_server = BTHookServer(lambda tool, args: None)
        dead_url = dead_server.check_url
        dead_token = dead_server.token
        dead_server.close()

        for vendor in ("claude", "codex", "gemini", "agy", "cursor"):
            res = _run_hook_cli(
                vendor,
                {"tool_name": "Bash", "tool_input": {"command": "echo ok"}},
                url=dead_url,
                token=dead_token,
                timeout="0.3",
                fallback_log=fallback_log,
            )
            self.assertEqual(res.returncode, 0, f"{vendor} must fail-open on unreachable server")
            out = res.stdout.decode("utf-8").strip()
            if vendor in ("gemini", "agy"):
                self.assertEqual(json.loads(out), {"decision": "allow"})
            elif vendor == "cursor":
                self.assertEqual(json.loads(out), {"permission": "allow"})
            else:
                self.assertEqual(out, "")

        self.assertTrue(fallback_log.is_file())
        lines = [json.loads(line) for line in fallback_log.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(lines), 5)
        self.assertTrue(all(rec.get("event") == "bt_hook.fail_open" and rec.get("stage") == "client" for rec in lines))

        # (b) Slow server exceeding inner timeout (0.2s) -> fail-open + fallback log
        class _SlowHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                time.sleep(0.8)
                body = json.dumps({"allow": False, "reason": "too late"}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:
                    pass

            def log_message(self, *args):
                pass

        slow_srv = HTTPServer(("127.0.0.1", 0), _SlowHandler)
        slow_thread = threading.Thread(target=slow_srv.serve_forever, daemon=True)
        slow_thread.start()
        try:
            slow_url = f"http://127.0.0.1:{slow_srv.server_address[1]}/check"
            t0 = time.monotonic()
            res_slow = _run_hook_cli(
                "agy",
                {"tool_name": "Bash", "tool_input": {"command": "echo slow"}},
                url=slow_url,
                token="any",
                timeout="0.2",
                fallback_log=fallback_log,
            )
            elapsed = time.monotonic() - t0
            self.assertEqual(res_slow.returncode, 0)
            self.assertEqual(json.loads(res_slow.stdout.decode("utf-8")), {"decision": "allow"})
            self.assertLess(elapsed, 3.0)
        finally:
            slow_srv.shutdown()
            slow_srv.server_close()

        lines_after_slow = [json.loads(line) for line in fallback_log.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertGreaterEqual(len(lines_after_slow), 6)

        # (c) Server action_guard raising RuntimeError -> server catches, emits bt_hook.fail_open, returns allow=True
        srv_events: list[tuple[str, dict]] = []

        def crashing_guard(tool_name: str, args: dict):
            raise RuntimeError("synthetic BT boom")

        crash_server = BTHookServer(crashing_guard, on_event=lambda k, p: srv_events.append((k, p)))
        try:
            res_crash = _run_hook_cli(
                "cursor",
                {"tool_name": "Bash", "tool_input": {"command": "echo crash"}},
                url=crash_server.check_url,
                token=crash_server.token,
            )
            self.assertEqual(res_crash.returncode, 0)
            self.assertEqual(json.loads(res_crash.stdout.decode("utf-8")), {"permission": "allow"})
            fail_open_evs = [e for e in srv_events if e[0] == "bt_hook.fail_open"]
            self.assertEqual(len(fail_open_evs), 1)
            self.assertEqual(fail_open_evs[0][1].get("stage"), "server")
            self.assertIn("synthetic BT boom", fail_open_evs[0][1].get("error", ""))
        finally:
            crash_server.close()


class Tier2BSessionIsolationAndGitCleanlinessTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.folder.name)

    def tearDown(self):
        self.folder.cleanup()

    def test_never_touches_user_home_vendor_configs_even_when_cwd_is_home(self):
        fake_home = self.root / "fake-home"
        home_files = {
            fake_home / ".agents" / "hooks.json": b'{"userAgy": {"PreToolUse": []}}\n',
            fake_home / ".claude" / "settings.json": b'{"userClaude": true, "keep": "exact"}\n',
            fake_home / ".codex" / "hooks.json": b'{"userCodex": true}\n',
            fake_home / ".gemini" / "settings.json": b'{"userGemini": true}\n',
            fake_home / ".cursor" / "hooks.json": b'{"version": 1, "userCursor": true}\n',
        }
        for path, raw in home_files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)

        project_dir = self.root / "project"
        project_dir.mkdir(parents=True, exist_ok=True)

        with mock.patch.dict(os.environ, {"HOME": str(fake_home), "USERPROFILE": str(fake_home)}):
            # (a) Normal project cwd: full start + close for every vendor leaves all 4 home files untouched
            for vendor in ("claude", "codex", "gemini", "agy", "cursor"):
                sdir = self.root / f"sess-{vendor}"
                sdir.mkdir(parents=True, exist_ok=True)
                cfg = BTHookSessionConfig(
                    vendor=vendor,
                    cwd=project_dir,
                    session_dir=sdir,
                    action_guard=lambda t, a: None,
                )
                status = cfg.start()
                self.assertEqual(status["status"], "active", f"{vendor}: {status}")
                for path, expected in home_files.items():
                    self.assertEqual(path.read_bytes(), expected, f"{vendor} touched {path} during session")
                cfg.close()
                for path, expected in home_files.items():
                    self.assertEqual(path.read_bytes(), expected, f"{vendor} touched {path} after teardown")

            # (b) cwd == fake_home: workspace vendors MUST refuse to modify ~/.codex, ~/.gemini, ~/.cursor
            for vendor in ("codex", "gemini", "agy", "cursor"):
                sdir = self.root / f"sess-home-{vendor}"
                sdir.mkdir(parents=True, exist_ok=True)
                cfg = BTHookSessionConfig(
                    vendor=vendor,
                    cwd=fake_home,
                    session_dir=sdir,
                    action_guard=lambda t, a: None,
                )
                status = cfg.start()
                self.assertEqual(status["status"], "skipped", f"{vendor} must skip when cwd==home: {status}")
                self.assertIn("user home", status.get("reason", ""))
                cfg.close()
                for path, expected in home_files.items():
                    self.assertEqual(path.read_bytes(), expected, f"{vendor} modified {path} when cwd==home")

    def test_git_repo_and_worktree_stay_clean_during_and_after_all_vendors(self):
        repo = self.root / "repo"
        repo.mkdir(parents=True, exist_ok=True)
        _git(repo, "init")
        (repo / "README.md").write_text("# test\n", encoding="utf-8")
        _git(repo, "add", "README.md")
        _git(repo, "commit", "-m", "init")

        worktree = self.root / "wt"
        _git(repo, "worktree", "add", "-b", "wt-branch", str(worktree))

        for label, target_cwd in (("repo", repo), ("worktree", worktree)):
            for vendor in ("claude", "codex", "gemini", "agy", "cursor"):
                sdir = self.root / f"sess-{label}-{vendor}"
                sdir.mkdir(parents=True, exist_ok=True)
                cfg = BTHookSessionConfig(
                    vendor=vendor,
                    cwd=target_cwd,
                    session_dir=sdir,
                    action_guard=lambda t, a: None,
                )
                status = cfg.start()
                self.assertEqual(status["status"], "active", f"{label}/{vendor}: {status}")
                self.assertEqual(
                    _git(target_cwd, "status", "--porcelain").strip(),
                    "",
                    f"git status dirty DURING {label}/{vendor}",
                )

                if vendor == "claude":
                    # Zero files created inside repo/worktree; settings live only in session_dir
                    self.assertFalse((target_cwd / ".claude").exists())
                    self.assertTrue(Path(cfg.claude_settings_path).is_file())
                    self.assertTrue(Path(cfg.claude_settings_path).resolve().is_relative_to(sdir.resolve()))
                elif vendor == "cursor":
                    cursor_cfg = json.loads((target_cwd / ".cursor" / "hooks.json").read_text(encoding="utf-8"))
                    self.assertEqual(cursor_cfg["version"], 1)
                    self.assertFalse(cursor_cfg["hooks"]["preToolUse"][0]["failClosed"])
                    self.assertFalse(cursor_cfg["hooks"]["beforeShellExecution"][0]["failClosed"])
                elif vendor == "gemini":
                    gem_cfg = json.loads((target_cwd / ".gemini" / "settings.json").read_text(encoding="utf-8"))
                    self.assertEqual(gem_cfg["hooks"]["BeforeTool"][0]["hooks"][0]["timeout"], 5000)
                elif vendor == "agy":
                    self.assertFalse((target_cwd / ".gemini" / "settings.json").exists())
                    agy_path = target_cwd / ".agents" / "hooks.json"
                    self.assertTrue(agy_path.is_file(), f"agy must write .agents/hooks.json in {label}")
                    agy_cfg = json.loads(agy_path.read_text(encoding="utf-8"))
                    expected_key = f"harness-bt-hook-{cfg.hook_id}"
                    self.assertIn(expected_key, agy_cfg)
                    self.assertNotIn("hooks", agy_cfg)
                    pre = agy_cfg[expected_key]["PreToolUse"]
                    self.assertEqual(len(pre), 1)
                    self.assertEqual(pre[0]["matcher"], "*")
                    self.assertEqual(pre[0]["hooks"][0]["type"], "command")
                    self.assertIn("--vendor agy", pre[0]["hooks"][0]["command"])
                    self.assertEqual(pre[0]["hooks"][0]["timeout"], 5)

                cfg.close()
                self.assertEqual(
                    _git(target_cwd, "status", "--porcelain").strip(),
                    "",
                    f"git status dirty AFTER {label}/{vendor}",
                )
                if vendor == "claude":
                    self.assertFalse((sdir / "bt-hook-claude-settings.json").exists())
                elif vendor == "codex":
                    self.assertFalse((target_cwd / ".codex" / "hooks.json").exists())
                elif vendor == "gemini":
                    self.assertFalse((target_cwd / ".gemini" / "settings.json").exists())
                elif vendor == "agy":
                    self.assertFalse((target_cwd / ".agents" / "hooks.json").exists())
                    self.assertFalse((target_cwd / ".agents").exists())
                elif vendor == "cursor":
                    self.assertFalse((target_cwd / ".cursor" / "hooks.json").exists())

    def test_preserves_and_restores_preexisting_user_workspace_hook_configs(self):
        project = self.root / "existing-proj"
        project.mkdir(parents=True, exist_ok=True)
        fixtures = {
            "codex": (
                project / ".codex" / "hooks.json",
                b'{\n  "hooks": {\n    "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo user"}]}]\n  },\n  "customKey": 123\n}\n',
                "PreToolUse",
            ),
            "gemini": (
                project / ".gemini" / "settings.json",
                b'{\n  "context": {"fileName": "AGENTS.md"},\n  "hooks": {\n    "BeforeTool": [{"matcher": "*", "hooks": [{"type": "command", "command": "echo user"}]}]\n  }\n}\n',
                "BeforeTool",
            ),
            "cursor": (
                project / ".cursor" / "hooks.json",
                b'{\n  "version": 1,\n  "hooks": {\n    "preToolUse": [{"command": "echo user"}]\n  }\n}\n',
                "preToolUse",
            ),
        }

        for vendor, (path, original_bytes, event_key) in fixtures.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(original_bytes)
            sdir = self.root / f"sess-preserve-{vendor}"
            sdir.mkdir(parents=True, exist_ok=True)
            cfg = BTHookSessionConfig(
                vendor=vendor,
                cwd=project,
                session_dir=sdir,
                action_guard=lambda t, a: None,
            )
            status = cfg.start()
            self.assertEqual(status["status"], "active", f"{vendor}: {status}")

            active_data = json.loads(path.read_text(encoding="utf-8"))
            entries = active_data["hooks"][event_key]
            self.assertEqual(len(entries), 2, f"{vendor} must preserve existing user hook + append ours")
            self.assertTrue(any(e.get(HARNESS_BT_HOOK_ID_KEY) == cfg.hook_id for e in entries))

            cfg.close()
            self.assertEqual(
                path.read_bytes(),
                original_bytes,
                f"{vendor} must restore pre-existing user config byte-for-byte on teardown",
            )

        # Antigravity (.agents/hooks.json) uses top-level named hook keys (no outer "hooks" wrapper)
        agy_path = project / ".agents" / "hooks.json"
        agy_original = (
            b'{\n'
            b'  "lint-checker": {\n'
            b'    "PostToolUse": [{"matcher": "run_command", "hooks": [{"type": "command", "command": "./lint.sh", "timeout": 10}]}]\n'
            b'  },\n'
            b'  "safety-gate": {\n'
            b'    "enabled": false,\n'
            b'    "PreToolUse": [{"matcher": "run_command", "hooks": [{"command": "./safety.sh"}]}]\n'
            b'  }\n'
            b'}\n'
        )
        agy_path.parent.mkdir(parents=True, exist_ok=True)
        agy_path.write_bytes(agy_original)
        sdir1 = self.root / "sess-preserve-agy-1"
        sdir2 = self.root / "sess-preserve-agy-2"
        sdir1.mkdir(parents=True, exist_ok=True)
        sdir2.mkdir(parents=True, exist_ok=True)
        cfg1 = BTHookSessionConfig(vendor="agy", cwd=project, session_dir=sdir1, action_guard=lambda t, a: None)
        cfg2 = BTHookSessionConfig(vendor="agy", cwd=project, session_dir=sdir2, action_guard=lambda t, a: None)
        st1 = cfg1.start()
        st2 = cfg2.start()
        self.assertEqual(st1["status"], "active", st1)
        self.assertEqual(st2["status"], "active", st2)

        key1 = f"harness-bt-hook-{cfg1.hook_id}"
        key2 = f"harness-bt-hook-{cfg2.hook_id}"
        active_agy = json.loads(agy_path.read_text(encoding="utf-8"))
        self.assertIn("lint-checker", active_agy)
        self.assertIn("safety-gate", active_agy)
        self.assertIn(key1, active_agy)
        self.assertIn(key2, active_agy)
        self.assertNotIn("hooks", active_agy)

        # Closing session 1 removes ONLY key1, leaving key2 and user hooks intact
        cfg1.close()
        mid_agy = json.loads(agy_path.read_text(encoding="utf-8"))
        self.assertNotIn(key1, mid_agy)
        self.assertIn(key2, mid_agy)
        self.assertIn("lint-checker", mid_agy)
        self.assertIn("safety-gate", mid_agy)

        # Closing session 2 restores pre-existing user hooks cleanly (byte-for-byte when equal)
        cfg2.close()
        final_agy = json.loads(agy_path.read_text(encoding="utf-8"))
        self.assertEqual(final_agy, json.loads(agy_original.decode("utf-8")))

        # Single-session preserve & byte-for-byte restore check
        agy_path.write_bytes(agy_original)
        sdir3 = self.root / "sess-preserve-agy-3"
        sdir3.mkdir(parents=True, exist_ok=True)
        cfg3 = BTHookSessionConfig(vendor="agy", cwd=project, session_dir=sdir3, action_guard=lambda t, a: None)
        self.assertEqual(cfg3.start()["status"], "active")
        cfg3.close()
        self.assertEqual(
            agy_path.read_bytes(),
            agy_original,
            "agy must restore pre-existing .agents/hooks.json byte-for-byte on teardown",
        )


class Tier2BAcpConversationRunIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.folder.name)

    def tearDown(self):
        self.folder.cleanup()

    def _make_run(self, agent: str, *, shared_room: bool = False, authority: str = "owner"):
        run_dir = self.root / f"run-{agent}-{int(time.time() * 1000)}"
        cwd = self.root / f"cwd-{agent}"
        cwd.mkdir(parents=True, exist_ok=True)
        cfg = TaskConfig(
            path=run_dir / "chat.toml",
            task="chat",
            seeds=[0],
            embodiment="none",
            system_prompt="",
            base_prompt="",
            main={"agent": agent, "model": agent},
            verifier={},
            runtime={},
            environment={},
            max_model_calls=10,
            max_wall_seconds=60,
        )
        run = AcpConversationRun(
            cfg,
            run_dir,
            ["fake-acp"],
            cwd=cwd,
            peer_pool=SharedPeerPool(),
        )
        run.shared_room = shared_room
        run.authority = authority
        return run

    def test_startup_self_check_active_failed_claude_meta_and_restricted_skip(self):
        self.assertEqual(detect_hook_vendor("claude-acp"), "claude")
        self.assertEqual(detect_hook_vendor("codex-acp"), "codex")
        self.assertEqual(detect_hook_vendor("antigravity"), "agy")
        self.assertEqual(detect_hook_vendor("gemini"), "gemini")
        self.assertEqual(detect_hook_vendor("cursor"), "cursor")

        # 1. Claude private run: self-check succeeds, emits bt_hook.status active, injects
        #    _meta.claudeCode.options.settings + env without settingSources:[], isolates peer
        run = self._make_run("claude-acp")
        events: list[dict] = []
        run.trace.subscribe(lambda ev: events.append(dict(ev)))
        run.action_guard = lambda tool, args: None
        try:
            status = run._start_bt_hook_session()
            self.assertEqual(status["status"], "active")
            self.assertTrue(status["self_check_ok"])
            self.assertEqual(status["mode"], "fail_open")
            self.assertEqual(status["config_scope"], "session_meta")

            status_evs = [e for e in events if e.get("event") == "bt_hook.status"]
            self.assertEqual(len(status_evs), 1)
            self.assertEqual(status_evs[0]["status"], "active")
            self.assertTrue(status_evs[0]["self_check_ok"])

            self.assertTrue(run._is_dedicated_peer())
            scope_key = run._compute_peer_scope_key()
            self.assertIsNotNone(scope_key)
            self.assertIn("bt_hook=", scope_key)

            meta = run._session_meta()
            opts = meta["claudeCode"]["options"]
            self.assertTrue(Path(opts["settings"]).is_file())
            self.assertNotIn("settingSources", opts)
            self.assertIn("HARNESS_BT_HOOK_URL", opts["env"])
            self.assertIn("HARNESS_BT_HOOK_TOKEN", opts["env"])

            _argv, launch_env = run._prepare_peer_launch()
            self.assertIsNotNone(launch_env)
            self.assertIn("HARNESS_BT_HOOK_URL", launch_env)
            self.assertIn("HARNESS_BT_HOOK_TOKEN", launch_env)
        finally:
            run._close_bt_hook_session()
            self.assertFalse((run.directory / "bt-hook-claude-settings.json").exists())

        # 2. Simulated startup self-check failure -> visibly emits bt_hook.status(status="failed")
        run_fail = self._make_run("codex-acp")
        fail_events: list[dict] = []
        run_fail.trace.subscribe(lambda ev: fail_events.append(dict(ev)))
        run_fail.action_guard = lambda tool, args: None
        with mock.patch.object(BTHookServer, "self_check", return_value={"ok": False, "error": "port blocked"}):
            st = run_fail._start_bt_hook_session()
        self.assertEqual(st["status"], "failed")
        self.assertFalse(st["self_check_ok"])
        self.assertIn("port blocked", st["reason"])
        self.assertIsNone(run_fail._bt_hook_session)
        fail_status_evs = [e for e in fail_events if e.get("event") == "bt_hook.status"]
        self.assertEqual(len(fail_status_evs), 1)
        self.assertEqual(fail_status_evs[0]["status"], "failed")

        # 3. Restricted shared-room session -> Tier 2B hooks skipped (built-in tools already disabled)
        run_shared = self._make_run("claude-acp", shared_room=True)
        run_shared.action_guard = lambda tool, args: None
        self.assertFalse(run_shared._should_enable_bt_hooks())
        self.assertIsNone(run_shared._start_bt_hook_session())


if __name__ == "__main__":
    unittest.main()
