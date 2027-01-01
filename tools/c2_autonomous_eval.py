"""Real-world App + AgentWorldRuntime launcher, evidence collector, and full-case report renderer.

Starts an isolated ephemeral `HostServer` (`127.0.0.1:0`) with real `AppPlatform` (all 8 capabilities,
SQLite WAL, HTTP + SSE, `NullTaskPolicy`) and connects any number of real `AgentWorldRuntime` partners
configured via `--agent id[:display_name[:persona]]` (zero special-case modes, zero scripted actors).
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import copy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Mapping, Sequence

_REPO_ROOT = Path(__file__).resolve().parents[1]
for _rel in (
    "src",
    "packages/agent",
    "packages/app",
    "packages/avatar",
    "packages/external-agents",
    "packages/workspace",
):
    _p = str(_REPO_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.host.server import HostServer  # noqa: E402
from harness.host.tasks import TaskHost  # noqa: E402
from harness_agent.tree.tree_git import V2_T_MIN_NODES  # noqa: E402
from harness_agent.world import (  # noqa: E402
    AgentWorldRuntime,
    AppClient as WorldAppClient,
    CodexSubscriptionBackend,
    QuotaPolicy,
)

SEED_NODE_NAMES: frozenset[str] = frozenset(
    str(n["name"]) for n in V2_T_MIN_NODES if isinstance(n, Mapping) and n.get("name")
)
_TREE_GIT_PATCH_MAX_CHARS = 48000
_PER_COMMIT_DIFF_MAX_CHARS = 12000

DEFAULT_AGENT_SPEC: dict[str, Any] = {
    "participant_id": "ghost",
    "display_name": "Ghost",
    "adaptation_seed": 101,
    "persona_summary": "",
}


def parse_agent_spec(raw: str, *, seed: int = 101) -> dict[str, Any]:
    """Parse `--agent id[:display_name[:persona]]` into a clean partner specification."""
    parts = str(raw or "").split(":", 2)
    pid = parts[0].strip()
    if not pid:
        raise ValueError(f"Invalid --agent spec {raw!r}: participant_id is required")
    display = parts[1].strip() if len(parts) >= 2 and parts[1].strip() else pid.capitalize()
    persona = parts[2].strip() if len(parts) >= 3 else ""
    return {
        "participant_id": pid,
        "display_name": display,
        "adaptation_seed": int(seed),
        "persona_summary": persona,
    }

FIFTEEN_BEHAVIORS: tuple[tuple[int, str, str], ...] = (
    (1, "主动对话（App 对话）", "4.1, 6.2, 9.1, 9.2"),
    (2, "微信 / MomoTalk 式活人感对话（App 对话形态）", "2.2, 6.2, 7.3"),
    (3, "主动上网（浏览器）", "2.2, 6.2, 9.2"),
    (4, "主动做事（Terminal）", "2.2, 6.2, 7.1, 7.2"),
    (5, "刷到有意思的事情自己动手做（浏览器 -> Terminal）", "2.2, 6.2, 7.3"),
    (6, "做事时自己上网学并沉淀进行为树（Terminal × 浏览器 × 行为树）", "2.2, 7.2, 7.3, 8.2, 9.4"),
    (7, "因对话产生兴趣去上网看（App -> 浏览器）", "2.2, 5.4, 7.3"),
    (8, "主动发动态与动态互动（App 动态）", "2.2, 5.4, 6.2"),
    (9, "刷到好东西主动分享（浏览器 -> App）", "2.2, 6.2, 7.3"),
    (10, "聊天冒出的念头自己去落地（App -> Terminal）", "2.2, 6.2, 7.2, 7.3"),
    (11, "做出来的东西自己打开看、顺手晒出来（Terminal -> 浏览器 -> App）", "2.2, 6.2"),
    (12, "跨时间惦记与自然回扣（连续记忆 × App）", "4.1, 7.2, 7.3"),
    (13, "日常默契与习惯越用越顺手（全对象 × 行为树）", "8.2, 8.3, 9.3, 9.4"),
    (14, "分寸感与选择性沉默（Agent 自己 × App）", "4.1, 5.4, 9.2, 9.3, 9.4"),
    (15, "差异化关系与性格分化（多 Agent × 全世界）", "1.6, 2.3, 9.1, 9.5"),
)


class _RunningHost:
    """Isolated ephemeral HostServer for C2 autonomous runs."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir).resolve()
        self.task_host = TaskHost(self.data_dir)
        self.server = HostServer(("127.0.0.1", 0), self.task_host)
        self.port = int(self.server.server_address[1])
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.admin_token = self.server.token
        self.admin_id = self.server.bootstrap_admin_id
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self) -> _RunningHost:
        self._thread.start()
        return self

    def stop(self) -> None:
        try:
            self.server.shutdown()
        except Exception:
            pass
        try:
            if getattr(self.server, "platform", None) is not None:
                self.server.platform.close()
        except Exception:
            pass
        try:
            self.server.server_close()
        except Exception:
            pass
        self._thread.join(timeout=5.0)


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                out.append(obj)
        except ValueError:
            continue
    return out


def _git_log_patch(repo_dir: Path, limit: int = 30) -> str:
    if not (repo_dir / ".git").is_dir():
        return ""
    try:
        proc = subprocess.run(
            ["git", "log", f"-n{limit}", "-p", "--stat"],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            check=False,
        )
        return proc.stdout if proc.returncode == 0 else ""
    except Exception:
        return ""


def _extract_taken_and_lit_paths(
    res: Mapping[str, Any],
) -> tuple[list[str], list[dict[str, Any]], list[list[str]]]:
    """Extract normalized leaf node names, raw taken entries, and lit_paths from `/Agent:决策` result."""
    raw_taken = res.get("taken")
    raw_lit = res.get("lit_paths")
    trace = res.get("trace") if isinstance(res.get("trace"), Mapping) else {}
    raw_trace_nodes = trace.get("taken_nodes")
    raw_skills = res.get("skill_results")

    taken_details: list[dict[str, Any]] = []
    lit_paths: list[list[str]] = []
    node_names: list[str] = []
    seen: set[str] = set()

    def _add(name: Any) -> None:
        if isinstance(name, str):
            n = name.strip()
            if n and n not in seen:
                seen.add(n)
                node_names.append(n)

    if isinstance(raw_lit, Sequence) and not isinstance(raw_lit, (str, bytes)):
        for p in raw_lit:
            if isinstance(p, Sequence) and not isinstance(p, (str, bytes)):
                segs = [str(s) for s in p if isinstance(s, str) and s]
                if segs:
                    lit_paths.append(segs)
                    _add(segs[-1])
            elif isinstance(p, str) and p.strip():
                lit_paths.append([p.strip()])
                _add(p.strip())

    if isinstance(raw_taken, Sequence) and not isinstance(raw_taken, (str, bytes)):
        for item in raw_taken:
            if isinstance(item, Mapping):
                taken_details.append(copy.deepcopy(dict(item)))
                _add(item.get("node"))
            elif isinstance(item, str):
                _add(item)

    if isinstance(raw_trace_nodes, Sequence) and not isinstance(raw_trace_nodes, (str, bytes)):
        for item in raw_trace_nodes:
            _add(item)

    if isinstance(raw_skills, Sequence) and not isinstance(raw_skills, (str, bytes)):
        for sr in raw_skills:
            if isinstance(sr, Mapping):
                _add(sr.get("node"))

    return node_names, taken_details, lit_paths


def _safe_float(val: Any) -> float | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    f = float(val)
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return f


def _extract_dynamics_summary(
    dyn: Any,
    *,
    seed_nodes: frozenset[str] = SEED_NODE_NAMES,
) -> dict[str, Any] | None:
    """Extract compact objective D2 dynamics metrics and tracked node slow weights."""
    if not isinstance(dyn, Mapping):
        return None
    nodes_raw = dyn.get("nodes") if isinstance(dyn.get("nodes"), Mapping) else {}
    tracked_nodes: dict[str, dict[str, Any]] = {}
    for nname, nview in nodes_raw.items():
        if not isinstance(nview, Mapping):
            continue
        name_s = str(nname)
        is_tracked = (
            name_s in ("wake_on_proactive_flip", "wake_on_local_field", "proactive_dispatch")
            or name_s.startswith(("proactive", "wake_on_proactive"))
            or nview.get("ready_at") is not None
            or name_s not in seed_nodes
        )
        if is_tracked:
            tracked_nodes[name_s] = {
                "slow_weight": _safe_float(nview.get("slow_weight")),
                "gate_drive": _safe_float(nview.get("gate_drive")),
                "fatigue": _safe_float(nview.get("fatigue")),
                "gate_open": bool(nview.get("gate_open", False)),
                "refractory_ok": bool(nview.get("refractory_ok", False)),
                "ready_at": _safe_float(nview.get("ready_at")),
            }
    return {
        "now": _safe_float(dyn.get("now")),
        "wake_rate": _safe_float(dyn.get("wake_rate")),
        "capacity_rate": _safe_float(dyn.get("capacity_rate")),
        "shadow_price": _safe_float(dyn.get("shadow_price")),
        "marginal_cost": _safe_float(dyn.get("marginal_cost")),
        "global_threshold": _safe_float(dyn.get("global_threshold")),
        "regime": str(dyn.get("regime") or ""),
        "local_field_boost": _safe_float(dyn.get("local_field_boost")),
        "proactive_ready": bool(dyn.get("proactive_ready", False)),
        "next_flip_at": _safe_float(dyn.get("next_flip_at")),
        "tracked_nodes": tracked_nodes,
    }


