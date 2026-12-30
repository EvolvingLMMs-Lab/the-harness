"""Layer 1 world kernel tests: clauses 1.2-1.5, 1.7-1.8, 3.1-3.3, 3.5-3.6, 4.1-4.8, and Group A."""

from __future__ import annotations

import ast
import hashlib
from pathlib import Path
import tempfile
import time
import unittest

from harness_agent.world import (
    BootCall,
    ContainmentError,
    EventCategoryError,
    IsolationError,
    ObjectNotFoundError,
    ObjectSpec,
    PathError,
    PermissionDeniedError,
    PermissionPolicy,
    ProgramSpec,
    TOP_LEVEL,
    World,
    WorldError,
)
from harness_agent.world.location import validate_containment_tree
from harness_agent.world.object import ObjectContent, WorldObjectRecord


def _std_programs(*names: str) -> dict[str, ProgramSpec]:
    mapping = {
        "read_self": "std.read_self",
        "read_data": "std.read_data",
        "write_data": "std.write_data",
        "delete_data": "std.delete_data",
        "move_step": "std.move_step",
        "set_permissions": "std.set_permissions",
        "set_link_target": "std.set_link_target",
        "create_child": "std.create_child",
        "remove_child": "std.remove_child",
        "create_top_level": "std.create_top_level",
        "list_adjacent": "std.list_adjacent",
        "list_programs": "std.list_programs",
        "read_object": "std.read_object",
        "define_program": "std.define_program",
        "remove_program": "std.remove_program",
        "register_wait": "std.register_wait",
        "unregister_wait": "std.unregister_wait",
        "call": "std.call",
        "noop": "std.noop",
    }
    return {
        name: ProgramSpec(name=name, mode="handler", handler=mapping[name])
        for name in names
    }


def _dispatcher_program(name: str = "on_event") -> ProgramSpec:
    """Generic event handler program that runs an action described in payload."""
    return ProgramSpec(
        name=name,
        mode="handler",
        handler="test.dispatch",
    )


def _test_dispatch_handler(ctx, args):
    payload = args.get("payload") or {}
    op = payload.get("op")
    if op == "call":
        return ctx.call(payload["path"], payload["program"], payload.get("args"))
    if op == "move_step":
        return ctx.canonical_path(ctx.move_step(payload["target"]))
    if op == "write_data":
        ctx.write_data(payload["key"], payload["value"])
        return ctx.read_data(payload["key"])
    if op == "create_child":
        cid = ctx.create_child(
            payload["name"],
            data=payload.get("data"),
            programs=payload.get("programs"),
            permissions=payload.get("permissions"),
            link_target=payload.get("link_target"),
        )
        return {"object_id": cid, "path": ctx.canonical_path(cid)}
    if op == "remove_child":
        return list(ctx.remove_child(payload["target"]))
    if op == "create_top_level":
        oid = ctx.create_top_level(
            payload["name"],
            data=payload.get("data"),
            programs=payload.get("programs"),
            permissions=payload.get("permissions"),
            link_target=payload.get("link_target"),
        )
        return {"object_id": oid, "path": ctx.canonical_path(oid)}
    if op == "set_permissions":
        policy = PermissionPolicy.from_dict(payload["permissions"])
        ctx.set_permissions(policy)
        return policy.to_dict()
    if op == "read_object":
        return ctx.read_object(payload["path"]).to_dict()
    if op == "list_adjacent":
        return [v.path for v in ctx.list_adjacent()]
    if op == "list_programs":
        return list(ctx.list_programs(payload.get("path")))
    if op == "resolve_path":
        return ctx.canonical_path(ctx.resolve_path(payload["path"]))
    if op == "distance":
        return ctx.distance(payload.get("from_path"), payload["to_path"])
    if op == "register_wait":
        return ctx.register_wait(payload["category"], payload["program"], event_type=payload.get("event_type"))
    if op == "define_program":
        ctx.define_program(ProgramSpec.from_dict(payload["program"]))
        return payload["program"]["name"]
    if op == "fail":
        ctx.write_data("staged_before_fail", True)
        raise RuntimeError(payload.get("message", "intentional failure"))
    if op == "stage_then_call":
        ctx.write_data("staged_marker", payload.get("marker", "pending"))
        if payload.get("catch_denied"):
            try:
                ctx.call(payload["path"], payload["program"], payload.get("args"))
            except PermissionDeniedError as exc:
                ctx.write_data("caught_error", exc.code)
                return {"caught": exc.code}
        return ctx.call(payload["path"], payload["program"], payload.get("args"))
    return {"noop": True}


