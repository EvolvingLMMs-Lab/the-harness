"""Ghost Bot v2 M4C: live runtime world adapter, DIY tool surface, sharing, restart and Life wiring.

Runs on the real `WorldKernel` and `OpenObjectRegistry`. The seed bootstrapper (M4A) and the
Tree-First loop (M4B) are replaced by small injected doubles only where those modules are not
part of this branch.
"""

from __future__ import annotations

import gc
import importlib.util
import json
import os
import shutil
import sqlite3
import stat
import tempfile
import time
import unittest
from dataclasses import dataclass
from pathlib import Path

from harness_agent.places.open_objects import ActionSpec, OpenObjectSpec
from harness_agent.places.world_kernel import CAP_TOKENS
from harness_agent.runtime import world_runtime
from harness_agent.runtime.world_runtime import (
    KERNEL_STATE_FILENAME,
    LOOP_STATE_FILENAME,
    OBJECTS_STATE_FILENAME,
    TOOL_OPS,
    WORLD_V2_STATE_DIR,
    WorldV2Runtime,
)


class _Clock:
    def __init__(self, start: float = 1_000.0) -> None:
        self.now = float(start)

    def __call__(self) -> float:
        return self.now


@dataclass(frozen=True)
class _Receipt:
    agent_id: str
    path: str
    llm_calls: int
    node_id: str


class _LoopDouble:
    """Stands in for M4B's `TreeFirstWorldLoop`: absorbs one rule per model-assisted step."""

    def __init__(self, *, kernel, registry, agent_id, clock, allowed_cap=None) -> None:
        self.kernel = kernel
        self.registry = registry
        self.agent_id = agent_id
        self.allowed_cap = allowed_cap
        self.rules: list[dict] = []
        self.steps: list[float | None] = []
        self.restored: dict | None = None

    def step(self, *, model_step=None, now=None):
        self.steps.append(now)
        if model_step is None:
            return [_Receipt(self.agent_id, "tree_zero_llm", 0, "")]
        decision = model_step({"gap": "unhandled", "observed": self.kernel.observe(self.agent_id)["ids"]})
        node = f"rule-{len(self.rules)}"
        self.rules.append({"node_id": node, "action": decision.get("action", "")})
        return [_Receipt(self.agent_id, "model_fallback", 1, node)]

    def list_rules(self):
        return list(self.rules)

    def snapshot(self):
        return {"rules": list(self.rules), "steps": len(self.steps)}

    def restore(self, state):
        self.restored = dict(state)
        self.rules = list(state.get("rules", []))


def _board_spec(obj_id: str = "board", *, owner: str = "alice", vis: tuple[str, ...] = ("*",), cap=("read", "reversible"),
                burn: bool = False, expires_at: float | None = None) -> OpenObjectSpec:
    actions = {
        "peek": ActionSpec(name="peek", effect="read", cost=0.1,
                           code="def run(state, args, ctx):\n    return {'result': state['count']}\n"),
        "add": ActionSpec(name="add", effect="reversible", cost=0.2, code=(
            "def run(state, args, ctx):\n"
            "    nxt = int(state.get('count', 0)) + int(args.get('step', 1))\n"
            "    return {'payload_patch': {'count': nxt}, 'result': nxt}\n")),
    }
    if burn:
        actions["burn"] = ActionSpec(name="burn", effect="irreversible", cost=0.2,
                                     code="def run(state, args, ctx):\n    return {'payload_patch': {'count': -1}}\n")
    return OpenObjectSpec(
        id=obj_id,
        kind="pinboard",
        owner=owner,
        vis=vis,
        cap=frozenset(cap),
        payload={"count": 0},
        expires_at=expires_at,
        actions=actions,
    )


_ADD_CASES = [{"action": "add", "args": {"step": 2}, "expect_ok": True, "expect_payload_subset": {"count": 2}}]


