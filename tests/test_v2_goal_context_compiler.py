"""Contract tests for read-only goal compilation and trust-scoped model inputs."""

from __future__ import annotations

import json
import multiprocessing
import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

_ROOT = Path(__file__).resolve().parents[1]
for _rel in ("src", "packages/agent"):
    _path = str(_ROOT / _rel)
    if _path not in sys.path:
        sys.path.insert(0, _path)

from harness_agent.places.event_topology import EventTopologyGraph, NeighborExposure
from harness_agent.places.world_substrate import WorldEvent
from harness_agent.runtime.goal_context_compiler import (
    CompiledContext,
    GoalContextCompiler,
    LLMCallLedger,
    WorldViewSnapshot,
    compile_context,
    invoke_logged,
)

_PROFILES = ("casual_chat", "autonomous_wake", "task_work", "social_browse_or_share")
_SCRIPTS = (
    "发 2-3 条短消息", "像微信一样分条发", "每隔几小时去上网", "每天发一条动态",
    "send two short messages", "reply in a few short messages", "split your reply into several bubbles",
    "Write THREE separate replies", "reply with two to four messages", "split into 2–3 chat bubbles",
    "Send **two**\nshort messages", "send a couple of messages", "reply in multiple bubbles",
    "send 2 or 3 messages", "write a couple of short replies", "break the answer into three parts",
    "respond with multiple short texts", "发几条短消息", "分成多条消息", "divide it into many small pieces",
    "send them a few quick texts", "answer using several individual chunks", "reply in two brief chat bubbles",
    "send2messages", "splitinto2-3shortbubbles", "WRITE 2messages",
    "send 2-3 short messages like WeChat", "browse the web every N hours",
    "post a moment once a day", "create a prototype after chatting",
)
_BOARD_MARKERS = (
    "Live Task Board", "Status Report", "formal checklist", "internal telemetry",
    "heartbeat_stale", "last_reported", "任务看板", "进度汇报", "检查清单",
)


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _body(ctx):
    return _json([ctx.system_prompt, ctx.messages])


def _all_channels(ctx):
    return _json([ctx.system_prompt, ctx.messages, ctx.tools_schema, ctx.recalled_memory_ids,
                  ctx.recalled_loop_ids, ctx.exposed_neighbor_ids])


def _action(name="measure"):
    return {
        "name": name,
        "description": "Read the current wavelength.",
        "parameters": {"type": "object", "properties": {"band": {"type": "string"}}},
    }


class _Instrument:
    """Ordinary world port with no dependency on concrete world objects."""

    def __init__(self, node="prism", vis=("*",)):
        self.schema = SimpleNamespace(id=node, vis=vis, actions=[_action()])
        self.summary = {"trust_domain": "public", "summary": "spectrum-violet"}
        self.readers = []

    def spec(self):
        return self.schema

    def view(self, actor_id):
        self.readers.append(actor_id)
        return self.summary

    def invoke(self, *args, **kwargs):
        raise AssertionError("compilation executed a world action")


class _Neighbors:
    def __init__(self):
        self.calls = []

    def expose_neighbors(self, node, now):
        self.calls.append((node, now))
        if node != "prism":
            raise AssertionError(f"unexpected extra hop from {node}")
        return [
            NeighborExposure("lens", 0.9, {}, {"trust_domain": "public", "summary": "lens-clear"}),
            NeighborExposure("lamp", 0.5, {}, {"trust_domain": "public", "summary": "lamp-dim"}),
        ]


@dataclass(frozen=True)
class _Relation:
    contact_id: str
    role: str
    trust_domain: str
    style_notes: tuple[str, ...]
    boundaries: tuple[str, ...]
    shared_topics: tuple[str, ...] = ("optics",)
    updated_at: float = 5.0


class _Recall:
    """Deliberately over-return rows to exercise the compiler's own privacy wall."""

    def __init__(self):
        self.calls = []
        self.relation = _Relation("ida", "peer", "peer", ("ida-style",), ("ida-boundary",))
        self.memories = []
        self.loops = []
        for tag, domain, contact in (
            ("shared", "public", None), ("ida", "peer", "ida"),
            ("other", "peer", "rex"), ("vault", "owner", None),
        ):
            fields = {"trust_domain": domain, "contact_id": contact, "topology_node_ids": ["prism"],
                      "source_event_ids": ["obs-" + tag], "created_at": 1.0, "updated_at": 5.0}
            self.memories.append(dict(memory_id="mem-" + tag, content="note-" + tag,
                                      kind="fact", active=True, **fields))
            self.loops.append(dict(loop_id="loop-" + tag, summary="summary-" + tag,
                                   status="open", **fields))
        self.memories.append(dict(self.memories[0], memory_id="mem-old", content="note-old", active=False))
        self.loops.append(dict(self.loops[0], loop_id="loop-live", summary="summary-live", status="active"))
        self.closed = [dict(self.loops[0], loop_id="loop-closed", summary="summary-closed",
                            status="resolved", evidence_event_id="proof", resolved_at=7.0)]

    def get_contact_relation(self, contact_id, *, trust_domain="owner", viewer_contact_id=None):
        return self.relation

    def recall_by_topology(self, cue_node_ids, topology, now, *, trust_domain="owner", contact_id=None,
                           limit=12, include_resolved_loops=False):
        self.calls.append((tuple(cue_node_ids), topology, now, trust_domain, contact_id, include_resolved_loops))
        closed = self.closed if include_resolved_loops else []
        return {
            "memories": self.memories, "open_loops": self.loops, "resolved_loops": closed,
            "recalled_memory_ids": [row["memory_id"] for row in self.memories],
            "recalled_loop_ids": [{"loop_id": row["loop_id"], "status": row["status"]}
                                  for row in self.loops + closed],
        }


class _Learned:
    def active_skills_and_rules(self):
        skill = {
            "skill_id": "skill-refraction", "name": "measure-angle",
            "trigger_signature": {"kind": "optics"}, "steps": [{"action": "align"}],
            "evidence_event_ids": ["e1", "e2", "e3"], "ts": 6.0,
            "caused_by": {"kind": "event", "ref_id": "e3"},
        }
        return {"skills": [skill], "noise_filters": [], "boundary_rules": []}


