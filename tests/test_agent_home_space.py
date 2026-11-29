"""High-leverage contract tests for Agent Space first-class runtime, dual-presence,
SSE event streaming, complete five-state Outcome passthrough, and zero-special-case external Spaces."""

from __future__ import annotations

import asyncio
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from agent_space.space import Failed, Refused, Space, Uncertain

from harness_agent import host as agent_host
from harness_agent import places as places_module
from harness_agent.life import Life, MAIN
from harness_agent.state import Identity


def _wait_for(predicate, timeout: float = 15.0, step: float = 0.05):
    deadline = time.time() + timeout
    while time.time() < deadline:
        val = predicate()
        if val:
            return val
        time.sleep(step)
    raise AssertionError("timed out waiting for predicate")


class _NoTasks:
    pass


class _DummyModel:
    model = "dummy"

    def complete(self, *a, **kw):
        raise AssertionError("model should not be called in these contract tests")


class _ExternalTestSpace:
    """Minimal real ASP v0 Space (no views) returning all five outcomes for contract verification."""

    VOCAB = {
        "namespaces": {"lab": {"version": "0.1.0", "line": "Minimal external ASP v0 test space"}},
        "types": {"lab.item": {"line": "An item in the external test space."}},
        "verbs": {
            "lab.put": {
                "line": "Create or update an item.",
                "params": {
                    "type": "object",
                    "properties": {"name": {"type": "string"}, "value": {"type": "string"}},
                    "required": ["name"],
                    "additionalProperties": False,
                },
                "effect": "change",
                "default": {"end": "done"},
                "stale": "refuse",
                "outcomes": ["done", "refused", "failed", "unknown"],
            },
            "lab.uncertain": {
                "line": "Simulate an uncertain external side effect.",
                "params": {"type": "object", "properties": {}, "additionalProperties": False},
                "effect": "change",
                "default": {"end": "unknown"},
                "outcomes": ["unknown"],
            },
            "lab.fail": {
                "line": "Simulate a failed action with partial effects.",
                "params": {"type": "object", "properties": {}, "additionalProperties": False},
                "effect": "change",
                "default": {"end": "failed"},
                "outcomes": ["failed"],
            },
        },
        "events": {"lab.updated": {"line": "An item changed.", "perceived": "all"}},
        "forms": {"text": {"media": "text/plain", "line": "Text summary"}},
    }

    def __init__(self) -> None:
        self.items: dict[str, dict] = {"item:alpha": {"id": "item:alpha", "type": "lab.item", "name": "alpha", "value": "v0"}}
        self.address: str | None = None
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._stop = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> str:
        self._thread.start()
        self._ready.wait(timeout=10.0)
        assert self.address
        return self.address

    def stop(self) -> None:
        if self._stop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._stop.set)
        self._thread.join(timeout=5.0)

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._stop = asyncio.Event()

        async def _main():
            caps = {
                "state": "held",
                "lifetime": "lasting",
                "participants": {
                    "max": 8,
                    "outside": False,
                    "default_role": "member",
                    "roles": {
                        "owner": {"verbs": ["*"], "edit": True},
                        "member": {"verbs": ["*"], "edit": True},
                    },
                },
                "forms": ["text"],
                "edit": {"roles": ["owner", "member"], "changes": ["set"]},
            }
            space = Space(capabilities=caps, vocabulary=self.VOCAB)

            def observe(ctx):
                out = {"structure": {"things": list(self.items.values()), "relations": []}}
                if "text" in ctx.forms:
                    out["forms"] = {"text": {"media": "text/plain", "data": f"items={len(self.items)}"}}
                return out

            def put(ctx):
                name = str(ctx.args["name"])
                tid = f"item:{name}"
                self.items[tid] = {"id": tid, "type": "lab.item", "name": name, "value": str(ctx.args.get("value", ""))}
                ctx.emit("lab.updated", {"item": tid}, things=[tid])
                return {"things": [tid], "result": {"id": tid}}

            def uncertain(ctx):
                raise Uncertain(
                    "lab.link_lost",
                    "device link dropped after dispatch",
                    known={"dispatched": True},
                    unconfirmed=["applied", "persisted"],
                )

            def fail(ctx):
                raise Failed(
                    "lab.boom",
                    "partial write failed",
                    effects=[{"thing": "item:alpha", "summary": "header written"}],
                )

            def edit(ctx):
                changed = []
                for ch in ctx.changes or []:
                    if ch.get("op") == "set" and ch.get("thing") in self.items:
                        tid = ch["thing"]
                        self.items[tid][ch["property"]] = ch["value"]
                        changed.append(tid)
                    else:
                        raise Refused("malformed", "unsupported edit change")
                return {"things": changed, "result": {"changed": changed}}

            space.handlers.observe = observe
            space.handlers.touches = lambda act: [f"item:{act.get('args', {}).get('name', 'alpha')}"]
            space.handlers.edit = edit
            space.handlers.verbs["lab.put"] = put
            space.handlers.verbs["lab.uncertain"] = uncertain
            space.handlers.verbs["lab.fail"] = fail

            listener = await space.listen("ws://127.0.0.1:0")
            self.address = listener.address
            self._ready.set()
            await self._stop.wait()
            await space.close()

        self._loop.run_until_complete(_main())
        self._loop.close()


