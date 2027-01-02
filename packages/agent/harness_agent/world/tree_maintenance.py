"""Replaceable deterministic mechanical Behavior Tree self-maintenance policy (clauses 7.2, 7.3, 8.2, 9.3-9.5).

REPLACEABLE STRATEGY DECLARATION (Spec Clause 9.5):
This module provides a pluggable, model-independent mechanical tree maintenance
strategy (`MechanicalTreeMaintenancePolicy`) and a no-op contrast policy
(`NullTreeMaintenancePolicy`) behind the `TreeMaintenancePolicy` protocol.
The world kernel, spatial signal field, Standard Behavior Tree engine, and dynamics
engine never depend on this module and require zero edits when the policy is swapped.

All mutations flow strictly through `/Agent/行为树` object programs and object
permissions (clauses 1.4, 1.7, 8.2), producing revertible native Git commits.
All maintenance runs strictly AFTER clause 9.3 wake effectiveness judgment and
execution trace recording so mechanical evolution is never misattributed as a
model-initiated effective wake.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
import hashlib
import json
import math
import re
import threading
from typing import Any, Callable, Mapping, Protocol, Sequence, runtime_checkable

from harness_agent.tree import evolution
from harness_agent.tree.reactions import (
    Tree,
    _infer_kind,
    _sort_key,
    check_condition,
    holds,
)
from harness_agent.tree.settlement import EvolutionSettler, PendingWake
from harness_agent.tree.tree_git import V2_T_MIN_NODES
from harness_agent.world.adaptation_types import AdaptationStrategy
from harness_agent.world.errors import WorldError
from harness_agent.world.execution import ExecutionContext
from harness_agent.world.model import ModelOutput
from harness_agent.world.tree_object import BEHAVIOR_TREE_OBJECT_NAME

# All v2 seed node names are protected from mechanical dead-leaf pruning.
V2_SEED_NODE_NAMES: frozenset[str] = frozenset(
    str(n["name"]) for n in V2_T_MIN_NODES if isinstance(n, Mapping) and n.get("name")
)

# Gate 0 strict read-only world program allowlist for zero-model skill solidification.
SAFE_READONLY_WORLD_PROGRAMS: frozenset[tuple[str, str]] = frozenset({
    ("/App/聊天", "读消息"),
    ("/App/群聊", "读消息"),
    ("/App/朋友圈", "读"),
    ("/App/日历", "读"),
    ("/App/浏览器", "读页面"),
    ("/App/展示", "读"),
    ("/App/任务", "读"),
    ("/Agent/记忆", "读记录"),
    ("/Agent/记忆", "列记录"),
})

# Defense-in-depth side-effect tokens that are always refused by Gate 0.
_SIDE_EFFECT_PROGRAM_TOKENS: tuple[str, ...] = (
    "发",
    "删",
    "写",
    "创建",
    "修改",
    "包裹",
    "移除",
    "移动",
    "启停",
    "回滚",
    "重置",
    "执行",
    "发布",
    "评论",
    "点赞",
    "加入",
    "退出",
    "领取",
    "添加",
    "取消",
    "打开",
    "戴上",
    "摘下",
    "调用",
    "唤醒",
    "标已读",
    "delete",
    "remove",
    "send",
    "post",
    "publish",
    "pay",
    "write",
    "create",
    "edit",
    "wrap",
    "exec",
    "run",
    "command",
    "reset",
    "revert",
    "set_",
)

# Persistent conversation/group channel IDs (long-lived objects, not one-off instance events).
_PERSISTENT_CHANNEL_SEG = re.compile(r"^th(?:_grp)?_[0-9a-fA-F]{6,}$", re.IGNORECASE)

# Stable channel selector argument keys permitted in Gate-0 read-only skill solidification
# (values are still strictly validated against one-off/UUID/path/timestamp literals).
_STABLE_CHANNEL_ARG_KEYS: frozenset[str] = frozenset({"participant_id", "group_id"})

# One-off instance ID path segment patterns that must be generalized to `<parent>/*`.
_EPHEMERAL_SEG_PREFIX_HEX = re.compile(
    r"^(?:msg|item|mom|moment|ev|evt|event|req|job|task|run|tx|sig|note|m)[_-][0-9a-fA-F]+$",
    re.IGNORECASE,
)
_EPHEMERAL_SEG_PREFIX_NUM = re.compile(
    r"^(?:msg|item|mom|moment|ev|evt|event|req|job|task|run|tx|sig|note)[_-][0-9a-zA-Z]*\d[0-9a-zA-Z]*$",
    re.IGNORECASE,
)
_EPHEMERAL_SEG_DIGITS = re.compile(r"^\d+$")
_EPHEMERAL_SEG_LONG_HEX = re.compile(r"(?=[0-9a-fA-F]*\d)[0-9a-fA-F]{8,}")

# Free-text summary keys that should not be exact-matched by mechanical scalar rules
# (left to stateless blank-model fallback when no structured discriminator exists).
_FREE_TEXT_SUMMARY_KEYS: frozenset[str] = frozenset({
    "text",
    "body",
    "content",
    "message",
    "excerpt",
    "snippet",
    "description",
    "note",
    "preview",
})


@dataclass(frozen=True)
class MaintenanceAction:
    """Audit record for one attempted or applied mechanical tree maintenance operation."""

    kind: str
    applied: bool
    node_name: str = ""
    wrapper_name: str = ""
    target_node: str = ""
    commit_sha: str = ""
    related_commits: tuple[str, ...] = ()
    blank_model_used: bool = False
    reason: str = ""
    details: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "applied": bool(self.applied),
            "node_name": self.node_name,
            "wrapper_name": self.wrapper_name,
            "target_node": self.target_node,
            "commit_sha": self.commit_sha,
            "related_commits": list(self.related_commits),
            "blank_model_used": bool(self.blank_model_used),
            "reason": self.reason,
            "details": copy.deepcopy(dict(self.details)),
        }


@dataclass(frozen=True)
class MaintenanceReport:
    """Structured summary returned from one mechanical maintenance pass."""

    policy: str
    actions: tuple[MaintenanceAction, ...] = ()
    skipped: tuple[str, ...] = ()

    @property
    def mutated(self) -> bool:
        return any(a.applied for a in self.actions)

    def to_dict(self) -> dict[str, Any]:
        return {
            "policy": self.policy,
            "mutated": self.mutated,
            "actions": [a.to_dict() for a in self.actions],
            "skipped": list(self.skipped),
        }


@runtime_checkable
class TreeMaintenancePolicy(Protocol):
    """Replaceable mechanical Behavior Tree self-maintenance protocol (clause 9.5)."""

    @property
    def name(self) -> str: ...

    def on_decision_settled(
        self,
        *,
        ctx: ExecutionContext,
        tree: Tree,
        view: Mapping[str, Any],
        taken_nodes: Sequence[str],
        woke_oracle: bool,
        wake_node: str | None,
        wake_effective: bool | None,
        executed_calls: Sequence[Mapping[str, Any]],
        now: float,
        adaptation: AdaptationStrategy | None = None,
        world_version: int = 0,
        action_id: str = "",
        blank_model_fn: Callable[[Mapping[str, Any]], ModelOutput] | None = None,
    ) -> MaintenanceReport: ...

    def handle_counterexample_split(
        self,
        *,
        ctx: ExecutionContext,
        tree: Tree,
        leaf_name: str,
        counterexample_view: Mapping[str, Any],
        positive_view: Mapping[str, Any] | None = None,
        now: float = 0.0,
        blank_model_fn: Callable[[Mapping[str, Any]], ModelOutput] | None = None,
    ) -> MaintenanceReport: ...

    def run_maintenance(
        self,
        *,
        ctx: ExecutionContext,
        tree: Tree,
        adaptation: AdaptationStrategy | None = None,
        now: float = 0.0,
    ) -> MaintenanceReport: ...


def validate_maintenance_policy(policy: Any) -> TreeMaintenancePolicy:
    """Validate that a supplied maintenance policy satisfies the protocol."""
    if not isinstance(policy, TreeMaintenancePolicy):
        raise WorldError(
            f"maintenance_policy must implement TreeMaintenancePolicy, got {type(policy).__name__}",
            code="invalid_maintenance_policy",
        )
    return policy


def _is_one_off_segment(seg: str) -> bool:
    s = str(seg or "").strip()
    if not s or s == "*":
        return False
    if _PERSISTENT_CHANNEL_SEG.match(s):
        return False
    if evolution._value_has_non_generalizable_literal(s):
        return True
    if _EPHEMERAL_SEG_DIGITS.match(s):
        return True
    if _EPHEMERAL_SEG_PREFIX_HEX.match(s):
        return True
    if _EPHEMERAL_SEG_PREFIX_NUM.match(s):
        return True
    if _EPHEMERAL_SEG_LONG_HEX.search(s):
        return True
    return False


def _path_has_one_off_segment(path: str) -> bool:
    parts = [p for p in str(path or "").split("/") if p]
    return any(_is_one_off_segment(seg) for seg in parts)


def _generalize_world_path(path: str) -> tuple[str, bool] | None:
    """Generalize a world object path into `(pattern_or_path, is_wildcard)`.

    Returns None when the path is internal (`/Agent*`), a top-level capability container
    (`/App/<capability>` at depth <= 2), or cannot be generalized safely.
    """
    clean = str(path or "").strip()
    if not clean.startswith("/") or clean == "/" or clean == "/Agent" or clean.startswith("/Agent/"):
        return None
    parts = [p for p in clean.split("/") if p]
    if len(parts) < 3:
        return None

    # Peel trailing one-off instance segments into `<parent>/*`.
    # Require the resulting parent to stay strictly deeper than `/App/<capability>` (len >= 3)
    # so mechanical maintenance never silences an entire capability container like `/App/群聊/*`.
    wildcard = False
    while len(parts) >= 3 and _is_one_off_segment(parts[-1]):
        parts.pop()
        wildcard = True

    if len(parts) < 3:
        return None
    if any(_is_one_off_segment(seg) for seg in parts):
        return None

    base = "/" + "/".join(parts)
    if evolution._value_has_non_generalizable_literal(base):
        return None
    if wildcard:
        return f"{base}/*", True
    return base, False


def _predicate_has_one_off_literal(pred: Any) -> bool:
    if isinstance(pred, Mapping):
        fact_path = pred.get("fact")
        if isinstance(fact_path, str):
            # Inspect embedded path inside local_field.by_path.<path>.<field>
            if fact_path.startswith("local_field.by_path."):
                rest = fact_path[len("local_field.by_path.") :]
                for seg in rest.split("."):
                    if seg.startswith("/") and _path_has_one_off_segment(seg):
                        return True
        for k, v in pred.items():
            if k == "fact":
                continue
            if isinstance(v, str):
                if v.startswith("/"):
                    # Wildcard tail `/*` is allowed; check concrete segments only.
                    if _path_has_one_off_segment(v):
                        return True
                elif _is_one_off_segment(v):
                    return True
            elif _predicate_has_one_off_literal(v):
                return True
        return False
    if isinstance(pred, (list, tuple)):
        return any(_predicate_has_one_off_literal(item) for item in pred)
    return False


def is_generalizable_v2_predicate(pred: Any) -> bool:
    """Validate Format-8 syntax, concrete specificity, and absence of one-off literals."""
    if not isinstance(pred, dict) or not pred:
        return False
    try:
        checked = check_condition(pred)
    except ValueError:
        return False
    if not evolution.has_specific_constraint(checked):
        return False
    if not evolution.validate_generalizable_predicate(checked):
        return False
    if _predicate_has_one_off_literal(checked):
        return False
    return True


def is_safe_readonly_world_program(
    path: str,
    program_name: str,
    args: Mapping[str, Any] | None = None,
) -> tuple[bool, str]:
    """Gate 0 double-lock check for zero-model skill solidification.

    Rejects any action with irreversible effects, side-effect verb tokens, or
    outside `SAFE_READONLY_WORLD_PROGRAMS`.
    """
    norm_path = str(path or "").strip()
    norm_prog = str(program_name or "").strip()
    if not norm_path or not norm_prog:
        return False, "gate0: empty path or program_name"

    do_probe = {"skill": f"{norm_path}:{norm_prog}", "args": dict(args) if isinstance(args, Mapping) else {}}
    blocked, matched = evolution.check_irreversible_effects(do_probe)
    if blocked:
        return False, f"gate0: irreversible effect {', '.join(matched)}"

    lower_prog = norm_prog.lower()
    for tok in _SIDE_EFFECT_PROGRAM_TOKENS:
        if tok in lower_prog:
            return False, f"gate0: side-effect program token {tok!r} in {norm_prog!r}"

    if (norm_path, norm_prog) not in SAFE_READONLY_WORLD_PROGRAMS:
        return False, f"gate0: {norm_path}:{norm_prog} is not in SAFE_READONLY_WORLD_PROGRAMS"

    return True, "ok"


def _args_are_generalizable(args: Any) -> bool:
    if args is None:
        return True
    if not isinstance(args, Mapping):
        return False
    for k, v in args.items():
        key_lower = str(k).strip().lower()
        if key_lower in _STABLE_CHANNEL_ARG_KEYS:
            if not isinstance(v, str) or not v.strip():
                return False
            if evolution._value_has_non_generalizable_literal(v) or _is_one_off_segment(v):
                return False
            continue
        if evolution.is_non_generalizable_kv(str(k), v):
            return False
        if isinstance(v, str) and (v.startswith("/") and _path_has_one_off_segment(v)):
            return False
        if isinstance(v, str) and _is_one_off_segment(v):
            return False
        if isinstance(v, Mapping) and not _args_are_generalizable(v):
            return False
        if isinstance(v, (list, tuple)):
            for item in v:
                if isinstance(item, Mapping) and not _args_are_generalizable(item):
                    return False
                if isinstance(item, str) and (
                    evolution._value_has_non_generalizable_literal(item)
                    or _is_one_off_segment(item)
                ):
                    return False
    return True


def _when_references_dynamics_flip(when: Any) -> bool:
    if not isinstance(when, Mapping):
        return False
    if when.get("fact") == "trigger.kind":
        if when.get("is") == "dynamics_flip":
            return True
        vals = when.get("in")
        if isinstance(vals, (list, tuple)) and "dynamics_flip" in vals:
            return True
    for branch in ("all", "any"):
        subs = when.get(branch)
        if isinstance(subs, (list, tuple)) and any(_when_references_dynamics_flip(s) for s in subs):
            return True
    if isinstance(when.get("not"), Mapping):
        return _when_references_dynamics_flip(when["not"])
    return False


def _is_proactive_wake_node(node: Mapping[str, Any] | None) -> bool:
    if not isinstance(node, Mapping):
        return False
    if str(node.get("parent") or "") == "proactive_dispatch":
        return True
    if _when_references_dynamics_flip(node.get("when")):
        return True
    tags = node.get("tags")
    if isinstance(tags, (list, tuple, set, frozenset)):
        if any(str(t).strip().lower() == "proactive" for t in tags):
            return True
    return False


def extract_generalizable_situation(
    view: Mapping[str, Any],
) -> tuple[str, dict[str, Any], str] | None:
    """Extract `(signature, generalizable_when, path_label)` from a v2 blackboard view.

    Strictly rejects `dynamics_flip` triggers, wildcard/pathless events, internal
    `/Agent` paths, and any predicate failing Format-8 / generalizable / replay gates.
    """
    if not isinstance(view, Mapping):
        return None
    facts = view.get("facts")
    if not isinstance(facts, Mapping):
        return None
    trigger = facts.get("trigger")
    if not isinstance(trigger, Mapping):
        return None
    trig_kind = str(trigger.get("kind") or "").strip()
    if trig_kind != "local_field_changed":
        return None

    local_field = facts.get("local_field")
    if not isinstance(local_field, Mapping):
        return None

    raw_changed = local_field.get("changed_paths")
    if not isinstance(raw_changed, Sequence) or isinstance(raw_changed, (str, bytes)):
        raw_changed = trigger.get("changed_paths")
    if not isinstance(raw_changed, Sequence) or isinstance(raw_changed, (str, bytes)):
        return None

    external_paths = sorted(
        {
            raw_p.strip()
            for raw_p in raw_changed
            if isinstance(raw_p, str)
            and raw_p.strip().startswith("/")
            and raw_p.strip() != "/"
            and raw_p.strip() != "/Agent"
            and not raw_p.strip().startswith("/Agent/")
        }
    )
    if not external_paths:
        return None

    # Keep the deepest (most specific) changed paths; Layer 3 subtree aggregation
    # naturally bubbles updates up to container ancestors such as /App or /App/朋友圈.
    specific_paths = [
        p
        for p in external_paths
        if not any(other != p and other.startswith(p + "/") for other in external_paths)
    ]

    generalized: list[tuple[str, bool]] = []
    seen_targets: set[tuple[str, bool]] = set()
    for raw_p in specific_paths:
        gen = _generalize_world_path(raw_p)
        if gen is not None and gen not in seen_targets:
            seen_targets.add(gen)
            generalized.append(gen)

    if not generalized:
        return None

    generalized.sort()
    clauses: list[dict[str, Any]] = [
        {"fact": "trigger.kind", "is": "local_field_changed"},
    ]
    for target, is_wc in generalized[:2]:
        if is_wc:
            clauses.append({"fact": "local_field.changed_paths", "matches": target})
        else:
            clauses.append({"fact": "local_field.changed_paths", "contains": target})

    when: dict[str, Any] = {"all": clauses}
    if not is_generalizable_v2_predicate(when):
        return None
    ok, _why = evolution.replay_predicate_check(when, positive_examples=[dict(view)])
    if not ok:
        return None

    sig = json.dumps(when, ensure_ascii=False, sort_keys=True)
    primary = generalized[0][0].rstrip("/*").strip("/")
    label = primary.split("/")[-1] if primary else "signal"
    slug_hash = hashlib.sha1(sig.encode("utf-8")).hexdigest()[:6]
    path_label = f"{evolution.sanitize_node_name(label)[:20]}_{slug_hash}"
    return sig, when, path_label


def infer_v2_discriminating_predicate(
    positive_view: Mapping[str, Any],
    counterexample_view: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Derive a minimal generalizable v2 Format-8 predicate `psi` with
    `psi(counterexample_view) == True` and `psi(positive_view) == False`.

    Inspects v2 blackboard facts first (`local_field.by_path.<p>.state`,
    categorical `summary.<k>`, alert/unread/active/changed path sets, and
    generalizable `trigger` scalar fields) before falling back to
    `evolution.infer_discriminating_predicate`.
    """
    pos_d = dict(positive_view) if isinstance(positive_view, Mapping) else {}
    ce_d = dict(counterexample_view) if isinstance(counterexample_view, Mapping) else {}
    pos_facts = pos_d.get("facts") if isinstance(pos_d.get("facts"), Mapping) else {}
    ce_facts = ce_d.get("facts") if isinstance(ce_d.get("facts"), Mapping) else {}
    pos_lf = pos_facts.get("local_field") if isinstance(pos_facts.get("local_field"), Mapping) else {}
    ce_lf = ce_facts.get("local_field") if isinstance(ce_facts.get("local_field"), Mapping) else {}
    pos_by = pos_lf.get("by_path") if isinstance(pos_lf.get("by_path"), Mapping) else {}
    ce_by = ce_lf.get("by_path") if isinstance(ce_lf.get("by_path"), Mapping) else {}

    def _accept(cand: dict[str, Any]) -> dict[str, Any] | None:
        if not is_generalizable_v2_predicate(cand):
            return None
        try:
            checked = check_condition(cand)
        except ValueError:
            return None
        if holds(checked, ce_d) and not holds(checked, pos_d):
            return checked
        return None

    # 1. local_field.by_path.<p>.state difference
    for path in sorted(str(k) for k in ce_by.keys()):
        if not path.startswith("/") or path == "/Agent" or path.startswith("/Agent/"):
            continue
        if _path_has_one_off_segment(path):
            continue
        ce_entry = ce_by.get(path)
        if not isinstance(ce_entry, Mapping):
            continue
        pos_entry = pos_by.get(path) if isinstance(pos_by.get(path), Mapping) else {}
        ce_state = ce_entry.get("state")
        pos_state = pos_entry.get("state")
        if (
            ce_state is not None
            and ce_state != pos_state
            and isinstance(ce_state, (str, int, float, bool))
            and not evolution.is_non_generalizable_kv("state", ce_state)
        ):
            hit = _accept({"fact": f"local_field.by_path.{path}.state", "is": ce_state})
            if hit is not None:
                return hit
            if ce_state == "alert":
                hit = _accept({"fact": "local_field.alert_paths", "contains": path})
                if hit is not None:
                    return hit
            elif ce_state == "unread":
                hit = _accept({"fact": "local_field.unread_paths", "contains": path})
                if hit is not None:
                    return hit

    # 2. local_field.by_path.<p>.summary.<k> categorical scalar difference
    for path in sorted(str(k) for k in ce_by.keys()):
        if not path.startswith("/") or path == "/Agent" or path.startswith("/Agent/"):
            continue
        if _path_has_one_off_segment(path):
            continue
        ce_entry = ce_by.get(path)
        if not isinstance(ce_entry, Mapping):
            continue
        ce_sum = ce_entry.get("summary")
        if not isinstance(ce_sum, Mapping):
            continue
        pos_entry = pos_by.get(path) if isinstance(pos_by.get(path), Mapping) else {}
        pos_sum = pos_entry.get("summary") if isinstance(pos_entry.get("summary"), Mapping) else {}
        for skey in sorted(str(k) for k in ce_sum.keys()):
            low_k = skey.lower()
            if skey.startswith("_") or low_k in _FREE_TEXT_SUMMARY_KEYS:
                continue
            ce_val = ce_sum.get(skey)
            if not isinstance(ce_val, (str, int, float, bool)):
                continue
            if isinstance(ce_val, str) and (len(ce_val) > 32 or " " in ce_val.strip()):
                continue
            if evolution.is_non_generalizable_kv(skey, ce_val):
                continue
            if ce_val != pos_sum.get(skey):
                hit = _accept({"fact": f"local_field.by_path.{path}.summary.{skey}", "is": ce_val})
                if hit is not None:
                    return hit

    # 3. local_field alert/unread/active/changed path set differences
    for list_key in ("alert_paths", "unread_paths", "active_paths", "changed_paths"):
        raw_ce = ce_lf.get(list_key)
        raw_pos = pos_lf.get(list_key)
        if not isinstance(raw_ce, Sequence) or isinstance(raw_ce, (str, bytes)):
            continue
        pos_set = (
            {str(p) for p in raw_pos if isinstance(p, str)}
            if isinstance(raw_pos, Sequence) and not isinstance(raw_pos, (str, bytes))
            else set()
        )
        for path in sorted({str(p) for p in raw_ce if isinstance(p, str)} - pos_set):
            if not path.startswith("/") or path == "/Agent" or path.startswith("/Agent/"):
                continue
            if _path_has_one_off_segment(path):
                continue
            hit = _accept({"fact": f"local_field.{list_key}", "contains": path})
            if hit is not None:
                return hit

    # 4. Generalizable scalar fields in trigger
    pos_trig = pos_facts.get("trigger") if isinstance(pos_facts.get("trigger"), Mapping) else {}
    ce_trig = ce_facts.get("trigger") if isinstance(ce_facts.get("trigger"), Mapping) else {}
    skip_trig_keys = {
        "delta",
        "changed_paths",
        "removed_paths",
        "event_id",
        "timer_id",
        "fire_at",
        "target_at",
        "now",
        "location",
        "location_path",
        *_FREE_TEXT_SUMMARY_KEYS,
    }
    for tkey in sorted(str(k) for k in ce_trig.keys()):
        if tkey.startswith("_") or tkey.lower() in skip_trig_keys:
            continue
        tval = ce_trig.get(tkey)
        if not isinstance(tval, (str, int, float, bool)):
            continue
        if isinstance(tval, str) and (len(tval) > 32 or " " in tval.strip()):
            continue
        if evolution.is_non_generalizable_kv(tkey, tval):
            continue
        if tval != pos_trig.get(tkey):
            hit = _accept({"fact": f"trigger.{tkey}", "is": tval})
            if hit is not None:
                return hit

    # 5. Fallback to legacy event-level discriminating predicate if present
    legacy_psi = evolution.infer_discriminating_predicate(pos_d, ce_d)
    if isinstance(legacy_psi, dict):
        hit = _accept(legacy_psi)
        if hit is not None:
            return hit

    return None


