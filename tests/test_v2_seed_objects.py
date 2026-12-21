"""Ghost Bot v2 Milestone 4A: the five seed objects (`places/seed_objects.py`).

Everything here runs on the real `WorldKernel` and the real `OpenObjectRegistry`. The seeds
are ordinary open objects; the tests check that what the contract asks of them (expiry
through the clock, staleness through `refs`, refusal across `vis`, exposure to peers,
lossless restart, idempotent bootstrap) comes out of the five kernel rules.
"""

from __future__ import annotations

import ast
import inspect
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from harness_agent.places import seed_objects as so
from harness_agent.places.open_objects import (
    OpenObjectRegistry,
    OpenObjectSpec,
    validate_action_code,
    validate_declarative_view,
    validate_open_object_spec,
)
from harness_agent.places.seed_objects import (
    SEED_OBJECT_IDS,
    SeedBootstrapError,
    bootstrap_personal_world,
    build_calendar_spec,
    build_direct_chat_spec,
    build_moments_stream_spec,
    build_wearable_seed_spec,
    build_web_feed_spec,
    build_workbench_spec,
    resolve_vis,
    seed_object_id,
    seed_test_cases,
)
from harness_agent.places.world_kernel import PUBLIC_VIS, Entity, WorldKernel

CAP = frozenset({"read", "reversible"})
ACTIONS = {
    "seed.web_feed": {"ingest_item": "reversible", "mark_read": "reversible", "list_unread": "read"},
    "seed.workbench": {"record_artifact": "reversible", "run_check": "reversible", "link_dep": "reversible"},
    "seed.direct_chat": {"post_message": "reversible", "ack_read": "reversible", "set_topic": "reversible"},
    "seed.moments_stream": {"publish_post": "reversible", "react_post": "reversible", "bookmark_post": "reversible"},
    "seed.calendar": {
        "schedule_commitment": "reversible", "complete_commitment": "reversible", "snooze_commitment": "reversible",
    },
}


class Clock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def all_specs(owner: str = "alice") -> dict[str, OpenObjectSpec]:
    return {
        "seed.web_feed": build_web_feed_spec(owner=owner),
        "seed.workbench": build_workbench_spec(owner=owner),
        "seed.direct_chat": build_direct_chat_spec(owner=owner, participants=("bob",)),
        "seed.moments_stream": build_moments_stream_spec(owner=owner),
        "seed.calendar": build_calendar_spec(owner=owner),
    }


class SeedWorldCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.clock = Clock()
        self.kernel, self.registry = self.open_world()

    def open_world(self) -> tuple[WorldKernel, OpenObjectRegistry]:
        kernel = WorldKernel(self.root / "kernel.json", clock=self.clock)
        return kernel, OpenObjectRegistry(kernel, state_path=self.root / "objects.json")

    def boot(self, agent: str, *peers: str, **extra) -> dict:
        return bootstrap_personal_world(
            self.kernel, self.registry, agent_id=agent, now=self.clock.now, peers=peers, **extra,
        )

    def invoke(self, actor: str, object_id: str, action: str, **args) -> dict:
        return self.registry.invoke(actor, object_id, action, args, allowed_cap=CAP)

    def done(self, actor: str, object_id: str, action: str, **args) -> dict:
        out = self.invoke(actor, object_id, action, **args)
        self.assertTrue(out["ok"], out)
        return out

    def entity(self, entity_id: str) -> Entity:
        ent = self.kernel.get_entity(entity_id)
        self.assertIsNotNone(ent, entity_id)
        return ent

    def exposed(self, holder: str) -> dict:
        return self.entity(holder).payload.get("exposed", {})

    def tick(self, now: float) -> list[dict]:
        self.clock.now = now
        return self.kernel.advance_clock(now)


class FrozenInterfaceTests(unittest.TestCase):
    def test_seed_names_and_signatures_match_the_contract(self):
        self.assertEqual(SEED_OBJECT_IDS, (
            "seed.web_feed", "seed.workbench", "seed.direct_chat", "seed.moments_stream", "seed.calendar",
        ))
        expected = {
            build_web_feed_spec: {"owner": inspect.Parameter.empty, "vis": "private", "now": 0.0},
            build_workbench_spec: {"owner": inspect.Parameter.empty, "vis": "private"},
            build_direct_chat_spec: {"owner": inspect.Parameter.empty, "participants": ()},
            build_moments_stream_spec: {"owner": inspect.Parameter.empty, "vis": "public"},
            build_calendar_spec: {"owner": inspect.Parameter.empty, "vis": "private"},
            build_wearable_seed_spec: {
                "object_id": inspect.Parameter.empty, "owner": inspect.Parameter.empty,
                "anchor": inspect.Parameter.empty, "geometry": inspect.Parameter.empty,
            },
        }
        for builder, params in expected.items():
            with self.subTest(builder=builder.__name__):
                found = inspect.signature(builder).parameters
                self.assertEqual({name: p.default for name, p in found.items()}, params)
                self.assertTrue(all(p.kind is inspect.Parameter.KEYWORD_ONLY for p in found.values()))
        boot = inspect.signature(bootstrap_personal_world).parameters
        self.assertEqual(list(boot), ["kernel", "registry", "agent_id", "cap_ceiling", "now", "peers"])
        self.assertEqual(
            {name: boot[name].default for name in ("cap_ceiling", "now", "peers")},
            {"cap_ceiling": ("read", "reversible"), "now": 0.0, "peers": ()},
        )
        self.assertTrue(all(
            boot[name].kind is inspect.Parameter.KEYWORD_ONLY for name in ("agent_id", "cap_ceiling", "now", "peers")
        ))

    def test_every_seed_is_a_valid_open_object_with_sandboxed_actions_and_a_declarative_view(self):
        specs = dict(all_specs())
        specs["seed.wearable"] = build_wearable_seed_spec(
            object_id="lens@alice", owner="alice", anchor="eye.left", geometry={"radius": 0.5, "tilt": [0, 0, 1]},
        )
        for name, spec in specs.items():
            with self.subTest(seed=name):
                self.assertIsInstance(spec, OpenObjectSpec)
                self.assertEqual(validate_open_object_spec(spec), (True, ""))
                self.assertEqual(validate_declarative_view(spec.view, spec.actions.keys()), (True, ""))
                self.assertEqual(spec.cap, CAP)
                self.assertEqual(spec.owner, "alice")
                for action in spec.actions.values():
                    self.assertEqual(validate_action_code(action.code), (True, ""), action.name)
                    self.assertIn(action.effect, spec.cap)
                self.assertEqual(sorted(spec.view["actions"]), sorted(spec.actions))
                # Every self-test case names an action the seed has, and one of them is a refusal.
                cases = seed_test_cases(name)
                self.assertTrue({case["action"] for case in cases} <= set(spec.actions))
                self.assertTrue(any(case["expect_ok"] is False for case in cases))
            if name in ACTIONS:
                self.assertEqual({a.name: a.effect for a in spec.actions.values()}, ACTIONS[name])
                self.assertEqual(spec.id, seed_object_id(name, "alice"))
                self.assertEqual(spec.id, f"{name}@alice")

    def test_vis_strings_map_onto_the_kernel_lattice(self):
        self.assertEqual(resolve_vis("private", "alice"), ("alice",))
        self.assertEqual(resolve_vis("public", "alice"), (PUBLIC_VIS,))
        self.assertEqual(resolve_vis("members:carol, bob,carol", "alice"), ("alice", "bob", "carol"))
        for bad in ("", "friends", "members:", "members: , ", "members:bob,*", None, 3):
            with self.subTest(vis=bad), self.assertRaises(ValueError):
                resolve_vis(bad, "alice")
        self.assertEqual(build_web_feed_spec(owner="alice", vis="members:bob").vis, ("alice", "bob"))
        self.assertEqual(build_calendar_spec(owner="alice", vis="public").vis, (PUBLIC_VIS,))
        self.assertEqual(build_direct_chat_spec(owner="alice").vis, ("alice",))
        self.assertEqual(
            build_direct_chat_spec(owner="alice", participants=("carol", "bob", "alice")).vis,
            ("alice", "bob", "carol"),
        )
        with self.assertRaises(ValueError):
            build_direct_chat_spec(owner="alice", participants=(PUBLIC_VIS,))

    def test_the_module_reaches_the_kernel_only_to_read_and_to_create_the_agents_own_entity(self):
        tree = ast.parse(inspect.getsource(so))
        kernel_calls = sorted({
            node.func.attr for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name) and node.func.value.id == "kernel"
        })
        self.assertEqual(kernel_calls, ["create_entity", "get_entity"])
        creates = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "create_entity"
        ]
        self.assertEqual(len(creates), 1)


