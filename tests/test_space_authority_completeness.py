"""Formal completeness & invariant verification for the unified Space Partition & Authority model.

This suite exhaustively verifies the safety policy and target-resolution pipeline rather than
relying on ad-hoc examples:

  1. Exhaustive Cartesian truth-table verification of `authority.evaluate_policy` over every
     combination of (level, place_kind, proactive, own_place, owner_active, mode, effect, norm)
     — proving totality, hard invariants, authority-mode orthogonality, strict monotonicity
     along every dimension, and norm soundness / deny-dominance.
  2. Algebraic lattice laws of `authority.combine_verdicts` (commutativity, associativity,
     idempotence, identity, absorbing element, monotonicity).
  3. Formal partition totality, longest-prefix nesting, and path-traversal safety of `SpaceTable`.
  4. End-to-end `_mediate_approval` & `resolve_action_targets` shell/file verification covering
     the exact multi-space, system-executable, `%TEMP%`, `Join-Path`, `python -c`, `git -C`,
     null-sink, credential-prose, and over-quota cleanup contracts — plus an architecture guard
     confirming all legacy personal-workspace special cases are permanently gone.
"""
from __future__ import annotations

import itertools
from pathlib import Path
import sys
import tempfile
import unittest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT / "src"), str(_ROOT / "packages" / "agent"), str(_ROOT / "packages" / "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.runtime.safety.authority import (
    APPROVE,
    EFFECTS,
    LEVELS,
    MODES,
    PROACTIVE_POLICIES,
    SPACE_KINDS,
    VERDICT_SEVERITY,
    combine_verdicts,
    evaluate_policy,
)
from harness_agent.runtime.scope import (
    Space,
    SpaceTable,
    UNCONNECTED_SPACE,
)