def is_v2_view_covered_by_zero_model_leaf(
    tree_nodes: Sequence[Mapping[str, Any]],
    view: Mapping[str, Any],
    *,
    stop_before_node: str | None = None,
) -> tuple[bool, str]:
    """Pure v2 coverage check using only `reactions.holds` (zero legacy runtime imports).

    Returns `(True, leaf_name)` when an enabled `nothing` or `skill` leaf in the
    dispatch tree already handles `view` before reaching a `wake` leaf.
    """
    view_d = dict(view)
    by_parent: dict[str | None, list[dict[str, Any]]] = {}
    for raw in tree_nodes:
        if not isinstance(raw, Mapping) or not raw.get("name"):
            continue
        node = dict(raw)
        by_parent.setdefault(node.get("parent"), []).append(node)

    def _visit(node: dict[str, Any]) -> tuple[str, str]:
        name = str(node["name"])
        if not bool(node.get("enabled", True)):
            return ("miss", "")
        if stop_before_node and name == stop_before_node:
            return ("wake", name)
        when = node.get("when") or {"always": True}
        if not holds(when, view_d):
            return ("miss", "")
        kind = _infer_kind(node, bool(by_parent.get(name)))
        if kind != "leaf":
            kids = sorted(by_parent.get(name, ()), key=_sort_key)
            if kind == "selector":
                for child in kids:
                    res = _visit(child)
                    if res[0] != "miss":
                        return res
                return ("miss", "")
            for child in kids:
                res = _visit(child)
                if res[0] in ("cover", "wake"):
                    return res
            return ("miss", "")
        do = node.get("do")
        if not isinstance(do, Mapping):
            return ("miss", "")
        if "wake" in do:
            return ("wake", name)
        if "nothing" in do or "skill" in do:
            if name in V2_SEED_NODE_NAMES:
                return ("miss", "")
            return ("cover", name)
        return ("miss", "")

    dispatch_nodes = [n for n in by_parent.get("root", ()) if n.get("name") == "dispatch"]
    for dnode in dispatch_nodes:
        res = _visit(dnode)
        if res[0] == "cover":
            return True, res[1]
    return False, ""


