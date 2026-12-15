"""World-agnostic per-cluster self-exciting affinity reservoir skill.

Pure Python 3.11 stdlib, 100% read-only (passes L4 `check_read_only_python_source`
and the `stage_entries` loader gate with zero module-level calls or disk writes).
"""

from __future__ import annotations

import math
import re
import time

MAX_TOKENS_PER_FIELD = 32
MAX_TOKEN_CHARS = 120

DEFAULT_WEIGHTS = {
    "scopes": 0.55,
    "refs": 0.45,
    "terms": 0.25,
    "actor": 0.15,
    "coarse_scopes": 0.08,
}

STOPWORDS = {
    "a", "about", "add", "added", "after", "all", "allow", "also", "an", "and",
    "any", "are", "around", "avoid", "before", "between", "both", "branch",
    "build", "can", "change", "changes", "chore", "commit", "doc", "docs",
    "during", "each", "every", "feat", "fix", "fixed", "fixes", "for", "from",
    "had", "handle", "has", "have", "here", "in", "instead", "into", "is",
    "issue", "issues", "it", "its", "just", "keep", "less", "make", "merge",
    "more", "new", "not", "now", "of", "off", "on", "only", "onto", "or",
    "our", "out", "over", "per", "perf", "pr", "prs", "pull", "refactor",
    "remove", "removed", "request", "same", "should", "some", "still", "style",
    "such", "support", "test", "tests", "than", "that", "the", "their", "them",
    "then", "there", "this", "through", "to", "too", "under", "update",
    "updated", "use", "used", "using", "very", "via", "was", "were", "what",
    "when", "where", "which", "while", "whose", "will", "with", "without",
    "your",
}

URGENT_REASONS = {
    "mention",
    "team_mention",
    "security_alert",
    "approval_requested",
}

ELEVATED_REASONS = {
    "review_requested",
    "assign",
}

BODY_BOILERPLATE_STOPWORDS = {
    "summary", "problem", "solves", "related", "discussion", "verification", "evidence",
    "assistance", "authored", "assisted", "reviewed", "verified", "human", "contributor",
    "environment", "locally", "passed", "check", "checks", "regression", "contract",
    "note", "notes", "secrets", "personal", "paths", "private", "logs", "diff",
    "tested", "understand", "changed", "line", "lines", "optional", "starring",
    "repository", "ghost", "harness",
}