class _FakeSSEHandler:
    def __init__(self, stop_when=None):
        self.answered = False
        self.headers = []
        self.chunks: list[bytes] = []
        self._stop_when = stop_when
        self._events_seen = 0
        self.wfile = self

    def send_response(self, code):
        self.status = code

    def send_header(self, k, v):
        self.headers.append((k, v))

    def end_headers(self):
        pass

    def write(self, data: bytes):
        self.chunks.append(data)
        if b"event: space" in data:
            self._events_seen += 1

    def flush(self):
        if callable(self._stop_when) and self._stop_when(b"".join(self.chunks)):
            raise BrokenPipeError("done collecting SSE events")


class AgentSpaceContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "home"
        self.project_dir = Path(self._tmp.name) / "my-proj"
        self.project_dir.mkdir(parents=True, exist_ok=True)
        self._env = mock.patch.dict(os.environ, {"HARNESS_HOME": str(self.root)})
        self._env.start()
        self._orig_pkg_roots = os.environ.pop("HARNESS_PACKAGE_ROOTS", None)

    def tearDown(self) -> None:
        if self._orig_pkg_roots is not None:
            os.environ["HARNESS_PACKAGE_ROOTS"] = self._orig_pkg_roots
        self._env.stop()
        self._tmp.cleanup()

    def test_01_dual_presence_zero_special_case_safety_and_settings(self) -> None:
        identity = Identity("default")
        life = Life(identity, model=lambda: _DummyModel(), tasks=lambda row: _NoTasks())
        life.start()
        try:
            self.assertIn("home", life.places)
            _wait_for(lambda: life.places["home"].online)

            # Built-in Home Space is not persisted into places.json and cannot be disconnected
            self.assertEqual(places_module.load(identity), [])
            with self.assertRaises(ValueError):
                life.disconnect("home")

            # Settings API must support spaces.<id>.proactive for dynamically mounted system spaces
            with mock.patch.object(agent_host, "_life", return_value=life):
                s_off = agent_host.settings(None, {"identity": identity.id, "key": "spaces.home.proactive", "value": "off"})
                self.assertEqual(s_off["spaces"]["home"], "off")
                s_do = agent_host.settings(None, {"identity": identity.id, "key": "spaces.home.proactive", "value": "do"})
                self.assertEqual(s_do["spaces"]["home"], "do")

                # Connect a coding project and verify cross-chat act + selective context injection
                proj = life.project(str(self.project_dir))
                proj_chat = life.chats.new("Coding")
                life.work_in(proj_chat, proj["id"])
                life.levels[proj_chat] = "owner"
                life.levels[MAIN] = "owner"

                # Agent acts via life.act (uses agent presence)
                agent_res = life.act(proj_chat, "home.pin", "container:board", {"title": "Agent note", "body": "From agent"}, place="home")
                self.assertEqual(agent_res["end"], "done")

                # Owner acts via /api/agent/space (uses distinct owner presence!)
                owner_res = agent_host.space(None, {
                    "identity": identity.id,
                    "place": "home",
                    "op": "act",
                    "verb": "home.pin",
                    "object": "container:board",
                    "args": {"title": "Owner note", "body": "From human owner"},
                })
                self.assertEqual(owner_res["outcome"]["end"], "done")
                self.assertEqual(owner_res["owner_mode"], "owner")
                self.assertIsNotNone(owner_res["owner_presence"])
                self.assertIsNotNone(owner_res["agent_presence"])
                self.assertNotEqual(owner_res["owner_presence"], owner_res["agent_presence"])

                # Record entries must distinguish agent presence vs owner presence
                rec = agent_host.space(None, {"identity": identity.id, "place": "home", "op": "record", "limit": 40})
                pinned_events = [e for e in rec["record"].get("entries", []) if e.get("type") == "home.pinned"]
                sources = {e.get("source") for e in pinned_events}
                self.assertIn(f"presence/{owner_res['agent_presence']}", sources)
                self.assertIn(f"presence/{owner_res['owner_presence']}", sources)

                # Selective context injection: MAIN & own wakes include Home summary; coding chat does not
                self.assertIn("Agent note", life.notes(MAIN))
                self.assertNotIn("Home Space (place=", life.notes(proj_chat))
                life.levels[proj_chat] = "own"
                self.assertIn("Home Space", life.notes(proj_chat))

                # Safety boundary: stranger ("other") CANNOT mutate Home Space
                life.levels[proj_chat] = "other"
                refused = life.act(proj_chat, "home.pin", "container:board", {"title": "Hijack"}, place="home")
                self.assertEqual(refused["end"], "refused")

                # Standard JSON-RPC 2.0 Host Bridge bundle check
                st = agent_host.space(None, {"identity": identity.id, "place": "home", "op": "state"})
                self.assertEqual(len(st["views"]), 1)
                blob = agent_host.space(None, {"identity": identity.id, "place": "home", "op": "blob", "hash": st["views"][0]["bundle"]})
                self.assertEqual(blob["media"], "text/html")
                self.assertIn("asp/initialize", blob["text"])
        finally:
            life.close()

    def test_02_external_space_five_state_outcomes_and_real_sse_stream(self) -> None:
        ext = _ExternalTestSpace()
        addr = ext.start()
        identity = Identity("default")
        life = Life(identity, model=lambda: _DummyModel(), tasks=lambda row: _NoTasks())
        life.start()
        try:
            with mock.patch.object(agent_host, "_life", return_value=life):
                # Connect external non-Home ws:// Space through generic /api/agent/places
                conn = agent_host.places(None, {
                    "identity": identity.id,
                    "action": "connect",
                    "kind": "space",
                    "id": "lab",
                    "title": "Test Lab",
                    "address": addr,
                })
                self.assertEqual(conn["place"], "lab")
                _wait_for(lambda: life.places["lab"].online)

                # List spaces returns both Home and Lab
                listed = agent_host.space(None, {"identity": identity.id, "op": "list"})
                ids = {p["id"] for p in listed["places"]}
                self.assertIn("lab", ids)

                # State for non-views external space
                st = agent_host.space(None, {"identity": identity.id, "place": "lab", "op": "state"})
                self.assertTrue(st["online"])
                self.assertEqual(st["views"], [])
                self.assertIn("lab.put", st["vocabulary"]["verbs"])
                initial_seq = st["observation"]["seq"]

                # Start real SSE stream on background thread and trigger an owner write -> SSE receives pushed event!
                sse_handler = _FakeSSEHandler(stop_when=lambda raw: b"lab.updated" in raw)
                serve_fn = agent_host.space_stream(None, {"identity": identity.id, "place": "lab", "after": initial_seq})
                sse_thread = threading.Thread(target=serve_fn, args=(sse_handler,), daemon=True)
                sse_thread.start()
                _wait_for(lambda: sse_handler._events_seen >= 1, timeout=5.0)

                # Execute owner act (done)
                put_res = agent_host.space(None, {
                    "identity": identity.id,
                    "place": "lab",
                    "op": "act",
                    "verb": "lab.put",
                    "args": {"name": "alpha", "value": "v1"},
                })
                self.assertEqual(put_res["outcome"]["end"], "done")
                sse_thread.join(timeout=5.0)
                raw_sse = b"".join(sse_handler.chunks).decode("utf-8")
                self.assertIn("lab.updated", raw_sse)

                # Stale basis -> refused with structured reason {code: "stale", text: ...}
                stale = agent_host.space(None, {
                    "identity": identity.id,
                    "place": "lab",
                    "op": "act",
                    "verb": "lab.put",
                    "args": {"name": "alpha", "value": "v2"},
                    "basis": initial_seq,
                })
                self.assertEqual(stale["outcome"]["end"], "refused")
                self.assertEqual(stale["outcome"]["reason"]["code"], "stale")

                # Failed with partial effects preserved
                failed = agent_host.space(None, {
                    "identity": identity.id,
                    "place": "lab",
                    "op": "act",
                    "verb": "lab.fail",
                    "args": {},
                })
                self.assertEqual(failed["outcome"]["end"], "failed")
                self.assertEqual(failed["outcome"]["reason"]["code"], "lab.boom")
                self.assertEqual(len(failed["outcome"]["effects"]), 1)

                # Unknown with known + unconfirmed preserved (core ASP promise!)
                unk = agent_host.space(None, {
                    "identity": identity.id,
                    "place": "lab",
                    "op": "act",
                    "verb": "lab.uncertain",
                    "args": {},
                })
                self.assertEqual(unk["outcome"]["end"], "unknown")
                self.assertEqual(unk["outcome"]["reason"]["code"], "lab.link_lost")
                self.assertEqual(unk["outcome"]["known"], {"dispatched": True})
                self.assertEqual(unk["outcome"]["unconfirmed"], ["applied", "persisted"])

                # Dedicated conversation creation for Space
                chat_res = agent_host.space(None, {"identity": identity.id, "place": "lab", "op": "chat"})
                self.assertEqual(chat_res["chat"], "place-lab")

                # Disconnect external Space cleanly
                agent_host.places(None, {"identity": identity.id, "action": "disconnect", "place": "lab"})
                self.assertNotIn("lab", life.places)
        finally:
            life.close()
            ext.stop()


if __name__ == "__main__":
    unittest.main()