def extract_stored_dynamics_state(adaptation: AdaptationStrategy | None) -> dict[str, Any]:
    """Read stored (non-recovered) empirical node weights from an AdaptationStrategy."""
    if adaptation is None:
        return {}
    dyn_policy = getattr(adaptation, "dynamics", None)
    inner_dyn = getattr(dyn_policy, "dynamics", None)
    if inner_dyn is None:
        return {}
    states = getattr(inner_dyn, "_states", None)
    if not isinstance(states, Mapping):
        return {}
    lock = getattr(inner_dyn, "_lock", None)

    def _snapshot() -> dict[str, Any]:
        out: dict[str, Any] = {}
        for name, st in states.items():
            out[str(name)] = {
                "slow_weight": float(getattr(st, "slow_weight", 1.0)),
                "updated_at": float(getattr(st, "updated_at", 0.0)),
            }
        return {"states": out}

    if lock is not None:
        with lock:
            return _snapshot()
    return _snapshot()


def _unique_node_name(tree: Tree, base: str) -> str:
    clean = evolution.sanitize_node_name(base)
    if tree.node(clean) is None:
        return clean
    idx = 2
    while True:
        suffix = f"_{idx}"
        cand = f"{clean[: max(1, 64 - len(suffix))]}{suffix}"
        if tree.node(cand) is None:
            return cand
        idx += 1