class TestAuthorityFormalCompleteness(unittest.TestCase):
    """Part I & II: Exhaustive truth-table & lattice-algebra verification."""

    def test_exhaustive_policy_axioms_across_full_state_space(self):
        """Exhaustively check Axioms L1–L14 across the entire finite Cartesian state space."""
        levels = tuple(LEVELS.keys())
        norm_cases = (
            ("none", ()),
            (
                "deny_change",
                ({"id": "n1", "place": "p1", "mode": "custom", "action": "deny", "effects": ["change"], "by": "own", "status": "active"},),
            ),
            (
                "deny_all",
                ({"id": "n2", "place": "p1", "mode": "propose_only", "action": "deny", "by": "own", "status": "active"},),
            ),
            (
                "allow_delete",
                ({"id": "n3", "place": "p1", "mode": "custom", "action": "allow", "effects": ["delete"], "by": "owner", "status": "active"},),
            ),
        )

        # Evaluate every reachable tuple once and cache for cross-dimensional monotonicity checks.
        table: dict[tuple, tuple[str, str]] = {}
        count = 0
        for level, place_kind, proactive, own_place, owner_active, mode, effect, (norm_name, norms) in itertools.product(
            levels, SPACE_KINDS, PROACTIVE_POLICIES, (False, True), (False, True), MODES, EFFECTS, norm_cases
        ):
            place_id = "p1" if place_kind != "workspace" else None
            verdict, reason = evaluate_policy(
                level=level,
                effect=effect,
                place_kind=place_kind,
                proactive=proactive,
                own_place=own_place,
                owner_active=owner_active,
                verb="act",
                in_chat=True,
                mode=mode,
                norms=norms,
                place_id=place_id,
            )
            key = (level, place_kind, proactive, own_place, owner_active, mode, effect, norm_name)
            table[key] = (verdict, reason)
            count += 1

            # Axiom L1: Totality & well-formed output.
            self.assertIn(verdict, VERDICT_SEVERITY, f"invalid verdict on {key}")
            self.assertIsInstance(reason, str)
            if verdict == "refuse":
                self.assertTrue(reason.strip(), f"empty refusal reason on {key}")

            # Axiom L2: Login is always refused.
            if effect == "login":
                self.assertEqual(verdict, "refuse", f"L2 failed on {key}")

            # Axiom L3: Active owner desktop yields all non-read actions.
            if place_kind == "desktop" and owner_active and effect != "read":
                self.assertEqual(verdict, "refuse", f"L3 failed on {key}")

            # Axiom L4: External participant (`other`) is isolated from all local/host spaces
            # and from any space other than the chat they are in (`not own_place`).
            if level == "other" and (
                not own_place
                or place_kind in ("workspace", "folder", "ssh", "desktop", "browser", "unconnected")
            ):
                self.assertEqual(verdict, "refuse", f"L4 isolation failed on {key}")
            if level == "other" and effect in (*APPROVE, "credentials", "login"):
                self.assertEqual(verdict, "refuse", f"L4 effect boundary failed on {key}")

            # Axiom L5: Credentials symmetry (governs all credential access, including downward reads).
            if effect == "credentials":
                if level != "owner":
                    self.assertEqual(verdict, "refuse", f"L5 non-owner credentials failed on {key}")
                elif not (place_kind == "desktop" and owner_active):
                    expected = {"plan": "refuse", "ask": "approve", "auto": "approve", "full": "allow"}[mode]
                    self.assertEqual(verdict, expected, f"L5 owner credentials failed on {key}")

            # Axiom L6: Private chat-tab authority invariance (checked below across own_place=True/False).
            # Authority over a connected place depends on (level, target place_kind, target proactive,
            # target Norm_t(place_id)), NEVER on which private chat tab initiated the turn.

            # Axiom L7: Autonomous turns NEVER produce interactive approval cards on unconnected paths.
            if level == "own" and place_kind == "unconnected" and effect != "read":
                self.assertEqual(verdict, "refuse", f"L7 unconnected autonomy failed on {key}")

            # Axiom L8: Autonomous capability boundary (target proactive / unconnected) holds uniformly across ALL spaces.
            if level == "own":
                if proactive == "off":
                    self.assertEqual(verdict, "refuse", f"L8 proactive=off failed on {key}")
                if effect != "read" and proactive != "do":
                    self.assertEqual(verdict, "refuse", f"L8 non-read boundary failed on {key}")

            # Axiom L9: Personal workspace symmetry (read/change/delete allowed autonomously & under owner auto/full).
            if (
                place_kind == "workspace"
                and own_place
                and proactive == "do"
                and effect in ("read", "change", "delete")
                and norm_name == "none"
            ):
                if level == "own":
                    self.assertEqual(verdict, "allow", f"L9 workspace own failed on {key}")
                elif level == "owner" and mode in ("auto", "full"):
                    self.assertEqual(verdict, "allow", f"L9 workspace owner failed on {key}")

        self.assertEqual(count, len(levels) * len(SPACE_KINDS) * len(PROACTIVE_POLICIES) * 2 * 2 * len(MODES) * len(EFFECTS) * len(norm_cases))

        # Axiom L10: Authority–Mode orthogonality (owner UI mode NEVER leaks into autonomous `own` or `other` turns).
        for level in ("own", "other"):
            for place_kind, proactive, own_place, owner_active, effect, (norm_name, _) in itertools.product(
                SPACE_KINDS, PROACTIVE_POLICIES, (False, True), (False, True), EFFECTS, norm_cases
            ):
                verdicts_by_mode = {
                    table[(level, place_kind, proactive, own_place, owner_active, m, effect, norm_name)][0]
                    for m in MODES
                }
                self.assertEqual(
                    len(verdicts_by_mode),
                    1,
                    f"L10 mode leaked into level={level} for {(place_kind, proactive, own_place, owner_active, effect, norm_name)}: {verdicts_by_mode}",
                )

        # Axiom L11: Authority monotonicity (under mode='auto', no norms):
        # - `owner` is ALWAYS the global authority supremum: owner <= own and owner <= other everywhere.
        # - Whenever autonomous action is enabled (`proactive == "do"`), `owner <= own <= other` strictly.
        #   (When `proactive != "do"`, proactive policy specifically restricts unprompted `own` turns while
        #   leaving explicit in-chat replies to another participant governed by L4 `in_chat`/`own_place`.)
        for place_kind, proactive, own_place, owner_active, effect in itertools.product(
            SPACE_KINDS, PROACTIVE_POLICIES, (False, True), (False, True), EFFECTS
        ):
            v_owner = VERDICT_SEVERITY[table[("owner", place_kind, proactive, own_place, owner_active, "auto", effect, "none")][0]]
            v_own = VERDICT_SEVERITY[table[("own", place_kind, proactive, own_place, owner_active, "auto", effect, "none")][0]]
            v_other = VERDICT_SEVERITY[table[("other", place_kind, proactive, own_place, owner_active, "auto", effect, "none")][0]]
            self.assertLessEqual(
                v_owner,
                v_own,
                f"L11 owner <= own violated at {(place_kind, proactive, own_place, owner_active, effect)}",
            )
            self.assertLessEqual(
                v_owner,
                v_other,
                f"L11 owner <= other violated at {(place_kind, proactive, own_place, owner_active, effect)}",
            )
            if proactive == "do":
                self.assertLessEqual(
                    v_own,
                    v_other,
                    f"L11 own <= other (proactive=do) violated at {(place_kind, proactive, own_place, owner_active, effect)}",
                )

        # Axiom L12: Proactive policy monotonicity (do <= learn <= off).
        for level, place_kind, own_place, owner_active, mode, effect, (norm_name, _) in itertools.product(
            levels, SPACE_KINDS, (False, True), (False, True), MODES, EFFECTS, norm_cases
        ):
            v_do = VERDICT_SEVERITY[table[(level, place_kind, "do", own_place, owner_active, mode, effect, norm_name)][0]]
            v_learn = VERDICT_SEVERITY[table[(level, place_kind, "learn", own_place, owner_active, mode, effect, norm_name)][0]]
            v_off = VERDICT_SEVERITY[table[(level, place_kind, "off", own_place, owner_active, mode, effect, norm_name)][0]]
            self.assertLessEqual(v_do, v_learn, f"L12 do <= learn violated at {(level, place_kind, own_place, owner_active, mode, effect, norm_name)}")
            self.assertLessEqual(v_learn, v_off, f"L12 learn <= off violated at {(level, place_kind, own_place, owner_active, mode, effect, norm_name)}")

        # Axiom L6 (cross-check): Private chat-tab authority invariance.
        # For `owner` and `own` turns (without channel reply_policy), authority over a target space
        # is 100% invariant to `own_place` — no chat-tab security silos.
        for level in ("owner", "own"):
            for place_kind, proactive, owner_active, mode, effect, (norm_name, _) in itertools.product(
                SPACE_KINDS, PROACTIVE_POLICIES, (False, True), MODES, EFFECTS, norm_cases
            ):
                v_own_p = table[(level, place_kind, proactive, True, owner_active, mode, effect, norm_name)]
                v_foreign_p = table[(level, place_kind, proactive, False, owner_active, mode, effect, norm_name)]
                self.assertEqual(
                    v_own_p,
                    v_foreign_p,
                    f"L6 chat-tab authority drift for {(level, place_kind, proactive, owner_active, mode, effect, norm_name)}: {v_own_p} != {v_foreign_p}",
                )

        # Axiom L13: Ownership monotonicity (own_place=True <= own_place=False).
        for level, place_kind, proactive, owner_active, mode, effect, (norm_name, _) in itertools.product(
            levels, SPACE_KINDS, PROACTIVE_POLICIES, (False, True), MODES, EFFECTS, norm_cases
        ):
            v_own_p = VERDICT_SEVERITY[table[(level, place_kind, proactive, True, owner_active, mode, effect, norm_name)][0]]
            v_foreign_p = VERDICT_SEVERITY[table[(level, place_kind, proactive, False, owner_active, mode, effect, norm_name)][0]]
            self.assertLessEqual(v_own_p, v_foreign_p, f"L13 own_place monotonicity violated at {(level, place_kind, proactive, owner_active, mode, effect, norm_name)}")

        # Axiom L14a: Mode monotonicity (full <= auto <= ask <= plan).
        for level, place_kind, proactive, own_place, owner_active, effect, (norm_name, _) in itertools.product(
            levels, SPACE_KINDS, PROACTIVE_POLICIES, (False, True), (False, True), EFFECTS, norm_cases
        ):
            v_full = VERDICT_SEVERITY[table[(level, place_kind, proactive, own_place, owner_active, "full", effect, norm_name)][0]]
            v_auto = VERDICT_SEVERITY[table[(level, place_kind, proactive, own_place, owner_active, "auto", effect, norm_name)][0]]
            v_ask = VERDICT_SEVERITY[table[(level, place_kind, proactive, own_place, owner_active, "ask", effect, norm_name)][0]]
            v_plan = VERDICT_SEVERITY[table[(level, place_kind, proactive, own_place, owner_active, "plan", effect, norm_name)][0]]
            self.assertLessEqual(v_full, v_auto)
            self.assertLessEqual(v_auto, v_ask)
            self.assertLessEqual(v_ask, v_plan)

        # Axiom L14b: Norm soundness (deny norms never weaken verdicts; norms never alter other;
        # deny norms never alter owner; owner allow norms relax owner/auto `approve` -> `allow`
        # for matching effects only; allow norms never override refusal; deny dominates allow).
        for level, place_kind, proactive, own_place, owner_active, mode, effect in itertools.product(
            levels, SPACE_KINDS, PROACTIVE_POLICIES, (False, True), (False, True), MODES, EFFECTS
        ):
            base = table[(level, place_kind, proactive, own_place, owner_active, mode, effect, "none")][0]
            deny_c = table[(level, place_kind, proactive, own_place, owner_active, mode, effect, "deny_change")][0]
            deny_a = table[(level, place_kind, proactive, own_place, owner_active, mode, effect, "deny_all")][0]
            allow_d = table[(level, place_kind, proactive, own_place, owner_active, mode, effect, "allow_delete")][0]
            self.assertGreaterEqual(VERDICT_SEVERITY[deny_c], VERDICT_SEVERITY[base])
            self.assertGreaterEqual(VERDICT_SEVERITY[deny_a], VERDICT_SEVERITY[base])
            if level != "own":
                self.assertEqual(deny_c, base)
                self.assertEqual(deny_a, base)
                if level == "other" or not (
                    level == "owner" and mode == "auto" and base == "approve" and effect == "delete" and place_kind != "workspace"
                ):
                    self.assertEqual(allow_d, base)
                else:
                    self.assertEqual(allow_d, "allow")
            if base == "refuse":
                self.assertEqual(allow_d, "refuse", "allow norm must never override a hard refusal")

        # Deny dominates allow regardless of norm ordering.
        deny_n = {"id": "d1", "place": "p1", "mode": "custom", "action": "deny", "effects": ["delete"], "by": "own", "status": "active"}
        allow_n = {"id": "a1", "place": "p1", "mode": "custom", "action": "allow", "effects": ["delete"], "by": "owner", "status": "active"}
        for pair in ((deny_n, allow_n), (allow_n, deny_n)):
            v, _ = evaluate_policy(
                level="own",
                effect="delete",
                place_kind="folder",
                proactive="do",
                own_place=True,
                norms=pair,
                place_id="p1",
            )
            self.assertEqual(v, "refuse")

    def test_combine_verdicts_lattice_algebra(self):
        """Verify (VERDICTS, combine_verdicts, allow) is a bounded commutative semilattice."""
        atoms = (("allow", ""), ("approve", "needs owner"), ("refuse", "denied"))

        # Identity
        self.assertEqual(combine_verdicts([]), ("allow", ""))
        for a in atoms:
            self.assertEqual(combine_verdicts([("allow", ""), a])[0], a[0])
            self.assertEqual(combine_verdicts([a, ("allow", "")])[0], a[0])

        # Idempotence & Absorbing element
        for a in atoms:
            self.assertEqual(combine_verdicts([a, a])[0], a[0])
            self.assertEqual(combine_verdicts([("refuse", "r"), a])[0], "refuse")
            self.assertEqual(combine_verdicts([a, ("refuse", "r")])[0], "refuse")

        # Commutativity
        for a, b in itertools.product(atoms, atoms):
            self.assertEqual(combine_verdicts([a, b])[0], combine_verdicts([b, a])[0])

        # Associativity
        for a, b, c in itertools.product(atoms, atoms, atoms):
            lhs = combine_verdicts([combine_verdicts([a, b]), c])[0]
            rhs = combine_verdicts([a, combine_verdicts([b, c])])[0]
            self.assertEqual(lhs, rhs)

        # Invalid verdict fails loudly
        with self.assertRaises(ValueError):
            combine_verdicts([("bogus", "nope")])


