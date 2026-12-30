"""Pure JSON declarative completion-condition evaluator (Specification Pattern).

Zero code execution, zero `eval`, strictly bounded nesting depth (max 3).
Supports `manual`, `event_match`, `all`, `any`, and `not` clauses with
idempotent `event_id` deduplicated counting across EventBus deliveries.
"""

from __future__ import annotations

import copy
from typing import Any, Mapping

MAX_CONDITION_DEPTH: int = 3
VALID_CONDITION_TYPES: frozenset[str] = frozenset({"manual", "event_match", "all", "any", "not"})
VALID_WHERE_OPS: frozenset[str] = frozenset({"eq", "in", "exists", "gte"})


def _condition_type(spec: Mapping[str, Any]) -> str:
    raw = spec.get("type") if "type" in spec else spec.get("op")
    return str(raw or "").strip().lower()


def validate_condition(spec: Any, *, depth: int = 0) -> None:
    """Validate a declarative JSON condition AST; raises ValueError if malformed or too deep."""
    if spec is None:
        return
    if depth > MAX_CONDITION_DEPTH:
        raise ValueError(f"condition nesting exceeds maximum depth {MAX_CONDITION_DEPTH}")
    if not isinstance(spec, Mapping):
        raise ValueError("condition must be a JSON object or null")
    ctype = _condition_type(spec)
    if ctype not in VALID_CONDITION_TYPES:
        raise ValueError(f"unsupported condition type {ctype!r}; expected one of {sorted(VALID_CONDITION_TYPES)}")

    if ctype == "manual":
        return

    if ctype == "event_match":
        event_name = spec.get("event") if "event" in spec else spec.get("event_type")
        if not isinstance(event_name, str) or not event_name.strip():
            raise ValueError("event_match condition requires a non-empty 'event' string")
        actor = spec.get("actor", "$assignee")
        if actor is not None and not isinstance(actor, str):
            raise ValueError("event_match 'actor' must be a string")
        min_count = spec.get("min_count", 1)
        if not isinstance(min_count, int) or isinstance(min_count, bool) or min_count < 1:
            raise ValueError("event_match 'min_count' must be a positive integer")
        where = spec.get("where")
        if where is not None:
            if not isinstance(where, Mapping):
                raise ValueError("event_match 'where' must be a mapping")
            for k, v in where.items():
                if not isinstance(k, str) or not k.strip():
                    raise ValueError("event_match 'where' keys must be non-empty dotted strings")
                if isinstance(v, Mapping):
                    unknown = set(v.keys()) - VALID_WHERE_OPS
                    if not v or unknown:
                        raise ValueError(f"unsupported where operators: {sorted(unknown)}")
        return

    if ctype in ("all", "any"):
        clauses = spec.get("clauses")
        if not isinstance(clauses, list) or not clauses:
            raise ValueError(f"{ctype!r} condition requires a non-empty 'clauses' list")
        for child in clauses:
            validate_condition(child, depth=depth + 1)
        return

    if ctype == "not":
        clause = spec.get("clause")
        if not isinstance(clause, Mapping):
            raise ValueError("'not' condition requires a 'clause' object")
        validate_condition(clause, depth=depth + 1)


def _resolve_dotted(data: Mapping[str, Any], path: str) -> tuple[bool, Any]:
    cur: Any = data
    for part in str(path).split("."):
        if isinstance(cur, Mapping) and part in cur:
            cur = cur[part]
        else:
            return False, None
    return True, cur


def _match_where_value(found: bool, actual: Any, expected: Any) -> bool:
    if isinstance(expected, Mapping):
        for op, operand in expected.items():
            if op == "eq":
                if not found or actual != operand:
                    return False
            elif op == "in":
                if not found or not isinstance(operand, list) or actual not in operand:
                    return False
            elif op == "exists":
                want = bool(operand)
                is_present = found and actual is not None
                if is_present != want:
                    return False
            elif op == "gte":
                if (
                    not found
                    or not isinstance(actual, (int, float))
                    or isinstance(actual, bool)
                    or not isinstance(operand, (int, float))
                    or isinstance(operand, bool)
                    or actual < operand
                ):
                    return False
            else:
                return False
        return True
    return found and actual == expected


def _matches_event_pattern(event_type: str, pattern: str) -> bool:
    pat = pattern.strip()
    if pat == "*":
        return True
    if pat.endswith(".*"):
        return event_type.startswith(pat[:-1])
    return event_type == pat