def _compact_view_for_blank_split(view: Mapping[str, Any]) -> dict[str, Any]:
    """Project a blackboard view onto minimal objective signal facts for stateless blank-model split.

    Drops dynamics (which lists all BT node names), clock, quota, oracle, agent_state,
    and raw internal object IDs so the blank prompt contains strictly the target signal facts.
    """
    facts = view.get("facts") if isinstance(view.get("facts"), Mapping) else {}
    trig = facts.get("trigger") if isinstance(facts.get("trigger"), Mapping) else {}
    lf = facts.get("local_field") if isinstance(facts.get("local_field"), Mapping) else {}

    compact_trig: dict[str, Any] = {}
    if trig.get("kind"):
        compact_trig["kind"] = str(trig["kind"])
    if isinstance(trig.get("changed_paths"), list):
        compact_trig["changed_paths"] = list(trig["changed_paths"])

    changed = [str(p) for p in (lf.get("changed_paths") or ()) if isinstance(p, str)]
    raw_by_path = lf.get("by_path") if isinstance(lf.get("by_path"), Mapping) else {}
    focus_paths = set(changed)
    if not focus_paths:
        focus_paths = {
            str(p)
            for p in raw_by_path.keys()
            if isinstance(p, str) and p != "/Agent" and not p.startswith("/Agent/")
        }

    compact_by_path: dict[str, dict[str, Any]] = {}
    for p in sorted(focus_paths):
        entry = raw_by_path.get(p)
        if not isinstance(entry, Mapping):
            continue
        compact_by_path[p] = {
            "kind": entry.get("kind"),
            "state": entry.get("state"),
            "summary": copy.deepcopy(dict(entry["summary"]))
            if isinstance(entry.get("summary"), Mapping)
            else {},
        }

    compact_lf: dict[str, Any] = {
        "changed_paths": changed,
        "unread_paths": [str(p) for p in (lf.get("unread_paths") or ()) if isinstance(p, str)],
        "active_paths": [str(p) for p in (lf.get("active_paths") or ()) if isinstance(p, str)],
        "alert_paths": [str(p) for p in (lf.get("alert_paths") or ()) if isinstance(p, str)],
        "by_path": compact_by_path,
    }
    return {
        "facts": {
            "trigger": compact_trig,
            "local_field": compact_lf,
        }
    }


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)


