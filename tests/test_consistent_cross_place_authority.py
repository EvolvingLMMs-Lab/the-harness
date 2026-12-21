"""Regression tests proving consistent cross-place authority across private chats
while preserving every real L4 safety boundary (external isolation, target-place
proactive policies, target-place scoped norms, unconnected read-only, credentials/login,
and owner desktop yield)."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT / "src"), str(_ROOT / "packages" / "agent"), str(_ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.runtime.safety import authority as safety
from harness_agent.memory.state import Identity
from harness_agent.places.places import FolderPlace
from harness_agent.runtime.life import Life


class _DummyModel:
    model = "fake-model"

    def complete(self, messages, **kwargs):
        return {"text": "ok"}


class ConsistentCrossPlaceAuthorityTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._env = mock.patch.dict(os.environ, {"HARNESS_HOME": self._tmp.name, "HARNESS_DATA": self._tmp.name})
        self._env.start()
        self.root = Path(self._tmp.name)
        self.harness_repo = self.root / "harness-policy"
        self.homepage_repo = self.root / "homepage"
        self.readonly_repo = self.root / "readonly-repo"
        self.muted_repo = self.root / "muted-repo"
        self.outside_dir = self.root / "unconnected"
        for d in (self.harness_repo, self.homepage_repo, self.readonly_repo, self.muted_repo, self.outside_dir):
            d.mkdir(parents=True, exist_ok=True)
            (d / "index.html").write_text("<h1>hello</h1>\n", encoding="utf-8")

        self.life = Life(Identity("neon"), model=lambda: _DummyModel(), orient_on_start=False)
        self.life.places["harness-policy"] = FolderPlace(
            {"id": "harness-policy", "kind": "folder", "title": "harness-policy", "folder": str(self.harness_repo), "proactive": "do"},
            lambda *_: None,
        )
        self.life.places["homepage"] = FolderPlace(
            {"id": "homepage", "kind": "folder", "title": "homepage", "folder": str(self.homepage_repo), "proactive": "do"},
            lambda *_: None,
        )
        self.life.places["readonly-repo"] = FolderPlace(
            {"id": "readonly-repo", "kind": "folder", "title": "readonly-repo", "folder": str(self.readonly_repo), "proactive": "learn"},
            lambda *_: None,
        )
        self.life.places["muted-repo"] = FolderPlace(
            {"id": "muted-repo", "kind": "folder", "title": "muted-repo", "folder": str(self.muted_repo), "proactive": "off"},
            lambda *_: None,
        )
        self.life.chats.ensure("place-harness-policy", kind="place", title="harness-policy", place="harness-policy")
        self.life.chats.ensure("place-homepage", kind="place", title="homepage", place="homepage")
        self.life.chats.ensure("place-tg-group", kind="place", title="TG Group", place="tg", thing="group:42")

        self.asked: list[dict] = []
        self.life.approvals.ask = lambda chat, what, **kw: (self.asked.append({"chat": chat, "what": what, **kw}) or ("denied", "test trap"))

    def tearDown(self):
        self.life.close()
        self._env.stop()
        self._tmp.cleanup()

    def test_private_chats_have_identical_authority_over_connected_do_folder(self):
        """(a) From place:harness-policy or main, both owner and own turns have the exact same
        authority over homepage (proactive='do') as inside place:homepage, including non-read
        edits and owner-signed norms on homepage."""
        self.life.norms = [
            {
                "id": "n_home_send_del",
                "place": "homepage",
                "rule": "Allow send and delete in homepage",
                "mode": "custom",
                "action": "allow",
                "effects": ["send", "delete"],
                "by": "owner",
                "status": "active",
            }
        ]
        hp_file = str(self.homepage_repo / "index.html")
        hp_row = self.life.places["homepage"].row
        harness_row = self.life.places["harness-policy"].row
        home_row = self.life._home_place_row()

        chats = (
            ("place-homepage", hp_row),
            ("place-harness-policy", harness_row),
            ("main", home_row),
        )
        requests = (
            {"tool": "read_file", "input": {"path": hp_file}},
            {"tool": "write_file", "input": {"path": hp_file, "content": "updated"}},
            {"tool": "delete_file", "input": {"path": hp_file}},
            {"tool": "run_command", "input": {"command": f'git -C "{self.homepage_repo}" push origin main'}},
        )

        for level in ("owner", "own"):
            for chat_id, row in chats:
                self.life.levels[chat_id] = level
                self.life.chats.update(chat_id, mode="auto")
                for req in requests:
                    self.asked.clear()
                    ok, reason = self.life._mediate_approval(chat_id, row, req)
                    self.assertTrue(
                        ok,
                        f"[{level}] chat={chat_id} should match place-homepage authority for {req}: got {reason!r}",
                    )
                    self.assertEqual(self.asked, [], f"[{level}] unexpected approval card in {chat_id} for {req}")

    def test_target_place_learn_off_and_deny_norm_still_enforced_from_any_chat(self):
        """(b) A target folder with proactive='learn', proactive='off', or a deny norm is STILL
        strictly enforced on autonomous `own` turns regardless of which chat calls it."""
        harness_row = self.life.places["harness-policy"].row
        home_row = self.life._home_place_row()

        for chat_id, row in (("place-harness-policy", harness_row), ("main", home_row)):
            self.life.levels[chat_id] = "own"
            self.asked.clear()

            # Target proactive='learn': read allowed, write refused.
            ok_r, reason_r = self.life._mediate_approval(
                chat_id, row, {"tool": "read_file", "input": {"path": str(self.readonly_repo / "index.html")}},
            )
            self.assertTrue(ok_r, f"read on proactive=learn should succeed from {chat_id}: {reason_r}")

            ok_w, reason_w = self.life._mediate_approval(
                chat_id, row, {"tool": "write_file", "input": {"path": str(self.readonly_repo / "index.html"), "content": "x"}},
            )
            self.assertFalse(ok_w, f"autonomous write on proactive=learn must refuse from {chat_id}")
            self.assertIn("learn", reason_w.lower())
            self.assertEqual(self.asked, [])

            # Target proactive='off': both read and write refused on own turns.
            ok_off_r, reason_off_r = self.life._mediate_approval(
                chat_id, row, {"tool": "read_file", "input": {"path": str(self.muted_repo / "index.html")}},
            )
            self.assertFalse(ok_off_r, f"autonomous read on proactive=off must refuse from {chat_id}")
            self.assertIn("off", reason_off_r.lower())

            ok_off_w, reason_off_w = self.life._mediate_approval(
                chat_id, row, {"tool": "write_file", "input": {"path": str(self.muted_repo / "index.html"), "content": "x"}},
            )
            self.assertFalse(ok_off_w, f"autonomous write on proactive=off must refuse from {chat_id}")
            self.assertIn("off", reason_off_w.lower())

        # Target deny norm on homepage (even though homepage has proactive='do') -> refused on own turns.
        self.life.norms = [
            {
                "id": "n_home_deny",
                "place": "homepage",
                "rule": "Do not edit homepage autonomously",
                "mode": "no_autonomous_write",
                "action": "deny",
                "by": "owner",
                "status": "active",
            }
        ]
        for chat_id, row in (("place-harness-policy", harness_row), ("main", home_row)):
            self.life.levels[chat_id] = "own"
            self.asked.clear()
            ok_d, reason_d = self.life._mediate_approval(
                chat_id, row, {"tool": "write_file", "input": {"path": str(self.homepage_repo / "index.html"), "content": "x"}},
            )
            self.assertFalse(ok_d, f"deny norm on homepage must refuse from {chat_id}")
            self.assertIn("homepage", reason_d)
            self.assertEqual(self.asked, [])

    def test_cross_place_approval_card_attributes_to_target_place(self):
        """Without an allow norm on homepage, a delete/send against homepage from place:harness-policy
        prompts with card place='homepage', never misattributing it to 'harness-policy'."""
        self.life.norms = []
        self.life.levels["place-harness-policy"] = "own"
        harness_row = self.life.places["harness-policy"].row

        ok, _ = self.life._mediate_approval(
            "place-harness-policy",
            harness_row,
            {
                "tool": "run_command",
                "input": {
                    "command": f'cat "{self.harness_repo / "index.html"}" > /dev/null && rm "{self.homepage_repo / "index.html"}"'
                },
            },
        )
        self.assertFalse(ok)
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(self.asked[0]["place"], "homepage")
        self.assertEqual(self.asked[0]["effect"], "delete")

    def test_external_other_level_is_100_percent_refused_from_any_connected_folder(self):
        """(c) level=='other' (shared room) is ALWAYS refused from reading or mutating ANY connected folder."""
        self.life.levels["place-tg-group"] = "other"
        for target_path in (
            self.homepage_repo / "index.html",
            self.harness_repo / "index.html",
            self.readonly_repo / "index.html",
        ):
            for req in (
                {"tool": "read_file", "input": {"path": str(target_path)}},
                {"tool": "write_file", "input": {"path": str(target_path), "content": "pwn"}},
            ):
                self.asked.clear()
                ok, reason = self.life._mediate_approval("place-tg-group", None, req)
                self.assertFalse(ok, f"other level must never touch connected folder via {req}")
                self.assertIn("beyond its authority", reason.lower())
                self.assertEqual(self.asked, [])

        # Also verify direct authority.evaluate_policy for other on folder/workspace/unconnected.
        for kind in ("folder", "workspace", "unconnected", "ssh", "desktop", "browser"):
            for eff in ("read", "change", "delete", "send"):
                for own_p in (False, True):
                    verdict, _ = safety.evaluate_policy(
                        level="other", effect=eff, place_kind=kind, proactive="do", own_place=own_p, place_id="homepage",
                    )
                    self.assertEqual(verdict, "refuse", f"other must refuse {(kind, eff, own_p)}")

    def test_unconnected_directory_stays_readonly_on_own_turns(self):
        """(d) Unconnected directories remain read-only (learn) on autonomous `own` turns from every chat."""
        harness_row = self.life.places["harness-policy"].row
        home_row = self.life._home_place_row()
        out_file = str(self.outside_dir / "index.html")

        for chat_id, row in (("place-harness-policy", harness_row), ("main", home_row)):
            self.life.levels[chat_id] = "own"
            self.asked.clear()
            ok_r, reason_r = self.life._mediate_approval(chat_id, row, {"tool": "read_file", "input": {"path": out_file}})
            self.assertTrue(ok_r, f"unconnected read should be allowed on own turn in {chat_id}: {reason_r}")

            ok_w, reason_w = self.life._mediate_approval(
                chat_id, row, {"tool": "write_file", "input": {"path": out_file, "content": "nope"}},
            )
            self.assertFalse(ok_w, f"unconnected write must refuse on own turn in {chat_id}")
            self.assertIn("unconnected", reason_w.lower())
            self.assertEqual(self.asked, [])


if __name__ == "__main__":
    unittest.main()