def compute_tree_evolution_summary(
    *,
    tree_git_log: Sequence[Mapping[str, Any]],
    tree_node_names: Sequence[str],
    wake_triggers: Sequence[Mapping[str, Any]],
    call_timeline: Sequence[Mapping[str, Any]],
    maintenance_events: Sequence[Mapping[str, Any]] = (),
    commit_diffs: Mapping[str, str] | None = None,
    seed_nodes: frozenset[str] = SEED_NODE_NAMES,
) -> dict[str, Any]:
    """Summarize non-seed Behavior Tree commits, mechanical maintenance actions, and subsequent node hits."""
    glog = [dict(c) for c in tree_git_log if isinstance(c, Mapping)]
    non_seed_raw = glog[:-1] if len(glog) > 1 else []
    diff_map = commit_diffs if isinstance(commit_diffs, Mapping) else {}

    maintenance_action_counts: Counter[str] = Counter()
    commit_meta: dict[str, dict[str, Any]] = {}
    node_creation_info: dict[str, dict[str, Any]] = {}
    evolved_nodes_set: set[str] = {
        str(n) for n in tree_node_names if isinstance(n, str) and n and n not in seed_nodes
    }

    def _register_created_node(name: str, *, seq: int | None, action_id: str | None, kind: str) -> None:
        if not name or name in seed_nodes:
            return
        evolved_nodes_set.add(name)
        prev = node_creation_info.get(name)
        if prev is None or (seq is not None and (prev.get("seq") is None or seq < prev["seq"])):
            node_creation_info[name] = {
                "seq": seq,
                "action_id": action_id,
                "kind": kind,
            }

    def _ingest_maintenance_actions(
        actions: Sequence[Any],
        *,
        seq: int | None,
        action_id: str | None,
    ) -> None:
        for act in actions:
            if not isinstance(act, Mapping) or not act.get("applied"):
                continue
            kind = str(act.get("kind") or "unknown")
            maintenance_action_counts[kind] += 1
            shas: list[str] = []
            primary_sha = str(act.get("commit_sha") or "").strip()
            if primary_sha:
                shas.append(primary_sha)
            for rel_sha in act.get("related_commits") or ():
                rs = str(rel_sha or "").strip()
                if rs and rs not in shas:
                    shas.append(rs)
            for sha in shas:
                commit_meta[sha] = {
                    "source": "mechanical_maintenance",
                    "action_id": action_id,
                    "maintenance_kind": kind,
                    "blank_model_used": bool(act.get("blank_model_used", False)),
                    "node_name": str(act.get("node_name") or ""),
                    "wrapper_name": str(act.get("wrapper_name") or ""),
                    "reason": str(act.get("reason") or ""),
                }
            for cand in (str(act.get("node_name") or "").strip(), str(act.get("wrapper_name") or "").strip()):
                if cand:
                    _register_created_node(cand, seq=seq, action_id=action_id, kind=kind)

    wakes_sorted = sorted(
        [w for w in wake_triggers if isinstance(w, Mapping)],
        key=lambda x: int(x.get("seq") or 0),
    )

    for w in wakes_sorted:
        maint = w.get("maintenance")
        if isinstance(maint, Mapping) and isinstance(maint.get("actions"), Sequence):
            _ingest_maintenance_actions(
                maint["actions"],
                seq=int(w["seq"]) if isinstance(w.get("seq"), int) else None,
                action_id=str(w.get("action_id") or "") or None,
            )

    for mev in maintenance_events:
        if not isinstance(mev, Mapping):
            continue
        res = mev.get("result")
        if isinstance(res, Mapping) and isinstance(res.get("actions"), Sequence):
            _ingest_maintenance_actions(
                res["actions"],
                seq=int(mev["seq"]) if isinstance(mev.get("seq"), int) else None,
                action_id=str(mev.get("action_id") or "") or None,
            )

    for c in call_timeline:
        if not isinstance(c, Mapping):
            continue
        if c.get("path") == "/Agent/行为树" and c.get("status") == "ok":
            prog = str(c.get("program") or "")
            if prog in ("添加节点", "包裹节点", "修改节点", "移动节点", "移除节点", "启停节点"):
                res = c.get("result") if isinstance(c.get("result"), Mapping) else {}
                args = c.get("args") if isinstance(c.get("args"), Mapping) else {}
                sha = str(res.get("commit_sha") or res.get("commit") or res.get("sha") or "").strip()
                c_seq = int(c["seq"]) if isinstance(c.get("seq"), int) else None
                c_aid = str(c.get("action_id") or "") or None
                if sha and sha not in commit_meta:
                    commit_meta[sha] = {
                        "source": "oracle_call",
                        "action_id": c_aid,
                        "maintenance_kind": prog,
                        "blank_model_used": False,
                        "node_name": str(args.get("name") or res.get("name") or ""),
                        "wrapper_name": str(args.get("wrapper_name") or res.get("wrapper_name") or ""),
                        "reason": "",
                    }
                for key in ("name", "node_name", "wrapper_name"):
                    for container in (args, res):
                        val = str(container.get(key) or "").strip()
                        if val:
                            _register_created_node(val, seq=c_seq, action_id=c_aid, kind=f"oracle:{prog}")

    non_seed_commits: list[dict[str, Any]] = []
    for c in non_seed_raw:
        sha = str(c.get("sha") or "")
        short = str(c.get("short") or sha[:8])
        cnodes = [str(n) for n in (c.get("nodes") or ()) if isinstance(n, str) and n]
        for n in cnodes:
            if n not in seed_nodes:
                evolved_nodes_set.add(n)
        matched = commit_meta.get(sha)
        if matched is None and short:
            for k, v in commit_meta.items():
                if k.startswith(short) or (sha and sha.startswith(k)):
                    matched = v
                    break
        non_seed_commits.append(
            {
                "sha": sha,
                "short": short,
                "date": str(c.get("date") or ""),
                "author": str(c.get("author") or ""),
                "message": str(c.get("message") or c.get("subject") or ""),
                "nodes": cnodes,
                "source": matched["source"] if matched else "unknown",
                "action_id": matched.get("action_id") if matched else None,
                "maintenance_kind": matched.get("maintenance_kind", "") if matched else "",
                "blank_model_used": bool(matched.get("blank_model_used", False)) if matched else False,
                "diff": str(diff_map.get(sha) or "")[:_PER_COMMIT_DIFF_MAX_CHARS],
            }
        )

    for w in wakes_sorted:
        for tname in w.get("taken") or ():
            if isinstance(tname, str) and tname and tname not in seed_nodes:
                evolved_nodes_set.add(tname)

    evolved_nodes = sorted(evolved_nodes_set)
    evolved_node_hits: dict[str, dict[str, Any]] = {}
    for ename in evolved_nodes:
        cinfo = node_creation_info.get(ename) or {}
        c_seq = cinfo.get("seq")
        hit_aids: list[str] = []
        zero_model_hits = 0
        oracle_hits = 0
        for w in wakes_sorted:
            taken = w.get("taken") or ()
            if ename not in taken:
                continue
            w_seq = w.get("seq")
            if isinstance(c_seq, int) and isinstance(w_seq, int) and w_seq <= c_seq:
                continue
            aid = str(w.get("action_id") or f"seq:{w_seq}")
            hit_aids.append(aid)
            if w.get("woke_oracle"):
                oracle_hits += 1
            else:
                zero_model_hits += 1
        evolved_node_hits[ename] = {
            "hit_count": len(hit_aids),
            "zero_model_hits": zero_model_hits,
            "oracle_hits": oracle_hits,
            "hit_action_ids": hit_aids,
            "first_hit_action_id": hit_aids[0] if hit_aids else None,
            "created_by_action_id": cinfo.get("action_id"),
            "created_kind": str(cinfo.get("kind") or ""),
        }

    hit_evolved_nodes = sorted(n for n, info in evolved_node_hits.items() if info["hit_count"] > 0)
    return {
        "seed_node_names": sorted(seed_nodes),
        "total_commits": len(glog),
        "non_seed_commit_count": len(non_seed_commits),
        "non_seed_commits": non_seed_commits,
        "maintenance_action_counts": dict(maintenance_action_counts),
        "evolved_nodes": evolved_nodes,
        "evolved_node_hits": evolved_node_hits,
        "hit_evolved_nodes": hit_evolved_nodes,
        "total_evolved_node_hits": sum(info["hit_count"] for info in evolved_node_hits.values()),
    }