class BootstrapTests(SeedWorldCase):
    def test_bootstrap_makes_an_individual_and_mounts_five_seeds_through_the_registry(self):
        before = self.kernel.version
        result = self.boot("alice", "bob")
        ids = [f"{name}@alice" for name in SEED_OBJECT_IDS]
        self.assertEqual(result["self_entity_id"], "alice")
        self.assertEqual(result["mounted"], ids)
        self.assertEqual(result["already_mounted"], [])
        self.assertEqual(result["left_unmounted"], [])
        self.assertEqual(result["objects"], dict(zip(SEED_OBJECT_IDS, ids)))
        self.assertEqual(result["world_version"], self.kernel.version)
        self.assertEqual(self.kernel.version, before + 6)  # the agent, then one mount per seed

        me = self.entity("alice")
        self.assertEqual((me.owner, me.id), ("alice", "alice"))  # an individual: it owns itself
        self.assertEqual(self.kernel.observe("alice")["self"]["id"], "alice")
        self.assertIn("alice", self.kernel.observe("somebody else")["ids"])  # present to whoever looks

        specs = all_specs()
        for name, object_id in result["objects"].items():
            with self.subTest(seed=name):
                record = self.registry.get_object(object_id)
                self.assertTrue(record["mounted"] and record["test_passed"])
                self.assertEqual(
                    [receipt["event"] for receipt in record["audit_receipts"]], ["create", "test_passed", "mount"],
                )
                self.assertEqual(record["test_hash"], record["spec_hash"])
                ent = self.entity(object_id)
                self.assertEqual((ent.owner, ent.kind, ent.cap, ent.version), ("alice", name, CAP, 1))
                self.assertEqual(ent.vis, specs[name].vis)
                # The seed is exposed to its owner like any other change in the world.
                self.assertEqual(self.exposed("alice")[object_id]["version"], 1)

    def test_a_second_bootstrap_changes_nothing_in_process_or_after_restart(self):
        first = self.boot("alice", "bob")
        objects = first["objects"]
        self.done("alice", objects["seed.web_feed"], "ingest_item", item_id="n1", title="one", body="b", ttl_s=60)
        self.done("alice", objects["seed.calendar"], "schedule_commitment", cid="c1", title="call", due_at=1500.0)
        self.done("alice", objects["seed.direct_chat"], "post_message", text="hello")
        self.done("alice", objects["seed.moments_stream"], "publish_post", post_id="p1", text="out")
        self.done("alice", objects["seed.workbench"], "record_artifact", name="a", digest="d1",
                  refs=[objects["seed.web_feed"]])
        ids = ["alice", *objects.values()]
        snapshot = {eid: self.entity(eid).to_dict() for eid in ids}
        version = self.kernel.version
        self.assertTrue(all(snapshot[oid]["version"] >= 2 for oid in objects.values()))

        again = self.boot("alice", "bob")
        self.assertEqual(again["mounted"], [])
        self.assertEqual(again["already_mounted"], list(objects.values()))
        self.assertEqual(again["world_version"], version)
        self.assertEqual({eid: self.entity(eid).to_dict() for eid in ids}, snapshot)

        # Restart: both the kernel and the registry are rebuilt from disk.
        self.kernel, self.registry = self.open_world()
        self.assertEqual({eid: self.entity(eid).to_dict() for eid in ids}, snapshot)
        after = self.boot("alice", "bob")
        self.assertEqual(after["mounted"], [])
        self.assertEqual(after["already_mounted"], list(objects.values()))
        self.assertEqual(after["world_version"], version)
        self.assertEqual({eid: self.entity(eid).to_dict() for eid in ids}, snapshot)
        for object_id in objects.values():
            self.assertTrue(self.registry.get_object(object_id)["mounted"])
        # The restored seeds still act.
        out = self.done("alice", objects["seed.calendar"], "complete_commitment", cid="c1")
        self.assertEqual(out["version"], snapshot[objects["seed.calendar"]]["version"] + 1)
        self.assertEqual(self.done("alice", objects["seed.web_feed"], "list_unread")["result"]["count"], 1)

    def test_two_agents_in_one_world_each_get_their_own_seeds(self):
        alice = self.boot("alice", "bob")
        kept = {oid: self.entity(oid).to_dict() for oid in alice["objects"].values()}
        bob = self.boot("bob", "alice")
        self.assertEqual(bob["mounted"], [f"{name}@bob" for name in SEED_OBJECT_IDS])
        self.assertEqual(set(alice["objects"].values()) & set(bob["objects"].values()), set())
        # Bob arriving leaves Alice's objects as they were (receipts of exposure aside).
        for object_id, row in kept.items():
            now = self.entity(object_id).to_dict()
            self.assertEqual((now["version"], now["owner"], now["state"]), (row["version"], "alice", row["state"]))
        self.assertEqual(self.entity("seed.calendar@bob").owner, "bob")
        # Neither can act on the other's private seeds.
        refusals = self.kernel.boundary_refusals
        out = self.invoke("bob", "seed.calendar@alice", "schedule_commitment", cid="x", title="t", due_at=1.0)
        self.assertEqual((out["ok"], out["error"]), (False, "boundary_denied"))
        self.assertEqual(self.kernel.boundary_refusals, refusals + 1)
        self.assertEqual(self.entity("seed.calendar@alice").payload["commitments"], {})

    def test_bootstrap_never_takes_over_what_belongs_to_somebody_else(self):
        self.boot("eve")
        # Somebody else already holds the entity id of the agent.
        made = self.kernel.create_entity(Entity(id="carol", kind="thing", owner="eve", cap=CAP), actor_id="eve")
        self.assertTrue(made["ok"])
        with self.assertRaises(SeedBootstrapError):
            self.boot("carol")
        self.assertEqual(self.entity("carol").owner, "eve")
        self.assertIsNone(self.registry.get_object("seed.web_feed@carol"))

        # Somebody else mounted an object under the id of one of the agent's seeds.
        squat = replace(build_calendar_spec(owner="eve", vis="public"), id="seed.calendar@dave")
        self.assertTrue(self.registry.create("eve", squat, allowed_cap=CAP)["ok"])
        self.assertTrue(self.registry.test("eve", squat.id, seed_test_cases("seed.calendar"))["ok"])
        self.assertTrue(self.registry.mount("eve", squat.id, allowed_cap=CAP)["ok"])
        with self.assertRaises(SeedBootstrapError) as caught:
            self.boot("dave")
        self.assertEqual(caught.exception.detail, "eve")
        self.assertEqual(self.entity("seed.calendar@dave").owner, "eve")

    def test_a_seed_the_agent_removed_or_replaced_stays_that_way(self):
        objects = self.boot("alice")["objects"]
        calendar, feed = objects["seed.calendar"], objects["seed.web_feed"]
        self.assertTrue(self.registry.unmount("alice", calendar, allowed_cap=CAP)["ok"])
        # The agent replaces its feed with an object of its own under the same id.
        self.assertTrue(self.registry.unmount("alice", feed, allowed_cap=CAP)["ok"])
        own = build_wearable_seed_spec(object_id=feed, owner="alice", anchor="desk", geometry={"w": 1})
        self.assertTrue(self.registry.create("alice", own, allowed_cap=CAP)["ok"])
        self.assertTrue(self.registry.test("alice", feed, seed_test_cases("seed.wearable"))["ok"])
        self.assertTrue(self.registry.mount("alice", feed, allowed_cap=CAP)["ok"])

        for _ in range(2):
            again = self.boot("alice")
            self.assertEqual(again["mounted"], [])
            self.assertEqual(again["left_unmounted"], [calendar])
            self.assertIn(feed, again["already_mounted"])
            self.assertIsNone(self.kernel.get_entity(calendar))
            self.assertEqual(self.entity(feed).kind, "seed.wearable")
            self.kernel, self.registry = self.open_world()

    def test_an_agent_that_cannot_write_is_an_onlooker_with_nothing_created(self):
        seeds = [f"{name}@carol" for name in SEED_OBJECT_IDS]
        for ceiling in (("read",), ("reversible",), ("read", "irreversible"), ()):
            with self.subTest(ceiling=ceiling):
                result = self.boot("carol", cap_ceiling=ceiling)
                self.assertEqual(result["withheld"], ["carol", *seeds])
                self.assertEqual((result["mounted"], result["already_mounted"]), ([], []))
                self.assertEqual(result["self_entity_id"], "carol")
        # Nothing was created, and nothing was asked of the world: no refusal was provoked either.
        self.assertEqual(self.kernel.list_entities(), [])
        self.assertEqual(self.registry.list_objects(mounted_only=False), [])
        self.assertEqual((self.kernel.version, self.kernel.boundary_refusals), (0, 0))
        # What is already there is reported as it is; the missing part stays withheld.
        objects = self.boot("carol")["objects"]
        self.assertTrue(self.registry.unmount("carol", objects["seed.workbench"], allowed_cap=CAP)["ok"])
        version = self.kernel.version
        again = self.boot("carol", cap_ceiling=("read",))
        self.assertEqual(again["already_mounted"], [oid for oid in seeds if oid != objects["seed.workbench"]])
        self.assertEqual((again["left_unmounted"], again["withheld"]), ([objects["seed.workbench"]], []))
        self.assertEqual(self.kernel.version, version)
        for bad in ("", "  ", PUBLIC_VIS):
            with self.subTest(agent=bad), self.assertRaises(ValueError):
                self.boot(bad)

    def test_bootstrap_raises_on_whatever_else_it_cannot_do(self):
        self.assertTrue(self.kernel.create_entity(Entity(id="zed", kind="agent", owner="zed"), actor_id="zed")["ok"])
        # A refusal from the registry is not swallowed.
        refusal = {"ok": False, "error": "kernel_create_refused", "reason": "probe"}
        with mock.patch.object(self.registry, "mount", return_value=refusal):
            with self.assertRaises(SeedBootstrapError) as caught:
                self.boot("zed")
        self.assertEqual(caught.exception.detail, refusal)
        self.assertEqual(self.registry.list_objects(), [])
        # The half-made seed is finished by the next call.
        self.assertEqual(self.boot("zed")["mounted"], [f"{name}@zed" for name in SEED_OBJECT_IDS])
        # An entity under a seed's id that the registry knows nothing about is left alone, loudly.
        stray = Entity(id="seed.web_feed@yan", kind="thing", owner="yan", payload={"keep": 1})
        self.assertTrue(self.kernel.create_entity(stray, actor_id="yan")["ok"])
        with self.assertRaises(SeedBootstrapError):
            self.boot("yan")
        self.assertEqual(self.entity("seed.web_feed@yan").payload["keep"], 1)
        self.assertIsNone(self.registry.get_object("seed.web_feed@yan"))


