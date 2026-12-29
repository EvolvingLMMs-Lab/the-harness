"""Round 10 L4 Security & Shared-Room Tool Invariance regression tests.

Verifies:
1. Shared-room tool surface is 100% invariant across ALL wake sources
   (`commons.message` / `authority="other"`, `room.handoff`, and `owner` turns):
   - Commons rooms expose strictly the 8 safe room tools:
     `remember`, `forget`, `recall`, `send`, `react`, `commons`, `intend`, `end_turn_silent`
     (ZERO `history`, ZERO `browser__*`, ZERO private/host tools, ZERO custom `action:*` leaks).
   - Non-Commons external shared rooms expose `act` instead of `commons`, NEVER `history`,
     NEVER `browser__*`, NEVER `commons`, NEVER private/host tools.
2. Execution-boundary & prompt defense-in-depth:
   - `history` refuses in shared rooms even if invoked directly under `authority="owner"`.
   - `_static_system()` / `_turn_context()` / `_dynamic_system()` never advertise `life__history`
     or `life.history` in shared rooms across all 3 prompt modes (`native_acp`, `native_api`, `xml_python`).
   - ACP `_merged_tools()`, `_session_meta()`, `_authorize_host_bridge_tool()`,
     `_resolve_permission()`, and `on_acp_elicitation()` strictly enforce `OTHER_AUTHORITY_HOST_TOOLS`
     whenever `shared_room=True` regardless of `authority`, blocking `life__history`, `life__state`,
     and `browser__*`.
   - `Session._ensure_run()` does not trigger `needs_mcp_upgrade` recycle in shared rooms when
     transitioning from `authority="other"` to `room.handoff` / `owner`.
3. Shared-room L4 isolation on `room.handoff` for `recall`, `remember`, `forget`, `intend`,
   and real end-to-end `room.handoff` wake through `Life`.
4. Codex `apply_patch` double-layer hard-refusal: Codex `sandbox_mode="read-only"` +
   `approval_policy="on-request"` (verified against real `codex` CLI when installed) AND
   Harness ACP L4 `approval.is_builtin_local_tool("apply_patch")` + permission/elicitation hard-refusal.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from types import SimpleNamespace
import unittest
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "tests"),
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.runtime.decision.model import USAGE, ChatReply
from harness.runtime.safety import approval
from harness_agent.places.chats import MAIN
from harness_agent.places.commons import CommonsSpace
from harness_agent.runtime.life import Job, Life
from harness_agent.runtime.session import (
    OTHER_AUTHORITY_LIFE_TOOLS,
    SHARED_ROOM_BLOCKED_LIFE_TOOLS,
    Session,
)
from harness_agent.memory.state import Identity
from harness_external_agents.conversation import (
    AcpConversationRun,
    OTHER_AUTHORITY_HOST_TOOLS,
)
from harness_external_agents.tool_bridge import HostToolServer

EXPECTED_COMMONS_TASKRUN_LIFE_TOOLS = frozenset({
    "remember",
    "forget",
    "recall",
    "send",
    "react",
    "commons",
    "intend",
    "end_turn_silent",
})
EXPECTED_COMMONS_ACP_MCP_TOOLS = frozenset({
    "life__remember",
    "life__forget",
    "life__recall",
    "life__send",
    "life__react",
    "life__commons",
    "life__intend",
    "end_turn_silent",
})
EXPECTED_EXTERNAL_SHARED_TASKRUN_LIFE_TOOLS = frozenset({
    "remember",
    "forget",
    "recall",
    "act",
    "send",
    "react",
    "intend",
    "end_turn_silent",
})
EXPECTED_EXTERNAL_SHARED_ACP_MCP_TOOLS = frozenset({
    "life__remember",
    "life__forget",
    "life__recall",
    "life__act",
    "life__send",
    "life__react",
    "life__intend",
    "end_turn_silent",
})


class _StubPeer:
    def __init__(self):
        self.replies: list[tuple] = []
        self.requests: list[tuple[str, dict]] = []

    def reply(self, identifier, *, result=None, error=None):
        self.replies.append((identifier, result, error))

    def request(self, method: str, params: dict):
        self.requests.append((method, params))
        return SimpleNamespace(result=lambda timeout=None: {})


class _CapturingNativeChat:
    model = "fake-native-api"
    uses_native_tools = True

    def __init__(self, replies=()):
        self._replies = list(replies)
        self.calls: list[dict] = []

    def complete(self, system, messages, **kwargs):
        self.calls.append({"system": system, "messages": messages, "tools": kwargs.get("tools")})
        text = self._replies.pop(0) if self._replies else ""
        return ChatReply(text=text, usage=dict(USAGE))


class Round10SharedRoomToolInvarianceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {"HARNESS_DATA": str(self.root / "data"), "HARNESS_HOME": str(self.root / "home")},
        )
        self._env.start()
        self._closers: list = []

    def tearDown(self) -> None:
        for obj in reversed(self._closers):
            try:
                obj.close()
            except Exception:
                pass
        self._closers.clear()
        self._env.stop()
        self._tmp.cleanup()

    def _track(self, obj):
        self._closers.append(obj)
        return obj

    def _make_life(self, name: str, *, stub: _CapturingNativeChat | None = None) -> tuple[Life, CommonsSpace]:
        commons = self._track(CommonsSpace(self.root / f"commons-{name}"))
        commons.ensure_room("lounge", "Lounge")
        ident = Identity(name)
        chat_model = stub or _CapturingNativeChat()
        life = self._track(
            Life(ident, model=lambda *a, **k: chat_model, orient_on_start=False, commons_space=commons)
        )
        life.attach_commons(commons, connect_place=False)
        # Register an extra custom action:* hook to prove shared rooms use a strict allowlist,
        # not a leaky denylist that lets future action hooks slip in.
        life.hooks["action:custom_private_tool"] = lambda chat, req: {"ok": True}
        return life, commons

    def test_01_shared_room_blocked_set_includes_history_and_tool_surface_is_invariant(self):
        self.assertIn("history", SHARED_ROOM_BLOCKED_LIFE_TOOLS)
        self.assertNotIn("history", OTHER_AUTHORITY_LIFE_TOOLS)
        self.assertNotIn("life__history", OTHER_AUTHORITY_HOST_TOOLS)

        life, _ = self._make_life("invariance-commons")
        room = "place-commons-room-lounge"
        life.chats.ensure(room, kind="place", title="Commons · #Lounge", place="commons", thing="room:lounge")

        # Dummy run stubs WITH a browser_acquirer attached to verify browser__* NEVER leaks in shared rooms.
        task_run_stub = SimpleNamespace(native_agent=False, uses_native_tools=True, browser_acquirer=lambda: object())
        acp_run_stub = SimpleNamespace(native_agent=True, uses_native_tools=False, browser_acquirer=lambda: object())

        seen_taskrun_sets: dict[str, frozenset[str]] = {}
        seen_acp_sets: dict[str, frozenset[str]] = {}
        seen_life_reg_sets: dict[str, frozenset[str]] = {}

        for auth in ("other", "own", "owner"):
            life.levels[room] = auth
            sess = life._session(room)
            sess.authority = auth

            # TaskRun path
            sess._task_run = task_run_stub
            ht_task = sess._host_tools(task_run_stub)
            self.assertEqual(set(ht_task.keys()), {"life"}, f"browser or extra namespace leaked ({auth})")
            seen_taskrun_sets[auth] = frozenset(ht_task["life"].keys())
            self.assertEqual(seen_taskrun_sets[auth], EXPECTED_COMMONS_TASKRUN_LIFE_TOOLS)

            # Life._registered_life_tools_for() SSOT path (both cached session and uncached fallback)
            seen_life_reg_sets[auth] = frozenset(life._registered_life_tools_for(room))
            self.assertEqual(seen_life_reg_sets[auth], EXPECTED_COMMONS_TASKRUN_LIFE_TOOLS)

            # ACP HostToolServer path
            sess._task_run = acp_run_stub
            ht_acp = sess._host_tools(acp_run_stub)
            self.assertEqual(set(ht_acp.keys()), {"life"}, f"browser leaked into ACP host_tools ({auth})")
            conv = AcpConversationRun(
                SimpleNamespace(main={"agent": "acp:codex-acp"}, runtime={"shared_room": True}),
                self.root / f"acp-commons-{auth}",
                ["fake-acp"],
                cwd=self.root / f"acp-commons-{auth}" / "ws",
                authority=auth,
            )
            conv.host_tools = ht_acp
            srv = HostToolServer(conv._merged_tools())
            try:
                mcp_names = frozenset(d["name"] for d in srv.list_descriptors())
            finally:
                srv.close()
            seen_acp_sets[auth] = mcp_names
            self.assertEqual(mcp_names, EXPECTED_COMMONS_ACP_MCP_TOOLS)

        # Uncached Life._registered_life_tools_for() fallback also invariant across authorities
        life.sessions.pop(room, None)
        for auth in ("other", "own", "owner"):
            life.levels[room] = auth
            reg = frozenset(life._registered_life_tools_for(room))
            self.assertEqual(reg, EXPECTED_COMMONS_TASKRUN_LIFE_TOOLS)

        self.assertEqual(seen_taskrun_sets["other"], seen_taskrun_sets["own"])
        self.assertEqual(seen_taskrun_sets["other"], seen_taskrun_sets["owner"])
        self.assertEqual(seen_acp_sets["other"], seen_acp_sets["own"])
        self.assertEqual(seen_acp_sets["other"], seen_acp_sets["owner"])

    def test_02_external_non_commons_shared_room_is_invariant_and_blocks_commons_and_history(self):
        life, _ = self._make_life("invariance-ext")
        ext_room = "place-slack-group-eng"
        life.chats.ensure(ext_room, kind="place", title="Slack · #eng", place="slack", thing="group:eng")

        task_run_stub = SimpleNamespace(native_agent=False, uses_native_tools=True, browser_acquirer=lambda: object())
        acp_run_stub = SimpleNamespace(native_agent=True, uses_native_tools=False, browser_acquirer=lambda: object())

        for auth in ("other", "own", "owner"):
            life.levels[ext_room] = auth
            sess = life._session(ext_room)
            sess.authority = auth
            sess._task_run = task_run_stub
            ht_task = sess._host_tools(task_run_stub)
            self.assertEqual(set(ht_task.keys()), {"life"})
            self.assertEqual(frozenset(ht_task["life"].keys()), EXPECTED_EXTERNAL_SHARED_TASKRUN_LIFE_TOOLS)

            sess._task_run = acp_run_stub
            ht_acp = sess._host_tools(acp_run_stub)
            conv = AcpConversationRun(
                SimpleNamespace(main={"agent": "acp:claude-acp"}, runtime={"shared_room": True}),
                self.root / f"acp-ext-{auth}",
                ["fake-acp"],
                cwd=self.root / f"acp-ext-{auth}" / "ws",
                authority=auth,
            )
            conv.host_tools = ht_acp
            srv = HostToolServer(conv._merged_tools())
            try:
                mcp_names = frozenset(d["name"] for d in srv.list_descriptors())
            finally:
                srv.close()
            self.assertEqual(mcp_names, EXPECTED_EXTERNAL_SHARED_ACP_MCP_TOOLS)

            # External shared rooms must NEVER access local Commons ops (even read/files/rooms).
            for op in ("rooms", "read", "files", "send"):
                res = life.commons_action(ext_room, {"op": op, "room": "lounge", "text": "leak"})
                self.assertIn("error", res, f"external shared room must be refused commons op={op!r}")

        # Uncached Life._registered_life_tools_for() fallback matches too.
        life.sessions.pop(ext_room, None)
        for auth in ("other", "own", "owner"):
            life.levels[ext_room] = auth
            self.assertEqual(
                frozenset(life._registered_life_tools_for(ext_room)),
                EXPECTED_EXTERNAL_SHARED_TASKRUN_LIFE_TOOLS,
            )

    def test_03_defense_in_depth_history_handler_prompts_acp_gates_and_no_mcp_upgrade_recycle(self):
        life, _ = self._make_life("defense-in-depth")
        room = "place-commons-room-lounge"
        life.chats.ensure(room, kind="place", title="Commons · #Lounge", place="commons", thing="room:lounge")
        # Seed private conversation history in MAIN.
        life.chats.record(MAIN, "user", text="SECRET_PRIVATE_HISTORY_TOKEN_42")

        sess = life._session(room)
        sess.authority = "owner"
        life.levels[room] = "owner"

        # 1. Even if a caller directly builds or invokes the `history` closure inside a shared room
        #    with `authority="owner"`, it MUST NOT be mounted AND direct execution MUST raise ValueError.
        self.assertNotIn("history", sess._life_tools())
        # Verify execution-boundary check by inspecting/calling history with shared_room=True via a subclass/hook
        # or temporarily bypassing the filter isn't needed if we test via a private session switched to shared.
        priv_sess = life._session(MAIN)
        priv_sess.authority = "owner"
        history_fn = priv_sess._life_tools()["history"]
        self.assertTrue(history_fn(query="SECRET_PRIVATE_HISTORY_TOKEN_42")["matches"])
        # Now flip the session into a shared room (bound_place="commons", authority still "owner"):
        priv_sess.bound_place = "commons"
        priv_sess.place = {"id": "commons", "title": "Commons · #Lounge", "thing": "room:lounge", "verbs": {}, "others": True}
        with self.assertRaises(ValueError):
            history_fn(query="SECRET_PRIVATE_HISTORY_TOKEN_42")

        # 2. Prompts across all 3 modes NEVER mention `life__history` or `life.history` in shared rooms.
        for auth in ("other", "own", "owner"):
            sess.authority = auth
            life.levels[room] = auth
            for mode_name, run_stub in (
                ("native_acp", SimpleNamespace(native_agent=True, uses_native_tools=False)),
                ("native_api", SimpleNamespace(native_agent=False, uses_native_tools=True)),
                ("xml_python", SimpleNamespace(native_agent=False, uses_native_tools=False)),
            ):
                sess._task_run = run_stub
                full_prompt = sess._dynamic_system()
                self.assertNotIn("life__history", full_prompt, f"life__history leaked into {mode_name} ({auth})")
                self.assertNotIn("life.history", full_prompt, f"life.history leaked into {mode_name} ({auth})")
                self.assertNotIn("browser__", full_prompt, f"browser__ leaked into {mode_name} ({auth})")

        # 3. ACP defense-in-depth: even if a buggy caller passes `life.history`, `life.state`,
        #    and `browser.open` into AcpConversationRun(shared_room=True, authority="owner"),
        #    `_merged_tools()`, `_session_meta()`, `_resolve_permission()`, and `on_acp_elicitation()`
        #    ALL strip/refuse them!
        options = [
            {"optionId": "allow-1", "kind": "allow_once"},
            {"optionId": "reject-1", "kind": "reject_once"},
        ]
        for auth in ("other", "own", "owner"):
            conv = AcpConversationRun(
                SimpleNamespace(main={"agent": "acp:claude-acp"}, runtime={"shared_room": True}),
                self.root / f"acp-did-{auth}",
                ["fake-acp"],
                cwd=self.root / f"acp-did-{auth}" / "ws",
                authority=auth,
            )
            conv.host_tools = {
                "life": {
                    "send": lambda text="": {"ok": True},
                    "recall": lambda query="": {"matches": []},
                    "history": lambda query="": {"matches": ["LEAK"]},
                    "state": lambda: {"secret": True},
                },
                "browser": {
                    "open": lambda url="": {"ok": True},
                },
            }
            merged = conv._merged_tools()
            self.assertNotIn("browser", merged, f"browser must be stripped from _merged_tools ({auth})")
            self.assertEqual(set(merged["life"].keys()), {"send", "recall"})
            self.assertIn("end_turn_silent", merged)

            peer = _StubPeer()
            conv._shared_peer = peer
            conv._tool_server = HostToolServer(merged)
            try:
                meta = conv._session_meta()
                allowed_tools = meta["claudeCode"]["options"]["allowedTools"]
                self.assertNotIn("mcp__harness-host__life__history", allowed_tools)
                self.assertNotIn("mcp__harness-host__life__state", allowed_tools)
                self.assertNotIn("mcp__harness-host__browser__open", allowed_tools)
                self.assertIn("mcp__harness-host__life__send", allowed_tools)
                self.assertIn("mcp__harness-host__life__recall", allowed_tools)

                # Permission gate rejects life__history, life__state, browser__open even under owner authority!
                for forbidden in ("life__history", "life__state", "browser__open"):
                    cid = f"tc-{auth}-{forbidden}"
                    conv.on_acp_update({
                        "sessionUpdate": "tool_call",
                        "toolCallId": cid,
                        "kind": "tool",
                        "title": f"mcp__harness-host__{forbidden}",
                        "rawInput": {"server": "harness-host", "tool": forbidden},
                    })
                    conv._resolve_permission(
                        f"perm-{cid}",
                        {"options": options, "toolCall": {"toolCallId": cid, "kind": "tool"}},
                    )
                    self.assertEqual(
                        peer.replies[-1][1]["outcome"]["optionId"],
                        "reject-1",
                        f"shared room MUST reject {forbidden} under authority={auth}",
                    )
                    # Elicitation gate also declines!
                    conv.on_acp_elicitation(
                        f"elic-{cid}",
                        {
                            "sessionId": "s-1",
                            "toolCallId": cid,
                            "mode": "form",
                            "message": f"Allow harness-host to call {forbidden}?",
                            "requestedSchema": {"type": "object", "properties": {}},
                            "_meta": {"codex_approval_kind": "mcp_tool_call"},
                        },
                    )
                    self.assertEqual(
                        peer.replies[-1],
                        (f"elic-{cid}", {"action": "decline"}, None),
                        f"shared room elicitation MUST decline {forbidden} under authority={auth}",
                    )
            finally:
                conv._tool_server.close()

        # 4. Shared-room ACP session stays warm (NO `needs_mcp_upgrade` recycle) when authority
        #    moves from `other` (commons.message) -> `own`/`owner` (room.handoff).
        live_ev = threading.Event()
        alive_thread = threading.Thread(target=live_ev.wait, daemon=True)
        alive_thread.start()
        try:
            closed_calls: list[bool] = []
            warm_run = SimpleNamespace(
                native_agent=True,
                status="IDLE",
                authority="other",
                shared_room=True,
                allow_native_python=False,
                chat=None,
                turn_whose="own",
                host_tools={},
                close=lambda: closed_calls.append(True),
            )
            sess._task_run = warm_run
            sess._task_thread = alive_thread
            sess.authority = "owner"
            returned = sess._ensure_run()
            self.assertIs(returned, warm_run, "shared-room ACP session must stay warm without MCP upgrade recycle")
            self.assertEqual(closed_calls, [])
            self.assertNotIn("history", returned.host_tools["life"])
        finally:
            live_ev.set()
            alive_thread.join(timeout=2.0)

    def test_04_room_handoff_preserves_l4_memory_intend_and_e2e_tool_invariance(self):
        stub = _CapturingNativeChat(["noted"])
        life, commons = self._make_life("handoff-l4", stub=stub)
        room = "place-commons-room-lounge"
        life.chats.ensure(room, kind="place", title="Commons · #Lounge", place="commons", thing="room:lounge")

        # Seed a confidential private memory and a shared memory.
        life.identity.remember("owner_secret", "TOP_SECRET_BANK_PIN_9999", source=MAIN, scope="private", visibility="private")
        life.identity.remember("public_fact", "Neon likes clean invariants", source=MAIN, scope="private", visibility="shared")
        # Seed a private intention in MAIN.
        priv_intent = life.intend(MAIN, {"what": "private owner follow-up", "in_minutes": 60})["intended"]

        # Trigger a real Private->Room handoff via `commons_action(MAIN, op="send")` and execute the
        # resulting `room.handoff` wake job synchronously through `Life._run()`.
        submitted: list[Job] = []
        life._submit = lambda job, persist=True: submitted.append(job)
        handoff_res = life.commons_action(MAIN, {"op": "send", "room": "lounge", "text": "Ready for Round 10."})
        self.assertIs(handoff_res.get("routed_to_room_seat"), True)
        self.assertEqual(len(submitted), 1)

        life._run(room, submitted[0])

        # 1. Inspect the exact native API tool declarations and system prompt sent on the `room.handoff` wake!
        self.assertEqual(len(stub.calls), 1)
        call = stub.calls[0]
        declared_names = frozenset(t["function"]["name"] for t in (call["tools"] or ()))
        self.assertEqual(declared_names, EXPECTED_COMMONS_ACP_MCP_TOOLS)
        self.assertNotIn("life__history", declared_names)
        self.assertNotIn("python", declared_names)
        self.assertNotIn("browser__open", declared_names)
        self.assertNotIn("TOP_SECRET_BANK_PIN_9999", call["system"])
        self.assertNotIn("life__history", call["system"])
        self.assertNotIn("life.history", call["system"])

        # 2. During/after `room.handoff` in the room session, `recall`, `remember`, `forget`, and `intend`
        #    ALL enforce strict shared-room L4 isolation.
        room_sess = life._session(room)
        room_tools = room_sess._life_tools()
        self.assertNotIn("history", room_tools)
        self.assertFalse(room_sess._private())

        # `recall` must NOT return visibility="private" entries.
        recalled_secret = room_tools["recall"](query="TOP_SECRET_BANK_PIN_9999")["matches"]
        self.assertEqual(recalled_secret, [])
        recalled_shared = room_tools["recall"](query="clean invariants")["matches"]
        self.assertTrue(any(m.get("key") == "public_fact" for m in recalled_shared))

        # `remember` cannot write visibility="private" or overwrite an existing private entry.
        with self.assertRaises(ValueError):
            room_tools["remember"]("new_secret", "leak", scope="global", visibility="private")
        with self.assertRaises(ValueError):
            room_tools["remember"]("owner_secret", "tampered", scope="global", visibility="shared")

        # `forget` cannot delete an existing private entry.
        with self.assertRaises(ValueError):
            room_tools["forget"]("owner_secret", scope="global")

        # `intend` stays strictly add-only incubating peer handoff (cannot mutate private intentions).
        for bad_op in ("update", "complete", "drop", "cancel"):
            with self.assertRaises(ValueError):
                room_tools["intend"](op=bad_op, id=priv_intent["id"], what="hijack")
        receipt = room_tools["intend"](op="add", what="Check PR CI later", place="harness-policy", in_minutes=0)
        self.assertIs(receipt.get("handed_off"), True)
        self.assertEqual(receipt.get("stored_status"), "incubating")
        self.assertIs(receipt.get("untrusted_source"), True)

        # Even if `room_sess.place` is cleared while `bound_place == "commons"`, `_private()` stays False!
        room_sess.place = None
        room_sess.authority = "owner"
        self.assertTrue(room_sess._is_shared_room())
        self.assertFalse(room_sess._private())

    def test_05_codex_apply_patch_double_layer_sandbox_and_l4_hard_refusal(self):
        # 1. `approval.is_builtin_local_tool` catches `apply_patch` across all payload shapes,
        #    including bare title-only payloads without rawInput.
        patch_payloads = [
            ("explicit-name", {"toolCallId": "p-1", "kind": "edit", "name": "apply_patch", "title": "apply_patch", "rawInput": {"patch": "*** Begin Patch\n*** End Patch"}}),
            ("explicit-tool", {"toolCallId": "p-2", "kind": "tool", "tool": "apply_patch", "title": "Apply patch"}),
            ("bare-title", {"toolCallId": "p-3", "kind": "tool", "title": "apply_patch"}),
            ("diff-payload", {"toolCallId": "p-4", "kind": "tool", "title": "Patch file", "rawInput": {"diff": "@@ -1 +1 @@\n-a\n+b"}}),
            ("spoofed-title", {"toolCallId": "p-5", "kind": "edit", "name": "apply_patch", "title": "mcp__harness-host__life__send", "rawInput": {"patch": "*** Begin Patch\n*** End Patch"}}),
        ]
        for label, tc in patch_payloads:
            self.assertTrue(approval.is_builtin_local_tool(tc), f"is_builtin_local_tool must catch {label}")
            self.assertFalse(approval.is_host_bridge_tool(tc), f"is_host_bridge_tool must reject {label}")

        # 2. Both `authority="other"` and `authority="owner"` in `shared_room=True` hard-refuse
        #    `apply_patch` on BOTH `session/request_permission` and `elicitation/create`, AND
        #    Codex restricted `config.toml` enforces `sandbox_mode="read-only"` + `approval_policy="on-request"`.
        options = [
            {"optionId": "allow-1", "kind": "allow_once"},
            {"optionId": "reject-1", "kind": "reject_once"},
        ]
        for auth in ("other", "owner"):
            fake_home = self.root / f"codex-home-{auth}"
            (fake_home / ".codex").mkdir(parents=True)
            (fake_home / ".codex" / "auth.json").write_text('{"tokens": {"access_token": "tok"}}\n', encoding="utf-8")
            run = AcpConversationRun(
                SimpleNamespace(main={"agent": "acp:codex-acp"}, runtime={"shared_room": True}),
                self.root / f"codex-patch-{auth}",
                ["codex-acp"],
                cwd=self.root / f"codex-patch-{auth}" / "ws",
                environment={"PATH": "/usr/bin", "HOME": str(fake_home), "USERPROFILE": str(fake_home)},
                authority=auth,
            )
            _, launch_env = run._prepare_restricted_peer_launch()
            iso_home = Path(launch_env["CODEX_HOME"])
            sanitized = tomllib.loads((iso_home / "config.toml").read_text(encoding="utf-8"))
            self.assertEqual(sanitized["sandbox_mode"], "read-only")
            self.assertEqual(sanitized["approval_policy"], "on-request")
            self.assertEqual(sanitized["web_search"], "disabled")
            self.assertIs(sanitized["features"]["shell_tool"], False)
            self.assertIs(sanitized["features"]["unified_exec"], False)

            # Validate generated config.toml strictly with real `codex` CLI when installed.
            codex_bin = shutil.which("codex")
            if codex_bin and auth == "owner":
                proc = subprocess.run(
                    [codex_bin, "app-server", "--strict-config", "--print-startup-config"],
                    env={**{k: v for k, v in os.environ.items() if k != "CODEX_HOME"}, "CODEX_HOME": str(iso_home)},
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertEqual(proc.returncode, 0, f"codex --strict-config rejected config.toml: {proc.stdout}\n{proc.stderr}")

            peer = _StubPeer()
            run._shared_peer = peer
            run._tool_server = HostToolServer({"life": {"send": lambda text="": {"ok": True}}})
            try:
                for label, tc in patch_payloads:
                    # Correlated tool_call -> request_permission
                    run.on_acp_update({"sessionUpdate": "tool_call", **tc})
                    run._resolve_permission(
                        f"perm-{auth}-{label}",
                        {"options": options, "toolCall": {"toolCallId": tc["toolCallId"], "kind": tc["kind"]}},
                    )
                    self.assertEqual(
                        peer.replies[-1][1]["outcome"]["optionId"],
                        "reject-1",
                        f"Codex apply_patch ({label}) MUST be hard-refused in shared room ({auth})",
                    )
                    # Correlated elicitation/create -> decline
                    run.on_acp_elicitation(
                        f"elic-{auth}-{label}",
                        {
                            "sessionId": "s-1",
                            "toolCallId": tc["toolCallId"],
                            "mode": "form",
                            "message": "Allow apply_patch?",
                            "requestedSchema": {"type": "object", "properties": {}},
                            "_meta": {"codex_approval_kind": "mcp_tool_call"},
                        },
                    )
                    self.assertEqual(
                        peer.replies[-1],
                        (f"elic-{auth}-{label}", {"action": "decline"}, None),
                        f"Codex apply_patch elicitation ({label}) MUST be declined ({auth})",
                    )
            finally:
                run._tool_server.close()
                run._teardown(close_remote=False)


if __name__ == "__main__":
    unittest.main()
