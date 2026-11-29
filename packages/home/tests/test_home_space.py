"""Protocol and functional tests for packages/home (ASP v0 Home Space)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from agent_space.identity import KeyPair
from agent_space.participant import Participant

from harness_home.space import HomeSpace


def _new_key() -> KeyPair:
    return KeyPair(os.urandom(32))


class HomeSpaceProtocolTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name) / "home"
        self.owner_key = _new_key()
        self.home = HomeSpace(data_dir=self.data_dir, owner_identity=self.owner_key.identity)
        self.listener = await self.home.space.listen("ws://127.0.0.1:0")
        self.address = self.listener.address

    async def asyncTearDown(self) -> None:
        await self.home.space.close()
        self._tmp.cleanup()

    async def _connect(self, *, role: str = "agent", key: KeyPair | None = None) -> Participant:
        p = await Participant.connect(self.address, key=key or _new_key(), reconnect=False)
        await p.join(role=role)
        return p

    async def test_01_hello_capabilities_observe_and_text_form(self) -> None:
        p = await self._connect(role="owner", key=self.owner_key)
        try:
            caps = p.hello["capabilities"]
            self.assertEqual(caps["state"], "held")
            self.assertEqual(caps["lifetime"], "lasting")
            self.assertTrue(caps["snapshot"]["restore"])
            self.assertEqual(caps["views"]["count"], 1)
            self.assertTrue(caps["doors"]["takes"])

            obs = await p.observe(forms=["text"])
            things = {t["id"]: t for t in obs["structure"]["things"]}
            self.assertIn("room:studio", things)
            self.assertIn("container:board", things)
            self.assertIn("container:desk", things)
            self.assertIn("container:shelf", things)
            self.assertIn("actor:agent", things)
            self.assertIn("actor:owner", things)
            self.assertIn("Studio", obs["forms"]["text"]["data"])
        finally:
            await p.close()

    async def test_02_owner_and_agent_admission_guard(self) -> None:
        agent_key = _new_key()
        stranger = _new_key()
        guarded = HomeSpace(
            data_dir=self.data_dir / "guarded",
            owner_identity=self.owner_key.identity,
            agent_identity=agent_key.identity,
        )
        listener = await guarded.space.listen("ws://127.0.0.1:0")
        try:
            # Stranger cannot take owner or agent role
            p_bad_owner = await Participant.connect(listener.address, key=stranger, reconnect=False)
            try:
                with self.assertRaises(Exception):
                    await p_bad_owner.join(role="owner")
            finally:
                await p_bad_owner.close()

            p_bad_agent = await Participant.connect(listener.address, key=stranger, reconnect=False)
            try:
                with self.assertRaises(Exception):
                    await p_bad_agent.join(role="agent")
            finally:
                await p_bad_agent.close()

            # Owner and Agent both admitted with distinct presences
            p_owner = await Participant.connect(listener.address, key=self.owner_key, reconnect=False)
            p_agent = await Participant.connect(listener.address, key=agent_key, reconnect=False)
            try:
                j_owner = await p_owner.join(role="owner")
                j_agent = await p_agent.join(role="agent")
                self.assertEqual(j_owner["role"], "owner")
                self.assertEqual(j_agent["role"], "agent")
                self.assertNotEqual(j_owner["presence"], j_agent["presence"])
            finally:
                await p_owner.close()
                await p_agent.close()
        finally:
            await guarded.space.close()

    async def test_03_pin_archive_and_idempotency(self) -> None:
        p = await self._connect(role="agent")
        try:
            r1 = await p.act("home.pin", "container:board", {"title": "First Idea", "body": "Ship V1", "tags": ["v1"]}, id="pin-1")
            self.assertEqual(r1.end, "done")
            nid = r1.result["id"]
            # Idempotent replay with same action ID
            r2 = await p.act("home.pin", "container:board", {"title": "First Idea", "body": "Ship V1", "tags": ["v1"]}, id="pin-1")
            self.assertEqual(r2.end, "done")
            self.assertEqual(r2.result["id"], nid)

            # Archive note
            ra = await p.act("home.archive", nid, {})
            self.assertEqual(ra.end, "done")
            obs = await p.observe()
            note = next(t for t in obs["structure"]["things"] if t["id"] == nid)
            self.assertEqual(note["status"], "archived")

            # Protected container cannot be archived
            rp = await p.act("home.archive", "container:board", {})
            self.assertEqual(rp.end, "refused")
        finally:
            await p.close()

    async def test_04_draft_sandbox_and_publish_artifact(self) -> None:
        p = await self._connect(role="agent")
        try:
            # Reject path traversal
            bad = await p.act("home.write_draft", None, {"path": "../escape.txt", "content": "nope"})
            self.assertEqual(bad.end, "refused")
            self.assertEqual(bad.reason.code, "home.sandbox_path")

            # Write and read valid draft
            w = await p.act("home.write_draft", None, {"path": "notes/design.md", "content": "# Hello\nWorld", "summary": "Draft"})
            self.assertEqual(w.end, "done")
            did = w.result["id"]
            self.assertTrue((self.data_dir / "workspace" / "notes" / "design.md").is_file())

            rd = await p.act("home.read_draft", did, {})
            self.assertEqual(rd.end, "done")
            self.assertEqual(rd.result["content"], "# Hello\nWorld")

            # Promote draft to Shelf artifact
            pub = await p.act("home.publish_artifact", "container:shelf", {"title": "Design Spec", "draft": did, "source_chat": "main"})
            self.assertEqual(pub.end, "done")
            self.assertEqual(pub.result["artifact"]["body"], "# Hello\nWorld")

            # Delete draft
            dd = await p.act("home.delete_draft", did, {})
            self.assertEqual(dd.end, "done")
            self.assertFalse((self.data_dir / "workspace" / "notes" / "design.md").is_file())
        finally:
            await p.close()

    async def test_05_move_basis_conflict_and_edit_and_snapshot_restore(self) -> None:
        p = await self._connect(role="owner", key=self.owner_key)
        try:
            pinned = await p.act("home.pin", "container:board", {"title": "Movable"})
            nid = pinned.result["id"]
            obs1 = await p.observe()
            stale_seq = obs1["seq"]

            # Modify note so stale_seq becomes stale for nid
            ed = await p.edit([{"op": "set", "thing": nid, "property": "status", "value": "done"}])
            self.assertEqual(ed.end, "done")

            # Stale move must be refused
            mv_stale = await p.act("home.move", nid, {"to": "container:shelf"}, basis=stale_seq)
            self.assertEqual(mv_stale.end, "refused")
            self.assertEqual(mv_stale.reason.code, "stale")

            # Fresh move succeeds
            obs2 = await p.observe()
            mv_ok = await p.act("home.move", nid, {"to": "container:shelf"}, basis=obs2["seq"])
            self.assertEqual(mv_ok.end, "done")

            # Snapshot -> mutate -> restore
            snap = await p.request({"type": "snapshot", "id": p.next_id()})
            self.assertEqual(snap.end, "done")
            snap_id = snap.result["snapshot"]
            await p.act("home.pin", "container:board", {"title": "Temporary Note"})
            await p.act("home.write_draft", None, {"path": "temp.txt", "content": "transient"})
            rest = await p.request({"type": "restore", "id": p.next_id(), "snapshot": snap_id})
            self.assertEqual(rest.end, "done")

            obs3 = await p.observe()
            titles = {t.get("title") for t in obs3["structure"]["things"]}
            self.assertNotIn("Temporary Note", titles)
            self.assertFalse((self.data_dir / "workspace" / "temp.txt").exists())
        finally:
            await p.close()

    async def test_06_views_bundle_and_blob_fetch(self) -> None:
        p = await self._connect(role="owner", key=self.owner_key)
        try:
            res = await p.request({"type": "views", "id": p.next_id()})
            self.assertEqual(res.end, "done")
            views = res.result["views"]
            self.assertEqual(len(views), 1)
            self.assertEqual(views[0]["name"], "home")
            bundle_hash = views[0]["bundle"]
            media, blob = await p.blob(bundle_hash)
            self.assertEqual(media, "text/html")
            html = blob.decode("utf-8")
            self.assertIn("asp/initialize", html)
            self.assertIn("asp/act", html)
        finally:
            await p.close()

    async def test_07_door_take_parent_fallback_and_unknown_refusal(self) -> None:
        p = await self._connect(role="agent")
        try:
            res_ok = await p.request(
                {
                    "type": "offer",
                    "id": p.next_id(),
                    "thing": {"id": "fish:koi-1", "type": "aquarium.specimen", "title": "Koi", "parents": ["home.artifact", "home.thing"]},
                }
            )
            self.assertEqual(res_ok.end, "done")
            self.assertEqual(res_ok.result["as"], "home.artifact")
            self.assertIn(res_ok.result["thing"], self.home.home_state.things)

            res_bad = await p.request(
                {
                    "type": "offer",
                    "id": p.next_id(),
                    "thing": {"id": "alien:1", "type": "elsewhere.widget", "parents": ["elsewhere.root"]},
                }
            )
            self.assertEqual(res_bad.end, "refused")
            self.assertEqual(res_bad.reason.code, "unsupported")
        finally:
            await p.close()

    async def test_08_serve_cli_via_harness_space_serve(self) -> None:
        serve_dir = Path(self._tmp.name) / "served-home"
        child_env = {k: v for k, v in os.environ.items() if k != "HARNESS_PACKAGE_ROOTS"}
        proc = subprocess.Popen(
            [sys.executable, "-m", "harness.space.serve", "home", "--dir", str(serve_dir), "--listen", "ws://127.0.0.1:0"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            env=child_env,
            text=True,
        )
        try:
            line = proc.stdout.readline()
            if not line:
                self.fail(f"serve failed: {proc.stderr.read()}")
            info = json.loads(line)
            addr = info["space"]
            p = await Participant.connect(addr, key=_new_key(), reconnect=False)
            try:
                await p.join(role="agent")
                obs = await p.observe(forms=["text"])
                self.assertIn("Studio", obs["forms"]["text"]["data"])
            finally:
                await p.close()
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()



    async def test_09_two_space_door_handover(self) -> None:
        """End-to-end Door handover between two live HomeSpace instances using agent_space.space.hand_over."""
        from agent_space.space import hand_over

        dest_dir = Path(self._tmp.name) / "habitat"
        dest_space = HomeSpace(data_dir=dest_dir)
        dest_listener = await dest_space.space.listen("ws://127.0.0.1:0")
        src_dir = Path(self._tmp.name) / "origin-home"
        src_space = HomeSpace(
            data_dir=src_dir,
            doors=[{"thing": "door:habitat", "to": dest_listener.address, "space": dest_space.space.key.identity}],
        )
        src_listener = await src_space.space.listen("ws://127.0.0.1:0")
        try:
            # Publish an artifact in src_space, then hand it over to dest_space via door:habitat
            p = await Participant.connect(src_listener.address, key=_new_key(), reconnect=False)
            try:
                await p.join(role="agent")
                pub = await p.act("home.publish_artifact", "container:shelf", {"title": "Field Report", "body": "Water temp 24C"})
                self.assertEqual(pub.end, "done")
                aid = pub.result["id"]
                item = dict(src_space.home_state.things[aid])
            finally:
                await p.close()

            locked = {"flag": False}
            removed = {"taken": None}

            def lock():
                locked["flag"] = True

            def unlock():
                locked["flag"] = False

            def remove(receipt):
                removed["taken"] = receipt
                src_space.home_state.remove_thing(aid)
                src_space.home_state.save()

            receipt = await hand_over(
                src_space.space,
                door="door:habitat",
                thing={**item, "parents": ["home.thing"]},
                lock=lock,
                unlock=unlock,
                remove=remove,
                role="agent",
            )
            self.assertIsNotNone(removed["taken"])
            self.assertTrue(receipt["taken"])
            res = receipt["result"]
            self.assertEqual(res["as"], "home.artifact")
            self.assertNotIn(aid, src_space.home_state.things)
            self.assertIn(res["thing"], dest_space.home_state.things)
            self.assertEqual(dest_space.home_state.things[res["thing"]]["body"], "Water temp 24C")
        finally:
            await src_space.space.close()
            await dest_space.space.close()


if __name__ == "__main__":
    unittest.main()
