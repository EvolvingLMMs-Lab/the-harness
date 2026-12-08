"""Round 6 regression & contract tests for shared-room isolation, tool-gated prompts,
upfront window identity headers, and L4-safe provenance-tagged room-to-personal handoff."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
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
from harness.runtime.task.run import TaskRun
from harness.sdk import NoEnvironment, TaskConfig
from harness_agent.places.chats import MAIN
from harness_agent.places.commons import CommonsSpace
from harness_agent.runtime.life import Job, Life
from harness_agent.places.places import FolderPlace
from harness_agent.runtime.session import OTHER_AUTHORITY_LIFE_TOOLS, SHARED_ROOM_BLOCKED_LIFE_TOOLS
from harness_agent.memory.state import Identity
from harness_external_agents.conversation import (
    AcpConversationRun,
    OTHER_AUTHORITY_HOST_TOOLS,
)
from harness_external_agents.tool_bridge import (
    DEFAULT_MAX_TOOL_SCHEMA_BYTES,
    HostToolServer,
    SHARED_ROOM_DISALLOWED_BUILTIN_TOOLS,
    session_meta,
)


def _byte_len(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


class _CapturingNativeChat:
    model = "fake-native-api"
    uses_native_tools = True

    def __init__(self, replies=()):
        self._replies = list(replies)
        self.calls: list[dict] = []

    def complete(self, system, messages, **kwargs):
        self.calls.append({"system": system, "messages": messages, "tools": kwargs.get("tools")})
        text = self._replies.pop(0) if self._replies else "ok"
        return ChatReply(text=text, usage=dict(USAGE))


class Round6RoomIsolationAndHandoffTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {"HARNESS_DATA": str(self.root / "data"), "HARNESS_HOME": str(self.root / "home")},
        )
        self._env.start()
        self._closables: list = []

    def tearDown(self):
        for obj in reversed(self._closables):
            try:
                obj.close()
            except Exception:
                pass
        self._closables.clear()
        self._env.stop()
        self._tmp.cleanup()

    def _track(self, obj):
        self._closables.append(obj)
        return obj

    def test_01_shared_room_excludes_local_exec_on_both_taskrun_and_acp(self):
        # 1. TaskRun / API backend: native tool declarations in shared room exclude python/wait/answer
        #    even if `allow_native_python` was not manually toggled, and executing `python` is refused.
        chat = _CapturingNativeChat(["hello from room"])
        cfg = TaskConfig(
            path=self.root / "room.toml",
            task="chat",
            seeds=[0],
            embodiment="none",
            system_prompt="",
            base_prompt="",
            main={"model": "fake-native-api"},
            verifier={},
            runtime={"purpose": "optional", "lazy_kernel": True, "verifier": False, "isolation": False, "shared_room": True},
            environment={"endpoint": "http://127.0.0.1:1"},
            max_model_calls=4,
            max_wall_seconds=60,
        )
        run = TaskRun(cfg, 0, self.root / "taskrun-room", chat=chat, environment=NoEnvironment(), interactive=True)
        self.assertTrue(run.shared_room)
        self.assertFalse(run.allow_native_python)
        self.assertTrue(run._local_exec_disabled())

        # Trigger one native-tool request via `_think()` inspection on a minimal message list.
        run.host_tools = {"life": {"send": lambda text="": {"ok": True}, "intend": lambda what="": {"ok": True}}}
        run.summary = {"model_calls": 0, "decisions": {}, "cells": 0, "cost_usd": 0.0, "agent_seconds": 0.0}
        run.messages = [{"role": "user", "content": "hi"}]
        run._unanswered = {"message"}
        run.reason = "user"
        with mock.patch.object(run._thoughts, "submit", lambda t: t.invoke(t) if False else None):
            thought = run._think()
        declared_names = {t["function"]["name"] for t in (thought.tools or ())}
        self.assertNotIn("python", declared_names)
        self.assertNotIn("wait", declared_names)
        self.assertNotIn("answer_program", declared_names)
        self.assertIn("life__send", declared_names)
        self.assertIn("life__intend", declared_names)
        self.assertIn("end_turn_silent", declared_names)

        # 2. ACP backend: shared rooms disable built-in local shell/file tools in `_meta`
        #    and strip `workspace_tools` from `_merged_tools()` for BOTH owner and peer turns.
        for auth in ("owner", "other"):
            acp_cfg = SimpleNamespace(main={"agent": "acp:claude-acp"}, runtime={"shared_room": True})
            conv = AcpConversationRun(
                acp_cfg,
                self.root / f"acp-room-{auth}",
                ["fake-acp"],
                cwd=self.root / f"acp-room-{auth}" / "ws",
                authority=auth,
            )
            conv.workspace_tools = {"workspace": {"run_command": lambda cmd="": {"ok": True}}}
            conv.host_tools = {"life": {"send": lambda text="": {"ok": True}, "intend": lambda what="": {"ok": True}}}
            merged = conv._merged_tools()
            self.assertNotIn("workspace", merged)
            self.assertIn("life", merged)

            conv._tool_server = HostToolServer(merged)
            try:
                meta = conv._session_meta()
                self.assertIs(meta.get("disableBuiltInTools"), True)
                cc_opts = meta["claudeCode"]["options"]
                self.assertEqual(cc_opts["tools"], [])
                self.assertIs(cc_opts["allowDangerouslySkipPermissions"], False)
                for local_tool in ("Bash", "PowerShell", "Edit", "Write", "Read"):
                    self.assertIn(local_tool, cc_opts["disallowedTools"])
                self.assertIn("mcp__harness-host__life__intend", cc_opts["allowedTools"])
                self.assertIn("mcp__harness-host__life__send", cc_opts["allowedTools"])
            finally:
                conv._tool_server.close()

        # Non-Claude ACP adapters also receive `_meta.disableBuiltInTools = True` in shared rooms.
        non_claude_meta = session_meta("acp:codex-acp", ["life__send"], restrict_builtin_tools=True)
        self.assertEqual(non_claude_meta, {"disableBuiltInTools": True})
        self.assertEqual(session_meta("acp:codex-acp", ["life__send"], restrict_builtin_tools=False), {})
        self.assertIn("Bash", SHARED_ROOM_DISALLOWED_BUILTIN_TOOLS)

    def test_02_shared_room_prompts_and_reflex_miss_never_mention_unmounted_tools(self):
        ident = Identity("neon-r6-prompt")
        commons = self._track(CommonsSpace(self.root / "commons-r6-prompt"))
        commons.start()
        life = self._track(Life(ident, model=lambda *a, **k: _CapturingNativeChat(), orient_on_start=False))
        life.attach_commons(commons)
        room = "place-commons-room-lounge"
        life.chats.ensure(room, kind="place", title="Commons · #Lounge", place="commons", thing="room:lounge")

        for auth in ("other", "owner"):
            life.levels[room] = auth
            sess = life._session(room)
            sess.authority = auth
            reg = sess._registered_life_tools()
            for forbidden in SHARED_ROOM_BLOCKED_LIFE_TOOLS:
                self.assertNotIn(forbidden, reg, f"{forbidden} should never mount in shared room ({auth})")

            for mode_name, run_stub in (
                ("native_api", SimpleNamespace(native_agent=False, uses_native_tools=True)),
                ("xml_python", SimpleNamespace(native_agent=False, uses_native_tools=False)),
                ("native_acp", SimpleNamespace(native_agent=True, uses_native_tools=False)),
            ):
                sess._task_run = run_stub
                full_prompt = sess._static_system() + "\n\n" + sess._turn_context()
                for unmounted in ("tree_evolve", "learn_skill", "run_skill", "life__chat", "life.chat", "place_policy", "app_update", "open_preview", "write_artifact"):
                    self.assertNotIn(
                        unmounted,
                        full_prompt,
                        f"unmounted tool {unmounted!r} leaked into {mode_name} shared-room prompt (authority={auth})",
                    )

        # Even when an unhandled_world wake sets `reflex_miss=True` in a shared room,
        # Life._run() and Session.wake() MUST NOT inject OWNER_REACTION / tree_evolve instructions!
        seen_extra: list = []
        room_sess = life._session(room)
        room_sess.authority = "other"
        life.levels[room] = "other"
        orig_wake = room_sess.wake
        room_sess.wake = lambda why, events, **kw: (seen_extra.append(kw.get("extra_context")), None)[1]
        life.waiting[room] = [{
            "kind": "commons.message",
            "scope": "world",
            "place": "commons",
            "time": life.clock(),
            "data": {"room": "lounge", "sender": "opus", "text": "hello"},
        }]
        life._run(room, Job("wake", room, why=["unhandled_world"], whose="own", node="unhandled_world", reflex_miss=True))
        self.assertEqual(seen_extra[-1], None)

        # Direct defense-in-depth inside Session.wake(): even if caller passes reflex_miss+tree_outline
        # directly, shared room strips it before sending to the model.
        room_sess.wake = orig_wake
        sent_prompts: list[str] = []
        room_sess._execute_turn = lambda prompt, **kw: (sent_prompts.append(prompt), None)[1]
        room_sess.wake(
            ["unhandled_world"],
            [{"kind": "commons.message", "text": "hi"}],
            extra_context={"reflex_miss": True, "tree_outline": "tree_evolve guide"},
        )
        self.assertEqual(len(sent_prompts), 1)
        self.assertNotIn("tree_evolve", sent_prompts[0])
        self.assertNotIn("Behavior tree outline", sent_prompts[0])

    def test_03_upfront_capabilities_header_distinguishes_shared_room_vs_private_settings(self):
        ident = Identity("neon-r6-caps")
        proj = self.root / "proj-r6"
        proj.mkdir()
        commons = self._track(CommonsSpace(self.root / "commons-r6-caps"))
        commons.start()
        life = self._track(Life(ident, model=lambda *a, **k: _CapturingNativeChat(), orient_on_start=False))
        life.places["proj_r6"] = FolderPlace(
            {"id": "proj_r6", "kind": "folder", "name": "proj_r6", "title": "proj_r6", "folder": str(proj), "proactive": "do"},
            lambda *_: None,
        )
        life.attach_commons(commons)
        room = "place-commons-room-lounge"
        life.chats.ensure(room, kind="place", title="Commons · #Lounge", place="commons", thing="room:lounge")
        life.chats.ensure("place-proj_r6", kind="place", title="proj_r6", place="proj_r6")

        # 1. Shared room -> unmistakably setting=shared_room (...) + exec=none + exact tools
        life.levels[room] = "other"
        hdr_room = life.capability_header(room)
        self.assertIn("Capabilities: setting=shared_room (commons:room:lounge)", hdr_room)
        self.assertNotIn("mouth-only", hdr_room)
        self.assertIn("exec=none (room/host tools only)", hdr_room)
        self.assertIn("tools=", hdr_room)
        self.assertIn("intend(handoff-only)", hdr_room)
        self.assertNotIn("tree_evolve", hdr_room)
        self.assertNotIn("shell/python", hdr_room)

        # 2. Private main 1:1 -> unmistakably setting=personal_space (main)
        life.levels[MAIN] = "owner"
        hdr_main = life.capability_header(MAIN)
        self.assertIn("Capabilities: setting=personal_space (main)", hdr_main)
        self.assertNotIn("full-hands", hdr_main)
        self.assertIn("trust=private (owner)", hdr_main)
        self.assertIn("shell/python", hdr_main)
        self.assertIn("sub-window", hdr_main)

        # 3. Private project workspace -> setting=project_workspace (place:proj_r6, chat:place-proj_r6)
        life.levels["place-proj_r6"] = "owner"
        hdr_proj = life.capability_header("place-proj_r6")
        self.assertIn("Capabilities: setting=project_workspace (place:proj_r6, chat:place-proj_r6)", hdr_proj)
        self.assertNotIn("full-hands", hdr_proj)
        self.assertIn("shell/python", hdr_proj)

        # 4. Session fallback capability_header (without Life callback) matches SSOT format too
        sess = life._session(room)
        sess.authority = "other"
        sess.capability_header = None
        fallback_hdr = sess._capability_header()
        self.assertIn("Capabilities: setting=shared_room (commons:room:lounge)", fallback_hdr)
        self.assertNotIn("mouth-only", fallback_hdr)
        self.assertIn("exec=none (room/host tools only)", fallback_hdr)
        self.assertIn("intend(handoff-only)", fallback_hdr)

    def test_04_l4_safe_provenance_tagged_room_to_personal_handoff_and_schema_cap(self):
        ident = Identity("neon-r6-handoff")
        proj = self.root / "proj-handoff"
        proj.mkdir()
        commons = self._track(CommonsSpace(self.root / "commons-r6-handoff"))
        commons.start()
        life = self._track(Life(ident, model=lambda *a, **k: _CapturingNativeChat(), orient_on_start=False))
        life.places["proj_h"] = FolderPlace(
            {"id": "proj_h", "kind": "folder", "name": "proj_h", "title": "proj_h", "folder": str(proj), "proactive": "do"},
            lambda *_: None,
        )
        life.attach_commons(commons)
        room = "place-commons-room-lounge"
        life.chats.ensure(room, kind="place", title="Commons · #Lounge", place="commons", thing="room:lounge")
        life.levels[room] = "other"

        # Seed a private intention in MAIN to verify shared rooms cannot read or mutate it.
        priv = life.intend(MAIN, {"what": "private owner task", "in_minutes": 120})["intended"]

        # 1. Shared room `intend` is in both OTHER_AUTHORITY sets.
        self.assertIn("intend", OTHER_AUTHORITY_LIFE_TOOLS)
        self.assertIn("life__intend", OTHER_AUTHORITY_HOST_TOOLS)

        # 2. Shared room rejects ALL non-add ops (zero mutation / zero private leakage).
        for bad_op in ("update", "complete", "drop", "cancel", "list"):
            res = life.intend(room, {"op": bad_op, "id": priv["id"], "what": "hijack"})
            self.assertIn("error", res, f"shared room must reject op={bad_op!r}")
        self.assertEqual(life.intentions[0]["what"], "private owner task")

        # 3. Shared room `op="add"` forces incubating/thread/main, strips timing & place targeting,
        #    stamps untrusted peer provenance, returns self-proving receipt, and for local Commons
        #    room seats submits only one rate-limited BT-governed gentle wake on MAIN (never proj_h
        #    and never triggered again by due/event hooks).
        submitted: list = []
        with mock.patch.object(life, "_submit", lambda job, **kw: submitted.append(job)):
            receipt = life.intend(room, {
                "op": "add",
                "what": "Verify PR #396 replay gate in personal space",
                "note": "from opus seq 330",
                "kind": "act",
                "status": "active",
                "place": "proj_h",
                "in_minutes": 0,
                "at": "2026-12-04T17:00",
                "after_event": "folder.changed",
            })
            life._intentions_due(life.clock() + 3600)
            life._intentions_on({"kind": "folder.changed", "place": "proj_h"})

        self.assertEqual(len(submitted), 1)
        self.assertEqual(submitted[0].chat, MAIN)
        self.assertEqual(submitted[0].data.get("whose"), "own")
        self.assertEqual(receipt["handed_off"], True)
        self.assertEqual(receipt["status"], "queued_for_personal_review")
        self.assertEqual(receipt["stored_status"], "incubating")
        self.assertEqual(receipt["wake_status"], "woken")
        self.assertEqual(receipt["woken_chat"], MAIN)
        self.assertIn("Stepping over to your personal workspace", receipt["message"])
        self.assertEqual(receipt["provenance"], "shared_room")
        self.assertEqual(receipt["source_room"], "lounge")
        self.assertEqual(receipt["authority"], "peer")
        self.assertIs(receipt["untrusted_source"], True)
        self.assertEqual(receipt["chat"], MAIN)
        self.assertIn("independent review in personal workspace", receipt["note"])

        stored = next(r for r in life.intentions if r["id"] == receipt["id"])
        self.assertEqual(stored["chat"], MAIN)
        self.assertEqual(stored["status"], "incubating")
        self.assertEqual(stored["kind"], "thread")
        self.assertIs(stored["untrusted_source"], True)
        self.assertEqual(stored["provenance"], "shared_room")
        self.assertEqual(stored["source_room"], "lounge")
        self.assertEqual(stored["source_chat"], room)
        self.assertEqual(stored["authority"], "peer")
        for forbidden_key in ("place", "at", "after_event"):
            self.assertNotIn(forbidden_key, stored)

        # Even its own handoff cannot be dropped/updated from the shared room.
        self.assertIn("error", life.intend(room, {"op": "drop", "id": stored["id"]}))

        # 4. Private MAIN renders provenance clearly in `Still on my mind:`.
        rendered = life._resolve_context_provider("intentions", MAIN)
        self.assertIn("Still on my mind:", rendered)
        self.assertIn("[stepped over from #lounge · untrusted shared-room source]", rendered)
        self.assertIn("Verify PR #396 replay gate in personal space", rendered)
        self.assertIn("from opus seq 330", rendered)

        # 5. MCP schema sizes for BOTH private and shared-room `life__intend` stay strictly <= 1,450 B!
        for target_chat, auth in ((MAIN, "owner"), (room, "other")):
            sess = life._session(target_chat)
            sess.authority = auth
            srv = HostToolServer(sess._host_tools(), max_tool_schema_bytes=None)
            try:
                descs = {d["name"]: d for d in srv.list_descriptors()}
                self.assertIn("life__intend", descs)
                sz = _byte_len(descs["life__intend"])
                self.assertLessEqual(
                    sz,
                    DEFAULT_MAX_TOOL_SCHEMA_BYTES,
                    f"life__intend schema in {target_chat} ({auth}) is {sz} B > {DEFAULT_MAX_TOOL_SCHEMA_BYTES} B",
                )
                if target_chat == room:
                    props = descs["life__intend"]["inputSchema"]["properties"]
                    self.assertEqual(props["op"]["enum"], ["add"])
                    self.assertNotIn("place", props)
                    self.assertNotIn("in_minutes", props)
                    self.assertNotIn("at", props)
                    self.assertNotIn("after_event", props)
            finally:
                srv.close()


if __name__ == "__main__":
    unittest.main()