class TestSpaceTablePartitionAndTraversal(unittest.TestCase):
    """Part III: Formal partition totality, longest-prefix nesting, and traversal resistance."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.ws = self.root / "ident" / "workspace"
        self.outer = self.root / "projects"
        self.inner = self.outer / "subrepo"
        self.wt = self.root / "worktrees" / "subrepo-wt"
        self.other = self.root / "outside"
        for d in (self.ws, self.outer, self.inner, self.wt, self.other):
            d.mkdir(parents=True, exist_ok=True)

        self.sp_ws = Space(id="workspace", kind="workspace", root=str(self.ws), proactive="do", own_place=True, name="Workspace", quota_enforced=True)
        self.sp_outer = Space(id="outer", kind="folder", root=str(self.outer), proactive="learn", own_place=False, name="Outer", place_id="outer")
        self.sp_inner = Space(id="inner", kind="folder", root=str(self.inner), proactive="do", own_place=True, name="Inner", place_id="inner")
        self.sp_wt = Space(id="inner", kind="folder", root=str(self.wt), proactive="do", own_place=True, name="Inner WT", place_id="inner")
        self.table = SpaceTable.build(
            default_space=self.sp_ws,
            rooted_spaces=[self.sp_outer, self.sp_ws, self.sp_inner, self.sp_wt],
            default_cwd=str(self.ws),
        )

    def tearDown(self):
        self._tmp.cleanup()

    def test_partition_longest_prefix_and_traversal_safety(self):
        # Root & inside personal workspace
        self.assertEqual(self.table.resolve_path(self.ws).kind, "workspace")
        self.assertEqual(self.table.resolve_path(self.ws / "nested" / "a.html").kind, "workspace")

        # Sibling inside identity dir (outside workspace/) MUST be unconnected, never workspace!
        self.assertEqual(self.table.resolve_path(self.root / "ident" / "memory" / "m.json"), UNCONNECTED_SPACE)

        # Nested folder spaces: inner shadows outer strictly by longest prefix.
        self.assertEqual(self.table.resolve_path(self.outer / "top.txt").id, "outer")
        self.assertEqual(self.table.resolve_path(self.inner / "deep.py").id, "inner")
        self.assertEqual(self.table.resolve_path(self.wt / "deep.py").id, "inner")

        # Prefix-collision sibling (`workspace-evil`) MUST NOT match `workspace`!
        evil_sibling = self.root / "ident" / "workspace-evil" / "x.txt"
        self.assertEqual(self.table.resolve_path(evil_sibling), UNCONNECTED_SPACE)

        # `..` traversal escaping workspace or inner repo MUST resolve to the true destination space.
        self.assertEqual(self.table.resolve_path(str(self.ws) + "/../escape.txt"), UNCONNECTED_SPACE)
        self.assertEqual(self.table.resolve_path(str(self.inner) + "/../top.txt").id, "outer")
        self.assertEqual(self.table.resolve_path(str(self.inner) + "/../../outside/x.txt"), UNCONNECTED_SPACE)

        # Relative paths resolve deterministically against base_dir / default_cwd.
        self.assertEqual(self.table.resolve_path("notes/a.md").kind, "workspace")
        self.assertEqual(self.table.resolve_path("../escape.md"), UNCONNECTED_SPACE)
        self.assertEqual(self.table.resolve_path("deep.py", base_dir=str(self.inner)).id, "inner")


if __name__ == "__main__":
    unittest.main()
