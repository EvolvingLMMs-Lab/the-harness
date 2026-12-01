"""An identity's growing Standard Behavior Tree (T_t, format 6).

Follows standard Behavior Tree semantics (Unreal Engine / BehaviorTree.CPP / ROS 2 Nav2):
  - Uniform three-state return: SUCCESS, FAILURE, RUNNING (plus halt() preemption when a
    higher-priority left branch takes over a RUNNING right branch).
  - Standard control-flow composites:
      selector  (?)  left-to-right exclusive priority; short-circuits on first SUCCESS/RUNNING
                     and halts any previously RUNNING right siblings.
      sequence  (->) left-to-right ordered chain; re-evaluates preconditions every tick;
                     returns first FAILURE/RUNNING, SUCCESS when all children succeed.
      parallel  (=>) evaluates all enabled children in the same tick without short-circuiting;
                     supports simultaneous multi-branch context/principle/skill assembly and
                     non-conflicting multi-channel execution.
  - Standard decorators (optional `decorator` dict on any node):
      inverter, cooldown (seconds), retry (max_attempts), force_success, subtree (target_name).
  - Standard leaves:
      Condition  pure read-only Blackboard predicate (0 LLM cost, 0 side effects) — completely
                 orthogonal to the agent's open action space (no closed fact or action enum).
      Action     skill, inject (working-memory context/principles/skills), wake, stop, remind,
                 or nothing.

All cognitive rhythms (quiet review, consolidation, active idle) are expressed explicitly as
Blackboard conditions right on the tree (visible, disableable, editable) with zero hidden
cognitive timers in the runtime base. Only minimal Core Guardrails (`core=True`) are locked
against deletion or shadowing; the open growth zones (`context_assembly`, `learned_reactive`,
`learned_proactive`) accept arbitrarily deep nested subtrees with zero trial-count bureaucracy."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import fnmatch
import json
import threading
import time
from typing import Any, Callable

from harness.runtime.reactive.tree import Reflexes
from harness.sdk import atomic_write
from .state import read

FORMAT = 7

# Standard Behavior Tree three-state return codes.
SUCCESS = "SUCCESS"
FAILURE = "FAILURE"
RUNNING = "RUNNING"
STATUSES = (SUCCESS, FAILURE, RUNNING)

NODE_KINDS = ("selector", "sequence", "parallel", "leaf")
PARALLEL_POLICIES = ("collect", "all", "any")
ANSWERS = ("skill", "inject", "wake", "stop", "remind", "nothing")
NOTIFY_KINDS = ("approval", "limit", "failed", "login")
SOURCES = ("builtin", "owner", "learned")
EVIDENCE = ("builtin", "owner", "proposed", "own_test", "replayed", "effective")
EVIDENCE_RANK = {"proposed": 0, "own_test": 1, "replayed": 2, "effective": 3}

# Stateless read-only context providers P_ctx (0 token unless assembled by an `inject` leaf).
CONTEXT_PROVIDERS = (
    "wake_envelope",
    "clock",
    "budget",
    "calendar",
    "intentions",
    "places",
    "norms",
    "tree_outline",
    "place_verbs",
    "plan_contract",
)
# Providers restricted by L4 safety boundary when `chat_others == True` (Theorem 3.1 defense-in-depth).
PRIVATE_CONTEXT_PROVIDERS = frozenset({
    "wake_envelope",
    "budget",
    "calendar",
    "intentions",
    "places",
    "norms",
    "tree_outline",
})

# Canonical core facts documented for convenience; Blackboard fact paths are open-ended
# (any dotted path such as `action.name`, `action.args.path`, `idle_seconds`, etc. is valid).
FACTS = (
    "battery",
    "owner_active",
    "working_in",
    "asleep",
    "paused",
    "busy",
    "hour",
    "hours_left_today",
    "daily_budget",
    "own_left_usd",
    "own_budget_ratio",
    "pace_ok",
    "proactive_mode",
    "learning_mode",
    "chat_mode",
    "chat_others",
    "has_pending_work",
    "idle_seconds",
    "chat_quiet_seconds",
    "pending_review",
    "unconsolidated_turns",
    "unconsolidated_memories",
    "since_consolidated",
)

EXTENSION_SLOTS = ("ctx_learned", "context_assembly", "learned_reactive", "learned_proactive")
PROTECTED_EVENTS = frozenset({
    "owner.message",
    "approval.waiting",
    "channel.login_expired",
    "sleep.deferred_ready",
})
PROMOTE_USES, PROMOTE_RATE = 5, 0.8
DEMOTE_USES, DEMOTE_RATE = 3, 0.25

_FACT_OPS = frozenset({
    "is", "not_is", "in", "not_in", "has", "contains", "matches",
    "below", "lte", "above", "gte", "exists",
})

# Minimal Complete Seed Behavior Tree (T_0, Format 7):
#   - Plane ② `context_assembly` (Parallel[collect]): explicit tree-driven context assembly across
#     ALL entries & actions (`ctx_private` Core gate -> editable `ctx_autonomous_wake`,
#     `ctx_owner_private`, `ctx_plan_mode`; `ctx_shared_space` Core gate; `ctx_learned` open slot).
#   - Planes ①③④ `control_root` (top-level Selector): Tier 1 Core Guardrails, Tier 2 Owner Direct
#     & `learned_reactive`, Tier 3 `awake_own` (sleep cut-set, learning_evolution, proactive_act,
#     practice_due).
BUILTIN = (
    # --- Plane ②: Situated Context Assembly (Parallel[collect], 0 LLM) ---
    {
        "name": "context_assembly",
        "under": None,
        "kind": "parallel",
        "policy": "collect",
        "core": True,
        "about": "situated context assembly across all cognitive entries & open actions (parallel merge)",
        "when": {"always": True},
        "do": None,
    },
    {
        "name": "ctx_private",
        "under": "context_assembly",
        "kind": "parallel",
        "policy": "collect",
        "core": True,
        "about": "private domain structural gate (chat_others == false)",
        "when": {"fact": "chat_others", "is": False},
        "do": None,
    },
    {
        "name": "ctx_autonomous_wake",
        "under": "ctx_private",
        "kind": "leaf",
        "core": False,
        "editable": True,
        "about": "autonomous wake -> assemble wake envelope, clock, budget, calendar, intentions, places, norms & tree",
        "when": {"action": "wake"},
        "do": {"inject": {"providers": [
            "wake_envelope",
            "clock",
            "budget",
            "calendar",
            "intentions",
            "places",
            "norms",
            "tree_outline",
        ]}},
    },
    {
        "name": "ctx_owner_private",
        "under": "ctx_private",
        "kind": "leaf",
        "core": False,
        "editable": True,
        "about": "private owner turn -> lightweight places, norms & tree (zero budget/calendar clutter)",
        "when": {"action": "respond"},
        "do": {"inject": {"providers": ["places", "norms", "tree_outline"]}},
    },
    {
        "name": "ctx_plan_mode",
        "under": "ctx_private",
        "kind": "leaf",
        "core": False,
        "editable": True,
        "about": "plan mode -> assemble read-only plan contract",
        "when": {"fact": "chat_mode", "is": "plan"},
        "do": {"inject": {"providers": ["plan_contract"]}},
    },
    {
        "name": "ctx_shared_space",
        "under": "context_assembly",
        "kind": "leaf",
        "core": True,
        "about": "shared multi-participant space -> place verbs only (zero private slices)",
        "when": {"fact": "chat_others", "is": True},
        "do": {"inject": {"providers": ["place_verbs"]}},
    },
    {
        "name": "ctx_learned",
        "under": "context_assembly",
        "kind": "parallel",
        "policy": "collect",
        "core": True,
        "slot": True,
        "about": "open micro-prompts, habits, principles & skill assembly growth zone",
        "when": {"always": True},
        "do": None,
    },
    # --- Tier 1: Core Guardrails (0 LLM; active even when asleep; cannot be deleted or shadowed) ---
    {
        "name": "desktop_yield",
        "under": None,
        "kind": "leaf",
        "core": True,
        "about": "owner active on desktop -> halt desktop work immediately",
        "when": {"all": [
            {"fact": "working_in", "has": "desktop"},
            {"fact": "owner_active", "is": True},
        ]},
        "do": {"stop": {"place_kind": "desktop"}},
    },
    {
        "name": "approval_waiting",
        "under": None,
        "kind": "leaf",
        "core": True,
        "about": "needs approval -> remind the owner",
        "when": {"event": "approval.waiting"},
        "do": {"remind": "An action waits for your approval", "notify": "approval"},
    },
    {
        "name": "channel_login_expired",
        "under": None,
        "kind": "leaf",
        "core": True,
        "about": "channel login expired -> remind the owner",
        "when": {"event": "channel.login_expired"},
        "do": {"remind": "A channel login expired", "notify": "login"},
    },
    {
        "name": "sleep_notice",
        "under": None,
        "kind": "leaf",
        "core": True,
        "about": "own budget exhausted -> notify the owner on entering asleep",
        "when": {"fact": "asleep", "is": True},
        "do": {
            "remind": "Own budget reached; asleep until budget replenishes (still answering you)",
            "notify": "limit",
        },
    },
    # --- Tier 2: Owner Direct Channel & Open Passive Reflex Growth Zone ---
    {
        "name": "owner_message",
        "under": None,
        "kind": "leaf",
        "core": True,
        "about": "direct message from owner -> owner turn (uses reserve if asleep)",
        "when": {"event": "owner.message"},
        "do": {"wake": {"whose": "owner", "mode": "turn"}},
    },
    {
        "name": "owner_calendar_due",
        "under": None,
        "kind": "leaf",
        "core": True,
        "about": "owner-scheduled calendar entry due -> wake on owner reserve",
        "when": {"event": "calendar.due", "match": {"by": "owner"}},
        "do": {"wake": {"whose": "owner", "mode": "wake"}},
    },
    {
        "name": "learned_reactive",
        "under": None,
        "kind": "selector",
        "core": True,
        "slot": True,
        "about": "open reflex growth zone (hierarchical passive subtrees, 0 LLM)",
        "when": {"not": {"fact": "learning_mode", "is": "off"}},
        "do": None,
    },
    {
        "name": "named",
        "under": None,
        "kind": "leaf",
        "core": True,
        "about": "named or aimed at it -> wake it",
        "when": {"event": "*", "match": {"addressed": True}},
        "do": {"wake": {"whose": "from_event", "mode": "wake"}},
    },
    {
        "name": "action_failed",
        "under": None,
        "kind": "leaf",
        "core": True,
        "about": "an action ended failed or unknown -> notify & wake it",
        "when": {"outcome": ["failed", "unknown"]},
        "do": {"wake": {"whose": "from_outcome", "mode": "wake"}, "notify": "failed"},
    },
    # --- Tier 3: Own-Budget Hard Cut-Set (awake_own) with Explicit Blackboard Conditions ---
    {
        "name": "awake_own",
        "under": None,
        "kind": "selector",
        "core": True,
        "about": "awake with own budget remaining (asleep == false)",
        "when": {"fact": "asleep", "is": False},
        "do": None,
    },
    {
        "name": "deferred_wakeup",
        "under": "awake_own",
        "kind": "leaf",
        "core": True,
        "about": "budget replenished with sleep-deferred events -> wake to catch up",
        "when": {"event": "sleep.deferred_ready"},
        "do": {"wake": {"whose": "own", "mode": "wake"}},
    },
    {
        "name": "learning_evolution",
        "under": "awake_own",
        "kind": "selector",
        "core": True,
        "about": "learning & tree evolution active (frozen/off stops all mutation)",
        "when": {"fact": "learning_mode", "in": ["on", "review_first", "replay_always"]},
        "do": None,
    },
    {
        "name": "dreaming",
        "under": "learning_evolution",
        "kind": "leaf",
        "core": False,
        "editable": True,
        "about": "idle with unconsolidated experience -> merge memory, audit tree & skills, write DREAMS.md",
        "when": {"any": [
            {"all": [
                {"fact": "owner_active", "is": False},
                {"event": "learning.consolidate_ready"},
            ]},
            {"all": [
                {"fact": "owner_active", "is": False},
                {"fact": "busy", "is": False},
                {"fact": "dreaming", "is": False},
                {"fact": "idle_seconds", "gte": 300},
                {"fact": "since_consolidated", "gte": 900},
                {"any": [
                    {"fact": "unconsolidated_turns", "gte": 3},
                    {"all": [
                        {"fact": "unconsolidated_turns", "gte": 1},
                        {"fact": "since_consolidated", "gte": 43200},
                    ]},
                    {"fact": "unconsolidated_memories", "gte": 12},
                ]},
            ]},
        ]},
        "do": {"skill": "builtin.dream"},
    },
    {
        "name": "quiet_review",
        "under": "learning_evolution",
        "kind": "leaf",
        "core": False,
        "editable": True,
        "about": "chat quiet after a turn (within pace) -> silent reflection review",
        "when": {"all": [
            {"fact": "pace_ok", "is": True},
            {"any": [
                {"event": "chat.quiet"},
                {"all": [
                    {"fact": "pending_review", "is": True},
                    {"fact": "chat_busy", "is": False},
                    {"fact": "chat_quiet_seconds", "gte": 120},
                ]},
            ]},
        ]},
        "do": {"skill": "builtin.review"},
    },
    {
        "name": "proactive_act",
        "under": "awake_own",
        "kind": "selector",
        "core": True,
        "about": "proactive acting enabled (proactive_mode == on)",
        "when": {"fact": "proactive_mode", "is": "on"},
        "do": None,
    },
    {
        "name": "learned_proactive",
        "under": "proactive_act",
        "kind": "selector",
        "core": True,
        "slot": True,
        "about": "open proactive reflex growth zone (0-LLM skills & triggers unthrottled by pace)",
        "when": {"not": {"fact": "learning_mode", "is": "off"}},
        "do": None,
    },
    {
        "name": "proactive_wakes",
        "under": "proactive_act",
        "kind": "selector",
        "core": True,
        "about": "within hourly own-budget pace (pace_ok == true)",
        "when": {"fact": "pace_ok", "is": True},
        "do": None,
    },
    {
        "name": "agent_calendar_due",
        "under": "proactive_wakes",
        "kind": "leaf",
        "core": True,
        "about": "agent-scheduled calendar block due -> wake on own budget",
        "when": {"event": "calendar.due", "match": {"by": "agent"}},
        "do": {"wake": {"whose": "own", "mode": "wake"}},
    },
    {
        "name": "intention_due",
        "under": "proactive_wakes",
        "kind": "leaf",
        "core": True,
        "about": "saved intention due (time or event) -> wake on own budget",
        "when": {"event": "intention.due"},
        "do": {"wake": {"whose": "own", "mode": "wake"}},
    },
    {
        "name": "unhandled_world",
        "under": "proactive_wakes",
        "kind": "leaf",
        "core": True,
        "editable": True,
        "decorator": {"cooldown": 120},
        "about": "reflex miss on world observation -> escalate to Language Model & grow tree",
        "when": {"event": "*", "match": {"scope": "world"}},
        "do": {"wake": {"whose": "own", "mode": "wake"}},
    },
    {
        "name": "active_idle",
        "under": "proactive_wakes",
        "kind": "leaf",
        "core": False,
        "editable": True,
        "decorator": {"cooldown": 7200},
        "about": "idle with no pending work -> hand open time to Language Model for self-directed goals",
        "when": {"all": [
            {"fact": "busy", "is": False},
            {"fact": "has_pending_work", "is": False},
            {"fact": "idle_seconds", "gte": 1800},
        ]},
        "do": {"wake": {"whose": "own", "mode": "wake"}},
    },
    {
        "name": "practice_due",
        "under": "awake_own",
        "kind": "leaf",
        "core": True,
        "about": "learn_only mode (within pace): practice intention or learning plan due -> wake",
        "when": {"all": [
            {"fact": "proactive_mode", "is": "learn_only"},
            {"fact": "pace_ok", "is": True},
            {"any": [
                {"event": "intention.due", "match": {"kind": "practice"}},
                {"event": "calendar.due", "match": {"by": "agent", "kind": "plan"}},
            ]},
        ]},
        "do": {"wake": {"whose": "own", "mode": "wake"}},
    },
)

# Legacy format-1..5 builtin names mapped to their format-6 equivalents on migration.
_LEGACY_BUILTIN_MAP = {
    "named": "named",
    "failed": "action_failed",
    "approval": "approval_waiting",
    "backlog_piled": "unhandled_world",
    "idle_recheck": "active_idle",
}


def _default_nodes(now=None) -> list[dict]:
    created = time.time() if now is None else now
    rows = []
    for node in BUILTIN:
        row = {
            **deepcopy(node),
            "source": "builtin",
            "evidence": "builtin",
            "enabled": True,
            "uses": 0,
            "done": 0,
            "failed": 0,
            "created": created,
        }
        rows.append(row)
    return rows


def check_decorator(decorator: Any) -> dict | None:
    """Validate optional standard Behavior Tree decorator specification."""
    if decorator is None:
        return None
    if not isinstance(decorator, dict) or not decorator:
        raise ValueError("decorator must be a nonempty object: inverter, cooldown, retry, force_success, or subtree")
    allowed = {"inverter", "cooldown", "retry", "force_success", "subtree"}
    unknown = set(decorator) - allowed
    if unknown:
        raise ValueError(f"unknown decorator key(s): {', '.join(sorted(unknown))}")
    out: dict[str, Any] = {}
    if "inverter" in decorator:
        out["inverter"] = bool(decorator["inverter"])
    if "force_success" in decorator:
        out["force_success"] = bool(decorator["force_success"])
    if "cooldown" in decorator:
        cd = float(decorator["cooldown"])
        if cd < 0:
            raise ValueError("cooldown must be >= 0 seconds")
        out["cooldown"] = cd
    if "retry" in decorator:
        attempts = int(decorator["retry"])
        if attempts < 1 or attempts > 10:
            raise ValueError("retry must be between 1 and 10")
        out["retry"] = attempts
    if "subtree" in decorator:
        target = str(decorator["subtree"] or "").strip()
        if not target:
            raise ValueError("subtree decorator requires a target node name")
        out["subtree"] = target
    return out


def check_condition(condition, depth=0) -> dict:
    """Validate an objective Blackboard/event/outcome/action condition (open-ended, schema-agnostic)."""
    if depth > 12 or not isinstance(condition, dict) or len(condition) == 0:
        raise ValueError("a condition is an object: always, event, outcome, action, fact, all, any or not")
    keys = set(condition)
    if keys == {"always"}:
        return {"always": bool(condition["always"])}
    if keys & {"all", "any"}:
        (name,) = keys & {"all", "any"}
        if keys != {name} or not isinstance(condition[name], list) or not condition[name]:
            raise ValueError(f"{name} is a nonempty list of conditions")
        return {name: [check_condition(part, depth + 1) for part in condition[name]]}
    if "not" in keys:
        if keys != {"not"}:
            raise ValueError("not takes one condition")
        return {"not": check_condition(condition["not"], depth + 1)}
    if "event" in keys:
        if not keys <= {"event", "match", "place"}:
            raise ValueError("an event condition is {event, match?, place?}")
        kinds = condition["event"]
        if not (isinstance(kinds, str) or (isinstance(kinds, list) and kinds and all(isinstance(k, str) for k in kinds))):
            raise ValueError("event is a kind, a list of kinds, or *")
        match = condition.get("match", {})
        if not isinstance(match, dict):
            raise ValueError("match is {field: value}")
        for k, v in match.items():
            if isinstance(v, dict) and not (set(v) <= {"matches", "contains", "in", "not_is", "below", "above", "lte", "gte"}):
                raise ValueError(
                    f"match[{k!r}] must be a scalar, list, or operator dict; "
                    "match looks up keys directly inside event.data (e.g. {'ok': true}, not {'data': {'ok': true}})"
                )
        return dict(condition)
    if "action" in keys:
        if not keys <= {"action", "match", "place"}:
            raise ValueError("an action condition is {action, match?, place?}")
        verbs = condition["action"]
        if not (isinstance(verbs, str) or (isinstance(verbs, list) and verbs and all(isinstance(v, str) for v in verbs))):
            raise ValueError("action is an open verb string, a list of verbs, or *")
        match = condition.get("match", {})
        if not isinstance(match, dict):
            raise ValueError("action.match is {field: value}")
        return dict(condition)
    if "outcome" in keys:
        if not keys <= {"outcome", "verb", "place"}:
            raise ValueError("an outcome condition is {outcome: [ends], verb?, place?}")
        ends = condition["outcome"]
        if not isinstance(ends, list) or not ends or not set(ends) <= {"done", "refused", "failed", "cancelled", "unknown"}:
            raise ValueError("outcome lists ends: done, refused, failed, cancelled, unknown")
        return dict(condition)
    if "fact" in keys:
        path = condition["fact"]
        if not isinstance(path, str) or not path.strip():
            raise ValueError("fact must be a nonempty Blackboard key or dotted path")
        ops = keys - {"fact"}
        if len(ops) != 1 or not ops <= _FACT_OPS:
            raise ValueError(f"a fact condition has one operator from {', '.join(sorted(_FACT_OPS))}")
        if "in" in condition and not isinstance(condition["in"], (list, tuple)):
            raise ValueError("fact `in` requires a list of values")
        if "not_in" in condition and not isinstance(condition["not_in"], (list, tuple)):
            raise ValueError("fact `not_in` requires a list of values")
        return dict(condition)
    raise ValueError("a condition is always, event, outcome, action, fact, all, any or not")


def check_answer(answer):
    """Validate an action leaf answer: skill, inject, wake, stop(+remind), remind, or nothing."""
    if answer is None:
        return None
    if not isinstance(answer, dict) or not answer:
        raise ValueError("an answer is one of: skill, inject, wake, stop, remind, or nothing")
    kinds = set(answer) - {"args", "notify"}
    valid = ({"skill"}, {"inject"}, {"wake"}, {"stop"}, {"stop", "remind"}, {"remind"}, {"nothing"})
    if kinds not in valid or ("args" in answer and kinds != {"skill"}):
        raise ValueError("an answer is one of: skill, inject, wake, stop, remind, or nothing "
                         "(stopping may come with a reminder)")
    if "notify" in answer and answer["notify"] not in NOTIFY_KINDS:
        raise ValueError(f"notify is one of {', '.join(NOTIFY_KINDS)}")
    if "skill" in answer and (not isinstance(answer["skill"], str) or not answer["skill"].strip()):
        raise ValueError("skill names the skill to call")
    if "inject" in answer:
        inj = answer["inject"]
        if isinstance(inj, str):
            if not inj.strip():
                raise ValueError("inject text must be nonempty")
            return {**answer, "inject": {"text": inj.strip()}}
        if isinstance(inj, dict):
            text = str(inj.get("text") or "").strip()
            mem = inj.get("memory") or []
            sk = inj.get("skills") or []
            provs = inj.get("providers") or []
            if not isinstance(mem, list) or not isinstance(sk, list) or not isinstance(provs, list):
                raise ValueError("inject.providers, inject.memory, and inject.skills must be lists of strings")
            cleaned_provs = [str(p).strip() for p in provs if str(p).strip()]
            unknown_provs = [p for p in cleaned_provs if p not in CONTEXT_PROVIDERS]
            if unknown_provs:
                raise ValueError(
                    f"unknown inject provider(s): {', '.join(unknown_provs)} "
                    f"(allowed: {', '.join(CONTEXT_PROVIDERS)})"
                )
            if not text and not mem and not sk and not cleaned_provs:
                raise ValueError("inject must specify providers, text, memory, or skills")
            cleaned = {
                **({"providers": cleaned_provs} if cleaned_provs else {}),
                **({"text": text} if text else {}),
                **({"memory": [str(m).strip() for m in mem if str(m).strip()]} if mem else {}),
                **({"skills": [str(s).strip() for s in sk if str(s).strip()]} if sk else {}),
                **({"id": str(inj["id"]).strip()} if inj.get("id") else {}),
            }
            return {**answer, "inject": cleaned}
        raise ValueError("inject is a string or {providers?, text?, memory?, skills?, id?}")
    if "remind" in answer and not isinstance(answer["remind"], str):
        raise ValueError("remind is the text to remind the owner with")
    if "wake" in answer:
        wake = answer["wake"]
        if isinstance(wake, bool):
            if not wake:
                raise ValueError("wake must be true or {whose, mode?}")
        elif isinstance(wake, dict):
            if wake.get("whose") not in ("owner", "own", "from_event", "from_outcome"):
                raise ValueError("wake.whose is owner, own, from_event or from_outcome")
            if wake.get("mode", "wake") not in ("turn", "wake"):
                raise ValueError("wake.mode is turn or wake")
        else:
            raise ValueError("wake must be true or {whose, mode?}")
    if "stop" in answer:
        stop = answer["stop"]
        if stop is True or stop in ("chat", "all"):
            pass
        elif isinstance(stop, dict) and set(stop) in ({"place_kind"}, {"place"}):
            pass
        else:
            raise ValueError("stop is true, 'chat', 'all', {'place_kind': ...} or {'place': ...}")
    return dict(answer)


def _value(obj: Any, path: str) -> Any:
    """Resolve a flat key or dotted path on nested dicts."""
    if not isinstance(obj, dict):
        return None
    if path in obj:
        return obj[path]
    cur: Any = obj
    for part in path.split("."):
        cur = cur.get(part) if isinstance(cur, dict) else None
    return cur


def _match_value(have: Any, wanted: Any) -> bool:
    if isinstance(wanted, list):
        return have in wanted
    if isinstance(wanted, dict):
        if "matches" in wanted:
            pat = str(wanted["matches"])
            if isinstance(have, (list, tuple, set)):
                return any(fnmatch.fnmatch(str(item), pat) for item in have)
            return have is not None and fnmatch.fnmatch(str(have), pat)
        if "contains" in wanted:
            needle = wanted["contains"]
            if isinstance(have, str):
                return str(needle).lower() in have.lower()
            if isinstance(have, (list, tuple, set)):
                return needle in have
            return False
        if "in" in wanted:
            return have in wanted["in"]
        if "not_is" in wanted:
            return have != wanted["not_is"]
        if have is None:
            return False
        if "below" in wanted:
            return have < wanted["below"]
        if "lte" in wanted:
            return have <= wanted["lte"]
        if "above" in wanted:
            return have > wanted["above"]
        if "gte" in wanted:
            return have >= wanted["gte"]
        return False
    return have == wanted


def holds(condition: dict, view: dict) -> bool:
    """Evaluate a pure read-only Condition against Blackboard `view` ({event?, action?, facts, now})."""
    if "always" in condition:
        return bool(condition["always"])
    if "all" in condition:
        return all(holds(part, view) for part in condition["all"])
    if "any" in condition:
        return any(holds(part, view) for part in condition["any"])
    if "not" in condition:
        return not holds(condition["not"], view)
    event = view.get("event")
    if "event" in condition:
        if not event or event.get("kind") == "asp.outcome":
            return False
        kinds = condition["event"]
        if kinds != "*" and event.get("kind") not in ([kinds] if isinstance(kinds, str) else kinds):
            return False
        if condition.get("place") and event.get("place") != condition["place"]:
            return False
        data = event.get("data") or {}
        for field_name, wanted in (condition.get("match") or {}).items():
            # Host envelope `scope` is strictly trusted and NEVER read from untrusted event data.
            if field_name == "scope":
                have = event.get("scope")
            else:
                have = _value(data, field_name)
                if have is None and field_name in ("addressed", "place", "by", "source"):
                    have = event.get(field_name)
            if not _match_value(have, wanted):
                return False
        return True
    if "action" in condition:
        act = view.get("action")
        if act is None:
            act = (view.get("facts") or {}).get("action")
        if not isinstance(act, dict):
            return False
        verb = act.get("name") or act.get("verb") or ""
        verbs = condition["action"]
        if verbs != "*" and verb not in ([verbs] if isinstance(verbs, str) else verbs):
            return False
        if condition.get("place") and act.get("place") != condition["place"]:
            return False
        args = act.get("args") if isinstance(act.get("args"), dict) else {}
        for field_name, wanted in (condition.get("match") or {}).items():
            have = _value(args, field_name)
            if have is None:
                have = _value(act, field_name)
            if not _match_value(have, wanted):
                return False
        return True
    if "outcome" in condition:
        if not event or event.get("kind") != "asp.outcome" or event.get("end") not in condition["outcome"]:
            return False
        if condition.get("verb") and event.get("verb") != condition["verb"]:
            return False
        return not condition.get("place") or event.get("place") == condition["place"]
    if "fact" in condition:
        facts = view.get("facts") or {}
        path = condition["fact"]
        have = _value(facts, path)
        if have is None and path.startswith("action.") and isinstance(view.get("action"), dict):
            have = _value(view["action"], path[len("action."):])
        if "exists" in condition:
            return (have is not None) == bool(condition["exists"])
        if "is" in condition:
            return have == condition["is"]
        if "not_is" in condition:
            return have != condition["not_is"]
        if "in" in condition:
            return have in condition["in"]
        if "not_in" in condition:
            return have not in condition["not_in"]
        if "has" in condition:
            return isinstance(have, (list, tuple, set)) and condition["has"] in have
        if "contains" in condition:
            needle = condition["contains"]
            if isinstance(have, str):
                return str(needle).lower() in have.lower()
            if isinstance(have, (list, tuple, set)):
                return needle in have
            return False
        if "matches" in condition:
            pat = str(condition["matches"])
            if isinstance(have, (list, tuple, set)):
                return any(fnmatch.fnmatch(str(item), pat) for item in have)
            return have is not None and fnmatch.fnmatch(str(have), pat)
        if have is None:
            return False
        if "below" in condition:
            return have < condition["below"]
        if "lte" in condition:
            return have <= condition["lte"]
        if "above" in condition:
            return have > condition["above"]
        if "gte" in condition:
            return have >= condition["gte"]
    return False


def is_situation(condition: dict) -> bool:
    """Whether `condition` is a state/situation predicate (not an ephemeral event/outcome)."""
    if "always" in condition:
        return True
    if "all" in condition or "any" in condition:
        return all(is_situation(part) for part in (condition.get("all") or condition.get("any") or ()))
    if "not" in condition:
        return is_situation(condition["not"])
    return "fact" in condition or "action" in condition


def is_event_driven(condition: dict) -> bool:
    """True when `condition` mentions an ephemeral `event` or `outcome`."""
    if "all" in condition or "any" in condition:
        return any(is_event_driven(part) for part in (condition.get("all") or condition.get("any") or ()))
    if "not" in condition:
        return is_event_driven(condition["not"])
    return "event" in condition or "outcome" in condition


def _contains_unconstrained_wildcard(condition: dict) -> bool:
    if "all" in condition:
        return all(_contains_unconstrained_wildcard(p) for p in condition["all"])
    if "any" in condition:
        return any(_contains_unconstrained_wildcard(p) for p in condition["any"])
    if "not" in condition:
        return False
    if "event" in condition:
        if condition["event"] != "*":
            return False
        match = condition.get("match") or {}
        concrete_match = {k: v for k, v in match.items() if k != "scope"}
        return not condition.get("place") and not concrete_match
    return False


def _shadows_named(condition: dict) -> bool:
    if "all" in condition:
        return all(_shadows_named(p) for p in condition["all"])
    if "any" in condition:
        return any(_shadows_named(p) for p in condition["any"])
    if "not" in condition:
        return False
    if "event" in condition and condition["event"] == "*":
        match = condition.get("match") or {}
        return match.get("addressed") is not False and not (condition.get("place") and set(match) - {"scope"})
    return False


def _matches_protected_event(condition: dict) -> bool:
    if "all" in condition or "any" in condition:
        parts = condition.get("all") or condition.get("any")
        return any(_matches_protected_event(p) for p in parts)
    if "not" in condition:
        return _matches_protected_event(condition["not"])
    if "event" in condition:
        ev = condition["event"]
        kinds = [ev] if isinstance(ev, str) else ev
        return bool(set(kinds) & PROTECTED_EVENTS)
    return False


def _infer_kind(node: dict, has_children: bool = False) -> str:
    k = str(node.get("kind") or "").strip().lower()
    if k in NODE_KINDS:
        return k
    if node.get("do") is None or has_children:
        return "selector"
    return "leaf"


@dataclass
class TickResult:
    """Outcome of one canonical Behavior Tree tick over a Blackboard."""

    status: str = FAILURE
    taken: list[dict[str, Any]] = field(default_factory=list)
    contexts: list[dict[str, Any]] = field(default_factory=list)
    halted: list[str] = field(default_factory=list)
    lit_paths: list[list[str]] = field(default_factory=list)

    @property
    def primary(self) -> dict[str, Any] | None:
        return self.taken[0] if self.taken else None


class Tree:
    """One identity's continuously growing Standard Behavior Tree (Format 6)."""

    def __init__(self, identity):
        self.identity = identity
        self.path = identity.directory / "reactions.json"
        self._lock = threading.RLock()
        self._running: set[str] = set()
        self._cooldowns: dict[tuple[str, str], float] = {}
        saved = read(self.path, None)
        if saved is None:
            saved = {"format": FORMAT, "extension_slots": list(EXTENSION_SLOTS), "nodes": _default_nodes()}
            self._save(saved)
        elif int(saved.get("format") or 1) < FORMAT:
            saved = self._migrate(saved)
            self._save(saved)
        self.data = saved
        self.lit: list[str] = []
        self._build()

    def _migrate(self, old: dict) -> dict:
        """Upgrade any format-1..6 tree to format-7 Standard Behavior Tree, preserving owner &
        learned subtrees, re-homing stranded `inject` leaves into `ctx_learned`, and keeping
        enabled/counter state of surviving builtins."""
        defaults = _default_nodes()
        by_name = {n["name"]: n for n in defaults}
        custom = []
        for node in old.get("nodes") or ():
            if not isinstance(node, dict) or not node.get("name"):
                continue
            if node.get("source") == "builtin":
                mapped = _LEGACY_BUILTIN_MAP.get(node["name"], node["name"])
                if mapped and mapped in by_name:
                    by_name[mapped]["enabled"] = bool(node.get("enabled", True))
                    by_name[mapped]["uses"] = int(node.get("uses") or 0)
                    by_name[mapped]["done"] = int(node.get("done") or 0)
                    by_name[mapped]["failed"] = int(node.get("failed") or 0)
                continue
            row = dict(node)
            row.setdefault("failed", 0)
            row.setdefault("core", False)
            row.setdefault("kind", _infer_kind(row))
            if row["name"] in by_name:
                continue
            if (
                isinstance(row.get("do"), dict)
                and "inject" in row["do"]
                and row.get("under") in ("learned_reactive", "learned_proactive", None)
            ):
                row["under"] = "ctx_learned"
            custom.append(row)
        return {"format": FORMAT, "extension_slots": list(EXTENSION_SLOTS), "nodes": defaults + custom}

    def _save(self, data=None) -> None:
        atomic_write(self.path, json.dumps(data or self.data, ensure_ascii=False, indent=2) + "\n")

    def _build(self) -> None:
        """Rebuild fast parent->children index and core Reflexes path lookup."""
        by_name: dict[str, dict] = {}
        children: dict[str | None, list[dict]] = {}
        ordered = self._in_order()
        for node in ordered:
            by_name[node["name"]] = node
            children.setdefault(node.get("under"), []).append(node)
        self._by_name = by_name
        self._children = children

        reflexes = Reflexes(1.0)
        for node in ordered:
            condition = node["when"]
            answer = node.get("do")
            reflexes.set(
                node["name"],
                lambda view, c=condition: holds(c, view),
                (lambda a=answer: a) if answer else None,
                under=node.get("under"),
            )
            if not node.get("enabled", True):
                reflexes.nodes[node["name"]].stopped = True
        self.reflexes = reflexes

    def _in_order(self) -> list[dict]:
        nodes = self.data["nodes"]
        placed: set[str] = set()
        out: list[dict] = []
        while len(out) < len(nodes):
            progressed = False
            for node in nodes:
                if node["name"] not in placed and (node.get("under") is None or node["under"] in placed):
                    out.append(node)
                    placed.add(node["name"])
                    progressed = True
            if not progressed:
                break
        return out

    def path_of(self, name: str) -> list[str]:
        parts: list[str] = []
        seen: set[str] = set()
        cur = self._by_name.get(name)
        while cur is not None and cur["name"] not in seen:
            seen.add(cur["name"])
            parts.append(cur["name"])
            under = cur.get("under")
            cur = self._by_name.get(under) if under is not None else None
        parts.reverse()
        return parts

    def subtree_names(self, root_name: str) -> set[str]:
        out = {root_name}
        stack = [root_name]
        while stack:
            cur = stack.pop()
            for ch in self._children.get(cur, ()):
                if ch["name"] not in out:
                    out.add(ch["name"])
                    stack.append(ch["name"])
        return out

    def node(self, name: str) -> dict | None:
        return self._by_name.get(name) if hasattr(self, "_by_name") else next(
            (n for n in self.data["nodes"] if n["name"] == name), None
        )

    def _halt_subtree(self, name: str, halted: list[str], on_halt: Callable[[str], None] | None = None) -> None:
        for member in self.subtree_names(name):
            if member in self._running:
                self._running.discard(member)
                halted.append(member)
                if on_halt is not None:
                    on_halt(member)

    def mark_running(self, name: str, running: bool = True) -> None:
        """Mark an action leaf as currently RUNNING (or completed/halted)."""
        with self._lock:
            if running:
                self._running.add(name)
            else:
                self._running.discard(name)

    def _cooldown_scope(self, view: dict) -> str:
        ev = view.get("event")
        if isinstance(ev, dict):
            return f"{ev.get('place') or ''}:{ev.get('kind') or ''}"
        act = view.get("action")
        if isinstance(act, dict):
            return f"{act.get('place') or ''}:{act.get('name') or act.get('verb') or ''}"
        return str((view.get("facts") or {}).get("chat") or "global")

    def clear_cooldown(self, node_name: str, scope_key: str | None = None) -> None:
        """Clear runtime cooldown state for `node_name` (optionally scoped to one key)."""
        with self._lock:
            if scope_key is None:
                for k in [k for k in self._cooldowns if k[0] == node_name]:
                    self._cooldowns.pop(k, None)
            else:
                self._cooldowns.pop((node_name, scope_key), None)

    def _eval_node(
        self,
        node: dict,
        view: dict,
        *,
        executor: Callable[[dict, dict], str] | None = None,
        on_halt: Callable[[str], None] | None = None,
        accept: Callable[[dict], bool] | None = None,
        record_use: bool = True,
        taken_out: list[dict[str, Any]],
        contexts_out: list[dict[str, Any]],
        halted_out: list[str],
        lit_out: list[list[str]],
        call_stack: set[str],
    ) -> str:
        name = node["name"]
        if not node.get("enabled", True):
            self._halt_subtree(name, halted_out, on_halt)
            return FAILURE

        dec = node.get("decorator") if isinstance(node.get("decorator"), dict) else {}
        now = float(view.get("now") if view.get("now") is not None else time.time())
        scope_key = self._cooldown_scope(view)

        # Cooldown decorator gate
        if dec.get("cooldown"):
            last_at = self._cooldowns.get((name, scope_key))
            if last_at is not None and (now - last_at) < float(dec["cooldown"]):
                return FAILURE

        # Guard (`when`) condition evaluation
        if not holds(node["when"], view):
            self._halt_subtree(name, halted_out, on_halt)
            status = FAILURE
            if dec.get("inverter"):
                return SUCCESS
            if dec.get("force_success"):
                return SUCCESS
            return status

        # Subtree decorator delegation
        if dec.get("subtree"):
            target_name = str(dec["subtree"])
            target = self._by_name.get(target_name)
            if target is None or target_name in call_stack:
                return FAILURE
            call_stack.add(target_name)
            try:
                status = self._eval_node(
                    target, view, executor=executor, on_halt=on_halt, accept=accept,
                    record_use=record_use, taken_out=taken_out, contexts_out=contexts_out,
                    halted_out=halted_out, lit_out=lit_out, call_stack=call_stack,
                )
            finally:
                call_stack.discard(target_name)
            return self._apply_post_decorators(name, status, dec, now, scope_key)

        kids = self._children.get(name, ())
        kind = _infer_kind(node, has_children=bool(kids))
        max_attempts = int(dec.get("retry") or 1)
        status = FAILURE

        for _attempt in range(max_attempts):
            if kind == "parallel" and kids:
                policy = str(node.get("policy") or "collect").lower()
                child_statuses: list[str] = []
                for ch in kids:
                    st = self._eval_node(
                        ch, view, executor=executor, on_halt=on_halt, accept=accept,
                        record_use=record_use, taken_out=taken_out, contexts_out=contexts_out,
                        halted_out=halted_out, lit_out=lit_out, call_stack=call_stack,
                    )
                    child_statuses.append(st)
                if policy == "all":
                    if FAILURE in child_statuses:
                        status = FAILURE
                    elif RUNNING in child_statuses:
                        status = RUNNING
                    else:
                        status = SUCCESS
                elif policy == "any":
                    if SUCCESS in child_statuses:
                        status = SUCCESS
                    elif RUNNING in child_statuses:
                        status = RUNNING
                    else:
                        status = FAILURE
                else:  # "collect": non-short-circuiting simultaneous evaluation
                    if RUNNING in child_statuses:
                        status = RUNNING
                    elif SUCCESS in child_statuses:
                        status = SUCCESS
                    else:
                        status = FAILURE
            elif kind == "sequence" and kids:
                status = SUCCESS
                for idx, ch in enumerate(kids):
                    st = self._eval_node(
                        ch, view, executor=executor, on_halt=on_halt, accept=accept,
                        record_use=record_use, taken_out=taken_out, contexts_out=contexts_out,
                        halted_out=halted_out, lit_out=lit_out, call_stack=call_stack,
                    )
                    if st != SUCCESS:
                        for rest in kids[idx + 1:]:
                            self._halt_subtree(rest["name"], halted_out, on_halt)
                        status = st
                        break
            elif kind == "selector" and kids:
                status = FAILURE
                for idx, ch in enumerate(kids):
                    st = self._eval_node(
                        ch, view, executor=executor, on_halt=on_halt, accept=accept,
                        record_use=record_use, taken_out=taken_out, contexts_out=contexts_out,
                        halted_out=halted_out, lit_out=lit_out, call_stack=call_stack,
                    )
                    if st in (SUCCESS, RUNNING):
                        # Preempt (halt) any previously RUNNING lower-priority right siblings!
                        for rest in kids[idx + 1:]:
                            self._halt_subtree(rest["name"], halted_out, on_halt)
                        status = st
                        break
                if status == FAILURE and node.get("do") is not None:
                    status = self._exec_leaf(
                        node, view, executor=executor, accept=accept, record_use=record_use,
                        taken_out=taken_out, contexts_out=contexts_out, lit_out=lit_out,
                    )
            else:
                # Leaf node (or empty container with no children)
                if node.get("do") is None:
                    # Pure condition leaf inside a Sequence succeeds; an empty extension slot fails cleanly.
                    parent_node = self._by_name.get(node.get("under")) if node.get("under") else None
                    parent_kind = _infer_kind(parent_node, True) if parent_node else "selector"
                    status = SUCCESS if (parent_kind == "sequence" and not node.get("slot")) else FAILURE
                else:
                    status = self._exec_leaf(
                        node, view, executor=executor, accept=accept, record_use=record_use,
                        taken_out=taken_out, contexts_out=contexts_out, lit_out=lit_out,
                    )

            if status != FAILURE:
                break

        return self._apply_post_decorators(name, status, dec, now, scope_key)

    def _apply_post_decorators(self, name: str, status: str, dec: dict, now: float, scope_key: str) -> str:
        if status in (SUCCESS, RUNNING) and dec.get("cooldown"):
            self._cooldowns[(name, scope_key)] = now
        if dec.get("inverter"):
            if status == SUCCESS:
                status = FAILURE
            elif status == FAILURE:
                status = SUCCESS
        if dec.get("force_success") and status == FAILURE:
            status = SUCCESS
        return status

    def _exec_leaf(
        self,
        node: dict,
        view: dict,
        *,
        executor: Callable[[dict, dict], str] | None,
        accept: Callable[[dict], bool] | None,
        record_use: bool,
        taken_out: list[dict[str, Any]],
        contexts_out: list[dict[str, Any]],
        lit_out: list[list[str]],
    ) -> str:
        if accept is not None and not accept(node):
            return FAILURE
        answer = node.get("do")
        if answer is None:
            return FAILURE
        path = self.path_of(node["name"])
        if "inject" in answer:
            inj = deepcopy(answer["inject"])
            contexts_out.append({
                "node": node["name"],
                "path": path,
                "about": node.get("about"),
                **inj,
            })
            lit_out.append(path)
            if record_use:
                node["uses"] = int(node.get("uses") or 0) + 1
                node["last"] = float(view.get("now") if view.get("now") is not None else time.time())
            return SUCCESS

        status = executor(node, view) if executor is not None else SUCCESS
        if status not in STATUSES:
            status = SUCCESS if status else FAILURE
        if status == RUNNING:
            self._running.add(node["name"])
        else:
            self._running.discard(node["name"])
        if status in (SUCCESS, RUNNING):
            if record_use:
                node["uses"] = int(node.get("uses") or 0) + 1
                node["last"] = float(view.get("now") if view.get("now") is not None else time.time())
                self.lit = list(path)
            taken_out.append({
                "node": node["name"],
                "answer": deepcopy(answer),
                "path": path,
                "about": node.get("about"),
                "rank": self._rank(node["name"]),
                "status": status,
            })
            lit_out.append(path)
        return status

    def tick(
        self,
        view: dict,
        *,
        root_name: str | None = None,
        executor: Callable[[dict, dict], str] | None = None,
        on_halt: Callable[[str], None] | None = None,
        accept: Callable[[dict], bool] | None = None,
        record_use: bool = True,
        include_context: bool = True,
    ) -> TickResult:
        """Canonical Standard Behavior Tree tick over `view` (Blackboard + optional event/action).

        Top-level semantics:
          1. If `root_name` is specified, ticks that subtree directly.
          2. Otherwise runs `context_assembly` (Parallel) when `include_context=True`, AND runs
             the top-level control nodes as a left-to-right Selector with `halt()` preemption.
        """
        with self._lock:
            res = TickResult()
            call_stack: set[str] = set()
            if root_name is not None:
                root = self._by_name.get(root_name)
                if root is None:
                    return res
                res.status = self._eval_node(
                    root, view, executor=executor, on_halt=on_halt, accept=accept,
                    record_use=record_use, taken_out=res.taken, contexts_out=res.contexts,
                    halted_out=res.halted, lit_out=res.lit_paths, call_stack=call_stack,
                )
            else:
                top_nodes = self._children.get(None, ())
                ctx_node = self._by_name.get("context_assembly")
                if include_context and ctx_node is not None and ctx_node.get("enabled", True):
                    self._eval_node(
                        ctx_node, view, executor=executor, on_halt=on_halt, accept=accept,
                        record_use=record_use, taken_out=res.taken, contexts_out=res.contexts,
                        halted_out=res.halted, lit_out=res.lit_paths, call_stack=call_stack,
                    )
                control_nodes = [n for n in top_nodes if n["name"] != "context_assembly"]
                res.status = FAILURE
                for idx, ch in enumerate(control_nodes):
                    st = self._eval_node(
                        ch, view, executor=executor, on_halt=on_halt, accept=accept,
                        record_use=record_use, taken_out=res.taken, contexts_out=res.contexts,
                        halted_out=res.halted, lit_out=res.lit_paths, call_stack=call_stack,
                    )
                    if st in (SUCCESS, RUNNING):
                        for rest in control_nodes[idx + 1:]:
                            self._halt_subtree(rest["name"], res.halted, on_halt)
                        res.status = st
                        break
            if record_use and (res.taken or res.contexts):
                self._save()
            return res

    def assemble_context(self, view: dict) -> dict[str, Any]:
        """Run a zero-LLM tick over `context_assembly` (Parallel merge + Selector overrides) and
        return deterministic, deduplicated providers, texts, memory keys, skill names, and matched nodes."""
        res = self.tick(view, root_name="context_assembly", record_use=False)
        providers: list[str] = []
        texts: list[str] = []
        memories: list[str] = []
        skills: list[str] = []
        matched_nodes: list[str] = []
        seen_prov: set[str] = set()
        seen_text: set[str] = set()
        seen_mem: set[str] = set()
        seen_skill: set[str] = set()
        for item in res.contexts:
            matched_nodes.append(item["node"])
            for p in item.get("providers") or ():
                if p not in seen_prov:
                    seen_prov.add(p)
                    providers.append(p)
            t = str(item.get("text") or "").strip()
            if t and t not in seen_text:
                seen_text.add(t)
                texts.append(t)
            for m in item.get("memory") or ():
                if m not in seen_mem:
                    seen_mem.add(m)
                    memories.append(m)
            for s in item.get("skills") or ():
                if s not in seen_skill:
                    seen_skill.add(s)
                    skills.append(s)
        return {
            "providers": providers,
            "texts": texts,
            "memory": memories,
            "skills": skills,
            "nodes": matched_nodes,
            "items": res.contexts,
        }

    def judge(self, view: dict) -> dict | None:
        """Select the highest-priority event/outcome-driven leaf that takes over on `view`.
        Ensures pure-fact/situation branches (such as `dreaming` or `quiet_review`) never
        steal unrelated incoming world events."""
        no_event = {**view, "event": None}
        res = self.tick(
            view,
            accept=lambda n: not is_situation(n["when"]) and not holds(n["when"], no_event),
            include_context=False,
        )
        return res.primary

    def judge_situations(self, view: dict, held: set) -> list[dict]:
        """Rising-edge evaluation of state/situation leaves (with no event) in tree order.

        Covers guardrails (`desktop_yield`, `sleep_notice`) and explicit Blackboard-driven
        cognitive nodes (`dreaming`, `quiet_review`, `active_idle`), latching while active so
        each continuous situation fires cleanly without busy-looping."""
        with self._lock:
            sit_view = {**view, "event": None}
            now = float(sit_view.get("now") if sit_view.get("now") is not None else time.time())
            scope_key = self._cooldown_scope(sit_view)
            active: list[dict] = []

            def walk(parent: str | None) -> None:
                for node in self._children.get(parent, ()):
                    if node["name"] == "context_assembly":
                        continue
                    if not node.get("enabled", True):
                        continue
                    # Situation pass evaluates state-driven nodes (including nodes whose `when`
                    # has an `any` combining a Blackboard branch with a legacy event branch).
                    if not holds(node["when"], sit_view):
                        continue
                    dec = node.get("decorator") if isinstance(node.get("decorator"), dict) else {}
                    if dec.get("cooldown"):
                        last_at = self._cooldowns.get((node["name"], scope_key))
                        if last_at is not None and (now - last_at) < float(dec["cooldown"]):
                            continue
                    walk(node["name"])
                    ans = node.get("do")
                    if ans is not None and "inject" not in ans:
                        active.append(node)

            walk(None)
            active_names = {n["name"] for n in active}
            newly = [n for n in active if n["name"] not in held]
            held.clear()
            held.update(active_names)
            out: list[dict] = []
            for node in newly:
                dec = node.get("decorator") if isinstance(node.get("decorator"), dict) else {}
                if dec.get("cooldown"):
                    self._cooldowns[(node["name"], scope_key)] = now
                node["uses"] = int(node.get("uses") or 0) + 1
                node["last"] = now
                path = self.path_of(node["name"])
                self.lit = list(path)
                out.append({
                    "node": node["name"],
                    "answer": deepcopy(node.get("do")),
                    "path": path,
                    "about": node.get("about"),
                    "rank": self._rank(node["name"]),
                })
            if out:
                self._save()
            return out

    def judge_situation(self, view: dict, held: set) -> dict | None:
        fired = self.judge_situations(view, held)
        return fired[0] if fired else None

    def _rank(self, name: str) -> list[int]:
        ranks: list[int] = []
        cur = self._by_name.get(name)
        seen: set[str] = set()
        while cur is not None and cur["name"] not in seen:
            seen.add(cur["name"])
            sibs = self._children.get(cur.get("under"), ())
            try:
                ranks.insert(0, [s["name"] for s in sibs].index(cur["name"]))
            except ValueError:
                break
            under = cur.get("under")
            cur = self._by_name.get(under) if under is not None else None
        return ranks

    def counted(self, name: str, done: bool) -> bool:
        """Record execution outcome; auto-demote failing learned nodes (>=3 uses, <25% success)."""
        demoted = False
        with self._lock:
            node = self.node(name)
            if node is None:
                return False
            if done:
                node["done"] = int(node.get("done") or 0) + 1
            else:
                node["failed"] = int(node.get("failed") or 0) + 1
            if node.get("source") == "learned" and node.get("enabled", True):
                total = int(node.get("done") or 0) + int(node.get("failed") or 0)
                if total >= DEMOTE_USES and int(node.get("done") or 0) / total < DEMOTE_RATE:
                    node["enabled"] = False
                    node["evidence"] = "proposed"
                    demoted = True
                    self._build()
            self._save()
        return demoted

    def audit(self) -> dict:
        """Consolidation health audit: promote effective nodes and auto-demote failing ones."""
        promoted, demoted = [], []
        with self._lock:
            changed = False
            for node in self.data["nodes"]:
                if node.get("source") != "learned":
                    continue
                done = int(node.get("done") or 0)
                failed = int(node.get("failed") or 0)
                total = done + failed
                if total >= DEMOTE_USES and done / total < DEMOTE_RATE and node.get("enabled", True):
                    node["enabled"] = False
                    node["evidence"] = "proposed"
                    demoted.append(node["name"])
                    changed = True
                elif (
                    total >= PROMOTE_USES
                    and done / total >= PROMOTE_RATE
                    and node.get("evidence") in ("proposed", "own_test", "replayed")
                ):
                    node["evidence"] = "effective"
                    promoted.append(node["name"])
                    changed = True
            if changed:
                self._save()
                self._build()
        return {"promoted": promoted, "demoted": demoted}

    # Tree Growth & Evolution (Zero Bureaucracy, Core Guardrails Protected).

    def _check_learned_guard(self, under, when, do, *, kind=None, skills=None, places=None) -> None:
        """Protect immutable Core Guardrails while allowing arbitrary-depth hierarchical growth
        inside `context_assembly`, `learned_reactive`, `learned_proactive`, or owner subtrees."""
        if under is None:
            raise ValueError(
                "learned nodes must attach under context_assembly, learned_reactive, "
                "learned_proactive, or an owner situation branch"
            )
        parent = self.node(under)
        if parent is None:
            raise ValueError(f"no node {under!r} to hang it under")
        anc = self.path_of(under)
        in_slot = any(slot in anc for slot in EXTENSION_SLOTS)
        if not in_slot:
            top = self.node(anc[0]) if anc else None
            owner_msg = self.node("owner_message")
            if top is None or top.get("source") != "owner":
                raise ValueError("learned nodes must stay inside context_assembly, learned_reactive, or learned_proactive")
            if owner_msg is not None and self._rank(top["name"]) < self._rank("owner_message"):
                raise ValueError("learned nodes cannot attach above owner_message")
        if _matches_protected_event(when):
            raise ValueError("a learned node cannot intercept protected core events")
        is_container = kind in ("selector", "sequence", "parallel") or (do is None and is_situation(when))
        if not do and not is_container:
            raise ValueError("a learned leaf event rule requires an explicit answer (e.g. {'nothing': True}, {'inject': ...}, {'wake': True}, or {'skill': ...})")
        if _contains_unconstrained_wildcard(when):
            raise ValueError("a learned node cannot use unconstrained wildcard event '*'")
        if "learned_reactive" in anc and _shadows_named(when):
            raise ValueError("a learned_reactive node cannot use wildcard event '*' that shadows 'named'")
        if do and "inject" in do and "context_assembly" not in anc:
            raise ValueError(
                "inject leaves must attach under 'ctx_learned' (or a composite inside 'context_assembly') "
                "so they execute during context assembly"
            )
        if do and "skill" in do:
            sname = do["skill"]
            if sname.startswith("builtin."):
                raise ValueError("a learned node cannot invoke builtin lifecycle skills")
            if skills is not None:
                srow = skills.get(sname)
                if not srow or srow.get("archived"):
                    raise ValueError(f"skill {sname!r} does not exist or is archived")
                # Zero trial-count bureaucracy: any skill that passed objective own_test attaches directly!
                ev_level = srow.get("evidence", "proposed")
                if EVIDENCE_RANK.get(ev_level, 0) < EVIDENCE_RANK["own_test"]:
                    raise ValueError(f"skill {sname!r} has not passed own_test")

    def evolve(
        self,
        *,
        authority: str,
        op: str,
        name: str,
        when=None,
        do=None,
        under=None,
        before=None,
        about=None,
        kind: str | None = None,
        policy: str | None = None,
        decorator: dict | None = None,
        skills=None,
        places=None,
        origin=None,
    ) -> dict:
        """Governed tree evolution supporting arbitrary-depth Standard BT growth
        (selector / sequence / parallel / leaf / decorator / inject / skill)."""
        if authority not in ("owner", "own"):
            raise ValueError("only the owner or the agent's own initiative may evolve the behavior tree")
        if op not in ("add", "edit", "move", "enable", "disable", "remove"):
            raise ValueError(f"unknown tree_evolve op {op!r}")
        with self._lock:
            existing = self.node(name)
            if authority == "own" and existing is not None:
                if existing.get("core"):
                    raise ValueError(f"cannot {op} protected core guardrail node {name!r}")
                if existing.get("source") == "owner":
                    raise ValueError(f"cannot {op} protected owner node {name!r}")
                if existing.get("source") == "builtin" and not existing.get("editable"):
                    raise ValueError(f"cannot {op} protected builtin node {name!r}")
            if op == "add":
                target_under = under
                if authority == "own" and target_under is None:
                    # Inject leaves default to `ctx_learned`; other reflexes default to `learned_reactive`.
                    target_under = "ctx_learned" if (isinstance(do, dict) and "inject" in do) else "learned_reactive"
                checked_when = check_condition(when if when else {"always": True})
                checked_do = check_answer(do)
                checked_dec = check_decorator(decorator)
                if authority == "own":
                    self._check_learned_guard(target_under, checked_when, checked_do, kind=kind, skills=skills, places=places)
                return self.add(
                    name, checked_when, checked_do, under=target_under, before=before,
                    about=about or "", kind=kind, policy=policy, decorator=checked_dec,
                    source="owner" if authority == "owner" else "learned", origin=origin,
                )
            if existing is None:
                raise ValueError(f"no node {name!r}")
            if op == "edit":
                if existing.get("core") and (when is not None or do is not None or kind is not None):
                    raise ValueError("a core guardrail node's condition and action cannot be changed")
                if existing.get("source") == "builtin" and not existing.get("editable") and (when is not None or do is not None):
                    raise ValueError("a built-in reaction's condition and action cannot be changed")
                new_when = check_condition(when) if when is not None else existing["when"]
                new_do = check_answer(do) if do is not None else existing.get("do")
                new_dec = check_decorator(decorator) if decorator is not None else existing.get("decorator")
                if authority == "own" and existing.get("source") == "learned":
                    self._check_learned_guard(
                        existing.get("under"), new_when, new_do,
                        kind=kind or existing.get("kind"), skills=skills, places=places,
                    )
                return self.edit(
                    name, about=about, when=new_when if when is not None else None,
                    do=new_do if do is not None else None, kind=kind, policy=policy,
                    decorator=new_dec if decorator is not None else None,
                )
            if op == "move":
                if existing.get("source") == "builtin":
                    raise ValueError("a built-in reaction cannot be moved")
                if authority == "own":
                    self._check_learned_guard(
                        under, existing["when"], existing.get("do"),
                        kind=existing.get("kind"), skills=skills, places=places,
                    )
                return self.move(name, under=under, before=before)
            if op in ("enable", "disable"):
                if op == "enable" and authority == "own" and existing.get("source") == "learned":
                    self._check_learned_guard(
                        existing.get("under"), existing["when"], existing.get("do"),
                        kind=existing.get("kind"), skills=skills, places=places,
                    )
                return self.enable(name, op == "enable")
            if op == "remove":
                self.remove(name)
                return {"removed": name}
            raise ValueError(f"unknown tree_evolve op {op!r}")

    def add(
        self,
        name: str,
        when,
        do,
        *,
        under=None,
        before=None,
        about: str = "",
        kind: str | None = None,
        policy: str | None = None,
        decorator: dict | None = None,
        source: str = "owner",
        evidence: str | None = None,
        origin=None,
    ) -> dict:
        """Add a standard Behavior Tree node under `under` (None: root), last unless `before`."""
        with self._lock:
            if not isinstance(name, str) or not name.strip() or len(name) > 80:
                raise ValueError("a node's name is 1-80 characters")
            if source not in SOURCES or source == "builtin":
                raise ValueError("a node is added by the owner or learned")
            if self.node(name) is not None:
                raise ValueError(f"a node {name!r} is in the tree already")
            when = check_condition(when if when else {"always": True})
            do = check_answer(do)
            dec = check_decorator(decorator)
            eff_kind = str(kind or ("leaf" if do is not None else "selector")).strip().lower()
            if eff_kind not in NODE_KINDS:
                raise ValueError(f"node kind must be one of {', '.join(NODE_KINDS)}")
            eff_policy = None
            if eff_kind == "parallel":
                eff_policy = str(policy or "collect").strip().lower()
                if eff_policy not in PARALLEL_POLICIES:
                    raise ValueError(f"parallel policy must be one of {', '.join(PARALLEL_POLICIES)}")
            if under is not None:
                parent = self.node(under)
                if parent is None:
                    raise ValueError(f"no node {under!r} to hang it under")
                parent_kind = _infer_kind(parent, bool(self._children.get(under)))
                if parent_kind == "leaf" and not is_situation(parent["when"]):
                    raise ValueError(f"{under!r} is an event leaf; hang children under a situation or composite node")
            row = {
                "name": name,
                "about": about or name,
                "kind": eff_kind,
                **({"policy": eff_policy} if eff_policy else {}),
                **({"decorator": dec} if dec else {}),
                "when": when,
                "do": do,
                "under": under,
                "core": False,
                "source": source,
                "evidence": evidence or ("owner" if source == "owner" else "proposed"),
                "enabled": True,
                "uses": 0,
                "done": 0,
                "failed": 0,
                "created": time.time(),
                **({"origin": origin} if origin else {}),
            }
            nodes = self.data["nodes"]
            if before is not None:
                index = next((i for i, n in enumerate(nodes) if n["name"] == before and n.get("under") == under), None)
                if index is None:
                    raise ValueError(f"before={before!r} names no node at that place")
                nodes.insert(index, row)
            else:
                nodes.append(row)
            self._save()
            self._build()
            return row

    def move(self, name: str, *, under=None, before=None) -> dict:
        with self._lock:
            node = self.node(name)
            if node is None:
                raise ValueError(f"no node {name!r}")
            if node.get("source") == "builtin":
                raise ValueError("a built-in reaction cannot be moved")
            self.data["nodes"].remove(node)
            try:
                if under is not None and (under == name or name in self.path_of(under)):
                    raise ValueError("a node cannot hang under itself")
                if under is not None:
                    parent = self.node(under)
                    if parent is None:
                        raise ValueError(f"no node {under!r}")
                    parent_kind = _infer_kind(parent, bool(self._children.get(under)))
                    if parent_kind == "leaf" and not is_situation(parent["when"]):
                        raise ValueError(f"{under!r} is not a situation or composite node")
                node["under"] = under
                nodes = self.data["nodes"]
                index = next((i for i, n in enumerate(nodes) if n["name"] == before), len(nodes)) if before else len(nodes)
                nodes.insert(index, node)
            except ValueError:
                self.data["nodes"].append(node)
                raise
            self._save()
            self._build()
            return node

    def edit(
        self,
        name: str,
        *,
        about=None,
        when=None,
        do=None,
        kind: str | None = None,
        policy: str | None = None,
        decorator: dict | None = None,
    ) -> dict:
        """Update a node's description, condition, action, composite kind, or decorator."""
        with self._lock:
            node = self.node(name)
            if node is None:
                raise ValueError(f"no node {name!r}")
            if node.get("core") and (when is not None or do is not None or kind is not None):
                raise ValueError("a core guardrail node's condition and action cannot be changed")
            if node.get("source") == "builtin" and not node.get("editable") and (when is not None or do is not None):
                raise ValueError("a built-in reaction's condition and action cannot be changed")
            if about is not None:
                node["about"] = str(about).strip() or node["name"]
            if kind is not None:
                k = str(kind).strip().lower()
                if k not in NODE_KINDS:
                    raise ValueError(f"node kind must be one of {', '.join(NODE_KINDS)}")
                node["kind"] = k
            if policy is not None:
                p = str(policy).strip().lower()
                if p not in PARALLEL_POLICIES:
                    raise ValueError(f"parallel policy must be one of {', '.join(PARALLEL_POLICIES)}")
                node["policy"] = p
            if decorator is not None:
                dec = check_decorator(decorator)
                if dec:
                    node["decorator"] = dec
                else:
                    node.pop("decorator", None)
            if when is not None:
                checked = check_condition(when)
                if any(n.get("under") == name for n in self.data["nodes"]) and _infer_kind(node, True) == "leaf" and not is_situation(checked):
                    raise ValueError(f"{name!r} has nodes under it; its condition must stay a situation or composite")
                node["when"] = checked
            if do is not None:
                node["do"] = check_answer(do)
            self._save()
            self._build()
            return node

    def enable(self, name: str, on: bool = True) -> dict:
        with self._lock:
            node = self.node(name)
            if node is None:
                raise ValueError(f"no node {name!r}")
            node["enabled"] = bool(on)
            self._save()
            self._build()
            return node

    def remove(self, name: str) -> None:
        with self._lock:
            node = self.node(name)
            if node is None:
                raise ValueError(f"no node {name!r}")
            if node["source"] == "builtin":
                raise ValueError("a built-in reaction can be disabled, not deleted")
            gone = self.subtree_names(name)
            if any(self.node(g).get("source") == "builtin" for g in gone if self.node(g)):
                raise ValueError("cannot remove a subtree containing a built-in reaction")
            self.data["nodes"] = [n for n in self.data["nodes"] if n["name"] not in gone]
            self._save()
            self._build()

    def set_evidence(self, name: str, evidence: str) -> None:
        if evidence not in EVIDENCE:
            raise ValueError(f"evidence is one of {', '.join(EVIDENCE)}")
        with self._lock:
            node = self.node(name)
            if node is not None:
                node["evidence"] = evidence
                self._save()

    # Browsing & Introspection.

    def level(self, path=()) -> dict:
        path = [name for name in path if name]
        under = path[-1] if path else None
        if under is not None and self.node(under) is None:
            raise ValueError(f"no node {under!r}")
        rows = []
        for node in self._in_order():
            if node.get("under") != under:
                continue
            below = self.subtree_names(node["name"]) - {node["name"]}
            rows.append({
                "name": node["name"], "about": node.get("about"),
                "kind": _infer_kind(node, bool(below)),
                **({"policy": node["policy"]} if node.get("policy") else {}),
                **({"decorator": node["decorator"]} if node.get("decorator") else {}),
                "when": node["when"], "do": node.get("do"),
                "source": node["source"], "evidence": node.get("evidence"),
                "enabled": node.get("enabled", True),
                "core": bool(node.get("core")), "slot": bool(node.get("slot")),
                "editable": bool(node.get("editable")) or node.get("source") != "builtin",
                "uses": node.get("uses", 0), "done": node.get("done", 0), "failed": node.get("failed", 0),
                "children": len(below), "last": node.get("last"), "lit": node["name"] in self.lit,
                "origin": node.get("origin"),
            })
        return {"path": path, "nodes": rows}

    def full(self) -> dict:
        with self._lock:
            def build(parent: str | None) -> list[dict]:
                out = []
                for node in self._children.get(parent, ()):
                    kids = build(node["name"])
                    out.append({
                        "name": node["name"], "about": node.get("about") or node["name"],
                        "kind": _infer_kind(node, bool(kids)),
                        **({"policy": node["policy"]} if node.get("policy") else {}),
                        **({"decorator": node["decorator"]} if node.get("decorator") else {}),
                        "when": node["when"], "do": node.get("do"), "under": node.get("under"),
                        "core": bool(node.get("core")), "slot": bool(node.get("slot")),
                        "editable": bool(node.get("editable")) or node.get("source") != "builtin",
                        "source": node["source"], "evidence": node.get("evidence"),
                        "enabled": node.get("enabled", True),
                        "uses": node.get("uses", 0), "done": node.get("done", 0), "failed": node.get("failed", 0),
                        "last": node.get("last"), "lit": node["name"] in self.lit,
                        "origin": node.get("origin"),
                        "situation": is_situation(node["when"]) or _infer_kind(node, bool(kids)) in ("selector", "sequence", "parallel"),
                        "children": kids,
                    })
                return out

            return {"format": FORMAT, "nodes": build(None), "lit": list(self.lit)}

    def describe(self, root_name: str | None = None) -> str:
        """Compact tree outline for the model or audit reports (shows composite kind, decorators,
        when condition, and action)."""
        lines = []
        allowed = self.subtree_names(root_name) if root_name else None
        base_depth = (len(self.path_of(root_name)) - 1) if root_name and self.node(root_name) else 0
        for node in self._in_order():
            if allowed is not None and node["name"] not in allowed:
                continue
            depth = max(0, len(self.path_of(node["name"])) - 1 - base_depth)
            kids = self._children.get(node["name"], ())
            kind = _infer_kind(node, bool(kids))
            badge = {"selector": "?", "sequence": "->", "parallel": "=>", "leaf": "•"}.get(kind, "•")
            answer = node.get("do") or {}
            does = next(iter(answer), "—") if answer else ("(growth slot)" if node.get("slot") else f"({kind})")
            dec_txt = f" @{json.dumps(node['decorator'], ensure_ascii=False)}" if node.get("decorator") else ""
            lines.append(
                "  " * depth
                + f"- [{badge}] {node['name']}: {node.get('about')} "
                + f"[{json.dumps(node['when'], ensure_ascii=False)}{dec_txt} → {does}]"
                + ("" if node.get("enabled", True) else " (disabled)")
            )
        return "\n".join(lines)
