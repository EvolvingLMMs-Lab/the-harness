"""Contract & regression tests for:
1. Unified static-system + append-only turn-context layering (API TaskRun & ACP thin-client)
   - Byte-identical system prefix across intra-turn model calls (prevents memory time illusion & KV cache bust).
   - ACP keeps strict thin-client purity: sends static SOUL.md once, dynamic turn_context per turn.
   - ACP streamed `<done>...</done>` ends silently without leaking live text or `agent_message`.
2. Life runtime state SSOT (`life.state()`, kernel `facts`, kernel `reflexes()`, `life.end_turn_silent()`)
   - Native `<python>` sandbox sees real `proactive_mode`, `places`, and 21+ behavior tree nodes (never empty shell).
   - ACP `HostToolServer` dynamically reflects the exact same `life_state` and `end_turn_silent` primitives.
"""
from concurrent.futures import Future
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest


class _ScriptedTurnChat:
    """Minimal scripted ChatModel recording exact `(system, messages)` on every call."""

    model = "scripted-test"
    backend = "scripted"

    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = []

    def complete(self, system, messages, **options):
        self.calls.append({"system": system, "messages": json.loads(json.dumps(messages, default=str))})
        text = self._replies.pop(0) if self._replies else "done"
        return SimpleNamespace(
            text=text,
            reasoning="",
            usage={"input_tokens": 20, "output_tokens": 10, "cost_usd": 0.0, "finish_reason": "stop"},
            response_id=None,
            seconds=0.01,
        )


class ContextAndStateSsotTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._prev_home = os.environ.get("HARNESS_HOME")
        os.environ["HARNESS_HOME"] = self._tmp.name

    def tearDown(self):
        if self._prev_home is None:
            os.environ.pop("HARNESS_HOME", None)
        else:
            os.environ["HARNESS_HOME"] = self._prev_home
        self._tmp.cleanup()

    def test_intra_turn_system_prompt_is_frozen_after_life_remember_and_state_ssot_is_live(self):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        work = Path(self._tmp.name) / "demo_repo"
        work.mkdir()
        ident = Identity("default")
        (ident.directory / "SOUL.md").write_text("# Soul\nProactive engineering partner.\n", encoding="utf-8")

        chat = _ScriptedTurnChat([
            # Call 1 inside turn 1: write memory AND inspect life.state(), facts, and reflexes()
            "<python>\n"
            "st = life.state()\n"
            "r_mem = life.remember('owner_style', 'prefer concise updates', scope='global')\n"
            "print('PROACTIVE:', st['proactive_mode'], facts.get('proactive_mode'))\n"
            "print('TREE_COUNT:', st['tree']['total'], len(reflexes()))\n"
            "print('MEM_REV:', r_mem['revision'])\n"
            "</python>",
            # Call 2 inside turn 1: final reply
            "Saved your preference and verified live state.",
        ])
        life = Life(ident, model=lambda *a, **k: _ScriptedTurnChat(["<done>ignored place wake</done>"]), orient_on_start=False)
        life.start()
        try:
            life.connect("folder", folder=str(work), name="demo_repo")
            session = life._session("main")
            session.chat = chat
            res_answer = session.turn("Remember my preference and check your state.")
            self.assertEqual(res_answer, "Saved your preference and verified live state.")
            self.assertEqual(len(chat.calls), 2)

            # 1. System prompt MUST be byte-identical across call 1 and call 2 of the same turn!
            self.assertEqual(chat.calls[0]["system"], chat.calls[1]["system"])
            # And newly written memory MUST NOT retroactively appear in message #0 (system)!
            self.assertNotIn("owner_style", chat.calls[0]["system"])
            self.assertNotIn("owner_style", chat.calls[1]["system"])
            self.assertIn("Proactive engineering partner.", chat.calls[0]["system"])

            # 2. Kernel stdout MUST reflect REAL Life state (proactive_mode='on', 21+ tree nodes),
            #    and ambient notices MUST NOT gaslight with "Reflex tree: empty".
            msg2_dump = json.dumps(chat.calls[1]["messages"], ensure_ascii=False)
            self.assertIn("PROACTIVE: on on", msg2_dump)
            from harness_agent.tree.reactions import BUILTIN
            expected_count = len(BUILTIN)
            self.assertIn(f"TREE_COUNT: {expected_count} {expected_count}", msg2_dump)
            self.assertIn("MEM_REV: 1", msg2_dump)
            self.assertNotIn("Reflex tree: empty", msg2_dump)
        finally:
            life.close()

    def test_place_chat_notes_include_bound_folder_and_proactive_policy(self):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        work = Path(self._tmp.name) / "proj"
        work.mkdir()
        life = Life(Identity("default"), model=lambda *a, **k: _ScriptedTurnChat(["ok"]), orient_on_start=False)
        life.start()
        try:
            row = life.connect("folder", folder=str(work), name="proj")
            place_chat = f"place-{row['id']}"
            notes = life.notes(place_chat, job_kind="wake")
            self.assertIn(str(work), notes)
            self.assertIn("proactive policy: do", notes)
            self.assertIn("owner-directed turns can always write", notes)
            self.assertIn("end_turn_silent", notes)
        finally:
            life.close()

    def test_native_life_end_turn_silent_ends_silently_without_reply(self):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        chat = _ScriptedTurnChat([
            "<python>\nlife.end_turn_silent('nothing urgent in repo')\n</python>",
            "Staying quiet.",
        ])
        life = Life(Identity("default"), model=lambda *a, **k: chat, orient_on_start=False)
        life.start()
        try:
            session = life._session("main")
            ans = session.wake(["test"], [{"kind": "folder.changed", "data": {}}])
            self.assertIsNone(ans)
            self.assertEqual(len(chat.calls), 1, "end_turn_silent must exit in 1 LLM call without a second roundtrip")
            records = life.chats.read("main")
            self.assertEqual([r for r in records if r.get("event") == "reply"], [])
            done_rows = [r for r in records if r.get("event") == "done"]
            self.assertEqual(len(done_rows), 1)
            self.assertEqual(done_rows[0]["note"], "nothing urgent in repo")
        finally:
            life.close()

    def test_acp_thin_client_context_layering_state_tool_and_streamed_done_parity(self):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity
        from harness_external_agents.conversation import AcpConversationRun
        from harness_external_agents.tool_bridge import HostToolServer

        ident = Identity("default")
        (ident.directory / "SOUL.md").write_text("# Soul\nSilent observer.\n", encoding="utf-8")
        life = Life(ident, model=lambda *a, **k: None, orient_on_start=False)
        life.start()
        try:
            session = life._session("main")
            prompts_sent = []
            live_events = []
            done_events = []

            class _FakePeer:
                def request(self, method, params):
                    fut = Future()
                    if method == "session/prompt":
                        prompts_sent.append(params["prompt"])
                        if len(prompts_sent) == 1:
                            for ch in ("<d", "one>", "Quiet first start", "</done>"):
                                run.on_acp_update({
                                    "sessionUpdate": "agent_message_chunk",
                                    "content": {"type": "text", "text": ch},
                                })
                        else:
                            run.on_acp_update({
                                "sessionUpdate": "agent_message_chunk",
                                "content": {"type": "text", "text": "Hello owner."},
                            })
                        fut.set_result({"stopReason": "end_turn", "usage": {"inputTokens": 10, "outputTokens": 5}})
                    else:
                        fut.set_result({})
                    return fut

            class _FakeShared:
                capabilities = {}

                def ensure_peer(self):
                    return _FakePeer()

            run = AcpConversationRun(
                config=SimpleNamespace(main={"agent": "claude"}),
                directory=Path(self._tmp.name) / "acp_run",
                cwd=Path(self._tmp.name),
                argv=["fake-acp"],
                authority="own",
            )
            run._shared_peer = _FakeShared()
            run._session_id = "acp-sess-1"
            run.system_extra = session._static_system
            run.turn_context = session._turn_context
            run.host_tools = {"life": session._life_tools()}
            run.on_live = lambda kind, piece: live_events.append((kind, piece))
            run.on_turn_done = lambda reason, payload: done_events.append((reason, payload))

            # Verify HostToolServer reflects `life_state` AND `end_turn_silent` cleanly
            server = HostToolServer(run._merged_tools())
            try:
                tool_names = [t["name"] for t in server.list_descriptors()]
                self.assertIn("life__state", tool_names)
                self.assertIn("end_turn_silent", tool_names)
                self.assertNotIn("life__end_turn_silent", tool_names)
                res = server.invoke("life__state", {})
                self.assertTrue(res["ok"])
                snap = json.loads(res["text"])
                self.assertEqual(snap["proactive_mode"], "on")
                from harness_agent.tree.reactions import BUILTIN
                self.assertEqual(snap["tree"]["total"], len(BUILTIN))
            finally:
                server.close()

            # Turn 1 (wake): static SOUL.md sent once, streamed <done> suppressed with 0 live text leak
            session._job_kind = "wake"
            run.turn_whose = "own"
            run._run_turn("What happened: world.ready", ())
            self.assertEqual([ev for ev in live_events if ev[0] == "text"], [])
            self.assertEqual(done_events[-1], ("done", None))
            first_text = prompts_sent[0][0]["text"]
            self.assertIn("Silent observer.", first_text)
            self.assertIn("[Turn context]", first_text)

            # Turn 2 (owner): static SOUL.md NOT re-sent; turn context updated cleanly
            session._job_kind = "owner"
            run.turn_whose = "owner"
            run._run_turn("Hi there", ())
            second_text = prompts_sent[1][0]["text"]
            self.assertNotIn("[Reference context]", second_text)
            self.assertIn("Hi there", second_text)
            self.assertEqual(done_events[-1], ("reply", "Hello owner."))
        finally:
            life.close()

    def test_declared_workspace_sending_works_in_fresh_data_dir(self):
        from harness.runtime.task.run import _sending
        from harness.space.declarations import declared

        decl = declared("workspace")
        self.assertIn("sending", decl)
        cmds = _sending("workspace")
        self.assertTrue(any("git push" in c for c in cmds), f"missing git push in {cmds!r}")

    def test_workspace_session_routes_sending_and_writes_through_host_approval_mediator(self):
        import sys
        ws_root = str(Path(__file__).resolve().parents[1] / "packages" / "workspace")
        if ws_root not in sys.path:
            sys.path.insert(0, ws_root)
        from harness_workspace.session import WorkspaceSession

        class _FakeEnv:
            def __init__(self):
                self.calls = []

            def call(self, method, **kwargs):
                self.calls.append((method, kwargs))
                return {"executed": True, "state": {"step": 2}, "result": {"status": "exited", "exit_code": 0}}

        sess = object.__new__(WorkspaceSession)
        sess.state = {"step": 1}
        sess.episode_id = "ep-1"
        sess.env = _FakeEnv()
        sess.sending = ["git push*"]
        sess.granted = set()
        sess._host_approval = True

        seen = []
        # 1. Declined git push -> refused, NEVER reaches env.call("tick", ...)
        sess._approve_action = lambda req: (seen.append(req), (False, "owner declined push"))[1]
        res = sess._tick({"type": "run", "command": ["git", "push", "origin", "main"], "cwd": "."}, action_id="a1")
        self.assertIs(res["executed"], False)
        self.assertEqual(res["result"]["error"], "approval_required")
        self.assertIn("owner declined push", res["result"]["message"])
        self.assertEqual(sess.env.calls, [])
        self.assertEqual(seen[-1]["input"]["command"], "git push origin main")

        # 2. Refused write in learn mode -> refused, NEVER reaches env.call("tick", ...)
        sess._approve_action = lambda req: (seen.append(req), (False, "place is in learn mode"))[1]
        res_w = sess._tick({"type": "write", "path": "calc.py", "text": "x=1"}, action_id="a2")
        self.assertIs(res_w["executed"], False)
        self.assertEqual(res_w["result"]["error"], "approval_required")
        self.assertEqual(sess.env.calls, [])

        # 3. Approved git push -> reaches env.call("tick", ...)
        sess._approve_action = lambda req: (seen.append(req), (True, "approved"))[1]
        res_ok = sess._tick({"type": "run", "command": ["git", "push", "origin", "main"], "cwd": "."}, action_id="a3")
        self.assertIs(res_ok["executed"], True)
        self.assertEqual(len(sess.env.calls), 1)

    def test_record_wake_trace_classifies_introspective_silent_done_for_policy_compiler(self):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        work = Path(self._tmp.name) / "demo"
        work.mkdir()
        life = Life(Identity("default"), model=lambda: None)
        life.start()
        try:
            row = life.project(str(work))
            pid = row["id"]
            cid = f"place-{pid}"
            if cid not in life.chats.ids():
                cid = life.chats.new("demo", place=pid)["id"]
            job = SimpleNamespace(data={"node": "unhandled_world"})
            ev = {"kind": "folder.changed", "scope": "world", "place": pid, "addressed": False}

            # 3 silent wakes, including one that calls life.remember() + life.end_turn_silent()
            for i in range(3):
                t0 = life.clock()
                if i == 2:
                    life.chats.record(cid, "action", verb="python", args={"code": "life.remember('k','v')"})
                    life.chats.record(cid, "action", verb="remember", args={"key": "k"})
                life.chats.record(cid, "done", note="benign temp churn")
                life._record_wake_trace(cid, job, [ev], None, t0)

            traces = life.compiler.trace.read()
            self.assertEqual(len(traces), 3)
            self.assertTrue(all(t["decision"] == "silent_done" for t in traces), f"traces={traces!r}")
            distilled = life.compiler.distill()
            self.assertTrue(distilled["compiled"], f"expected compiled silent node, got {distilled!r}")
        finally:
            life.close()

    def test_api_native_tools_and_acp_share_prompt_and_core_pack_ssot(self):
        from harness.paths import ROOT
        from harness.runtime.decision.prompts import assemble_prompt, features_for
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        # 1. Core prompt pack adapts cleanly to native_tools vs legacy text mode
        core_dir = ROOT / "prompts" / "core"
        native_feats = features_for({}, embodiment="none", main={"backend": "openrouter", "model": "deepseek/deepseek-v4.1-flash"})
        text_feats = features_for({}, embodiment="none", main={"backend": "openrouter", "model": "deepseek/deepseek-v4.1-flash", "tool_calling": "text"})
        self.assertIn("native_tools", native_feats)
        self.assertNotIn("native_tools", text_feats)

        native_prompt = assemble_prompt(core_dir, [], features=native_feats, embodiment="none")
        text_prompt = assemble_prompt(core_dir, [], features=text_feats, embodiment="none")
        self.assertNotIn("<python>", native_prompt)
        self.assertNotIn("never an XML tag or a native tool call", native_prompt)
        self.assertIn("python(code=...)", native_prompt)
        self.assertIn("answer_program(answer=...)", native_prompt)
        self.assertIn("<python>", text_prompt)

        # 2. Resident Session with native tools uses WAKE_NATIVE + zero <python>/<done> XML tags
        class _NativeProbeChat(_ScriptedTurnChat):
            uses_native_tools = True

            def complete(self, system, messages, **options):
                self.calls.append({
                    "system": system,
                    "messages": json.loads(json.dumps(messages, default=str)),
                    "tools": options.get("tools"),
                })
                return SimpleNamespace(
                    text="All set.",
                    reasoning="",
                    reasoning_details=[],
                    tool_calls=[],
                    usage={"input_tokens": 20, "output_tokens": 5, "cost_usd": 0.0, "finish_reason": "stop"},
                    response_id=None,
                    seconds=0.01,
                )

        chat = _NativeProbeChat([])
        life = Life(Identity("default"), model=lambda *a, **k: chat, orient_on_start=False)
        life.start()
        try:
            session = life._session("main")
            session.chat = chat
            ans = session.wake("Wake check.", events=())
            self.assertIsNone(ans)
            self.assertEqual(len(chat.calls), 1)
            sys_text = chat.calls[0]["system"]
            msg_dump = json.dumps(chat.calls[0]["messages"], ensure_ascii=False)
            self.assertNotIn("<python>", sys_text)
            self.assertNotIn("<done>", sys_text)
            self.assertNotIn("<python>", msg_dump)
            self.assertNotIn("<done>", msg_dump)
            self.assertIn("life__intend", msg_dump)
            self.assertIn("end_turn_silent", sys_text)
        finally:
            life.close()


if __name__ == "__main__":
    unittest.main()
