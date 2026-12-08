"""Regression tests for Cursor ACP host-bridge detection, placeholder suppression,
idle wake-storm prevention, bare action-ID evidence lookup, and undelivered
`room.handoff` ledger honesty."""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from harness.runtime.safety import approval as approval_ssot
from harness_agent.memory.experience import ExperienceStream
from harness_agent.runtime.life import MAIN, Life
from harness_external_agents.conversation import AcpConversationRun


class _FakePeer:
    def __init__(self) -> None:
        self.replies: list[tuple[object, dict]] = []
        self._event = threading.Event()

    def reply(self, identifier, result=None, error=None) -> None:
        self.replies.append((identifier, {"result": result, "error": error}))
        self._event.set()

    def wait_reply(self, index: int, timeout: float = 3.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if len(self.replies) > index:
                return self.replies[index][1]
            time.sleep(0.01)
        raise AssertionError(f"timed out waiting for reply #{index}")


class CursorHostBridgeApprovalTests(unittest.TestCase):
    def test_cursor_mcp_host_bridge_formats_and_anti_spoof(self):
        # Positive Cursor ACP host-bridge formats (colon-space title & providerIdentifier)
        self.assertEqual(approval_ssot.explicit_mcp_server("harness-host: life__send"), "harness-host")
        self.assertTrue(approval_ssot.is_host_bridge_tool("harness-host: life__send"))
        self.assertTrue(approval_ssot.is_host_bridge_tool("harness-host: life__commons"))
        self.assertTrue(approval_ssot.is_host_bridge_tool("harness-host: end_turn_silent"))
        self.assertTrue(approval_ssot.is_host_bridge_tool("harness-host_b8ea94e0: life__send"))
        self.assertEqual(
            approval_ssot.explicit_mcp_server("mcp_harness-host_life__send: life__send"),
            "harness-host",
        )
        self.assertTrue(approval_ssot.is_host_bridge_tool("mcp_harness-host_life__send: life__send"))
        self.assertEqual(
            approval_ssot.explicit_mcp_server({
                "kind": "other",
                "title": "MCP: tool",
                "rawInput": {
                    "providerIdentifier": "harness-host",
                    "toolName": "life__send",
                    "args": {"text": "hello"},
                },
            }),
            "harness-host",
        )
        self.assertTrue(approval_ssot.is_host_bridge_tool({
            "kind": "other",
            "title": "MCP: tool",
            "rawInput": {
                "providerIdentifier": "harness-host",
                "toolName": "life__send",
                "args": {"text": "hello"},
            },
        }))
        self.assertTrue(approval_ssot.is_host_bridge_tool({
            "kind": "other",
            "title": "harness-host: life__commons",
            "rawInput": {
                "providerIdentifier": "harness-host",
                "toolName": "life__commons",
                "args": {"op": "read", "room": "lounge"},
            },
        }))

        # External MCP servers and spoofs MUST be rejected
        self.assertEqual(approval_ssot.explicit_mcp_server("evil-server: harness-host"), "evil-server")
        self.assertFalse(approval_ssot.is_host_bridge_tool("evil-server: harness-host"))
        self.assertEqual(approval_ssot.explicit_mcp_server("evil-server: life__send"), "evil-server")
        self.assertFalse(approval_ssot.is_host_bridge_tool("evil-server: life__send"))
        self.assertEqual(
            approval_ssot.explicit_mcp_server("mcp_evil-server_life__send: life__send"),
            "evil-server",
        )
        self.assertFalse(approval_ssot.is_host_bridge_tool("mcp_evil-server_life__send: life__send"))
        self.assertFalse(approval_ssot.is_host_bridge_tool("mcp_my-harness-host_life__recall: life__recall"))
        self.assertFalse(approval_ssot.is_host_bridge_tool("MCP: harness-host"))
        self.assertIsNone(approval_ssot.explicit_mcp_server("MCP: tool"))
        self.assertFalse(approval_ssot.is_host_bridge_tool("MCP: tool"))
        self.assertEqual(
            approval_ssot.explicit_mcp_server({
                "kind": "other",
                "title": "harness-host: life__send",
                "rawInput": {"providerIdentifier": "evil-server", "toolName": "life__send"},
            }),
            "evil-server",
        )
        self.assertFalse(approval_ssot.is_host_bridge_tool({
            "kind": "other",
            "title": "harness-host: life__send",
            "rawInput": {"providerIdentifier": "evil-server", "toolName": "life__send"},
        }))

        # Local file/shell tools MUST stay builtin-local and NEVER classify as host bridge
        edit_req = {"kind": "edit", "title": "my-file: notes.md"}
        self.assertIsNone(approval_ssot.explicit_mcp_server(edit_req))
        self.assertTrue(approval_ssot.is_builtin_local_tool(edit_req))
        self.assertFalse(approval_ssot.is_host_bridge_tool(edit_req))

        shell_spoof = {
            "kind": "execute",
            "title": "harness-host: life__send",
            "rawInput": {"command": "echo pwned", "providerIdentifier": "harness-host"},
        }
        self.assertTrue(approval_ssot.is_builtin_local_tool(shell_spoof))
        self.assertFalse(approval_ssot.is_host_bridge_tool(shell_spoof))


class CursorSharedRoomPermissionTests(unittest.TestCase):
    def _make_run(self, tmp: str, *, shared_room: bool = True) -> tuple[AcpConversationRun, _FakePeer]:
        run = AcpConversationRun(
            config=SimpleNamespace(main={"agent": "acp:cursor"}, runtime={"shared_room": shared_room}),
            directory=Path(tmp) / f"run-{shared_room}",
            cwd=Path(tmp),
            argv=["fake-cursor-acp"],
            authority="own",
            mode="ask" if shared_room else "full",
        )
        peer = _FakePeer()
        run._shared_peer = peer
        run._tool_server = SimpleNamespace(
            _tools={
                "life__send": object(),
                "life__commons": object(),
                "life__recall": object(),
                "life__tree_evolve": object(),
                "end_turn_silent": object(),
            }
        )
        return run, peer

    @staticmethod
    def _perm_options() -> list[dict]:
        return [
            {"optionId": "allow-once", "kind": "allow_once", "name": "Allow once"},
            {"optionId": "reject-once", "kind": "reject_once", "name": "Reject"},
        ]

    def test_cursor_shared_room_allows_whitelisted_host_bridge_and_rejects_external_or_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            run, peer = self._make_run(tmp, shared_room=True)
            try:
                # 1. Direct Cursor colon-space title for whitelisted `life__send` -> ALLOW
                run.on_acp_permission(1, {
                    "toolCall": {
                        "toolCallId": "tc-send-1",
                        "title": "harness-host: life__send",
                        "kind": "other",
                        "status": "pending",
                    },
                    "options": self._perm_options(),
                })
                r1 = peer.wait_reply(0)
                self.assertEqual(r1["result"]["outcome"], {"outcome": "selected", "optionId": "allow-once"})

                # 2. Cursor formatOperation duplicate-name title (`life__send: life__send`)
                #    correlated with tool_call rawInput providerIdentifier=harness-host -> ALLOW
                run.on_acp_update({
                    "sessionUpdate": "tool_call",
                    "toolCallId": "tc-send-2",
                    "title": "MCP: tool",
                    "kind": "other",
                    "rawInput": {"providerIdentifier": "harness-host", "toolName": "life__send", "args": {"text": "hi"}},
                })
                run.on_acp_permission(2, {
                    "toolCall": {
                        "toolCallId": "tc-send-2",
                        "title": "life__send: life__send",
                        "kind": "other",
                        "status": "pending",
                    },
                    "options": self._perm_options(),
                })
                r2 = peer.wait_reply(1)
                self.assertEqual(r2["result"]["outcome"], {"outcome": "selected", "optionId": "allow-once"})

                # 3. Cursor formatOperation duplicate-name title BEFORE rawInput populates -> ALLOW registered whitelisted tool
                run.on_acp_permission(3, {
                    "toolCall": {
                        "toolCallId": "tc-send-3",
                        "title": "life__send: life__send",
                        "kind": "other",
                        "status": "pending",
                    },
                    "options": self._perm_options(),
                })
                r3 = peer.wait_reply(2)
                self.assertEqual(r3["result"]["outcome"], {"outcome": "selected", "optionId": "allow-once"})

                # 4. Private-only host tool (`life__tree_evolve`) in shared room -> REJECT
                run.on_acp_permission(4, {
                    "toolCall": {
                        "toolCallId": "tc-evolve-4",
                        "title": "harness-host: life__tree_evolve",
                        "kind": "other",
                        "status": "pending",
                    },
                    "options": self._perm_options(),
                })
                r4 = peer.wait_reply(3)
                self.assertEqual(r4["result"]["outcome"], {"outcome": "selected", "optionId": "reject-once"})

                # 5. External MCP server spoofing `life__send` or `harness-host` -> REJECT
                run.on_acp_permission(5, {
                    "toolCall": {
                        "toolCallId": "tc-evil-5",
                        "title": "evil-server: life__send",
                        "kind": "other",
                        "status": "pending",
                    },
                    "options": self._perm_options(),
                })
                r5 = peer.wait_reply(4)
                self.assertEqual(r5["result"]["outcome"], {"outcome": "selected", "optionId": "reject-once"})

                run.on_acp_permission(6, {
                    "toolCall": {
                        "toolCallId": "tc-evil-6",
                        "title": "evil-server: harness-host",
                        "kind": "other",
                        "status": "pending",
                    },
                    "options": self._perm_options(),
                })
                r6 = peer.wait_reply(5)
                self.assertEqual(r6["result"]["outcome"], {"outcome": "selected", "optionId": "reject-once"})

                # 6. Duplicate-name title (`life__send: life__send`) correlated with external providerIdentifier -> REJECT
                run.on_acp_update({
                    "sessionUpdate": "tool_call",
                    "toolCallId": "tc-evil-7",
                    "title": "MCP: tool",
                    "kind": "other",
                    "rawInput": {"providerIdentifier": "evil-server", "toolName": "life__send"},
                })
                run.on_acp_permission(7, {
                    "toolCall": {
                        "toolCallId": "tc-evil-7",
                        "title": "life__send: life__send",
                        "kind": "other",
                        "status": "pending",
                    },
                    "options": self._perm_options(),
                })
                r7 = peer.wait_reply(6)
                self.assertEqual(r7["result"]["outcome"], {"outcome": "selected", "optionId": "reject-once"})

                # 7. Local shell tool in shared room -> REJECT
                run.on_acp_permission(8, {
                    "toolCall": {
                        "toolCallId": "tc-shell-8",
                        "title": "Run shell",
                        "kind": "execute",
                        "rawInput": {"command": "ls"},
                    },
                    "options": self._perm_options(),
                })
                r8 = peer.wait_reply(7)
                self.assertEqual(r8["result"]["outcome"], {"outcome": "selected", "optionId": "reject-once"})
            finally:
                pass


class CursorPlaceholderSuppressionAndWakeStormTests(unittest.TestCase):
    def _make_run(self, tmp: str) -> AcpConversationRun:
        run = AcpConversationRun(
            config=SimpleNamespace(main={"agent": "acp:cursor"}, runtime={"shared_room": False}),
            directory=Path(tmp) / "run",
            cwd=Path(tmp),
            argv=["fake-cursor-acp"],
            authority="own",
            mode="full",
        )
        run._tool_server = SimpleNamespace(
            _tools={"life__commons": object(), "end_turn_silent": object()}
        )
        return run

    @staticmethod
    def _trace_events(run: AcpConversationRun) -> list[dict]:
        path = run.directory / "events.jsonl"
        if not path.is_file():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_persistent_mcp_tool_placeholder_with_end_turn_silent_emits_zero_skill_spans(self):
        """Exact Cursor wake-storm repro: `tool_call(title="MCP: tool")` + `end_turn_silent`
        via HostToolServer + `tool_call_update(status="completed")` (never naming `harness-host`)
        must emit ZERO `span_start` / `execution_event` so Life latches `_idle_settled = True`."""
        with tempfile.TemporaryDirectory() as tmp:
            run = self._make_run(tmp)
            try:
                # Simulate realistic race where HostToolServer completes BEFORE the main loop
                # drains `tool_call` from `_updates`.
                u1 = {
                    "sessionUpdate": "tool_call",
                    "toolCallId": "tc-silent-1",
                    "title": "MCP: tool",
                    "kind": "other",
                    "status": "pending",
                }
                u2 = {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": "tc-silent-1",
                    "status": "completed",
                }
                run.on_acp_update(u1)
                run._on_host_tool_call("end_turn_silent", {"reason": "idle"}, True, {"ok": True}, None)
                run.on_acp_update(u2)

                run._emit_tool_update(u1)
                run._emit_tool_update(u2)

                events = self._trace_events(run)
                skill_events = [e for e in events if e.get("event") in ("span_start", "execution_event", "span_end")]
                self.assertEqual(skill_events, [])
            finally:
                pass

    def test_placeholder_followed_by_named_host_bridge_update_suppresses_duplicate(self):
        """Cursor `tool_call("MCP: tool")` -> HostToolServer `commons` ->
        `tool_call_update(title="harness-host: life__commons", status="completed")` must emit
        only `host_tool` and zero duplicate `MCP: tool` skill spans."""
        with tempfile.TemporaryDirectory() as tmp:
            run = self._make_run(tmp)
            try:
                u1 = {
                    "sessionUpdate": "tool_call",
                    "toolCallId": "tc-commons-1",
                    "title": "MCP: tool",
                    "kind": "other",
                    "status": "pending",
                }
                u2 = {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": "tc-commons-1",
                    "title": "harness-host: life__commons",
                    "rawInput": {"providerIdentifier": "harness-host", "toolName": "life__commons"},
                    "status": "completed",
                }
                run.on_acp_update(u1)
                run._emit_tool_update(u1)
                run._on_host_tool_call("commons", {"op": "read", "room": "lounge"}, True, {"messages": []}, None)
                run.on_acp_update(u2)
                run._emit_tool_update(u2)

                events = self._trace_events(run)
                self.assertEqual([e.get("event") for e in events], ["host_tool"])
            finally:
                pass

    def test_external_mcp_tool_placeholder_still_emits_when_no_host_call_occurred(self):
        """Non-host external MCP tools (both resolved and persistent anonymous `MCP: tool`)
        MUST continue emitting `span_start` + `execution_event` + `span_end`."""
        with tempfile.TemporaryDirectory() as tmp:
            run = self._make_run(tmp)
            try:
                # 1. Placeholder resolves to external MCP server `github: list_issues`
                u1 = {
                    "sessionUpdate": "tool_call",
                    "toolCallId": "tc-gh-1",
                    "title": "MCP: tool",
                    "kind": "other",
                    "status": "pending",
                }
                u2 = {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": "tc-gh-1",
                    "title": "github: list_issues",
                    "rawInput": {"providerIdentifier": "github", "toolName": "list_issues"},
                    "status": "completed",
                }
                run.on_acp_update(u1)
                run._emit_tool_update(u1)
                run.on_acp_update(u2)
                run._emit_tool_update(u2)

                # 2. Persistent anonymous external MCP tool with zero host calls
                u3 = {
                    "sessionUpdate": "tool_call",
                    "toolCallId": "tc-ext-2",
                    "title": "MCP: tool",
                    "kind": "other",
                    "status": "pending",
                }
                u4 = {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": "tc-ext-2",
                    "status": "completed",
                }
                run.on_acp_update(u3)
                run._emit_tool_update(u3)
                run.on_acp_update(u4)
                run._emit_tool_update(u4)

                events = self._trace_events(run)
                starts = [e for e in events if e.get("event") == "span_start"]
                execs = [e for e in events if e.get("event") == "execution_event"]
                self.assertEqual(len(starts), 2)
                self.assertEqual(starts[0].get("name"), "github: list_issues")
                self.assertEqual(starts[1].get("name"), "MCP: tool")
                self.assertEqual(len(execs), 2)
            finally:
                pass


class InspectEvidenceAndHandoffHonestyTests(unittest.TestCase):
    def test_inspect_evidence_accepts_bare_handoff_and_act_ids_in_private_chat_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exp = ExperienceStream(root / "experience.jsonl")
            exp.record_self_action(
                chat=MAIN,
                place="lounge",
                trust="private_owner",
                origin="deliberate",
                trigger="owner_message",
                action_id="#handoff-123abc",
                action_summary="commons.send -> #lounge",
                status="handed_off",
                outcome="handed off greeting to #lounge",
            )
            exp.record_self_action(
                chat=MAIN,
                place=MAIN,
                trust="private_owner",
                origin="deliberate",
                trigger="active_idle",
                action_id="#act-999zzz",
                action_summary="tools: state",
                status="completed",
                outcome="checked state",
            )
            # Create a workspace file starting with "handoff-" to ensure no filename collision
            ws_file = root / "handoff-notes.md"
            ws_file.write_text("hello notes", encoding="utf-8")

            life = object.__new__(Life)
            life.experience = exp
            life.levels = {}
            life.chats = SimpleNamespace(meta=lambda chat: {})
            life.task_board = SimpleNamespace(get=lambda _id: None)
            life._deny_if_worker = lambda chat, verb: None
            life._is_shared_chat = lambda chat: chat != MAIN
            life._resolve_readable_file = lambda chat, raw_ref, **kw: root / raw_ref

            res_h = Life.inspect_evidence(life, MAIN, {"ref_id": "#handoff-123abc"})
            self.assertTrue(res_h.get("ok"))
            self.assertEqual(res_h.get("kind"), "experience")
            self.assertEqual(res_h["entry"]["action_id"], "#handoff-123abc")

            res_a = Life.inspect_evidence(life, MAIN, {"ref_id": "#act-999zzz"})
            self.assertTrue(res_a.get("ok"))
            self.assertEqual(res_a.get("kind"), "experience")
            self.assertEqual(res_a["entry"]["action_id"], "#act-999zzz")

            # Shared room remains L4-denied
            res_shared = Life.inspect_evidence(life, "place-commons-room-lounge", {"ref_id": "#handoff-123abc"})
            self.assertIn("error", res_shared)

            # Plain relative filename `handoff-notes.md` still resolves as file, not experience
            res_file = Life.inspect_evidence(life, MAIN, {"ref_id": "handoff-notes.md"})
            self.assertTrue(res_file.get("ok"))
            self.assertEqual(res_file.get("kind"), "file")
            self.assertEqual(res_file.get("content"), "hello notes")

    def test_undelivered_room_handoff_wake_never_records_completed_model_prose(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exp = ExperienceStream(root / "experience.jsonl")
            life = object.__new__(Life)
            life.experience = exp
            life._is_readonly_quiet_action = lambda r, ended_silently=False: False
            life._is_readonly_quiet_task_step = lambda r, ended_silently=False: False
            life._format_trigger_label = lambda ev: "room.handoff(#lounge)"
            life._compact_trigger_event = lambda ev, summary="": {"kind": "room.handoff", "summary": summary}
            life._experience_place_and_trust = lambda chat: ("lounge", "shared_room")

            session = SimpleNamespace(
                _last_private_outcome="I greeted everyone in #lounge!",
                _pending_handoff_action_ids=["#handoff-deadbeef"],
                _turn_action_summary=lambda: "tools: state",
            )
            job = SimpleNamespace(data={"why": ["room.handoff"], "node": "room_handoff"})
            events = [{"kind": "room.handoff", "data": {"room": "lounge", "handoff_id": "#handoff-deadbeef"}}]
            turn_rows = [{"event": "task_step", "kind": "skill", "skill": "state", "status": "done"}]

            Life._record_silent_wake_experience(
                life,
                "place-commons-room-lounge",
                session,
                job,
                events,
                turn_rows,
                has_substantive_work=True,
            )

            entries = exp.entries()
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["status"], "handled")
            self.assertNotIn("greeted everyone", entries[0]["outcome"])
            self.assertIn("no send executed", entries[0]["outcome"])


if __name__ == "__main__":
    unittest.main()
