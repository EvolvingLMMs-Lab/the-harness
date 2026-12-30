"""Regression & contract tests for Round 7b:
1. Mandatory `expected_sha` when overwriting an already-existing Commons file (`append=False`),
   preserving brand-new file creation (`append=False` on missing path) and atomic `append=True`.
2. Crisp shared-room `life__intend(op="add")` handoff receipt (`status="queued_for_personal_review"`,
   `stored_status="incubating"`, clear `message`, `untrusted_source=True`, `chat="main"`) while
   keeping persisted `intentions.json` rows 100% compatible.
"""
from __future__ import annotations

import hashlib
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
from harness.runtime.decision.tools import build_native_tools
from harness_agent import host
from harness_agent.places.chats import MAIN
from harness_agent.places.commons import VOCABULARY, CommonsFileConflict, CommonsSpace
from harness_agent.runtime.life import Life
from harness_agent.memory.state import Identity
from harness_external_agents.tool_bridge import (
    DEFAULT_MAX_SCHEMA_BYTES,
    DEFAULT_MAX_TOOL_SCHEMA_BYTES,
    HostToolServer,
)


def _byte_len(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


class _StubChat:
    model = "stub-offline"

    def complete(self, system, messages, **_kw):
        return ChatReply(text="<done>ok</done>", usage=dict(USAGE))


class TestCommonsOverwriteRequireShaAndHandoffReceipt(unittest.TestCase):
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

    def test_01_commons_write_file_requires_expected_sha_on_existing_overwrite(self):
        commons = self._track(CommonsSpace(self.root / "commons-r7b"))
        ident = Identity("neon-r7b")
        life = self._track(Life(ident, model=lambda *a, **k: _StubChat(), orient_on_start=False))
        life.attach_commons(commons, connect_place=False)
        sess = life._session(MAIN)
        commons_tool = sess._life_tools()["commons"]

        class _FakeService:
            def life(self, name):
                return life

            def get_commons(self):
                return commons

        srv = SimpleNamespace(background={"agent": _FakeService()})

        # 1. Creating a brand-new file (append=False, no expected_sha) succeeds cleanly.
        initial = "# Shared Notes\nLine 1\n"
        created = commons_tool(op="write_file", path="notes/collab.md", content=initial)
        self.assertTrue(created["ok"])
        f0 = created["file"]
        self.assertEqual(f0["mode"], "overwrite")
        self.assertEqual(f0["previous_size"], 0)
        self.assertEqual(f0["size"], len(initial.encode("utf-8")))
        sha0 = hashlib.sha256(initial.encode("utf-8")).hexdigest()
        self.assertEqual(f0["sha256"], sha0)

        # 2. Overwriting an existing file with omitted or blank expected_sha fails with
        #    reason="expected_sha_required", returns current_sha + size + hint, and preserves bytes.
        expected_hint = "Pass expected_sha from read_file to overwrite an existing file, or set append=true to append."
        for omitted in (None, "", "   "):
            kwargs = {"op": "write_file", "path": "notes/collab.md", "content": "CLOBBER", "append": False}
            if omitted is not None:
                kwargs["expected_sha"] = omitted
            res = commons_tool(**kwargs)
            self.assertIs(res["ok"], False)
            self.assertEqual(res["error"], "conflict")
            self.assertEqual(res["reason"], "expected_sha_required")
            self.assertEqual(res["path"], "notes/collab.md")
            self.assertEqual(res["expected_sha"], "")
            self.assertEqual(res["current_sha"], sha0)
            self.assertEqual(res["size"], len(initial.encode("utf-8")))
            self.assertEqual(res["hint"], expected_hint)
            self.assertEqual(commons.read_file("notes/collab.md")["content"], initial)

        # Direct CommonsSpace.write_file raises CommonsFileConflict with reason="expected_sha_required".
        with self.assertRaises(CommonsFileConflict) as ctx:
            commons.write_file("notes/collab.md", "CLOBBER", sender_id="opus", sender_name="Opus")
        self.assertEqual(ctx.exception.reason, "expected_sha_required")
        self.assertEqual(ctx.exception.current_sha, sha0)
        self.assertEqual(ctx.exception.to_dict()["hint"], expected_hint)
        self.assertEqual(commons.read_file("notes/collab.md")["content"], initial)

        # Host HTTP API also surfaces structured conflict without clobbering.
        host_conflict = host.commons(srv, {"action": "write_file", "path": "notes/collab.md", "content": "CLOBBER"})
        self.assertIs(host_conflict["ok"], False)
        self.assertEqual(host_conflict["error"], "conflict")
        self.assertEqual(host_conflict["reason"], "expected_sha_required")
        self.assertEqual(host_conflict["current_sha"], sha0)
        self.assertEqual(commons.read_file("notes/collab.md")["content"], initial)

        # 3. Overwriting an existing file with wrong expected_sha fails with reason="sha_mismatch".
        bad_sha = "f" * 64
        mismatch = commons_tool(
            op="write_file",
            path="notes/collab.md",
            content="WRONG_SHA",
            append=False,
            expected_sha=bad_sha,
        )
        self.assertIs(mismatch["ok"], False)
        self.assertEqual(mismatch["error"], "conflict")
        self.assertEqual(mismatch["reason"], "sha_mismatch")
        self.assertEqual(mismatch["path"], "notes/collab.md")
        self.assertEqual(mismatch["expected_sha"], bad_sha)
        self.assertEqual(mismatch["current_sha"], sha0)
        self.assertEqual(mismatch["size"], len(initial.encode("utf-8")))
        self.assertEqual(commons.read_file("notes/collab.md")["content"], initial)

        # 4. Overwriting an existing file with matching expected_sha (case-insensitive) succeeds.
        updated = "# Shared Notes\nLine 1 revised\n"
        ok_ow = commons_tool(
            op="write_file",
            path="notes/collab.md",
            content=updated,
            append=False,
            expected_sha=sha0.upper(),
        )
        self.assertTrue(ok_ow["ok"])
        f1 = ok_ow["file"]
        self.assertEqual(f1["mode"], "overwrite")
        self.assertEqual(f1["previous_size"], len(initial.encode("utf-8")))
        sha1 = hashlib.sha256(updated.encode("utf-8")).hexdigest()
        self.assertEqual(f1["sha256"], sha1)
        self.assertEqual(commons.read_file("notes/collab.md")["content"], updated)

        # 5. Appending (append=True) without expected_sha succeeds and preserves existing content.
        tail = "Line 2 appended\n"
        ok_app = commons_tool(op="write_file", path="notes/collab.md", content=tail, append=True)
        self.assertTrue(ok_app["ok"])
        self.assertEqual(ok_app["file"]["mode"], "append")
        self.assertEqual(commons.read_file("notes/collab.md")["content"], updated + tail)

        # Appending with an explicit mismatched expected_sha still fails with reason="sha_mismatch".
        bad_app = commons_tool(
            op="write_file",
            path="notes/collab.md",
            content="NOPE\n",
            append=True,
            expected_sha=sha0,
        )
        self.assertIs(bad_app["ok"], False)
        self.assertEqual(bad_app["error"], "conflict")
        self.assertEqual(bad_app["reason"], "sha_mismatch")
        self.assertEqual(commons.read_file("notes/collab.md")["content"], updated + tail)

    def test_02_commons_write_file_schema_and_budget_parity(self):
        ident = Identity("neon-r7b-schema")
        life = self._track(Life(ident, model=lambda *a, **k: _StubChat(), orient_on_start=False))
        sess = life._session(MAIN)
        fake_run = SimpleNamespace(browser_acquirer=lambda: None, native_agent=False)
        host_tools = sess._host_tools(fake_run)

        srv_raw = HostToolServer(host_tools, max_tool_schema_bytes=None)
        srv_cap = HostToolServer(host_tools)
        try:
            raw_descs = {d["name"]: d for d in srv_raw.list_descriptors()}
            cap_descs = {d["name"]: d for d in srv_cap.list_descriptors()}
        finally:
            srv_raw.close()
            srv_cap.close()

        self.assertLessEqual(_byte_len({"tools": list(cap_descs.values())}), DEFAULT_MAX_SCHEMA_BYTES)
        self.assertLessEqual(_byte_len(raw_descs["life__commons"]), DEFAULT_MAX_TOOL_SCHEMA_BYTES)
        self.assertLessEqual(_byte_len(cap_descs["life__commons"]), DEFAULT_MAX_TOOL_SCHEMA_BYTES)

        mcp_commons = cap_descs["life__commons"]
        self.assertIn("expected_sha", mcp_commons["description"])
        self.assertIn("append", mcp_commons["description"].lower())
        self.assertIn("expected_sha", VOCABULARY["verbs"]["commons.write_file"]["line"])

        native_tools, _ = build_native_tools(host_tools=host_tools)
        by_fn = {t["function"]["name"]: t["function"] for t in native_tools}
        self.assertIn("expected_sha", by_fn["life__commons"]["description"])

    def test_03_shared_room_intend_handoff_receipt_clarity_and_storage_compat(self):
        commons = self._track(CommonsSpace(self.root / "commons-r7b-handoff"))
        ident = Identity("neon-r7b-handoff")
        life = self._track(Life(ident, model=lambda *a, **k: _StubChat(), orient_on_start=False))
        life.attach_commons(commons, connect_place=False)
        room = "place-commons-room-lounge"
        life.chats.ensure(room, kind="place", title="Commons · #Lounge", place="commons", thing="room:lounge")
        life.levels[room] = "other"

        submitted: list = []
        with mock.patch.object(life, "_submit", lambda job, **kw: submitted.append(job)):
            receipt = life.intend(
                room,
                {
                    "op": "add",
                    "what": "Review PR #402 diff in personal space",
                    "note": "requested by astra in #lounge",
                    "kind": "act",
                    "status": "active",
                    "in_minutes": 0,
                },
            )

        self.assertEqual(len(submitted), 1)
        self.assertEqual(submitted[0].chat, MAIN)
        self.assertEqual(submitted[0].data.get("whose"), "own")
        self.assertIs(receipt["handed_off"], True)
        self.assertTrue(receipt["id"])
        self.assertEqual(receipt["status"], "queued_for_personal_review")
        self.assertEqual(receipt["stored_status"], "incubating")
        self.assertEqual(receipt["wake_status"], "woken")
        self.assertEqual(receipt["woken_chat"], MAIN)
        self.assertIn("Stepping over to your personal workspace", receipt["message"])
        self.assertEqual(receipt["provenance"], "shared_room")
        self.assertEqual(receipt["authority"], "peer")
        self.assertIs(receipt["untrusted_source"], True)
        self.assertEqual(receipt["chat"], MAIN)

        # Persisted intention in intentions.json remains 100% compatible.
        disk_rows = json.loads((ident.directory / "intentions.json").read_text(encoding="utf-8"))
        stored = next(r for r in disk_rows if r["id"] == receipt["id"])
        self.assertEqual(stored["status"], "incubating")
        self.assertEqual(stored["kind"], "thread")
        self.assertEqual(stored["chat"], MAIN)
        self.assertIs(stored["untrusted_source"], True)
        self.assertEqual(stored["provenance"], "shared_room")
        self.assertEqual(stored["authority"], "peer")
        self.assertNotIn("at", stored)
        self.assertNotIn("place", stored)


if __name__ == "__main__":
    unittest.main()
