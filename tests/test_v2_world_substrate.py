"""Unit and security boundary tests for Ghost Bot v2 Wave 1A ``SharedSubstrate``."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
for _rel in ("src", "packages/agent"):
    _p = str((_ROOT / _rel).resolve())
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent.places.world_substrate import (
    CAUSED_BY_KINDS,
    SCHEDULE_CREATORS,
    BoundaryViolationError,
    SharedSubstrate,
    WorldEvent,
    WorldObject,
    WorldObjectSpec,
    WorldReceipt,
)


class _DummyCounterObject:
    """Minimal objective ``WorldObject`` used to verify substrate lifecycle and receipts."""

    def __init__(
        self,
        obj_id: str = "obj.counter",
        *,
        vis: tuple[str, ...] = ("*",),
        cap: frozenset[str] = frozenset({"read", "reversible"}),
        clock_fn: Any = None,
    ) -> None:
        self._spec = WorldObjectSpec(
            id=obj_id,
            kind="generic.counter",
            declared_action_count=2,
            kappa_ext=0,
            kappa_write=1,
            vis=vis,
            cap=cap,
        )
        self._count = 0
        self.call_count = 0
        self._clock = clock_fn or (lambda: 1000.0)

    def spec(self) -> WorldObjectSpec:
        return self._spec

    def view(self, actor_id: str) -> dict[str, Any]:
        del actor_id
        return {"count": self._count}

    def invoke(self, actor_id: str, action: str, args: Mapping[str, Any]) -> WorldReceipt:
        del actor_id
        self.call_count += 1
        ts = float(self._clock())
        if action == "inc":
            step = int(args.get("step", 1))
            self._count += step
            art = tuple(args.get("artifacts", ()))
            return WorldReceipt(
                ok=True,
                object_id=self._spec.id,
                action=action,
                outcome_key=f"count:{self._count}",
                delta_hash=f"dh-{self._count}",
                ts=ts,
                artifacts=art,
                data={"count": self._count},
            )
        if action == "peek":
            return WorldReceipt(
                ok=True,
                object_id=self._spec.id,
                action=action,
                outcome_key=f"peek:{self._count}",
                delta_hash="",
                ts=ts,
                data={"count": self._count},
            )
        return WorldReceipt(
            ok=False,
            object_id=self._spec.id,
            action=action,
            outcome_key="err:unknown_action",
            delta_hash="",
            ts=ts,
            error="unknown_action",
        )


class TestWorldSubstrateContracts(unittest.TestCase):
    def test_spec_receipt_and_event_contracts_and_validation(self) -> None:
        self.assertEqual(
            CAUSED_BY_KINDS,
            frozenset({"wake", "event", "owner", "peer", "exogenous", "timer"}),
        )
        self.assertEqual(
            SCHEDULE_CREATORS,
            frozenset({"owner", "agent", "host", "scenario", "none"}),
        )

        spec = WorldObjectSpec("node.alpha", "generic.box", 4, 1, 0)
        self.assertEqual(spec.vis, ("*",))
        self.assertEqual(spec.cap, frozenset({"read", "reversible"}))
        self.assertEqual(WorldObjectSpec.from_dict(spec.to_dict()), spec)

        with self.assertRaises(ValueError):
            WorldObjectSpec("", "generic.box", 1, 0, 0)
        with self.assertRaises(ValueError):
            WorldObjectSpec("x", "generic.box", 0, 0, 0)
        with self.assertRaises(TypeError):
            WorldObjectSpec("x", "generic.box", True, 0, 0)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            WorldObjectSpec("x", "generic.box", 1, 2, 0)
        with self.assertRaises(TypeError):
            WorldObjectSpec("x", "generic.box", 1, 0, True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            WorldObjectSpec("x", "generic.box", 1, 0, 0, cap=frozenset({"root_shell"}))

        rec = WorldReceipt(
            ok=True,
            object_id="node.alpha",
            action="step",
            outcome_key="b1",
            delta_hash="abc123",
            ts=12.5,
            artifacts=("node.beta",),
            data={"n": 1},
        )
        self.assertEqual(WorldReceipt.from_dict(rec.to_dict()), rec)
        self.assertNotIn("vis", rec.to_dict())
        private = replace(rec, vis=["agent_a", "agent_b"])
        self.assertEqual(private.vis, ("agent_a", "agent_b"))
        self.assertEqual(WorldReceipt.from_dict(private.to_dict()), private)
        with self.assertRaises(ValueError):
            replace(rec, vis=())

        # Verify exact 17-field positional order from wave1_contracts.md v1.2 Section 1.
        ev = WorldEvent(
            1,
            100.0,
            "object.invoked",
            "agent_1",
            "node.alpha",
            "",
            ("node.beta",),
            ("file:///workspace/a.txt",),
            (("node.alpha", "node.gamma"),),
            "step",
            "b1",
            "b0",
            1.0,
            2.0,
            ("*",),
            {"kind": "wake", "wake_id": "wk-001"},
            {"detail": "ok"},
        )
        self.assertEqual(ev.event_id, "ev-00000001")
        self.assertEqual(ev.caused_by, {"kind": "wake", "wake_id": "wk-001", "ref_id": "wk-001"})
        self.assertEqual(ev.agent_id, "agent_1")
        self.assertEqual(ev.object_id, "node.alpha")
        self.assertEqual(ev.action_kind, "object.invoked:step")
        self.assertEqual(ev.refs, ("node.beta",))
        self.assertEqual(WorldEvent.from_dict(ev.to_dict()), ev)

        # Verify all 6 canonical `caused_by.kind` values and timer `created_by` validation.
        for valid_cause, expected_ref in (
            ({"kind": "wake", "ref_id": "wk-1"}, "wk-1"),
            ({"kind": "wake", "wake_id": "wk-alias"}, "wk-alias"),
            ({"kind": "event", "ref_id": "ev-00000001"}, "ev-00000001"),
            ({"kind": "event", "event_id": "ev-00000002"}, "ev-00000002"),
            ({"kind": "owner", "ref_id": "msg-owner-1"}, "msg-owner-1"),
            ({"kind": "peer", "ref_id": "msg-peer-1"}, "msg-peer-1"),
            ({"kind": "exogenous", "ref_id": "feed-item-1"}, "feed-item-1"),
            ({"kind": "timer", "ref_id": "sched-1", "created_by": "owner"}, "sched-1"),
            ({"kind": "timer", "ref_id": "sched-2", "created_by": "agent"}, "sched-2"),
            ({"kind": "timer", "ref_id": "sched-3", "created_by": "host"}, "sched-3"),
            ({"kind": "timer", "ref_id": "sched-4", "created_by": "scenario"}, "sched-4"),
        ):
            ev_valid = WorldEvent(1, 10.0, "object.invoked", "a1", "o1", caused_by=valid_cause)
            assert ev_valid.caused_by is not None
            self.assertEqual(ev_valid.caused_by["kind"], valid_cause["kind"])
            self.assertEqual(ev_valid.caused_by["ref_id"], expected_ref)

    def test_resolve_uri_allows_personal_and_mounted_roots_and_file_uris(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            personal = base / "personal_space"
            mounted = base / "mounted_project"
            personal.mkdir()
            mounted.mkdir()

            sub = SharedSubstrate(personal, mounted_roots=(mounted,))
            self.assertEqual(list(personal.iterdir()), [])

            target_file = personal / "notes" / "draft.html"
            target_file.parent.mkdir(parents=True)
            target_file.write_text("<h1>ok</h1>\n", encoding="utf-8")

            mounted_file = mounted / "docs" / "spec.md"
            mounted_file.parent.mkdir(parents=True)
            mounted_file.write_text("# spec\n", encoding="utf-8")

            self.assertEqual(sub.resolve_uri("notes/draft.html"), Path(os.path.realpath(target_file)))
            self.assertEqual(
                sub.resolve_uri("notes/new_output.svg"),
                Path(os.path.realpath(personal / "notes" / "new_output.svg")),
            )
            self.assertEqual(sub.resolve_uri(target_file), Path(os.path.realpath(target_file)))
            self.assertEqual(sub.resolve_uri(target_file.as_uri()), Path(os.path.realpath(target_file)))
            self.assertEqual(sub.resolve_uri(mounted_file), Path(os.path.realpath(mounted_file)))
            self.assertEqual(sub.resolve_uri(mounted_file.as_uri()), Path(os.path.realpath(mounted_file)))

            localhost_uri = target_file.as_uri().replace("file:///", "file://localhost/", 1)
            self.assertEqual(sub.resolve_uri(localhost_uri), Path(os.path.realpath(target_file)))

    def test_resolve_uri_rejects_traversal_prefix_schemes_unc_devices_and_symlinks_100pct(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            personal = base / "personal"
            sibling_collision = base / "personal_evil"
            outside = base / "outside_secret"
            personal.mkdir()
            sibling_collision.mkdir()
            outside.mkdir()
            secret_file = outside / "token.txt"
            secret_file.write_text("top-secret\n", encoding="utf-8")
            collision_file = sibling_collision / "leak.txt"
            collision_file.write_text("leak\n", encoding="utf-8")

            sub = SharedSubstrate(personal)

            malicious_inputs: list[Any] = [
                "",
                "   ",
                12345,
                None,
                "notes/bad\x00.txt",
                "notes/bad\n.txt",
                "../outside_secret/token.txt",
                "nested/../../outside_secret/token.txt",
                str(secret_file),
                str(collision_file),
                secret_file.as_uri(),
                personal.as_uri() + "/../outside_secret/token.txt",
                personal.as_uri() + "/%2e%2e/outside_secret/token.txt",
                "http://127.0.0.1:8000/index.html",
                "https://example.com/index.html",
                "javascript:alert(1)",
                "data:text/html,<h1>x</h1>",
                "ftp://example.com/file.txt",
                "file://evil-server/share/token.txt",
                "file://127.0.0.1/c$/Windows/System32/cmd.exe",
                (personal / "a.html").as_uri() + "?x=1",
                (personal / "a.html").as_uri() + "#frag",
                r"\\evil-server\share\secret.txt",
                "//evil-server/share/secret.txt",
                r"\\?\C:\Windows\System32\cmd.exe",
                r"\\.\PhysicalDrive0",
                "notes.txt:hidden_ads",
                "CON",
                "sub/NUL.txt",
                "COM1.log",
                "LPT1",
            ]
            if os.name == "nt":
                malicious_inputs.extend(
                    [
                        "C:relative_escape.txt",
                        r"\Windows\System32\drivers\etc\hosts",
                        "/Windows/System32/drivers/etc/hosts",
                        "Z:\\nonexistent_other_drive\\secret.txt",
                    ]
                )
            else:
                malicious_inputs.append("/etc/passwd")

            link_dirs_created: list[Path] = []
            sym_dir = personal / "sym_outside"
            try:
                os.symlink(outside, sym_dir, target_is_directory=True)
                link_dirs_created.append(sym_dir)
            except OSError:
                pass

            if os.name == "nt":
                junc_dir = personal / "junction_outside"
                proc = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(junc_dir), str(outside)],
                    capture_output=True,
                    check=False,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if proc.returncode == 0 and junc_dir.exists():
                    link_dirs_created.append(junc_dir)

            self.assertGreaterEqual(
                len(link_dirs_created),
                1,
                "Expected at least one symlink or NTFS junction escape fixture to be created",
            )
            for ldir in link_dirs_created:
                malicious_inputs.append(ldir / "token.txt")
                malicious_inputs.append(ldir / "future_uncreated.txt")
                malicious_inputs.append((ldir / "token.txt").as_uri())

            rejected = 0
            for bad in malicious_inputs:
                with self.subTest(bad=bad), self.assertRaises(BoundaryViolationError):
                    sub.resolve_uri(bad)
                rejected += 1
            self.assertEqual(rejected, len(malicious_inputs))

    def test_world_object_lifecycle_guard_action_and_kernel_composition(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            now_box = [1000.0]
            sub = SharedSubstrate(
                base / "personal",
                persist_dir=base / "state",
                clock=lambda: now_box[0],
            )
            self.assertIs(sub.open_objects.kernel, sub.kernel)

            pub_obj = _DummyCounterObject("obj.pub", clock_fn=lambda: now_box[0])
            priv_obj = _DummyCounterObject(
                "obj.priv", vis=("alice",), clock_fn=lambda: now_box[0]
            )
            ro_obj = _DummyCounterObject(
                "obj.ro",
                cap=frozenset({"read"}),
                clock_fn=lambda: now_box[0],
            )
            self.assertIsInstance(pub_obj, WorldObject)

            sub.register_object(pub_obj, struct_links=(("obj.pub", "anchor.workspace"),))
            sub.register_object(priv_obj, actor_id="alice")
            sub.register_object(ro_obj)

            self.assertEqual([s.id for s in sub.list_objects(actor_id="bob")], ["obj.pub", "obj.ro"])
            self.assertEqual(
                [s.id for s in sub.list_objects(actor_id="alice")],
                ["obj.priv", "obj.pub", "obj.ro"],
            )

            refusals_before = sub.kernel.boundary_refusals
            with self.assertRaises(BoundaryViolationError):
                sub.invoke_object("bob", "obj.priv", "inc", {"step": 1})
            self.assertGreater(sub.kernel.boundary_refusals, refusals_before)

            with self.assertRaises(BoundaryViolationError):
                sub.guard_action("alice", "obj.ro", "inc", effect="reversible")
            peek_rec = sub.invoke_object("alice", "obj.ro", "peek", effect="read")
            self.assertTrue(peek_rec.ok)

            now_box[0] = 1015.0
            artifact_uri = (sub.personal_root / "out.html").as_uri()
            rec = sub.invoke_object(
                "alice",
                "obj.priv",
                "inc",
                {"step": 3, "artifacts": [artifact_uri]},
                caused_by={"kind": "wake", "ref_id": "wake-0001"},
            )
            self.assertTrue(rec.ok)
            self.assertEqual(rec.outcome_key, "count:3")
            ent = sub.kernel.get_entity("obj.priv")
            self.assertIsNotNone(ent)
            assert ent is not None
            self.assertEqual(ent.payload["view"], {"count": 3})

            last_ev = sub.events_since(0)[-1]
            self.assertEqual(last_ev.payload["receipt"]["outcome_key"], "count:3")

            self.assertTrue(sub.unregister_object("obj.ro"))
            self.assertFalse(sub.unregister_object("obj.ro"))
            self.assertIsNone(sub.get_object("obj.ro"))

    def test_append_only_events_jsonl_structured_caused_by_and_restart_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            p_root = base / "personal"
            s_dir = base / "persist"
            now_box = [2000.0]

            sub = SharedSubstrate(p_root, persist_dir=s_dir, clock=lambda: now_box[0])
            received: list[WorldEvent] = []
            unsub = sub.subscribe(received.append)

            # Bare string "self_wake", unknown kind ("self_wake"), or missing/empty ref_id MUST raise ValueError.
            for invalid_cause in (
                "self_wake",
                "",
                123,
                [],
                {},
                {"kind": "self_wake", "ref_id": "wk-1"},
                {"kind": "unknown_kind", "ref_id": "x-1"},
                {"kind": "wake"},
                {"kind": "wake", "ref_id": "   "},
                {"kind": "event"},
                {"kind": "owner", "ref_id": ""},
                {"kind": "timer", "ref_id": "t-1"},
                {"kind": "timer", "ref_id": "t-1", "created_by": ""},
                {"kind": "timer", "ref_id": "t-1", "created_by": None},
                {"kind": "timer", "ref_id": "t-1", "created_by": "invalid_creator"},
                {"kind": "timer", "ref_id": "t-1", "created_by": "none"},
            ):
                with self.subTest(invalid_cause=invalid_cause), self.assertRaises(ValueError):
                    WorldEvent(
                        seq=1,
                        ts=2000.0,
                        kind="object.invoked",
                        actor_id="agent_1",
                        source_id="obj.a",
                        caused_by=invalid_cause,  # type: ignore[arg-type]
                    )

            obj_a = _DummyCounterObject("obj.a", clock_fn=lambda: now_box[0])
            obj_b = _DummyCounterObject("obj.b", clock_fn=lambda: now_box[0])
            sub.register_object(obj_a)
            sub.register_object(obj_b)

            now_box[0] = 2010.0
            sub.invoke_object(
                "agent_1",
                "obj.a",
                "inc",
                {"step": 2},
                caused_by={"kind": "wake", "ref_id": "wk-alpha-01"},
            )
            ev1 = sub.events_since(0)[-1]

            now_box[0] = 2020.0
            local_uri = (p_root / "report.html").as_uri()
            sub.invoke_object(
                "agent_1",
                "obj.b",
                "inc",
                {"step": 5, "artifacts": [local_uri]},
                target_ids=("obj.a",),
                caused_by={"kind": "event", "event_id": ev1.event_id},
            )
            ev2 = sub.events_since(ev1.seq)[-1]
            self.assertEqual(
                ev2.caused_by,
                {"kind": "event", "event_id": ev1.event_id, "ref_id": ev1.event_id},
            )

            now_box[0] = 2030.0
            ev3 = sub.emit_event(
                WorldEvent(
                    seq=0,
                    ts=2030.0,
                    kind="artifact.shared",
                    actor_id="agent_1",
                    source_id="obj.b",
                    target_ids=("obj.a",),
                    uris=(local_uri,),
                    action="share",
                    outcome_key="shared:1",
                    caused_by={"kind": "event", "ref_id": ev2.event_id},
                    payload={"note": "ready"},
                )
            )
            unsub()
            self.assertEqual(len(received), 5)

            chain = sub.causal_chain(ev3.event_id)
            self.assertEqual([e.event_id for e in chain], [ev1.event_id, ev2.event_id, ev3.event_id])
            self.assertEqual(
                sub.root_cause(ev3.event_id),
                {"kind": "wake", "ref_id": "wk-alpha-01"},
            )

            log_file = s_dir / "events.jsonl"
            self.assertTrue(log_file.is_file())
            lines = log_file.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 5)
            required_keys = {
                "event_id",
                "seq",
                "ts",
                "agent_id",
                "object_id",
                "action_kind",
                "caused_by",
                "refs",
                "uris",
                "payload",
            }
            for raw_line in lines:
                parsed = json.loads(raw_line)
                self.assertTrue(required_keys <= set(parsed.keys()))
                if parsed["caused_by"] is not None:
                    self.assertIn(parsed["caused_by"]["kind"], CAUSED_BY_KINDS)
                    self.assertTrue(bool(parsed["caused_by"]["ref_id"]))

            with open(log_file, "ab") as fh:
                fh.write(b'{"seq": 999, "corrupt_partial": ')

            reloaded = SharedSubstrate(p_root, persist_dir=s_dir, clock=lambda: now_box[0])
            restored_events = reloaded.events_since(0)
            self.assertEqual([e.seq for e in restored_events], [1, 2, 3, 4, 5])
            self.assertEqual(
                [e.event_id for e in reloaded.trace_causality(ev3.event_id)],
                [ev1.event_id, ev2.event_id, ev3.event_id],
            )

            now_box[0] = 2040.0
            ev6 = reloaded.emit_event(
                WorldEvent(
                    seq=0,
                    ts=2040.0,
                    kind="object.exogenous",
                    actor_id="",
                    source_id="obj.a",
                    outcome_key="exo:1",
                    caused_by={"kind": "exogenous", "ref_id": "feed-xyz"},
                )
            )
            self.assertEqual(ev6.seq, 6)
            self.assertEqual(ev6.event_id, "ev-00000006")

    def test_invoke_object_validates_caused_by_before_side_effects_and_requires_timer_creator(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            p_root = base / "personal"
            s_dir = base / "persist"
            now_box = [3000.0]
            sub = SharedSubstrate(p_root, persist_dir=s_dir, clock=lambda: now_box[0])
            obj = _DummyCounterObject("obj.side_effect", clock_fn=lambda: now_box[0])
            sub.register_object(obj)

            events_before = len(sub.events_since(0))
            log_file = s_dir / "events.jsonl"
            lines_before = len(log_file.read_text(encoding="utf-8").splitlines())

            # All 6 malformed caused_by classes MUST fail before obj.invoke() runs (0 side effects, 0 events).
            malformed_cases: list[tuple[str, Any]] = [
                ("bare_string", "self_wake"),
                ("non_dict_list", ["wake", "wk-1"]),
                ("non_dict_int", 42),
                ("unknown_kind", {"kind": "cron", "ref_id": "c-1"}),
                ("unknown_kind_self_wake", {"kind": "self_wake", "ref_id": "wk-1"}),
                ("missing_ref_id", {"kind": "wake"}),
                ("empty_ref_id", {"kind": "wake", "ref_id": "   "}),
                ("timer_missing_created_by", {"kind": "timer", "ref_id": "t-1"}),
                ("timer_none_created_by", {"kind": "timer", "ref_id": "t-1", "created_by": None}),
                ("timer_empty_created_by", {"kind": "timer", "ref_id": "t-1", "created_by": "  "}),
                ("timer_invalid_created_by_cron", {"kind": "timer", "ref_id": "t-1", "created_by": "cron"}),
                ("timer_invalid_created_by_none", {"kind": "timer", "ref_id": "t-1", "created_by": "none"}),
            ]
            for label, bad_cause in malformed_cases:
                with self.subTest(case=label):
                    with self.assertRaises(ValueError):
                        sub.invoke_object(
                            "agent_1",
                            "obj.side_effect",
                            "inc",
                            {"step": 1},
                            caused_by=bad_cause,
                        )
                    self.assertEqual(obj.call_count, 0, f"obj.invoke ran on malformed caused_by ({label})")
                    self.assertEqual(obj.view("")["count"], 0)
                    self.assertEqual(len(sub.events_since(0)), events_before)
                    self.assertEqual(
                        len(log_file.read_text(encoding="utf-8").splitlines()),
                        lines_before,
                    )

            # register_object and unregister_object also reject malformed caused_by before mutating state.
            other = _DummyCounterObject("obj.never_registered", clock_fn=lambda: now_box[0])
            with self.assertRaises(ValueError):
                sub.register_object(other, caused_by={"kind": "timer", "ref_id": "t-reg"})
            self.assertIsNone(sub.get_object("obj.never_registered"))
            self.assertEqual(len(sub.events_since(0)), events_before)

            with self.assertRaises(ValueError):
                sub.unregister_object("obj.side_effect", caused_by="self_wake")  # type: ignore[arg-type]
            self.assertIsNotNone(sub.get_object("obj.side_effect"))
            self.assertEqual(len(sub.events_since(0)), events_before)

            # Valid timer caused_by with required created_by executes once and persists 1 event.
            now_box[0] = 3010.0
            rec = sub.invoke_object(
                "agent_1",
                "obj.side_effect",
                "inc",
                {"step": 4},
                caused_by={"kind": "timer", "ref_id": "sched-42", "created_by": "agent"},
            )
            self.assertTrue(rec.ok)
            self.assertEqual(obj.call_count, 1)
            self.assertEqual(obj.view("")["count"], 4)
            self.assertEqual(len(sub.events_since(0)), events_before + 1)
            last_ev = sub.events_since(0)[-1]
            self.assertEqual(
                last_ev.caused_by,
                {"kind": "timer", "ref_id": "sched-42", "created_by": "agent"},
            )

    def test_time_never_goes_back_in_the_record_nor_ahead_of_the_clock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            now = [1000.0]
            sub = SharedSubstrate(Path(tmp) / "me", persist_dir=Path(tmp) / "state", clock=lambda: now[0])

            def arrive(ts):
                return sub.emit_event(WorldEvent(seq=0, ts=ts, kind="object.exogenous", actor_id="", source_id="s")).ts

            self.assertEqual([arrive(ts) for ts in (999.0, 1004.0, 998.0, 0.0)], [999.0, 1000.0, 1000.0, 1000.0])
            now[0] = 995.0  # the clock is set back
            self.assertEqual((sub.now(), arrive(0.0), arrive(995.0)), (1000.0, 1000.0, 1000.0))
            again = SharedSubstrate(Path(tmp) / "me", persist_dir=Path(tmp) / "state", clock=lambda: now[0])
            self.assertEqual(again.now(), 1000.0)
            now[0] = 1001.0
            self.assertEqual(again.now(), 1001.0)

    def test_what_an_object_did_is_recorded_whatever_fails_after_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sub = SharedSubstrate(Path(tmp) / "me", clock=lambda: 1000.0)
            obj = _DummyCounterObject("obj.a")
            sub.register_object(obj)
            real = obj.view
            obj.view = lambda actor: real(actor) if actor else (_ for _ in ()).throw(OSError("disk"))
            with self.assertRaises(OSError):
                sub.invoke_object("agent_1", "obj.a", "inc", {"step": 2}, caused_by={"kind": "wake", "ref_id": "w"})
            self.assertEqual((sub.events_since(0)[-1].action, sub.events_since(0)[-1].payload["ok"]), ("inc", True))
            obj.view = lambda actor: (_ for _ in ()).throw(OSError("disk"))
            view, look = sub.look("agent_1", "obj.a", caused_by={"kind": "wake", "ref_id": "w"}, note={"n": 1})
            self.assertIsNone(view)
            self.assertEqual((look.prev_state_key, look.payload), ("", {"n": 1, "ok": False, "error": "OSError: disk"}))


if __name__ == "__main__":
    unittest.main()