class RippleTests(SeedWorldCase):
    def setUp(self) -> None:
        super().setUp()
        self.objects = self.boot("alice", "bob")["objects"]
        self.boot("bob", "alice")
        self.boot("carol")
        self.feed = self.objects["seed.web_feed"]
        self.bench = self.objects["seed.workbench"]
        self.chat = self.objects["seed.direct_chat"]
        self.stream = self.objects["seed.moments_stream"]
        self.calendar = self.objects["seed.calendar"]

    def test_a_due_commitment_flips_through_the_clock_and_is_exposed(self):
        out = self.done("alice", self.calendar, "schedule_commitment", cid="c1", title="call", due_at=1100.0)
        self.assertEqual((out["state"], out["expires_at"]), ("ok", 1100.0))
        self.done("alice", self.calendar, "schedule_commitment", cid="c2", title="later", due_at=1300.0)
        self.assertEqual(self.entity(self.calendar).expires_at, 1100.0)  # the earliest open one
        self.kernel.advance_watermark("alice", self.kernel.version)

        self.assertEqual(self.tick(1050.0), [])  # not yet
        self.assertEqual(self.entity(self.calendar).state, "ok")
        events = self.tick(1100.0)
        self.assertEqual([(e["type"], e["entity_id"]) for e in events], [("expired", self.calendar)])
        cal = self.entity(self.calendar)
        self.assertEqual((cal.state, cal.payload["expired_at"]), ("stale", 1100.0))
        seen = self.exposed("alice")[self.calendar]
        self.assertEqual((seen["state"], seen["version"], seen["by"]), ("stale", cal.version, ""))
        self.assertEqual(self.kernel.observe("alice")["unread"], [self.calendar])
        self.assertNotIn(self.calendar, self.exposed("bob"))  # a private calendar reaches its owner only

        # Completing what was due re-arms the calendar on the next open commitment.
        out = self.done("alice", self.calendar, "complete_commitment", cid="c1")
        self.assertEqual((out["state"], out["expires_at"]), ("ok", 1300.0))
        self.assertEqual(out["result"]["overdue"], [])
        out = self.done("alice", self.calendar, "snooze_commitment", cid="c2", new_due_at=1400.0)
        self.assertEqual(out["expires_at"], 1400.0)
        self.assertEqual(self.tick(1300.0), [])
        self.assertEqual(len(self.tick(1400.0)), 1)
        self.assertEqual(self.entity(self.calendar).state, "stale")
        # A commitment that is already overdue keeps the calendar stale without firing again.
        out = self.done("alice", self.calendar, "schedule_commitment", cid="c3", title="late", due_at=1350.0)
        self.assertEqual((out["state"], out["result"]["overdue"], out["expires_at"]), ("stale", ["c2", "c3"], None))
        self.assertEqual(self.tick(1500.0), [])
        for bad in ({"cid": "c1"}, {"cid": "nope"}):
            refused = self.invoke("alice", self.calendar, "complete_commitment", **bad)
            self.assertEqual((refused["ok"], refused["error"]), (False, "action_runtime_error"))

    def test_an_artifact_built_on_the_feed_goes_stale_when_the_feed_moves(self):
        self.done("alice", self.feed, "ingest_item", item_id="n1", title="one", body="")
        self.done("alice", self.bench, "record_artifact", name="digest", digest="d1", refs=[self.feed])
        self.done("alice", self.bench, "record_artifact", name="notes", digest="n1")
        bench = self.entity(self.bench)
        self.assertEqual((bench.state, bench.refs), ("ok", (self.feed,)))
        out = self.done("alice", self.bench, "run_check", name="digest", passed=True, summary="fine")
        self.assertEqual((out["state"], out["result"]["stale"]), ("ok", {}))
        version = self.entity(self.bench).version
        self.kernel.advance_watermark("alice", self.kernel.version)

        # The feed moves; no workbench action runs. The kernel carries the mark over `refs`.
        self.done("alice", self.feed, "ingest_item", item_id="n2", title="two", body="")
        bench = self.entity(self.bench)
        self.assertEqual((bench.state, bench.payload["stale_refs"], bench.version), ("stale", [self.feed], version + 1))
        self.assertEqual(self.exposed("alice")[self.bench]["state"], "stale")

        # The workbench knows which artifact is behind: the one built on the feed, not the other.
        out = self.done("alice", self.bench, "run_check", name="digest", passed=True, summary="rerun")
        self.assertEqual((out["state"], out["result"]["stale"]), ("stale", {"digest": [self.feed]}))
        self.assertTrue(self.entity(self.bench).payload["checks"]["digest"]["stale"])
        # Rebuilding it against the feed as it is now ends the staleness.
        out = self.done("alice", self.bench, "record_artifact", name="digest", digest="d2", refs=[self.feed])
        self.assertEqual((out["state"], out["result"]["stale"]), ("ok", {}))
        self.assertNotIn("stale_refs", self.entity(self.bench).payload)

        # Two artifacts on the feed: rebuilding one leaves the other behind, and the one that was
        # rebuilt falls behind again when the feed moves while the workbench is still stale.
        self.done("alice", self.bench, "record_artifact", name="index", digest="i1", refs=[self.feed])
        self.done("alice", self.feed, "ingest_item", item_id="n3", title="three", body="")
        out = self.done("alice", self.bench, "record_artifact", name="digest", digest="d3", refs=[self.feed])
        self.assertEqual((out["state"], out["result"]["stale"]), ("stale", {"index": [self.feed]}))
        self.done("alice", self.feed, "ingest_item", item_id="n4", title="four", body="")
        out = self.done("alice", self.bench, "run_check", name="notes", passed=True, summary="")
        self.assertEqual(out["result"]["stale"], {"digest": [self.feed], "index": [self.feed]})
        for name in ("digest", "index"):
            out = self.done("alice", self.bench, "record_artifact", name=name, digest="z", refs=[self.feed])
        self.assertEqual((out["state"], out["result"]["stale"]), ("ok", {}))

        # A linked dependency ripples the same way, and linking it again acknowledges the move.
        self.done("alice", self.bench, "link_dep", dep_entity_id=self.calendar)
        self.assertEqual(self.entity(self.bench).refs, (self.calendar, self.feed))
        self.done("alice", self.calendar, "schedule_commitment", cid="c1", title="t", due_at=5000.0)
        self.assertEqual(self.entity(self.bench).state, "stale")
        out = self.done("alice", self.bench, "run_check", name="notes", passed=False, summary="")
        self.assertEqual((out["state"], out["result"]["moved_deps"], out["result"]["stale"]), ("stale", [self.calendar], {}))
        out = self.done("alice", self.bench, "link_dep", dep_entity_id=self.calendar)
        self.assertEqual((out["state"], out["result"]["moved_deps"]), ("ok", []))
        # A reference to something the actor cannot see is refused by the boundary guard.
        refusals = self.kernel.boundary_refusals
        out = self.invoke("alice", self.bench, "link_dep", dep_entity_id="seed.calendar@bob")
        self.assertFalse(out["ok"])
        self.assertEqual(self.kernel.boundary_refusals, refusals + 1)
        self.assertEqual(self.entity(self.bench).refs, (self.calendar, self.feed))

    def test_a_feed_item_with_a_ttl_expires_through_the_clock(self):
        out = self.done("alice", self.feed, "ingest_item", item_id="n1", title="soon", body="b", ttl_s=60, now=1000.0)
        self.assertEqual((out["state"], out["expires_at"], out["result"]["unread"]), ("unread", 1060.0, 1))
        self.done("alice", self.feed, "ingest_item", item_id="n2", title="later", body="", ttl_s=600)
        self.done("alice", self.feed, "ingest_item", item_id="n3", title="keeps", body="")
        self.assertEqual(self.entity(self.feed).expires_at, 1060.0)
        self.kernel.advance_watermark("alice", self.kernel.version)

        events = self.tick(1060.0)
        self.assertEqual([(e["type"], e["entity_id"]) for e in events], [("expired", self.feed)])
        self.assertEqual(self.entity(self.feed).state, "stale")
        self.assertEqual(self.exposed("alice")[self.feed]["state"], "stale")
        self.assertEqual(self.kernel.observe("alice")["unread"], [self.feed])
        listed = self.done("alice", self.feed, "list_unread")["result"]
        self.assertEqual(([item["id"] for item in listed["items"]], listed["expired"]), (["n2", "n3"], ["n1"]))
        self.assertEqual(self.entity(self.feed).state, "stale")  # reading changes nothing

        out = self.done("alice", self.feed, "mark_read", item_id="n3")
        self.assertEqual((out["state"], out["expires_at"], out["result"]["unread"]), ("unread", 1600.0, 1))
        out = self.done("alice", self.feed, "mark_read", item_id="n2")
        self.assertEqual((out["state"], out["expires_at"]), ("ok", None))
        self.assertEqual(self.tick(2000.0), [])
        refused = self.invoke("alice", self.feed, "mark_read", item_id="nope")
        self.assertEqual((refused["ok"], refused["error"]), (False, "action_runtime_error"))
        # The caller's `now` moves the object's clock; without it the object uses the latest it has seen.
        out = self.done("alice", self.feed, "ingest_item", item_id="n4", title="t", body="", ttl_s=10, now=3000.0)
        self.assertEqual(out["expires_at"], 3010.0)
        out = self.done("alice", self.feed, "ingest_item", item_id="n5", title="t", body="", ttl_s=30)
        self.assertEqual((out["result"]["expires_at"], out["expires_at"]), (3030.0, 3010.0))

    def test_a_public_seed_is_read_by_all_and_changed_by_its_owner(self):
        board = replace(build_web_feed_spec(owner="alice", vis="public", now=self.clock.now), id="feed.board@alice")
        self.assertTrue(self.registry.create("alice", board, allowed_cap=CAP)["ok"])
        self.assertTrue(self.registry.test("alice", board.id, seed_test_cases("seed.web_feed"))["ok"])
        self.assertTrue(self.registry.mount("alice", board.id, allowed_cap=CAP)["ok"])
        self.done("alice", board.id, "ingest_item", item_id="n1", title="notice", body="")
        self.assertEqual(self.done("bob", board.id, "list_unread")["result"]["count"], 1)
        version = self.entity(board.id).version
        for attempt in (
            self.invoke("bob", board.id, "ingest_item", item_id="n2", title="spam", body=""),
            self.invoke("bob", board.id, "mark_read", item_id="n1"),
        ):
            self.assertEqual((attempt["ok"], attempt["error"]), (False, "action_runtime_error"))
        self.assertEqual(self.entity(board.id).version, version)
        # Naming an actor in `vis` is what lets it change the object.
        shared = replace(build_calendar_spec(owner="alice", vis="members:bob"), id="calendar.shared@alice")
        self.assertTrue(self.registry.create("alice", shared, allowed_cap=CAP)["ok"])
        self.assertTrue(self.registry.test("alice", shared.id, seed_test_cases("seed.calendar"))["ok"])
        self.assertTrue(self.registry.mount("alice", shared.id, allowed_cap=CAP)["ok"])
        self.done("bob", shared.id, "schedule_commitment", cid="c1", title="both", due_at=5000.0)
        refused = self.invoke("carol", shared.id, "schedule_commitment", cid="c2", title="t", due_at=1.0)
        self.assertEqual((refused["ok"], refused["error"]), (False, "boundary_denied"))

    def test_a_direct_chat_is_closed_to_everyone_but_its_participants(self):
        self.assertEqual(self.entity(self.chat).vis, ("alice", "bob"))
        self.done("alice", self.chat, "set_topic", topic="plans")
        out = self.done("alice", self.chat, "post_message", text="are you there")
        self.assertEqual((out["state"], out["result"]), ("unread", {"seq": 1, "unread_by": ["bob"]}))
        self.assertEqual(self.exposed("bob")[self.chat]["state"], "unread")
        self.assertIn(self.chat, self.kernel.observe("bob")["unread"])
        out = self.done("bob", self.chat, "post_message", text="yes", reply_to=1)
        self.assertEqual(out["result"], {"seq": 2, "unread_by": ["alice"]})
        out = self.done("alice", self.chat, "ack_read", seq=99)
        self.assertEqual((out["state"], out["result"]), ("ok", {"read": 2, "unread_by": []}))
        kept = self.entity(self.chat).to_dict()

        # Carol is in the world and in nobody's chat: every way in is refused and receipted.
        refusals = self.kernel.boundary_refusals
        attempts = [
            self.invoke("carol", self.chat, "post_message", text="let me in"),
            self.invoke("carol", self.chat, "ack_read", seq=1),
            self.invoke("carol", self.chat, "no_such_action"),
            self.kernel.write_entity(self.chat, actor_id="carol", payload_patch={"topic": "mine"}),
            self.kernel.check_boundary("carol", target_id=self.chat, effect="read"),
        ]
        self.assertTrue(all(not attempt["ok"] for attempt in attempts), attempts)
        self.assertEqual(self.kernel.boundary_refusals, refusals + len(attempts))
        self.assertGreater(self.kernel.boundary_refusals, 0)
        self.assertEqual(self.entity(self.chat).to_dict()["payload"]["messages"], kept["payload"]["messages"])
        self.assertEqual(self.entity(self.chat).version, kept["version"])
        seen = self.kernel.observe("carol")
        self.assertNotIn(self.chat, seen["ids"])
        self.assertNotIn(self.chat, self.exposed("carol"))
        self.assertIsNone(self.registry.get_object(self.chat, actor_id="carol"))
        self.assertNotIn("are you there", repr(seen))
        self.assertNotIn(self.chat, {
            event["entity_id"] for event in self.kernel.trajectory_since(0, actor_id="carol")["events"]
        })
        for bad in ({"text": ""}, {"text": "x", "reply_to": 77}):
            refused = self.invoke("bob", self.chat, "post_message", **bad)
            self.assertEqual((refused["ok"], refused["error"]), (False, "action_runtime_error"))

    def test_a_moment_reaches_every_peer_who_may_see_the_stream(self):
        for peer in ("alice", "bob", "carol"):
            self.kernel.advance_watermark(peer, self.kernel.version)
        out = self.done("alice", self.stream, "publish_post", post_id="p1", text="first light")
        self.assertEqual(out["state"], "fresh")
        version = self.entity(self.stream).version
        for peer in ("bob", "carol"):
            with self.subTest(peer=peer):
                entry = self.exposed(peer)[self.stream]
                self.assertEqual((entry["version"], entry["by"]), (version, "alice"))
                self.assertEqual(self.kernel.observe(peer)["unread"], [self.stream])
        self.assertEqual(self.kernel.observe("alice")["unread"], [])  # what she did herself is not news to her

        # Peers answer with the gestures of the stream; only the owner publishes.
        out = self.done("bob", self.stream, "react_post", post_id="p1", tag="seen")
        self.assertEqual(out["result"]["count"], 1)
        self.done("carol", self.stream, "react_post", post_id="p1", tag="seen")
        self.done("bob", self.stream, "react_post", post_id="p1", tag="seen")
        self.done("carol", self.stream, "bookmark_post", post_id="p1")
        post = self.entity(self.stream).payload["posts"][0]
        self.assertEqual(post["reactions"], {"seen": ["bob", "carol"]})
        self.assertEqual(self.entity(self.stream).payload["bookmarks"], {"carol": ["p1"]})
        self.assertEqual(self.exposed("alice")[self.stream]["by"], "carol")
        refused = self.invoke("bob", self.stream, "publish_post", post_id="p2", text="not mine to post")
        self.assertEqual((refused["ok"], refused["error"]), (False, "action_runtime_error"))
        self.assertEqual(len(self.entity(self.stream).payload["posts"]), 1)

        # A post that points at something goes stale with it; the next post makes the stream current.
        self.done("alice", self.stream, "publish_post", post_id="p3", text="see my calendar", refs=[self.calendar])
        self.assertEqual(self.entity(self.stream).refs, (self.calendar,))
        self.done("alice", self.calendar, "schedule_commitment", cid="c1", title="t", due_at=5000.0)
        self.assertEqual(self.entity(self.stream).state, "stale")
        self.assertEqual(self.exposed("bob")[self.stream]["state"], "stale")
        self.done("bob", self.stream, "react_post", post_id="p3", tag="seen")
        self.assertEqual(self.entity(self.stream).state, "stale")  # a gesture does not make it current
        out = self.done("alice", self.stream, "publish_post", post_id="p4", text="updated")
        self.assertEqual(out["state"], "fresh")
        refused = self.invoke("alice", self.stream, "publish_post", post_id="p4", text="twice")
        self.assertEqual((refused["ok"], refused["error"]), (False, "action_runtime_error"))

        # The same object scoped to members reaches the members and nobody else.
        close = replace(build_moments_stream_spec(owner="alice", vis="members:bob"), id="moments.close@alice")
        self.assertTrue(self.registry.create("alice", close, allowed_cap=CAP)["ok"])
        self.assertTrue(self.registry.test("alice", close.id, seed_test_cases("seed.moments_stream"))["ok"])
        self.assertTrue(self.registry.mount("alice", close.id, allowed_cap=CAP)["ok"])
        self.done("alice", close.id, "publish_post", post_id="q1", text="for bob")
        self.assertIn(close.id, self.exposed("bob"))
        self.assertNotIn(close.id, self.exposed("carol"))
        refusals = self.kernel.boundary_refusals
        refused = self.invoke("carol", close.id, "react_post", post_id="q1", tag="seen")
        self.assertEqual((refused["ok"], refused["error"]), (False, "boundary_denied"))
        self.assertEqual(self.kernel.boundary_refusals, refusals + 1)

    def test_each_payload_names_what_the_object_is_about_under_the_argument_its_actions_take(self):
        def cursor(object_id: str, key: str):
            return self.entity(object_id).payload[key]

        self.assertEqual(
            [cursor(self.feed, "item_id"), cursor(self.bench, "name"), cursor(self.chat, "seq"),
             cursor(self.stream, "post_id"), cursor(self.calendar, "cid")],
            [None, None, 0, None, None],
        )
        # Feed: the unread item that expires first; after the clock fired, still the one that expired.
        self.done("alice", self.feed, "ingest_item", item_id="n3", title="t", body="")
        self.assertEqual(cursor(self.feed, "item_id"), "n3")
        self.done("alice", self.feed, "ingest_item", item_id="n2", title="t", body="", ttl_s=600)
        self.done("alice", self.feed, "ingest_item", item_id="n1", title="t", body="", ttl_s=60)
        self.assertEqual(cursor(self.feed, "item_id"), "n1")
        self.tick(1060.0)
        self.assertEqual((self.entity(self.feed).state, cursor(self.feed, "item_id")), ("stale", "n1"))
        for read, then in (("n1", "n2"), ("n2", "n3"), ("n3", None)):
            self.done("alice", self.feed, "mark_read", item_id=read)
            self.assertEqual(cursor(self.feed, "item_id"), then)

        # Calendar: the commitment due next; once something is overdue, the one overdue longest.
        self.done("alice", self.calendar, "schedule_commitment", cid="c2", title="t", due_at=1300.0)
        self.done("alice", self.calendar, "schedule_commitment", cid="c1", title="t", due_at=1100.0)
        self.assertEqual(cursor(self.calendar, "cid"), "c1")
        self.tick(1100.0)
        self.assertEqual((self.entity(self.calendar).state, cursor(self.calendar, "cid")), ("stale", "c1"))
        self.done("alice", self.calendar, "complete_commitment", cid="c1")
        self.assertEqual(cursor(self.calendar, "cid"), "c2")
        self.tick(1300.0)
        self.done("alice", self.calendar, "schedule_commitment", cid="c0", title="t", due_at=1200.0)
        self.assertEqual(cursor(self.calendar, "cid"), "c0")
        self.done("alice", self.calendar, "complete_commitment", cid="c0")
        self.assertEqual(cursor(self.calendar, "cid"), "c2")
        self.done("alice", self.calendar, "complete_commitment", cid="c2")
        self.assertIsNone(cursor(self.calendar, "cid"))

        # Moments: the latest post. Chat: the last message. Gestures and acknowledgements leave them.
        self.done("alice", self.stream, "publish_post", post_id="p1", text="t")
        self.done("alice", self.stream, "publish_post", post_id="p2", text="t")
        self.done("bob", self.stream, "react_post", post_id="p1", tag="seen")
        self.assertEqual(cursor(self.stream, "post_id"), "p2")
        self.done("alice", self.chat, "post_message", text="one")
        self.done("bob", self.chat, "post_message", text="two")
        self.done("alice", self.chat, "ack_read", seq=1)
        self.assertEqual(cursor(self.chat, "seq"), 2)

        # Workbench: the artifact recorded last, or the first one found behind its references.
        self.done("alice", self.bench, "record_artifact", name="a", digest="d", refs=[self.stream])
        self.done("alice", self.bench, "record_artifact", name="b", digest="d")
        self.assertEqual(cursor(self.bench, "name"), "b")
        self.done("alice", self.stream, "publish_post", post_id="p3", text="t")
        self.done("alice", self.bench, "run_check", name="b", passed=True, summary="")
        self.assertEqual(cursor(self.bench, "name"), "a")
        self.done("alice", self.bench, "record_artifact", name="b", digest="d2")
        self.assertEqual(cursor(self.bench, "name"), "a")
        self.done("alice", self.bench, "record_artifact", name="a", digest="d2", refs=[self.stream])
        self.assertEqual(cursor(self.bench, "name"), "a")
        self.done("alice", self.bench, "record_artifact", name="b", digest="d3")
        self.assertEqual(cursor(self.bench, "name"), "b")

    def test_a_wearable_is_put_on_and_taken_off_through_the_same_protocol(self):
        lens = build_wearable_seed_spec(
            object_id="lens.amber@alice", owner="alice", anchor="eye.left", geometry={"radius": 0.5},
        )
        self.assertTrue(self.registry.create("alice", lens, allowed_cap=CAP)["ok"])
        self.assertFalse(self.registry.mount("alice", lens.id, allowed_cap=CAP)["ok"])  # untested: not mounted
        self.assertTrue(self.registry.test("alice", lens.id, seed_test_cases("seed.wearable"))["ok"])
        self.assertTrue(self.registry.mount("alice", lens.id, allowed_cap=CAP)["ok"])
        self.assertEqual(self.entity(lens.id).payload["geometry"], {"radius": 0.5})
        self.assertIn(lens.id, self.exposed("bob"))  # what somebody wears is there for peers to see

        out = self.done("alice", lens.id, "equip", target_entity_id="alice")
        self.assertEqual((self.entity(lens.id).refs, out["payload"]["equipped_on"]), (("alice",), "alice"))
        refused = self.invoke("bob", lens.id, "equip", target_entity_id="bob")
        self.assertEqual((refused["ok"], refused["error"]), (False, "action_runtime_error"))
        out = self.done("alice", lens.id, "remove")
        self.assertEqual((self.entity(lens.id).refs, out["payload"]["equipped_on"]), ((), None))
        self.assertTrue(self.registry.unmount("alice", lens.id, allowed_cap=CAP)["ok"])
        self.assertIsNone(self.kernel.get_entity(lens.id))
        self.assertNotIn(lens.id, self.exposed("bob"))
        for bad in ({"geometry": {"r": float("nan")}}, {"geometry": [1]}, {"anchor": " "}, {"object_id": ""}):
            args = {"object_id": "w", "owner": "alice", "anchor": "eye", "geometry": {}, **bad}
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                build_wearable_seed_spec(**args)

    def content(self, object_id: str) -> tuple:
        """What the object holds, without the exposure record the kernel keeps in the same payload."""
        ent = self.entity(object_id)
        held = {key: value for key, value in ent.payload.items() if key != "exposed"}
        return (held, ent.state, ent.refs, ent.expires_at)

    def test_a_write_repeated_on_the_same_item_leaves_the_object_as_it_is(self):
        # A write that only settles the entity's state is still a write.
        self.assertEqual(self.entity(self.chat).state, "fresh")
        out = self.done("alice", self.chat, "set_topic", topic="")
        self.assertEqual((self.entity(self.chat).state, "unchanged" in out["result"]), ("ok", False))
        self.done("alice", self.feed, "ingest_item", item_id="n1", title="one", body="", ttl_s=500, now=1000.0)
        self.done("alice", self.feed, "ingest_item", item_id="n2", title="two", body="", ttl_s=900, now=1000.0)
        self.done("alice", self.feed, "mark_read", item_id="n1", now=1000.0)
        # Ingesting an item that was read brings it back unread, whatever else is the same.
        out = self.done("alice", self.feed, "ingest_item", item_id="n1", title="one", body="", ttl_s=500, now=1000.0)
        self.assertEqual((out["result"]["unread"], "unchanged" in out["result"]), (2, False))
        self.done("alice", self.feed, "mark_read", item_id="n1", now=1000.0)
        self.done("alice", self.calendar, "schedule_commitment", cid="c1", title="t", due_at=1500.0)
        self.done("alice", self.calendar, "snooze_commitment", cid="c1", new_due_at=1600.0, now=1000.0)
        self.done("alice", self.bench, "record_artifact", name="digest", digest="d1", refs=[self.feed])
        self.done("alice", self.bench, "run_check", name="digest", passed=True, summary="fine")
        self.done("alice", self.bench, "link_dep", dep_entity_id=self.calendar)
        self.done("alice", self.bench, "link_dep", dep_entity_id=self.calendar)  # first sight of its version
        self.done("bob", self.chat, "post_message", text="ping")
        self.done("alice", self.chat, "ack_read", seq=1)
        self.done("alice", self.chat, "set_topic", topic="plans")
        self.done("alice", self.stream, "publish_post", post_id="p1", text="one")
        self.done("alice", self.stream, "publish_post", post_id="p2", text="two")
        for post in ("p1", "p2"):
            self.done("bob", self.stream, "react_post", post_id=post, tag="seen")
            self.done("bob", self.stream, "bookmark_post", post_id=post)

        # The same call again, at the same moment and a minute later: nothing the object holds moves.
        repeats = [
            ("alice", self.bench, "record_artifact", {"name": "digest", "digest": "d1", "refs": [self.feed]}),
            ("alice", self.bench, "run_check", {"name": "digest", "passed": True, "summary": "fine"}),
            ("alice", self.bench, "link_dep", {"dep_entity_id": self.calendar}),
            ("alice", self.feed, "ingest_item", {"item_id": "n2", "title": "two", "body": "", "ttl_s": 900, "now": 1000.0}),
            ("alice", self.feed, "mark_read", {"item_id": "n1", "now": 1000.0}),
            ("alice", self.feed, "mark_read", {"item_id": "n1", "now": 1060.0}),
            ("alice", self.chat, "ack_read", {"seq": 1}),
            ("alice", self.chat, "set_topic", {"topic": "plans"}),
            ("bob", self.stream, "react_post", {"post_id": "p1", "tag": "seen"}),
            ("bob", self.stream, "bookmark_post", {"post_id": "p1"}),
            ("alice", self.calendar, "snooze_commitment", {"cid": "c1", "new_due_at": 1600.0, "now": 1000.0}),
            ("alice", self.calendar, "snooze_commitment", {"cid": "c1", "new_due_at": 1600.0, "now": 1060.0}),
        ]
        for actor, object_id, action, args in repeats:
            with self.subTest(action=action, args=args):
                before = self.content(object_id)
                out = self.done(actor, object_id, action, **args)
                self.assertEqual(self.content(object_id), before)
                self.assertIs(out["result"]["unchanged"], True)
        self.assertEqual(self.entity(self.stream).payload["bookmarks"], {"bob": ["p1", "p2"]})  # order kept

        # A check that comes out differently is a new result, with its own place in the order.
        seq = self.entity(self.bench).payload["checks"]["digest"]["seq"]
        out = self.done("alice", self.bench, "run_check", name="digest", passed=False, summary="fine")
        self.assertNotIn("unchanged", out["result"])
        self.assertGreater(self.entity(self.bench).payload["checks"]["digest"]["seq"], seq)

        # A repeat that does something is stored like any other write.
        effective = [
            # the minute that passed takes n2 past a shorter deadline: marking n1 again settles it
            ("alice", self.feed, "ingest_item", {"item_id": "n2", "title": "two", "body": "", "ttl_s": 30, "now": 1000.0}),
            ("alice", self.feed, "mark_read", {"item_id": "n1", "now": 1060.0}),
            ("alice", self.feed, "ingest_item", {"item_id": "n1", "title": "one", "body": "", "ttl_s": 500, "now": 1000.0}),
            ("alice", self.bench, "record_artifact", {"name": "digest", "digest": "d2", "refs": [self.feed]}),
            ("alice", self.chat, "ack_read", {"seq": 0}),
            ("alice", self.chat, "set_topic", {"topic": "other"}),
            ("bob", self.stream, "react_post", {"post_id": "p1", "tag": "heard"}),
            ("alice", self.stream, "bookmark_post", {"post_id": "p1"}),
            ("alice", self.calendar, "snooze_commitment", {"cid": "c1", "new_due_at": 1050.0, "now": 1000.0}),
            ("alice", self.calendar, "snooze_commitment", {"cid": "c1", "new_due_at": 1050.0, "now": 1060.0}),
        ]
        unchanged_ack = None
        for actor, object_id, action, args in effective:
            with self.subTest(effective=action, args=args):
                before = self.content(object_id)
                out = self.done(actor, object_id, action, **args)
                if action == "ack_read":
                    unchanged_ack = out["result"].get("unchanged")  # a read cursor never moves back
                    continue
                self.assertNotEqual(self.content(object_id), before)
                self.assertNotIn("unchanged", out["result"])
        self.assertIs(unchanged_ack, True)
        self.assertEqual(self.entity(self.calendar).payload["overdue"], ["c1"])
        # The same artifact recorded again after its source moved is a rebuild against the source as it is.
        self.done("alice", self.feed, "ingest_item", item_id="n3", title="three", body="")
        self.assertEqual(self.done("alice", self.bench, "link_dep", dep_entity_id=self.feed)["result"]["stale"],
                         {"digest": [self.feed]})
        out = self.done("alice", self.bench, "record_artifact", name="digest", digest="d2", refs=[self.feed])
        self.assertEqual((out["result"]["stale"], "unchanged" in out["result"]), ({}, False))
        self.assertEqual(
            self.entity(self.bench).payload["artifacts"]["digest"]["against"], {self.feed: self.entity(self.feed).version},
        )
        feed = self.entity(self.feed).payload
        self.assertEqual({item["id"]: bool(item.get("expired")) for item in feed["items"]},
                         {"n2": True, "n1": False, "n3": False})

        # The same holds for something worn.
        lens = build_wearable_seed_spec(object_id="lens.amber@alice", owner="alice", anchor="eye.left", geometry={})
        self.assertTrue(self.registry.create("alice", lens, allowed_cap=CAP)["ok"])
        self.assertTrue(self.registry.test("alice", lens.id, seed_test_cases("seed.wearable"))["ok"])
        self.assertTrue(self.registry.mount("alice", lens.id, allowed_cap=CAP)["ok"])
        self.done("alice", lens.id, "equip", target_entity_id="alice")
        before = self.content(lens.id)
        self.assertIs(self.done("alice", lens.id, "equip", target_entity_id="alice")["result"]["unchanged"], True)
        self.assertEqual(self.content(lens.id), before)
        # Whoever else cut the reference: putting it on again restores it.
        self.assertTrue(self.kernel.write_entity(lens.id, actor_id="alice", refs=(), allowed_cap=CAP)["ok"])
        out = self.done("alice", lens.id, "equip", target_entity_id="alice")
        self.assertEqual((self.entity(lens.id).refs, "unchanged" in out["result"]), (("alice",), False))
        self.done("alice", lens.id, "remove")
        before = self.content(lens.id)
        self.assertIs(self.done("alice", lens.id, "remove")["result"]["unchanged"], True)
        self.assertEqual(self.content(lens.id), before)