class _Bootstrapper:
    """Stands in for M4A's `bootstrap_personal_world`: one public seed board per agent via create -> test -> mount."""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def __call__(self, kernel, registry, *, agent_id, cap_ceiling, now, peers):
        self.calls.append({"agent_id": agent_id, "cap_ceiling": cap_ceiling, "now": now, "peers": peers})
        obj_id = f"seed.board.{agent_id}"
        record = registry.get_object(obj_id)
        if record is not None and record.get("mounted"):
            return {"mounted": [], "already_mounted": [obj_id], "world_version": kernel.version}
        allowed = frozenset(cap_ceiling)
        if record is None:
            assert registry.create(agent_id, _board_spec(obj_id, owner=agent_id), allowed_cap=allowed)["ok"]
            assert registry.test(agent_id, obj_id, _ADD_CASES)["ok"]
        assert registry.mount(agent_id, obj_id, allowed_cap=allowed)["ok"]
        return {"mounted": [obj_id], "already_mounted": [], "world_version": kernel.version}


def _no_seeds(kernel, registry, *, agent_id, cap_ceiling, now, peers):
    """Default for these tests: an empty seed world, whether or not M4A is present."""
    return {"mounted": [], "already_mounted": [], "world_version": kernel.version}


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="harness_m4c_")
        self.root = Path(self._tmp)
        world_runtime._SHARED.clear()

    def tearDown(self) -> None:
        world_runtime._SHARED.clear()
        gc.collect()

        def _onerror(fn, p, _exc):
            try:
                os.chmod(p, stat.S_IWRITE)
                fn(p)
            except OSError:
                pass

        for _ in range(6):
            try:
                shutil.rmtree(self._tmp, onerror=_onerror)
                break
            except OSError:
                gc.collect()
                time.sleep(0.05)

    def runtime(self, agent: str = "alice", *, root: Path | None = None, clock=None, cap=("read", "reversible"), boot=_no_seeds, loop=_LoopDouble):
        return WorldV2Runtime(root_dir=root or self.root / "space", agent_id=agent, clock=clock or _Clock(),
                              cap_ceiling=cap, seed_bootstrapper=boot, loop_factory=loop)

    @staticmethod
    def restart() -> None:
        """A new process: nothing shared in memory, only the files remain."""
        world_runtime._SHARED.clear()