class TestWorldLayer1(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="world-layer1-")
        self.tmp_root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _new_world(self, world_id: str = "w1", subdir: str = "w1", **kwargs) -> World:
        handlers = {"test.dispatch": _test_dispatch_handler}
        if "handlers" in kwargs and kwargs["handlers"]:
            handlers.update(kwargs.pop("handlers"))
        return World(world_id, self.tmp_root / subdir, handlers=handlers, **kwargs)

    # ------------------------------------------------------------------
    # Clause 1.2 & 4.2: Everything in the world is an object; values are not
    # ------------------------------------------------------------------

    def test_1_2_everything_is_object_and_values_are_not(self) -> None:
        world = self._new_world()
        world.boot(
            [
                ObjectSpec(name="App"),
                ObjectSpec(name="聊天", parent="/App"),
                ObjectSpec(name="对话_1", parent="/App/聊天"),
                ObjectSpec(name="消息_1", parent="/App/聊天/对话_1", data={"text": "hello", "seq": 1}),
                ObjectSpec(name="Agent", data={"note": "top-level"}),
                ObjectSpec(name="notes.txt", data={"body": "plain content"}),
                ObjectSpec(
                    name="my_prog",
                    programs={
                        "run": ProgramSpec(name="run", mode="script", source="result = args.get('n', 0) + 1")
                    },
                ),
            ]
        )

        all_objects = world.list_objects()
        self.assertEqual(
            [obj.path for obj in all_objects],
            [
                "/Agent",
                "/App",
                "/App/聊天",
                "/App/聊天/对话_1",
                "/App/聊天/对话_1/消息_1",
                "/my_prog",
                "/notes.txt",
            ],
        )

        # Every object can be addressed by path, has a readable current_location,
        # and has no classification or privilege fields.
        forbidden_schema_fields = {"kind", "type", "category", "owner", "role", "is_owner"}
        for obj in all_objects:
            resolved_id = world.resolve_path(obj.path)
            self.assertEqual(resolved_id, obj.object_id)
            self.assertEqual(world.current_location_of(obj.object_id), obj.current_location)
            serialized = obj.to_dict()
            self.assertTrue(forbidden_schema_fields.isdisjoint(serialized.keys()))

        # Values inside content (current_location and data values) are NOT objects.
        msg = world.get_object_by_path("/App/聊天/对话_1/消息_1")
        self.assertEqual(msg.data["text"], "hello")
        with self.assertRaises(PathError):
            world.resolve_path("/App/聊天/对话_1/消息_1/text")
        with self.assertRaises(PathError):
            world.resolve_path("/App/聊天/对话_1/消息_1/current_location")
        with self.assertRaises(ObjectNotFoundError):
            world.current_location_of("hello")

    # ------------------------------------------------------------------
    # Clause 1.3: Rules are identical for all objects (symmetry + AST scan)
    # ------------------------------------------------------------------

    def test_1_3_rules_symmetric_across_all_objects(self) -> None:
        def run_scenario(first_name: str, second_name: str, subdir: str) -> dict:
            world = self._new_world(world_id=f"sym_{subdir}", subdir=subdir)
            progs = {
                **_std_programs(
                    "write_data",
                    "read_data",
                    "create_child",
                    "move_step",
                    "set_permissions",
                    "register_wait",
                    "call",
                ),
                "on_event": _dispatcher_program(),
            }
            world.boot(
                [
                    ObjectSpec(name=first_name, programs=progs),
                    ObjectSpec(name=second_name, programs=progs),
                ],
                boot_calls=[
                    BootCall(f"/{first_name}", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "actor"}),
                    BootCall(f"/{second_name}", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "target"}),
                ],
            )
            # 1. Actor creates child and writes own data.
            r1 = world.dispatch_event(
                "app_external",
                {"type": "actor", "op": "create_child", "name": "part_1"},
                raise_on_error=True,
            )
            r2 = world.dispatch_event(
                "app_external",
                {"type": "actor", "op": "write_data", "key": "k", "value": "v"},
                raise_on_error=True,
            )
            # 2. Actor moves one step into second object and back up.
            r3 = world.dispatch_event(
                "app_external",
                {"type": "actor", "op": "move_step", "target": second_name},
                raise_on_error=True,
            )
            r4 = world.dispatch_event(
                "app_external",
                {"type": "actor", "op": "move_step", "target": ".."},
                raise_on_error=True,
            )
            # 3. Actor calls target's write_data by path (default allow).
            r5 = world.dispatch_event(
                "app_external",
                {
                    "type": "actor",
                    "op": "call",
                    "path": f"/{second_name}",
                    "program": "write_data",
                    "args": {"key": "from_peer", "value": 42},
                },
                raise_on_error=True,
            )
            # 4. Target switches its own permissions to deny execute.
            world.dispatch_event(
                "app_external",
                {
                    "type": "target",
                    "op": "set_permissions",
                    "permissions": {"default_read": "allow", "default_execute": "deny", "rules": []},
                },
                raise_on_error=True,
            )
            # 5. Actor's subsequent call is denied.
            r6 = world.dispatch_event(
                "app_external",
                {
                    "type": "actor",
                    "op": "call",
                    "path": f"/{second_name}",
                    "program": "write_data",
                    "args": {"key": "from_peer", "value": 99},
                },
            )
            return {
                "child_created": r1.records[0].status,
                "self_write": r2.records[0].result,
                "moved_in_is_target": r3.records[0].result == f"/{second_name}",
                "moved_back_top": r4.records[0].result == TOP_LEVEL,
                "allowed_call": r5.records[0].result,
                "denied_status": r6.records[0].status,
                "denied_error_code": r6.records[0].error["code"],
                "target_value_unchanged": world.get_object_by_path(f"/{second_name}").data["from_peer"],
            }

        res_ab = run_scenario("Alpha", "Beta", "ab")
        res_ba = run_scenario("Beta", "Alpha", "ba")
        self.assertEqual(res_ab, res_ba)
        self.assertEqual(res_ab["denied_error_code"], "permission_denied")
        self.assertEqual(res_ab["target_value_unchanged"], 42)

        # AST scan: Layer 1 world kernel source must contain zero special-case checks on concrete object names.
        world_pkg_dir = Path(__file__).resolve().parents[1] / "packages" / "agent" / "harness_agent" / "world"
        forbidden_literals = {"App", "Agent", "Terminal", "owner"}
        kernel_files = (
            "errors.py",
            "execution.py",
            "location.py",
            "object.py",
            "permissions.py",
            "world.py",
        )
        py_files = [world_pkg_dir / name for name in kernel_files]
        self.assertTrue(all(p.is_file() for p in py_files))
        for py_file in py_files:
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    self.assertNotIn(
                        node.value,
                        forbidden_literals,
                        f"Forbidden object-name literal {node.value!r} found in {py_file.name}:{node.lineno}",
                    )
                    for token in forbidden_literals:
                        if isinstance(node.value, str) and node.value.lower() == token.lower():
                            self.fail(
                                f"Forbidden case-insensitive literal {node.value!r} in {py_file.name}:{node.lineno}"
                            )

    # ------------------------------------------------------------------
    # Clause 1.4, 1.8, 3.3: Containment vs creation; no creator privilege
    # ------------------------------------------------------------------

    def test_1_4_and_1_8_containment_and_no_ownership_privilege(self) -> None:
        world = self._new_world()
        progs = {
            **_std_programs("create_top_level", "write_data", "set_permissions", "register_wait", "call"),
            "on_event": _dispatcher_program(),
        }
        world.boot(
            [ObjectSpec(name="Creator", programs=progs)],
            boot_calls=[
                BootCall("/Creator", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "creator"}),
            ],
        )

        # Creator creates a new top-level object P (parallel at top level, NOT contained by Creator).
        p_progs = {
            "write_data": {"name": "write_data", "mode": "handler", "handler": "std.write_data"},
            "set_permissions": {"name": "set_permissions", "mode": "handler", "handler": "std.set_permissions"},
            "register_wait": {"name": "register_wait", "mode": "handler", "handler": "std.register_wait"},
            "on_event": {"name": "on_event", "mode": "handler", "handler": "test.dispatch"},
        }
        created = world.dispatch_event(
            "app_external",
            {
                "type": "creator",
                "op": "create_top_level",
                "name": "ProgramP",
                "data": {"v": 1},
                "programs": p_progs,
            },
            raise_on_error=True,
        )
        p_info = created.records[0].result
        self.assertEqual(p_info["path"], "/ProgramP")
        p_view = world.get_object_by_path("/ProgramP")
        self.assertIsNone(p_view.parent_id)
        self.assertIsNone(p_view.current_location)
        # ProgramP is NOT a component of Creator.
        self.assertEqual(world.adjacent_objects(world.resolve_path("/Creator")), ())

        # Register P as waiter via Creator's initial allowed call (default allow),
        # then have P revoke Creator's execute permission.
        creator_id = world.resolve_path("/Creator")
        world.dispatch_event(
            "app_external",
            {
                "type": "creator",
                "op": "call",
                "path": "/ProgramP",
                "program": "register_wait",
                "args": {"category": "app_external", "program": "on_event", "event_type": "p_only"},
            },
            raise_on_error=True,
        )
        world.dispatch_event(
            "app_external",
            {
                "type": "p_only",
                "op": "set_permissions",
                "permissions": {
                    "default_read": "allow",
                    "default_execute": "allow",
                    "rules": [
                        {"operation": "execute", "program": "*", "caller": creator_id, "decision": "deny"}
                    ],
                },
            },
            raise_on_error=True,
        )

        # Creator has zero implicit privilege over ProgramP and is now denied.
        denied = world.dispatch_event(
            "app_external",
            {
                "type": "creator",
                "op": "call",
                "path": "/ProgramP",
                "program": "write_data",
                "args": {"key": "v", "value": 999},
            },
        )
        self.assertEqual(denied.records[0].status, "failed")
        self.assertEqual(denied.records[0].error["code"], "permission_denied")
        self.assertEqual(world.get_object_by_path("/ProgramP").data["v"], 1)

    # ------------------------------------------------------------------
    # Clause 1.5 & 1.7: Independent worlds and rejection of external host paths
    # ------------------------------------------------------------------

    def test_1_5_and_1_7_world_isolation_and_external_paths(self) -> None:
        world_a = self._new_world(world_id="world_a", subdir="world_a")
        world_b = self._new_world(world_id="world_b", subdir="world_b")

        progs = {**_std_programs("write_data", "register_wait"), "on_event": _dispatcher_program()}
        world_a.boot(
            [
                ObjectSpec(name="Alpha", programs=progs),
                ObjectSpec(name="workfile.txt", data={"content": "v1"}, programs=_std_programs("write_data")),
            ],
            boot_calls=[
                BootCall("/Alpha", "register_wait", {"category": "app_external", "program": "on_event"}),
            ],
        )
        world_b.boot(
            [
                ObjectSpec(name="Beta", programs=progs),
                ObjectSpec(name="secret_in_b", data={"secret": "only_in_b"}),
            ],
            boot_calls=[
                BootCall("/Beta", "register_wait", {"category": "app_external", "program": "on_event"}),
            ],
        )

        # World A cannot resolve any object in World B or any external host path.
        external_paths = [
            "/Beta",
            "/secret_in_b",
            "C:\\Windows\\System32",
            "C:/Users/example",
            "\\\\server\\share\\file",
            "file:///etc/passwd",
            "http://example.com/resource",
            "/../outside",
            "../../outside",
            "//unc/path",
        ]
        for bad_path in external_paths:
            with self.assertRaises(PathError, msg=f"Expected PathError for {bad_path!r}"):
                world_a.resolve_path(bad_path)

        # Inside a program running in World A, calling an object in World B fails with PathError.
        res = world_a.dispatch_event(
            "app_external",
            {"op": "call", "path": "/secret_in_b", "program": "read_data"},
        )
        self.assertEqual(res.records[0].status, "failed")
        self.assertEqual(res.records[0].error["code"], "path_error")

        # Top-level workfile inside World A is modified only by its own program, leaving World B untouched.
        digest_b_before = world_b.state_digest()
        world_a.dispatch_event(
            "app_external",
            {
                "op": "call",
                "path": "/workfile.txt",
                "program": "write_data",
                "args": {"key": "content", "value": "v2"},
            },
            raise_on_error=True,
        )
        self.assertEqual(world_a.get_object_by_path("/workfile.txt").data["content"], "v2")
        self.assertEqual(world_b.state_digest(), digest_b_before)

    # ------------------------------------------------------------------
    # Clause 3.1: Programs can be listed and executed; undefined programs fail
    # ------------------------------------------------------------------

    def test_3_1_list_and_execute_programs(self) -> None:
        world = self._new_world()
        add_entry_script = (
            "def main(ctx, args):\n"
            "    idx = ctx.read_data('count', 0) + 1\n"
            "    ctx.write_data('count', idx)\n"
            "    cid = ctx.create_child(f'item_{idx}', data={'text': args['text']})\n"
            "    return {'index': idx, 'child_id': cid}\n"
        )
        world.boot(
            [
                ObjectSpec(
                    name="Driver",
                    programs={**_std_programs("register_wait"), "on_event": _dispatcher_program()},
                ),
                ObjectSpec(
                    name="Container",
                    programs={
                        "add_entry": ProgramSpec(name="add_entry", mode="script", source=add_entry_script),
                        "read_data": ProgramSpec(name="read_data", mode="handler", handler="std.read_data"),
                    },
                ),
                ObjectSpec(
                    name="ReadOnlyBox",
                    programs={
                        "read_data": ProgramSpec(name="read_data", mode="handler", handler="std.read_data"),
                    },
                ),
            ],
            boot_calls=[
                BootCall("/Driver", "register_wait", {"category": "app_external", "program": "on_event"}),
            ],
        )

        # List programs on Container (includes both script and handler).
        container_id = world.resolve_path("/Container")
        self.assertEqual(world.list_programs(container_id), ("add_entry", "read_data"))

        # Execute add_entry 3 times -> 3 separate action records and 3 child objects.
        for i in range(1, 4):
            res = world.dispatch_event(
                "app_external",
                {
                    "op": "call",
                    "path": "/Container",
                    "program": "add_entry",
                    "args": {"text": f"entry-{i}"},
                },
                raise_on_error=True,
            )
            self.assertEqual(res.records[0].result["index"], i)

        children = world.adjacent_objects(container_id)
        self.assertEqual([c.name for c in children], ["item_1", "item_2", "item_3"])
        add_records = [
            rec for rec in world.execution_records()
            if rec.target_id == container_id and rec.program_name == "add_entry"
        ]
        self.assertEqual(len(add_records), 3)
        self.assertEqual(len({r.action_id for r in add_records}), 3)

        # Calling a program an object does not have fails and records the failure.
        fail_res = world.dispatch_event(
            "app_external",
            {
                "op": "call",
                "path": "/ReadOnlyBox",
                "program": "add_entry",
                "args": {"text": "nope"},
            },
        )
        self.assertEqual(fail_res.records[0].status, "failed")
        self.assertEqual(fail_res.records[0].error["code"], "program_not_found")
        ro_id = world.resolve_path("/ReadOnlyBox")
        self.assertEqual(world.adjacent_objects(ro_id), ())
        ro_failures = [
            rec for rec in world.execution_records()
            if rec.target_id == ro_id and rec.status == "failed"
        ]
        self.assertEqual(len(ro_failures), 1)
        self.assertEqual(ro_failures[0].error["code"], "program_not_found")

    # ------------------------------------------------------------------
    # Clause 3.3: Process-style write isolation
    # ------------------------------------------------------------------

    def test_3_3_process_style_write_isolation(self) -> None:
        world = self._new_world()

        def try_mutate_snapshot(ctx, args):
            peer_view = ctx.read_object("/Target")
            # Attempting to assign on frozen ObjectView or its MappingProxyType fails.
            view_blocked = False
            try:
                peer_view.name = "Hacked"  # type: ignore[misc]
            except Exception:
                view_blocked = True
            data_blocked = False
            try:
                peer_view.data["secret"] = "hacked"  # type: ignore[index]
            except TypeError:
                data_blocked = True
            # Even mutating a nested list copy inside the snapshot cannot touch World storage.
            peer_view.data["items"].append("injected")
            return {"view_blocked": view_blocked, "data_blocked": data_blocked}

        world.register_handler("test.try_mutate_snapshot", try_mutate_snapshot)

        world.boot(
            [
                ObjectSpec(
                    name="Actor",
                    programs={
                        **_std_programs("register_wait", "define_program"),
                        "on_event": _dispatcher_program(),
                        "try_mutate_snapshot": ProgramSpec(
                            name="try_mutate_snapshot",
                            mode="handler",
                            handler="test.try_mutate_snapshot",
                        ),
                    },
                ),
                ObjectSpec(
                    name="Target",
                    data={"secret": "original", "items": ["a"]},
                    programs=_std_programs("write_data"),
                ),
            ],
            boot_calls=[
                BootCall("/Actor", "register_wait", {"category": "app_external", "program": "on_event"}),
            ],
        )

        # 1. Snapshot mutation attempts cannot alter Target.
        target_before = world.get_object_by_path("/Target").to_dict()
        digest_before = world.state_digest()
        res = world.dispatch_event(
            "app_external",
            {"op": "call", "path": "/Actor", "program": "try_mutate_snapshot"},
            raise_on_error=True,
        )
        self.assertTrue(res.records[0].result["view_blocked"])
        self.assertTrue(res.records[0].result["data_blocked"])
        self.assertEqual(world.get_object_by_path("/Target").to_dict(), target_before)
        self.assertEqual(world.state_digest(), digest_before)

        # 2. Malicious scripts trying to access private attributes, dunders, or imports are rejected.
        malicious_scripts = [
            "import os\nresult = os.listdir('.')",
            "result = ctx._world",
            "result = ctx.__class__.__mro__",
            "result = open('world.json').read()",
            "result = eval('1 + 1')",
            "result = getattr(ctx, '_ops')",
        ]
        for idx, bad_src in enumerate(malicious_scripts):
            bad_res = world.dispatch_event(
                "app_external",
                {
                    "op": "define_program",
                    "program": {"name": f"evil_{idx}", "mode": "script", "source": bad_src},
                },
            )
            self.assertEqual(bad_res.records[0].status, "failed")
            self.assertIn("forbidden", bad_res.records[0].error["code"])

        # 3. Calling Target's own write_data program via path updates Target cleanly.
        world.dispatch_event(
            "app_external",
            {
                "op": "call",
                "path": "/Target",
                "program": "write_data",
                "args": {"key": "secret", "value": "updated_via_call"},
            },
            raise_on_error=True,
        )
        self.assertEqual(world.get_object_by_path("/Target").data["secret"], "updated_via_call")

    # ------------------------------------------------------------------
    # Clause 3.6 & 03 #1/#3/#8: Path call without moving + object permissions
    # ------------------------------------------------------------------

    def test_3_6_path_call_and_object_permissions(self) -> None:
        approvals_seen: list[tuple[str | None, str, str]] = []
        allow_approval = {"flag": False}

        def decider(caller_id, target_view, program_name, call_args):
            approvals_seen.append((caller_id, target_view.path, program_name))
            return allow_approval["flag"]

        world = self._new_world(approval_decider=decider)
        world.boot(
            [
                ObjectSpec(name="App"),
                ObjectSpec(name="聊天", parent="/App"),
                ObjectSpec(name="对话_1", parent="/App/聊天"),
                ObjectSpec(
                    name="Terminal",
                    parent="/App",
                    data={"last_cmd": None},
                    programs={
                        **_std_programs("write_data", "set_permissions", "register_wait"),
                        "exec_cmd": ProgramSpec(
                            name="exec_cmd",
                            mode="script",
                            source="ctx.write_data('last_cmd', args['cmd'])\nresult = {'ran': args['cmd']}",
                        ),
                        "on_event": _dispatcher_program(),
                    },
                ),
                ObjectSpec(
                    name="Caller",
                    programs={
                        **_std_programs("move_step", "write_data", "set_permissions", "register_wait"),
                        "on_event": _dispatcher_program(),
                    },
                ),
            ],
            boot_calls=[
                BootCall("/Caller", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "caller"}),
                BootCall("/App/Terminal", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "term"}),
            ],
        )

        # Move Caller to /App/聊天/对话_1 (3 steps: App -> 聊天 -> 对话_1).
        for step in ("App", "聊天", "对话_1"):
            world.dispatch_event(
                "app_external",
                {"type": "caller", "op": "move_step", "target": step},
                raise_on_error=True,
            )
        caller_id = world.resolve_path("/Caller")
        self.assertEqual(world.canonical_path(world.current_location_of(caller_id)), "/App/聊天/对话_1")

        # Without moving, Caller invokes /App/Terminal:exec_cmd by path (new object default allows read & execute).
        term_view = world.get_object_by_path("/App/Terminal")
        self.assertEqual(term_view.permissions.default_read, "allow")
        self.assertEqual(term_view.permissions.default_execute, "allow")
        ok_res = world.dispatch_event(
            "app_external",
            {
                "type": "caller",
                "op": "call",
                "path": "/App/Terminal",
                "program": "exec_cmd",
                "args": {"cmd": "echo hi"},
            },
            raise_on_error=True,
        )
        self.assertEqual(ok_res.records[0].result, {"ran": "echo hi"})
        self.assertEqual(world.get_object_by_path("/App/Terminal").data["last_cmd"], "echo hi")
        # Caller did not move.
        self.assertEqual(world.canonical_path(world.current_location_of(caller_id)), "/App/聊天/对话_1")

        # Terminal changes its own permissions to deny execute.
        world.dispatch_event(
            "app_external",
            {
                "type": "term",
                "op": "set_permissions",
                "permissions": {
                    "default_read": "allow",
                    "default_execute": "deny",
                    "rules": [],
                },
            },
            raise_on_error=True,
        )
        state_before_deny = world.state_bytes()
        deny_res = world.dispatch_event(
            "app_external",
            {
                "type": "caller",
                "op": "stage_then_call",
                "path": "/App/Terminal",
                "program": "exec_cmd",
                "args": {"cmd": "rm -rf"},
            },
        )
        self.assertEqual(deny_res.records[0].status, "failed")
        self.assertEqual(deny_res.records[0].error["code"], "permission_denied")
        # World state is byte-for-byte unchanged (both Terminal untouched and Caller staged write rolled back).
        self.assertEqual(world.state_bytes(), state_before_deny)
        self.assertEqual(world.get_object_by_path("/App/Terminal").data["last_cmd"], "echo hi")
        self.assertNotIn("staged_marker", world.get_object_by_path("/Caller").data)

        # Denied call is recorded in executions.jsonl for self-inspection.
        denied_records = [r for r in world.execution_records() if r.status == "denied"]
        self.assertEqual(len(denied_records), 1)
        self.assertEqual(denied_records[0].error["code"], "permission_denied")

        # Terminal changes its permissions to require_approval.
        world.dispatch_event(
            "app_external",
            {
                "type": "term",
                "op": "set_permissions",
                "permissions": {
                    "default_read": "allow",
                    "default_execute": "require_approval",
                    "rules": [],
                },
            },
            raise_on_error=True,
        )
        ap_denied = world.dispatch_event(
            "app_external",
            {
                "type": "caller",
                "op": "call",
                "path": "/App/Terminal",
                "program": "exec_cmd",
                "args": {"cmd": "pwd"},
            },
        )
        self.assertEqual(ap_denied.records[0].status, "failed")
        self.assertEqual(ap_denied.records[0].error["code"], "approval_required")
        self.assertEqual(len(approvals_seen), 1)

        # When approval is granted, the same call succeeds.
        allow_approval["flag"] = True
        ap_ok = world.dispatch_event(
            "app_external",
            {
                "type": "caller",
                "op": "call",
                "path": "/App/Terminal",
                "program": "exec_cmd",
                "args": {"cmd": "pwd"},
            },
            raise_on_error=True,
        )
        self.assertEqual(ap_ok.records[0].result, {"ran": "pwd"})

        # Self calls and self permission updates always succeed even under default deny.
        world.dispatch_event(
            "app_external",
            {
                "type": "caller",
                "op": "set_permissions",
                "permissions": {"default_read": "deny", "default_execute": "deny", "rules": []},
            },
            raise_on_error=True,
        )
        self_ok = world.dispatch_event(
            "app_external",
            {
                "type": "caller",
                "op": "call",
                "path": "/Caller",
                "program": "write_data",
                "args": {"key": "self_ok", "value": True},
            },
            raise_on_error=True,
        )
        self.assertEqual(self_ok.records[0].status, "ok")
        self.assertTrue(world.get_object_by_path("/Caller").data["self_ok"])

    # ------------------------------------------------------------------
    # Clause 4.1: Containment tree, uniqueness, no cycles, safe removal
    # ------------------------------------------------------------------

    def test_4_1_containment_tree_no_cycle(self) -> None:
        # 1. Duplicate sibling names at boot are rejected.
        w_dup = self._new_world(world_id="dup", subdir="dup")
        with self.assertRaises(ContainmentError):
            w_dup.boot([ObjectSpec(name="Same"), ObjectSpec(name="Same")])
        self.assertFalse(w_dup.booted)

        # 2. Direct tree invariant check rejects cycles and orphans.
        rec_a = WorldObjectRecord("obj_a", "A", "obj_b", ObjectContent(current_location=None))
        rec_b = WorldObjectRecord("obj_b", "B", "obj_a", ObjectContent(current_location=None))
        with self.assertRaises(ContainmentError):
            validate_containment_tree({"obj_a": rec_a, "obj_b": rec_b})

        rec_orphan = WorldObjectRecord("obj_o", "O", "missing_parent", ObjectContent(current_location=None))
        with self.assertRaises(ContainmentError):
            validate_containment_tree({"obj_o": rec_orphan})

        # 3. Runtime removal: refused if an external object's current_location is inside the subtree;
        #    once that object moves out, recursive removal succeeds.
        world = self._new_world(world_id="tree", subdir="tree")
        world.boot(
            [
                ObjectSpec(
                    name="Box",
                    programs={**_std_programs("create_child", "remove_child", "register_wait"), "on_event": _dispatcher_program()},
                ),
                ObjectSpec(name="Inner", parent="/Box"),
                ObjectSpec(name="Leaf", parent="/Box/Inner"),
                ObjectSpec(
                    name="Visitor",
                    programs={**_std_programs("move_step", "register_wait"), "on_event": _dispatcher_program()},
                ),
            ],
            boot_calls=[
                BootCall("/Box", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "box"}),
                BootCall("/Visitor", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "visitor"}),
            ],
        )

        # Duplicate child creation rejected.
        dup_res = world.dispatch_event("app_external", {"type": "box", "op": "create_child", "name": "Inner"})
        self.assertEqual(dup_res.records[0].status, "failed")
        self.assertEqual(dup_res.records[0].error["code"], "containment_error")

        # Move Visitor into /Box/Inner/Leaf.
        for step in ("Box", "Inner", "Leaf"):
            world.dispatch_event("app_external", {"type": "visitor", "op": "move_step", "target": step}, raise_on_error=True)

        # Removing Inner while Visitor is at Leaf must fail (protects 4.2 & 3.3).
        rm_fail = world.dispatch_event("app_external", {"type": "box", "op": "remove_child", "target": "Inner"})
        self.assertEqual(rm_fail.records[0].status, "failed")
        self.assertEqual(rm_fail.records[0].error["code"], "containment_error")
        self.assertIsNotNone(world.resolve_path("/Box/Inner/Leaf"))

        # Move Visitor back out to /Box, then remove Inner -> Inner & Leaf both removed.
        for step in ("..", ".."):
            world.dispatch_event("app_external", {"type": "visitor", "op": "move_step", "target": step}, raise_on_error=True)
        rm_ok = world.dispatch_event("app_external", {"type": "box", "op": "remove_child", "target": "Inner"}, raise_on_error=True)
        self.assertEqual(len(rm_ok.records[0].result), 2)
        with self.assertRaises(PathError):
            world.resolve_path("/Box/Inner")
        with self.assertRaises(PathError):
            world.resolve_path("/Box/Inner/Leaf")

    # ------------------------------------------------------------------
    # Clause 4.2 & 4.3: Initial current_location and self-only mutation
    # ------------------------------------------------------------------

    def test_4_2_and_4_3_current_location_init_and_isolation(self) -> None:
        world = self._new_world()
        world.boot(
            [
                ObjectSpec(
                    name="Container",
                    programs={**_std_programs("create_child", "create_top_level", "register_wait"), "on_event": _dispatcher_program()},
                ),
                ObjectSpec(name="Mover", programs={**_std_programs("move_step", "register_wait"), "on_event": _dispatcher_program()}),
            ],
            boot_calls=[
                BootCall("/Container", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "c"}),
                BootCall("/Mover", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "m"}),
            ],
        )

        # Top-level objects start at TOP_LEVEL (None).
        container_id = world.resolve_path("/Container")
        mover_id = world.resolve_path("/Mover")
        self.assertIsNone(world.current_location_of(container_id))
        self.assertIsNone(world.current_location_of(mover_id))

        # Newly created child starts at Container; newly created top-level object starts at top level.
        c_res = world.dispatch_event("app_external", {"type": "c", "op": "create_child", "name": "Part"}, raise_on_error=True)
        t_res = world.dispatch_event("app_external", {"type": "c", "op": "create_top_level", "name": "Peer"}, raise_on_error=True)
        self.assertEqual(world.current_location_of(c_res.records[0].result["object_id"]), container_id)
        self.assertIsNone(world.current_location_of(t_res.records[0].result["object_id"]))

        # Mover moves into Container, yet Mover remains a top-level object (NOT a component of Container).
        world.dispatch_event("app_external", {"type": "m", "op": "move_step", "target": "Container"}, raise_on_error=True)
        mover_view = world.get_object(mover_id)
        self.assertIsNone(mover_view.parent_id)
        self.assertEqual(mover_view.current_location, container_id)
        self.assertNotIn(mover_id, [v.object_id for v in world.adjacent_objects(container_id)])

    # ------------------------------------------------------------------
    # Clause 4.4: Adjacent objects
    # ------------------------------------------------------------------

    def test_4_4_adjacent_objects(self) -> None:
        world = self._new_world()
        world.boot(
            [
                ObjectSpec(name="App"),
                ObjectSpec(name="聊天", parent="/App"),
                ObjectSpec(name="对话_1", parent="/App/聊天"),
                ObjectSpec(name="浏览器", parent="/App"),
                ObjectSpec(name="Agent", programs={**_std_programs("move_step", "register_wait"), "on_event": _dispatcher_program()}),
                ObjectSpec(name="file_1"),
            ],
            boot_calls=[
                BootCall("/Agent", "register_wait", {"category": "app_external", "program": "on_event"}),
            ],
        )

        # At top level, adjacent objects are all top-level objects.
        r_top = world.dispatch_event("app_external", {"op": "list_adjacent"}, raise_on_error=True)
        self.assertEqual(r_top.records[0].result, ["/Agent", "/App", "/file_1"])

        # After moving into /App, adjacent objects are direct children of /App only (not /App/聊天/对话_1).
        world.dispatch_event("app_external", {"op": "move_step", "target": "App"}, raise_on_error=True)
        r_app = world.dispatch_event("app_external", {"op": "list_adjacent"}, raise_on_error=True)
        self.assertEqual(r_app.records[0].result, ["/App/浏览器", "/App/聊天"])

    # ------------------------------------------------------------------
    # Clause 4.5: Link object semantics & dangling link safety
    # ------------------------------------------------------------------

    def test_4_5_link_object(self) -> None:
        world = self._new_world()
        world.boot(
            [
                ObjectSpec(
                    name="App",
                    programs={**_std_programs("remove_child", "register_wait"), "on_event": _dispatcher_program()},
                ),
                ObjectSpec(name="浏览器", parent="/App"),
                ObjectSpec(name="任务", parent="/App"),
                ObjectSpec(name="任务_1", parent="/App/任务"),
                ObjectSpec(
                    name="到浏览器",
                    parent="/App/任务/任务_1",
                    link_target_path="/App/浏览器",
                    data={"label": "shortcut"},
                    programs=_std_programs("read_data", "write_data"),
                ),
                ObjectSpec(
                    name="Walker",
                    programs={**_std_programs("move_step", "register_wait"), "on_event": _dispatcher_program()},
                ),
            ],
            boot_calls=[
                BootCall("/App", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "app"}),
                BootCall("/Walker", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "walker"}),
            ],
        )

        # Link is a normal object: addressable by path, initial current_location is container, has programs & permissions.
        link_view = world.get_object_by_path("/App/任务/任务_1/到浏览器")
        task1_id = world.resolve_path("/App/任务/任务_1")
        browser_id = world.resolve_path("/App/浏览器")
        self.assertEqual(link_view.parent_id, task1_id)
        self.assertEqual(link_view.current_location, task1_id)
        self.assertEqual(link_view.link_target, browser_id)
        self.assertEqual(world.list_programs(link_view.object_id), ("read_data", "write_data"))
        self.assertEqual(link_view.permissions.default_execute, "allow")

        # Removing /App/浏览器 does NOT modify the link object's content (rule 3.3).
        world.dispatch_event("app_external", {"type": "app", "op": "remove_child", "target": "浏览器"}, raise_on_error=True)
        link_after = world.get_object_by_path("/App/任务/任务_1/到浏览器")
        self.assertEqual(link_after.link_target, browser_id)

        # Moving Walker to /App/任务/任务_1 and stepping through the dangling link fails with InvalidMoveError + log.
        for step in ("App", "任务", "任务_1"):
            world.dispatch_event("app_external", {"type": "walker", "op": "move_step", "target": step}, raise_on_error=True)
        dangling = world.dispatch_event("app_external", {"type": "walker", "op": "move_step", "target": "到浏览器"})
        self.assertEqual(dangling.records[0].status, "failed")
        self.assertEqual(dangling.records[0].error["code"], "invalid_move")
        self.assertEqual(world.current_location_of(world.resolve_path("/Walker")), task1_id)

    # ------------------------------------------------------------------
    # Clause 4.6 & 4.7: Single-step moves and minimum-step distance
    # ------------------------------------------------------------------

    def test_4_6_and_4_7_move_step_and_distance(self) -> None:
        world = self._new_world()
        world.boot(
            [
                ObjectSpec(name="App"),
                ObjectSpec(name="聊天", parent="/App"),
                ObjectSpec(name="对话_1", parent="/App/聊天"),
                ObjectSpec(name="Terminal", parent="/App"),
                ObjectSpec(name="浏览器", parent="/App"),
                ObjectSpec(name="任务", parent="/App"),
                ObjectSpec(name="任务_1", parent="/App/任务"),
                ObjectSpec(name="到浏览器", parent="/App/任务/任务_1", link_target_path="/App/浏览器"),
                ObjectSpec(
                    name="Agent",
                    programs={**_std_programs("move_step", "register_wait"), "on_event": _dispatcher_program()},
                ),
            ],
            boot_calls=[
                BootCall("/Agent", "register_wait", {"category": "app_external", "program": "on_event"}),
            ],
        )

        # Cannot move up from top level.
        up_from_top = world.dispatch_event("app_external", {"op": "move_step", "target": ".."})
        self.assertEqual(up_from_top.records[0].status, "failed")
        self.assertEqual(up_from_top.records[0].error["code"], "invalid_move")

        # Move Agent into /App/聊天/对话_1.
        for step in ("App", "聊天", "对话_1"):
            world.dispatch_event("app_external", {"op": "move_step", "target": step}, raise_on_error=True)

        # Direct jump to /App/Terminal or Terminal is rejected.
        for illegal in ("/App/Terminal", "Terminal", "../../Terminal", "/"):
            res = world.dispatch_event("app_external", {"op": "move_step", "target": illegal})
            self.assertEqual(res.records[0].status, "failed")
            self.assertEqual(res.records[0].error["code"], "invalid_move")

        # Exact 3-step distance from /App/聊天/对话_1 to /App/Terminal.
        self.assertEqual(world.distance_by_path("/App/聊天/对话_1", "/App/Terminal"), 3)
        self.assertEqual(world.distance_by_path("/App/聊天/对话_1", "/App/聊天/对话_1"), 0)

        # Perform the 3 legal steps: 对话_1 -> 聊天 -> App -> Terminal.
        visited: list[str] = []
        for step in ("..", "..", "Terminal"):
            r = world.dispatch_event("app_external", {"op": "move_step", "target": step}, raise_on_error=True)
            visited.append(r.records[0].result)
        self.assertEqual(visited, ["/App/聊天", "/App", "/App/Terminal"])

        # Move to /App/任务/任务_1, then take 1 step via link directly to /App/浏览器.
        for step in ("..", "任务", "任务_1"):
            world.dispatch_event("app_external", {"op": "move_step", "target": step}, raise_on_error=True)
        self.assertEqual(world.distance_by_path("/App/任务/任务_1", "/App/浏览器"), 1)
        via_link = world.dispatch_event("app_external", {"op": "move_step", "target": "到浏览器"}, raise_on_error=True)
        self.assertEqual(via_link.records[0].result, "/App/浏览器")

    # ------------------------------------------------------------------
    # Clause 4.8: Absolute and relative paths
    # ------------------------------------------------------------------

    def test_4_8_absolute_and_relative_paths(self) -> None:
        world = self._new_world()
        world.boot(
            [
                ObjectSpec(name="App"),
                ObjectSpec(name="聊天", parent="/App"),
                ObjectSpec(name="对话_1", parent="/App/聊天"),
                ObjectSpec(name="Terminal", parent="/App"),
                ObjectSpec(
                    name="Walker",
                    programs={**_std_programs("move_step", "register_wait"), "on_event": _dispatcher_program()},
                ),
            ],
            boot_calls=[
                BootCall("/Walker", "register_wait", {"category": "app_external", "program": "on_event"}),
            ],
        )

        for step in ("App", "聊天", "对话_1"):
            world.dispatch_event("app_external", {"op": "move_step", "target": step}, raise_on_error=True)

        conv_id = world.resolve_path("/App/聊天/对话_1")
        term_id = world.resolve_path("/App/Terminal")
        self.assertEqual(world.resolve_path("../../Terminal", from_location=conv_id), term_id)
        self.assertEqual(world.resolve_path(".", from_location=conv_id), conv_id)
        self.assertEqual(world.resolve_path("..", from_location=conv_id), world.resolve_path("/App/聊天"))
        self.assertIsNone(world.resolve_path("../../..", from_location=conv_id))
        with self.assertRaises(PathError):
            world.resolve_path("../../../..", from_location=conv_id)

        # Also verify relative resolution inside a running program context.
        abs_res = world.dispatch_event("app_external", {"op": "resolve_path", "path": "/App/Terminal"}, raise_on_error=True)
        rel_res = world.dispatch_event("app_external", {"op": "resolve_path", "path": "../../Terminal"}, raise_on_error=True)
        dot_res = world.dispatch_event("app_external", {"op": "resolve_path", "path": "."}, raise_on_error=True)
        self.assertEqual(abs_res.records[0].result, "/App/Terminal")
        self.assertEqual(rel_res.records[0].result, "/App/Terminal")
        self.assertEqual(dot_res.records[0].result, "/App/聊天/对话_1")

    # ------------------------------------------------------------------
    # Group A (组合检验甲): 3.1, 3.2, 3.3, 3.5, 3.6 end-to-end invariants
    # ------------------------------------------------------------------

    def test_group_a_execution_invariants(self) -> None:
        world = self._new_world(world_id="group_a", subdir="group_a")
        world.boot(
            [
                ObjectSpec(
                    name="Entry",
                    programs={
                        **_std_programs("write_data", "move_step", "register_wait"),
                        "on_app": _dispatcher_program("on_app"),
                        "on_clock": _dispatcher_program("on_clock"),
                        "on_signal": _dispatcher_program("on_signal"),
                    },
                ),
                ObjectSpec(
                    name="Worker",
                    data={"count": 0},
                    programs={
                        **_std_programs("write_data", "set_permissions"),
                        "inc": ProgramSpec(
                            name="inc",
                            mode="script",
                            source="n = ctx.read_data('count', 0) + 1\nctx.write_data('count', n)\nresult = n",
                        ),
                        "crash": ProgramSpec(
                            name="crash",
                            mode="script",
                            source="ctx.write_data('dirty', True)\nraise RuntimeError('boom')",
                        ),
                    },
                ),
                ObjectSpec(
                    name="Guarded",
                    permissions=PermissionPolicy(default_read="allow", default_execute="deny"),
                    programs=_std_programs("write_data"),
                ),
                ObjectSpec(name="Room"),
            ],
            boot_calls=[
                BootCall("/Entry", "register_wait", {"category": "app_external", "program": "on_app"}),
                BootCall("/Entry", "register_wait", {"category": "clock", "program": "on_clock"}),
                BootCall("/Entry", "register_wait", {"category": "signal", "program": "on_signal"}),
            ],
        )

        # 1. Illegal 4th event category is rejected.
        with self.assertRaises(EventCategoryError):
            world.dispatch_event("manual_hack", {"op": "write_data"})  # type: ignore[arg-type]

        # Signal event requires explicit target_location.
        with self.assertRaises(EventCategoryError):
            world.dispatch_event("signal", {"op": "write_data"})

        # 2. Trigger all 3 legal categories, including chained calls (ok, denied, runtime error).
        # (a) app_external -> Entry calls Worker:inc (succeeds)
        r_app = world.dispatch_event(
            "app_external",
            {"op": "call", "path": "/Worker", "program": "inc"},
            raise_on_error=True,
        )
        self.assertEqual(r_app.records[0].result, 1)

        # (b) clock -> Entry stages own write then calls Guarded (denied, Entry catches and keeps own write)
        r_clock_catch = world.dispatch_event(
            "clock",
            {
                "op": "stage_then_call",
                "path": "/Guarded",
                "program": "write_data",
                "args": {"key": "x", "value": 1},
                "catch_denied": True,
                "marker": "kept_after_catch",
            },
            raise_on_error=True,
        )
        self.assertEqual(r_clock_catch.records[0].result, {"caught": "permission_denied"})

        # (c) clock -> Entry calls Worker:crash (program runtime error -> rollback Worker & Entry)
        r_clock_err = world.dispatch_event(
            "clock",
            {"op": "stage_then_call", "path": "/Worker", "program": "crash", "marker": "must_rollback"},
        )
        self.assertEqual(r_clock_err.records[0].status, "failed")
        self.assertNotIn("dirty", world.get_object_by_path("/Worker").data)
        self.assertEqual(world.get_object_by_path("/Entry").data["staged_marker"], "kept_after_catch")

        # (d) signal at /Room should NOT trigger Entry (Entry is at TOP_LEVEL None).
        room_id = world.resolve_path("/Room")
        r_sig_miss = world.dispatch_event(
            "signal",
            {"op": "write_data", "key": "heard_room", "value": True},
            target_location=room_id,
        )
        self.assertEqual(r_sig_miss.records, ())

        # (e) signal at TOP_LEVEL (None) triggers Entry, which calls Worker:inc.
        r_sig_hit = world.dispatch_event(
            "signal",
            {"op": "call", "path": "/Worker", "program": "inc"},
            target_location=None,
            raise_on_error=True,
        )
        self.assertEqual(r_sig_hit.records[0].result, 2)

        # 3. Full causal audit over executions.jsonl and events.jsonl.
        records = world.execution_records()
        events = world.event_records()
        event_by_id = {evt["event_id"]: evt for evt in events}
        record_by_action = {rec.action_id: rec for rec in records}

        self.assertGreater(len(records), 0)
        version_transitions: list[tuple[int, int, str]] = []

        for rec in records:
            if rec.status in ("failed", "denied"):
                self.assertIsNotNone(rec.error)
                self.assertEqual(rec.mutated_object_ids, ())
                self.assertEqual(rec.state_version_before, rec.state_version_after)
            else:
                self.assertIsNone(rec.error)
                if rec.mutated_object_ids:
                    self.assertEqual(rec.state_version_after, rec.state_version_before + 1)
                    version_transitions.append((rec.state_version_before, rec.state_version_after, rec.action_id))
                else:
                    self.assertEqual(rec.state_version_before, rec.state_version_after)

            # Trace cause_id chain completely back to boot or one of the 3 legal event categories.
            cursor = rec
            seen_ids: set[str] = set()
            while True:
                self.assertNotIn(cursor.action_id, seen_ids)
                seen_ids.add(cursor.action_id)
                if cursor.reason == "boot":
                    self.assertEqual(cursor.cause_id, "boot")
                    break
                if cursor.reason == "event":
                    self.assertIn(cursor.event_category, ("app_external", "clock", "signal"))
                    self.assertIn(cursor.cause_id, event_by_id)
                    self.assertEqual(event_by_id[cursor.cause_id]["category"], cursor.event_category)
                    break
                if cursor.reason == "call":
                    self.assertIn(cursor.cause_id, record_by_action)
                    cursor = record_by_action[cursor.cause_id]
                    continue
                self.fail(f"Unexpected execution reason: {cursor.reason!r}")

        # Every single state_version increment from 0..state_version matches a unique mutating ok action.
        version_transitions.sort(key=lambda item: item[0])
        expected_chain = [(v, v + 1) for v in range(world.state_version)]
        self.assertEqual([(b, a) for b, a, _ in version_transitions], expected_chain)

        # 4. Byte-for-byte stillness when no events or calls arrive.
        state_file = world.root_dir / ".world" / "world.json"
        exec_file = world.root_dir / ".world" / "executions.jsonl"
        mem_hash_1 = world.state_digest()
        disk_hash_1 = hashlib.sha256(state_file.read_bytes()).hexdigest()
        exec_bytes_1 = exec_file.read_bytes()
        self.assertEqual(mem_hash_1, disk_hash_1)

        time.sleep(0.05)
        self.assertEqual(world.state_digest(), mem_hash_1)
        self.assertEqual(hashlib.sha256(state_file.read_bytes()).hexdigest(), disk_hash_1)
        self.assertEqual(exec_file.read_bytes(), exec_bytes_1)

        # 5. Restart recovery: reload from same root_dir and verify exact consistency & boot guard.
        reloaded = self._new_world(world_id="group_a", subdir="group_a")
        self.assertTrue(reloaded.booted)
        self.assertEqual(reloaded.state_version, world.state_version)
        self.assertEqual(reloaded.state_bytes(), world.state_bytes())
        self.assertEqual(reloaded.list_waiters(), world.list_waiters())
        self.assertEqual(len(reloaded.execution_records()), len(records))
        self.assertEqual(reloaded.get_object_by_path("/Worker").data["count"], 2)

        with self.assertRaises(WorldError) as boot_err:
            reloaded.boot([ObjectSpec(name="Again")])
        self.assertEqual(boot_err.exception.code, "already_booted")

        # Subsequent event after restart continues monotonic action_id & state_version cleanly.
        after_reload = reloaded.dispatch_event(
            "app_external",
            {"op": "call", "path": "/Worker", "program": "inc"},
            raise_on_error=True,
        )
        self.assertEqual(after_reload.records[0].result, 3)
        self.assertEqual(reloaded.get_object_by_path("/Worker").data["count"], 3)

    # ------------------------------------------------------------------
    # Additional kernel invariants: observer hooks, script step limit, self-reentry
    # ------------------------------------------------------------------

    def test_read_only_observer_hooks_and_mutation_guard(self) -> None:
        world = self._new_world(world_id="hooks", subdir="hooks")
        created_paths: list[str] = []
        moved_events: list[tuple[str, str | None, str | None]] = []
        mutated_events: list[tuple[str, str]] = []
        observer_blocked = {"raised": False}

        world.on_object_created(lambda view: created_paths.append(view.path))
        world.on_object_moved(lambda view, old_loc, new_loc: moved_events.append((view.path, old_loc, new_loc)))

        def check_mutated(view, rec):
            mutated_events.append((view.path, rec.action_id))
            try:
                world.dispatch_event("clock", {})
            except IsolationError:
                observer_blocked["raised"] = True

        world.on_object_mutated(check_mutated)

        world.boot(
            [
                ObjectSpec(name="Zone"),
                ObjectSpec(name="Actor", programs={**_std_programs("move_step", "register_wait"), "on_event": _dispatcher_program()}),
            ],
            boot_calls=[
                BootCall("/Actor", "register_wait", {"category": "app_external", "program": "on_event"}),
            ],
        )
        self.assertEqual(sorted(created_paths), ["/Actor", "/Zone"])
        world.dispatch_event("app_external", {"op": "move_step", "target": "Zone"}, raise_on_error=True)

        self.assertEqual(len(moved_events), 1)
        self.assertEqual(moved_events[0][0], "/Actor")
        self.assertIsNone(moved_events[0][1])
        self.assertEqual(moved_events[0][2], world.resolve_path("/Zone"))
        self.assertTrue(observer_blocked["raised"])
        self.assertGreater(len(mutated_events), 0)

    def test_script_step_limit_and_reentrant_self_call(self) -> None:
        world = self._new_world(world_id="script_edge", subdir="script_edge", script_max_steps=50)
        world.boot(
            [
                ObjectSpec(
                    name="Runner",
                    programs={
                        **_std_programs("register_wait"),
                        "on_event": _dispatcher_program(),
                        "spin": ProgramSpec(
                            name="spin",
                            mode="script",
                            source="i = 0\nwhile True:\n    i += 1\n",
                        ),
                        "outer": ProgramSpec(
                            name="outer",
                            mode="script",
                            source="ctx.write_data('k1', 1)\nctx.call('/Runner', 'inner')\nresult = 'done'",
                        ),
                        "inner": ProgramSpec(
                            name="inner",
                            mode="script",
                            source="ctx.write_data('k2', 2)\nresult = 'inner_ok'",
                        ),
                    },
                ),
            ],
            boot_calls=[
                BootCall("/Runner", "register_wait", {"category": "app_external", "program": "on_event"}),
            ],
        )

        # Infinite loop script is stopped cleanly and recorded as failure.
        spin_res = world.dispatch_event("app_external", {"op": "call", "path": "/Runner", "program": "spin"})
        self.assertEqual(spin_res.records[0].status, "failed")
        self.assertEqual(spin_res.records[0].error["code"], "script_step_limit")

        # Reentrant self-call preserves both outer and inner mutations without lost updates.
        re_res = world.dispatch_event(
            "app_external",
            {"op": "call", "path": "/Runner", "program": "outer"},
            raise_on_error=True,
        )
        self.assertEqual(re_res.records[0].result, "done")
        self.assertEqual(world.get_object_by_path("/Runner").data, {"k1": 1, "k2": 2})

    def test_rollback_preserves_state_bytes_after_staged_create_and_wait(self) -> None:
        world = self._new_world(world_id="rollback_seq", subdir="rollback_seq")
        world.boot(
            [
                ObjectSpec(
                    name="Actor",
                    programs={
                        **_std_programs("register_wait", "noop"),
                        "on_event": _dispatcher_program(),
                        "create_wait_then_fail": ProgramSpec(
                            name="create_wait_then_fail",
                            mode="script",
                            source=(
                                "ctx.create_child('temp_child')\n"
                                "ctx.create_top_level('temp_peer')\n"
                                "ctx.register_wait('clock', 'noop')\n"
                                "raise RuntimeError('rollback_now')\n"
                            ),
                        ),
                        "create_wait_then_denied": ProgramSpec(
                            name="create_wait_then_denied",
                            mode="script",
                            source=(
                                "ctx.create_child('temp_child_2')\n"
                                "ctx.register_wait('clock', 'noop')\n"
                                "ctx.call('/Locked', 'noop')\n"
                            ),
                        ),
                        "nested_create": ProgramSpec(
                            name="nested_create",
                            mode="script",
                            source=(
                                "c1 = ctx.create_child('outer_child')\n"
                                "w1 = ctx.register_wait('clock', 'noop', event_type='outer')\n"
                                "c2 = ctx.call('/Peer', 'create_one')\n"
                                "result = {'c1': c1, 'c2': c2, 'w1': w1}\n"
                            ),
                        ),
                    },
                ),
                ObjectSpec(
                    name="Peer",
                    programs={
                        **_std_programs("noop"),
                        "create_one": ProgramSpec(
                            name="create_one",
                            mode="script",
                            source=(
                                "cid = ctx.create_child('inner_child')\n"
                                "ctx.register_wait('clock', 'noop', event_type='inner')\n"
                                "result = cid\n"
                            ),
                        ),
                    },
                ),
                ObjectSpec(
                    name="Locked",
                    permissions=PermissionPolicy(default_read="allow", default_execute="deny"),
                    programs=_std_programs("noop"),
                ),
            ],
            boot_calls=[
                BootCall("/Actor", "register_wait", {"category": "app_external", "program": "on_event"}),
            ],
        )

        state_file = world.root_dir / ".world" / "world.json"
        mem_before = world.state_bytes()
        disk_before = state_file.read_bytes()
        self.assertEqual(mem_before, disk_before)

        # 1. Runtime exception after staged create_child + create_top_level + register_wait
        #    must leave both in-memory state_bytes() and disk world.json byte-for-byte identical.
        res_fail = world.dispatch_event(
            "app_external",
            {"op": "call", "path": "/Actor", "program": "create_wait_then_fail"},
        )
        self.assertEqual(res_fail.records[0].status, "failed")
        self.assertEqual(state_file.read_bytes(), disk_before)
        self.assertEqual(world.state_bytes(), mem_before)
        self.assertEqual(world.state_bytes(), state_file.read_bytes())

        # 2. Uncaught PermissionDeniedError after staged create_child + register_wait
        #    must likewise preserve byte-for-byte equality between memory and disk.
        res_denied = world.dispatch_event(
            "app_external",
            {"op": "call", "path": "/Actor", "program": "create_wait_then_denied"},
        )
        self.assertEqual(res_denied.records[0].status, "failed")
        self.assertEqual(res_denied.records[0].error["code"], "permission_denied")
        self.assertEqual(state_file.read_bytes(), disk_before)
        self.assertEqual(world.state_bytes(), mem_before)
        self.assertEqual(world.state_bytes(), state_file.read_bytes())

        # 3. Nested cross-object creations and waiter registrations must allocate distinct IDs
        #    and commit cleanly without collision.
        res_nested = world.dispatch_event(
            "app_external",
            {"op": "call", "path": "/Actor", "program": "nested_create"},
            raise_on_error=True,
        )
        ids = res_nested.records[0].result
        self.assertNotEqual(ids["c1"], ids["c2"])
        self.assertEqual(world.state_bytes(), state_file.read_bytes())
        self.assertEqual(world.get_object_by_path("/Actor/outer_child").object_id, ids["c1"])
        self.assertEqual(world.get_object_by_path("/Peer/inner_child").object_id, ids["c2"])


if __name__ == "__main__":
    unittest.main()