def _event_matches_clause(
    spec: Mapping[str, Any],
    event: Mapping[str, Any],
    *,
    assignee_id: str | None,
) -> bool:
    pattern = str(spec.get("event") if "event" in spec else spec.get("event_type") or "").strip()
    ev_type = str(event.get("type") or "").strip()
    if not pattern or not _matches_event_pattern(ev_type, pattern):
        return False

    actor_rule = spec.get("actor", "$assignee")
    ev_actor = str(event.get("actor_id") or "").strip()
    if actor_rule == "$assignee":
        if not assignee_id or ev_actor != str(assignee_id):
            return False
    elif actor_rule == "$any":
        if not ev_actor:
            return False
    elif isinstance(actor_rule, str) and actor_rule.strip():
        if ev_actor != actor_rule.strip():
            return False

    where = spec.get("where")
    if isinstance(where, Mapping):
        for dotted_path, expected in where.items():
            found, actual = _resolve_dotted(event, dotted_path)
            if not _match_where_value(found, actual, expected):
                return False
    return True


def _extract_event_id(event: Mapping[str, Any]) -> str:
    eid = str(event.get("event_id") or "").strip()
    if eid:
        return eid
    return f"seq:{event.get('seq', '')}:{event.get('type', '')}:{event.get('actor_id', '')}"


def evaluate_condition(
    spec: Any,
    event: Mapping[str, Any],
    *,
    assignee_id: str | None = None,
    progress: Mapping[str, Any] | None = None,
) -> tuple[bool, dict[str, Any], bool]:
    """Evaluate a declarative JSON condition against an incoming App event.

    Returns ``(satisfied, updated_progress, changed)``.
    Malformed or overly deep specs safely return ``(False, copy_of_progress, False)``.
    """
    base_progress: dict[str, Any] = copy.deepcopy(dict(progress)) if isinstance(progress, Mapping) else {}
    if spec is None:
        return False, base_progress, False
    try:
        validate_condition(spec, depth=0)
    except ValueError:
        return False, base_progress, False

    clause_map: dict[str, list[str]] = {}
    raw_clauses = base_progress.get("clauses")
    if isinstance(raw_clauses, Mapping):
        for k, v in raw_clauses.items():
            if isinstance(v, list):
                clause_map[str(k)] = [str(item) for item in v if str(item)]
    # Backward/convenience compatibility if caller passed top-level matched_event_ids for a single root clause.
    if "root" not in clause_map and isinstance(base_progress.get("matched_event_ids"), list):
        clause_map["root"] = [str(item) for item in base_progress["matched_event_ids"] if str(item)]

    changed = False

    def _eval_node(node: Mapping[str, Any], key: str, depth: int, *, record_progress: bool) -> bool:
        nonlocal changed
        if depth > MAX_CONDITION_DEPTH:
            return False
        ctype = _condition_type(node)
        if ctype == "manual":
            return False

        if ctype == "event_match":
            min_count = int(node.get("min_count", 1))
            matched_now = _event_matches_clause(node, event, assignee_id=assignee_id)
            if not record_progress:
                return matched_now
            seen = list(clause_map.get(key, ()))
            if matched_now:
                eid = _extract_event_id(event)
                if eid not in seen:
                    seen.append(eid)
                    clause_map[key] = seen
                    changed = True
            return len(seen) >= min_count

        if ctype == "all":
            clauses = node.get("clauses") or []
            results = [
                _eval_node(child, f"{key}.{idx}", depth + 1, record_progress=record_progress)
                for idx, child in enumerate(clauses)
            ]
            return bool(results) and all(results)

        if ctype == "any":
            clauses = node.get("clauses") or []
            results = [
                _eval_node(child, f"{key}.{idx}", depth + 1, record_progress=record_progress)
                for idx, child in enumerate(clauses)
            ]
            return any(results)

        if ctype == "not":
            child = node.get("clause")
            if not isinstance(child, Mapping):
                return False
            # Evaluate negation against the incoming event without mutating persistent match counters.
            return not _eval_node(child, f"{key}.not", depth + 1, record_progress=False)

        return False

    satisfied = _eval_node(spec, "root", 0, record_progress=True)
    all_matched: list[str] = []
    seen_flat: set[str] = set()
    for ids in clause_map.values():
        for eid in ids:
            if eid not in seen_flat:
                seen_flat.add(eid)
                all_matched.append(eid)

    new_progress = {
        "clauses": clause_map,
        "matched_event_ids": all_matched,
    }
    return satisfied, new_progress, changed