class NullTreeMaintenancePolicy:
    """Zero-op replaceable TreeMaintenancePolicy for clause 9.5 swap verification."""

    @property
    def name(self) -> str:
        return "null_tree_maintenance"

    def on_decision_settled(
        self,
        *,
        ctx: ExecutionContext,
        tree: Tree,
        view: Mapping[str, Any],
        taken_nodes: Sequence[str],
        woke_oracle: bool,
        wake_node: str | None,
        wake_effective: bool | None,
        executed_calls: Sequence[Mapping[str, Any]],
        now: float,
        adaptation: AdaptationStrategy | None = None,
        world_version: int = 0,
        action_id: str = "",
        blank_model_fn: Callable[[Mapping[str, Any]], ModelOutput] | None = None,
    ) -> MaintenanceReport:
        del ctx, tree, view, taken_nodes, woke_oracle, wake_node, wake_effective
        del executed_calls, now, adaptation, world_version, action_id, blank_model_fn
        return MaintenanceReport(policy=self.name)

    def handle_counterexample_split(
        self,
        *,
        ctx: ExecutionContext,
        tree: Tree,
        leaf_name: str,
        counterexample_view: Mapping[str, Any],
        positive_view: Mapping[str, Any] | None = None,
        now: float = 0.0,
        blank_model_fn: Callable[[Mapping[str, Any]], ModelOutput] | None = None,
    ) -> MaintenanceReport:
        del ctx, tree, leaf_name, counterexample_view, positive_view, now, blank_model_fn
        return MaintenanceReport(policy=self.name)

    def run_maintenance(
        self,
        *,
        ctx: ExecutionContext,
        tree: Tree,
        adaptation: AdaptationStrategy | None = None,
        now: float = 0.0,
    ) -> MaintenanceReport:
        del ctx, tree, adaptation, now
        return MaintenanceReport(policy=self.name)


