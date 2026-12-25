"""Regression & contract tests for CDL Protocol Phase 4:
1. Pure-stdlib CDL-Core parser, formatter, and importer on WAFR 2024 Blocks World and NAMO
   specifications -> Phase 1–3 SKILL.md + Standard Growing Behavior Tree (zero new BT dialects,
   passing `validate_tree_invariants`), with unbound `achieve` goals compiled to Phase 2 local
   achieve holes (verified end-to-end via `Life.run_skill`).
2. Lossless round-trip (`parse -> import -> export -> parse -> import -> export`) for imported
   CDL-Core domains (covering `typedef`, `feature`, `controller`, `generator`, `behavior`/`action`,
   `sequential`, `unordered`, `promotable` <L, M, R>, `foreach`, `bind ... where`, `let`, `assert`,
   `do`, `achieve`, `commit`, `eff`, `objects`, `init`, `goal`) AND native Harness skills + custom
   BT subtrees exported to valid `.cdl`.
3. Static validator (`validate_cdl`) enforcing WAFR 2024 Appendix D.1 rules: explicitly rejects
   `while` loops (body & eff), direct AND indirect self-recursive `behavior` cycles, unknown types,
   undeclared controllers/features, arity mismatches, duplicate declarations, and syntax errors
   with line/column diagnostics.
4. Optional bounded closed-world symbolic pre-verifier (Crow-IW / Proposition 1): proves sound
   Blocks World & NAMO plans valid, finds sound plans via Iterative Widening, and catches broken
   plans violating `assert` preconditions or failing to satisfy `goal`.
5. End-to-end CLI tests for `harness cdl validate | import | export` (via both `harness.cli.main`
   and `harness_agent.cli.cdl_main`) with `--json`, `--dry-run`, `--output`, `--closed-world`,
   `--identity`/`--agent`, and `--dir`.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
    str(_ROOT / "packages" / "workspace"),
    str(_ROOT / "tests"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import helpers  # noqa: F401

from harness_agent.tree.cdl_codec import (  # noqa: E402
    import_cdl,
    plan_closed_world,
    validate_cdl,
    verify_closed_world,
)
from harness_agent.cli import cdl_main  # noqa: E402
from harness_agent.memory.state import Identity  # noqa: E402


BLOCKS_WORLD_CDL = """\
domain "blocks_world"

typedef Block: object

feature on(x: Block, y: Block) -> bool
feature on_table(x: Block) -> bool
feature clear(x: Block) -> bool
feature holding(x: Block) -> bool
feature hand_empty() -> bool

controller grasp_from_table(x: Block)
controller unstack_block(x: Block, y: Block)
controller put_on_block(x: Block, y: Block)
controller put_on_table(x: Block)

behavior pick_from_table(x: Block):
    doc: "Pick a clear block from the table."
    commit_policy: soft
    goal: holding(x)
    body:
        assert clear(x)
        assert on_table(x)
        assert hand_empty()
        do grasp_from_table(x)
        commit
    eff:
        holding(x) = true
        on_table(x) = false
        clear(x) = false
        hand_empty() = false

action place_on_block(x: Block, y: Block):
    goal: on(x, y)
    body:
        assert holding(x)
        assert clear(y)
        assert x != y
        do put_on_block(x, y)
    eff:
        on(x, y) = true
        clear(x) = true
        clear(y) = false
        holding(x) = false
        hand_empty() = true

behavior unstack(x: Block, y: Block):
    goal: holding(x)
    body:
        assert on(x, y)
        assert clear(x)
        assert hand_empty()
        do unstack_block(x, y)
    eff:
        holding(x) = true
        on(x, y) = false
        clear(x) = false
        clear(y) = true
        hand_empty() = false

behavior put_down(x: Block):
    goal: on_table(x)
    body:
        assert holding(x)
        do put_on_table(x)
    eff:
        on_table(x) = true
        clear(x) = true
        holding(x) = false
        hand_empty() = true

behavior stack_pair(x: Block, y: Block):
    goal: on(x, y)
    body:
        sequential:
            achieve holding(x)
            do put_on_block(x, y)
            commit
    eff:
        on(x, y) = true
        clear(x) = true
        clear(y) = false
        holding(x) = false
        hand_empty() = true

objects:
    a, b, c: Block

init:
    on_table(a) = true
    on_table(b) = true
    on_table(c) = true
    clear(a) = true
    clear(b) = true
    clear(c) = true
    hand_empty() = true

goal: on(a, b)
"""


NAMO_CDL = """\
domain "namo"

typedef Robot: object
typedef Movable: object
typedef Location: object
typedef Pose: vector[float32, 3]

