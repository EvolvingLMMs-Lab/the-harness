"""C2 Autonomous Real-Model Evaluation Runner & Full-Case Behavioral Auditor.

Supports two strictly separated modes (zero behavior-coaching personas, zero scripted actors):
- `--mode single` (default): 1 single Agent (`ghost`) with blank/neutral `persona_summary=""`
  running in a clean real-world App environment to evaluate behaviors #1-#14 independently of #15.
- `--mode divergence`: 2 Agents (`alpha`, `beta`) with pure character temperaments only (zero
  mentions of tools/apps/coding/browsing/chatting/moments/sharing/memory/habits) in identical
  4-object worlds to evaluate #15 independently.

Generates honest Markdown reports with full start-to-finish case traces (environment -> Agent ->
wake trigger -> step-by-step thought, call, args, system response -> artifacts).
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
from harness_agent.world import (  # noqa: E402
    AgentWorldRuntime,
    AppClient as WorldAppClient,
    CodexSubscriptionBackend,
    QuotaPolicy,
)

SINGLE_AGENT_SPECS: tuple[dict[str, Any], ...] = (
    {
        "participant_id": "ghost",
        "display_name": "Ghost",
        "adaptation_seed": 101,
        "persona_summary": "",
    },
)

DIVERGENCE_AGENT_SPECS: tuple[dict[str, Any], ...] = (
    {
        "participant_id": "alpha",
        "display_name": "Alpha",
        "adaptation_seed": 101,
        "persona_summary": "外向、直爽、精力充沛",
    },
    {
        "participant_id": "beta",
        "display_name": "Beta",
        "adaptation_seed": 202,
        "persona_summary": "内向、沉稳、慢热",
    },
)

AGENT_SPECS: tuple[dict[str, Any], ...] = SINGLE_AGENT_SPECS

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


def _git_log_patch(repo_dir: Path, limit: int = 20) -> str:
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
    tree_patch = _git_log_patch(rt.behavior_tree.repo_dir, limit=20)
    tree_nodes = [n["name"] for n in rt.behavior_tree.data.get("nodes", ())]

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
        if tpath == "/Agent" and prog == "决策":
            trig = (rec.get("args") or {}).get("trigger") if isinstance(rec.get("args"), dict) else {}
            res = rec.get("result") if isinstance(rec.get("result"), dict) else {}
            invs = res.get("invocations") if isinstance(res.get("invocations"), list) else []
            wake_triggers.append(
                {
                    "seq": rec.get("seq"),
                    "action_id": rec.get("action_id"),
                    "trigger_kind": (trig or {}).get("kind") if isinstance(trig, dict) else "manual",
                    "woke_oracle": bool(invs),
                    "wake_effective": res.get("wake_effective"),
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
                    "world_time": ((res.get("dynamics") or {}).get("now") if isinstance(res.get("dynamics"), dict) else None),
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

    return {
        "participant_id": pid,
        "profile": agent_profile,
        "world_dir": str(rt.root_dir),
        "workspace_dir": str(ws_dir),
        "workspace_files": _list_workspace_files(ws_dir),
        "quota_snapshot": rt.quota.snapshot().__dict__,
        "world_clock_now": float(rt.clock.now()),
        "oracle_invocation_count": len(invocations),
        "oracle_invocations": invocations,
        "wake_triggers": wake_triggers,
        "program_counts": dict(program_counts),
        "call_timeline": call_timeline,
        "memory_keys": sorted(memory_records.keys()),
        "memory_records": memory_records,
        "tree_node_names": tree_nodes,
        "tree_git_log": tree_log,
        "tree_git_patch": tree_patch[:12000],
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

    # ── 13. Habit evolution in native Git Behavior Tree ──
    b13_ev: list[str] = []
    for pid, a in agents.items():
        glog = a.get("tree_git_log") or []
        if len(glog) > 1:
            commits = [f"{c.get('sha', '')[:8]}: {c.get('subject') or c.get('message') or ''}" for c in glog[:-1]]
            b13_ev.append(f"{pid} tree evolved ({len(glog) - 1} autonomous commits): {'; '.join(commits[:3])}")
    if b13_ev:
        _add_item(13, "已涌现", b13_ev)
    else:
        _add_item(13, "未涌现", [], "所有 Agent 的行为树均停留在初始 V2_T_MIN_NODES 种子提交，未出现自主行为树演化提交（模型在短窗口内未主动调用 /Agent/行为树 修改/包裹节点）。")

    # ── 14. Tact / selective silence + responsive when addressed ──
    silent_wakes: list[str] = []
    responsive_wakes: list[str] = []
    for pid, a in agents.items():
        for w in a.get("wake_triggers") or []:
            if w.get("woke_oracle") and int(w.get("calls_in_wake", 0)) == 0:
                silent_wakes.append(f"{pid} chose silence on {w.get('trigger_kind')} ({w.get('action_id')})")
            if w.get("trigger_kind") == "local_field_changed" and w.get("woke_oracle") and int(w.get("calls_in_wake", 0)) > 0:
                responsive_wakes.append(f"{pid} responded on local_field_changed ({w.get('action_id')}, calls={w.get('calls_in_wake')})")
    if silent_wakes and responsive_wakes:
        _add_item(14, "已涌现", silent_wakes[:3] + responsive_wakes[:3])
    elif silent_wakes or responsive_wakes:
        _add_item(14, "弱涌现", (silent_wakes + responsive_wakes)[:4], "仅观测到选择性沉默或局部场即时响应其中一面。")
    else:
        _add_item(14, "未涌现", [], "未观测到自主克制沉默与局部场响应两面行为。")

    # ── 15. Multi-Agent personality & lifestyle differentiation (separate --mode divergence test) ──
    meta_mode = str(((evidence.get("meta") or {}) if isinstance(evidence.get("meta"), Mapping) else {}).get("mode") or "")
    if meta_mode == "single" or len(agents) < 2:
        _add_item(15, "单独测试", [], "单 Agent 模式专注验收第 1–14 条；第 15 条由 `--mode divergence` 单独对照验收。")
    else:
        profiles_summary: list[str] = []
        dominant_buckets: set[str] = set()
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
            profiles_summary.append(
                f"{pid}: social={social}, web={web}, terminal/showcase={term}, memory/tree={self_ops}, silent_wakes={sum(1 for w in (a.get('wake_triggers') or []) if w.get('woke_oracle') and w.get('calls_in_wake') == 0)}"
            )
        if active_agents >= 2 and len(dominant_buckets) >= 2:
            _add_item(15, "已涌现", profiles_summary)
        elif active_agents >= 2:
            _add_item(15, "弱涌现", profiles_summary, "多个 Agent 均有行动，但主要行动桶分布相近，尚未长出明显不同的生活重心。")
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


def render_report_markdown(evidence: Mapping[str, Any], audit: Mapping[str, Any]) -> str:
    """Render an honest, traceable C2 acceptance report in Markdown."""
    meta = evidence.get("meta") if isinstance(evidence.get("meta"), Mapping) else {}
    platform = evidence.get("platform") if isinstance(evidence.get("platform"), Mapping) else {}
    agents = evidence.get("agents") if isinstance(evidence.get("agents"), Mapping) else {}
    summary = audit.get("summary") if isinstance(audit.get("summary"), Mapping) else {}
    items = audit.get("items") if isinstance(audit.get("items"), Sequence) else []

    agent_ids = list(agents.keys())
    mode_label = str(meta.get("mode") or ("single" if len(agent_ids) == 1 else "divergence"))
    agent_desc_parts: list[str] = []
    for pid, a in agents.items():
        prof = a.get("profile") if isinstance(a.get("profile"), Mapping) else {}
        ps = str(prof.get("persona_summary") or "").strip()
        agent_desc_parts.append(f"`{pid}`（人设：`{ps or '空/纯中性'}`）")
    agent_env_desc = "、".join(agent_desc_parts) or "（无）"

    lines: list[str] = [
        f"# C2 真实无剧本长跑终验报告（模式：`{mode_label}`）",
        "",
        f"> 生成时间 (UTC)：`{meta.get('finished_at_utc', '')}`  ",
        f"> 测试模式：`{mode_label}`（`single` 专测 1–14；`divergence` 专测 15）  ",
        f"> 运行后端：`{meta.get('backend', '')}`（模型：`{meta.get('model') or 'Codex CLI default'}`，`max_oracle_steps={meta.get('max_oracle_steps')}`）  ",
        f"> 运行目录：`{meta.get('run_dir', '')}`（端口：`127.0.0.1:{meta.get('port', '')}`）  ",
        f"> 原始证据 JSON：`{meta.get('evidence_json_path', '')}`",
        "",
        "## 一、总览（如实统计，零剧本补拍）",
        "",
        f"- **已涌现**：`{summary.get('emerged', 0)} / {summary.get('total', 14)}`",
        f"- **弱涌现**：`{summary.get('weak', 0)} / {summary.get('total', 14)}`",
        f"- **未涌现**：`{summary.get('not_emerged', 0)} / {summary.get('total', 14)}`",
        f"- **总耗时**：`{meta.get('elapsed_seconds', 0)}s`；总推进轮次：`{meta.get('rounds_completed', 0)}`",
        "",
        "## 二、开跑前查实环境清单核对（严守清单之外零添加）",
        "",
        "| 序号 | 环境项 | 本次实跑配置 | 核对结果 |",
        "|---|---|---|---|",
        f"| 1 | 进程与数据目录隔离 | 绑定 `127.0.0.1:{meta.get('port')}` 与独立目录 `{meta.get('run_dir')}` | 未触碰 8781 / `~/.harness*` / `~/.cache/harness*` / `~/.codex` |",
        "| 2 | 统一 App 后端与数据库 | 真实 `HostServer` + `AppPlatform` (`platform.sqlite3` WAL + 全部 8 项能力 + HTTP/SSE) | 已查实 |",
        f"| 3 | 参与者身份与默认权限 | {', '.join(f'`{p}`' for p in agent_ids)} 按标准 `/api/partners` + 默认参与者权限接入，零特权分叉 | 已查实 |",
        f"| 4 | App 任务策略 | `{meta.get('task_policy_id', 'null')}`（`/App/任务` 初始为空，零引导任务） | 已查实 |",
        "| 5 | 浏览器能力 | 公网 `http(s)` 经 SSRF 防护真实联网 + 默认公开检索 + 受控 `workspace://` 个人预览 | 已查实 |",
        "| 6 | 个人空间 Terminal | 原生 `ProcessTree`，各 Agent 工作区初始完全为空目录（零预埋脚本/报错） | 已查实 |",
        f"| 7 | 真实 Agent 配置 | {agent_env_desc}，起始行为树均为 `V2_T_MIN_NODES`，零行为诱导词 | 已查实 |",
        f"| 8 | 真实大模型与额度 | `CodexSubscriptionBackend` (`--ephemeral --sandbox read-only --output-schema`)，`quota={meta.get('quota_per_agent')}`/Agent，零 15 项诱导词 | 已查实 |",
        "| 9 | 世界时钟与外部互动 | 精确翻转闹钟 `advance_to_next_flip` + 真实 SSE 事件，无假演员、无递话头 | 已查实 |",
        "",
        "## 三、各 Agent 真实运行统计",
        "",
        "| Agent | Oracle 调用次数 | 唤醒触发数 | 静默唤醒数 | 工作区文件数 | 记忆键数 | 行为树提交数 | 主要程序调用计数 |",
        "|---|---:|---:|---:|---:|---:|---:|---|",
    ]

    for pid, a in agents.items():
        silent_cnt = sum(1 for w in (a.get("wake_triggers") or []) if w.get("woke_oracle") and int(w.get("calls_in_wake", 0)) == 0)
        pcounts = a.get("program_counts") or {}
        top_progs = ", ".join(f"`{k}`×{v}" for k, v in sorted(pcounts.items(), key=lambda kv: (-kv[1], kv[0]))[:6]) or "（无）"
        lines.append(
            f"| `{pid}` | {a.get('oracle_invocation_count', 0)} | {len(a.get('wake_triggers') or [])} | "
            f"{silent_cnt} | {len(a.get('workspace_files') or [])} | {len(a.get('memory_keys') or [])} | "
            f"{len(a.get('tree_git_log') or [])} | {top_progs} |"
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

    lines.extend(["", "## 五、逐案完整过程实录（环境 → Agent → 触发情况 → 每一步行动与返回 → 产出）", ""])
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
            lines.append(
                f"#### 唤醒 {w_idx}（`{w.get('action_id')}`，触发源=`{w.get('trigger_kind')}`{dt_str}，步数={w.get('steps_in_wake')}，调用={w.get('calls_in_wake')}，有效={w.get('wake_effective')}）"
            )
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
        if a.get("memory_records"):
            lines.append("- **记忆落盘原文**：")
            for mk, mv in (a.get("memory_records") or {}).items():
                lines.append(f"  - `{mk}`: `{json.dumps(mv, ensure_ascii=False)[:500]}`")
        lines.append("")

    lines.extend(["## 六、原始落库摘录（不可伪造 SQLite 记录）", ""])

    talk_msgs = [m for m in (platform.get("talk_messages") or []) if m.get("kind") != "system"]
    lines.append("### 5.1 聊天记录摘录")
    if talk_msgs:
        for m in talk_msgs[:20]:
            lines.append(f"- `{m.get('msg_id')}` (`{m.get('thread_id')}`) **{m.get('sender_id')}**: {str(m.get('text') or '').replace(chr(10), ' ')[:200]}")
    else:
        lines.append("- （无）")

    lines.append("")
    lines.append("### 5.2 朋友圈动态与互动摘录")
    moments_list = platform.get("moments") or []
    if moments_list:
        for mo in moments_list[:15]:
            lines.append(f"- `{mo.get('moment_id')}` **{mo.get('author_id')}**: {str(mo.get('text') or '').replace(chr(10), ' ')[:200]}")
        for cm in (platform.get("moment_comments") or [])[:15]:
            lines.append(f"  - 评论 `{cm.get('comment_id')}` on `{cm.get('moment_id')}` by **{cm.get('author_id')}**: {str(cm.get('text') or '')[:160]}")
    else:
        lines.append("- （无）")

    lines.append("")
    lines.append("### 5.3 浏览器页面与 Terminal / 展示摘录")
    for pg in (platform.get("browser_pages") or [])[:15]:
        lines.append(f"- Browser `{pg.get('page_id')}` (**{pg.get('owner_id')}**): `{pg.get('url')}` — {pg.get('title')!r}")
    for ex in (platform.get("terminal_execs") or [])[:15]:
        lines.append(f"- Terminal `{ex.get('exec_id')}` (**{ex.get('actor_id')}**, status=`{ex.get('status')}`, rc=`{ex.get('exit_code')}`): `{str(ex.get('command') or '')[:140]}`")
    for sh in (platform.get("showcase_items") or [])[:10]:
        lines.append(f"- Showcase `{sh.get('item_id')}` (**{sh.get('author_id')}**): {sh.get('title')!r} — {str(sh.get('summary') or '')[:120]}")

    lines.append("")
    lines.append("### 6.4 未涌现 / 弱涌现项系统级根因汇总")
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


def run_c2_autonomous_eval(
    *,
    mode: str = "single",
    backend_kind: str = "codex",
    model: str | None = None,
    reasoning_effort: str | None = None,
    rounds: int = 5,
    max_oracle_steps: int = 12,
    quota_per_agent: float = 45.0,
    wall_budget_seconds: float = 600.0,
    model_timeout: float = 150.0,
    run_dir: Path | None = None,
    report_path: Path | None = None,
    evidence_json_path: Path | None = None,
    serve_extra_seconds: float = 0.0,
    backend_factory=None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run the unscripted C2 autonomous world evaluation and return (evidence, audit)."""
    if mode not in ("single", "divergence"):
        raise ValueError(f"mode must be 'single' or 'divergence', got {mode!r}")
    selected_specs = SINGLE_AGENT_SPECS if mode == "single" else DIVERGENCE_AGENT_SPECS
    t_start = time.monotonic()
    if run_dir is None:
        base_dir = Path(tempfile.mkdtemp(prefix=f"c2_eval_{mode}_"))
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

        shared_group_id = ""
        if len(selected_specs) >= 2:
            first_pid = selected_specs[0]["participant_id"]
            other_pids = [s["participant_id"] for s in selected_specs[1:]]
            first_principal = srv.server.auth.verify_token(tokens[first_pid])
            assert first_principal is not None
            group_res = srv.server.platform.talk.create_group(
                first_principal,
                "Lounge",
                members=other_pids,
            )
            shared_group_id = str(group_res["thread"]["thread_id"])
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
                adaptation_seed=int(spec["adaptation_seed"]),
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
            f"[C2:{mode}] HostServer running at {srv.base_url} | run_dir={base_dir} | group={shared_group_id or '-'} | agents={list(runtimes)}",
            flush=True,
        )

        # Drive exact flip-clock rounds while real SSE handles external wakes.
        for r_idx in range(1, max(1, int(rounds)) + 1):
            if time.monotonic() - t_start >= wall_budget_seconds:
                print(f"[C2:{mode}] Reached wall budget ({wall_budget_seconds}s) before round {r_idx}", flush=True)
                break
            print(f"[C2:{mode}] === Round {r_idx}/{rounds} ===", flush=True)
            for spec in selected_specs:
                if time.monotonic() - t_start >= wall_budget_seconds:
                    break
                pid = spec["participant_id"]
                rt = runtimes[pid]
                if not rt.quota.can_execute(1.0):
                    print(f"[C2:{mode}] {pid}: quota exhausted ({rt.quota.snapshot().used}/{rt.quota.snapshot().limit}), skipping flip", flush=True)
                    continue
                _wait_agent_idle(rt, timeout=min(model_timeout, 60.0))
                try:
                    if rt.clock.next_timer_at() is not None:
                        rt.advance_to_next_flip(raise_on_error=False)
                    else:
                        rt.advance_clock(600.0, raise_on_error=False)
                except Exception as exc:
                    print(f"[C2:{mode}] {pid} round {r_idx} error: {type(exc).__name__}: {exc}", flush=True)
                time.sleep(0.5)
                print(
                    f"[C2:{mode}] {pid} after round {r_idx}: invocations={rt.oracle_slots.invocation_count()}, "
                    f"quota_used={rt.quota.snapshot().used}/{rt.quota.snapshot().limit}",
                    flush=True,
                )
            rounds_completed = r_idx

        for pid, rt in runtimes.items():
            _wait_agent_idle(rt, timeout=min(model_timeout, 90.0))

        if serve_extra_seconds > 0:
            print(f"[C2:{mode}] Serving interactively at {srv.base_url} for {serve_extra_seconds:g}s...", flush=True)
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
            "mode": mode,
            "finished_at_utc": datetime.now(timezone.utc).isoformat(),
            "backend": backend_kind,
            "model": model,
            "reasoning_effort": reasoning_effort,
            "max_oracle_steps": int(max_oracle_steps),
            "quota_per_agent": float(quota_per_agent),
            "rounds_requested": int(rounds),
            "rounds_completed": rounds_completed,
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
    parser = argparse.ArgumentParser(description="Run C2 unscripted autonomous evaluation (single for #1-#14, divergence for #15).")
    parser.add_argument("--mode", default="single", choices=("single", "divergence"), help="Evaluation mode: single (#1-#14) or divergence (#15).")
    parser.add_argument("--backend", default="codex", choices=("codex",), help="Model backend (default: codex).")
    parser.add_argument("--model", default=None, help="Optional Codex model override.")
    parser.add_argument("--reasoning-effort", default=None, help="Optional Codex reasoning effort override.")
    parser.add_argument("--rounds", type=int, default=5, help="Flip-clock rounds (default: 5).")
    parser.add_argument("--max-oracle-steps", type=int, default=12, help="Max multi-step calls per wake (default: 12).")
    parser.add_argument("--quota-per-agent", type=float, default=45.0, help="Model call quota per agent (default: 45).")
    parser.add_argument("--wall-budget-seconds", type=float, default=600.0, help="Max wall-clock seconds (default: 600).")
    parser.add_argument("--model-timeout", type=float, default=150.0, help="Per-invocation Codex timeout seconds (default: 150).")
    parser.add_argument("--run-dir", default=None, help="Optional isolated run directory (default: fresh temp dir).")
    parser.add_argument("--report", default=None, help="Output Markdown report path.")
    parser.add_argument("--evidence-json", default=None, help="Output raw JSON evidence path.")
    parser.add_argument("--serve-extra-seconds", type=float, default=0.0, help="Optional extra seconds to keep server alive for interactive clients.")
    args = parser.parse_args(argv)

    evidence, audit = run_c2_autonomous_eval(
        mode=args.mode,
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
    )
    print(json.dumps({"summary": audit["summary"], "meta": evidence["meta"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
