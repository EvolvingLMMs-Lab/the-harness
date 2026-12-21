"""Tests for deterministic 0-LLM context enrichment in external IM channel approval prompts."""

import os
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace


class TestChannelApprovalContext(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_home = os.environ.get("HARNESS_HOME")
        self._old_data = os.environ.get("HARNESS_DATA")
        os.environ["HARNESS_HOME"] = self._tmp.name
        os.environ["HARNESS_DATA"] = self._tmp.name

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop("HARNESS_HOME", None)
        else:
            os.environ["HARNESS_HOME"] = self._old_home
        if self._old_data is None:
            os.environ.pop("HARNESS_DATA", None)
        else:
            os.environ["HARNESS_DATA"] = self._old_data
        self._tmp.cleanup()

    def test_format_channel_approval_includes_structured_context(self):
        from harness_agent.safety.approvals import format_channel_approval

        row = {
            "title": {"en": "Push commits to remote", "zh": "推送提交到远端"},
            "effect": "send",
            "effect_label": {"en": "Send / Push", "zh": "发送 / 推送"},
            "authority": "owner",
            "place": "the-harness",
            "policy_reason": "sending requires owner approval",
            "target": "git push origin feat/channel-approval-context",
            "detail": {
                "command": "git push origin feat/channel-approval-context",
                "cwd": "D:\\the-harness",
            },
        }
        text = format_channel_approval(
            "A7",
            row,
            identity_name="ZERO",
            chat_title="Fix PR #857 review comments",
            place_label="the-harness",
            recent_context="I'll push the updated ProcessTree tests to origin.",
        )
        lines = text.splitlines()
        self.assertEqual(lines[0], "[ZERO · A7] Push commits to remote (Send / Push)")
        self.assertIn("Chat: Fix PR #857 review comments (owner)", lines)
        self.assertIn("Context: I'll push the updated ProcessTree tests to origin.", lines)
        self.assertIn("Place: the-harness · D:\\the-harness", lines)
        self.assertIn("Reason: sending requires owner approval", lines)
        self.assertIn("Command: git push origin feat/channel-approval-context", lines)
        self.assertEqual(lines[-1], 'Reply "A7 approve" or "A7 reject".')

    def test_format_channel_approval_omits_empty_and_redundant_fields(self):
        from harness_agent.safety.approvals import format_channel_approval

        row = {
            "title": {"en": "Delete files or data"},
            "effect": "delete",
            "effect_label": {"en": "Delete"},
            "authority": "own",
            "policy_reason": "approve",
            "target": "Delete files or data",
        }
        text = format_channel_approval("A1", row)
        lines = text.splitlines()
        self.assertEqual(lines[0], "[A1] Delete files or data")
        self.assertIn("Chat: autonomous", lines)
        self.assertFalse(any(line.startswith("Context:") for line in lines))
        self.assertFalse(any(line.startswith("Place:") for line in lines))
        self.assertFalse(any(line.startswith("Reason:") for line in lines))
        self.assertFalse(any(line.startswith("Target:") for line in lines))
        self.assertEqual(lines[-1], 'Reply "A1 approve" or "A1 reject".')

    def test_format_channel_approval_scrubs_secrets_and_truncates_long_command(self):
        from harness_agent.safety.approvals import format_channel_approval

        secret_token = "sk-ant-api03-1234567890abcdefghijklmnopqrstuvwxyz1234567890"
        long_cmd = f"curl -H 'Authorization: Bearer {secret_token}' https://api.example.com/" + ("x" * 400)
        row = {
            "title": {"en": "Run command"},
            "effect": "send",
            "effect_label": {"en": "Send / Push"},
            "detail": {"command": long_cmd},
        }
        text = format_channel_approval(
            "A3",
            row,
            recent_context=f"Testing endpoint with token {secret_token} " + ("y" * 300),
        )
        self.assertNotIn(secret_token, text)
        cmd_line = next(line for line in text.splitlines() if line.startswith("Command:"))
        ctx_line = next(line for line in text.splitlines() if line.startswith("Context:"))
        self.assertTrue(cmd_line.endswith("…"))
        self.assertTrue(ctx_line.endswith("…"))
        self.assertLessEqual(len(cmd_line), len("Command: ") + 260)
        self.assertLessEqual(len(ctx_line), len("Context: ") + 160)

    def test_to_channel_collects_chat_place_and_recent_commentary_and_policy_reason(self):
        from harness_agent.memory.state import Identity
        from harness_agent.places.chats import Chats
        from harness_agent.safety.approvals import Approvals

        identity = Identity("zero")
        chats = Chats(identity)
        chat_id = chats.new("Deploy docs fix", title_source="user")
        chats.record(chat_id, "user", text="Please push the docs fix branch.")
        chats.record(chat_id, "commentary", text="Running git push to publish the docs fix.")

        sent = []
        feishu = SimpleNamespace(
            id="feishu",
            row={"owner": "ou_123", "name": "Feishu"},
            online=True,
            act=lambda verb, args, obj: sent.append((verb, args, obj)) or {"end": "done"},
        )
        repo_place = SimpleNamespace(id="repo1", row={"name": "the-harness"}, online=True)
        life = SimpleNamespace(
            identity=identity,
            chats=chats,
            places={"feishu": feishu, "repo1": repo_place},
            channel_kinds={"feishu": {"messages": {"send": "feishu.send"}}},
            clock=time.time,
            closing=threading.Event(),
            current={},
            levels={chat_id: "owner"},
            stopping=lambda _chat: None,
            tell=lambda *_args, **_kwargs: None,
        )
        approvals = Approvals(life)

        result = {}
        worker = threading.Thread(
            target=lambda: result.update(
                out=approvals.ask(
                    chat_id,
                    "Push commits to remote: git push origin docs-fix",
                    verb="send",
                    place="repo1",
                    effect="send",
                    title={"en": "Push commits to remote", "zh": "推送提交到远端"},
                    target="git push origin docs-fix",
                    effect_label={"en": "Send / Push", "zh": "发送 / 推送"},
                    detail={"command": "git push origin docs-fix", "cwd": "D:\\the-harness"},
                    policy_reason="sending requires owner approval",
                    timeout=30,
                )
            ),
            daemon=True,
        )
        worker.start()

        deadline = time.time() + 5.0
        while not sent and time.time() < deadline:
            time.sleep(0.02)
        self.assertTrue(sent, "expected approval message to be dispatched to feishu")

        verb, args, obj = sent[0]
        self.assertEqual((verb, obj), ("feishu.send", "private:ou_123"))
        body = args["text"]
        ch_code = approvals.pending()[0]["channel_code"]
        self.assertIn(f"[{identity.name} · {ch_code}] Push commits to remote (Send / Push)", body)
        self.assertIn("Chat: Deploy docs fix (owner)", body)
        self.assertIn("Context: Running git push to publish the docs fix.", body)
        self.assertIn("Place: the-harness · D:\\the-harness", body)
        self.assertIn("Reason: sending requires owner approval", body)
        self.assertIn("Command: git push origin docs-fix", body)
        self.assertIn(f'Reply "{ch_code} approve" or "{ch_code} reject".', body)

        approvals.answer(ch_code, True, by="feishu")
        worker.join(timeout=5.0)
        self.assertEqual(result["out"][0], "approved")

    def test_to_channel_legacy_string_payload_remains_compatible(self):
        from harness_agent.memory.state import Identity
        from harness_agent.places.chats import Chats
        from harness_agent.safety.approvals import Approvals

        sent = []
        channel = SimpleNamespace(
            id="qq",
            row={"owner": "555"},
            online=True,
            act=lambda verb, args, obj: sent.append((verb, args["text"], obj)) or {"end": "done"},
        )
        life = SimpleNamespace(
            places={"qq": channel},
            chats=Chats(Identity("default")),
            channel_kinds={"qq": {"messages": {"send": "qq.send"}}},
        )
        Approvals._to_channel(SimpleNamespace(life=life), 'A1 — send? Reply "A1 approve"')
        self.assertEqual(sent, [("qq.send", 'A1 — send? Reply "A1 approve"', "private:555")])

    def test_to_channel_prefers_send_card_when_supported_and_falls_back_on_failure(self):
        from harness_agent.memory.state import Identity
        from harness_agent.places.chats import Chats
        from harness_agent.safety.approvals import Approvals

        identity = Identity("zero")
        chats = Chats(identity)
        chat_id = chats.new("Cleanup build dir", title_source="user")
        chats.record(chat_id, "commentary", text="Removing stale build output.")

        feishu_vocab = {
            "verbs": {
                "feishu.send_card": {
                    "params": {
                        "type": "object",
                        "properties": {
                            "markdown": {"type": "string"},
                            "title": {"type": "string"},
                            "template": {"type": "string"},
                        },
                    }
                }
            }
        }

        # 1) Card-capable channel uses send_card directly with red header for delete
        calls = []
        feishu = SimpleNamespace(
            id="feishu",
            row={"owner": "ou_123", "name": "Feishu"},
            online=True,
            vocabulary=lambda: feishu_vocab,
            act=lambda verb, args, obj: calls.append((verb, args, obj)) or {"end": "done"},
        )
        life = SimpleNamespace(
            identity=identity,
            chats=chats,
            places={"feishu": feishu},
            channel_kinds={"feishu": {"messages": {"send": "feishu.send"}}},
            clock=time.time,
            closing=threading.Event(),
            current={},
            levels={chat_id: "owner"},
            stopping=lambda _chat: None,
            tell=lambda *_args, **_kwargs: None,
        )
        approvals = Approvals(life)
        row = {
            "id": "apr_card01",
            "chat": chat_id,
            "title": {"en": "Delete files or data"},
            "effect": "delete",
            "effect_label": {"en": "Delete"},
            "authority": "owner",
            "policy_reason": "deleting requires owner approval",
            "detail": {"command": "rm -rf build/", "cwd": "D:\\the-harness"},
            "state": "waiting",
        }
        approvals._to_channel(row, "Delete files or data: rm -rf build/")
        self.assertEqual(len(calls), 1)
        verb, args, obj = calls[0]
        self.assertEqual((verb, obj), ("feishu.send_card", "private:ou_123"))
        self.assertEqual(args["template"], "red")
        self.assertIn("Delete files or data", args["title"])
        self.assertIn("```sh\nrm -rf build/\n```", args["markdown"])
        self.assertIn("**Reason**: deleting requires owner approval", args["markdown"])

        # 2) Explicit refusal/failure on send_card cleanly falls back to plain-text send
        fallback_calls = []

        def act_fallback(verb, args, obj):
            fallback_calls.append((verb, args, obj))
            if verb == "feishu.send_card":
                return {"end": "refused", "reason": {"code": "feishu.invalid_card", "text": "bad card"}}
            return {"end": "done"}

        feishu_fb = SimpleNamespace(
            id="feishu",
            row={"owner": "ou_123"},
            online=True,
            vocabulary=lambda: feishu_vocab,
            act=act_fallback,
        )
        life.places = {"feishu": feishu_fb}
        row2 = dict(row, id="apr_card02")
        row2.pop("channel_code", None)
        approvals._to_channel(row2, "Delete files or data: rm -rf build/")
        self.assertEqual([c[0] for c in fallback_calls], ["feishu.send_card", "feishu.send"])
        self.assertIn("Command: rm -rf build/", fallback_calls[1][1]["text"])

        # 3) Uncertain ("unknown") delivery on send_card does NOT duplicate via plain-text send
        unknown_calls = []
        feishu_unk = SimpleNamespace(
            id="feishu",
            row={"owner": "ou_123"},
            online=True,
            vocabulary=lambda: feishu_vocab,
            act=lambda verb, args, obj: unknown_calls.append(verb) or {
                "end": "unknown",
                "reason": {"code": "feishu.delivery_unknown", "text": "no receipt"},
            },
        )
        life.places = {"feishu": feishu_unk}
        row3 = dict(row, id="apr_card03")
        row3.pop("channel_code", None)
        approvals._to_channel(row3, "Delete files or data: rm -rf build/")
        self.assertEqual(unknown_calls, ["feishu.send_card"])


if __name__ == "__main__":
    unittest.main()
