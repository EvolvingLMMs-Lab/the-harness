"""Regression and contract tests for Agent Automaton Alignment Tier 1:
1. Unified Action-Through-Tree (`_assemble_action_reflex`) across `Life.act()` (incl. `commons.*`
   early-return), all `Session._life_tools()` (both direct-API and ACP loopback MCP `ToolBridge`),
   and direct-API native `python` (`TaskRun.action_guard`), plus host-verified `action.refused`
   internal event (`own=True`, zero `unhandled_world` wake).
2. Non-silent context assembly: visible `[inject_missing]`, `[inject_archived]`, `[inject_skill_error]`,
   and explicit skill truncation notice in `Life.assemble_context()`, plus non-silent
   `[context_block_error]` markers in `Session._turn_context()` — with strict L4 redaction in
   shared rooms.
3. Policy compiler tombstone guard: `policy_compiler.distill()` refuses to resurrect `mute_*`
   or `auto_*` nodes after explicit `tree_evolve(op="remove", ...)`, including across restarts.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401

from test_agent_life import NoTasks, Recorder


class _Clock:
    def __init__(self, start: float = 1_796_400_000.0):
        self.now = float(start)

    def __call__(self) -> float:
        return self.now


class _DummySpacePlace:
    """Minimal SpacePlace stub for testing non-commons `Life.act()`."""

    def __init__(self, place_id: str = "dummy-space"):
        self.id = place_id
        self.kind = "space"
        self.online = True
        self.row = {"id": place_id, "kind": "space", "name": "Dummy Space", "proactive": "do"}
        self.calls: list[tuple] = []

    def vocabulary(self):
        return {"verbs": {"deploy": {"line": "deploy release", "effect": "read"}}}

    def act(self, verb, args, obj=None):
        self.calls.append((verb, args, obj))
        return {"end": "done", "result": {"verb": verb, "args": args}}

    def close(self):
        return None


class _ToolCallChat:
    """Minimal Chat stub that emits one native `python` tool call and then a final reply."""

    model = "test-model"
    context_window = 32000

    def __init__(self, code: str):
        self.code = code
        self.calls = 0
        self.messages_seen: list = []

    def complete(self, system, messages, **options):
        from types import SimpleNamespace

        self.calls += 1
        self.messages_seen.append(list(messages))
        if self.calls == 1:
            return SimpleNamespace(
                text="",
                tool_calls=[
                    {
                        "id": "call_py_1",
                        "type": "function",
                        "function": {
                            "name": "python",
                            "arguments": json.dumps({"code": self.code}),
                        },
                    }
                ],
                reasoning="",
                reasoning_details=None,
                response_id=None,
                usage={"input_tokens": 10, "output_tokens": 10, "finish_reason": "tool_calls"},
                seconds=0.01,
            )
        return SimpleNamespace(
            text="done",
            tool_calls=[],
            reasoning="",
            reasoning_details=None,
            response_id=None,
            usage={"input_tokens": 10, "output_tokens": 5, "finish_reason": "stop"},
            seconds=0.01,
        )


class AgentAutomatonTier1Tests(unittest.TestCase):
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

    def _life(self, *, chat=None, clock=None, start: bool = False, commons_space=None):
        from harness_agent.runtime.life import Life

        life = Life(
            self.identity,
            model=lambda: (chat or Recorder([])),
            tasks=lambda row: NoTasks(),
            clock=clock or _Clock(),
            commons_space=commons_space,
        )
        if start:
            life.start()
        return life

    def _connect_commons(self, life):
        from harness_agent.places.commons import CommonsSpace

        space = CommonsSpace(Path(self.folder.name) / "commons")
        space.ensure_room("lounge", title="Lounge")
        life.commons_space = space
        commons_place = _DummySpacePlace("commons")
        commons_place.kind = "commons"
        commons_place.row = {"id": "commons", "kind": "commons", "name": "Commons", "proactive": "do"}
        life.places["commons"] = commons_place
        room_chat = "place-commons-room-lounge"
        life.chats.ensure(
            room_chat,
            kind="place",
            title="Commons #lounge",
            place="commons",
            thing="room:lounge",
        )
        return space, room_chat

    # ── 1. Unified Life.act() including commons.* early-return branch ──

    def test_1_life_act_commons_early_return_and_unified_action_reflex(self):
        life = self._life()
        try:
            life.levels["main"] = "owner"
            space, room_chat = self._connect_commons(life)
            life.levels[room_chat] = "own"

            # Add BT stop guard on `commons.send` and inject context on `commons.list_rooms`
            r1 = life.tree_evolve("main", {
                "op": "add",
                "name": "guard_stop_commons_send",
                "parent": "root",
                "when": {"action": "commons.send"},
                "do": {"stop": True, "remind": "no automated room send"},
                "about": "stop commons.send",
            })
            self.assertIn("added", r1, r1)
            r2 = life.tree_evolve("main", {
                "op": "add",
                "name": "ctx_commons_list",
                "parent": "root",
                "when": {"action": "commons.list_rooms"},
                "do": {"inject": "prefer concise room listings"},
                "about": "inject on commons.list_rooms",
            })
            self.assertIn("added", r2, r2)

            # commons.send via Life.act() MUST hit BT stop guard (previously bypassed by early return)
            out_stop = life.act(room_chat, "commons.send", None, {"room": "lounge", "text": "should not send"})
            self.assertEqual(out_stop.get("end"), "refused", out_stop)
            self.assertEqual((out_stop.get("reason") or {}).get("code"), "behavior_tree_stop", out_stop)
            self.assertIn("guard_stop_commons_send", (out_stop.get("reason") or {}).get("text", ""))
            self.assertEqual(space.read_room("lounge").get("messages", []), [])

            # commons.list_rooms via Life.act() MUST execute AND attach situated_context from BT inject
            out_ok = life.act(room_chat, "commons.list_rooms", None, {})
            self.assertEqual(out_ok.get("end"), "done", out_ok)
            self.assertEqual(out_ok.get("situated_context"), ["prefer concise room listings"])

            # Non-commons Life.act() goes through the exact same `_assemble_action_reflex` path
            dummy = _DummySpacePlace("dummy-space")
            life.places["dummy-space"] = dummy
            space_chat = "place-dummy-space"
            life.chats.ensure(space_chat, kind="place", title="Dummy", place="dummy-space")
            life.levels[space_chat] = "own"
            life.tree_evolve("main", {
                "op": "add",
                "name": "guard_stop_deploy",
                "parent": "root",
                "when": {"action": "deploy"},
                "do": {"stop": True, "remind": "freeze deploy"},
            })
            with mock.patch.object(life, "_assemble_action_reflex", wraps=life._assemble_action_reflex) as spy:
                res_deploy = life.act(space_chat, "deploy", None, {})
            self.assertEqual(spy.call_count, 1)
            self.assertEqual(res_deploy.get("end"), "refused")
            self.assertEqual((res_deploy.get("reason") or {}).get("code"), "behavior_tree_stop")
            self.assertEqual(dummy.calls, [])
        finally:
            life.close()

    # ── 2. Session._life_tools() & ACP ToolBridge BT stop + action.refused event ──

    def test_2_session_life_tools_bt_stop_mcp_bridge_and_action_refused_event(self):
        from harness_agent.memory.state import AuthorityRefusalError
        from harness_external_agents.tool_bridge import HostToolServer

        life = self._life()
        try:
            life.levels["main"] = "owner"
            space, _room_chat = self._connect_commons(life)

            # (a) Short verb action rule: `when: {"action": "remember"}`
            res_add = life.tree_evolve("main", {
                "op": "add",
                "name": "guard_stop_remember",
                "parent": "root",
                "when": {"action": "remember"},
                "do": {"stop": True, "remind": "memory writes frozen"},
            })
            self.assertIn("added", res_add, res_add)

            # (b) Prefixed tool name rule: `when: {"action": "life__commons"}`
            res_add2 = life.tree_evolve("main", {
                "op": "add",
                "name": "guard_stop_life_commons",
                "parent": "root",
                "when": {"action": "life__commons"},
                "do": {"stop": True, "remind": "commons tool paused"},
            })
            self.assertIn("added", res_add2, res_add2)

            # (c) Hierarchical subtree stop: parent declares `{"action": "send"}`, child leaf has `always`
            res_sub = life.tree_evolve("main", {
                "op": "batch",
                "ops": [
                    {
                        "op": "add",
                        "name": "guard_send_group",
                        "parent": "root",
                        "kind": "selector",
                        "when": {"action": "send"},
                    },
                    {
                        "op": "add",
                        "name": "guard_send_stop_leaf",
                        "parent": "guard_send_group",
                        "kind": "leaf",
                        "when": {"always": True},
                        "do": {"stop": True, "remind": "nested send stop"},
                    },
                ],
            })
            self.assertNotIn("error", res_sub, res_sub)

            sess = life._session("main")
            tools = sess._life_tools()

            # Drain any startup items in inbox so we inspect only our action.refused events
            while not life.inbox.empty():
                life.inbox.get_nowait()

            # Direct-API host tool call -> raises AuthorityRefusalError and never writes memory
            with self.assertRaises(AuthorityRefusalError) as ctx:
                tools["remember"](key="blocked_k", text="must not persist", scope="global")
            self.assertIn("guard_stop_remember", str(ctx.exception))
            self.assertTrue(getattr(ctx.exception, "refused", False))
            self.assertEqual(self.identity.recall("must not persist", chat="main", private=True), [])

            # Verify structured `action.refused` internal event (`scope="internal"`, `own=True`)
            queued = []
            while not life.inbox.empty():
                queued.append(life.inbox.get_nowait())
            refused_evs = [
                ev for tag, _target, ev in queued
                if tag == "internal_event" and isinstance(ev, dict) and ev.get("kind") == "action.refused"
            ]
            self.assertEqual(len(refused_evs), 1, queued)
            ev = refused_evs[0]
            self.assertEqual(ev.get("scope"), "internal")
            self.assertIs(ev.get("own"), True)
            self.assertEqual(ev["data"].get("node"), "guard_stop_remember")
            self.assertEqual(ev["data"].get("verb"), "remember")

            # Routing `action.refused` through `_handle_internal_event` MUST NOT trigger `unhandled_world`!
            with mock.patch.object(life, "_submit") as submit_spy:
                routed = life._handle_internal_event("main", ev)
            self.assertIsNone(routed)
            submit_spy.assert_not_called()

            # Prefixed tool name rule stops `life__commons`
            with self.assertRaises(AuthorityRefusalError) as ctx2:
                tools["commons"](op="rooms")
            self.assertIn("guard_stop_life_commons", str(ctx2.exception))

            # Hierarchical subtree stop stops `life__send`
            with self.assertRaises(AuthorityRefusalError) as ctx3:
                tools["send"](text="hello")
            self.assertIn("guard_send_stop_leaf", str(ctx3.exception))

            # ACP loopback MCP ToolBridge also invokes the exact same guarded tool and records refused=True
            bridge_calls: list[dict] = []

            def _on_call(name, args, ok, result, err, refused=False):
                bridge_calls.append({"name": name, "ok": ok, "err": err, "refused": refused})

            bridge = HostToolServer(host_tools={"life": tools}, on_call=_on_call)
            try:
                mcp_res = bridge.invoke("life__remember", {"key": "mcp_k", "text": "blocked via mcp"})
                self.assertIs(mcp_res.get("ok"), False, mcp_res)
                self.assertIn("guard_stop_remember", str(mcp_res.get("error") or ""))
                self.assertEqual(len(bridge_calls), 1)
                self.assertFalse(bridge_calls[0]["ok"])
                self.assertTrue(bridge_calls[0]["refused"])
                self.assertIn("guard_stop_remember", str(bridge_calls[0]["err"]))
            finally:
                bridge.close()
        finally:
            life.close()

    # ── 3. Direct-API native `python` hits TaskRun.action_guard before kernel ──

    def test_3_direct_api_native_python_hits_action_guard_before_kernel(self):
        from harness.sdk import NoEnvironment, TaskConfig, TaskRun

        life = self._life()
        try:
            life.levels["main"] = "owner"
            res = life.tree_evolve("main", {
                "op": "add",
                "name": "guard_stop_rm_rf_python",
                "parent": "root",
                "when": {"action": "python", "match": {"code": {"contains": "rm -rf"}}},
                "do": {"stop": True, "remind": "destructive shell command blocked"},
            })
            self.assertIn("added", res, res)

            sess = life._session("main")
            guard = sess._make_action_guard()
            # Direct guard sanity: destructive code blocked, benign code allowed
            self.assertIsNotNone(guard("python", {"code": "os.system('rm -rf /')"}))
            self.assertIsNone(guard("python", {"code": "print(1 + 1)"}))

            # Real TaskRun execution with native `python` tool call
            run_dir = Path(self.folder.name) / "py_guard_run"
            cfg = TaskConfig(
                path=run_dir / "chat.toml",
                task="chat",
                seeds=[0],
                embodiment="none",
                system_prompt="",
                base_prompt="",
                main={"model": "test-model"},
                verifier={},
                runtime={
                    "purpose": "optional",
                    "reflex_method": "optional",
                    "turn_grace_seconds": 5.0,
                    "lazy_kernel": True,
                    "verifier": False,
                    "isolation": False,
                    "skills": [],
                },
                environment={"endpoint": "http://127.0.0.1:1"},
                max_model_calls=4,
                max_wall_seconds=30,
            )
            fake_chat = _ToolCallChat("import os; os.system('rm -rf /tmp/x')")
            run = TaskRun(
                cfg,
                0,
                run_dir,
                chat=fake_chat,
                environment=NoEnvironment(),
                interactive=False,
                confirmation="never",
                instruction="run python",
            )
            run.action_guard = guard
            events: list[dict] = []
            run.trace.subscribe(lambda ev: events.append(dict(ev)))

            with mock.patch.object(run, "_ensure_kernel", side_effect=AssertionError("kernel must not spawn")) as kspy:
                run.run()
            kspy.assert_not_called()

            refused_ev = [
                e for e in events
                if e.get("event") == "program_refused" and e.get("reason") == "behavior_tree_stop"
            ]
            self.assertEqual(len(refused_ev), 1, events)
            self.assertIn("guard_stop_rm_rf_python", str(refused_ev[0].get("detail") or ""))
        finally:
            life.close()

    # ── 4. Non-silent assemble_context (missing, archived, skill error, truncation) + L4 redaction ──

    def test_4_assemble_context_missing_archived_skill_errors_and_l4_redaction(self):
        life = self._life()
        try:
            life.levels["main"] = "owner"
            _space, room_chat = self._connect_commons(life)

            # Seed an archived scoped memory and an active private-only scoped memory
            self.identity.remember("archived_rule_key", "Archived secret rule body", source="main", scope="scoped")
            self.identity.archive_memory("archived_rule_key", expected=self.identity.memory_revision(), scope="scoped")
            self.identity.remember(
                "private_only_key",
                "PRIVATE_ONLY_VAULT_TEXT",
                source="main",
                scope="scoped",
                visibility="private",
            )

            # Seed a long skill doc (> 600 chars)
            long_body = "LONG_SKILL_START " + ("X" * 750) + " LONG_SKILL_TAIL"
            life.learning.learn_skill("main", {
                "name": "long_doc_skill",
                "description": "Long doc behavior",
                "body": long_body,
            })

            # Mount dangling key, archived key, private-only key, long skill, and missing/failing skill
            res = life.tree_evolve("main", {
                "op": "add",
                "name": "ctx_anti_silence_probe",
                "parent": "root",
                "when": {"action": "probe_anti_silence"},
                "do": {
                    "inject": {
                        "memory": [
                            "dangling_nonexistent_key",
                            "archived_rule_key",
                            "private_only_key",
                        ],
                        "skills": ["long_doc_skill", "broken_skill"],
                    }
                },
            })
            self.assertIn("added", res, res)

            real_read_skill = life.learning.read_skill

            def _read_skill(sname: str):
                if sname == "broken_skill":
                    raise OSError("secret/path/skill_boom")
                return real_read_skill(sname)

            with mock.patch.object(life.learning, "read_skill", side_effect=_read_skill):
                priv = life.assemble_context("main", {"name": "probe_anti_silence", "verb": "probe_anti_silence"})
                shared = life.assemble_context(room_chat, {"name": "probe_anti_silence", "verb": "probe_anti_silence"})

            # Private context: explicit notices with keys/names and skill truncation indicator
            self.assertIn("inject_missing:dangling_nonexistent_key", priv["rendered"])
            self.assertIn("memory entry not found", priv["rendered"])
            self.assertEqual([m["key"] for m in priv.get("missing_keys") or []], ["dangling_nonexistent_key"])

            self.assertIn("inject_archived:archived_rule_key", priv["rendered"])
            self.assertIn("include_archive=True", priv["rendered"])
            self.assertTrue(priv.get("archived_skips"))

            self.assertIn("PRIVATE_ONLY_VAULT_TEXT", priv["rendered"])
            self.assertIn("[skill:long_doc_skill]", priv["rendered"])
            self.assertIn("... [truncated; use read_skill('long_doc_skill') for full text]", priv["rendered"])
            self.assertNotIn("LONG_SKILL_TAIL", priv["rendered"])

            self.assertIn("[inject_skill_error:broken_skill]", priv["rendered"])
            self.assertIn("OSError: secret/path/skill_boom", priv["rendered"])
            self.assertTrue(any(e.get("skill") == "broken_skill" for e in priv.get("inject_errors") or []))

            # Shared room: L4-redacted notices (ZERO key names, ZERO error text, ZERO private entry leak,
            # and L4-hidden active private entry MUST NOT falsely emit inject_missing!)
            self.assertIn("[inject_missing | via ctx_anti_silence_probe]", shared["rendered"])
            self.assertNotIn("dangling_nonexistent_key", shared["rendered"])
            self.assertEqual([m["key"] for m in shared.get("missing_keys") or []], ["dangling_nonexistent_key"])

            self.assertIn("[inject_archived | via ctx_anti_silence_probe]", shared["rendered"])
            self.assertNotIn("archived_rule_key", shared["rendered"])

            self.assertNotIn("PRIVATE_ONLY_VAULT_TEXT", shared["rendered"])
            self.assertNotIn("private_only_key", shared["rendered"])

            self.assertIn("[inject_skill_error] skill context unavailable", shared["rendered"])
            self.assertNotIn("broken_skill", shared["rendered"])
            self.assertNotIn("secret/path/skill_boom", shared["rendered"])
        finally:
            life.close()

    # ── 5. Non-silent Session._turn_context() block errors + L4 shared-room redaction ──

    def test_5_session_turn_context_non_silent_block_errors_and_l4_redaction(self):
        life = self._life()
        try:
            life.levels["main"] = "owner"
            _space, room_chat = self._connect_commons(life)

            priv_sess = life._session("main")
            room_sess = life._session(room_chat)

            # Force failures across all 5 previously swallowed sections
            with (
                mock.patch.object(self.identity, "list_proposed_memories", side_effect=RuntimeError("prop_secret_err")),
                mock.patch.object(life.task_board, "render_projection", side_effect=RuntimeError("tb_secret_err")),
                mock.patch.object(priv_sess, "inflight_room_handoffs", side_effect=RuntimeError("hs_secret_err")),
                mock.patch.object(life.experience, "render_delta", side_effect=RuntimeError("exp_secret_err")),
                mock.patch.object(life.experience, "render_for_providers", side_effect=RuntimeError("exp_secret_err")),
                mock.patch.object(room_sess, "self_live_status", side_effect=RuntimeError("pulse_secret_err")),
            ):
                priv_tc = priv_sess._turn_context()
                room_tc = room_sess._turn_context()

            # Private context surfaces exact section tags + bounded errors
            self.assertIn("[context_block_error:proposed_memories] RuntimeError: prop_secret_err", priv_tc)
            self.assertIn("[context_block_error:task_board] RuntimeError: tb_secret_err", priv_tc)
            self.assertIn("[context_block_error:room_handoff_receipts] RuntimeError: hs_secret_err", priv_tc)
            self.assertIn("[context_block_error:experience] RuntimeError: exp_secret_err", priv_tc)
            self.assertEqual(
                {e["section"] for e in priv_sess._last_context_block_errors},
                {"proposed_memories", "task_board", "room_handoff_receipts", "experience"},
            )

            # Shared room emits generic L4-redacted marker with ZERO internal error text leak
            self.assertIn("[context_block_error] context block unavailable; inspect details in private workspace", room_tc)
            for secret in ("prop_secret_err", "tb_secret_err", "hs_secret_err", "exp_secret_err", "pulse_secret_err"):
                self.assertNotIn(secret, room_tc)
            self.assertEqual(
                {e["section"] for e in room_sess._last_context_block_errors},
                {"task_board", "self_live_status", "experience"},
            )
        finally:
            life.close()

    # ── 6. Policy compiler tombstone prevents resurrecting removed mute_* and auto_* nodes ──

    def test_6_policy_compiler_distill_respects_removed_node_tombstones(self):
        from harness_agent.tree.policy_compiler import PolicyCompiler
        from harness_agent.tree.reactions import Tree

        life = self._life()
        try:
            life.levels["main"] = "owner"
            proj = Path(self.folder.name) / "repo"
            proj.mkdir(parents=True, exist_ok=True)
            life.connect("folder", id="repo", title="Repo", folder=str(proj), proactive="do")

            # Learn an executable program skill for Pattern 2 (`auto_*`)
            learned = life.learning.learn_skill("main", {
                "name": "parse_build",
                "description": "Parse build logs.",
                "body": "Parses build logs.",
                "code": "def main(event=None, **args):\n    return {'ok': True}\n",
                "test": "assert main()['ok'] is True\n",
            })
            self.assertEqual(learned.get("learned"), "parse_build")

            # Seed Pattern 1 (`mute_repo_noisy_ping`) and Pattern 2 (`auto_parse_build_repo`) traces
            for i in range(6):
                life.compiler.trace.append({
                    "chat": "place-repo",
                    "place": "repo",
                    "place_kind": "folder",
                    "trigger_node": "unhandled_world",
                    "event_kind": "noisy.ping",
                    "scope": "world",
                    "addressed": False,
                    "decision": "silent_done",
                })
            for i in range(6):
                life.compiler.trace.append({
                    "chat": "place-repo",
                    "place": "repo",
                    "place_kind": "folder",
                    "trigger_node": "unhandled_world",
                    "event_kind": "build.finished",
                    "scope": "world",
                    "addressed": False,
                    "decision": "acted",
                    "skills_used": ["parse_build"],
                })

            # First distill compiles BOTH `mute_*` and `auto_*`
            first = life.compiler.distill()
            mute_name = "mute_repo_noisy_ping"
            auto_name = "auto_parse_build_repo"
            self.assertIn(mute_name, first["compiled"], first)
            self.assertIn(auto_name, first["compiled"], first)
            self.assertIsNotNone(life.tree.node(mute_name))
            self.assertIsNotNone(life.tree.node(auto_name))

            # Agent explicitly removes BOTH compiled nodes
            rm1 = life.tree_evolve("main", {"op": "remove", "name": mute_name})
            rm2 = life.tree_evolve("main", {"op": "remove", "name": auto_name})
            self.assertNotIn("error", rm1, rm1)
            self.assertNotIn("error", rm2, rm2)
            self.assertIsNone(life.tree.node(mute_name))
            self.assertIsNone(life.tree.node(auto_name))

            # Second distill MUST NOT resurrect either node; both appear in `rejected` with tombstone reason
            second = life.compiler.distill()
            self.assertNotIn(mute_name, second["compiled"], second)
            self.assertNotIn(auto_name, second["compiled"], second)
            self.assertIsNone(life.tree.node(mute_name))
            self.assertIsNone(life.tree.node(auto_name))
            rej_by_name = {r["name"]: r["reason"] for r in second["rejected"]}
            self.assertIn("tombstone", rej_by_name.get(mute_name, ""))
            self.assertIn("tombstone", rej_by_name.get(auto_name, ""))

            # Persisted across restart: fresh Tree instance loaded from Git repo still enforces tombstones!
            reloaded = Tree(self.identity)
            self.assertTrue(reloaded.was_explicitly_removed(mute_name))
            self.assertTrue(reloaded.was_explicitly_removed(auto_name))
            life.tree = reloaded
            third = life.compiler.distill()
            self.assertNotIn(mute_name, third["compiled"], third)
            self.assertNotIn(auto_name, third["compiled"], third)
            self.assertIsNone(life.tree.node(mute_name))
            self.assertIsNone(life.tree.node(auto_name))
        finally:
            life.close()


if __name__ == "__main__":
    unittest.main()