class WorldV2RuntimeTests(_Base):
    def test_startup_boots_seed_world_self_entity_and_state_files(self) -> None:
        boot = _Bootstrapper()
        rt = self.runtime(boot=boot, cap=("read", "reversible"))
        state_dir = self.root / "space" / WORLD_V2_STATE_DIR
        for name in (KERNEL_STATE_FILENAME, OBJECTS_STATE_FILENAME, LOOP_STATE_FILENAME):
            self.assertTrue((state_dir / name).is_file(), name)
        self.assertTrue((state_dir / "kernel.trajectory.jsonl").is_file())
        self.assertEqual(boot.calls, [{"agent_id": "alice", "cap_ceiling": ("read", "reversible"), "now": 1000.0, "peers": ()}])
        self.assertEqual(rt.bootstrap_receipt["mounted"], ["seed.board.alice"])
        me = rt.kernel.get_entity("alice")
        self.assertEqual((me.id, me.owner), ("alice", "alice"))  # an individual: the kernel meters and observes it as self
        self.assertEqual((me.kind, me.vis), ("agent", ("*",)))  # same public individual as M4A's seed bootstrap makes
        self.assertIn("alice", self.runtime("bob").observe()["world"]["ids"])
        self.assertEqual(rt.observe()["bootstrap"], rt.bootstrap_receipt)
        self.assertIsNone(rt.observe("bob")["bootstrap"])
        self.assertEqual(rt.observe()["world"]["self"]["id"], "alice")
        self.assertEqual(rt.loop.allowed_cap, frozenset({"read", "reversible"}))
        # Idempotent: booting again on the same world changes nothing.
        version = rt.kernel.version
        again = self.runtime(boot=boot)
        self.assertEqual(again.bootstrap_receipt["already_mounted"], ["seed.board.alice"])
        self.assertEqual(again.kernel.version, version)

    def test_all_ten_tool_ops(self) -> None:
        clock = _Clock()
        rt = self.runtime(clock=clock)
        self.assertEqual(TOOL_OPS, ("observe", "list_objects", "create", "test", "mount", "compose", "unmount", "invoke", "advance_clock", "snapshot"))
        act = rt.handle_tool_action
        self.assertTrue(act(op="create", args={"spec": _board_spec().to_dict()})["ok"])
        self.assertTrue(act(op="test", args={"object_id": "board", "test_cases": _ADD_CASES})["ok"])
        self.assertTrue(act(op="mount", args={"object_id": "board"})["ok"])
        res = act(op="invoke", args={"object_id": "board", "action": "add", "args": {"step": 5}})
        self.assertTrue(res["ok"], res)
        self.assertEqual(rt.kernel.get_entity("board").payload["count"], 5)
        listed = act(op="list_objects", args={})
        self.assertEqual([o["id"] for o in listed["objects"]], ["board"])
        seen = act(op="observe", args={})
        self.assertIn("board", seen["world"]["ids"])
        mirror = OpenObjectSpec(
            id="mirror", kind="mirror", owner="alice", vis=("alice",), cap=frozenset({"read"}),
            actions={"read_src": ActionSpec(name="read_src", effect="read",
                                            code="def run(state, args, ctx):\n    return {'result': ctx['sources'].get('board')}\n")},
        )
        composed = act(op="compose", args={"spec": mirror.to_dict(), "source_ids": ["board"]})
        self.assertTrue(composed["ok"], composed)
        self.assertTrue(act(op="unmount", args={"object_id": "board"})["ok"])
        self.assertIsNone(rt.kernel.get_entity("board"))
        clock.now = 2000.0
        ticked = act(op="advance_clock", args={"now": 2000.0})
        self.assertEqual((ticked["ok"], ticked["now"]), (True, 2000.0))
        snap = act(op="snapshot", args={})
        self.assertEqual(snap["kernel"]["now"], 2000.0)
        self.assertEqual({o["id"] for o in snap["objects"]}, {"board", "mirror"})
        self.assertEqual(snap["loop"], {"rules": [], "steps": 0})
        for res in (act(op="teleport", args={}), act(op="mount", args={})):
            self.assertFalse(res["ok"])

    def test_a_failed_seed_bootstrap_is_recorded_and_the_world_still_starts(self) -> None:
        class SeedBootstrapError(RuntimeError):
            pass

        def broken(kernel, registry, **_kw):
            raise SeedBootstrapError("seed id seed.calendar@alice is taken")

        rt = self.runtime(boot=broken)
        expected = {"ok": False, "error": "SeedBootstrapError", "reason": "seed id seed.calendar@alice is taken"}
        self.assertEqual(rt.bootstrap_receipt, expected)
        self.assertEqual(rt.observe()["bootstrap"], expected)
        self.assertEqual(rt.kernel.get_entity("alice").owner, "alice")
        self.assertTrue(rt.handle_tool_action(op="create", args={"spec": _board_spec().to_dict()})["ok"])
        self.assertTrue((self.root / "space" / WORLD_V2_STATE_DIR / LOOP_STATE_FILENAME).is_file())

    def test_invoke_hands_now_only_to_actions_that_read_it(self) -> None:
        clock = _Clock(1234.5)
        rt = self.runtime(clock=clock)
        spec = OpenObjectSpec(
            id="stamp", kind="stamp", owner="alice", vis=("alice",), cap=frozenset({"read", "reversible"}),
            payload={"at": None, "saw_now": None},
            actions={
                "stamp": ActionSpec(name="stamp", effect="reversible", code=(
                    "def run(state, args, ctx):\n"
                    "    return {'payload_patch': {'at': args.get('now')}, 'result': args.get('now')}\n")),
                "plain": ActionSpec(name="plain", effect="reversible", code=(
                    "def run(state, args, ctx):\n"
                    "    return {'payload_patch': {'saw_now': 'now' in args}, 'result': len(args)}\n")),
            },
        )
        act = rt.handle_tool_action
        self.assertTrue(act(op="create", args={"spec": spec.to_dict()})["ok"])
        cases = [{"action": "stamp", "args": {"now": 1.0}, "expect_ok": True, "expect_payload_subset": {"at": 1.0}}]
        self.assertTrue(act(op="test", args={"object_id": "stamp", "test_cases": cases})["ok"])
        self.assertTrue(act(op="mount", args={"object_id": "stamp"})["ok"])
        self.assertEqual(act(op="invoke", args={"object_id": "stamp", "action": "stamp"})["result"], 1234.5)
        self.assertEqual(act(op="invoke", args={"object_id": "stamp", "action": "stamp", "args": {"now": 9.0}})["result"], 9.0)
        plain = act(op="invoke", args={"object_id": "stamp", "action": "plain", "args": {"x": 1}})
        self.assertEqual((plain["ok"], plain["result"]), (True, 1), plain)
        self.assertIs(rt.kernel.get_entity("stamp").payload["saw_now"], False)
        bad = act(op="invoke", args={"object_id": "stamp", "action": "stamp", "args": [1]})
        self.assertEqual((bad["ok"], bad["error"]), (False, "invalid_args"))

    def test_capability_escalation_is_refused_on_every_op(self) -> None:
        rt = self.runtime(cap=("read", "reversible"))
        rt.handle_tool_action(op="create", args={"spec": _board_spec().to_dict()})
        rt.handle_tool_action(op="test", args={"object_id": "board", "test_cases": _ADD_CASES})
        rt.handle_tool_action(op="mount", args={"object_id": "board"})
        before = rt.kernel.boundary_refusals
        for op in TOOL_OPS:
            res = rt.handle_tool_action(op=op, args={"object_id": "board", "action": "add", "allowed_cap": ["read", "reversible", "irreversible"]})
            self.assertEqual((res["ok"], res.get("refused"), res.get("reason")), (False, True, "excess_cap"), op)
        self.assertEqual(rt.kernel.boundary_refusals, before + len(TOOL_OPS))
        # An object carrying an irreversible action, or granting a cap beyond the ceiling, never enters the world.
        burn = rt.handle_tool_action(op="create", args={"spec": _board_spec("pyre", burn=True).to_dict()})
        self.assertEqual((burn["ok"], burn.get("error")), (False, "capability_escalation"))
        grant = rt.handle_tool_action(op="create", args={"spec": _board_spec("hot", cap=CAP_TOKENS).to_dict()})
        self.assertFalse(grant["ok"])
        self.assertIsNone(rt.registry.get_object("hot"))
        self.assertIsNone(rt.registry.get_object("pyre"))
        self.assertEqual(rt.kernel.get_entity("board").payload["count"], 0)
        # Under the full ceiling the same spec is accepted: the refusal above is the ceiling's.
        wide = self.runtime("erin", root=self.root / "wide", cap=tuple(sorted(CAP_TOKENS)))
        self.assertTrue(wide.handle_tool_action(op="create", args={"spec": _board_spec("pyre", owner="erin", cap=CAP_TOKENS, burn=True).to_dict()})["ok"])
        # A read-only runtime cannot write at all.
        ro = self.runtime("carol", cap=("read",))
        res = ro.handle_tool_action(op="invoke", args={"object_id": "board", "action": "add"})
        self.assertEqual((res["ok"], res.get("reason")), (False, "unauthorized_reversible"))
        self.assertEqual(rt.kernel.get_entity("board").payload["count"], 0)
        with self.assertRaises(ValueError):
            self.runtime("dave", cap=("read", "root"))

    def test_co_located_agents_share_one_world_and_see_ripples(self) -> None:
        clock = _Clock()
        boot = _Bootstrapper()
        alice = self.runtime("alice", clock=clock, boot=boot)
        bob = self.runtime("bob", clock=clock, boot=boot)
        self.assertIs(alice.kernel, bob.kernel)
        self.assertIs(alice.registry, bob.registry)
        self.assertEqual(boot.calls[1]["peers"], ("alice",))
        alice.handle_tool_action(op="create", args={"spec": _board_spec().to_dict()})
        alice.handle_tool_action(op="test", args={"object_id": "board", "test_cases": _ADD_CASES})
        alice.handle_tool_action(op="mount", args={"object_id": "board"})
        first = bob.kernel.get_entity("bob").payload["exposed"]["board"]["version"]
        self.assertTrue(alice.handle_tool_action(op="invoke", args={"object_id": "board", "action": "add"})["ok"])
        self.assertGreater(bob.kernel.get_entity("bob").payload["exposed"]["board"]["version"], first)
        self.assertIn("board", bob.observe()["world"]["unread"])
        peek = bob.handle_tool_action(op="invoke", args={"object_id": "board", "action": "peek"})
        self.assertEqual((peek["ok"], peek["result"]), (True, 1))
        # A private object stays private: bob neither sees nor touches it.
        secret = _board_spec("secret", vis=("alice",))
        alice.handle_tool_action(op="create", args={"spec": secret.to_dict()})
        alice.handle_tool_action(op="test", args={"object_id": "secret", "test_cases": _ADD_CASES})
        alice.handle_tool_action(op="mount", args={"object_id": "secret"})
        self.assertNotIn("secret", [o["id"] for o in bob.handle_tool_action(op="list_objects", args={})["objects"]])
        denied = bob.handle_tool_action(op="invoke", args={"object_id": "secret", "action": "add"})
        self.assertEqual((denied["ok"], denied.get("reason")), (False, "cross_vis"))
        self.assertEqual(alice.kernel.get_entity("secret").payload["count"], 0)
        # Another root is another world.
        elsewhere = self.runtime("bob", root=self.root / "other", clock=clock)
        self.assertIsNot(elsewhere.kernel, alice.kernel)

    def test_restart_restores_entities_mounted_objects_and_loop_rules(self) -> None:
        clock = _Clock()
        rt = self.runtime(clock=clock, boot=_Bootstrapper())
        rt.handle_tool_action(op="create", args={"spec": _board_spec().to_dict()})
        rt.handle_tool_action(op="test", args={"object_id": "board", "test_cases": _ADD_CASES})
        rt.handle_tool_action(op="mount", args={"object_id": "board"})
        rt.handle_tool_action(op="invoke", args={"object_id": "board", "action": "add", "args": {"step": 7}})
        receipt = rt.tick(model_step=lambda ctx: {"action": "invoke_object"}, now=1500.0)
        self.assertEqual((receipt["llm_calls"], receipt["receipts"][0]["path"]), (1, "model_fallback"))
        before = {e.id: (e.version, e.payload.get("count")) for e in rt.kernel.list_entities()}
        objects = [(o["id"], o["mounted"]) for o in rt.registry.list_objects(mounted_only=False)]
        rules = rt.loop.list_rules()
        version = rt.kernel.version
        self.restart()
        back = self.runtime(clock=clock, boot=_Bootstrapper())
        self.assertIsNot(back.kernel, rt.kernel)
        self.assertEqual({e.id: (e.version, e.payload.get("count")) for e in back.kernel.list_entities()}, before)
        self.assertEqual([(o["id"], o["mounted"]) for o in back.registry.list_objects(mounted_only=False)], objects)
        self.assertEqual(back.loop.list_rules(), rules)
        self.assertEqual(back.kernel.version, version)
        again = back.handle_tool_action(op="invoke", args={"object_id": "board", "action": "add"})
        self.assertEqual((again["ok"], again["result"]), (True, 8))
        stored = json.loads((self.root / "space" / WORLD_V2_STATE_DIR / LOOP_STATE_FILENAME).read_text(encoding="utf-8"))
        self.assertEqual(stored["schema"], "world-v2-loop-state")
        self.assertEqual(stored["agents"]["alice"]["rules"], rules)

    def test_loop_states_of_co_located_agents_are_kept_apart(self) -> None:
        clock = _Clock()
        alice = self.runtime("alice", clock=clock)
        bob = self.runtime("bob", clock=clock)
        alice.tick(model_step=lambda ctx: {"action": "a"}, now=1100.0)
        bob.tick(now=1200.0)
        self.restart()
        a2 = self.runtime("alice", clock=clock)
        b2 = self.runtime("bob", clock=clock)
        self.assertEqual(len(a2.loop.list_rules()), 1)
        self.assertEqual(b2.loop.list_rules(), [])

    def test_tick_advances_the_clock_and_steps_the_loop(self) -> None:
        clock = _Clock()
        rt = self.runtime(clock=clock)
        expiring = _board_spec("note", vis=("alice",), expires_at=1050.0)
        rt.handle_tool_action(op="create", args={"spec": expiring.to_dict()})
        rt.handle_tool_action(op="test", args={"object_id": "note", "test_cases": _ADD_CASES})
        rt.handle_tool_action(op="mount", args={"object_id": "note"})
        out = rt.tick(now=1100.0)
        self.assertEqual((out["ok"], out["now"], out["llm_calls"]), (True, 1100.0, 0))
        self.assertEqual(rt.kernel.get_entity("note").state, "stale")
        self.assertGreater(out["world_version"], out["world_version_before"])
        self.assertEqual(rt.loop.steps, [1100.0])
        clock.now = 1300.0
        self.assertEqual(rt.tick()["now"], 1300.0)

    def test_defaults_import_the_sibling_slices_lazily(self) -> None:
        rt = WorldV2Runtime(root_dir=self.root / "solo", agent_id="solo", clock=_Clock())
        has_loop = importlib.util.find_spec("harness_agent.runtime.world_loop") is not None
        has_seed = importlib.util.find_spec("harness_agent.places.seed_objects") is not None
        self.assertEqual(rt.loop is not None, has_loop)
        self.assertEqual(rt.bootstrap_receipt is not None, has_seed)
        out = rt.tick(now=1001.0)
        self.assertTrue(out["ok"])
        if not has_loop:
            self.assertEqual((out["receipts"], out["llm_calls"]), ([], 0))
            self.assertFalse((self.root / "solo" / WORLD_V2_STATE_DIR / LOOP_STATE_FILENAME).exists())

    def test_unreadable_world_fails_loudly_instead_of_starting_empty(self) -> None:
        state_dir = self.root / "space" / WORLD_V2_STATE_DIR
        state_dir.mkdir(parents=True)
        (state_dir / KERNEL_STATE_FILENAME).write_text("{not json", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.runtime()
        self.assertEqual((state_dir / KERNEL_STATE_FILENAME).read_text(encoding="utf-8"), "{not json")


class LifeWorldV2WiringTests(_Base):
    def setUp(self) -> None:
        super().setUp()
        self._old_env = {k: os.environ.get(k) for k in ("HARNESS_HOME", "HARNESS_DATA", "HARNESS_CACHE")}
        os.environ["HARNESS_HOME"] = str(self.root / "home")
        os.environ["HARNESS_DATA"] = str(self.root / "data")
        os.environ["HARNESS_CACHE"] = str(self.root / "cache")
        self._closables: list = []

    def tearDown(self) -> None:
        for obj in reversed(self._closables):
            try:
                obj.close()
            except Exception:
                pass
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        super().tearDown()

    def _life(self, name: str, *, commons=None, clock=None):
        from harness_agent.memory.state import Identity
        from harness_agent.runtime.life import Life

        class _Model:
            model = "stub"
            provider = "stub"

            def __call__(self, *a, **k):
                return "ok"

            def close(self):
                return None

        ident = Identity(name)
        ident.set_setting("daily_budget", 0.0)
        stub = _Model()
        life = Life(ident, model=lambda *_a, **_k: stub, clock=clock or _Clock(1_750_000_000.0), orient_on_start=False, commons_space=commons)
        life.start()
        if commons is not None:
            life.attach_commons(commons, connect_place=False)
        life.paused = True
        self._closables.append(life)
        return life, ident

    def test_life_mounts_world_v2_and_binds_the_action_hook(self) -> None:
        from harness_agent.places.chats import MAIN

        life, ident = self._life("alice")
        self.assertIsInstance(life.world_v2, WorldV2Runtime)
        self.assertEqual(life.world_v2.root_dir, ident.directory)
        self.assertTrue((ident.directory / WORLD_V2_STATE_DIR / KERNEL_STATE_FILENAME).is_file())
        self.assertEqual(life.hooks["action:world_v2"], life.world_v2_action)
        self.assertEqual(life.hooks["tick:world_v2"], life._world_v2_tick)
        # Contract form and the standard hook surface form both reach the same runtime.
        self.assertTrue(life.world_v2_action("create", spec=_board_spec(owner="alice").to_dict())["ok"])
        hook = life.hooks["action:world_v2"]
        self.assertTrue(hook(MAIN, {"op": "test", "args": {"object_id": "board", "test_cases": _ADD_CASES}})["ok"])
        self.assertTrue(hook(MAIN, {"op": "mount", "object_id": "board"})["ok"])
        res = hook(MAIN, {"op": "invoke", "args": {"object_id": "board", "action": "add", "args": {"step": 3}}})
        self.assertEqual((res["ok"], res["result"]), (True, 3))
        self.assertEqual(hook(MAIN, {"op": "create", "args": {"spec": _board_spec("pyre", burn=True).to_dict()}})["error"], "capability_escalation")
        # chats.db is untouched and readable alongside the world.
        db = ident.directory / "sessions" / "chats.db"
        self.assertTrue(db.is_file())
        with sqlite3.connect(db) as conn:
            self.assertGreaterEqual(conn.execute("select count(*) from sqlite_master").fetchone()[0], 1)
        life.chats.record(MAIN, "life", state="checked")

    def test_the_model_facing_tool_schema_is_strict_and_matches_the_ops(self) -> None:
        from harness_agent.runtime.session import _LIFE_TOOL_METADATA

        _desc, schema = _LIFE_TOOL_METADATA["world_v2"]
        self.assertIs(schema["additionalProperties"], False)
        self.assertEqual(tuple(schema["properties"]["op"]["enum"]), TOOL_OPS)
        self.assertEqual(schema["required"], ["op"])

    def test_world_tick_hook_is_paced_and_respects_pause(self) -> None:
        life, _ = self._life("alice")
        version = life.world_v2.kernel.version
        life._world_v2_tick(1_750_000_100.0)  # paused: nothing happens
        self.assertIsNone(life._world_v2_last_tick)
        life.paused = False
        try:
            life._world_v2_tick(1_750_000_100.0)
            self.assertEqual(life._world_v2_last_tick, 1_750_000_100.0)
            life._world_v2_tick(1_750_000_110.0)  # inside the pacing window
            self.assertEqual(life._world_v2_last_tick, 1_750_000_100.0)
            life._world_v2_tick(1_750_000_100.0 + life.WORLD_V2_TICK_S)
            self.assertEqual(life._world_v2_last_tick, 1_750_000_100.0 + life.WORLD_V2_TICK_S)
        finally:
            life.paused = True
        self.assertGreaterEqual(life.world_v2.kernel.version, version)

    def test_lives_on_one_commons_share_the_world(self) -> None:
        from harness_agent.places.commons import CommonsSpace

        commons = CommonsSpace(self.root / "shared-commons")
        self._closables.append(commons)
        alice, _ = self._life("alice", commons=commons)
        bob, _ = self._life("bob", commons=commons)
        self.assertIs(alice.world_v2.kernel, bob.world_v2.kernel)
        self.assertEqual(alice.world_v2.root_dir.resolve(), Path(commons.root).resolve())
        self.assertTrue(alice.world_v2_action("create", spec=_board_spec(owner="alice").to_dict())["ok"])
        alice.world_v2_action("test", object_id="board", test_cases=_ADD_CASES)
        alice.world_v2_action("mount", object_id="board")
        alice.world_v2_action("invoke", object_id="board", action="add")
        self.assertIn("board", bob.world_v2_action("observe")["world"]["ids"])
        self.assertEqual(bob.world_v2_action("invoke", object_id="board", action="peek")["result"], 1)

    def test_an_unreadable_world_leaves_life_running(self) -> None:
        from harness_agent.memory.state import Identity

        ident = Identity("broken")
        state_dir = ident.directory / WORLD_V2_STATE_DIR
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / KERNEL_STATE_FILENAME).write_text("{not json", encoding="utf-8")
        life, _ = self._life("broken")
        self.assertIsNone(life.world_v2)
        res = life.world_v2_action("observe")
        self.assertEqual(res["error"], "world_v2_unavailable")
        self.assertIn("unreadable world state", res["reason"])
        life._world_v2_tick(1_750_000_100.0)  # no runtime: a no-op, not a crash


if __name__ == "__main__":
    unittest.main()