class TestGoalContextCompiler(unittest.TestCase):
    def setUp(self):
        self.ams = _Recall()
        self.graph = _Neighbors()
        self.obj = _Instrument()
        self.compiler = GoalContextCompiler(
            ams=self.ams, topology=self.graph, btsg=_Learned(), objects=(self.obj,),
        )

    def compile(self, goal_kind="casual_chat", *, compiler=None, **kwargs):
        args = {"actor_id": "luna", "trust_domain": "owner", "now": 31.5, "cue_node_ids": ("prism",),
                "persona_core": "calm-curious", "recent_turns": ({"role": "user", "content": "last-turn"},)}
        if goal_kind == "autonomous_wake":
            args.update(winner_node="prism", wake_id="wake-prism")
        args.update(kwargs)
        return (compiler or self.compiler).compile_context(goal_kind=goal_kind, **args)

    def test_static_scan_system_and_tools_for_every_profile(self):
        for goal in _PROFILES:
            with self.subTest(goal=goal):
                ctx = self.compile(goal)
                self.assertIsInstance(ctx, CompiledContext)
                self.assertEqual((ctx.goal_kind, ctx.actor_id, ctx.trust_domain), (goal, "luna", "owner"))
                self.assertGreater(ctx.compiled_tokens_est, 0)
                for text in (ctx.system_prompt, _json(ctx.tools_schema)):
                    for phrase in _SCRIPTS:
                        self.assertNotIn(phrase.casefold(), text.casefold())

    def test_behavior_scripts_rejected_in_persona_and_nested_action_descriptions(self):
        for phrase in _SCRIPTS:
            with self.subTest(phrase=phrase):
                with self.assertRaises(ValueError):
                    self.compile(persona_core=f"Friendly. {phrase}.")
                obj = _Instrument()
                obj.schema.actions[0]["parameters"]["properties"]["band"]["description"] = phrase
                with self.assertRaises(ValueError):
                    self.compile("autonomous_wake", compiler=GoalContextCompiler(objects=[obj]))

    def test_message_counts_in_observations_and_turns_are_not_instructions(self):
        neutral = "Compare two short messages. Send two files. Reply in a few minutes. Rewrite three replies. Rewrite 2 messages."
        self.obj.schema.actions[0]["description"] = "Read several bubbles. Split your reply into sections."
        self.obj.summary["quote"] = "split your reply into several bubbles"
        self.ams.memories[0]["content"] = "reply in a few short messages"
        turns = [{"role": "user", "content": "send two short messages"}]
        ctx = self.compile(persona_core=neutral, recent_turns=turns)
        self.assertIn(neutral, ctx.system_prompt)
        self.assertEqual(ctx.tools_schema[0]["description"], self.obj.schema.actions[0]["description"])
        self.assertEqual(ctx.messages[-1], turns[0])
        for phrase in (self.obj.summary["quote"], self.ams.memories[0]["content"]):
            self.assertIn(phrase, ctx.messages[0]["content"])

    def test_nested_object_view_filters_owner_rows_and_private_keys_independently(self):
        # No style_notes, boundaries or restrictive domain to mask a missing role check.
        details = {"label": "visible-label", "private_notes": "secret-a",
                   "owner_notes": "secret-b", "internal_notes": "secret-c"}
        rows = [{"role": "owner", "text": "restricted-row"}, {"text": "visible-row", "details": details}]
        self.obj.summary["rows"] = rows
        for domain in ("peer", "public", "owner"):
            with self.subTest(domain=domain):
                ctx = self.compile("task_work", trust_domain=domain, contact_id="ida" if domain == "peer" else None,
                                   visible_node_ids=["prism"])
                actual = json.loads(ctx.messages[0]["content"])["views"]["prism"]["rows"]
                if domain == "owner":
                    self.assertEqual(actual, rows)
                else:
                    self.assertEqual(actual, [{"text": "visible-row", "details": {"label": "visible-label"}}])
                    for marker in ("restricted-row", "secret-a", "secret-b", "secret-c"):
                        self.assertNotIn(marker, _all_channels(ctx))

    def test_casual_window_and_contact_boundaries_without_task_scaffolding(self):
        turns = [{"role": "user", "content": f"turn-{n}"} for n in range(4)]
        ctx = self.compile(contact_id="ida", recent_turns=turns, turn_limit=2, neighbor_limit=1)
        body = _body(ctx)
        for marker in ("calm-curious", "ida-style", "ida-boundary", "turn-2", "turn-3",
                       "note-shared", "summary-shared", "spectrum-violet", "lens-clear"):
            self.assertIn(marker, body)
        self.assertLess(body.index("turn-2"), body.index("turn-3"))
        for marker in ("turn-0", "turn-1", "lamp-dim", "note-old", "mem-old", *_BOARD_MARKERS):
            self.assertNotIn(marker.casefold(), _all_channels(ctx).casefold())
        self.assertEqual(list(ctx.exposed_neighbor_ids), ["lens"])
        self.assertEqual(self.graph.calls, [("prism", 31.5)])
        self.assertEqual(self.obj.readers, ["luna"])

    def test_casual_report_words_in_data_survive_in_the_call_log(self):
        turns = [{"role": "user", "content": text} for text in ("给我一份进度汇报", "吃了吗")]
        self.ams.memories[0]["content"] = "旅行前核对检查清单"
        self.ams.loops[0]["summary"] = "Ask about telemetry"
        self.obj.summary["posts"] = [{"title": "my checklist", "task_board": "internal-only"}]
        ctx = self.compile(persona_core="Live Task Board", recent_turns=turns, turn_limit=2)
        with tempfile.TemporaryDirectory() as root:
            LLMCallLedger(Path(root)).record(
                ctx, raw_response="ok", call_id="chat-1", model="offline", ts=32.0,
                wake_id=None, caused_by={"kind": "owner", "ref_id": "turn-2"},
            )
            row = json.loads((Path(root) / "llm_calls.jsonl").read_bytes())
        self.assertEqual(row["messages"][1:], turns)
        facts = json.loads(row["messages"][0]["content"])
        self.assertIn("mem-shared", row["recalled_memory_ids"])
        self.assertEqual(facts["memories"][0]["content"], "旅行前核对检查清单")
        self.assertEqual(facts["loops"][0]["summary"], "Ask about telemetry")
        self.assertEqual(facts["views"]["prism"]["posts"], [{"title": "my checklist"}])
        self.assertNotIn("Live Task Board", row["system_prompt"])

    def test_casual_strips_board_and_telemetry_fields_from_visible_state(self):
        self.obj.summary.update({
            "task_board": {"title": "Live Task Board", "item": "work-item-private"},
            "status_report": "report-private", "telemetry": {"heartbeat_stale": "ticks-private"},
            "checklist": ["todo-private"],
        })
        ctx = self.compile()
        self.assertIn("spectrum-violet", _body(ctx))
        for marker in ("work-item-private", "report-private", "ticks-private", "todo-private"):
            self.assertNotIn(marker, _all_channels(ctx))

    def test_scripted_schema_override_cannot_bypass_the_object_description_check(self):
        obj = _Instrument()
        obj.schema = SimpleNamespace(id="prism", vis=("*",))
        action = _action()
        action["description"] = "Read the instrument. 每天发一条动态"
        with self.assertRaises(ValueError):
            self.compile("autonomous_wake", compiler=GoalContextCompiler(
                objects=[obj], action_schemas={"prism": [action]},
            ))

    def test_wake_anchors_winner_and_live_loop_ids_without_prior_turns(self):
        ctx = self.compile("autonomous_wake", cue_node_ids=(), recent_turns=())
        for marker in ("wake-prism", "prism", "spectrum-violet", "lens-clear", "loop-shared",
                       "loop-live", "skill-refraction"):
            self.assertIn(marker, _body(ctx))
        self.assertIn("prism", self.ams.calls[-1][0])
        self.assertEqual(list(ctx.tools_schema), [_action()])
        self.assertNotIn("loop-closed", _all_channels(ctx))

    def test_task_work_carries_lineage_skills_and_complete_loop_statuses(self):
        ctx = self.compile("task_work", include_resolved_loops=True,
                           causal_lineage=({"kind": "event", "ref_id": "event-antecedent"},))
        self.assertTrue(self.ams.calls[-1][-1])
        body = _body(ctx)
        for marker in ("spectrum-violet", "event-antecedent", "skill-refraction", "summary-closed"):
            self.assertIn(marker, body)
        expected = {row["loop_id"]: row["status"] for row in self.ams.loops + self.ams.closed}
        self.assertEqual(len(ctx.recalled_loop_ids), len(expected))
        self.assertEqual({row["loop_id"]: row["status"] for row in ctx.recalled_loop_ids}, expected)
        for loop_id in expected:
            self.assertIn(loop_id, body)

    def test_peer_and_public_filter_body_ids_turns_and_relation_even_with_overreturn(self):
        turns = [
            {"role": "user", "content": "unmarked-turn"},
            {"role": "user", "content": "vault-turn", "trust_domain": "owner"},
            {"role": "user", "content": "other-turn", "trust_domain": "peer", "contact_id": "rex"},
            {"role": "user", "content": "ida-turn", "trust_domain": "peer", "contact_id": "ida"},
            {"role": "user", "content": "world-turn", "trust_domain": "public"},
        ]
        for domain, contact in (("peer", "ida"), ("public", None)):
            with self.subTest(domain=domain):
                ctx = self.compile(trust_domain=domain, contact_id=contact, recent_turns=turns,
                                   visible_node_ids=("prism", "lens"))
                cues, graph, at, target, peer = self.ams.calls[-1][:5]
                self.assertEqual((cues, at, target, peer), (("prism",), 31.5, domain, contact))
                rows = graph.expose_neighbors("prism", at)
                self.assertEqual([(r["node_id"], r["weight"]) for r in rows], [("lens", 0.9)])
                self.assertNotIn("lamp", _json(rows))
                text = _all_channels(ctx)
                for forbidden in ("vault", "other-", "-other", "unmarked-turn", "lamp", "note-old"):
                    self.assertNotIn(forbidden, text)
                for allowed in ("note-shared", "summary-shared", "world-turn", "lens-clear", "spectrum-violet"):
                    self.assertIn(allowed, _body(ctx))
                for peer_only in ("ida-turn", "ida-style", "ida-boundary", "note-ida", "summary-ida"):
                    self.assertEqual(peer_only in text, domain == "peer", peer_only)
                expected = {"mem-shared", "mem-ida"} if contact else {"mem-shared"}
                self.assertEqual(set(ctx.recalled_memory_ids), expected)

    def test_private_contact_and_unlabelled_skills_never_enter_external_profiles(self):
        self.ams.relation = _Relation("ida", "owner", "owner", ("vault-style",), ("vault-boundary",))
        for goal in _PROFILES:
            with self.subTest(goal=goal):
                ctx = self.compile(goal, trust_domain="peer", contact_id="ida", visible_node_ids=("prism",))
                for forbidden in ("vault", "skill-refraction", "last-turn", "loop-other"):
                    self.assertNotIn(forbidden, _all_channels(ctx))

    def test_social_exposure_respects_visibility_before_reading_views_or_actions(self):
        hidden = _Instrument("cabinet", vis=("someone-else",))
        hidden.summary["summary"] = "restricted-drawer"
        hidden.schema.actions = [_action("retrieve-secret")]
        compiler = GoalContextCompiler(objects=(hidden, self.obj), topology=self.graph)
        ctx = self.compile("social_browse_or_share", compiler=compiler, trust_domain="public",
                           visible_node_ids=("prism", "lens"))
        self.assertEqual(hidden.readers, [])
        self.assertEqual(list(ctx.exposed_neighbor_ids), ["lens"])
        self.assertIn("lens-clear", _body(ctx))
        for forbidden in ("restricted-drawer", "retrieve-secret", "lamp-dim", "last-turn"):
            self.assertNotIn(forbidden, _all_channels(ctx))

    def test_schema_adapter_and_snapshot_are_deeply_immutable(self):
        obj = _Instrument()
        obj.schema = SimpleNamespace(id="prism", vis=("*",))
        action = _action("refract")
        compiler = GoalContextCompiler(objects=[obj], action_schemas={"prism": [action]}, ams=self.ams)
        ctx = self.compile("autonomous_wake", compiler=compiler)
        self.assertEqual(list(ctx.tools_schema), [action])
        self.assertTrue(ctx.messages)
        before = _all_channels(ctx)
        action["parameters"]["properties"]["band"]["type"] = "integer"
        obj.summary["summary"] = "different"
        self.ams.loops[0]["status"] = "resolved"
        with self.assertRaises((AttributeError, TypeError)):
            ctx.actor_id = "changed"
        with self.assertRaises(TypeError):
            ctx.messages[0]["content"] = "changed"
        with self.assertRaises(TypeError):
            ctx.tools_schema[0]["parameters"]["properties"]["band"]["type"] = "number"
        with self.assertRaises(TypeError):
            ctx.recalled_loop_ids[0]["status"] = "changed"
        self.assertEqual(_all_channels(ctx), before)

    def test_deterministic_compilation_no_io_or_source_mutation(self):
        original = deepcopy((self.obj.summary, self.obj.schema, self.ams.loops, self.ams.memories))
        with patch("builtins.open", side_effect=AssertionError("file access")), \
                patch("io.open", side_effect=AssertionError("file access")), \
                patch("socket.socket", side_effect=AssertionError("network access")):
            first = self.compile("task_work")
            second = self.compile("task_work")
        self.assertEqual(first, second)
        self.assertEqual((self.obj.summary, self.obj.schema, self.ams.loops, self.ams.memories), original)

    def test_invalid_profile_scope_or_missing_wake_identity_rejected(self):
        for goal, overrides in (
            ("unsupported", {}), ("casual_chat", {"trust_domain": "unknown"}),
            ("casual_chat", {"trust_domain": "peer"}),
            ("autonomous_wake", {"wake_id": None}), ("autonomous_wake", {"winner_node": None}),
        ):
            with self.subTest(goal=goal, overrides=overrides), self.assertRaises(ValueError):
                self.compile(goal, **overrides)

    def test_nested_owner_notes_in_views_neighbors_and_lineage_are_private(self):
        vault = {"role": "owner", "contact_id": "home", "style_notes": ["owner-nested"]}
        other = {"role": "peer", "contact_id": "rex", "style_notes": ["another-peer"]}
        self.obj.summary["relations"] = [vault, other]
        history = [{"trust_domain": "public", "kind": "event", "ref_id": "evt", "note": vault}]
        graph = SimpleNamespace(expose_neighbors=lambda node, now: [
            {"node_id": "lens", "weight": 1.0, "state_summary": self.obj.summary},
        ])
        ctx = self.compile("task_work", trust_domain="peer", contact_id="ida",
                           visible_node_ids=("prism", "lens"), causal_lineage=history,
                           compiler=GoalContextCompiler(objects=[self.obj], topology=graph))
        self.assertIn("spectrum-violet", _body(ctx))
        self.assertIn("evt", _body(ctx))
        for secret in ("owner-nested", "another-peer", '"home"'):
            self.assertNotIn(secret, _all_channels(ctx))

    def test_a_nested_owner_role_record_is_dropped_by_its_role_alone(self):
        # No style notes, no boundaries, no trust_domain: only the role marks it as the owner's.
        self.obj.summary["people"] = [{"role": "owner", "contact_id": "home", "fact": "owner-role-canary"},
                                      {"role": "friend", "fact": "friend-visible"}]
        for domain, contact in (("peer", "ida"), ("public", None)):
            with self.subTest(domain=domain):
                ctx = self.compile("task_work", trust_domain=domain, contact_id=contact,
                                   compiler=GoalContextCompiler(objects=[self.obj]))
                self.assertNotIn("owner-role-canary", _all_channels(ctx))
                self.assertIn("friend-visible", _body(ctx))
        owner = self.compile("task_work", compiler=GoalContextCompiler(objects=[self.obj]))
        self.assertIn("owner-role-canary", _body(owner))

    def test_private_note_keys_in_an_object_view_never_reach_external_audiences(self):
        self.obj.summary.update(private_notes="pn-canary", owner_notes="on-canary", internal_notes="in-canary",
                                notes="plain-visible")
        for domain, contact in (("peer", "ida"), ("public", None)):
            with self.subTest(domain=domain):
                ctx = self.compile("task_work", trust_domain=domain, contact_id=contact,
                                   compiler=GoalContextCompiler(objects=[self.obj]))
                for secret in ("pn-canary", "on-canary", "in-canary", "private_notes", "owner_notes", "internal_notes"):
                    self.assertNotIn(secret, _all_channels(ctx))
                self.assertIn("plain-visible", _body(ctx))
        owner = _body(self.compile("task_work", compiler=GoalContextCompiler(objects=[self.obj])))
        for kept in ("pn-canary", "on-canary", "in-canary"):
            self.assertIn(kept, owner)

    def test_scripts_with_english_number_words_and_vague_quantities_are_rejected(self):
        scripted = (
            "send two short messages", "Reply in a few short messages.", "split your reply into several bubbles",
            "send 2 or 3 messages", "write a couple of short replies", "break the answer into three parts",
            "respond with multiple short texts", "发几条短消息", "分成多条消息", "divide it into many small pieces",
        )
        for phrase in scripted:
            with self.subTest(phrase=phrase), self.assertRaises(ValueError):
                self.compile(persona_core=f"Warm. {phrase}")
        ordinary = (
            "Read the last two messages before answering.", "Summarize several messages from the inbox.",
            "Answer questions about the several messages in the inbox.", "Keep replies short when the owner is busy.",
            "Two tools are available.", "查看最近几条消息再回答。",
        )
        for phrase in ordinary:
            with self.subTest(phrase=phrase):
                self.assertIn(phrase[:12], self.compile(persona_core=phrase).system_prompt)

    def test_compact_relation_reader_and_actor_visibility(self):
        def relation(contact_id, *, trust_domain, viewer_contact_id):
            # The compiler names the authenticated contact as the viewer (W3A cold-review note).
            self.assertEqual((contact_id, trust_domain, viewer_contact_id), ("ida", "peer", "ida"))
            return self.ams.relation

        self.ams.get_contact_relation = relation
        ctx = self.compile(contact_id="ida", trust_domain="peer", visible_node_ids=["prism"])
        self.assertIn("ida-style", _body(ctx))
        self.assertEqual(list(ctx.exposed_neighbor_ids), [])

    def test_scripts_with_line_breaks_and_tuple_schema(self):
        description = self.obj.schema.actions[0]
        description["parameters"]["enum"] = ("red", "blue")
        ctx = self.compile()
        self.assertEqual(ctx.model_input()["tools_schema"][0]["parameters"]["enum"], ["red", "blue"])
        for phrase in ("send 2-3\nshort messages", "每隔两小时\n去上网", "像微\u200b信一样发"):
            with self.subTest(phrase=phrase), self.assertRaises(ValueError):
                description["description"] = phrase
                self.compile()

    def test_native_decay_is_read_only_even_on_an_inherited_port(self):
        class LocalGraph(EventTopologyGraph):
            pass

        graph = LocalGraph(clock=lambda: 2_000_000, tau_ref=1.0, vis_threshold=0.1)
        graph.ingest_event(WorldEvent(seq=1, ts=1.0, kind="object.invoked", actor_id="luna",
                                      source_id="prism", target_ids=("lens",), event_id="seed"))
        compiler = GoalContextCompiler(topology=graph)
        before = deepcopy(graph.edge_log())
        self.assertEqual(self.compile(compiler=compiler, now=1).exposed_neighbor_ids, ("lens",))
        self.assertFalse(self.compile(compiler=compiler, now=100).exposed_neighbor_ids)
        self.assertEqual(graph.edge_log(), before)
        self.assertFalse(graph.expose_neighbors("prism", k=1, t=100))
        self.assertGreater(len(graph.edge_log()), len(before))

    def test_exposure_adapter_is_authoritative_even_with_a_raw_weight_method(self):
        graph = SimpleNamespace(
            expose_neighbors=lambda node, now: [
                {"node_id": "restricted", "weight": 1.0, "trust_domain": "owner"},
                {"node_id": "lens", "weight": 0.5, "state_summary": {"trust_domain": "public"}},
            ],
            edge_weight=lambda *args, **kwargs: self.fail("bypassed exposure policy"),
        )
        ctx = self.compile(compiler=GoalContextCompiler(topology=graph), trust_domain="public",
                           visible_node_ids=["prism", "lens", "restricted"], neighbor_limit=1)
        self.assertEqual(ctx.exposed_neighbor_ids, ("lens",))

    def test_capture_is_actor_bound_and_compile_uses_only_detached_state(self):
        with self.assertRaises(PermissionError):
            WorldViewSnapshot.capture(_Instrument(vis=("other",)), "luna")
        frozen = WorldViewSnapshot.capture(self.obj, "luna")
        self.obj.summary.clear()
        self.obj.schema.actions.clear()
        self.assertEqual(self.obj.readers, ["luna"])
        with self.assertRaises(PermissionError):
            frozen.view("other")
        with patch.object(self.obj, "view", side_effect=AssertionError("unexpected read")):
            args = {"objects": [frozen], "goal_kind": "task_work", "trust_domain": "owner", "now": 4}
            result = compile_context(actor_id="luna", **args)
            other = compile_context(actor_id="other", **args)
        self.assertIn("spectrum-violet", _body(result))
        self.assertEqual(list(result.tools_schema), [_action()])
        self.assertNotIn("spectrum-violet", _body(other))
        self.assertFalse(other.tools_schema)

    def test_external_persona_and_action_visibility_are_explicit(self):
        self.obj.schema.actions.append({**_action("restricted"), "trust_domain": "owner"})
        ctx = self.compile("social_browse_or_share", trust_domain="peer", contact_id="ida",
                           persona_core={"trust_domain": "public", "content": "public-persona"},
                           visible_node_ids=["prism", "lens"])
        self.assertIn("public-persona", ctx.system_prompt)
        self.assertEqual(list(ctx.tools_schema), [_action()])
        self.assertNotIn("restricted", _all_channels(ctx))
        self.assertNotIn("calm-curious", _body(self.compile(trust_domain="public")))