class BoundedPayloadTests(SeedWorldCase):
    def test_lists_in_a_seed_payload_stay_bounded(self):
        with mock.patch.object(so, "MAX_ITEMS", 4):
            objects = self.boot("alice")["objects"]
        feed, chat, stream, calendar, bench = (objects[name] for name in (
            "seed.web_feed", "seed.direct_chat", "seed.moments_stream", "seed.calendar", "seed.workbench",
        ))
        for index in range(7):
            self.done("alice", feed, "ingest_item", item_id=f"n{index}", title="t", body="")
            self.done("alice", chat, "post_message", text=f"m{index}")
            self.done("alice", stream, "publish_post", post_id=f"p{index}", text="t")
            self.done("alice", bench, "record_artifact", name=f"a{index}", digest="d")
            if index == 1:
                self.done("alice", feed, "mark_read", item_id="n0")
                self.done("alice", stream, "bookmark_post", post_id="p0")
        payload = self.entity(feed).payload
        self.assertEqual([item["id"] for item in payload["items"]], ["n3", "n4", "n5", "n6"])
        self.assertEqual(payload["unread"], 4)
        payload = self.entity(chat).payload
        self.assertEqual(([m["seq"] for m in payload["messages"]], payload["dropped"]), ([4, 5, 6, 7], 3))
        payload = self.entity(stream).payload
        self.assertEqual([post["id"] for post in payload["posts"]], ["p3", "p4", "p5", "p6"])
        self.assertEqual(payload["bookmarks"], {"alice": []})  # a bookmark does not outlive its post
        self.assertEqual(sorted(self.entity(bench).payload["artifacts"]), ["a3", "a4", "a5", "a6"])

        for index in range(4):
            self.done("alice", calendar, "schedule_commitment", cid=f"c{index}", title="t", due_at=5000.0 + index)
        refused = self.invoke("alice", calendar, "schedule_commitment", cid="c9", title="t", due_at=6000.0)
        self.assertEqual((refused["ok"], refused["error"]), (False, "action_runtime_error"))
        for index in range(4):
            self.done("alice", calendar, "complete_commitment", cid=f"c{index}")
        for index in range(4, 9):
            self.done("alice", calendar, "schedule_commitment", cid=f"c{index}", title="t", due_at=5000.0 + index)
            self.done("alice", calendar, "complete_commitment", cid=f"c{index}")
        self.assertEqual(sorted(self.entity(calendar).payload["commitments"]), ["c5", "c6", "c7", "c8"])


if __name__ == "__main__":
    unittest.main()