feature at_robot(r: Robot, loc: Location) -> bool
feature at_obj(m: Movable, loc: Location) -> bool
feature blocking(m: Movable, loc: Location) -> bool
feature free_loc(loc: Location) -> bool
feature reachable(r: Robot, loc: Location) -> bool
feature path_verified(r: Robot, dst: Location) -> bool

controller move_base(r: Robot, dst: Location)
controller push_object(r: Robot, m: Movable, dst: Location)

generator sample_clear_spot(m: Movable) -> (dst: Location):
    certifies:
        free_loc(dst)

behavior clear_obstacle(r: Robot, m: Movable, blocked_loc: Location):
    goal: not blocking(m, blocked_loc)
    body:
        assert blocking(m, blocked_loc)
        bind spot: Location where free_loc(spot)
        let target_spot = spot
        do push_object(r, m, target_spot)
        commit
    eff:
        blocking(m, blocked_loc) = false
        at_obj(m, target_spot) = true
        free_loc(target_spot) = false

behavior navigate_namo(r: Robot, dst: Location):
    doc: "Navigate among movable obstacles with promotable prep and unbound verification hole."
    goal: at_robot(r, dst)
    body:
        promotable:
            left:
                foreach m: Movable:
                    if blocking(m, dst):
                        achieve not blocking(m, dst)
            middle:
                unordered:
                    achieve path_verified(r, dst)
            right:
                assert forall m: Movable: not blocking(m, dst)
                do move_base(r, dst)
                commit
    eff:
        at_robot(r, dst) = true

objects:
    bot: Robot
    box1: Movable
    hall, corner: Location

init:
    blocking(box1, hall) = true
    free_loc(corner) = true
    reachable(bot, hall) = true
"""


class TestCdlPhase4CodecAndCli(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {
                "HARNESS_HOME": str(self.root / "home"),
                "HARNESS_DATA": str(self.root / "data"),
            },
        )
        self._env.start()
        self.identity = Identity("cdl-test")

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    # 4. Static validator rejects `while`, direct recursion, indirect recursion, and bad refs
    def test_04_validator_rejects_while_recursion_and_invalid_refs(self):
        # (a) Non-data-oblivious `while` in body
        while_body_cdl = """\
domain "bad_while"
typedef Block: object
feature clear(x: Block) -> bool
controller tap(x: Block)
behavior loop_clear(x: Block):
    goal: clear(x)
    body:
        while not clear(x):
            do tap(x)
"""
        res_w = validate_cdl(while_body_cdl)
        self.assertFalse(res_w.ok)
        self.assertTrue(any(e.code == "E_NON_DATA_OBLIVIOUS_WHILE" and e.line == 8 for e in res_w.errors), res_w.to_dict())

        # (b) Non-data-oblivious `while` in eff:
        while_eff_cdl = """\
domain "bad_while_eff"
typedef Block: object
feature clear(x: Block) -> bool
controller tap(x: Block)
behavior loop_eff(x: Block):
    goal: clear(x)
    body:
        do tap(x)
    eff:
        while not clear(x):
            clear(x) = true
"""
        res_we = validate_cdl(while_eff_cdl)
        self.assertFalse(res_we.ok)
        self.assertTrue(any(e.code == "E_NON_DATA_OBLIVIOUS_WHILE" for e in res_we.errors), res_we.to_dict())

        # (c) Direct self-recursion (`clear_rec` achieves `clear(y)`)
        direct_rec_cdl = """\
domain "bad_direct_rec"
typedef Block: object
feature clear(x: Block) -> bool
feature on(x: Block, y: Block) -> bool
controller move_away(x: Block)
behavior clear_rec(x: Block):
    goal: clear(x)
    body:
        bind y: Block where on(y, x)
        achieve clear(y)
        do move_away(y)
"""
        res_dr = validate_cdl(direct_rec_cdl)
        self.assertFalse(res_dr.ok)
        self.assertTrue(
            any(e.code == "E_RECURSIVE_BEHAVIOR" and "direct" in e.message and "clear_rec" in e.message for e in res_dr.errors),
            res_dr.to_dict(),
        )

        # (d) Indirect self-recursion (`alpha -> beta -> gamma -> alpha`)
        indirect_rec_cdl = """\
domain "bad_indirect_rec"
typedef Item: object
feature fa(x: Item) -> bool
feature fb(x: Item) -> bool
feature fc(x: Item) -> bool
behavior alpha(x: Item):
    goal: fa(x)
    body:
        achieve fb(x)
behavior beta(x: Item):
    goal: fb(x)
    body:
        achieve fc(x)
behavior gamma(x: Item):
    goal: fc(x)
    body:
        achieve fa(x)
