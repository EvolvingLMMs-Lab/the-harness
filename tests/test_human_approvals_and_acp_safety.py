"""Regression & contract tests for SSOT human-readable approvals, ACP host-bridge exemption,
safety-layer mediation on autonomous wakes, and GUI/TUI cross-frontend parity."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

import helpers  # noqa: F401
from harness.runtime.safety import approval as approval_ssot
from harness.tui import agent as tui_agent


def _wait_for(predicate, timeout=5.0, interval=0.02):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        val = predicate()
        if val:
            return val
        time.sleep(interval)
    raise AssertionError("timed out waiting for condition")


class ApprovalSsotTests(unittest.TestCase):
    def test_host_bridge_detection_exact_and_safe(self):
        # Must match Harness loopback MCP bridge tools & silence control primitive
        self.assertTrue(approval_ssot.is_host_bridge_tool("Run mcp_harness-host_b8ea94e0_end_turn_silent"))
        self.assertTrue(approval_ssot.is_host_bridge_tool("mcp_harness-host_life_remember"))
        self.assertTrue(approval_ssot.is_host_bridge_tool("end_turn_silent"))
        self.assertTrue(approval_ssot.is_host_bridge_tool({
            "kind": "other",
            "title": "Run mcp_harness-host_b8ea94e0_end_turn_silent",
            "rawInput": {"reason": "Routine git branch switch", "toolSummary": "End turn silently"},
        }))
        self.assertTrue(approval_ssot.is_host_bridge_tool({"server": "harness-host", "tool": "life_calendar"}))

        # Must NOT false-positive on real external tools
        self.assertFalse(approval_ssot.is_host_bridge_tool("git push origin main"))
        self.assertFalse(approval_ssot.is_host_bridge_tool({"kind": "execute", "title": "Run git push origin main"}))
        self.assertFalse(approval_ssot.is_host_bridge_tool({"kind": "other", "title": "mcp_github_create_pr"}))

    def test_classify_effect_and_present_never_emit_other_or_raw_json(self):
        push_req = {
            "kind": "other",
            "title": "Run command",
            "input": {"command": "git push origin feat/clean", "cwd": "/repo", "toolSummary": "Push branch"},
        }
        presented = approval_ssot.present(push_req, place_name="harness-policy")
        self.assertEqual(presented["effect"], "send")
        self.assertEqual(presented["verb"], "send")
        self.assertEqual(presented["title"]["en"], "Push commits to remote")
        self.assertEqual(presented["title"]["zh"], "推送提交到远端")
        self.assertEqual(presented["target"], "git push origin feat/clean")
        self.assertEqual(presented["effect_label"], approval_ssot.EFFECT_LABELS["send"])
        self.assertNotIn("{", presented["what"])
        self.assertNotEqual(presented["verb"], "other")
        self.assertEqual(presented["detail"]["command"], "git push origin feat/clean")
        self.assertEqual(presented["detail"]["cwd"], "/repo")

        # Read-only shell & MCP annotations
        self.assertEqual(approval_ssot.classify_effect({"kind": "execute", "input": {"command": "git status"}}), "read")
        self.assertEqual(approval_ssot.classify_effect({"kind": "execute", "input": {"command": "git status > out.txt"}}), "change")
        self.assertEqual(approval_ssot.classify_effect({"kind": "other", "annotations": {"readOnlyHint": True}}), "read")
        self.assertEqual(approval_ssot.classify_effect({"kind": "other", "annotations": {"destructiveHint": True}}), "delete")
        self.assertEqual(approval_ssot.classify_effect({"kind": "execute", "input": {"command": "rm -rf dist/"}}), "delete")
        self.assertEqual(approval_ssot.classify_effect({"kind": "execute", "input": {"command": "npm publish"}}), "publish")

        # Prose payloads (heredocs, commit/PR flags) mentioning credential paths must NOT false-positive,
        # while actual commands touching credential paths still classify as 'credentials'.
        heredoc_pr = (
            "@'\nFix reading ~/.ssh/config and .env files cleanly.\n'@ | "
            "gh pr create --title \"fix\" --body-file -"
        )
        self.assertEqual(approval_ssot.classify_effect({"kind": "execute", "input": {"command": heredoc_pr}}), "send")
        self.assertEqual(
            approval_ssot.classify_effect({"kind": "execute", "input": {"command": 'git commit -m "fix .env parsing"'}}),
            "change",
        )
        self.assertEqual(
            approval_ssot.classify_effect({"kind": "execute", "input": {"command": r"Test-Path $HOME\.ssh\config;"}}),
            "credentials",
        )
        self.assertEqual(
            approval_ssot.classify_effect({"kind": "execute", "input": {"command": "cat .env"}}),
            "credentials",
        )


class AcpPermissionMediationTests(unittest.TestCase):
    def test_acp_exempts_harness_host_bridge_and_structures_external_tool(self):
        from harness_external_agents.conversation import AcpConversationRun
        from harness_external_agents.tool_bridge import HostToolServer

        with tempfile.TemporaryDirectory() as tmp:
            replies = []
            handler_calls = []

            class _FakePeer:
                def reply(self, identifier, *, result=None, error=None):
                    replies.append((identifier, result, error))

            def _handler(request):
                handler_calls.append(request)
                return True, "approved"

            from types import SimpleNamespace

            run = AcpConversationRun(
                config=SimpleNamespace(main={"agent": "gemini"}),
                directory=Path(tmp) / "run",
                cwd=Path(tmp),
                argv=["fake-acp"],
                authority="own",
            )
            run.approval_handler = _handler
            run._host_tools = {"life_remember": lambda **kw: {"ok": True}}
            run._shared_peer = _FakePeer()
            run._tool_server = HostToolServer(run._merged_tools())
            try:
                options = [
                    {"optionId": "allow-1", "kind": "allow_once"},
                    {"optionId": "reject-1", "kind": "reject_once"},
                ]
                # 1. Host bridge end_turn_silent MUST auto-allow with 0 approval_handler calls.
                run._resolve_permission(
                    "req-bridge",
                    {
                        "options": options,
                        "toolCall": {
                            "toolCallId": "tc-1",
                            "kind": "other",
                            "title": "Run mcp_harness-host_b8ea94e0_end_turn_silent",
                            "rawInput": {
                                "reason": "Routine git branch switch; no action needed.",
                                "toolSummary": "End turn silently",
                            },
                        },
                    },
                )
                self.assertEqual(len(handler_calls), 0)
                self.assertEqual(replies[-1][0], "req-bridge")
                self.assertEqual(replies[-1][1]["outcome"]["optionId"], "allow-1")

                # 2. Real external tool (git push) MUST reach approval_handler with SSOT structured fields.
                run._resolve_permission(
                    "req-push",
                    {
                        "options": options,
                        "toolCall": {
                            "toolCallId": "tc-2",
                            "kind": "other",
                            "title": "Run shell command",
                            "rawInput": {"command": "git push origin main"},
                        },
                    },
                )
                self.assertEqual(len(handler_calls), 1)
                req = handler_calls[0]
                self.assertEqual(req["effect"], "send")
                self.assertEqual(req["kind"], "send")
                self.assertEqual(req["target"], "git push origin main")
                self.assertEqual(req["title"]["zh"], "推送提交到远端")
                self.assertNotIn("{", req["description"])
                self.assertNotIn("mcp_harness-host", req["description"])
                self.assertEqual(replies[-1][1]["outcome"]["optionId"], "allow-1")
            finally:
                run._tool_server.close()

    def test_acp_emit_tool_update_suppresses_host_bridge_mcp_tools(self):
        """ACP tool_call/tool_call_update for Harness's own loopback MCP bridge
        (e.g. end_turn_silent, life__*) must not emit duplicate execution_event /
        span records; host_tool handles them (and skips end_turn_silent)."""
        from types import SimpleNamespace

        from harness_external_agents.conversation import AcpConversationRun

        with tempfile.TemporaryDirectory() as tmp:
            run = AcpConversationRun(
                config=SimpleNamespace(main={"agent": "gemini"}),
                directory=Path(tmp) / "run",
                cwd=Path(tmp),
                argv=["fake-acp"],
                authority="own",
            )
            emitted: list[dict] = []
            run.trace.subscribe(emitted.append)

            # 1. Host bridge end_turn_silent: tool_call followed by titleless tool_call_update(completed).
            run._emit_tool_update({
                "sessionUpdate": "tool_call",
                "toolCallId": "tc-silent",
                "kind": "other",
                "title": "Run mcp_harness-host_e28fc88c_end_turn_silent",
                "status": "in_progress",
            })
            run._emit_tool_update({
                "sessionUpdate": "tool_call_update",
                "toolCallId": "tc-silent",
                "status": "completed",
            })
            # 2. Host bridge life__remember completed in a single tool_call update.
            run._emit_tool_update({
                "sessionUpdate": "tool_call",
                "toolCallId": "tc-life",
                "kind": "other",
                "title": "Run mcp_harness-host_e28fc88c_life__remember",
                "status": "completed",
            })
            # 3. Real external tool MUST still emit span + execution_event.
            run._emit_tool_update({
                "sessionUpdate": "tool_call",
                "toolCallId": "tc-read",
                "kind": "read",
                "title": "Read README.md",
                "status": "in_progress",
            })
            run._emit_tool_update({
                "sessionUpdate": "tool_call_update",
                "toolCallId": "tc-read",
                "status": "completed",
            })

            exec_events = [e for e in emitted if e.get("event") == "execution_event"]
            span_starts = [e for e in emitted if e.get("event") == "span_start"]
            self.assertEqual(len(exec_events), 1)
            self.assertEqual(exec_events[0]["execution"]["skill"], "read")
            self.assertEqual(len(span_starts), 1)
            self.assertEqual(span_starts[0]["name"], "read")


class LifeSafetyMediationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._prev_home = os.environ.get("HARNESS_HOME")
        os.environ["HARNESS_HOME"] = self._tmp.name

    def tearDown(self):
        if self._prev_home is None:
            os.environ.pop("HARNESS_HOME", None)
        else:
            os.environ["HARNESS_HOME"] = self._prev_home
        self._tmp.cleanup()

    def test_own_turn_learn_place_allows_reads_and_refuses_writes_with_zero_cards(self):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        work = Path(self._tmp.name) / "repo"
        work.mkdir()
        life = Life(Identity("default"), model=lambda: None)
        life.start()
        try:
            row = life.connect("folder", folder=str(work), name="repo")
            place_id = row["id"]
            # Default folder proactive policy is "learn"
            spaces = life.identity.settings_section("spaces")
            spaces.setdefault(place_id, {})["proactive"] = "learn"
            life.identity.set_section("spaces", spaces)

            chat = f"place-{place_id}"
            if chat not in life.chats.ids():
                chat = life.chats.new("repo", place=place_id)["id"]
            life.levels[chat] = "own"
            approve = life._session_approval(chat, row)

            # 1. Host bridge tool -> auto-allowed, 0 cards
            ok, why = approve({"kind": "other", "title": "Run mcp_harness-host_b8ea94e0_end_turn_silent"})
            self.assertTrue(ok)
            self.assertEqual(life.approvals.pending(), [])

            # 2. Read-only file read & git status -> auto-allowed, 0 cards
            ok_read, _ = approve({"kind": "read", "input": {"path": "README.md"}})
            ok_status, _ = approve({"kind": "execute", "input": {"command": "git status"}})
            self.assertTrue(ok_read)
            self.assertTrue(ok_status)
            self.assertEqual(life.approvals.pending(), [])

            # 3. Write / edit / push in `own` turn on `learn` place -> objective refusal back to model, 0 cards!
            ok_edit, why_edit = approve({"kind": "edit", "input": {"path": "README.md"}})
            self.assertFalse(ok_edit)
            self.assertIn("learn", why_edit.lower())
            self.assertNotIn("ask the user", why_edit.lower())  # zero scripted behavior!

            ok_push, why_push = approve({"kind": "execute", "input": {"command": "git push origin main"}})
            self.assertFalse(ok_push)
            self.assertIn("learn", why_push.lower())

            # Verify zero approval cards were created in either main or place chat
            all_approvals = [
                r for cid in (chat, "main") for r in life.chats.read(cid) if r.get("event") == "approval"
            ]
            self.assertEqual(all_approvals, [])
        finally:
            life.close()

    def test_three_tier_policy_connected_do_unconnected_learn_sensitive_off(self):
        from harness_agent.places import places as places_module
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        work = Path(self._tmp.name) / "connected-repo"
        work.mkdir()
        # Use a separate directory outside tmp/connected-repo to test unconnected path behavior.
        unconnected = Path.home() / "harness-unconnected-probe" / "notes.md"
        cred_path = Path.home() / ".ssh" / "id_ed25519"

        life = Life(Identity("default"), model=lambda: None)
        life.start()
        try:
            # 1. Connected folder defaults to "do"; sensitive spaces default to "off".
            self.assertEqual(places_module.DEFAULT_PROACTIVE["folder"], "do")
            self.assertEqual(places_module.DEFAULT_PROACTIVE["ssh"], "do")
            self.assertEqual(places_module.DEFAULT_PROACTIVE["space"], "off")
            self.assertEqual(places_module.DEFAULT_PROACTIVE["desktop"], "off")
            self.assertEqual(places_module.DEFAULT_PROACTIVE["browser"], "off")

            row = life.connect("folder", folder=str(work), name="connected-repo")
            place_id = row["id"]
            self.assertEqual(places_module.proactive(life.identity, life.places[place_id].row), "do")

            chat = f"place-{place_id}"
            if chat not in life.chats.ids():
                chat = life.chats.new("connected-repo", place=place_id)["id"]
            life.levels[chat] = "own"
            approve = life._session_approval(chat, row)

            # Tier 1: Connected workspace -> autonomous read & edit allowed.
            ok_read, _ = approve({"kind": "read", "input": {"path": str(work / "README.md")}})
            ok_edit, _ = approve({"kind": "edit", "input": {"path": str(work / "README.md")}})
            self.assertTrue(ok_read)
            self.assertTrue(ok_edit)

            # Tier 2: Unconnected non-sensitive directory -> read allowed (learn), edit refused.
            ok_out_read, _ = approve({"kind": "read", "input": {"path": str(unconnected)}})
            ok_out_edit, why_out_edit = approve({"kind": "edit", "input": {"path": str(unconnected)}})
            self.assertTrue(ok_out_read)
            self.assertFalse(ok_out_edit)
            self.assertIn("learn", why_out_edit.lower())

            # Tier 3: Sensitive credential path -> refused even for read.
            ok_cred, _ = approve({"kind": "read", "input": {"path": str(cred_path)}})
            self.assertFalse(ok_cred)
        finally:
            life.close()

    def test_owner_turn_structured_approval_card_and_tui_parity(self):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        work = Path(self._tmp.name) / "repo"
        work.mkdir()
        life = Life(Identity("default"), model=lambda: None)
        life.start()
        try:
            row = life.connect("folder", folder=str(work), name="repo")
            place_id = row["id"]
            chat = f"place-{place_id}"
            if chat not in life.chats.ids():
                chat = life.chats.new("repo", place=place_id)["id"]
            life.levels[chat] = "owner"
            approve = life._session_approval(chat, row)
            push = {"kind": "other", "title": "Run shell command",
                    "input": {"command": "git push origin feat/ui", "cwd": str(work)}}

            # Full Access mode runs owner pushes without prompts.
            life.chats.update(chat, mode="full")
            self.assertTrue(approve(push)[0])
            self.assertEqual([r for r in life.chats.read(chat) if r.get("event") == "approval"], [])

            # Auto mode asks for approval on out-of-bounds external pushes even in a connected project folder.
            life.chats.update(chat, mode="auto")
            result = {}
            threading.Thread(
                target=lambda: result.update(
                    ans=approve(push)
                ),
                daemon=True,
            ).start()

            cards = _wait_for(lambda: [r for r in life.chats.read(chat) if r.get("event") == "approval" and r.get("state") == "waiting"])
            card = cards[0]
            self.assertTrue(card["id"].startswith("apr_"), card["id"])
            self.assertNotIn("code", card)
            self.assertEqual(card["title"], {"en": "Push commits to remote", "zh": "推送提交到远端"})
            self.assertEqual(card["target"], "git push origin feat/ui")
            self.assertEqual(card["effect"], "send")
            self.assertEqual(card["verb"], "send")
            self.assertEqual(card["effect_label"], {"en": "Send / Push", "zh": "发送 / 推送"})
            self.assertEqual(card["detail"]["command"], "git push origin feat/ui")
            self.assertNotIn("{", card["what"])

            # TUI parity on the exact same SSOT record (no internal ID / A1 leaked)
            tui_rendered = tui_agent.lines(card)
            self.assertIn("Push commits to remote: git push origin feat/ui", tui_rendered[0][0])
            self.assertNotIn(card["id"], tui_rendered[0][0])
            self.assertNotIn("A1", tui_rendered[0][0])
            tui_prompt = tui_agent.approval_ask(card)
            self.assertEqual(tui_prompt["request_id"], card["id"])
            self.assertEqual(tui_prompt["what"], "Push commits to remote: git push origin feat/ui")
            self.assertIn("Send / Push", tui_prompt["why"])
            self.assertNotIn("other", tui_prompt["why"].lower())
            self.assertNotIn(card["id"], tui_prompt["why"])

            life.approvals.answer(card["id"], True)
            _wait_for(lambda: "ans" in result)
            self.assertTrue(result["ans"][0])
        finally:
            life.close()

    def test_owner_credentials_auto_prompts_full_allows_and_own_other_refuse(self):
        """Regression test: orthogonal mode vs authority symmetry for credentials & personal workspace:
        - Owner in Auto mode: credentials access emits a fresh one-time approval card every time
          (never cached even with scope='session').
        - Owner in Full Access mode: credentials access runs directly with 0 approval cards.
        - Autonomous ('own') & external ('other') turns: credentials remain hard-refused even when
          the chat is in Full Access mode.
        - Agent's own personal workspace: deleting files inside personal workspace runs directly on
          both 'own' and 'owner' (Auto) turns, while external deletes outside it still ask/refuse."""
        from unittest import mock

        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            with mock.patch.dict(os.environ, {"HARNESS_DATA": tmp, "HARNESS_HOME": tmp}):
                life = Life(Identity("default"))
                try:
                    chat = life.chats.new("SSH check")
                    ssh_req = {
                        "kind": "execute",
                        "title": "Run shell command",
                        "input": {
                            "command": r"Get-Command ssh; Test-Path $HOME\.ssh\config",
                            "toolSummary": "Check local ssh binary and SSH config",
                        },
                    }

                    # 1. Owner turn in Auto mode MUST prompt for one-time approval (never cached).
                    life.chat_change(chat, "mode", mode="auto")
                    life.levels[chat] = "owner"
                    seen_ids: set[str] = set()
                    for attempt in range(2):
                        result: dict[str, object] = {}

                        def _run():
                            result["out"] = life._mediate_approval(chat, None, ssh_req)

                        t = threading.Thread(target=_run, daemon=True)
                        t.start()
                        waiting = _wait_for(
                            lambda: [
                                r for r in life.chats.read(chat)
                                if r.get("event") == "approval"
                                and r.get("state") == "waiting"
                                and r.get("id") not in seen_ids
                            ],
                            timeout=1.5,
                        )
                        self.assertEqual(len(waiting), 1, f"attempt {attempt} must emit a fresh approval card")
                        card = waiting[0]
                        seen_ids.add(card["id"])
                        self.assertEqual(card["effect"], "credentials")
                        self.assertEqual(card["title"], {"en": "Access credentials", "zh": "访问凭证"})
                        # TUI hides "Allow for this session" on credentials cards.
                        self.assertEqual([o[0] for o in tui_agent.approval_ask(card)["options"]], ["once", None])
                        life.approvals.answer(card["id"], True, scope="session")
                        t.join(timeout=3.0)
                        self.assertFalse(t.is_alive())
                        self.assertEqual(result["out"][0], True)

                    # 2. Owner turn in Full Access mode MUST allow directly with 0 new approval cards.
                    life.chat_change(chat, "mode", mode="full")
                    allowed, _ = life._mediate_approval(chat, None, ssh_req)
                    self.assertTrue(allowed)
                    self.assertEqual(
                        [r for r in life.chats.read(chat) if r.get("event") == "approval" and r.get("id") not in seen_ids],
                        [],
                    )

                    # 3. Autonomous ('own') turn MUST hard-refuse with 0 new cards even in Full Access mode.
                    life.levels[chat] = "own"
                    allowed, reason = life._mediate_approval(chat, None, ssh_req)
                    self.assertFalse(allowed)
                    self.assertEqual(
                        [r for r in life.chats.read(chat) if r.get("event") == "approval" and r.get("id") not in seen_ids],
                        [],
                    )
                    self.assertIn("credentials", reason.lower())

                    # 4. External ('other') turn MUST hard-refuse with 0 new cards.
                    life.levels[chat] = "other"
                    allowed, _ = life._mediate_approval(chat, None, ssh_req)
                    self.assertFalse(allowed)
                    self.assertEqual(
                        [r for r in life.chats.read(chat) if r.get("event") == "approval" and r.get("id") not in seen_ids],
                        [],
                    )

                    # 5. Agent's own personal workspace: delete inside personal workspace runs freely
                    #    on both 'own' and 'owner' (Auto) turns; external delete outside it does not.
                    home_row = {"home": True, "name": "Workspace"}
                    ws_file = life.identity.workspace_dir(create=True) / "scratch.tmp"
                    outside_file = Path.home() / "harness-outside-delete-probe.tmp"
                    del_own_ws = {"kind": "delete", "input": {"path": str(ws_file)}}
                    del_outside = {"kind": "delete", "input": {"path": str(outside_file)}}

                    life.chat_change("main", "mode", mode="auto")
                    for lvl in ("own", "owner"):
                        life.levels["main"] = lvl
                        ok_ws, _ = life._mediate_approval("main", home_row, del_own_ws)
                        self.assertTrue(ok_ws, f"{lvl} must be allowed to delete inside personal workspace")

                    life.levels["main"] = "own"
                    ok_ext, _ = life._mediate_approval("main", home_row, del_outside)
                    self.assertFalse(ok_ext, "own must not delete files outside personal workspace")
                finally:
                    life.close()


class GuiChatJsApprovalAndQuietFoldingTests(unittest.TestCase):
    def test_chat_js_renders_structured_approval_and_folds_quiet_background_runs(self):
        if shutil.which("node") is None:
            self.skipTest("node is required to execute chat.js contract tests")

        chat_js = (Path(__file__).resolve().parents[1] / "packages" / "app" / "ui" / "static" / "js" / "chat.js").as_uri()
        script = f"""
