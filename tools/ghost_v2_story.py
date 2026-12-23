#!/usr/bin/env python3
"""Tell what the agents of a Ghost Bot v2 service did, in the order it happened, in Chinese, for a person to read.

    python tools/ghost_v2_story.py <data dir> [agent]

`<data dir>` is the data folder of a service (the one that holds `core/`). Everything told stands in its raw
logs: what set each evaluation off, where the agent most wanted to go, whether it went, whether it used the
model or a stored way, what it did, and how each use of the model was settled and by which record.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ghost_v2_check import AgentLogs, Logs, read_logs  # noqa: E402

from harness_agent.places.world_substrate import LOOKED, WorldEvent, written_texts  # noqa: E402

# How many rows of the table are told, and how much of a text is quoted.
LEADING_ROWS = 3
QUOTED_CHARS = 120
STATES = {"shuang": "爽", "not_shuang": "不爽", "pending": "挂着"}


def _time(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%m-%d %H:%M:%S")


def _quoted(text: str) -> str:
    line = " ".join(text.split())
    return f"“{line[:QUOTED_CHARS]}{'……' if len(line) > QUOTED_CHARS else ''}”"


def _record(logs: Logs, ev: WorldEvent, me: str) -> str:
    who = logs.who[ev.event_id]
    doer = "它自己" if who == me else "外面" if who is None else who or "不知道是谁"
    if ev.kind == LOOKED:
        what = f"看了 {ev.source_id}"
    elif ev.kind == "object.registered":
        doer, what = "系统", f"把 {ev.source_id} 放进了世界"
    else:
        name = ev.action or str(ev.payload.get("exogenous_kind") or ev.kind)
        what = f"在 {ev.source_id}：{name}" + "".join(_quoted(text) for _, text in written_texts(ev))
    return f"第 {ev.seq} 条记录（{doer}{what if what.startswith(('看了', '把')) else ' ' + what}）"


def _row(row: dict[str, Any]) -> str:
    seen = "从没去看过" if row["last_look"] is None else f"上次看过之后变了 {row['changes']} 次"
    thought = f"在那里想过 {row['shuang'] + row['not_shuang'] + row['pending']} 次"
    if row["shuang"] + row["not_shuang"] + row["pending"]:
        thought += f"（爽 {row['shuang']}，不爽 {row['not_shuang']}，挂着 {row['pending']}）"
    return f"{row['thing']} {row['want']:.3f}（{seen}；{thought}；所有人在那里写过 {row['writes']} 次，{row['followed']} 次有后续）"


def _did(row: dict[str, Any]) -> str:
    arguments = json.dumps(row["arguments"], ensure_ascii=False)
    result = f"被拒绝：{row['refused']}" if row["refused"] else "做成了" if row["ok"] else "没做成"
    return f"对 {row['object']} 做了 {row['action']} {_quoted(arguments)}，{result}"


def tell(logs: Logs, logged: AgentLogs) -> list[str]:
    me = logged.agent
    told: list[tuple[float, int, list[str]]] = []
    bursts: dict[str, dict[str, Any]] = {}
    for row in logged.bursts:
        kept = bursts.setdefault(row["burst"], {"did": []})
        if row["op"] == "did":
            kept["did"].append(row)
        else:
            kept[row["op"]] = row
    uses = {(row["burst"], row["op"]): row for row in logged.uses}
    replays = {row["burst"]: row for row in logged.replays if row["op"] == "replayed"}
    went = {kept["went"]["evaluation"]: burst for burst, kept in bursts.items()}
    number_of = {row["thought_id"]: number for number, row in enumerate(logged.thoughts, 1)}
    thought_of = {row["burst"]: row["thought_id"] for row in logged.thoughts}

    for row in logged.evaluations:
        trigger = row["trigger"]
        if trigger["kind"] == "record":
            why = f"来了新的记录，到{_record(logs, logs.by_seq[trigger['position']], me)}为止"
        else:
            why = "用模型的价钱降到了它最想去的那样东西够得着"
        lines = [f"{_time(row['now'])} 第 {row['number']} 次评估。起因：{why}。"]
        if row["table"]:
            lines.append("  多想去：" + "；".join(_row(r) for r in row["table"][:LEADING_ROWS]) + "。")
        lines.append(f"  此刻的价钱 {row['price']:.4f}。" + (
            f"去了 {row['winner']}。" if row["decision"] == "go" else "没有去。"
            + (f"下一次看的时刻：{_time(row['next_look'])}。" if row["next_look"] is not None else "")))
        burst = went.get(row["number"])
        if burst is not None:
            kept = bursts[burst]
            looked = kept.get("looked")
            if looked is not None and looked["drawn_by"] is not None:
                lines.append(f"  把它引到那里的：{_record(logs, logs.by_seq[looked['drawn_by']], me)}。")
            if looked is not None and looked["conversation"] is not None:
                lines.append(f"  所在的对话：{looked['conversation']['id']}，在场的：{'、'.join(looked['present']) or '所有人都能看见'}。")
            answered, failed = uses.get((burst, "answered")), uses.get((burst, "failed"))
            if burst in replays:
                lines.append(f"  没有用模型，照存下的做法做（来自第 {number_of[replays[burst]['way']]} 次想）。")
            elif burst in thought_of:
                lines.append(f"  用了模型（第 {number_of[thought_of[burst]]} 次想）。")
            if failed is not None:
                lines.append(f"  没有得到回答：{failed['error']}。什么也没做。")
            elif answered is not None and answered["rejection"] is not None:
                lines.append(f"  回答不合格式（{answered['rejection']['reason']}：{answered['rejection']['detail']}），"
                             f"什么也没做。回答是{_quoted(answered['raw'])}。")
            elif answered is not None and not answered["accepted"]:
                lines.append("  回答是空的列表，什么也没做。")
            elif burst in thought_of and answered is None:
                lines.append("  记录里没有回答：在等回答的时候停下了。")
            lines += [f"  {_did(did)}。" for did in kept["did"]]
        told.append((row["now"], 0, lines))

    for change in logged.settlements:
        if change["by"] == "event":
            why = f"依据：{_record(logs, logs.by_id[change['ref_id']], me)}"
        elif change["by"] == "waiting":
            why = f"依据：{_record(logs, logs.by_id[change['ref_id']], me)}等的时间超过了那一处有过的最长等待"
        else:
            why = "依据：这次想本身" if change["ref_id"] == change["thought_id"] else "依据：它之后又开始了新的一次想"
        told.append((change["ts"], 1, [
            f"{_time(change['ts'])} 第 {number_of[change['thought_id']]} 次想结算为{STATES[change['after']]}"
            f"（之前是{STATES[change['before']]}）。{why}。"]))
    for row in (row for row in logged.replays if row["op"] == "settled"):
        told.append((row["ts"], 1, [f"{_time(row['ts'])} 一次照做结算为{STATES[row['state']]}"
                                    + ("，这条做法作废。" if row["retired"] else "。")]))

    settled = {row["thought_id"]: row["after"] for row in logged.settlements}
    states = [settled.get(row["thought_id"], "pending") for row in logged.thoughts]
    out = [f"== {me} ==",
           f"评估 {len(logged.evaluations)} 次，去了 {sum(r['decision'] == 'go' for r in logged.evaluations)} 次；"
           f"用模型 {len(logged.thoughts)} 次（爽 {states.count('shuang')}，不爽 {states.count('not_shuang')}，"
           f"挂着 {states.count('pending')}）；照存下的做法做 {len(replays)} 次。", ""]
    for _, _, lines in sorted(told, key=lambda item: item[:2]):
        out += [*lines, ""]
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("data", type=Path, help="the data folder of a service")
    parser.add_argument("agent", nargs="?", help="tell of this agent only")
    asked = parser.parse_args(argv)
    logs = read_logs(asked.data)
    found = [logged for logged in logs.agents if asked.agent in (None, logged.agent)]
    if not found:
        raise SystemExit(f"no agent {asked.agent!r} in {asked.data}" if asked.agent else f"no agents in {asked.data}")
    for logged in found:
        print("\n".join(tell(logs, logged)))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