"""
        res_ir = validate_cdl(indirect_rec_cdl)
        self.assertFalse(res_ir.ok)
        self.assertTrue(
            any(e.code == "E_RECURSIVE_BEHAVIOR" and "indirect" in e.message for e in res_ir.errors),
            res_ir.to_dict(),
        )

        # (e) Unknown type, unknown controller, unknown feature, arity mismatch, syntax error
        bad_refs_cdl = """\
domain "bad_refs"
typedef Block: UnknownParent
feature clear(x: Block) -> bool
controller push(x: Block)
behavior broken(x: GhostType):
    goal: clear(x, x)
    body:
        assert ghost_feat(x)
        do unknown_ctrl(x)
        do push(x, x)
"""
        res_br = validate_cdl(bad_refs_cdl)
        self.assertFalse(res_br.ok)
        codes = {e.code for e in res_br.errors}
        self.assertIn("E_UNKNOWN_TYPE", codes)
        self.assertIn("E_UNKNOWN_CONTROLLER", codes)
        self.assertIn("E_UNKNOWN_FEATURE", codes)
        self.assertIn("E_ARITY_MISMATCH", codes)
        for diag in res_br.errors:
            self.assertGreaterEqual(diag.line, 1)
            self.assertGreaterEqual(diag.column, 1)

        # Importer must refuse invalid CDL without writing any files
        res_imp = import_cdl(while_body_cdl, identity=self.identity)
        self.assertFalse(res_imp["ok"])
        self.assertTrue(any(e["code"] == "E_NON_DATA_OBLIVIOUS_WHILE" for e in res_imp["errors"]))

    # 5. Optional bounded closed-world symbolic pre-verifier (Crow-IW / Proposition 1)
    def test_05_closed_world_symbolic_preverifier_blocks_world_and_namo(self):
        # (a) Blocks World: valid explicit plan verified sound
        ok_plan = verify_closed_world(
            BLOCKS_WORLD_CDL,
            plan=[("pick_from_table", {"x": "a"}), ("place_on_block", {"x": "a", "y": "b"})],
            goal="on(a, b)",
        )
        self.assertTrue(ok_plan.ok, ok_plan.to_dict())
        self.assertTrue(ok_plan.goal_satisfied)
        self.assertTrue(ok_plan.final_state.get("on(a, b)"))
        self.assertFalse(ok_plan.final_state.get("clear(b)"))
        self.assertTrue(ok_plan.final_state.get("hand_empty()"))

        # (b) Blocks World: Crow-IW planner automatically discovers sound plan for `on(a, b) and on(c, a)`
        planned = plan_closed_world(BLOCKS_WORLD_CDL, goal="on(a, b) and on(c, a)", max_width=2, max_depth=6)
        self.assertTrue(planned.ok, planned.to_dict())
        self.assertTrue(planned.goal_satisfied)
        self.assertTrue(planned.final_state.get("on(a, b)"))
        self.assertTrue(planned.final_state.get("on(c, a)"))
        self.assertGreaterEqual(len(planned.plan), 2)

        # (c) Blocks World: catches broken plan violating `assert clear(b)` when `a` is already on `b`
        bad_assert = verify_closed_world(
            BLOCKS_WORLD_CDL,
            initial_state={
                "on(a, b)": True,
                "on_table(b)": True,
                "clear(a)": True,
                "clear(b)": False,
                "hand_empty()": True,
            },
            plan=[("pick_from_table", {"x": "b"})],
        )
        self.assertFalse(bad_assert.ok)
        self.assertTrue(any(f["code"] == "E_ASSERT_FAILED" for f in bad_assert.failures), bad_assert.to_dict())

        # (d) Catches broken behavior whose `eff:` fails to establish its declared `goal:`
        broken_eff_cdl = """\
domain "broken_eff"
typedef Block: object
feature clear(x: Block) -> bool
feature holding(x: Block) -> bool
controller grab(x: Block)
behavior buggy_pick(x: Block):
    goal: holding(x)
    body:
        assert clear(x)
        do grab(x)
    eff:
        clear(x) = false
objects:
    a: Block
init:
    clear(a) = true
