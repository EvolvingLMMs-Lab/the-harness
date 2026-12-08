"""Regression tests for session-scoped approval persistence, concurrent sibling unblocking,
and git global-option classification."""
from __future__ import annotations

import json
import pathlib
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest

from harness.runtime.safety import approval as approval_ssot
from harness_agent.safety.approvals import Approvals


class _StubChats:
    def __init__(self):
        self.records: list[tuple[str, str, dict]] = []

    def record(self, chat, event, **fields):
        self.records.append((chat, event, fields))


def _make_life(root: pathlib.Path):
    root.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(
        identity=SimpleNamespace(directory=root, name="deepseek", id="deepseek"),
        chats=_StubChats(),
        places={},
        channel_kinds={},
        levels={},
        closing=threading.Event(),
        clock=time.time,
        stopping=lambda _chat: None,
        tell=lambda _chat, _ev: None,
    )


class GitGlobalFlagClassificationTests(unittest.TestCase):
    def test_git_push_with_global_flags_classifies_as_send_and_push_title(self):
        for cmd in (
            "git push origin main",
            "git -c credential.interactive=false push origin main",
            'git -C /tmp/homepage -c user.name="Sihan Xu" --no-pager push origin main',
            "git --git-dir=/tmp/repo/.git --work-tree=/tmp/repo push -u origin main",
        ):
            presented = approval_ssot.present({"kind": "execute", "input": {"command": cmd}})
            self.assertEqual(presented["effect"], "send", cmd)
            self.assertEqual(presented["verb"], "send", cmd)
            self.assertEqual(presented["title"], {"en": "Push commits to remote", "zh": "推送提交到远端"}, cmd)

    def test_git_global_flags_for_delete_and_read_without_false_positives(self):
        deleted = approval_ssot.present({"kind": "execute", "input": {"command": "git -C /tmp/repo reset --hard HEAD~1"}})
        self.assertEqual(deleted["effect"], "delete")
        self.assertEqual(deleted["verb"], "delete")

        read_cmd = approval_ssot.present({"kind": "execute", "input": {"command": "git -c core.quotepath=false status"}})
        self.assertEqual(read_cmd["effect"], "read")

        # Value containing 'push' inside -c must not falsely match `git push`
        not_push = approval_ssot.present({"kind": "execute", "input": {"command": "git -c user.name=push status"}})
        self.assertEqual(not_push["effect"], "read")


class SessionApprovalPersistenceAndConcurrencyTests(unittest.TestCase):
    def test_session_allow_persists_across_approvals_restart_and_ignores_sensitive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            life = _make_life(root)
            approvals = Approvals(life)

            result_holder: list[tuple[str, str]] = []

            def worker():
                result_holder.append(
                    approvals.ask(
                        "place-homepage",
                        "Push commits to remote: git -c credential.interactive=false push origin main",
                        verb="send",
                        place="homepage",
                        effect="send",
                        timeout=10,
                    )
                )

            t = threading.Thread(target=worker)
            t.start()
            deadline = time.time() + 3.0
            while not approvals.pending() and time.time() < deadline:
                time.sleep(0.01)
            self.assertEqual(len(approvals.pending()), 1)
            req_id = approvals.pending()[0]["id"]
            approvals.answer(req_id, True, scope="session")
            t.join(timeout=3.0)
            self.assertEqual(result_holder, [("approved", "allowed for this session")])

            # Verify persisted on disk
            saved = json.loads((root / "approvals.json").read_text(encoding="utf-8"))
            self.assertIn(["place-homepage", "send"], saved.get("session_allowed") or [])

            # Inject sensitive effects manually on disk to verify restart load strips them
            saved["session_allowed"].append(["place-homepage", "credentials"])
            saved["session_allowed"].append(["place-homepage", "login"])
            (root / "approvals.json").write_text(json.dumps(saved), encoding="utf-8")

            # Simulate host restart: fresh Approvals instance reloads persisted session_allowed
            life2 = _make_life(root)
            restarted = Approvals(life2)
            state, reason = restarted.ask(
                "place-homepage",
                "Push commits to remote: git push origin main",
                verb="send",
                place="homepage",
                effect="send",
                timeout=2,
            )
            self.assertEqual((state, reason), ("approved", "allowed for this session"))
            self.assertEqual(life2.chats.records, [])  # auto-approved without emitting a new card
            self.assertNotIn(("place-homepage", "credentials"), restarted._session_allowed)
            self.assertNotIn(("place-homepage", "login"), restarted._session_allowed)

    def test_session_allow_unblocks_concurrent_waiting_siblings_in_same_chat_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            life = _make_life(root)
            approvals = Approvals(life)

            results: dict[str, tuple[str, str]] = {}

            def ask_in_thread(tag: str, chat: str, verb: str, effect: str):
                results[tag] = approvals.ask(chat, f"{verb}:{tag}", verb=verb, effect=effect, timeout=10)

            threads = [
                threading.Thread(target=ask_in_thread, args=("push1", "place-homepage", "send", "send")),
                threading.Thread(target=ask_in_thread, args=("push2", "place-homepage", "send", "send")),
                threading.Thread(target=ask_in_thread, args=("other_chat", "place-other", "send", "send")),
                threading.Thread(target=ask_in_thread, args=("same_chat_del", "place-homepage", "delete", "delete")),
            ]
            for th in threads:
                th.start()

            deadline = time.time() + 3.0
            while len(approvals.pending()) < 4 and time.time() < deadline:
                time.sleep(0.01)
            self.assertEqual(len(approvals.pending()), 4)

            push_req = next(r for r in approvals.pending() if r["chat"] == "place-homepage" and r["verb"] == "send")
            approvals.answer(push_req["id"], True, scope="session")

            threads[0].join(timeout=3.0)
            threads[1].join(timeout=3.0)
            self.assertEqual(results.get("push1"), ("approved", "allowed for this session"))
            self.assertEqual(results.get("push2"), ("approved", "allowed for this session"))

            # Other chat's send and same chat's delete must remain waiting
            still_waiting = {(r["chat"], r["verb"]) for r in approvals.pending()}
            self.assertEqual(still_waiting, {("place-other", "send"), ("place-homepage", "delete")})

            # Cleanly dismiss the remaining two waiting threads
            for r in list(approvals.pending()):
                approvals.answer(r["id"], False)
            for th in threads[2:]:
                th.join(timeout=3.0)


if __name__ == "__main__":
    unittest.main()