def _crash_after_inference(root, meta):
    ledger = LLMCallLedger(root)
    ctx = compile_context(goal_kind="casual_chat", actor_id="luna", trust_domain="owner",
                          now=20, wake_id=meta["wake_id"])

    def adapter(**kwargs):
        with (root / "adapter-count").open("ab") as stream:
            stream.write(b"1")
        return "returned"

    def before_commit(row):
        os._exit(42 if row["raw_response"] == "returned" else 43)

    with patch.object(ledger, "_finish", before_commit):
        ledger.invoke_logged(adapter, ctx, **meta)


class TestCallLedger(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.ledger = LLMCallLedger(self.root)
        self.path = self.root / "llm_calls.jsonl"
        self.starts_path = self.root / "llm_call_starts.jsonl"
        self.ctx = GoalContextCompiler(ams=_Recall(), topology=_Neighbors(), objects=[_Instrument()]).compile_context(
            goal_kind="autonomous_wake", actor_id="luna", trust_domain="owner", winner_node="prism",
            wake_id="w1", now=20, include_resolved_loops=True, persona_core="真诚\n好奇",
            recent_turns=[{"role": "user", "content": "蓝色\t光谱\n左右"}],
        )
        self.meta = {"call_id": "i1", "wake_id": "w1", "model": "offline", "ts": 22.5,
                     "caused_by": {"kind": "wake", "ref_id": "w1"}}

    def test_actual_model_input_response_and_audit_are_identical(self):
        observed = []
        reply = '  "散射" \n⭐\r\n'

        def inference(**kwargs):
            observed.append(deepcopy(kwargs))
            kwargs["messages"].clear()
            kwargs["tools_schema"][0]["description"] = "adapter copy"
            return reply

        self.assertEqual(invoke_logged(inference, self.ctx, ledger=self.ledger, **self.meta), reply)
        self.assertEqual(len(observed), 1)
        start = json.loads(self.starts_path.read_bytes())
        self.assertEqual({k: start[k] for k in ("call_id", "actor_id", "wake_id", "ts", "caused_by")},
                         {"call_id": "i1", "actor_id": "luna", "wake_id": "w1", "ts": 22.5,
                          "caused_by": self.meta["caused_by"]})
        self.assertEqual(self.ledger.reconcile(), {"unknown": [], "terminal_only": []})
        self.assertEqual(observed[0], self.ctx.model_input())
        self.assertEqual(observed[0]["tools_schema"], [_action()])
        self.assertEqual(observed[0]["messages"][-1]["content"], "蓝色\t光谱\n左右")
        raw = self.path.read_bytes()
        self.assertEqual(raw.count(b"\n"), 1)
        expected = dict(self.meta, **observed[0], goal_kind="autonomous_wake", actor_id="luna", trust_domain="owner",
                        compiled_tokens_est=self.ctx.compiled_tokens_est, recalled_memory_ids=list(self.ctx.recalled_memory_ids),
                        recalled_loop_ids=list(self.ctx.recalled_loop_ids), exposed_neighbor_ids=["lens", "lamp"],
                        raw_response=reply)
        self.assertEqual(json.loads(raw), expected)
        self.assertIn({"loop_id": "loop-closed", "status": "resolved"}, expected["recalled_loop_ids"])

    def test_append_reopen_and_unique_call_ids_before_inference(self):
        first = self.ledger.record(self.ctx, raw_response="first", **self.meta)
        prefix = self.path.read_bytes()
        self.assertEqual(json.loads(prefix), first)
        other = LLMCallLedger(self.root)
        other.record(self.ctx, raw_response="next", **dict(self.meta, call_id="i2"))
        self.assertTrue(self.path.read_bytes().startswith(prefix))
        for ledger, key in ((other, "i1"), (self.ledger, "i2")):
            with self.assertRaises(ValueError):
                ledger.invoke_logged(lambda **kw: self.fail("repeated inference"), self.ctx,
                                     **dict(self.meta, call_id=key))
        self.assertEqual(len(self.path.read_bytes().splitlines()), 2)

    def test_model_failure_preserves_input_and_propagates_without_error_detail(self):
        def offline(**kw):
            raise RuntimeError("sensitive service detail")

        with self.assertRaisesRegex(RuntimeError, "sensitive"):
            self.ledger.invoke_logged(offline, self.ctx, **self.meta)
        record = json.loads(self.path.read_bytes())
        self.assertEqual(record["error_type"], "RuntimeError")
        self.assertEqual(record["raw_response"], "")
        self.assertEqual(record["messages"], self.ctx.model_input()["messages"])
        self.assertNotIn("sensitive", _json(record))
        self.assertEqual(json.loads(self.starts_path.read_bytes())["call_id"], record["call_id"])
        self.assertEqual(LLMCallLedger(self.root).reconcile(), {"unknown": [], "terminal_only": []})
        with self.assertRaises(ValueError):
            self.ledger.invoke_logged(offline, self.ctx, **self.meta)

    def test_reject_invalid_metadata_before_calling_adapter(self):
        for changes in ({"call_id": ""}, {"model": " "}, {"ts": float("inf")}, {"wake_id": "w2"},
                        {"caused_by": {"kind": "wake", "ref_id": "w2"}}, {"caused_by": None}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.ledger.invoke_logged(lambda **kw: self.fail("invalid input"), self.ctx, **dict(self.meta, **changes))
        self.assertFalse(self.path.exists())
        self.assertFalse(self.starts_path.exists())

    def starts(self):
        path = self.root / "llm_call_starts.jsonl"
        return [json.loads(x) for x in path.read_bytes().splitlines()] if path.exists() else []

    def test_the_start_record_is_on_disk_before_the_adapter_runs(self):
        seen = []

        def inference(**kwargs):
            seen.append([row["call_id"] for row in self.starts()])
            self.assertFalse(self.path.exists() and self.path.read_bytes())
            return "ok"

        self.ledger.invoke_logged(inference, self.ctx, **self.meta)
        self.assertEqual(seen, [["i1"]])
        start, done = self.starts()[0], json.loads(self.path.read_bytes())
        self.assertEqual(start.pop("phase"), "start")
        self.assertEqual(start, {k: v for k, v in done.items() if k != "raw_response"})

    def test_no_inference_when_the_start_record_cannot_be_written(self):
        (self.root / "llm_call_starts.jsonl").mkdir()  # the start log cannot be opened for append
        calls = []
        with self.assertRaises(OSError):
            self.ledger.invoke_logged(lambda **kw: calls.append(1) or "wrong", self.ctx, **self.meta)
        self.assertEqual(calls, [])
        self.assertFalse(self.path.exists() and self.path.read_bytes())

    def test_a_started_call_without_an_outcome_is_reconciled_as_unknown_and_never_rerun(self):
        from harness_agent.runtime import goal_context_compiler as gcc
        row = gcc._call_input(self.ctx, "lost", "w1", "offline", 22.5, {"kind": "wake", "ref_id": "w1"})
        self.ledger._claim(row)  # the process dies here, after the start and before any outcome
        fresh = LLMCallLedger(self.root)
        with self.assertRaises(ValueError):
            fresh.invoke_logged(lambda **kw: self.fail("a started id ran twice"), self.ctx,
                                **dict(self.meta, call_id="lost"))
        with self.assertRaises(ValueError):  # nor can a result be written for it after the fact
            fresh.record(self.ctx, raw_response="made up", **dict(self.meta, call_id="lost"))
        before = self.starts_path.read_bytes()
        for reader in (fresh, LLMCallLedger(self.root)):
            self.assertEqual(reader.reconcile(), {"unknown": ["lost"], "terminal_only": []})
            self.assertFalse(self.path.exists() and self.path.read_bytes())
            self.assertEqual(self.starts_path.read_bytes(), before)
            self.assertEqual(self.starts(), [dict(row, phase="start")])

    def test_a_call_still_in_inference_is_not_marked_unknown(self):
        entered, release = Event(), Event()

        def slow(**kwargs):
            entered.set()
            self.assertTrue(release.wait(10))
            return "late but real"

        other = LLMCallLedger(self.root)
        with ThreadPoolExecutor(max_workers=1) as pool:
            worker = pool.submit(self.ledger.invoke_logged, slow, self.ctx, **self.meta)
            try:
                self.assertTrue(entered.wait(10))
                other.invoke_logged(lambda **kw: "first", self.ctx, **dict(self.meta, call_id="faster"))
                self.assertEqual(other.reconcile(), {"unknown": [], "terminal_only": []})
                self.assertEqual(json.loads(self.path.read_bytes())["call_id"], "faster")
            finally:
                release.set()
            self.assertEqual(worker.result(), "late but real")
        self.assertEqual([r["call_id"] for r in self.starts()], ["i1", "faster"])
        rows = [json.loads(line) for line in self.path.read_bytes().splitlines()]
        self.assertEqual([(r["call_id"], r["raw_response"]) for r in rows], [("faster", "first"), ("i1", "late but real")])
        self.assertEqual(LLMCallLedger(self.root).reconcile(), {"unknown": [], "terminal_only": []})

    def test_the_adapter_count_matches_the_ledger_outcomes(self):
        from harness_agent.runtime import goal_context_compiler as gcc
        calls = []

        def adapter(**kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError("offline")
            return f"r{len(calls)}"

        for n in range(4):
            try:
                self.ledger.invoke_logged(adapter, self.ctx, **dict(self.meta, call_id=f"c{n}"))
            except RuntimeError:
                pass
        self.ledger._claim(gcc._call_input(self.ctx, "crashed", "w1", "offline", 23.0,
                                           {"kind": "wake", "ref_id": "w1"}))
        self.assertEqual(LLMCallLedger(self.root).reconcile(), {"unknown": ["crashed"], "terminal_only": []})
        rows = [json.loads(x) for x in self.path.read_bytes().splitlines()]
        self.assertEqual(len(self.starts()), 5)
        self.assertEqual(len(rows), len(calls))
        self.assertEqual([r["call_id"] for r in rows], ["c0", "c1", "c2", "c3"])
        self.assertEqual([r.get("error_type") for r in rows], [None, "RuntimeError", None, None])

    def test_a_ledger_shortened_under_a_live_instance_is_refused(self):
        self.ledger.record(self.ctx, raw_response="one", **self.meta)
        self.ledger.record(self.ctx, raw_response="two", **dict(self.meta, call_id="i2"))
        first_line = self.path.read_bytes().splitlines(keepends=True)[0]
        self.path.write_bytes(first_line)  # someone drops the last committed call
        with self.assertRaisesRegex(ValueError, "truncated"):
            self.ledger.invoke_logged(lambda **kw: self.fail("inference on a shortened ledger"), self.ctx,
                                      **dict(self.meta, call_id="i3"))
        self.assertEqual(self.path.read_bytes(), first_line)

    def test_truncation_of_committed_ledger_rejected_before_call(self):
        self.ledger.record(self.ctx, raw_response="first", **self.meta)
        self.path.write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "truncated"):
            self.ledger.invoke_logged(lambda **kw: self.fail("truncated ledger"), self.ctx,
                                      **dict(self.meta, call_id="i2"))
        self.assertEqual(self.path.read_bytes(), b"")
        self.assertFalse(self.starts_path.exists())

    def test_failed_start_sync_blocks_adapter_and_reserves_uncertain_id(self):
        with patch("os.fsync", side_effect=OSError("sync failed")), self.assertRaisesRegex(OSError, "sync failed"):
            self.ledger.invoke_logged(lambda **kw: self.fail("unsynced start"), self.ctx, **self.meta)
        reopened = LLMCallLedger(self.root)
        self.assertEqual(reopened.reconcile()["unknown"], ["i1"])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            reopened.invoke_logged(lambda **kw: self.fail("unsafe retry"), self.ctx, **self.meta)

    def test_rejected_terminal_write_keeps_the_reserved_id_and_does_not_retry(self):
        calls = []

        def offline(**kwargs):
            calls.append(1)
            return "returned"

        with (
            patch.object(self.ledger._calls, "append", side_effect=OSError("disk full")),
            self.assertRaisesRegex(OSError, "disk full"),
        ):
            self.ledger.invoke_logged(offline, self.ctx, **self.meta)
        self.assertFalse(self.path.exists())
        fresh = LLMCallLedger(self.root)
        self.assertEqual(fresh.reconcile(), {"unknown": ["i1"], "terminal_only": []})
        with self.assertRaisesRegex(ValueError, "duplicate"):
            fresh.invoke_logged(offline, self.ctx, **self.meta)
        self.assertEqual(calls, [1])

    def test_incomplete_new_start_cannot_impersonate_a_legacy_row(self):
        self.ledger.invoke_logged(lambda **kw: "ok", self.ctx, **self.meta)
        full = self.starts()[0]
        for key in ("phase", "caused_by"):
            with self.subTest(key=key):
                partial = {k: v for k, v in full.items() if k != key}
                self.starts_path.write_bytes((_json(partial) + "\n").encode())
                with self.assertRaisesRegex(ValueError, "invalid call start"):
                    LLMCallLedger(self.root).reconcile()

    def test_torn_start_blocks_new_invocations_without_repair(self):
        torn = b'{"call_id":"partial","actor_id":"luna","wake_id":"w0","ts":1}'
        self.starts_path.write_bytes(torn)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.ledger.invoke_logged(lambda **kw: self.fail("invalid start"), self.ctx, **self.meta)
        self.assertEqual(self.starts_path.read_bytes(), torn)

    def test_reconciliation_checks_actor_wake_and_time_across_journals(self):
        self.ledger.invoke_logged(lambda **kw: "ok", self.ctx, **self.meta)
        start = json.loads(self.starts_path.read_bytes())
        for field, value in (("actor_id", "other"), ("wake_id", "w2"), ("ts", 99),
                             ("caused_by", {"kind": "event", "ref_id": "different"})):
            with self.subTest(field=field):
                self.starts_path.write_text(_json({**start, field: value}) + "\n", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "mismatched"):
                    LLMCallLedger(self.root).reconcile()

    def test_crash_after_return_leaves_unknown_without_automatic_retry(self):
        self.ledger.record(self.ctx, raw_response="legacy", **dict(self.meta, call_id="old"))
        child = multiprocessing.get_context("spawn").Process(target=_crash_after_inference, args=(self.root, self.meta))
        child.start()
        try:
            child.join(30)
            self.assertEqual(child.exitcode, 42)
        finally:
            if child.is_alive():
                child.kill()
                child.join()
            child.close()
        self.assertEqual((self.root / "adapter-count").read_bytes(), b"1")
        self.assertEqual(json.loads(self.path.read_bytes())["call_id"], "old")
        for ledger in (self.ledger, LLMCallLedger(self.root)):
            self.assertEqual(ledger.reconcile(), {"unknown": ["i1"], "terminal_only": ["old"]})
            with self.assertRaisesRegex(ValueError, "duplicate"):
                ledger.invoke_logged(lambda **kw: self.fail("repeated invocation"), self.ctx, **self.meta)
            with self.assertRaisesRegex(ValueError, "duplicate"):
                ledger.record(self.ctx, raw_response="invented", **self.meta)
        self.ledger.invoke_logged(lambda **kw: "next", self.ctx, **dict(self.meta, call_id="i2"))
        self.assertEqual(self.ledger.reconcile()["unknown"], ["i1"])

    def test_same_id_contenders_share_one_durable_start(self):
        entered, release = Event(), Event()
        calls = []

        def adapter(**kwargs):
            calls.append(kwargs)
            self.assertEqual(json.loads(self.starts_path.read_bytes())["call_id"], "i1")
            entered.set()
            self.assertTrue(release.wait(10))
            return "only"

        other = LLMCallLedger(self.root)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.ledger.invoke_logged, adapter, self.ctx, **self.meta)
            try:
                self.assertTrue(entered.wait(10))
                second = pool.submit(other.invoke_logged, adapter, self.ctx, **self.meta)
            finally:
                release.set()
            self.assertEqual(first.result(), "only")
            with self.assertRaisesRegex(ValueError, "duplicate"):
                second.result()
        self.assertEqual(calls, [self.ctx.model_input()])
        self.assertEqual(json.loads(self.starts_path.read_bytes())["call_id"], "i1")
        self.assertEqual(json.loads(self.path.read_bytes())["raw_response"], "only")
        self.assertEqual(LLMCallLedger(self.root).reconcile(), {"unknown": [], "terminal_only": []})

    def test_owner_start_carries_the_message_cause_even_without_a_wake(self):
        ctx = compile_context(goal_kind="casual_chat", actor_id="luna", trust_domain="owner", now=20)
        cause = {"kind": "owner", "ref_id": "message-7"}

        def reply(**kwargs):
            self.assertEqual(self.starts()[0]["caused_by"], cause)
            self.assertIsNone(self.starts()[0]["wake_id"])
            return "received"

        self.ledger.invoke_logged(reply, ctx, **dict(self.meta, wake_id=None, caused_by=cause))
        self.assertEqual(json.loads(self.path.read_bytes())["caused_by"], cause)

    def test_both_previous_start_formats_and_legacy_unknown_are_read_only(self):
        row = self.ledger.record(self.ctx, raw_response="ok", **self.meta)
        old = {k: row[k] for k in ("call_id", "actor_id", "wake_id", "ts")}
        full = {k: v for k, v in row.items() if k != "raw_response"}
        starts = [old, dict(old, call_id="lost"), dict(old, call_id="real"),
                  dict(full, call_id="synthetic", phase="start")]
        synthetic = dict(full, call_id="synthetic", error_type="OutcomeUnknown", raw_response="")
        self.starts_path.write_bytes(b"".join((_json(r) + "\n").encode() for r in starts))
        with self.path.open("ab") as stream:
            stream.write((_json(synthetic) + "\n").encode())
            # The four-key version never synthesized failures, even for this exception name.
            stream.write((_json(dict(synthetic, call_id="real")) + "\n").encode())
        before = self.starts_path.read_bytes(), self.path.read_bytes()
        reader = LLMCallLedger(self.root)
        for key in ("i1", "lost", "synthetic", "real"):
            with self.assertRaisesRegex(ValueError, "duplicate"):
                reader.invoke_logged(lambda **kw: self.fail("retry"), self.ctx, **dict(self.meta, call_id=key))
        self.assertEqual(reader.reconcile(), {"unknown": ["lost", "synthetic"], "terminal_only": []})
        self.assertEqual(before, (self.starts_path.read_bytes(), self.path.read_bytes()))

    def test_real_exception_named_outcome_unknown_remains_a_failure(self):
        class OutcomeUnknown(Exception):
            pass

        def offline(**kw):
            raise OutcomeUnknown()

        with self.assertRaises(OutcomeUnknown):
            self.ledger.invoke_logged(offline, self.ctx, **self.meta)
        self.assertEqual(json.loads(self.path.read_bytes())["error_type"], "OutcomeUnknown")
        self.assertEqual(LLMCallLedger(self.root).reconcile(), {"unknown": [], "terminal_only": []})

    def test_torn_tail_is_never_extended_or_destroyed(self):
        self.ledger.record(self.ctx, raw_response="intact", **self.meta)
        intact = self.path.read_bytes()
        # Missing commit delimiter even when the JSON itself is complete and valid.
        row = dict(json.loads(intact), call_id="torn")
        for tail in (b'{"call_id":"torn"', _json(row).encode()):
            with self.subTest(length=len(tail)):
                damaged = intact + tail
                self.path.write_bytes(damaged)
                with self.assertRaisesRegex(ValueError, "incomplete"):
                    self.ledger.invoke_logged(lambda **kw: self.fail("torn input"), self.ctx,
                                              **dict(self.meta, call_id="i2"))
                self.assertEqual(self.path.read_bytes(), damaged)


if __name__ == "__main__":
    unittest.main()