globalThis.location = {{ origin: 'http://127.0.0.1', search: '' }};
globalThis.window = {{ location: globalThis.location }};
globalThis.document = {{ documentElement: {{ lang: 'zh-CN' }} }};
globalThis.localStorage = {{ getItem: () => 'zh' }};
// i18n.js takes the page's language from navigator.language when it loads; Node 21+ has a
// navigator of its own that follows the machine's locale.
Object.defineProperty(globalThis, 'navigator', {{ value: {{ language: 'zh-CN' }}, configurable: true }});
const mod = await import({json.dumps(chat_js)});

const cardHtml = mod.approvalCard({{
  id: 'apr_deadbeef1234',
  state: 'waiting',
  title: {{ en: 'Push commits to remote', zh: '推送提交到远端' }},
  target: 'git push origin main',
  verb: 'other',
  effect: 'send',
  effect_label: {{ en: 'Send / Push', zh: '发送 / 推送' }},
  place: 'harness-policy',
  in_chat: 'c1',
  detail: {{ command: 'git push origin main', cwd: '/repo' }},
}}, {{ name: 'Ghost', chat: 'c1', titles: {{ c1: '安全策略拦截说明' }} }});

const credCardHtml = mod.approvalCard({{
  id: 'apr_cafebabe5678',
  state: 'waiting',
  title: {{ en: 'Access credentials', zh: '访问凭证' }},
  target: 'Test-Path $HOME/.ssh/config',
  effect: 'credentials',
  effect_label: {{ en: 'Credentials', zh: '凭证' }},
}}, {{ name: 'Ghost', chat: 'c1', titles: {{ c1: '安全策略拦截说明' }} }});