class MechanicalTreeMaintenancePolicy:
    """Default deterministic, model-independent Behavior Tree self-maintenance policy.

    Implements 4 mechanical evolution operators strictly through `/Agent/行为树`:
      1. Zero-model noise absorption (`nothing` + `wrap`) for repeated redundant wakes.
      2. Zero-model-first counterexample splitting (`evolution.plan_counterexample_split`),
         falling back to a persona-free stateless blank-model JSON call only when
         deterministic predicate inference cannot separate positive and counterexample views.
      3. Zero-model solidification of targeted memory `inject` leaves and Gate-0-safe
         read-only `skill` + `inject` prefetch relays.
      4. Zero-model dead-leaf pruning via `evolution.select_prunable_soft_leaves`.
    """

    def __init__(
        self,
        *,
        noise_repeat_threshold: int = 3,
        solidify_repeat_threshold: int = 2,
        idle_ttl_s: float = 86400.0,
        prune_min_weight: float = 0.25,
        prune_mode: str = "disable",
        auto_prune_interval_s: float | None = 3600.0,
    ) -> None:
        if isinstance(noise_repeat_threshold, bool) or not isinstance(noise_repeat_threshold, int) or noise_repeat_threshold < 1:
            raise WorldError("noise_repeat_threshold must be an integer >= 1", code="invalid_maintenance_policy")
        if isinstance(solidify_repeat_threshold, bool) or not isinstance(solidify_repeat_threshold, int) or solidify_repeat_threshold < 1:
            raise WorldError("solidify_repeat_threshold must be an integer >= 1", code="invalid_maintenance_policy")
        if isinstance(idle_ttl_s, bool) or not isinstance(idle_ttl_s, (int, float)) or not math.isfinite(float(idle_ttl_s)) or float(idle_ttl_s) < 0.0:
            raise WorldError("idle_ttl_s must be finite and >= 0", code="invalid_maintenance_policy")
        if prune_mode not in ("disable", "remove"):
            raise WorldError("prune_mode must be 'disable' or 'remove'", code="invalid_maintenance_policy")

        self.noise_repeat_threshold: int = int(noise_repeat_threshold)
        self.solidify_repeat_threshold: int = int(solidify_repeat_threshold)
        self.idle_ttl_s: float = float(idle_ttl_s)
        self.prune_min_weight: float = float(prune_min_weight)
        self.prune_mode: str = str(prune_mode)
        self.auto_prune_interval_s: float | None = (
            float(auto_prune_interval_s) if auto_prune_interval_s is not None else None
        )

        self._lock = threading.RLock()
        self._settler = EvolutionSettler(default_delay_s=0.0)
        self._episode_seq: int = 0
        self._seen_action_ids: set[str] = set()
        self._redundant_streaks: dict[tuple[str, str], int] = {}
        self._redundant_positive_views: dict[tuple[str, str], dict[str, Any]] = {}
        self._absorbed_leaves: dict[str, dict[str, Any]] = {}
        self._mem_read_counts: dict[tuple[str, str], int] = {}
        self._skill_call_counts: dict[tuple[str, str, str, str], int] = {}
        self._last_prune_at: float | None = None

    @property
    def name(self) -> str:
        return "mechanical_tree_maintenance_v2"

    def absorbed_leaf_info(self, leaf_name: str) -> dict[str, Any] | None:
        """Return recorded metadata (including positive_view) for a mechanically absorbed leaf."""
        with self._lock:
            row = self._absorbed_leaves.get(leaf_name)
            return copy.deepcopy(row) if row is not None else None

    def _context_assembly_has_memory_inject(
        self,
        tree: Tree,
        when: Mapping[str, Any],
        mem_key: str,
    ) -> bool:
        target_sig = _canonical_json(when)
        for node in tree.data.get("nodes", ()):
            if not isinstance(node, Mapping) or not bool(node.get("enabled", True)):
                continue
            if node.get("parent") != "context_assembly":
                continue
            do = node.get("do")
            if not isinstance(do, Mapping) or "inject" not in do:
                continue
            inj = do.get("inject")
            if not isinstance(inj, Mapping):
                continue
            mkeys = inj.get("memory_keys")
            if isinstance(mkeys, list) and mem_key in mkeys:
                if _canonical_json(node.get("when")) == target_sig:
                    return True
        return False

    def _context_assembly_has_skill_relay(
        self,
        tree: Tree,
        when: Mapping[str, Any],
        skill_spec: str,
        args: Mapping[str, Any],
    ) -> bool:
        target_when = _canonical_json(when)
        target_args = _canonical_json(args)
        nodes = list(tree.data.get("nodes", ()))
        seq_parents = {
            str(n["name"])
            for n in nodes
            if isinstance(n, Mapping)
            and bool(n.get("enabled", True))
            and n.get("parent") == "context_assembly"
            and n.get("kind") == "sequence"
            and _canonical_json(n.get("when")) == target_when
        }
        for node in nodes:
            if not isinstance(node, Mapping) or not bool(node.get("enabled", True)):
                continue
            if str(node.get("parent") or "") not in seq_parents:
                continue
            do = node.get("do")
            if not isinstance(do, Mapping) or "skill" not in do:
                continue
            sk = do.get("skill")
            if sk == skill_spec and _canonical_json(do.get("args") or {}) == target_args:
                return True
        return False

    def _try_absorb_noise(
        self,
        *,
        ctx: ExecutionContext,
        tree: Tree,
        view: Mapping[str, Any],
        wake_node: str,
        sig: str,
        general_when: dict[str, Any],
        path_label: str,
        now: float,
    ) -> MaintenanceAction | None:
        wake_obj = tree.node(wake_node)
        if wake_obj is None or _is_proactive_wake_node(wake_obj):
            return None

        key = (wake_node, sig)
        self._redundant_streaks[key] = self._redundant_streaks.get(key, 0) + 1
        self._redundant_positive_views[key] = copy.deepcopy(dict(view))
        if self._redundant_streaks[key] < self.noise_repeat_threshold:
            return None

        covered, cover_leaf = is_v2_view_covered_by_zero_model_leaf(
            list(tree.data.get("nodes", ())),
            view,
            stop_before_node=wake_node,
        )
        if covered:
            self._redundant_streaks[key] = 0
            return MaintenanceAction(
                kind="absorb_noise",
                applied=False,
                target_node=wake_node,
                node_name=cover_leaf,
                reason="already_covered_by_zero_model_leaf",
            )

        router_name = evolution.sanitize_node_name(f"{wake_node}_router")
        related_commits: list[str] = []
        target_parent = str(wake_obj.get("parent") or "")
        try:
            if target_parent != router_name:
                if tree.node(router_name) is None:
                    wrap_res = ctx.call(
                        f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}",
                        "包裹节点",
                        {
                            "target": wake_node,
                            "wrapper_name": router_name,
                            "kind": "selector",
                            "about": f"mechanical router wrapping {wake_node}",
                            "origin": {
                                "by": "mechanical_maintenance",
                                "action": "absorb_noise_wrap",
                                "at": float(now),
                            },
                        },
                    )
                    wrap_sha = str((wrap_res.get("git") or {}).get("head") or "")
                    if wrap_sha:
                        related_commits.append(wrap_sha)
                else:
                    # Existing router node; use wake_node's current parent if already wrapped.
                    router_name = target_parent or router_name

            leaf_name = _unique_node_name(tree, f"mech_silence_{path_label}")
            about = evolution.summarize_leaf_about(general_when, {"nothing": True})
            add_res = ctx.call(
                f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}",
                "添加节点",
                {
                    "name": leaf_name,
                    "parent": router_name,
                    "before": wake_node,
                    "when": copy.deepcopy(general_when),
                    "do": {"nothing": True},
                    "about": about,
                    "origin": {
                        "by": "mechanical_maintenance",
                        "action": "absorb_noise",
                        "at": float(now),
                    },
                },
            )
            add_sha = str((add_res.get("git") or {}).get("head") or "")
            if add_sha:
                related_commits.append(add_sha)
        except WorldError as exc:
            return MaintenanceAction(
                kind="absorb_noise",
                applied=False,
                target_node=wake_node,
                wrapper_name=router_name,
                reason=f"tree_call_failed: {exc}",
            )

        self._absorbed_leaves[leaf_name] = {
            "positive_view": copy.deepcopy(self._redundant_positive_views[key]),
            "created_at": float(now),
            "when": copy.deepcopy(general_when),
            "wake_node": wake_node,
        }
        self._redundant_streaks[key] = 0
        return MaintenanceAction(
            kind="absorb_noise",
            applied=True,
            node_name=leaf_name,
            wrapper_name=router_name,
            target_node=wake_node,
            commit_sha=add_sha,
            related_commits=tuple(related_commits),
            reason="ok",
            details={"when": copy.deepcopy(general_when)},
        )

    def _try_solidify_from_effective_wake(
        self,
        *,
        ctx: ExecutionContext,
        tree: Tree,
        sig: str,
        general_when: dict[str, Any],
        path_label: str,
        executed_calls: Sequence[Mapping[str, Any]],
        now: float,
    ) -> tuple[list[MaintenanceAction], list[str]]:
        actions: list[MaintenanceAction] = []
        skipped: list[str] = []
        seen_mem_keys: set[str] = set()
        seen_skills: set[tuple[str, str, str]] = set()
        before_overview = "inject_world_overview" if tree.node("inject_world_overview") is not None else None

        for call_item in executed_calls:
            if not isinstance(call_item, Mapping):
                continue
            if call_item.get("ok") is False or call_item.get("error") is not None:
                continue
            c_path = str(call_item.get("path") or "").strip()
            c_prog = str(call_item.get("program_name") or "").strip()
            raw_args = call_item.get("args")
            c_args = copy.deepcopy(dict(raw_args)) if isinstance(raw_args, Mapping) else {}
            if not c_path or not c_prog:
                continue

            # 3a. Targeted memory inject solidification
            if c_path == "/Agent/记忆" and c_prog == "读记录":
                mem_key = str(c_args.get("key") or "").strip()
                if (
                    not mem_key
                    or mem_key == "execution_traces"
                    or evolution.is_non_generalizable_kv("key", mem_key)
                    or _is_one_off_segment(mem_key)
                ):
                    skipped.append(f"memory_key_non_generalizable:{mem_key}")
                    continue
                res = call_item.get("result")
                if isinstance(res, Mapping) and res.get("found") is False:
                    continue
                if mem_key in seen_mem_keys:
                    continue
                seen_mem_keys.add(mem_key)

                m_bucket = (sig, mem_key)
                self._mem_read_counts[m_bucket] = self._mem_read_counts.get(m_bucket, 0) + 1
                if self._mem_read_counts[m_bucket] < self.solidify_repeat_threshold:
                    continue
                if self._context_assembly_has_memory_inject(tree, general_when, mem_key):
                    continue

                node_name = _unique_node_name(tree, f"auto_mem_{path_label}_{mem_key}")
                inject_key = evolution.sanitize_node_name(f"auto_mem_{mem_key}")
                add_args: dict[str, Any] = {
                    "name": node_name,
                    "parent": "context_assembly",
                    "when": copy.deepcopy(general_when),
                    "do": {"inject": {"key": inject_key, "memory_keys": [mem_key]}},
                    "about": f"auto inject memory {mem_key} for {path_label}",
                    "origin": {
                        "by": "mechanical_maintenance",
                        "action": "solidify_memory_inject",
                        "at": float(now),
                    },
                }
                if before_overview is not None:
                    add_args["before"] = before_overview
                else:
                    add_args["order"] = 35.0
                try:
                    res_add = ctx.call(f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}", "添加节点", add_args)
                    sha = str((res_add.get("git") or {}).get("head") or "")
                    actions.append(
                        MaintenanceAction(
                            kind="solidify_memory_inject",
                            applied=True,
                            node_name=node_name,
                            commit_sha=sha,
                            related_commits=(sha,) if sha else (),
                            reason="ok",
                            details={"memory_key": mem_key, "inject_key": inject_key},
                        )
                    )
                except WorldError as exc:
                    actions.append(
                        MaintenanceAction(
                            kind="solidify_memory_inject",
                            applied=False,
                            node_name=node_name,
                            reason=f"tree_call_failed: {exc}",
                        )
                    )
                continue

            # 3b. Gate-0-protected safe read-only skill + inject relay solidification
            safe_ok, safe_reason = is_safe_readonly_world_program(c_path, c_prog, c_args)
            if not safe_ok:
                skipped.append(safe_reason)
                continue
            if not _args_are_generalizable(c_args):
                skipped.append(f"skill_args_non_generalizable:{c_path}:{c_prog}")
                continue

            args_sig = _canonical_json(c_args)
            skill_dedup = (c_path, c_prog, args_sig)
            if skill_dedup in seen_skills:
                continue
            seen_skills.add(skill_dedup)

            s_bucket = (sig, c_path, c_prog, args_sig)
            self._skill_call_counts[s_bucket] = self._skill_call_counts.get(s_bucket, 0) + 1
            if self._skill_call_counts[s_bucket] < self.solidify_repeat_threshold:
                continue

            skill_spec = f"{c_path}:{c_prog}"
            if self._context_assembly_has_skill_relay(tree, general_when, skill_spec, c_args):
                continue

            prog_hash = hashlib.sha1(f"{skill_spec}|{args_sig}".encode("utf-8")).hexdigest()[:6]
            seq_name = _unique_node_name(tree, f"auto_seq_{path_label}_{prog_hash}")
            skill_name = _unique_node_name(tree, f"auto_sk_{path_label}_{prog_hash}")
            inject_name = _unique_node_name(tree, f"auto_inj_{skill_name}")
            related: list[str] = []
            try:
                seq_args: dict[str, Any] = {
                    "name": seq_name,
                    "parent": "context_assembly",
                    "kind": "sequence",
                    "when": copy.deepcopy(general_when),
                    "about": f"auto readonly skill relay {skill_spec}",
                    "origin": {
                        "by": "mechanical_maintenance",
                        "action": "solidify_readonly_skill",
                        "at": float(now),
                    },
                }
                if before_overview is not None:
                    seq_args["before"] = before_overview
                else:
                    seq_args["order"] = 35.0
                r_seq = ctx.call(f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}", "添加节点", seq_args)
                s_sha = str((r_seq.get("git") or {}).get("head") or "")
                if s_sha:
                    related.append(s_sha)

                r_sk = ctx.call(
                    f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}",
                    "添加节点",
                    {
                        "name": skill_name,
                        "parent": seq_name,
                        "order": 10.0,
                        "when": {"always": True},
                        "do": {"skill": skill_spec, "args": copy.deepcopy(c_args)},
                        "about": f"auto readonly prefetch {skill_spec}",
                        "origin": {
                            "by": "mechanical_maintenance",
                            "action": "solidify_readonly_skill",
                            "at": float(now),
                        },
                    },
                )
                k_sha = str((r_sk.get("git") or {}).get("head") or "")
                if k_sha:
                    related.append(k_sha)

                inject_key = evolution.sanitize_node_name(f"auto_skill_{skill_name}")
                r_inj = ctx.call(
                    f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}",
                    "添加节点",
                    {
                        "name": inject_name,
                        "parent": seq_name,
                        "order": 20.0,
                        "when": {"always": True},
                        "do": {
                            "inject": {
                                "key": inject_key,
                                "bb_keys": [f"agent_state.skill_results.{skill_name}"],
                            }
                        },
                        "about": f"auto inject result of {skill_name}",
                        "origin": {
                            "by": "mechanical_maintenance",
                            "action": "solidify_readonly_skill",
                            "at": float(now),
                        },
                    },
                )
                i_sha = str((r_inj.get("git") or {}).get("head") or "")
                if i_sha:
                    related.append(i_sha)

                actions.append(
                    MaintenanceAction(
                        kind="solidify_readonly_skill",
                        applied=True,
                        node_name=skill_name,
                        wrapper_name=seq_name,
                        commit_sha=i_sha or k_sha or s_sha,
                        related_commits=tuple(related),
                        reason="ok",
                        details={
                            "skill": skill_spec,
                            "args": copy.deepcopy(c_args),
                            "inject_node": inject_name,
                            "inject_key": inject_key,
                        },
                    )
                )
            except WorldError as exc:
                actions.append(
                    MaintenanceAction(
                        kind="solidify_readonly_skill",
                        applied=False,
                        node_name=skill_name,
                        wrapper_name=seq_name,
                        reason=f"tree_call_failed: {exc}",
                    )
                )

        return actions, skipped

    def _prune_dead_leaves_unlocked(
        self,
        *,
        ctx: ExecutionContext,
        tree: Tree,
        adaptation: AdaptationStrategy | None,
        now: float,
    ) -> list[MaintenanceAction]:
        nodes = list(tree.data.get("nodes", ()))
        raw_stats = getattr(tree, "_stats", None)
        leaf_usage = (
            {str(k): dict(v) for k, v in raw_stats.items() if isinstance(v, Mapping)}
            if isinstance(raw_stats, Mapping)
            else {}
        )
        dyn_state = extract_stored_dynamics_state(adaptation)
        candidates = evolution.select_prunable_soft_leaves(
            nodes,
            dynamics_state=dyn_state,
            leaf_usage=leaf_usage,
            now=float(now),
            idle_ttl_s=self.idle_ttl_s,
            min_weight=self.prune_min_weight,
        )

        actions: list[MaintenanceAction] = []
        for leaf_name in candidates:
            if leaf_name in V2_SEED_NODE_NAMES:
                continue
            node_obj = tree.node(leaf_name)
            if node_obj is None or node_obj.get("invariant") == "hard":
                continue
            try:
                if self.prune_mode == "remove":
                    res = ctx.call(f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}", "移除节点", {"name": leaf_name})
                else:
                    res = ctx.call(
                        f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}",
                        "启停节点",
                        {"name": leaf_name, "enabled": False},
                    )
                sha = str((res.get("git") or {}).get("head") or "")
                actions.append(
                    MaintenanceAction(
                        kind="prune_dead_leaf",
                        applied=True,
                        node_name=leaf_name,
                        commit_sha=sha,
                        related_commits=(sha,) if sha else (),
                        reason="ok",
                        details={"mode": self.prune_mode},
                    )
                )
            except WorldError as exc:
                actions.append(
                    MaintenanceAction(
                        kind="prune_dead_leaf",
                        applied=False,
                        node_name=leaf_name,
                        reason=f"tree_call_failed: {exc}",
                    )
                )
        self._last_prune_at = float(now)
        return actions

    def on_decision_settled(
        self,
        *,
        ctx: ExecutionContext,
        tree: Tree,
        view: Mapping[str, Any],
        taken_nodes: Sequence[str],
        woke_oracle: bool,
        wake_node: str | None,
        wake_effective: bool | None,
        executed_calls: Sequence[Mapping[str, Any]],
        now: float,
        adaptation: AdaptationStrategy | None = None,
        world_version: int = 0,
        action_id: str = "",
        blank_model_fn: Callable[[Mapping[str, Any]], ModelOutput] | None = None,
    ) -> MaintenanceReport:
        del blank_model_fn
        actions: list[MaintenanceAction] = []
        skipped: list[str] = []

        with self._lock:
            if action_id:
                if action_id in self._seen_action_ids:
                    return MaintenanceReport(policy=self.name, skipped=("duplicate_action_id",))
                self._seen_action_ids.add(action_id)
                if len(self._seen_action_ids) > 4096:
                    self._seen_action_ids.clear()

            # Enqueue & claim one-shot episode via EvolutionSettler (zero legacy runtime coupling).
            if woke_oracle:
                self._episode_seq += 1
                verbs = tuple(
                    f"{c.get('path', '')}:{c.get('program_name', '')}"
                    for c in executed_calls
                    if isinstance(c, Mapping)
                )
                pending = PendingWake(
                    episode_id=self._episode_seq,
                    chat=ctx.current_location_path,
                    branch=str(wake_node or ""),
                    trigger_event=copy.deepcopy(dict(view)),
                    verbs=verbs,
                    precursor_nodes=tuple(str(n) for n in taken_nodes),
                    world_version=int(world_version),
                    wake_ts=float(now),
                    deadline_ts=float(now),
                    has_substantive_work=bool(wake_effective),
                    was_silent=not bool(executed_calls),
                    terminal=True,
                )
                self._settler.enqueue(pending)
                claimed = self._settler.collect_due(float(now))
                if not claimed:
                    return MaintenanceReport(policy=self.name, skipped=("episode_not_claimed",))

            sit = extract_generalizable_situation(view)
            if woke_oracle and sit is not None:
                sig, general_when, path_label = sit
                if wake_effective is False and wake_node:
                    act = self._try_absorb_noise(
                        ctx=ctx,
                        tree=tree,
                        view=view,
                        wake_node=wake_node,
                        sig=sig,
                        general_when=general_when,
                        path_label=path_label,
                        now=now,
                    )
                    if act is not None:
                        actions.append(act)
                elif wake_effective is True:
                    if wake_node:
                        self._redundant_streaks[(wake_node, sig)] = 0
                    sol_actions, sol_skipped = self._try_solidify_from_effective_wake(
                        ctx=ctx,
                        tree=tree,
                        sig=sig,
                        general_when=general_when,
                        path_label=path_label,
                        executed_calls=executed_calls,
                        now=now,
                    )
                    actions.extend(sol_actions)
                    skipped.extend(sol_skipped)
            elif woke_oracle and sit is None:
                skipped.append("non_generalizable_or_proactive_situation")

            if (
                self.auto_prune_interval_s is not None
                and (self._last_prune_at is None or (float(now) - self._last_prune_at) >= self.auto_prune_interval_s)
            ):
                if self._last_prune_at is None:
                    self._last_prune_at = float(now)
                else:
                    actions.extend(
                        self._prune_dead_leaves_unlocked(
                            ctx=ctx,
                            tree=tree,
                            adaptation=adaptation,
                            now=now,
                        )
                    )

        return MaintenanceReport(
            policy=self.name,
            actions=tuple(actions),
            skipped=tuple(skipped),
        )

    def handle_counterexample_split(
        self,
        *,
        ctx: ExecutionContext,
        tree: Tree,
        leaf_name: str,
        counterexample_view: Mapping[str, Any],
        positive_view: Mapping[str, Any] | None = None,
        now: float = 0.0,
        blank_model_fn: Callable[[Mapping[str, Any]], ModelOutput] | None = None,
    ) -> MaintenanceReport:
        with self._lock:
            leaf_node = tree.node(leaf_name)
            if leaf_node is None:
                return MaintenanceReport(
                    policy=self.name,
                    actions=(
                        MaintenanceAction(
                            kind="counterexample_split",
                            applied=False,
                            target_node=leaf_name,
                            reason="leaf_not_found",
                        ),
                    ),
                )
            if leaf_node.get("kind") != "leaf" or leaf_node.get("invariant") == "hard":
                return MaintenanceReport(
                    policy=self.name,
                    actions=(
                        MaintenanceAction(
                            kind="counterexample_split",
                            applied=False,
                            target_node=leaf_name,
                            reason="target_not_editable_leaf",
                        ),
                    ),
                )

            pos_v: dict[str, Any] | None = (
                copy.deepcopy(dict(positive_view))
                if isinstance(positive_view, Mapping)
                else None
            )
            if pos_v is None:
                stored = self._absorbed_leaves.get(leaf_name)
                if isinstance(stored, Mapping) and isinstance(stored.get("positive_view"), Mapping):
                    pos_v = copy.deepcopy(dict(stored["positive_view"]))
            if pos_v is None:
                return MaintenanceReport(
                    policy=self.name,
                    actions=(
                        MaintenanceAction(
                            kind="counterexample_split",
                            applied=False,
                            target_node=leaf_name,
                            reason="missing_positive_view",
                        ),
                    ),
                )

            ce_v = copy.deepcopy(dict(counterexample_view))

            # Step 1: 0-model deterministic discriminating predicate inference.
            used_blank = False
            psi = infer_v2_discriminating_predicate(pos_v, ce_v)
            plan = (
                evolution.plan_counterexample_split(
                    copy.deepcopy(leaf_node),
                    pos_v,
                    ce_v,
                    discriminating_when=psi,
                )
                if psi is not None
                else evolution.SplitPlan(False, None, None, None, "no_mechanical_discriminator")
            )
            if plan.ok and not is_generalizable_v2_predicate(plan.discriminating_when):
                plan = evolution.SplitPlan(False, plan.discriminating_when, None, None, "non_generalizable_psi")

            # Step 2: Stateless persona-free blank-model fallback ONLY when Step 1 fails.
            if not plan.ok and blank_model_fn is not None:
                used_blank = True
                prompt = evolution.build_split_counterexample_prompt(
                    copy.deepcopy(leaf_node),
                    _compact_view_for_blank_split(pos_v),
                    _compact_view_for_blank_split(ce_v),
                )
                blank_request = {
                    "mode": "blank_json",
                    "system": evolution.BLANK_MODEL_SYSTEM_PROMPT,
                    "prompt": prompt,
                }
                try:
                    model_out = blank_model_fn(blank_request)
                    raw_text = model_out.text if isinstance(model_out, ModelOutput) else str(model_out or "")
                except WorldError as exc:
                    return MaintenanceReport(
                        policy=self.name,
                        actions=(
                            MaintenanceAction(
                                kind="counterexample_split",
                                applied=False,
                                target_node=leaf_name,
                                blank_model_used=True,
                                reason=f"blank_model_failed: {exc}",
                            ),
                        ),
                    )
                parsed = evolution.extract_json_object(raw_text)
                cand_psi = parsed.get("discriminating_when") if isinstance(parsed, dict) else None
                if not isinstance(cand_psi, dict) or not is_generalizable_v2_predicate(cand_psi):
                    return MaintenanceReport(
                        policy=self.name,
                        actions=(
                            MaintenanceAction(
                                kind="counterexample_split",
                                applied=False,
                                target_node=leaf_name,
                                blank_model_used=True,
                                reason="blank_model_predicate_rejected_non_generalizable",
                                details={"candidate_psi": copy.deepcopy(cand_psi)},
                            ),
                        ),
                    )
                plan = evolution.plan_counterexample_split(
                    copy.deepcopy(leaf_node),
                    pos_v,
                    ce_v,
                    discriminating_when=cand_psi,
                )

            if not plan.ok or plan.keep_when is None or plan.exception_when is None:
                return MaintenanceReport(
                    policy=self.name,
                    actions=(
                        MaintenanceAction(
                            kind="counterexample_split",
                            applied=False,
                            target_node=leaf_name,
                            blank_model_used=used_blank,
                            reason=plan.reason or "split_plan_rejected",
                        ),
                    ),
                )

            # Step 3: Apply verified split strictly via /Agent/行为树 native Git commits.
            wrapper_name = _unique_node_name(tree, f"{leaf_name}_split")
            exc_name = _unique_node_name(tree, f"{leaf_name}_exception")
            related_commits: list[str] = []
            try:
                r_wrap = ctx.call(
                    f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}",
                    "包裹节点",
                    {
                        "target": leaf_name,
                        "wrapper_name": wrapper_name,
                        "kind": "selector",
                        "when": copy.deepcopy(leaf_node["when"]),
                        "about": f"counterexample split wrapper for {leaf_name}",
                        "origin": {
                            "by": "mechanical_maintenance",
                            "action": "counterexample_split_wrap",
                            "at": float(now),
                        },
                    },
                )
                w_sha = str((r_wrap.get("git") or {}).get("head") or "")
                if w_sha:
                    related_commits.append(w_sha)

                r_edit = ctx.call(
                    f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}",
                    "修改节点",
                    {
                        "name": leaf_name,
                        "when": copy.deepcopy(plan.keep_when),
                    },
                )
                e_sha = str((r_edit.get("git") or {}).get("head") or "")
                if e_sha:
                    related_commits.append(e_sha)

                r_add = ctx.call(
                    f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}",
                    "添加节点",
                    {
                        "name": exc_name,
                        "parent": wrapper_name,
                        "before": leaf_name,
                        "when": copy.deepcopy(plan.exception_when),
                        "do": {"wake": True},
                        "about": f"counterexample wake exception for {leaf_name}",
                        "origin": {
                            "by": "mechanical_maintenance",
                            "action": "counterexample_split_exception",
                            "at": float(now),
                        },
                    },
                )
                a_sha = str((r_add.get("git") or {}).get("head") or "")
                if a_sha:
                    related_commits.append(a_sha)
            except WorldError as exc:
                return MaintenanceReport(
                    policy=self.name,
                    actions=(
                        MaintenanceAction(
                            kind="counterexample_split",
                            applied=False,
                            target_node=leaf_name,
                            wrapper_name=wrapper_name,
                            node_name=exc_name,
                            blank_model_used=used_blank,
                            reason=f"tree_call_failed: {exc}",
                        ),
                    ),
                )

            self._absorbed_leaves[leaf_name] = {
                "positive_view": pos_v,
                "created_at": float(now),
                "when": copy.deepcopy(plan.keep_when),
            }
            return MaintenanceReport(
                policy=self.name,
                actions=(
                    MaintenanceAction(
                        kind="counterexample_split",
                        applied=True,
                        node_name=exc_name,
                        wrapper_name=wrapper_name,
                        target_node=leaf_name,
                        commit_sha=a_sha or e_sha or w_sha,
                        related_commits=tuple(related_commits),
                        blank_model_used=used_blank,
                        reason="ok",
                        details={
                            "discriminating_when": copy.deepcopy(plan.discriminating_when),
                            "keep_when": copy.deepcopy(plan.keep_when),
                            "exception_when": copy.deepcopy(plan.exception_when),
                        },
                    ),
                ),
            )

    def run_maintenance(
        self,
        *,
        ctx: ExecutionContext,
        tree: Tree,
        adaptation: AdaptationStrategy | None = None,
        now: float = 0.0,
    ) -> MaintenanceReport:
        with self._lock:
            actions = self._prune_dead_leaves_unlocked(
                ctx=ctx,
                tree=tree,
                adaptation=adaptation,
                now=now,
            )
            return MaintenanceReport(policy=self.name, actions=tuple(actions))