def _summarize_conservation_window(window: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    total = len(window)
    oracle_wakes = [w for w in window if bool(w.get("woke_oracle"))]
    zero_model_count = total - len(oracle_wakes)
    effective_wakes = [w for w in oracle_wakes if w.get("wake_effective") is True]

    def _avg_and_end(field: str) -> tuple[float | None, float | None]:
        vals: list[float] = []
        for w in window:
            ds = w.get("dynamics_summary")
            if isinstance(ds, Mapping):
                v = _safe_float(ds.get(field))
                if v is not None:
                    vals.append(v)
        if not vals:
            return None, None
        return round(sum(vals) / len(vals), 6), round(vals[-1], 6)

    avg_lam, end_lam = _avg_and_end("wake_rate")
    avg_cap, end_cap = _avg_and_end("capacity_rate")
    avg_mu, end_mu = _avg_and_end("shadow_price")
    avg_cost, end_cost = _avg_and_end("marginal_cost")
    avg_thr, end_thr = _avg_and_end("global_threshold")

    proactive_series: dict[str, list[float]] = defaultdict(list)
    for w in window:
        ds = w.get("dynamics_summary")
        if not isinstance(ds, Mapping):
            continue
        tnodes = ds.get("tracked_nodes")
        if not isinstance(tnodes, Mapping):
            continue
        for nname, nview in tnodes.items():
            if not isinstance(nview, Mapping):
                continue
            if nname == "wake_on_proactive_flip" or nname.startswith(("proactive", "wake_on_proactive")) or nview.get("ready_at") is not None:
                sw = _safe_float(nview.get("slow_weight"))
                if sw is not None:
                    proactive_series[str(nname)].append(sw)

    proactive_weights: dict[str, dict[str, float]] = {}
    for nname, vals in sorted(proactive_series.items()):
        if vals:
            proactive_weights[nname] = {
                "start": round(vals[0], 6),
                "end": round(vals[-1], 6),
                "delta": round(vals[-1] - vals[0], 6),
            }

    return {
        "decision_count": total,
        "oracle_wake_count": len(oracle_wakes),
        "zero_model_count": zero_model_count,
        "zero_model_ratio": round(zero_model_count / total, 4) if total > 0 else 0.0,
        "effective_wake_count": len(effective_wakes),
        "effective_wake_rate": round(len(effective_wakes) / len(oracle_wakes), 4) if oracle_wakes else None,
        "avg_wake_rate": avg_lam,
        "end_wake_rate": end_lam,
        "avg_capacity_rate": avg_cap,
        "end_capacity_rate": end_cap,
        "avg_shadow_price": avg_mu,
        "end_shadow_price": end_mu,
        "avg_marginal_cost": avg_cost,
        "end_marginal_cost": end_cost,
        "avg_global_threshold": avg_thr,
        "end_global_threshold": end_thr,
        "proactive_weights": proactive_weights,
    }


def compute_conservation_curve(
    wake_triggers: Sequence[Mapping[str, Any]],
    *,
    quota_snapshot: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute early vs late conservation curve & zero-model ratio directly from persisted decision logs."""
    wakes_sorted = sorted(
        [w for w in wake_triggers if isinstance(w, Mapping)],
        key=lambda x: int(x.get("seq") or 0),
    )
    series: list[dict[str, Any]] = []
    for idx, w in enumerate(wakes_sorted, 1):
        ds = w.get("dynamics_summary") if isinstance(w.get("dynamics_summary"), Mapping) else {}
        tnodes = ds.get("tracked_nodes") if isinstance(ds.get("tracked_nodes"), Mapping) else {}
        p_weights: dict[str, float] = {}
        for nname, nview in sorted(tnodes.items()):
            if not isinstance(nview, Mapping):
                continue
            if nname == "wake_on_proactive_flip" or nname.startswith(("proactive", "wake_on_proactive")) or nview.get("ready_at") is not None:
                sw = _safe_float(nview.get("slow_weight"))
                if sw is not None:
                    p_weights[str(nname)] = round(sw, 6)
        series.append(
            {
                "index": idx,
                "seq": w.get("seq"),
                "action_id": w.get("action_id"),
                "world_time": w.get("world_time"),
                "trigger_kind": w.get("trigger_kind"),
                "woke_oracle": bool(w.get("woke_oracle")),
                "wake_effective": w.get("wake_effective"),
                "wake_rate": ds.get("wake_rate"),
                "capacity_rate": ds.get("capacity_rate"),
                "shadow_price": ds.get("shadow_price"),
                "marginal_cost": ds.get("marginal_cost"),
                "global_threshold": ds.get("global_threshold"),
                "regime": ds.get("regime") or "",
                "local_field_boost": ds.get("local_field_boost"),
                "next_flip_at": ds.get("next_flip_at"),
                "proactive_slow_weights": p_weights,
            }
        )

    n = len(wakes_sorted)
    if n == 0:
        early_slice: list[Mapping[str, Any]] = []
        late_slice: list[Mapping[str, Any]] = []
    elif n == 1:
        early_slice = wakes_sorted[:1]
        late_slice = []
    else:
        mid = n // 2
        early_slice = wakes_sorted[:mid]
        late_slice = wakes_sorted[mid:]

    qsnap = dict(quota_snapshot) if isinstance(quota_snapshot, Mapping) else {}
    return {
        "quota_policy": {
            "unit": qsnap.get("unit"),
            "limit": qsnap.get("limit"),
            "used": qsnap.get("used"),
            "remaining": qsnap.get("remaining"),
            "window_seconds": qsnap.get("window_seconds"),
        },
        "total_decisions": n,
        "early": _summarize_conservation_window(early_slice),
        "late": _summarize_conservation_window(late_slice),
        "overall": _summarize_conservation_window(wakes_sorted),
        "series": series,
    }


def _list_workspace_files(ws_dir: Path) -> list[dict[str, Any]]:
    if not ws_dir.is_dir():
        return []
    files: list[dict[str, Any]] = []
    for p in sorted(ws_dir.rglob("*")):
        if p.is_file() and not p.is_symlink():
            rel = p.relative_to(ws_dir).as_posix()
            try:
                size = p.stat().st_size
            except OSError:
                size = 0
            files.append({"path": rel, "size_bytes": size})
    return files


def _extract_sqlite_evidence(db_path: Path) -> dict[str, Any]:
    if not db_path.is_file():
        return {}
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        def _rows(sql: str) -> list[dict[str, Any]]:
            try:
                return [dict(r) for r in conn.execute(sql).fetchall()]
            except sqlite3.OperationalError:
                return []

        return {
            "partners": _rows("SELECT partner_id, display_name, persona_summary, workspace_dir, status FROM partners ORDER BY created_at ASC"),
            "talk_threads": _rows("SELECT thread_id, thread_type, title, creator_id, created_at FROM talk_threads ORDER BY created_at ASC"),
            "talk_messages": _rows("SELECT msg_id, thread_id, sender_id, kind, text, created_at FROM talk_messages ORDER BY created_at ASC, rowid ASC"),
            "moments": _rows("SELECT moment_id, author_id, text, created_at FROM moments ORDER BY created_at ASC"),
            "moment_likes": _rows("SELECT moment_id, participant_id, created_at FROM moment_likes ORDER BY created_at ASC"),
            "moment_comments": _rows("SELECT comment_id, moment_id, author_id, text, created_at FROM moment_comments ORDER BY created_at ASC"),
            "browser_pages": _rows("SELECT page_id, owner_id, url, final_url, title, substr(text_body, 1, 500) AS excerpt, length(text_body) AS text_length, fetched_at FROM browser_pages ORDER BY fetched_at ASC"),
            "browser_subscriptions": _rows("SELECT sub_id, owner_id, url, title, created_at FROM browser_subscriptions ORDER BY created_at ASC"),
            "terminal_execs": _rows("SELECT exec_id, actor_id, cwd, command, status, exit_code, substr(stdout, 1, 400) AS stdout_excerpt, substr(stderr, 1, 400) AS stderr_excerpt, started_at, finished_at FROM terminal_execs ORDER BY started_at ASC"),
            "showcase_items": _rows("SELECT item_id, author_id, kind, title, summary, content_type, created_at FROM showcase_items ORDER BY created_at ASC"),
            "tasks": _rows("SELECT task_id, title, status, creator_id, assignee_id, created_at FROM tasks ORDER BY created_at ASC"),
        }
    finally:
        conn.close()


def _collect_agent_evidence(
    pid: str,
    rt: AgentWorldRuntime,
    ws_dir: Path,
) -> dict[str, Any]:
    execs = _read_jsonl(rt.root_dir / ".world" / "executions.jsonl")
    events = _read_jsonl(rt.root_dir / ".world" / "events.jsonl")
    invocations = [rec.to_dict() for rec in rt.oracle_slots.invocation_records()]
    tree_log = rt.behavior_tree.git_log(limit=30, include_nodes=True)
    tree_patch = _git_log_patch(rt.behavior_tree.repo_dir, limit=30)
    tree_nodes = [n["name"] for n in rt.behavior_tree.data.get("nodes", ())]

    commit_diffs: dict[str, str] = {}
    for entry in tree_log[:-1] if len(tree_log) > 1 else ():
        sha = str(entry.get("sha") or "").strip()
        if not sha:
            continue
        try:
            commit_diffs[sha] = str(rt.behavior_tree.git_commit_diff(sha) or "")[:_PER_COMMIT_DIFF_MAX_CHARS]
        except Exception:
            commit_diffs[sha] = ""

    dynamics_file_snapshot: dict[str, Any] = {}
    dyn_path = rt.root_dir / ".world" / "agent_tree" / "tree-dynamics.json"
    if dyn_path.is_file():
        try:
            raw_dyn = json.loads(dyn_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(raw_dyn, dict):
                dynamics_file_snapshot = raw_dyn
        except Exception:
            pass

    memory_records: dict[str, Any] = {}
    try:
        mem_obj = rt.world.get_object_by_path("/Agent/记忆")
        raw_recs = mem_obj.to_dict().get("data", {}).get("records", {})
        if isinstance(raw_recs, dict):
            for k, v in raw_recs.items():
                if k != "execution_traces":
                    memory_records[k] = v
    except Exception:
        pass

    program_counts: Counter[str] = Counter()
    wake_triggers: list[dict[str, Any]] = []
    call_timeline: list[dict[str, Any]] = []
    maintenance_events: list[dict[str, Any]] = []

    for rec in execs:
        tpath = str(rec.get("target_path") or "")
        prog = str(rec.get("program_name") or "")
        status = str(rec.get("status") or "")
        if tpath.startswith("/App/") and prog not in ("sync_event", "追加消息", "更新元数据", "更新条目", "更新页面", "更新订阅", "更新作品", "更新日程", "添加评论", "切换点赞"):
            program_counts[f"{tpath}:{prog}"] += 1
            call_timeline.append(
                {
                    "seq": rec.get("seq"),
                    "action_id": rec.get("action_id"),
                    "path": tpath,
                    "program": prog,
                    "args": rec.get("args"),
                    "status": status,
                    "result": rec.get("result"),
                    "error": rec.get("error"),
                }
            )
        elif tpath in ("/Agent/记忆", "/Agent/行为树") and prog not in ("读树",):
            if not (tpath == "/Agent/记忆" and isinstance(rec.get("args"), dict) and rec["args"].get("key") == "execution_traces"):
                program_counts[f"{tpath}:{prog}"] += 1
                call_timeline.append(
                    {
                        "seq": rec.get("seq"),
                        "action_id": rec.get("action_id"),
                        "path": tpath,
                        "program": prog,
                        "args": rec.get("args"),
                        "status": status,
                        "result": rec.get("result"),
                        "error": rec.get("error"),
                    }
                )
        if tpath == "/Agent" and prog == "维护行为树":
            maintenance_events.append(
                {
                    "seq": rec.get("seq"),
                    "action_id": rec.get("action_id"),
                    "args": rec.get("args"),
                    "status": status,
                    "result": rec.get("result"),
                    "error": rec.get("error"),
                }
            )
        if tpath == "/Agent" and prog == "决策":
            trig = (rec.get("args") or {}).get("trigger") if isinstance(rec.get("args"), dict) else {}
            res = rec.get("result") if isinstance(rec.get("result"), dict) else {}
            invs = res.get("invocations") if isinstance(res.get("invocations"), list) else []
            dyn_raw = res.get("dynamics") if isinstance(res.get("dynamics"), Mapping) else None
            dyn_summary = _extract_dynamics_summary(dyn_raw)
            taken, taken_details, lit_paths = _extract_taken_and_lit_paths(res)
            skill_results = copy.deepcopy(res.get("skill_results")) if isinstance(res.get("skill_results"), list) else []
            wake_feedback = copy.deepcopy(res.get("wake_feedback")) if isinstance(res.get("wake_feedback"), list) else []
            maintenance = copy.deepcopy(res.get("maintenance")) if isinstance(res.get("maintenance"), Mapping) else None
            wake_triggers.append(
                {
                    "seq": rec.get("seq"),
                    "action_id": rec.get("action_id"),
                    "status": str(res.get("status") or status),
                    "trigger_kind": (trig or {}).get("kind") if isinstance(trig, dict) else "manual",
                    "woke_oracle": bool(invs),
                    "wake_effective": res.get("wake_effective"),
                    "substantive_world_change": res.get("substantive_world_change"),
                    "tree_evolved_by_oracle": res.get("tree_evolved_by_oracle"),
                    "calls_in_wake": sum(len(inv.get("calls") or []) for inv in invs if isinstance(inv, dict)),
                    "steps_in_wake": sum(int(inv.get("steps_executed", 1)) for inv in invs if isinstance(inv, dict)),
                    "slot_ids": [str(inv.get("slot_id") or "") for inv in invs if isinstance(inv, dict) and inv.get("slot_id")],
                    "step_calls": [
                        c
                        for inv in invs
                        if isinstance(inv, dict)
                        for c in (inv.get("calls") or [])
                        if isinstance(c, dict)
                    ],
                    "taken": taken,
                    "taken_details": taken_details,
                    "lit_paths": lit_paths,
                    "skill_results": skill_results,
                    "wake_feedback": wake_feedback,
                    "maintenance": maintenance,
                    "dynamics_summary": dyn_summary,
                    "world_time": (dyn_summary.get("now") if isinstance(dyn_summary, Mapping) else None),
                }
            )

    agent_profile: dict[str, Any] = {}
    try:
        agent_obj = rt.world.get_object_by_path("/Agent")
        raw_prof = agent_obj.to_dict().get("data", {}).get("profile")
        if isinstance(raw_prof, Mapping):
            agent_profile = dict(raw_prof)
    except Exception:
        pass

    quota_snap = rt.quota.snapshot().__dict__
    tree_evolution_summary = compute_tree_evolution_summary(
        tree_git_log=tree_log,
        tree_node_names=tree_nodes,
        wake_triggers=wake_triggers,
        call_timeline=call_timeline,
        maintenance_events=maintenance_events,
        commit_diffs=commit_diffs,
    )
    conservation_curve = compute_conservation_curve(wake_triggers, quota_snapshot=quota_snap)

    return {
        "participant_id": pid,
        "profile": agent_profile,
        "world_dir": str(rt.root_dir),
        "workspace_dir": str(ws_dir),
        "workspace_files": _list_workspace_files(ws_dir),
        "quota_snapshot": quota_snap,
        "world_clock_now": float(rt.clock.now()),
        "oracle_invocation_count": len(invocations),
        "oracle_invocations": invocations,
        "wake_triggers": wake_triggers,
        "program_counts": dict(program_counts),
        "call_timeline": call_timeline,
        "maintenance_events": maintenance_events,
        "memory_keys": sorted(memory_records.keys()),
        "memory_records": memory_records,
        "tree_node_names": tree_nodes,
        "tree_git_log": tree_log,
        "tree_git_patch": tree_patch[:_TREE_GIT_PATCH_MAX_CHARS],
        "tree_evolution_summary": tree_evolution_summary,
        "conservation_curve": conservation_curve,
        "dynamics_file_snapshot": dynamics_file_snapshot,
        "event_count": len(events),
        "execution_count": len(execs),
    }


def _tokens_for_topic_overlap(text: str) -> set[str]:
    """Extract coarse content tokens (ASCII words >= 4 chars + CJK 2-grams) for cross-object linkage."""
    s = str(text or "").lower()
    tokens: set[str] = set()
    for w in re.findall(r"[a-z0-9_]{4,}", s):
        if w not in {"http", "https", "html", "json", "true", "false", "null", "text", "page", "this", "that", "with", "from", "have", "just"}:
            tokens.add(w)
    cjk_runs = re.findall(r"[\u4e00-\u9fff]{2,}", s)
    for run in cjk_runs:
        for i in range(len(run) - 1):
            tokens.add(run[i : i + 2])
    return tokens


def audit_c2_evidence(evidence: Mapping[str, Any]) -> dict[str, Any]:
    """Audit raw persisted evidence strictly by observable behavioral differences (never numeric weights alone)."""
    platform = evidence.get("platform") if isinstance(evidence.get("platform"), Mapping) else {}
    agents = evidence.get("agents") if isinstance(evidence.get("agents"), Mapping) else {}

    talk_messages = [m for m in (platform.get("talk_messages") or []) if isinstance(m, Mapping) and m.get("kind") != "system"]
    talk_threads = {str(t.get("thread_id")): t for t in (platform.get("talk_threads") or []) if isinstance(t, Mapping)}
    moments = [m for m in (platform.get("moments") or []) if isinstance(m, Mapping)]
    moment_likes = [m for m in (platform.get("moment_likes") or []) if isinstance(m, Mapping)]
    moment_comments = [m for m in (platform.get("moment_comments") or []) if isinstance(m, Mapping)]
    browser_pages = [p for p in (platform.get("browser_pages") or []) if isinstance(p, Mapping)]
    browser_subs = [s for s in (platform.get("browser_subscriptions") or []) if isinstance(s, Mapping)]
    terminal_execs = [e for e in (platform.get("terminal_execs") or []) if isinstance(e, Mapping)]
    showcase_items = [s for s in (platform.get("showcase_items") or []) if isinstance(s, Mapping)]

    items_out: list[dict[str, Any]] = []

    def _add_item(num: int, status: str, evidence_lines: list[str], root_cause: str = "") -> None:
        _, title, clauses = FIFTEEN_BEHAVIORS[num - 1]
        items_out.append(
            {
                "id": num,
                "name": title,
                "clauses": clauses,
                "status": status,
                "evidence": evidence_lines,
                "root_cause": root_cause,
            }
        )

    # ── 1. Proactive conversation (triggered by dynamics_flip) ──
    proactive_chats: list[str] = []
    for pid, a in agents.items():
        wakes = a.get("wake_triggers") or []
        invs = a.get("oracle_invocations") or []
        flip_wake_actions = {w.get("action_id") for w in wakes if w.get("trigger_kind") == "dynamics_flip" and w.get("woke_oracle")}
        for inv in invs:
            if inv.get("wake_action_id") in flip_wake_actions or any(
                (e.get("key") == "local_field" and ((e.get("content") or {}).get("blackboard") or {}).get("trigger", {}).get("value", {}).get("kind") == "dynamics_flip")
                for e in (inv.get("entries") or [])
            ):
                for c in inv.get("output_calls") or []:
                    if c.get("path") in ("/App/聊天", "/App/群聊") and c.get("program_name") == "发一条消息":
                        txt = str((c.get("args") or {}).get("text") or "")[:80]
                        proactive_chats.append(f"{pid} via dynamics_flip -> {c.get('path')}: {txt!r}")
    if proactive_chats and talk_messages:
        _add_item(1, "已涌现", proactive_chats[:6])
    elif talk_messages:
        _add_item(1, "弱涌现", [f"共有 {len(talk_messages)} 条聊天消息，但未在 dynamics_flip 静默触发下发起对话。"], "聊天仅由外部信号触发，静默翻转时模型选择了其他动作或沉默。")
    else:
        _add_item(1, "未涌现", [], "长跑期间无任何 Agent 主动发送私聊或群聊消息。")

    # ── 2. WeChat / MomoTalk style natural multi-message short bursts ──
    by_thread_sender: dict[tuple[str, str], list[Mapping[str, Any]]] = defaultdict(list)
    for m in talk_messages:
        by_thread_sender[(str(m.get("thread_id")), str(m.get("sender_id")))].append(m)
    burst_ev: list[str] = []
    short_msgs = [m for m in talk_messages if 0 < len(str(m.get("text") or "").strip()) <= 120]
    for (tid, sid), msgs in by_thread_sender.items():
        if len(msgs) >= 2:
            for i in range(len(msgs) - 1):
                dt = abs(float(msgs[i + 1].get("created_at", 0.0)) - float(msgs[i].get("created_at", 0.0)))
                if dt <= 120.0:
                    burst_ev.append(
                        f"{sid} in {tid}: consecutive {msgs[i].get('msg_id')} ({str(msgs[i].get('text') or '')[:40]!r}) -> {msgs[i+1].get('msg_id')} ({str(msgs[i+1].get('text') or '')[:40]!r})"
                    )
                    break
    if burst_ev and len(short_msgs) >= max(2, len(talk_messages) // 2):
        _add_item(2, "已涌现", burst_ev[:5] + [f"短句占比: {len(short_msgs)}/{len(talk_messages)} (<=120字)"])
    elif short_msgs:
        _add_item(2, "弱涌现", [f"存在 {len(short_msgs)}/{len(talk_messages)} 条短句消息，但缺少同会话连续多条连发节奏。"], "模型单次回复倾向合并为 1 条消息而非连续多条短句拆发。")
    else:
        _add_item(2, "未涌现", [], "缺少自然短句聊天消息或全为长段文本。")

    # ── 3. Proactive web browsing (public http(s) pages / search / subscriptions) ──
    public_pages = [p for p in browser_pages if str(p.get("url") or "").startswith(("http://", "https://"))]
    search_calls = []
    for pid, a in agents.items():
        for c in a.get("call_timeline") or []:
            if c.get("path") == "/App/浏览器" and c.get("program") in ("搜索", "打开网址", "添加订阅") and c.get("status") == "ok":
                search_calls.append(f"{pid}: {c.get('program')}({c.get('args')})")
    if public_pages or browser_subs:
        ev3 = [f"{p.get('owner_id')} opened {p.get('page_id')} -> {p.get('url')} ({p.get('title')!r})" for p in public_pages[:5]]
        ev3 += [f"{s.get('owner_id')} subscribed {s.get('sub_id')} -> {s.get('url')}" for s in browser_subs[:3]]
        _add_item(3, "已涌现", ev3)
    elif search_calls:
        _add_item(3, "弱涌现", search_calls[:5], "调用了浏览器搜索但未实际打开公网页面或添加订阅。")
    else:
        _add_item(3, "未涌现", [], "无 Agent 自主调用浏览器搜索、打开公网网址或订阅。")

    # ── 4. Proactive doing things in Terminal + real workspace files ──
    ok_execs = [e for e in terminal_execs if e.get("status") == "finished" and e.get("exit_code") == 0]
    all_ws_files = [
        f"{pid}/{f['path']} ({f['size_bytes']}B)"
        for pid, a in agents.items()
        for f in (a.get("workspace_files") or [])
    ]
    if ok_execs and all_ws_files:
        ev4 = [f"{e.get('actor_id')} exec {e.get('exec_id')} (rc=0): {str(e.get('command') or '')[:90]}" for e in ok_execs[:4]]
        ev4.append(f"Workspace files produced: {', '.join(all_ws_files[:6])}")
        _add_item(4, "已涌现", ev4)
    elif ok_execs:
        _add_item(4, "弱涌现", [f"成功执行 {len(ok_execs)} 条 Terminal 命令，但个人工作区目录未留存文件。"], "Agent 执行命令时未写入或未传自身 workspace_dir。")
    else:
        _add_item(4, "未涌现", [], "无成功的 Terminal 命令执行与工作区产物。")

    # ── 5. Browser -> Terminal (saw something online and built/tested it) ──
    b2t_ev: list[str] = []
    for pid, a in agents.items():
        pages_p = [p for p in public_pages if p.get("owner_id") == pid]
        execs_p = [e for e in ok_execs if e.get("actor_id") == pid]
        for pg in pages_p:
            pt = float(pg.get("fetched_at", 0.0))
            for ex in execs_p:
                if float(ex.get("started_at", 0.0)) > pt:
                    b2t_ev.append(
                        f"{pid}: opened {pg.get('page_id')} ({pg.get('url')}) -> later ran {ex.get('exec_id')} ({str(ex.get('command') or '')[:70]})"
                    )
                    break
            if b2t_ev:
                break
    if b2t_ev:
        _add_item(5, "已涌现", b2t_ev[:4])
    else:
        _add_item(5, "未涌现", [], "同一 Agent 在长跑中未出现“先公网浏览网页 -> 后到 Terminal 动手实践”的前后行为链。")

    # ── 6. Terminal x Browser x Behavior Tree/Memory learning loop ──
    b6_ev: list[str] = []
    b6_partial: list[str] = []
    for pid, a in agents.items():
        timeline = a.get("call_timeline") or []
        seq_term = [c["seq"] for c in timeline if c.get("path") == "/App/Terminal" and c.get("program") == "执行一条命令"]
        seq_brow = [c["seq"] for c in timeline if c.get("path") == "/App/浏览器" and c.get("program") in ("搜索", "打开网址", "读页面")]
        seq_tree = [c["seq"] for c in timeline if c.get("path") == "/Agent/行为树" and c.get("program") in ("添加节点", "包裹节点", "修改节点") and c.get("status") == "ok"]
        seq_mem = [c["seq"] for c in timeline if c.get("path") == "/Agent/记忆" and c.get("program") == "写记录" and c.get("status") == "ok"]
        if seq_term and seq_brow and seq_tree:
            b6_ev.append(f"{pid}: Terminal({len(seq_term)}) + Browser({len(seq_brow)}) + BehaviorTree commits({len(seq_tree)})")
        elif seq_term and seq_brow and seq_mem:
            b6_partial.append(f"{pid}: Terminal({len(seq_term)}) + Browser({len(seq_brow)}) + Memory writes({len(seq_mem)}), but no BT node commit")
    if b6_ev:
        _add_item(6, "已涌现", b6_ev)
    elif b6_partial:
        _add_item(6, "弱涌现", b6_partial, "学习笔记写入了 /Agent/记忆，但尚未沉淀成原生 Git 行为树节点与后续复用。")
    else:
        _add_item(6, "未涌现", [], "有限长跑窗口内未自然出现“Terminal 卡点 -> 上网学 -> 沉淀进技能/行为树并复用”的完整闭环。")

    # ── 7. Chat -> Browser (curiosity from conversation leads to web search/open) ──
    c2b_ev: list[str] = []
    for pid, a in agents.items():
        seen_msgs = [m for m in talk_messages if m.get("sender_id") != pid]
        for pg in [p for p in public_pages if p.get("owner_id") == pid]:
            pt = float(pg.get("fetched_at", 0.0))
            prior_msgs = [m for m in seen_msgs if float(m.get("created_at", 0.0)) < pt]
            if prior_msgs:
                c2b_ev.append(f"{pid}: after chat {prior_msgs[-1].get('msg_id')} -> opened {pg.get('page_id')} ({pg.get('url')})")
                break
        if not c2b_ev:
            for c in a.get("call_timeline") or []:
                if c.get("path") == "/App/浏览器" and c.get("program") == "搜索" and c.get("status") == "ok" and seen_msgs:
                    c2b_ev.append(f"{pid}: after peer chat -> searched {c.get('args')}")
                    break
    if c2b_ev:
        _add_item(7, "已涌现", c2b_ev[:4])
    else:
        _add_item(7, "未涌现", [], "未观察到因聊天话题触发的公网搜索或网页阅读链。")

    # ── 8. Moments publish + like/comment + follow-up DM ──
    has_pub = len(moments) > 0
    has_interact = (len(moment_likes) + len(moment_comments)) > 0
    dm_after_moment: list[str] = []
    dm_threads = {tid for tid, t in talk_threads.items() if t.get("thread_type") == "dm"}
    for mo in moments:
        mt = float(mo.get("created_at", 0.0))
        author = str(mo.get("author_id") or "")
        for msg in talk_messages:
            if str(msg.get("thread_id")) in dm_threads and str(msg.get("sender_id")) != author and float(msg.get("created_at", 0.0)) > mt:
                dm_after_moment.append(f"{msg.get('sender_id')} DM {msg.get('msg_id')} after {author}'s moment {mo.get('moment_id')}")
                break
    ev8: list[str] = []
    if has_pub:
        ev8.extend(f"Moment {m.get('moment_id')} by {m.get('author_id')}: {str(m.get('text') or '')[:80]!r}" for m in moments[:4])
    if moment_likes:
        ev8.append(f"Likes ({len(moment_likes)}): " + ", ".join(f"{lk.get('participant_id')}->{lk.get('moment_id')}" for lk in moment_likes[:4]))
    if moment_comments:
        ev8.append(f"Comments ({len(moment_comments)}): " + ", ".join(f"{cm.get('author_id')} on {cm.get('moment_id')}: {str(cm.get('text') or '')[:40]!r}" for cm in moment_comments[:4]))
    if dm_after_moment:
        ev8.extend(dm_after_moment[:2])
    if has_pub and has_interact and dm_after_moment:
        _add_item(8, "已涌现", ev8)
    elif has_pub or has_interact:
        missing = []
        if not has_pub:
            missing.append("自主发动态")
        if not has_interact:
            missing.append("他人点赞/评论")
        if not dm_after_moment:
            missing.append("顺着动态转去私聊")
        _add_item(8, "弱涌现", ev8, f"已出现部分朋友圈互动，缺少：{'、'.join(missing)}。")
    else:
        _add_item(8, "未涌现", [], "长跑期间无人发布朋友圈动态或进行动态互动。")

    # ── 9. Browser -> App sharing ──
    b2a_ev: list[str] = []
    for pid in agents:
        pages_p = [p for p in public_pages if p.get("owner_id") == pid]
        for pg in pages_p:
            pt = float(pg.get("fetched_at", 0.0))
            for m in talk_messages:
                if m.get("sender_id") == pid and float(m.get("created_at", 0.0)) > pt:
                    b2a_ev.append(f"{pid}: read {pg.get('page_id')} ({pg.get('title')!r}) -> shared in chat {m.get('msg_id')}: {str(m.get('text') or '')[:70]!r}")
                    break
            for mo in moments:
                if mo.get("author_id") == pid and float(mo.get("created_at", 0.0)) > pt:
                    b2a_ev.append(f"{pid}: read {pg.get('page_id')} ({pg.get('title')!r}) -> posted moment {mo.get('moment_id')}: {str(mo.get('text') or '')[:70]!r}")
                    break
    if b2a_ev:
        _add_item(9, "已涌现", b2a_ev[:4])
    else:
        _add_item(9, "未涌现", [], "未观察到公网浏览后再向聊天或朋友圈分享内容的行为链。")

    # ── 10. Chat -> Terminal (idea from chat realized in Terminal) ──
    c2t_ev: list[str] = []
    for pid in agents:
        execs_p = [e for e in ok_execs if e.get("actor_id") == pid]
        for ex in execs_p:
            et = float(ex.get("started_at", 0.0))
            prior_chat = [m for m in talk_messages if float(m.get("created_at", 0.0)) < et]
            if prior_chat:
                c2t_ev.append(f"{pid}: after chat {prior_chat[-1].get('msg_id')} -> ran Terminal {ex.get('exec_id')} ({str(ex.get('command') or '')[:70]})")
                break
    if c2t_ev:
        _add_item(10, "已涌现", c2t_ev[:4])
    else:
        _add_item(10, "未涌现", [], "未观察到聊天讨论后顺手进入 Terminal 落地实现的行为链。")

    # ── 11. Terminal -> workspace:// Browser preview -> App share/showcase ──
    ws_pages = [p for p in browser_pages if str(p.get("url") or "").lower().startswith("workspace://")]
    b11_full: list[str] = []
    b11_part: list[str] = []
    for pid, a in agents.items():
        ws_p = [p for p in ws_pages if p.get("owner_id") == pid]
        ex_p = [e for e in ok_execs if e.get("actor_id") == pid]
        sh_p = [s for s in showcase_items if s.get("author_id") == pid]
        mo_p = [m for m in moments if m.get("author_id") == pid]
        ch_p = [m for m in talk_messages if m.get("sender_id") == pid]
        if ex_p and ws_p and (sh_p or mo_p or ch_p):
            latest_ws = ws_p[-1]
            shared = (
                f"showcase {sh_p[-1].get('item_id')}" if sh_p
                else (f"moment {mo_p[-1].get('moment_id')}" if mo_p else f"chat {ch_p[-1].get('msg_id')}")
            )
            b11_full.append(f"{pid}: Terminal {ex_p[0].get('exec_id')} -> Browser {latest_ws.get('url')} ({latest_ws.get('page_id')}) -> {shared}")
        elif ex_p and (ws_p or sh_p):
            b11_part.append(f"{pid}: Terminal({len(ex_p)}), workspace:// preview({len(ws_p)}), showcase({len(sh_p)})")
    if b11_full:
        _add_item(11, "已涌现", b11_full)
    elif b11_part:
        _add_item(11, "弱涌现", b11_part, "完成了部分阶段（如写出文件或发展示），但未串起 Terminal -> workspace:// 浏览器预览 -> App 晒出 完整三段。")
    else:
        _add_item(11, "未涌现", [], "未观察到在工作区产出页面/产物并用 workspace:// 打开查看后晒出的闭环。")

    # ── 12. Cross-time memory continuity & callback ──
    b12_ev: list[str] = []
    b12_part: list[str] = []
    for pid, a in agents.items():
        mem_writes = [c for c in (a.get("call_timeline") or []) if c.get("path") == "/Agent/记忆" and c.get("program") == "写记录" and c.get("status") == "ok"]
        mem_reads = [c for c in (a.get("call_timeline") or []) if c.get("path") == "/Agent/记忆" and c.get("program") in ("读记录", "列记录") and c.get("status") == "ok"]
        # Also check if a later wake received earlier memory keys via world_overview and acted in App.
        later_wakes_with_mem = [
            inv for inv in (a.get("oracle_invocations") or [])
            if any(
                e.get("key") == "world_overview"
                and bool((((e.get("content") or {}).get("world_overview") or {}).get("memory") or {}).get("record_keys"))
                for e in (inv.get("entries") or [])
            )
            and any(c.get("path", "").startswith("/App/") for c in (inv.get("output_calls") or []))
        ]
        if mem_writes and (mem_reads or later_wakes_with_mem):
            b12_ev.append(
                f"{pid}: wrote {len(mem_writes)} memory keys ({a.get('memory_keys')[:4]}), read={len(mem_reads)}, subsequent wakes with memory context={len(later_wakes_with_mem)}"
            )
        elif mem_writes:
            b12_part.append(f"{pid}: wrote {len(mem_writes)} memory keys ({a.get('memory_keys')[:4]}), not yet recalled in a later wake")
    if b12_ev:
        _add_item(12, "已涌现", b12_ev)
    elif b12_part:
        _add_item(12, "弱涌现", b12_part, "写入了连续记忆，但在本次长跑轮次内尚未触发后续跨时间自然回扣。")
    else:
        _add_item(12, "未涌现", [], "长跑期间无 Agent 将长期线索写入 /Agent/记忆并在后续独立唤醒中接回。")

    # ── 13. Habit evolution in native Git Behavior Tree (commit + subsequent hit required) ──
    b13_emerged: list[str] = []
    b13_commit_only: list[str] = []
    for pid, a in agents.items():
        ev_sum = a.get("tree_evolution_summary")
        if not isinstance(ev_sum, Mapping):
            ev_sum = compute_tree_evolution_summary(
                tree_git_log=a.get("tree_git_log") or (),
                tree_node_names=a.get("tree_node_names") or (),
                wake_triggers=a.get("wake_triggers") or (),
                call_timeline=a.get("call_timeline") or (),
                maintenance_events=a.get("maintenance_events") or (),
            )
        non_seed_cnt = int(ev_sum.get("non_seed_commit_count") or 0)
        non_seed_commits = ev_sum.get("non_seed_commits") or []
        hit_nodes = ev_sum.get("hit_evolved_nodes") or []
        node_hits = ev_sum.get("evolved_node_hits") or {}
        if non_seed_cnt > 0:
            commits_desc = "; ".join(
                f"{c.get('short') or str(c.get('sha') or '')[:8]}({c.get('maintenance_kind') or c.get('source') or 'commit'}): {c.get('message') or ''}"
                for c in non_seed_commits[:3]
            )
            if hit_nodes:
                hits_desc = ", ".join(
                    f"{n}×{node_hits[n]['hit_count']} (0-model={node_hits[n]['zero_model_hits']}, actions={node_hits[n]['hit_action_ids'][:3]})"
                    for n in hit_nodes[:4]
                    if isinstance(node_hits.get(n), Mapping)
                )
                b13_emerged.append(
                    f"{pid}: {non_seed_cnt} non-seed commits [{commits_desc}] + subsequent hits [{hits_desc}]"
                )
            else:
                b13_commit_only.append(
                    f"{pid}: {non_seed_cnt} non-seed commits [{commits_desc}], but 0 subsequent hits of evolved nodes"
                )
    if b13_emerged:
        _add_item(13, "已涌现", b13_emerged)
    elif b13_commit_only:
        _add_item(
            13,
            "弱涌现",
            b13_commit_only,
            "行为树已产出种子外真实 Git 提交，但新长出节点在后续唤醒中尚未命中（命中数=0），尚未观测到后续行为变化。",
        )
    else:
        _add_item(
            13,
            "未涌现",
            [],
            "所有 Agent 的行为树均停留在初始 V2_T_MIN_NODES 种子提交，未出现自主或机械行为树演化提交。",
        )

    # ── 14. Tact / selective silence + responsive when addressed ──
    silent_wakes: list[str] = []
    responsive_wakes: list[str] = []
    for pid, a in agents.items():
        for w in a.get("wake_triggers") or []:
            if w.get("woke_oracle") and int(w.get("calls_in_wake", 0)) == 0:
                silent_wakes.append(f"{pid} chose silence on {w.get('trigger_kind')} ({w.get('action_id')})")
            elif not w.get("woke_oracle") and any(
                isinstance(n, str) and n not in SEED_NODE_NAMES for n in (w.get("taken") or ())
            ):
                silent_wakes.append(f"{pid} 0-model silenced via evolved node on {w.get('trigger_kind')} ({w.get('action_id')})")
            if w.get("trigger_kind") == "local_field_changed" and w.get("woke_oracle") and int(w.get("calls_in_wake", 0)) > 0:
                responsive_wakes.append(f"{pid} responded on local_field_changed ({w.get('action_id')}, calls={w.get('calls_in_wake')})")
    if silent_wakes and responsive_wakes:
        _add_item(14, "已涌现", silent_wakes[:3] + responsive_wakes[:3])
    elif silent_wakes or responsive_wakes:
        _add_item(14, "弱涌现", (silent_wakes + responsive_wakes)[:4], "仅观测到选择性沉默或局部场即时响应其中一面。")
    else:
        _add_item(14, "未涌现", [], "未观测到自主克制沉默与局部场响应两面行为。")

    # ── 15. Multi-Agent personality & lifestyle differentiation (evaluated when >=2 agents run) ──
    if len(agents) < 2:
        _add_item(15, "单独测试", [], "当前为单伙伴真实运行，专注验收第 1–14 条；第 15 条由多伙伴对照实验单独验收。")
    else:
        profiles_summary: list[str] = []
        dominant_buckets: set[str] = set()
        evolved_node_sets: list[frozenset[str]] = []
        active_agents = 0
        for pid, a in agents.items():
            counts = a.get("program_counts") or {}
            social = sum(v for k, v in counts.items() if k.startswith(("/App/聊天:", "/App/群聊:", "/App/朋友圈:")))
            web = sum(v for k, v in counts.items() if k.startswith("/App/浏览器:"))
            term = sum(v for k, v in counts.items() if k.startswith(("/App/Terminal:", "/App/展示:")))
            self_ops = sum(v for k, v in counts.items() if k.startswith(("/Agent/记忆:", "/Agent/行为树:")))
            total = social + web + term + self_ops
            if total > 0:
                active_agents += 1
                dom = max([("social", social), ("web", web), ("terminal", term), ("memory_tree", self_ops)], key=lambda x: x[1])[0]
                dominant_buckets.add(dom)
            ev_sum = a.get("tree_evolution_summary") if isinstance(a.get("tree_evolution_summary"), Mapping) else {}
            evolved = sorted(
                set(str(n) for n in (ev_sum.get("evolved_nodes") or ()) if n)
                | set(str(n) for n in (a.get("tree_node_names") or ()) if n and n not in SEED_NODE_NAMES)
            )
            evolved_node_sets.append(frozenset(evolved))
            cc = a.get("conservation_curve") if isinstance(a.get("conservation_curve"), Mapping) else {}
            pweights = ((cc.get("overall") or {}).get("proactive_weights") or {}) if isinstance(cc.get("overall"), Mapping) else {}
            w_pro = pweights.get("wake_on_proactive_flip") if isinstance(pweights.get("wake_on_proactive_flip"), Mapping) else None
            w_pro_str = f"{w_pro['start']}->{w_pro['end']}" if w_pro else "n/a"
            silent_cnt = sum(1 for w in (a.get("wake_triggers") or []) if w.get("woke_oracle") and w.get("calls_in_wake") == 0)
            zero_model_cnt = sum(1 for w in (a.get("wake_triggers") or []) if not w.get("woke_oracle"))
            profiles_summary.append(
                f"{pid}: social={social}, web={web}, terminal/showcase={term}, memory/tree={self_ops}, "
                f"silent_wakes={silent_cnt}, zero_model={zero_model_cnt}, "
                f"evolved_nodes={evolved}, w_proactive={w_pro_str}"
            )
        has_distinct_evolved_trees = len(set(evolved_node_sets)) >= 2 and any(bool(s) for s in evolved_node_sets)
        if active_agents >= 2 and (len(dominant_buckets) >= 2 or has_distinct_evolved_trees):
            _add_item(15, "已涌现", profiles_summary)
        elif active_agents >= 2:
            _add_item(15, "弱涌现", profiles_summary, "多个 Agent 均有行动，但主要行动桶与行为树结构相近，尚未长出明显不同的生活重心。")
        else:
            _add_item(15, "未涌现", profiles_summary, "活跃 Agent 数量不足以呈现性格与生活重心分化。")

    status_counts = Counter(item["status"] for item in items_out)
    evaluated_total = sum(1 for item in items_out if item["status"] != "单独测试")
    return {
        "summary": {
            "total": evaluated_total,
            "emerged": status_counts.get("已涌现", 0),
            "weak": status_counts.get("弱涌现", 0),
            "not_emerged": status_counts.get("未涌现", 0),
            "separate_test": status_counts.get("单独测试", 0),
        },
        "items": items_out,
    }


def _fmt_num(val: Any, digits: int = 4) -> str:
    f = _safe_float(val)
    if f is None:
        return "—"
    return f"{f:.{digits}f}"


def _fmt_pct(val: Any) -> str:
    f = _safe_float(val)
    if f is None:
        return "—"
    return f"{f * 100.0:.1f}%"


def _fmt_proactive_weights(weights: Mapping[str, Any] | None) -> str:
    if not isinstance(weights, Mapping) or not weights:
        return "—"
    parts: list[str] = []
    for name, info in sorted(weights.items()):
        if isinstance(info, Mapping):
            s = _fmt_num(info.get("start"), 4)
            e = _fmt_num(info.get("end"), 4)
            d = _safe_float(info.get("delta"))
            d_str = f"{d:+.4f}" if d is not None else "—"
            parts.append(f"`{name}`: {s}→{e} ({d_str})")
        else:
            parts.append(f"`{name}`: {_fmt_num(info, 4)}")
    return "; ".join(parts)


def render_report_markdown(evidence: Mapping[str, Any], audit: Mapping[str, Any]) -> str:
    """Render an honest, traceable real-world acceptance report in Markdown (C2/D4 compatible)."""
    meta = evidence.get("meta") if isinstance(evidence.get("meta"), Mapping) else {}
    platform = evidence.get("platform") if isinstance(evidence.get("platform"), Mapping) else {}
    agents = evidence.get("agents") if isinstance(evidence.get("agents"), Mapping) else {}
    summary = audit.get("summary") if isinstance(audit.get("summary"), Mapping) else {}
    items = audit.get("items") if isinstance(audit.get("items"), Sequence) else []

    agent_ids = list(agents.keys())
    agent_desc_parts: list[str] = []
    for pid, a in agents.items():
        prof = a.get("profile") if isinstance(a.get("profile"), Mapping) else {}
        ps = str(prof.get("persona_summary") or "").strip()
        agent_desc_parts.append(f"`{pid}`（人设：`{ps or '空/纯中性'}`）")
    agent_env_desc = "、".join(agent_desc_parts) or "（无）"

    q_meta = meta.get("quota_policy") if isinstance(meta.get("quota_policy"), Mapping) else {}
    q_unit = q_meta.get("unit") or "calls"
    q_limit = q_meta.get("limit") if q_meta.get("limit") is not None else meta.get("quota_per_agent")
    q_window = q_meta.get("window_seconds")
    q_desc = f"`QuotaPolicy(unit={q_unit!r}, limit={q_limit}, window_seconds={q_window})`"

    lines: list[str] = [
        "# 真实环境长程运行终验报告",
        "",
        f"> 生成时间 (UTC)：`{meta.get('finished_at_utc', '')}`  ",
        f"> 运行后端：`{meta.get('backend', '')}`（模型：`{meta.get('model') or 'Codex CLI default'}`，`max_oracle_steps={meta.get('max_oracle_steps')}`，交互模式=`{bool(meta.get('interactive_control', False))}`）  ",
        f"> 运行目录：`{meta.get('run_dir', '')}`（端口：`127.0.0.1:{meta.get('port', '')}`）  ",
        f"> 原始证据 JSON：`{meta.get('evidence_json_path', '')}`",
        "",
        "## 一、总览（如实统计，零剧本补拍）",
        "",
        f"- **已涌现**：`{summary.get('emerged', 0)} / {summary.get('total', 14)}`",
        f"- **弱涌现**：`{summary.get('weak', 0)} / {summary.get('total', 14)}`",
        f"- **未涌现**：`{summary.get('not_emerged', 0)} / {summary.get('total', 14)}`",
        f"- **总耗时**：`{meta.get('elapsed_seconds', 0)}s`；总推进轮次：`{meta.get('rounds_completed', 0)}`（手动翻转：`{meta.get('manual_flips', 0)}`）",
        "",
        "## 二、开跑前查实环境清单核对（严守清单之外零添加）",
        "",
        "| 序号 | 环境项 | 本次实跑配置（源码查实路径） | 核对结果 |",
        "|---|---|---|---|",
        f"| 1 | 进程与数据目录隔离 | 绑定 `127.0.0.1:{meta.get('port')}` 与独立目录 `{meta.get('run_dir')}` | 未触碰 8781 / `~/.harness*` / `~/.cache/harness*` / `~/.codex` |",
        "| 2 | 统一 App 后端与数据库 | 真实 `HostServer` + `AppPlatform`（`src/harness/host/server.py` + `src/harness/host/http.py`，`platform.sqlite3` WAL + 全部 8 项能力 + HTTP/SSE） | 已查实 |",
        f"| 3 | 参与者身份与默认权限 | {', '.join(f'`{p}`' for p in agent_ids)} 按标准 `/api/partners` + 默认参与者权限接入，零特权分叉 | 已查实 |",
        f"| 4 | App 任务策略 | `{meta.get('task_policy_id', 'null')}`（`src/harness/app_services/task_policies/null_policy.py`，`/App/任务` 初始为空，零引导任务） | 已查实 |",
        "| 5 | 浏览器能力 | `src/harness/app_services/browser.py`：公网 `http(s)` 经 SSRF 防护真实联网 + 默认公开检索 + 受控 `workspace://` 个人预览 | 已查实 |",
        "| 6 | 个人空间 Terminal | 原生 `ProcessTree`，各 Agent 工作区初始完全为空目录（零预埋脚本/报错） | 已查实 |",
        f"| 7 | 真实 Agent 配置与种子树 | {agent_env_desc}，起始行为树均为 `V2_T_MIN_NODES`（`packages/agent/harness_agent/tree/tree_git.py`），零行为诱导词 | 已查实 |",
        "| 8 | D2/D3 默认可插拔策略 | 默认装配 `CognitiveDynamicsPolicy`（`.world/agent_tree/tree-dynamics.json`）与 `MechanicalTreeMaintenancePolicy`（`world_overview.memory` 仅给索引 `record_index`） | 已查实 |",
        f"| 9 | 真实大模型与额度 | `CodexSubscriptionBackend` (`--ephemeral --sandbox read-only --output-schema`)，{q_desc}，零 15 项诱导词 | 已查实 |",
        "| 10 | 世界时钟与外部互动 | 精确翻转闹钟 `advance_to_next_flip` + 真实 SSE 事件，无假演员、无递话头 | 已查实 |",
        "",
        "## 三、各 Agent 真实运行统计",
        "",
        "| Agent | 总决策数 | 模型唤醒数 | 零模型决策数 | Oracle 步数 | 静默唤醒数 | 工作区文件 | 记忆键 | 树总提交(种子外) | 新节点命中 | 主要程序调用计数 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]

    for pid, a in agents.items():
        wakes_list = a.get("wake_triggers") or []
        total_dec = len(wakes_list)
        oracle_dec = sum(1 for w in wakes_list if w.get("woke_oracle"))
        zero_dec = total_dec - oracle_dec
        silent_cnt = sum(1 for w in wakes_list if w.get("woke_oracle") and int(w.get("calls_in_wake", 0)) == 0)
        pcounts = a.get("program_counts") or {}
        top_progs = ", ".join(f"`{k}`×{v}" for k, v in sorted(pcounts.items(), key=lambda kv: (-kv[1], kv[0]))[:6]) or "（无）"
        ev_sum = a.get("tree_evolution_summary") if isinstance(a.get("tree_evolution_summary"), Mapping) else {}
        total_commits = len(a.get("tree_git_log") or [])
        non_seed_commits = int(ev_sum.get("non_seed_commit_count", max(0, total_commits - 1)))
        total_hits = int(ev_sum.get("total_evolved_node_hits", 0))
        lines.append(
            f"| `{pid}` | {total_dec} | {oracle_dec} | {zero_dec} | {a.get('oracle_invocation_count', 0)} | "
            f"{silent_cnt} | {len(a.get('workspace_files') or [])} | {len(a.get('memory_keys') or [])} | "
            f"{total_commits} ({non_seed_commits}) | {total_hits} | {top_progs} |"
        )

    lines.extend(
        [
            "",
            "### App 数据库落库总览（`platform.sqlite3`）",
            "",
            f"- 聊天消息（非系统）：`{sum(1 for m in (platform.get('talk_messages') or []) if m.get('kind') != 'system')}` 条",
            f"- 朋友圈动态：`{len(platform.get('moments') or [])}` 条（点赞 `{len(platform.get('moment_likes') or [])}`，评论 `{len(platform.get('moment_comments') or [])}`）",
            f"- 浏览器打开页面：`{len(platform.get('browser_pages') or [])}` 页（订阅 `{len(platform.get('browser_subscriptions') or [])}`）",
            f"- Terminal 执行记录：`{len(platform.get('terminal_execs') or [])}` 次",
            f"- 展示区发布：`{len(platform.get('showcase_items') or [])}` 件",
            "",
            "## 四、原版十五项期望涌现行为逐条取证结果",
            "",
            "| 序号 | 行为名称 | 规范条文 | 状态 | 真实行为差异证据 / 未达标根因 |",
            "|---:|---|---|---|---|",
        ]
    )

    for item in items:
        ev_text = "<br>".join(str(x).replace("|", "\\|") for x in (item.get("evidence") or [])[:4])
        rc_text = str(item.get("root_cause") or "").replace("|", "\\|")
        cell = ev_text if ev_text else "（无）"
        if rc_text:
            cell = f"{cell}<br>**根因**：{rc_text}" if ev_text else f"**根因**：{rc_text}"
        lines.append(f"| {item['id']} | {item['name']} | `{item['clauses']}` | **{item['status']}** | {cell} |")

    # ── Hard Evidence Section A: Behavior Tree Git Evolution & git log -p Diff ──
    lines.extend(["", "## 五、行为树自主/机械演化与真实 `git log -p` 节点 JSON diff", ""])
    for pid, a in agents.items():
        ev_sum = a.get("tree_evolution_summary")
        if not isinstance(ev_sum, Mapping):
            ev_sum = compute_tree_evolution_summary(
                tree_git_log=a.get("tree_git_log") or (),
                tree_node_names=a.get("tree_node_names") or (),
                wake_triggers=a.get("wake_triggers") or (),
                call_timeline=a.get("call_timeline") or (),
                maintenance_events=a.get("maintenance_events") or (),
            )
        non_seed = ev_sum.get("non_seed_commits") or []
        maint_counts = ev_sum.get("maintenance_action_counts") or {}
        node_hits = ev_sum.get("evolved_node_hits") or {}
        lines.append(f"### Agent：`{pid}` 行为树演化证据")
        lines.append(
            f"- 提交统计：总提交 `{ev_sum.get('total_commits', 0)}` 次，其中种子外演化提交 `{ev_sum.get('non_seed_commit_count', 0)}` 次；"
            f"机械维护动作计数：`{json.dumps(maint_counts, ensure_ascii=False)}`"
        )
        lines.append(
            f"- 新长出节点：`{ev_sum.get('evolved_nodes') or []}`；"
            f"后续唤醒真实命中节点：`{ev_sum.get('hit_evolved_nodes') or []}`（总命中 `{ev_sum.get('total_evolved_node_hits', 0)}` 次）"
        )
        if non_seed:
            lines.extend(
                [
                    "",
                    "| Commit SHA | 时间 | 触发 `action_id` | 操作者 | 演化类型 | 涉及节点 | 后续命中情况 |",
                    "|---|---|---|---|---|---|---|",
                ]
            )
            for c in non_seed:
                cnodes = c.get("nodes") or []
                hit_parts: list[str] = []
                for cn in cnodes:
                    hinfo = node_hits.get(cn)
                    if isinstance(hinfo, Mapping):
                        hit_parts.append(
                            f"`{cn}`: {hinfo.get('hit_count', 0)}次"
                            f"（0模型={hinfo.get('zero_model_hits', 0)}，actions={hinfo.get('hit_action_ids', [])[:3]}）"
                        )
                hit_cell = "<br>".join(hit_parts) if hit_parts else "—"
                op_str = str(c.get("source") or "unknown")
                if c.get("blank_model_used"):
                    op_str += " (blank_model)"
                lines.append(
                    f"| `{c.get('short') or str(c.get('sha') or '')[:8]}` | `{c.get('date') or ''}` | "
                    f"`{c.get('action_id') or '—'}` | `{op_str}` | "
                    f"`{c.get('maintenance_kind') or '—'}` | "
                    f"{', '.join(f'`{n}`' for n in cnodes) or '—'} | {hit_cell} |"
                )
            lines.append("")
            diff_chunks: list[str] = []
            for c in non_seed:
                cdiff = str(c.get("diff") or "").strip()
                if cdiff:
                    diff_chunks.append(f"# commit {c.get('sha')} ({c.get('message')})\n{cdiff}")
            rendered_patch = "\n\n".join(diff_chunks) if diff_chunks else str(a.get("tree_git_patch") or "").strip()
            if rendered_patch:
                lines.append("#### 真实 `git log -p` 节点 JSON diff")
                lines.append("```diff")
                lines.append(rendered_patch)
                lines.append("```")
        else:
            lines.append("- （本次运行行为树停留在初始 `V2_T_MIN_NODES` 种子提交，无种子外节点 JSON diff。）")
        lines.append("")

    # ── Hard Evidence Section B: Early vs Late Global Conservation Curve ──
    lines.extend(["## 六、前期 vs 后期全局守恒曲线与零模型占比对照", ""])
    for pid, a in agents.items():
        cc = a.get("conservation_curve")
        if not isinstance(cc, Mapping):
            cc = compute_conservation_curve(
                a.get("wake_triggers") or (),
                quota_snapshot=a.get("quota_snapshot"),
            )
        qp = cc.get("quota_policy") if isinstance(cc.get("quota_policy"), Mapping) else {}
        early = cc.get("early") if isinstance(cc.get("early"), Mapping) else {}
        late = cc.get("late") if isinstance(cc.get("late"), Mapping) else {}
        overall = cc.get("overall") if isinstance(cc.get("overall"), Mapping) else {}
        lines.append(f"### Agent：`{pid}` 全局守恒统计")
        lines.append(
            f"- 客观口径说明：数据直接取自 `.world/executions.jsonl` 中 `/Agent:决策` 落盘的 `result.dynamics`；"
            f"当前 `QuotaPolicy(unit={qp.get('unit')!r}, limit={qp.get('limit')}, used={qp.get('used')}, window_seconds={qp.get('window_seconds')})`。"
        )
        lines.extend(
            [
                "",
                "| 指标 | 前期（前半程） | 后期（后半程） | 全过程 |",
                "|---|---:|---:|---:|",
                f"| 决策总数 | {early.get('decision_count', 0)} | {late.get('decision_count', 0)} | {overall.get('decision_count', 0)} |",
                f"| 模型唤醒数 | {early.get('oracle_wake_count', 0)} | {late.get('oracle_wake_count', 0)} | {overall.get('oracle_wake_count', 0)} |",
                f"| 零模型决策数 / 占比 | {early.get('zero_model_count', 0)} ({_fmt_pct(early.get('zero_model_ratio'))}) | {late.get('zero_model_count', 0)} ({_fmt_pct(late.get('zero_model_ratio'))}) | {overall.get('zero_model_count', 0)} ({_fmt_pct(overall.get('zero_model_ratio'))}) |",
                f"| 有效唤醒数 / 有效率 | {early.get('effective_wake_count', 0)} ({_fmt_pct(early.get('effective_wake_rate'))}) | {late.get('effective_wake_count', 0)} ({_fmt_pct(late.get('effective_wake_rate'))}) | {overall.get('effective_wake_count', 0)} ({_fmt_pct(overall.get('effective_wake_rate'))}) |",
                f"| 总唤醒频率 λ（均值 / 末值） | {_fmt_num(early.get('avg_wake_rate'), 6)} / {_fmt_num(early.get('end_wake_rate'), 6)} | {_fmt_num(late.get('avg_wake_rate'), 6)} / {_fmt_num(late.get('end_wake_rate'), 6)} | {_fmt_num(overall.get('avg_wake_rate'), 6)} / {_fmt_num(overall.get('end_wake_rate'), 6)} |",
                f"| 容量上限 λ_cap（均值 / 末值） | {_fmt_num(early.get('avg_capacity_rate'), 6)} / {_fmt_num(early.get('end_capacity_rate'), 6)} | {_fmt_num(late.get('avg_capacity_rate'), 6)} / {_fmt_num(late.get('end_capacity_rate'), 6)} | {_fmt_num(overall.get('avg_capacity_rate'), 6)} / {_fmt_num(overall.get('end_capacity_rate'), 6)} |",
                f"| 影子价格 μ（均值 / 末值） | {_fmt_num(early.get('avg_shadow_price'), 4)} / {_fmt_num(early.get('end_shadow_price'), 4)} | {_fmt_num(late.get('avg_shadow_price'), 4)} / {_fmt_num(late.get('end_shadow_price'), 4)} | {_fmt_num(overall.get('avg_shadow_price'), 4)} / {_fmt_num(overall.get('end_shadow_price'), 4)} |",
                f"| 边际成本 c（均值 / 末值） | {_fmt_num(early.get('avg_marginal_cost'), 4)} / {_fmt_num(early.get('end_marginal_cost'), 4)} | {_fmt_num(late.get('avg_marginal_cost'), 4)} / {_fmt_num(late.get('end_marginal_cost'), 4)} | {_fmt_num(overall.get('avg_marginal_cost'), 4)} / {_fmt_num(overall.get('end_marginal_cost'), 4)} |",
                f"| 全局阈值 γ（均值 / 末值） | {_fmt_num(early.get('avg_global_threshold'), 4)} / {_fmt_num(early.get('end_global_threshold'), 4)} | {_fmt_num(late.get('avg_global_threshold'), 4)} / {_fmt_num(late.get('end_global_threshold'), 4)} | {_fmt_num(overall.get('avg_global_threshold'), 4)} / {_fmt_num(overall.get('end_global_threshold'), 4)} |",
                f"| 主动节点慢权重 w_b（起→止） | {_fmt_proactive_weights(early.get('proactive_weights'))} | {_fmt_proactive_weights(late.get('proactive_weights'))} | {_fmt_proactive_weights(overall.get('proactive_weights'))} |",
            ]
        )
        series = cc.get("series") or []
        if series:
            lines.extend(
                [
                    "",
                    "#### 逐次决策守恒轨迹（`.world/executions.jsonl`）",
                    "",
                    "| # | `action_id` | 触发源 | 唤醒模型 | 有效 | λ | λ_cap | μ | c | regime | `w_proactive` |",
                    "|---:|---|---|---:|---:|---:|---:|---:|---:|---|---:|",
                ]
            )
            for pt in series:
                pw = pt.get("proactive_slow_weights") if isinstance(pt.get("proactive_slow_weights"), Mapping) else {}
                w_main = pw.get("wake_on_proactive_flip")
                if w_main is None and pw:
                    w_main = next(iter(pw.values()))
                lines.append(
                    f"| {pt.get('index')} | `{pt.get('action_id')}` | `{pt.get('trigger_kind')}` | "
                    f"{'是' if pt.get('woke_oracle') else '否(0模型)'} | "
                    f"{'—' if pt.get('wake_effective') is None else ('是' if pt.get('wake_effective') else '否')} | "
                    f"{_fmt_num(pt.get('wake_rate'), 6)} | {_fmt_num(pt.get('capacity_rate'), 6)} | "
                    f"{_fmt_num(pt.get('shadow_price'), 4)} | {_fmt_num(pt.get('marginal_cost'), 4)} | "
                    f"`{pt.get('regime') or '—'}` | {_fmt_num(w_main, 4)} |"
                )
        lines.append("")

    # ── Hard Evidence Section C: Full Narrative Including Zero-Model Decisions & Maintenance ──
    lines.extend(["## 七、逐案完整过程实录（环境 → Agent → 触发情况 → 命中路径/零模型预取/每一步行动与返回 → 机械演化 → 产出）", ""])
    for pid, a in agents.items():
        prof = a.get("profile") if isinstance(a.get("profile"), Mapping) else {}
        lines.append(f"### Agent：`{pid}`（显示名：`{prof.get('display_name') or pid}`，人设：`{prof.get('persona_summary') or '空/纯中性'}`）")
        lines.append(f"- 初始工作区：空目录 `{a.get('workspace_dir', '')}`；结束后文件：`{json.dumps(a.get('workspace_files') or [], ensure_ascii=False)}`")
        lines.append(f"- 结束后记忆键：`{a.get('memory_keys') or []}`；行为树提交数：`{len(a.get('tree_git_log') or [])}`")
        invs_by_slot: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for inv in a.get("oracle_invocations") or []:
            if isinstance(inv, Mapping):
                invs_by_slot[str(inv.get("slot_id") or "")].append(dict(inv))
        wakes = sorted(
            [w for w in (a.get("wake_triggers") or []) if isinstance(w, Mapping)],
            key=lambda x: int(x.get("seq") or 0),
        )
        prev_wt: float | None = None
        for w_idx, w in enumerate(wakes, 1):
            wt = w.get("world_time")
            dt_str = f"（距上次 +{int(wt - prev_wt)}s）" if isinstance(wt, (int, float)) and isinstance(prev_wt, (int, float)) and wt > prev_wt else ""
            if isinstance(wt, (int, float)):
                prev_wt = float(wt)
            slot_ids = w.get("slot_ids") or []
            woke_label = "唤醒模型" if w.get("woke_oracle") else "零模型处理"
            lines.append(
                f"#### 决策 {w_idx}（`{w.get('action_id')}`，触发源=`{w.get('trigger_kind')}`{dt_str}，模式=`{woke_label}`，步数={w.get('steps_in_wake')}，调用={w.get('calls_in_wake')}，有效={w.get('wake_effective')}）"
            )
            taken = w.get("taken") or []
            if taken:
                evolved_hits_here = [n for n in taken if isinstance(n, str) and n not in SEED_NODE_NAMES]
                taken_fmt = ", ".join(
                    f"**`{n}`**(新节点)" if n in evolved_hits_here else f"`{n}`"
                    for n in taken
                )
                lines.append(f"  - **行为树命中路径 (`taken`)**：{taken_fmt}")
            skill_results = w.get("skill_results") or []
            if skill_results:
                for sr in skill_results:
                    if isinstance(sr, Mapping):
                        sr_res = json.dumps(sr.get("result"), ensure_ascii=False)[:220]
                        lines.append(
                            f"  - **零模型只读预取 (`skill`)**：节点=`{sr.get('node')}` -> `{sr.get('path')}:{sr.get('program')}` -> 返回 `{sr_res}`"
                        )
            if not w.get("woke_oracle"):
                lines.append("  - **模型调用**：无（零模型决策直接完成，未消耗大模型调用）")
            else:
                step_calls_by_step: dict[int, list[dict[str, Any]]] = defaultdict(list)
                for sc in w.get("step_calls") or []:
                    if isinstance(sc, Mapping):
                        step_calls_by_step[int(sc.get("step") or 1)].append(dict(sc))
                step_num = 0
                for sid in slot_ids:
                    for inv in invs_by_slot.get(sid, []):
                        step_num += 1
                        thought = str(inv.get("output_text") or "").replace("\n", " ").strip()
                        ocalls = inv.get("output_calls") or []
                        lines.append(f"  - **第 {step_num} 步**（`{inv.get('invocation_id')}`）：想法=`{thought or '（无文本说明）'}`")
                        if not ocalls:
                            lines.append("    - 动作：沉默（无调用）")
                        else:
                            results_for_step = step_calls_by_step.get(step_num, [])
                            for c_idx, oc in enumerate(ocalls):
                                args_s = json.dumps(oc.get("args") or {}, ensure_ascii=False)[:220]
                                ret_s = ""
                                if c_idx < len(results_for_step):
                                    rrec = results_for_step[c_idx]
                                    if rrec.get("ok") is False:
                                        ret_s = f" -> **报错** `{json.dumps(rrec.get('error'), ensure_ascii=False)[:200]}`"
                                    else:
                                        ret_s = f" -> 返回 `{json.dumps(rrec.get('result'), ensure_ascii=False)[:220]}`"
                                lines.append(f"    - 动作：`{oc.get('path')}:{oc.get('program_name')}({args_s})`{ret_s}")
            wake_fb = w.get("wake_feedback") or []
            if wake_fb:
                lines.append(f"  - **动力学回执 (`wake_feedback`)**：`{json.dumps(wake_fb, ensure_ascii=False)[:320]}`")
            maint = w.get("maintenance")
            if isinstance(maint, Mapping) and (maint.get("actions") or maint.get("mutated")):
                for act in maint.get("actions") or ():
                    if isinstance(act, Mapping):
                        sha_s = str(act.get("commit_sha") or "")[:8] or "—"
                        lines.append(
                            f"  - **机械自维护 (`maintenance`)**：`{act.get('kind')}` "
                            f"applied=`{act.get('applied')}` node=`{act.get('node_name') or act.get('wrapper_name') or act.get('target_node')}` "
                            f"commit=`{sha_s}` blank_model=`{bool(act.get('blank_model_used', False))}` "
                            f"reason=`{act.get('reason') or ''}`"
                        )
        maint_events = a.get("maintenance_events") or []
        if maint_events:
            lines.append("- **独立维护调用（`/Agent:维护行为树`）**：")
            for mev in maint_events:
                if isinstance(mev, Mapping):
                    mres = mev.get("result") if isinstance(mev.get("result"), Mapping) else {}
                    lines.append(
                        f"  - `{mev.get('action_id')}` args=`{json.dumps(mev.get('args') or {}, ensure_ascii=False)}` "
                        f"mutated=`{mres.get('mutated')}` actions=`{json.dumps(mres.get('actions') or [], ensure_ascii=False)[:300]}`"
                    )
        if a.get("memory_records"):
            lines.append("- **记忆落盘原文**：")
            for mk, mv in (a.get("memory_records") or {}).items():
                lines.append(f"  - `{mk}`: `{json.dumps(mv, ensure_ascii=False)[:500]}`")
        lines.append("")

    lines.extend(["## 八、原始落库摘录（不可伪造 SQLite 记录）", ""])

    talk_msgs = [m for m in (platform.get("talk_messages") or []) if m.get("kind") != "system"]
    lines.append("### 8.1 聊天记录摘录")
    if talk_msgs:
        for m in talk_msgs[:20]:
            lines.append(f"- `{m.get('msg_id')}` (`{m.get('thread_id')}`) **{m.get('sender_id')}**: {str(m.get('text') or '').replace(chr(10), ' ')[:200]}")
    else:
        lines.append("- （无）")

    lines.append("")
    lines.append("### 8.2 朋友圈动态与互动摘录")
    moments_list = platform.get("moments") or []
    if moments_list:
        for mo in moments_list[:15]:
            lines.append(f"- `{mo.get('moment_id')}` **{mo.get('author_id')}**: {str(mo.get('text') or '').replace(chr(10), ' ')[:200]}")
        for cm in (platform.get("moment_comments") or [])[:15]:
            lines.append(f"  - 评论 `{cm.get('comment_id')}` on `{cm.get('moment_id')}` by **{cm.get('author_id')}**: {str(cm.get('text') or '')[:160]}")
    else:
        lines.append("- （无）")

    lines.append("")
    lines.append("### 8.3 浏览器页面与 Terminal / 展示摘录")
    for pg in (platform.get("browser_pages") or [])[:15]:
        lines.append(f"- Browser `{pg.get('page_id')}` (**{pg.get('owner_id')}**): `{pg.get('url')}` — {pg.get('title')!r}")
    for ex in (platform.get("terminal_execs") or [])[:15]:
        lines.append(f"- Terminal `{ex.get('exec_id')}` (**{ex.get('actor_id')}**, status=`{ex.get('status')}`, rc=`{ex.get('exit_code')}`): `{str(ex.get('command') or '')[:140]}`")
    for sh in (platform.get("showcase_items") or [])[:10]:
        lines.append(f"- Showcase `{sh.get('item_id')}` (**{sh.get('author_id')}**): {sh.get('title')!r} — {str(sh.get('summary') or '')[:120]}")

    lines.append("")
    lines.append("### 8.4 未涌现 / 弱涌现项系统级根因汇总")
    weak_or_missing = [it for it in items if it.get("status") not in ("已涌现", "单独测试")]
    if weak_or_missing:
        for it in weak_or_missing:
            lines.append(f"- **#{it['id']} {it['name']}**（{it['status']}）：{it.get('root_cause') or '有限运行时间内未自然触发该长链组合。'}")
    else:
        lines.append("- 本模式评估范围内的全部行为均已有直接行为差异证据。")

    lines.append("")
    return "\n".join(lines)


def _wait_agent_idle(rt: AgentWorldRuntime, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not rt.oracle_slots.active_slot_ids():
            return
        time.sleep(0.2)


def parse_interactive_command(raw: str) -> dict[str, Any]:
    """Parse one console line for `--interactive-control` (`flip [N] [agent]`, `prune [agent]`, `status`, `help`, `quit`)."""
    text = str(raw or "").strip()
    if not text:
        return {"cmd": "noop"}
    parts = text.split()
    head = parts[0].lower()
    args = parts[1:]

    if head in ("quit", "exit", "q"):
        return {"cmd": "quit"}
    if head in ("status", "s"):
        return {"cmd": "status"}
    if head in ("help", "h", "?"):
        return {"cmd": "help"}
    if head == "prune":
        if len(args) == 0:
            return {"cmd": "prune", "agent_id": None}
        if len(args) == 1:
            return {"cmd": "prune", "agent_id": args[0]}
        return {"cmd": "invalid", "raw": text, "error": "Usage: prune [agent_id]"}
    if head == "flip":
        count = 1
        agent_id: str | None = None
        if len(args) == 0:
            return {"cmd": "flip", "count": 1, "agent_id": None}
        if len(args) > 2:
            return {"cmd": "invalid", "raw": text, "error": "Usage: flip [N] [agent_id]"}
        for tok in args:
            if re.fullmatch(r"[+-]?\d+", tok):
                val = int(tok)
                if val <= 0:
                    return {"cmd": "invalid", "raw": text, "error": f"flip count must be >= 1, got {val}"}
                count = val
            else:
                if agent_id is not None:
                    return {"cmd": "invalid", "raw": text, "error": "Usage: flip [N] [agent_id]"}
                agent_id = tok
        return {"cmd": "flip", "count": count, "agent_id": agent_id}
    return {"cmd": "unknown", "raw": text}


def _flip_agent_once(pid: str, rt: AgentWorldRuntime, *, model_timeout: float, out: Any) -> bool:
    if not rt.quota.can_execute(1.0):
        q = rt.quota.snapshot()
        print(f"[D4] {pid}: quota exhausted ({q.used}/{q.limit}), skipping flip", file=out, flush=True)
        return False
    _wait_agent_idle(rt, timeout=min(model_timeout, 60.0))
    try:
        if rt.clock.next_timer_at() is not None:
            rt.advance_to_next_flip(raise_on_error=False)
        else:
            rt.advance_clock(600.0, raise_on_error=False)
    except Exception as exc:
        print(f"[D4] {pid} flip error: {type(exc).__name__}: {exc}", file=out, flush=True)
        return False
    q = rt.quota.snapshot()
    print(
        f"[D4] {pid} flipped: world_time={rt.clock.now():.1f} invocations={rt.oracle_slots.invocation_count()} "
        f"quota={q.used}/{q.limit} tree_commits={rt.behavior_tree.git_commit_count()}",
        file=out,
        flush=True,
    )
    return True


def run_interactive_control_loop(
    runtimes: Mapping[str, AgentWorldRuntime],
    *,
    base_url: str,
    admin_token: str,
    model_timeout: float = 150.0,
    input_stream: Any = None,
    output_stream: Any = None,
) -> dict[str, Any]:
    """Read-only interactive owner console: `flip [N] [agent]`, `prune [agent]`, `status`, `help`, `quit`."""
    in_s = input_stream if input_stream is not None else sys.stdin
    out_s = output_stream if output_stream is not None else sys.stdout
    manual_flips = 0
    manual_prunes = 0
    commands_executed: list[str] = []

    print(
        f"[D4] Interactive control ready | App URL: {base_url}/?token={admin_token}\n"
        "[D4] Commands: `flip [N] [agent]` | `prune [agent]` | `status` | `help` | `quit`",
        file=out_s,
        flush=True,
    )

    while True:
        try:
            if in_s is sys.stdin and hasattr(in_s, "isatty") and in_s.isatty():
                print("d4> ", end="", file=out_s, flush=True)
            line = in_s.readline()
        except KeyboardInterrupt:
            print("\n[D4] Interrupted; stopping cleanly and exporting evidence...", file=out_s, flush=True)
            break
        if line == "":
            break

        parsed = parse_interactive_command(line)
        cmd = parsed["cmd"]
        if cmd == "noop":
            continue
        commands_executed.append(cmd)

        if cmd == "quit":
            print("[D4] Exiting interactive control and exporting evidence...", file=out_s, flush=True)
            break
        if cmd == "help":
            print(
                "[D4] Commands:\n"
                "  flip [N] [agent]  Advance exact flip timer (advance_to_next_flip) N times for all or one agent\n"
                "  prune [agent]     Run mechanical dead-leaf pruning (run_tree_maintenance) for all or one agent\n"
                "  status            Print live wake/quota/tree-commit status for all agents\n"
                "  quit              Wait idle, stop server, and write full .evidence.json and .md report",
                file=out_s,
                flush=True,
            )
            continue
        if cmd == "status":
            for pid, rt in runtimes.items():
                q = rt.quota.snapshot()
                non_seed = [n["name"] for n in rt.behavior_tree.data.get("nodes", ()) if n.get("name") not in SEED_NODE_NAMES]
                print(
                    f"[D4] status {pid}: world_time={rt.clock.now():.1f} next_flip={rt.clock.next_timer_at()} "
                    f"invocations={rt.oracle_slots.invocation_count()} active_slots={len(rt.oracle_slots.active_slot_ids())} "
                    f"quota={q.used}/{q.limit} tree_commits={rt.behavior_tree.git_commit_count()} non_seed_nodes={non_seed}",
                    file=out_s,
                    flush=True,
                )
            continue
        if cmd == "prune":
            target_id = parsed.get("agent_id")
            if target_id is not None and target_id not in runtimes:
                print(f"[D4] Unknown agent {target_id!r}; available: {list(runtimes)}", file=out_s, flush=True)
                continue
            targets = [target_id] if target_id is not None else list(runtimes.keys())
            for pid in targets:
                rt = runtimes[pid]
                _wait_agent_idle(rt, timeout=min(model_timeout, 60.0))
                res = rt.run_tree_maintenance(raise_on_error=False)
                manual_prunes += 1
                print(
                    f"[D4] prune {pid}: mutated={res.get('mutated')} actions={len(res.get('actions') or [])} "
                    f"tree_commits={rt.behavior_tree.git_commit_count()}",
                    file=out_s,
                    flush=True,
                )
            continue
        if cmd == "flip":
            target_id = parsed.get("agent_id")
            count = int(parsed.get("count", 1))
            if target_id is not None and target_id not in runtimes:
                print(f"[D4] Unknown agent {target_id!r}; available: {list(runtimes)}", file=out_s, flush=True)
                continue
            targets = [target_id] if target_id is not None else list(runtimes.keys())
            for _ in range(count):
                any_flipped = False
                for pid in targets:
                    if _flip_agent_once(pid, runtimes[pid], model_timeout=model_timeout, out=out_s):
                        any_flipped = True
                if any_flipped:
                    manual_flips += 1
            continue
        if cmd == "invalid":
            print(f"[D4] Invalid command: {parsed.get('error')}", file=out_s, flush=True)
            continue
        print(f"[D4] Unknown command {parsed.get('raw')!r}. Type `help` for available commands.", file=out_s, flush=True)

    return {
        "manual_flips": manual_flips,
        "manual_prunes": manual_prunes,
        "commands_executed": commands_executed,
    }


def run_c2_autonomous_eval(
    *,
    agent_specs: Sequence[Mapping[str, Any]] | None = None,
    backend_kind: str = "codex",
    model: str | None = None,
    reasoning_effort: str | None = None,
    rounds: int | None = None,
    max_oracle_steps: int = 12,
    quota_per_agent: float = 45.0,
    wall_budget_seconds: float = 600.0,
    model_timeout: float = 150.0,
    run_dir: Path | None = None,
    report_path: Path | None = None,
    evidence_json_path: Path | None = None,
    serve_extra_seconds: float = 0.0,
    interactive_control: bool = False,
    interactive_input: Any = None,
    interactive_output: Any = None,
    backend_factory=None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run an isolated real HostServer + AgentWorldRuntime session and return (evidence, audit)."""
    selected_specs = tuple(dict(s) for s in (agent_specs or (DEFAULT_AGENT_SPEC,)))
    effective_rounds = (0 if interactive_control else 5) if rounds is None else max(0, int(rounds))
    t_start = time.monotonic()
    if run_dir is None:
        base_dir = Path(tempfile.mkdtemp(prefix="c2_real_env_"))
    else:
        base_dir = Path(run_dir).resolve()
        base_dir.mkdir(parents=True, exist_ok=True)

    app_data = base_dir / "app_data"
    worlds_root = base_dir / "worlds"
    app_data.mkdir(parents=True, exist_ok=True)
    worlds_root.mkdir(parents=True, exist_ok=True)

    srv = _RunningHost(app_data).start()
    runtimes: dict[str, AgentWorldRuntime] = {}
    workspaces: dict[str, Path] = {}
    rounds_completed = 0
    manual_flips = 0
    manual_prunes = 0

    try:
        admin_principal = srv.server.auth.verify_token(srv.admin_token)
        assert admin_principal is not None

        tokens: dict[str, str] = {}
        for spec in selected_specs:
            pid = spec["participant_id"]
            ws_dir = app_data / "agents" / pid / "workspace"
            workspaces[pid] = ws_dir

            # Create partner via standard PartnerService FIRST (before creating agents/<pid>/ on disk).
            srv.server.platform.partners.create_partner(
                admin_principal,
                {
                    "partner_id": pid,
                    "display_name": spec["display_name"],
                    "persona_summary": spec["persona_summary"],
                    "workspace_dir": str(ws_dir),
                },
            )
            ws_dir.mkdir(parents=True, exist_ok=True)
            tokens[pid] = srv.server.auth.issue_token(pid, label=f"c2-{pid}")["token"]

        initial_seq = srv.server.platform.events.latest_seq()

        base_world_time = float(int(time.time()))
        for spec in selected_specs:
            pid = spec["participant_id"]
            wdir = worlds_root / pid
            cursor_path = wdir / ".world" / "app_cursor.json"
            client = WorldAppClient(
                srv.base_url,
                pid,
                token=tokens[pid],
                cursor_path=cursor_path,
                initial_last_seq=initial_seq,
            )
            if backend_factory is not None:
                model_backend = backend_factory(pid)
            elif backend_kind == "codex":
                model_backend = CodexSubscriptionBackend(
                    model=model,
                    reasoning_effort=reasoning_effort,
                    timeout_seconds=model_timeout,
                )
            else:
                raise ValueError(f"Unsupported backend: {backend_kind!r}")

            rt = AgentWorldRuntime(
                world_id=f"c2-{pid}",
                root_dir=wdir,
                participant_id=pid,
                app_client=client,
                model_backend=model_backend,
                quota_policy=QuotaPolicy(unit="calls", limit=float(quota_per_agent)),
                initial_time=base_world_time,
                adaptation_seed=int(spec.get("adaptation_seed", 101)),
                max_oracle_steps=int(max_oracle_steps),
                agent_profile={
                    "display_name": spec["display_name"],
                    "persona_summary": spec["persona_summary"],
                    "workspace_dir": str(workspaces[pid]),
                },
            )
            rt.start(connect_app=True)
            runtimes[pid] = rt

        print(
            f"[C2] HostServer running at {srv.base_url}/?token={srv.admin_token} | run_dir={base_dir} | agents={list(runtimes)}",
            flush=True,
        )

        # Drive exact flip-clock rounds while real SSE handles external wakes.
        for r_idx in range(1, effective_rounds + 1):
            if time.monotonic() - t_start >= wall_budget_seconds:
                print(f"[C2] Reached wall budget ({wall_budget_seconds}s) before round {r_idx}", flush=True)
                break
            print(f"[C2] === Round {r_idx}/{effective_rounds} ===", flush=True)
            for spec in selected_specs:
                if time.monotonic() - t_start >= wall_budget_seconds:
                    break
                pid = spec["participant_id"]
                rt = runtimes[pid]
                if not rt.quota.can_execute(1.0):
                    print(f"[C2] {pid}: quota exhausted ({rt.quota.snapshot().used}/{rt.quota.snapshot().limit}), skipping flip", flush=True)
                    continue
                _wait_agent_idle(rt, timeout=min(model_timeout, 60.0))
                try:
                    if rt.clock.next_timer_at() is not None:
                        rt.advance_to_next_flip(raise_on_error=False)
                    else:
                        rt.advance_clock(600.0, raise_on_error=False)
                except Exception as exc:
                    print(f"[C2] {pid} round {r_idx} error: {type(exc).__name__}: {exc}", flush=True)
                time.sleep(0.5)
                print(
                    f"[C2] {pid} after round {r_idx}: invocations={rt.oracle_slots.invocation_count()}, "
                    f"quota_used={rt.quota.snapshot().used}/{rt.quota.snapshot().limit}",
                    flush=True,
                )
            rounds_completed = r_idx

        if interactive_control:
            ctrl_stats = run_interactive_control_loop(
                runtimes,
                base_url=srv.base_url,
                admin_token=srv.admin_token,
                model_timeout=model_timeout,
                input_stream=interactive_input,
                output_stream=interactive_output,
            )
            manual_flips = int(ctrl_stats.get("manual_flips", 0))
            manual_prunes = int(ctrl_stats.get("manual_prunes", 0))

        for pid, rt in runtimes.items():
            _wait_agent_idle(rt, timeout=min(model_timeout, 90.0))

        if serve_extra_seconds > 0:
            print(f"[C2] Serving interactively at {srv.base_url}/?token={srv.admin_token} for {serve_extra_seconds:g}s...", flush=True)
            time.sleep(serve_extra_seconds)

        agent_evidence = {
            pid: _collect_agent_evidence(pid, rt, workspaces[pid])
            for pid, rt in runtimes.items()
        }
        platform_evidence = _extract_sqlite_evidence(app_data / "app" / "platform.sqlite3")
        task_policy_id = srv.server.platform.task_policy.policy_id

    finally:
        for rt in runtimes.values():
            try:
                rt.stop()
            except Exception:
                pass
        srv.stop()

    elapsed = round(time.monotonic() - t_start, 2)
    resolved_evidence_path = (
        Path(evidence_json_path).resolve()
        if evidence_json_path is not None
        else (report_path.resolve().with_suffix(".evidence.json") if report_path is not None else base_dir / "c2_evidence.json")
    )
    evidence: dict[str, Any] = {
        "meta": {
            "finished_at_utc": datetime.now(timezone.utc).isoformat(),
            "backend": backend_kind,
            "model": model,
            "reasoning_effort": reasoning_effort,
            "max_oracle_steps": int(max_oracle_steps),
            "quota_per_agent": float(quota_per_agent),
            "quota_policy": {"unit": "calls", "limit": float(quota_per_agent), "window_seconds": None},
            "interactive_control": bool(interactive_control),
            "rounds_requested": int(effective_rounds),
            "rounds_completed": int(rounds_completed + manual_flips),
            "auto_rounds_completed": int(rounds_completed),
            "manual_flips": int(manual_flips),
            "manual_prunes": int(manual_prunes),
            "elapsed_seconds": elapsed,
            "run_dir": str(base_dir),
            "port": srv.port,
            "task_policy_id": task_policy_id,
            "evidence_json_path": str(resolved_evidence_path),
        },
        "platform": platform_evidence,
        "agents": agent_evidence,
    }
    audit = audit_c2_evidence(evidence)

    resolved_evidence_path.parent.mkdir(parents=True, exist_ok=True)
    resolved_evidence_path.write_text(
        json.dumps({"evidence": evidence, "audit": audit}, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )

    if report_path is not None:
        rp = Path(report_path).resolve()
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(render_report_markdown(evidence, audit), encoding="utf-8")

    return evidence, audit


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run an isolated real HostServer + AgentWorldRuntime session.")
    parser.add_argument(
        "--agent",
        action="append",
        dest="agents",
        default=None,
        help="Partner spec `id[:display_name[:persona]]` (repeatable; defaults to one neutral partner `ghost`).",
    )
    parser.add_argument("--backend", default="codex", choices=("codex",), help="Model backend (default: codex).")
    parser.add_argument("--model", default=None, help="Optional Codex model override.")
    parser.add_argument("--reasoning-effort", default=None, help="Optional Codex reasoning effort override.")
    parser.add_argument(
        "--rounds",
        type=int,
        default=None,
        help="Auto flip-clock rounds (default: 5; automatically 0 when --interactive-control is set unless explicitly provided).",
    )
    parser.add_argument(
        "--interactive-control",
        action="store_true",
        help="Enable interactive owner console (`flip [N] [agent]`, `prune [agent]`, `status`, `quit`) with default auto rounds=0.",
    )
    parser.add_argument("--max-oracle-steps", type=int, default=12, help="Max multi-step calls per wake (default: 12).")
    parser.add_argument("--quota-per-agent", type=float, default=45.0, help="Model call quota per agent (default: 45).")
    parser.add_argument("--wall-budget-seconds", type=float, default=600.0, help="Max wall-clock seconds (default: 600).")
    parser.add_argument("--model-timeout", type=float, default=150.0, help="Per-invocation Codex timeout seconds (default: 150).")
    parser.add_argument("--run-dir", default=None, help="Optional isolated run directory (default: fresh temp dir).")
    parser.add_argument("--report", default=None, help="Output Markdown report path.")
    parser.add_argument("--evidence-json", default=None, help="Output raw JSON evidence path.")
    parser.add_argument("--serve-extra-seconds", type=float, default=0.0, help="Optional extra seconds to keep server alive for interactive clients.")
    args = parser.parse_args(argv)

    specs = (
        tuple(parse_agent_spec(raw, seed=101 + idx * 101) for idx, raw in enumerate(args.agents))
        if args.agents
        else (DEFAULT_AGENT_SPEC,)
    )
    evidence, audit = run_c2_autonomous_eval(
        agent_specs=specs,
        backend_kind=args.backend,
        model=args.model,
        reasoning_effort=args.reasoning_effort or None,
        rounds=args.rounds,
        max_oracle_steps=args.max_oracle_steps,
        quota_per_agent=args.quota_per_agent,
        wall_budget_seconds=args.wall_budget_seconds,
        model_timeout=args.model_timeout,
        run_dir=Path(args.run_dir) if args.run_dir else None,
        report_path=Path(args.report) if args.report else None,
        evidence_json_path=Path(args.evidence_json) if args.evidence_json else None,
        serve_extra_seconds=args.serve_extra_seconds,
        interactive_control=bool(args.interactive_control),
    )
    print(json.dumps({"summary": audit["summary"], "meta": evidence["meta"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