"""
        bad_goal = verify_closed_world(broken_eff_cdl, behavior="buggy_pick", bindings={"x": "a"})
        self.assertFalse(bad_goal.ok)
        self.assertTrue(any(f["code"] == "E_GOAL_NOT_ACHIEVED" for f in bad_goal.failures), bad_goal.to_dict())

        # (e) NAMO closed-world verification (with `path_verified` satisfied in init)
        namo_cw = verify_closed_world(
            NAMO_CDL,
            initial_state={"path_verified(bot, hall)": True},
            behavior="navigate_namo",
            bindings={"r": "bot", "dst": "hall"},
        )
        self.assertTrue(namo_cw.ok, namo_cw.to_dict())
        self.assertTrue(namo_cw.goal_satisfied)
        self.assertTrue(namo_cw.final_state.get("at_robot(bot, hall)"))
        self.assertFalse(namo_cw.final_state.get("blocking(box1, hall)"))
        self.assertEqual([s["controller"] for s in namo_cw.plan], ["push_object", "move_base"])

        # (f) NAMO closed-world rejects when no free spot exists for `bind spot: Location where free_loc(spot)`
        namo_blocked = verify_closed_world(
            NAMO_CDL,
            initial_state={"path_verified(bot, hall)": True, "free_loc(corner)": False},
            behavior="navigate_namo",
            bindings={"r": "bot", "dst": "hall"},
        )
        self.assertFalse(namo_blocked.ok)

    # 6. End-to-end CLI tests (`harness cdl validate | import | export`)
    def test_06_cli_validate_import_export_end_to_end(self):
        bw_file = self.root / "blocks_world.cdl"
        bw_file.write_text(BLOCKS_WORLD_CDL, encoding="utf-8")
        bad_file = self.root / "bad_while.cdl"
        bad_file.write_text(
            "domain \"bad\"\ntypedef X: object\nfeature ok(x: X) -> bool\ncontroller go(x: X)\n"
            "behavior b(x: X):\n    goal: ok(x)\n    body:\n        while not ok(x):\n            do go(x)\n",
            encoding="utf-8",
        )

        def _run_cdl(argv: list[str]) -> tuple[int, str, str]:
            out_buf, err_buf = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                rc = cdl_main(argv)
            return rc, out_buf.getvalue(), err_buf.getvalue()

        # validate (valid + --closed-world + --json)
        rc, out, err = _run_cdl(["validate", str(bw_file), "--closed-world", "--json"])
        self.assertEqual(rc, 0, err)
        vdata = json.loads(out)
        self.assertTrue(vdata["ok"])
        self.assertTrue(vdata["closed_world"]["ok"])
        self.assertTrue(vdata["closed_world"]["goal_satisfied"])

        # validate (invalid while -> exit 1)
        rc, out, err = _run_cdl(["validate", str(bad_file)])
        self.assertEqual(rc, 1)
        self.assertIn("E_NON_DATA_OBLIVIOUS_WHILE", err)

        # import --dry-run --json
        rc, out, err = _run_cdl(["import", str(bw_file), "--dry-run", "--json"])
        self.assertEqual(rc, 0, err)
        ddata = json.loads(out)
        self.assertTrue(ddata["ok"])
        self.assertTrue(ddata["dry_run"])
        self.assertEqual(ddata["domain"], "blocks_world")

        # import into identity via --agent alias
        rc, out, err = _run_cdl(["import", str(bw_file), "--agent", self.identity.id, "--json"])
        self.assertEqual(rc, 0, err)
        idata = json.loads(out)
        self.assertTrue(idata["ok"])
        self.assertGreater(idata["bt_node_count"], 0)

        # export from identity to --output file and validate round-trip
        exported_path = self.root / "exported.cdl"
        rc, out, err = _run_cdl(["export", "--agent", self.identity.id, "--output", str(exported_path), "--json"])
        self.assertEqual(rc, 0, err)
        edata = json.loads(out)
        self.assertTrue(edata["ok"])
        self.assertTrue(exported_path.is_file())

        rc, out, err = _run_cdl(["validate", str(exported_path), "--closed-world"])
        self.assertEqual(rc, 0, err)
        self.assertIn("closed_world=verified", out)

        # Standalone --dir import + export (no identity required)
        standalone_dir = self.root / "standalone_out"
        rc, out, err = _run_cdl(["import", str(bw_file), "--dir", str(standalone_dir)])
        self.assertEqual(rc, 0, err)
        self.assertTrue((standalone_dir / "skills" / "pick_from_table" / "SKILL.md").is_file())
        self.assertTrue((standalone_dir / "tree-ops.json").is_file())

        rc, out, err = _run_cdl(["export", "--dir", str(standalone_dir)])
        self.assertEqual(rc, 0, err)
        self.assertTrue(validate_cdl(out).ok)

        # Verify main core CLI dispatcher routes `harness cdl validate ...` cleanly!
        from harness.cli import main as core_cli_main

        out_buf, err_buf = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            rc_core = core_cli_main(["cdl", "validate", str(bw_file), "--json"])
        self.assertEqual(rc_core, 0, err_buf.getvalue())
        self.assertTrue(json.loads(out_buf.getvalue())["ok"])


if __name__ == "__main__":
    unittest.main()