def _finite_float(value, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    out = float(value)
    return out if math.isfinite(out) else default


def _clamp(value: float, lo: float, hi: float) -> float:
    return lo if value < lo else (hi if value > hi else value)


def _norm_token(raw) -> str:
    if not isinstance(raw, str):
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            raw = str(raw)
        else:
            return ""
    text = raw.strip()
    if not text:
        return ""
    return text[:MAX_TOKEN_CHARS]


def _add_bounded(bucket: set[str], token: str) -> None:
    if len(bucket) >= MAX_TOKENS_PER_FIELD:
        return
    clean = _norm_token(token)
    if clean:
        bucket.add(clean)


def _add_many_bounded(bucket: set[str], items, *, lower: bool = True) -> None:
    if not isinstance(items, (list, tuple, set)):
        return
    for item in items:
        if len(bucket) >= MAX_TOKENS_PER_FIELD:
            break
        clean = _norm_token(item)
        if clean:
            bucket.add(clean.lower() if lower else clean)


def _norm_path(raw: str) -> str:
    slash = "/".join(raw.strip().split("\\"))
    while slash.startswith("./"):
        slash = slash[2:]
    slash = slash.lstrip("/")
    while "//" in slash:
        slash = "/".join(part for part in slash.split("/") if part)
    return slash[:MAX_TOKEN_CHARS]


def _extract_terms(text: str, bucket: set[str], *, extra_stopwords: set[str] | None = None) -> None:
    if not text or len(bucket) >= MAX_TOKENS_PER_FIELD:
        return
    chunk_re = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{1,40}")
    camel_re = re.compile(r"([a-z0-9])([A-Z])")
    split_re = re.compile(r"[_.\-/]+")
    for chunk in chunk_re.findall(text[:1000]):
        expanded = camel_re.sub(r"\1 \2", chunk)
        for piece in expanded.split():
            for sub in split_re.split(piece):
                tok = sub.lower().strip()
                if len(tok) < 3 or tok.isdigit() or tok in STOPWORDS or (extra_stopwords and tok in extra_stopwords):
                    continue
                _add_bounded(bucket, tok)
                if len(bucket) >= MAX_TOKENS_PER_FIELD:
                    return


def _body_summary_text(body: str) -> str:
    """Return non-boilerplate summary lines from a PR/issue body (up to 600 chars)."""
    skip_headings = ("verification", "testing", "test plan", "checklist", "ai assistance")
    heading_re = re.compile(r"^\s*#{1,6}\s+(.*)$")
    check_re = re.compile(r"^\s*[-*]\s*\[[ xX]\]")
    path_re = re.compile(
        r"(?<![A-Za-z0-9_.-])(?:src|packages|tools|tests|docs|examples|\.github)/[A-Za-z0-9_./-]+\.[A-Za-z0-9]{1,10}\b"
    )
    kept: list[str] = []
    skipping = False
    for raw_line in body[:1000].splitlines():
        hm = heading_re.match(raw_line)
        if hm:
            htitle = hm.group(1).strip().lower()
            skipping = any(htitle.startswith(prefix) for prefix in skip_headings)
            continue
        if skipping or check_re.match(raw_line):
            continue
        cleaned = path_re.sub(" ", raw_line).strip()
        if cleaned:
            kept.append(cleaned)
    return "\n".join(kept)[:600]


def _add_path_scopes(raw_p: str, scopes: set[str], coarse_scopes: set[str]) -> None:
    norm_p = _norm_path(raw_p).lower()
    if not norm_p:
        return
    _add_bounded(scopes, f"path:{norm_p}")
    parts = [p for p in norm_p.split("/") if p]
    if len(parts) >= 3:
        parent = "/".join(parts[:-1])
        _add_bounded(scopes, f"dir:{parent}")
    if len(parts) >= 2 and parts[0] == "packages":
        _add_bounded(coarse_scopes, f"pkg:{parts[0]}/{parts[1]}")
    elif parts:
        _add_bounded(coarse_scopes, f"top:{parts[0]}")


def parse_policy(args: dict | None = None) -> dict:
    """Parse reservoir policy parameters with safe defaults and L4 bounds."""
    cfg = args if isinstance(args, dict) else {}
    initial_s = max(0.0, _finite_float(cfg.get("initial_s"), 600.0))
    bonus_s = max(0.0, _finite_float(cfg.get("bonus_s"), 450.0))
    raw_max_s = cfg.get("max_s")
    if raw_max_s is None:
        max_s = max(1800.0, initial_s)
    else:
        max_s = max(initial_s, _finite_float(raw_max_s, max(1800.0, initial_s)))
    if max_s <= 0.0:
        max_s = 1.0
    raw_max_age = cfg.get("max_age_s")
    if raw_max_age is None:
        max_age_s = max(3600.0, max_s * 1.5)
    else:
        max_age_s = max(initial_s, _finite_float(raw_max_age, max(3600.0, max_s * 1.5)))
    if max_age_s <= 0.0:
        max_age_s = max(1.0, max_s)
    max_load = _finite_float(cfg.get("max_load"), 4.0)
    if max_load <= 0.0:
        max_load = 4.0
    min_affinity = _clamp(_finite_float(cfg.get("min_affinity"), 0.25), 0.01, 1.0)
    weights = dict(DEFAULT_WEIGHTS)
    raw_weights = cfg.get("weights")
    if isinstance(raw_weights, dict):
        for key in DEFAULT_WEIGHTS:
            if key in raw_weights:
                wval = _finite_float(raw_weights[key], weights[key])
                if wval >= 0.0:
                    weights[key] = wval
    return {
        "initial_s": initial_s,
        "bonus_s": bonus_s,
        "max_s": max_s,
        "max_age_s": max_age_s,
        "max_load": max_load,
        "min_affinity": min_affinity,
        "weights": weights,
    }


def extract_event_facets(event: dict) -> dict:
    """Extract bounded world-agnostic affinity facets from a raw observation event."""
    ev = event if isinstance(event, dict) else {}
    kind = str(ev.get("kind") or "")
    data = ev.get("data") if isinstance(ev.get("data"), dict) else {}
    explicit = data.get("facets") if isinstance(data.get("facets"), dict) else {}

    # 1. Entity identity (for same-entity deduplication and coalescing)
    entity = _norm_token(explicit.get("entity"))
    if not entity:
        if kind == "github.notification":
            repo_raw = str(data.get("repo") or "").strip().lower()
            num = data.get("number")
            thread = data.get("thread")
            if repo_raw and num is not None:
                entity = _norm_token(f"gh:{repo_raw}#{num}")
            elif repo_raw and thread:
                entity = _norm_token(f"gh:{repo_raw}:{thread}")
        elif kind == "folder.changed":
            files_raw = data.get("files")
            if isinstance(files_raw, list) and len(files_raw) == 1:
                first = files_raw[0]
                fname = first.get("filename") or first.get("path") if isinstance(first, dict) else first
                if isinstance(fname, str) and fname.strip():
                    place_id = str(ev.get("place") or "").strip()
                    entity = _norm_token(f"file:{place_id}:{_norm_path(fname)}")

    # 2. Actor
    actor = _norm_token(explicit.get("actor")).lower()
    if not actor:
        for key in ("author", "sender", "user", "from", "name"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                actor = _norm_token(val).lower()
                break

    # 3. Fine scopes & coarse scopes
    scopes: set[str] = set()
    coarse_scopes: set[str] = set()
    _add_many_bounded(scopes, explicit.get("scopes"), lower=True)
    _add_many_bounded(coarse_scopes, explicit.get("coarse_scopes"), lower=True)

    files = data.get("files")
    if isinstance(files, list) and files:
        for entry in files:
            raw_p = entry.get("filename") or entry.get("path") if isinstance(entry, dict) else entry
            if not isinstance(raw_p, str) or not raw_p.strip():
                continue
            _add_path_scopes(raw_p, scopes, coarse_scopes)

    title = str(data.get("title") or "")
    body = data.get("body") if isinstance(data.get("body"), str) else ""
    if not (isinstance(files, list) and files):
        path_re = re.compile(
            r"(?<![A-Za-z0-9_.-])(?:src|packages|tools|tests|docs|examples|\.github)/[A-Za-z0-9_./-]+\.[A-Za-z0-9]{1,10}\b"
        )
        for raw_txt in (title, body[:1000]):
            if not raw_txt:
                continue
            for m in path_re.finditer(raw_txt):
                _add_path_scopes(m.group(0), scopes, coarse_scopes)
                if len(scopes) >= MAX_TOKENS_PER_FIELD:
                    break
    cc_re = re.compile(r"^\s*[A-Za-z]+(?:\(([^)]{1,40})\))?!?\s*:")
    cc_match = cc_re.match(title)
    if cc_match and cc_match.group(1):
        for tok in re.split(r"[,/\s]+", cc_match.group(1)):
            clean_tok = tok.strip().lower()
            if clean_tok:
                _add_bounded(coarse_scopes, f"scope:{clean_tok}")

    repo = str(data.get("repo") or "").strip().lower()

    if isinstance(data.get("topic"), str) and data["topic"].strip():
        _add_bounded(scopes, f"topic:{data['topic'].strip().lower()}")
    if data.get("thread_id") is not None and str(data["thread_id"]).strip():
        _add_bounded(scopes, f"thread:{str(data['thread_id']).strip().lower()}")

    # 4. Self IDs & outgoing causal refs
    self_ids: set[str] = set()
    refs: set[str] = set()
    _add_many_bounded(self_ids, explicit.get("self_ids"), lower=True)
    _add_many_bounded(refs, explicit.get("refs"), lower=True)

    num = data.get("number")
    if num is not None and not isinstance(num, bool):
        _add_bounded(self_ids, f"#{num}")
        if repo:
            _add_bounded(self_ids, f"{repo}#{num}")
    for id_key in ("id", "message"):
        id_val = data.get(id_key)
        if id_val is not None and str(id_val).strip():
            _add_bounded(self_ids, f"id:{str(id_val).strip().lower()}")

    reply_to = data.get("reply_to")
    if reply_to is not None and str(reply_to).strip():
        _add_bounded(refs, f"id:{str(reply_to).strip().lower()}")

    ref_re = re.compile(r"(?:([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+))?#(\d+)\b")
    for text_key in ("title", "text", "body"):
        raw_txt = data.get(text_key)
        if not isinstance(raw_txt, str) or not raw_txt:
            continue
        for m in ref_re.finditer(raw_txt[:1000]):
            ref_repo = (m.group(1) or "").lower()
            ref_num = m.group(2)
            short_ref = f"#{ref_num}"
            full_ref = f"{ref_repo}#{ref_num}" if ref_repo else ""
            if short_ref not in self_ids and (not full_ref or full_ref not in self_ids):
                _add_bounded(refs, short_ref)
                if full_ref:
                    _add_bounded(refs, full_ref)
    refs.difference_update(self_ids)

    # 5. Domain terms
    terms: set[str] = set()
    _add_many_bounded(terms, explicit.get("terms"), lower=True)
    if title:
        stripped_title = cc_re.sub("", title, count=1)
        _extract_terms(stripped_title, terms)
    else:
        raw_text = data.get("text")
        if isinstance(raw_text, str) and raw_text:
            _extract_terms(raw_text[:300], terms)
    if body:
        body_summary = _body_summary_text(body)
        if body_summary:
            _extract_terms(body_summary, terms, extra_stopwords=BODY_BOILERPLATE_STOPWORDS)
    labels = data.get("labels")
    if isinstance(labels, list):
        for lbl in labels:
            lbl_name = lbl.get("name") if isinstance(lbl, dict) else lbl
            if isinstance(lbl_name, str):
                _extract_terms(lbl_name, terms)
    head = data.get("head")
    if isinstance(head, str) and head:
        _extract_terms(head, terms)

    # 6. Load & urgency (L4 clamped)
    if "load" in explicit and not isinstance(explicit["load"], bool) and isinstance(explicit["load"], (int, float)):
        load = _finite_float(explicit["load"], 1.0)
    elif data.get("additions") is not None or data.get("deletions") is not None:
        additions = max(0, int(_finite_float(data.get("additions"), 0.0)))
        deletions = max(0, int(_finite_float(data.get("deletions"), 0.0)))
        load = 1.0 + (additions + deletions) / 500.0
    elif isinstance(files, list) and files:
        load = 1.0 + max(0, len(files) - 1) * 0.2
    else:
        load = 1.0
    load = _clamp(load, 0.1, 100.0)

    if "urgency" in explicit and not isinstance(explicit["urgency"], bool) and isinstance(explicit["urgency"], (int, float)):
        urgency = _finite_float(explicit["urgency"], 1.0)
    else:
        reason = str(data.get("reason") or "").strip().lower()
        if reason in URGENT_REASONS or bool(data.get("failed")):
            urgency = 2.0
        elif reason in ELEVATED_REASONS:
            urgency = 1.5
        else:
            urgency = 1.0
    urgency = _clamp(urgency, 0.1, 100.0)

    return {
        "entity": entity or None,
        "actor": actor or None,
        "scopes": scopes,
        "coarse_scopes": coarse_scopes,
        "self_ids": self_ids,
        "refs": refs,
        "terms": terms,
        "load": load,
        "urgency": urgency,
    }


def _merge_facets(facets_list: list[dict]) -> dict:
    base = facets_list[0]
    scopes: set[str] = set()
    coarse_scopes: set[str] = set()
    self_ids: set[str] = set()
    refs: set[str] = set()
    terms: set[str] = set()
    load = 0.0
    urgency = 0.1
    actor = base["actor"]
    entity = base["entity"]
    for f in facets_list:
        for tok in f["scopes"]:
            _add_bounded(scopes, tok)
        for tok in f["coarse_scopes"]:
            _add_bounded(coarse_scopes, tok)
        for tok in f["self_ids"]:
            _add_bounded(self_ids, tok)
        for tok in f["refs"]:
            _add_bounded(refs, tok)
        for tok in f["terms"]:
            _add_bounded(terms, tok)
        if f["load"] > load:
            load = f["load"]
        if f["urgency"] > urgency:
            urgency = f["urgency"]
        if not actor and f["actor"]:
            actor = f["actor"]
    refs.difference_update(self_ids)
    return {
        "entity": entity,
        "actor": actor,
        "scopes": scopes,
        "coarse_scopes": coarse_scopes,
        "self_ids": self_ids,
        "refs": refs,
        "terms": terms,
        "load": load,
        "urgency": urgency,
    }


def event_affinity(a: dict, b: dict, weights: dict | None = None) -> float:
    """Pairwise affinity score in [0.0, 1.0] between two EventFacets dicts."""
    if a["entity"] and b["entity"] and a["entity"] == b["entity"]:
        return 1.0
    w = weights if isinstance(weights, dict) else DEFAULT_WEIGHTS
    direct_ref = bool((a["refs"] & b["self_ids"]) or (b["refs"] & a["self_ids"]))
    shared_ref = bool(a["refs"] & b["refs"])
    refs_score = w["refs"] * (1.0 if direct_ref else (0.85 if shared_ref else 0.0))

    if a["scopes"] and b["scopes"]:
        scopes_dice = (2.0 * len(a["scopes"] & b["scopes"])) / (len(a["scopes"]) + len(b["scopes"]))
    else:
        scopes_dice = 0.0
    scopes_score = w["scopes"] * scopes_dice

    if scopes_score == 0.0 and a["coarse_scopes"] and b["coarse_scopes"] and (a["coarse_scopes"] & b["coarse_scopes"]):
        coarse_score = w["coarse_scopes"]
    else:
        coarse_score = 0.0

    term_ov = len(a["terms"] & b["terms"])
    if term_ov > 0:
        term_sim = min(1.0, (term_ov / math.sqrt(len(a["terms"]) * len(b["terms"]))) * 1.5)
    else:
        term_sim = 0.0
    terms_score = w["terms"] * term_sim

    actor_score = w["actor"] if (a["actor"] and b["actor"] and a["actor"] == b["actor"]) else 0.0
    return min(1.0, refs_score + scopes_score + coarse_score + terms_score + actor_score)


def _cluster_affinity(facets: dict, cluster: dict, weights: dict) -> float:
    if facets["entity"] and facets["entity"] in cluster["entities"]:
        return 1.0
    sims = [event_affinity(facets, mf, weights) for mf in cluster["unique_facets"].values()]
    if not sims:
        return 0.0
    if len(sims) == 1:
        return sims[0]
    return 0.7 * max(sims) + 0.3 * (sum(sims) / len(sims))


def _order_cluster_events(cluster: dict, weights: dict) -> tuple[list[dict], list[int], int]:
    """Order cluster events by causal `refs` first, then greedy Prim max-affinity."""
    grouped: dict[str, dict] = {}
    unit_keys: list[str] = []
    for idx, (ev, f, ts) in enumerate(zip(cluster["events"], cluster["facets"], cluster["times"])):
        ukey = f"ent:{f['entity']}" if f["entity"] else f"idx:{idx}"
        if ukey not in grouped:
            unit_keys.append(ukey)
            grouped[ukey] = {
                "events": [ev],
                "facets_list": [f],
                "first_time": ts,
                "first_idx": idx,
            }
        else:
            grouped[ukey]["events"].append(ev)
            grouped[ukey]["facets_list"].append(f)

    units = []
    for ukey in unit_keys:
        g = grouped[ukey]
        units.append({
            "events": g["events"],
            "facets": _merge_facets(g["facets_list"]),
            "first_time": g["first_time"],
            "first_idx": g["first_idx"],
        })

    n = len(units)
    preds: list[set[int]] = [set() for _ in range(n)]
    for u in range(n):
        for v in range(n):
            if u == v:
                continue
            u_to_v = bool(units[v]["facets"]["refs"] & units[u]["facets"]["self_ids"])
            if not u_to_v:
                continue
            v_to_u = bool(units[u]["facets"]["refs"] & units[v]["facets"]["self_ids"])
            if v_to_u:
                u_key = (units[u]["first_time"], units[u]["first_idx"])
                v_key = (units[v]["first_time"], units[v]["first_idx"])
                if u_key < v_key:
                    preds[v].add(u)
            else:
                preds[v].add(u)

    remaining = set(range(n))
    visited: list[int] = []
    while remaining:
        avail = [i for i in remaining if all(p not in remaining for p in preds[i])]
        if not avail:
            avail = list(remaining)
        if not visited:
            chosen = min(avail, key=lambda i: (units[i]["first_time"], units[i]["first_idx"]))
        else:
            prev_f = units[visited[-1]]["facets"]
            chosen = max(
                avail,
                key=lambda i: (
                    event_affinity(prev_f, units[i]["facets"], weights),
                    max(event_affinity(units[v]["facets"], units[i]["facets"], weights) for v in visited),
                    -units[i]["first_time"],
                    -units[i]["first_idx"],
                ),
            )
        remaining.discard(chosen)
        visited.append(chosen)

    ordered_events: list[dict] = []
    ordered_seqs: list[int] = []
    for i in visited:
        for ev in units[i]["events"]:
            ordered_events.append(ev)
            seq = ev.get("seq")
            if isinstance(seq, int) and not isinstance(seq, bool):
                ordered_seqs.append(seq)
    return ordered_events, ordered_seqs, n


def evaluate_reservoir(events: list[dict], *, now: float, policy: dict | None = None) -> dict:
    """Deterministically fold waiting events into affinity clusters and patience budgets."""
    pol = parse_policy(policy)
    weights = pol["weights"]
    now_f = _finite_float(now, 0.0)

    eligible: list[tuple[float, int, dict]] = []
    for idx, ev in enumerate(events or ()):
        if not isinstance(ev, dict):
            continue
        if ev.get("scope") == "muted":
            continue
        if ev.get("own") and ev.get("kind") not in ("room.handoff", "folder.changed"):
            continue
        ts = _finite_float(ev.get("time"), now_f)
        eligible.append((ts, idx, ev))
    eligible.sort(key=lambda row: (row[0], row[1]))

    clusters: list[dict] = []
    last_t = now_f

    def _advance(cluster: dict, target_t: float) -> None:
        if cluster["sealed"]:
            return
        dt = max(0.0, target_t - cluster["last_time"])
        cluster["budget_s"] = max(0.0, cluster["budget_s"] - cluster["urgency"] * dt)
        cluster["last_time"] = target_t
        if (target_t - cluster["first_time"]) >= pol["max_age_s"]:
            cluster["sealed"] = True
            cluster["budget_s"] = 0.0
            cluster["fire_reason"] = "max_age"
        elif cluster["budget_s"] <= 1e-9:
            cluster["sealed"] = True
            cluster["budget_s"] = 0.0
            cluster["fire_reason"] = "budget_exhausted"

    for ts, idx, ev in eligible:
        if ts > last_t:
            last_t = ts
        for c in clusters:
            _advance(c, ts)
        f = extract_event_facets(ev)
        best_c = None
        best_sim = -1.0
        for c in clusters:
            if c["sealed"]:
                continue
            same_ent = bool(f["entity"] and f["entity"] in c["entities"])
            if same_ent:
                sim = 1.0
                best_c = c
                best_sim = sim
                break
            sim = _cluster_affinity(f, c, weights)
            if sim < pol["min_affinity"]:
                continue
            if c["load"] >= pol["max_load"]:
                continue
            if len(c["events"]) >= 1 and (c["load"] + f["load"]) > (pol["max_load"] * 1.5):
                continue
            if sim > best_sim:
                best_sim = sim
                best_c = c

        if best_c is not None:
            same_ent = bool(f["entity"] and f["entity"] in best_c["entities"])
            if same_ent:
                prev_load = best_c["entities"][f["entity"]]
                delta_load = max(0.0, f["load"] - prev_load)
                best_c["entities"][f["entity"]] = max(prev_load, f["load"])
                best_c["load"] += delta_load
                ukey = f"ent:{f['entity']}"
                best_c["unique_facets"][ukey] = _merge_facets([best_c["unique_facets"][ukey], f])
            else:
                best_c["load"] += f["load"]
                if f["entity"]:
                    best_c["entities"][f["entity"]] = f["load"]
                    ukey = f"ent:{f['entity']}"
                else:
                    ukey = f"ev:{len(best_c['events'])}"
                best_c["unique_facets"][ukey] = f
            best_c["events"].append(ev)
            best_c["facets"].append(f)
            best_c["times"].append(ts)
            best_c["urgency"] = max(best_c["urgency"], f["urgency"])
            best_c["extensions"] += 1
            ext = (pol["bonus_s"] / math.sqrt(best_c["extensions"])) * best_sim
            best_c["budget_s"] = min(pol["max_s"], best_c["budget_s"] + ext)
            if best_c["load"] >= pol["max_load"]:
                best_c["sealed"] = True
                best_c["budget_s"] = 0.0
                best_c["fire_reason"] = "max_load"
            elif (ts - best_c["first_time"]) >= pol["max_age_s"]:
                best_c["sealed"] = True
                best_c["budget_s"] = 0.0
                best_c["fire_reason"] = "max_age"
            elif best_c["budget_s"] <= 1e-9:
                best_c["sealed"] = True
                best_c["budget_s"] = 0.0
                best_c["fire_reason"] = "budget_exhausted"
        else:
            b0 = min(pol["initial_s"], pol["max_s"])
            entities = {f["entity"]: f["load"]} if f["entity"] else {}
            ukey = f"ent:{f['entity']}" if f["entity"] else "ev:0"
            new_c = {
                "cluster_id": len(clusters),
                "events": [ev],
                "facets": [f],
                "times": [ts],
                "entities": entities,
                "unique_facets": {ukey: f},
                "first_time": ts,
                "last_time": ts,
                "budget_s": b0,
                "load": f["load"],
                "urgency": f["urgency"],
                "extensions": 0,
                "sealed": False,
                "fire_reason": None,
            }
            if f["load"] >= pol["max_load"]:
                new_c["sealed"] = True
                new_c["budget_s"] = 0.0
                new_c["fire_reason"] = "max_load"
            elif b0 <= 1e-9:
                new_c["sealed"] = True
                new_c["budget_s"] = 0.0
                new_c["fire_reason"] = "budget_exhausted"
            clusters.append(new_c)

    final_now = max(now_f, last_t)
    for c in clusters:
        _advance(c, final_now)

    ready_clusters: list[dict] = []
    unready_deadlines: list[float] = []
    for c in clusters:
        ordered_events, ordered_seqs, entity_count = _order_cluster_events(c, weights)
        c["ordered_events"] = ordered_events
        c["ordered_seqs"] = ordered_seqs
        c["entity_count"] = entity_count
        if c["sealed"]:
            reason = c["fire_reason"] or "budget_exhausted"
            c["summary"] = (
                f"{entity_count} related item(s) "
                f"({len(ordered_events)} event(s), load={c['load']:.1f}, trigger={reason})"
            )
            ready_clusters.append(c)
        else:
            budget_due = final_now + (c["budget_s"] / max(0.1, c["urgency"]))
            age_due = c["first_time"] + pol["max_age_s"]
            due_at = min(budget_due, age_due)
            c["fire_at"] = due_at
            unready_deadlines.append(due_at)

    ready_clusters.sort(key=lambda c: (-c["urgency"], c["first_time"], c["cluster_id"]))
    ready_cluster = ready_clusters[0] if ready_clusters else None
    next_fire_at = min(unready_deadlines) if unready_deadlines else None
    remaining_next_fire_at = final_now if len(ready_clusters) > 1 else next_fire_at

    return {
        "clusters": clusters,
        "ready_clusters": ready_clusters,
        "ready_cluster": ready_cluster,
        "next_fire_at": next_fire_at,
        "remaining_next_fire_at": remaining_next_fire_at,
    }


def _matches_filter(cand: dict, event: dict | None, match_cfg) -> bool:
    if not isinstance(cand, dict):
        return False
    if cand.get("scope") == "muted":
        return False
    if cand.get("own") and cand.get("kind") not in ("room.handoff", "folder.changed"):
        return False
    cand_data = cand.get("data") if isinstance(cand.get("data"), dict) else {}

    if isinstance(match_cfg, dict) and match_cfg:
        for key, expected in match_cfg.items():
            if key == "data" and isinstance(expected, dict):
                for dk, dv in expected.items():
                    if cand_data.get(dk) != dv:
                        return False
            elif isinstance(key, str) and key.startswith("data."):
                if cand_data.get(key[5:]) != expected:
                    return False
            else:
                if cand.get(key) != expected:
                    return False
        return True

    if isinstance(event, dict) and event.get("kind"):
        if cand.get("kind") != event.get("kind"):
            return False
        ev_data = event.get("data") if isinstance(event.get("data"), dict) else {}
        ev_subkind = ev_data.get("kind")
        if isinstance(ev_subkind, str) and ev_subkind.strip():
            if cand_data.get("kind") != ev_subkind:
                return False
    return True


def main(event=None, waiting=None, now=None, chat_busy=False, **args) -> dict:
    """Behavior Tree program skill entrypoint for per-cluster affinity reservoir gating."""
    now_val = _finite_float(now, time.time())
    policy = parse_policy(args)
    match_cfg = args.get("match")
    raw_mode = args.get("mode")
    mode = "gate" if raw_mode == "gate" else "escalate"

    raw_list = list(waiting) if isinstance(waiting, list) else []
    if isinstance(event, dict) and event.get("kind"):
        ev_seq = event.get("seq")
        if ev_seq is not None:
            if not any(isinstance(r, dict) and r.get("seq") == ev_seq for r in raw_list):
                raw_list.append(event)
        elif event not in raw_list:
            raw_list.append(event)

    filtered = [r for r in raw_list if _matches_filter(r, event, match_cfg)]
    snap = evaluate_reservoir(filtered, now=now_val, policy=policy)

    next_fire_at = snap["next_fire_at"]
    next_wait_s = round(max(0.0, next_fire_at - now_val), 3) if next_fire_at is not None else None

    if bool(chat_busy):
        return {
            "holding": True,
            "deferred_busy": True,
            "clusters": len(snap["clusters"]),
            "recheck_in": next_wait_s if next_wait_s is not None else 5.0,
        }

    ready = snap["ready_cluster"]
    if ready is None:
        return {
            "holding": True,
            "clusters": len(snap["clusters"]),
            "recheck_in": next_wait_s,
        }

    rem_fire = snap["remaining_next_fire_at"]
    rem_wait_s = round(max(0.0, rem_fire - now_val), 3) if rem_fire is not None else None
    ordered_seqs = list(ready["ordered_seqs"])
    summary = str(ready["summary"])

    if mode == "gate":
        return {
            "ready": True,
            "summary": summary,
            "consume_seqs": ordered_seqs,
            "recheck_in": rem_wait_s,
        }
    return {
        "escalate": summary,
        "consume_seqs": ordered_seqs,
        "recheck_in": rem_wait_s,
    }