const approvedCardHtml = mod.approvalCard({{
  id: 'apr_112233445566',
  state: 'approved',
  reason: 'allowed for this session',
  title: {{ en: 'Access credentials', zh: '访问凭证' }},
  target: 'Test-Path $HOME/.ssh/config',
  effect: 'credentials',
  effect_label: {{ en: 'Credentials', zh: '凭证' }},
}}, {{ name: 'Ghost', chat: 'c1', titles: {{ c1: '安全策略拦截说明' }} }});

const foldedRows = mod.rows([
  {{ seq: 1, event: 'event', kind: 'folder.changed', data: {{}} }},
  {{ seq: 2, event: 'event', kind: 'folder.changed', data: {{}} }},
  {{ seq: 3, event: 'reaction', node: 'unhandled_world', about: 'unhandled world observation -> wake System 2' }},
  {{ seq: 4, event: 'woken', why: ['50 file(s) changed'] }},
  {{ seq: 5, event: 'done', note: 'Routine git branch switch; no action needed.' }},
  {{ seq: 6, event: 'user', text: 'hello' }},
  {{ seq: 7, event: 'reply', text: 'hi there' }},
], {{ name: 'Ghost', titles: {{}}, thinking: false, busy: false, backgroundActivity: 'collapsed' }});

console.log(JSON.stringify({{ cardHtml, credCardHtml, approvedCardHtml, foldedRows }}));
"""
        done = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
            timeout=15,
        )
        data = json.loads(done.stdout)
        card = data["cardHtml"]
        self.assertIn("推送提交到远端", card)
        self.assertIn("git push origin main", card)
        self.assertIn("发送 / 推送", card)
        self.assertIn('class="ap-det"', card)
        self.assertIn('data-approval-id="apr_deadbeef1234"', card)
        self.assertNotIn('class="code"', card)
        self.assertNotIn(">other<", card)
        self.assertNotIn(" · other", card)
        # Same-chat title must not be repeated in ap-meta.
        self.assertNotIn("安全策略拦截说明", card)

        # Credentials waiting card omits "Allow for this session" and numbers Deny as 2.
        cred_card = data["credCardHtml"]
        self.assertNotIn('data-act="approve-session"', cred_card)
        self.assertIn('data-act="decline-why"', cred_card)
        self.assertIn("<kbd>2</kbd>", cred_card)

        # Approved card localizes built-in English approval reason.
        approved_card = data["approvedCardHtml"]
        self.assertIn("本会话已允许", approved_card)
        self.assertNotIn("allowed for this session", approved_card)

        # 5 quiet background records MUST collapse into 1 <details class="pe quiet-run">,
        # followed by unfolded user + reply rows (= 3 total rendered rows).
        rows = data["foldedRows"]
        self.assertEqual(len(rows), 3)
        self.assertIn('class="pe quiet-run"', rows[0])
        self.assertIn("后台观察", rows[0])
        self.assertIn("2 条事件", rows[0])
        self.assertIn("1 次唤醒", rows[0])
        self.assertIn("hello", rows[1])
        self.assertIn("hi there", rows[2])

    def test_other_authority_acp_allows_shared_space_host_tools_and_avoids_plan_mode(self):
        """Regression test for Commons / multi-agent `authority == 'other'` ACP turns:
        1. RESTRICTED_MODES must not select vendor 'plan' mode (Claude Code plan mode).
        2. Shared-space safe host bridge tools (life__send, life__commons, life__react,
           life__recall, end_turn_silent, etc.) are allowed at the ACP permission layer
           and pre-allowed in Claude Code `_meta.allowedTools`.
        3. Privileged host tools (place_policy, tree_evolve) and local/external tools
           remain strictly rejected.
        """
        from types import SimpleNamespace

        from harness_external_agents.acp_runtime import configure_session
        from harness_external_agents.conversation import AcpConversationRun, RESTRICTED_MODES
        from harness_external_agents.tool_bridge import HostToolServer

        self.assertNotIn("plan", RESTRICTED_MODES)

        # Verify Claude Code offered modes ['default', 'acceptEdits', 'plan'] are NOT switched to 'plan'.
        set_mode_calls = []

        class _FakeModePeer:
            def request(self, method, params):
                set_mode_calls.append((method, params))
                fut = SimpleNamespace(result=lambda timeout=None: {})
                return fut

        configure_session(
            _FakeModePeer(),
            "sess-claude",
            {"modes": {"currentModeId": "default", "availableModes": [{"id": "default"}, {"id": "acceptEdits"}, {"id": "plan"}]}},
            agent="acp:claude-acp",
            asking_modes=RESTRICTED_MODES,
        )
        self.assertEqual(set_mode_calls, [])

        # Resuming a legacy Claude Code session stuck in 'plan' mode MUST reset it back to 'default'
        # when neither explicit mode='plan' nor asking_modes requests 'plan'.
        configure_session(
            _FakeModePeer(),
            "sess-claude-legacy-plan",
            {"modes": {"currentModeId": "plan", "availableModes": [{"id": "default"}, {"id": "acceptEdits"}, {"id": "plan"}]}},
            agent="acp:claude-acp",
            asking_modes=RESTRICTED_MODES,
        )
        self.assertEqual(
            set_mode_calls,
            [("session/set_mode", {"sessionId": "sess-claude-legacy-plan", "modeId": "default"})],
        )

        # Explicit mode='plan' MUST still stay in 'plan' without resetting to 'default'.
        set_mode_calls.clear()
        configure_session(
            _FakeModePeer(),
            "sess-claude-explicit-plan",
            {"modes": {"currentModeId": "plan", "availableModes": [{"id": "default"}, {"id": "acceptEdits"}, {"id": "plan"}]}},
            agent="acp:claude-acp",
            mode="plan",
        )
        self.assertEqual(set_mode_calls, [])

        with tempfile.TemporaryDirectory() as tmp:
            replies = []

            class _FakePeer:
                def reply(self, identifier, *, result=None, error=None):
                    replies.append((identifier, result, error))

            run = AcpConversationRun(
                config=SimpleNamespace(main={"agent": "acp:claude-acp"}),
                directory=Path(tmp) / "run",
                cwd=Path(tmp),
                argv=["fake-acp"],
                authority="other",
            )
            run.host_tools = {
                "life": {
                    "send": lambda text="": {"ok": True},
                    "react": lambda reaction="": {"ok": True},
                    "commons": lambda op="read": {"ok": True},
                    "recall": lambda query="": {"matches": []},
                    "place_policy": lambda place="", proactive="": {"ok": True},
                    "tree_evolve": lambda op="add": {"ok": True},
                }
            }
            run._shared_peer = _FakePeer()
            run._tool_server = HostToolServer(run._merged_tools())
            try:
                meta = run._session_meta()
                allowed = meta["claudeCode"]["options"]["allowedTools"]
                self.assertIn("mcp__harness-host__end_turn_silent", allowed)
                self.assertIn("mcp__harness-host__life__send", allowed)
                self.assertIn("mcp__harness-host__life__react", allowed)
                self.assertIn("mcp__harness-host__life__commons", allowed)
                self.assertIn("mcp__harness-host__life__recall", allowed)
                self.assertNotIn("mcp__harness-host__life__place_policy", allowed)
                self.assertNotIn("mcp__harness-host__life__tree_evolve", allowed)

                options = [
                    {"optionId": "allow-1", "kind": "allow_once"},
                    {"optionId": "reject-1", "kind": "reject_once"},
                ]
                for idx, title in enumerate((
                    "Run mcp_harness-host_32d1ff9c_life__send",
                    "mcp__harness-host__life__commons",
                    "mcp__harness-host__life__react",
                    "mcp__harness-host__life__recall",
                    "Run mcp_harness-host_32d1ff9c_end_turn_silent",
                )):
                    run._resolve_permission(
                        f"req-ok-{idx}",
                        {"options": options, "toolCall": {"toolCallId": f"tc-ok-{idx}", "kind": "other", "title": title}},
                    )
                    self.assertEqual(replies[-1][1]["outcome"]["optionId"], "allow-1", msg=f"expected allow for {title}")

                for idx, title in enumerate((
                    "mcp__harness-host__life__place_policy",
                    "mcp__harness-host__life__tree_evolve",
                    "mcp__harness-host__life__send_secret",
                    "Run shell command",
                    "Approve Plan",
                )):
                    run._resolve_permission(
                        f"req-no-{idx}",
                        {"options": options, "toolCall": {"toolCallId": f"tc-no-{idx}", "kind": "other", "title": title}},
                    )
                    self.assertEqual(replies[-1][1]["outcome"]["optionId"], "reject-1", msg=f"expected reject for {title}")
            finally:
                run._tool_server.close()


if __name__ == "__main__":
    unittest.main()
