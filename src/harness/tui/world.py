"""/tree and /memory of an agent identity, read only: the nodes of its behavior tree, and the
records of its memory, the latest first (the host's behavior_tree and memory routes)."""

import asyncio
import json
import time

from . import views

MORE = "More…"


def _said(value) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _last(path) -> str:
    return str(path or "").rstrip("/").rpartition("/")[2]


def _measured(item) -> str:
    """What a condition measures: "cause", or {what, object | in, cause?}."""
    if not isinstance(item, dict):
        return str(item)
    return " ".join([str(item["what"]), *[str(item[name]) for name in ("object", "in") if item.get(name)], *(["(no object)"] if item.get("no_object") else []),
                     *(["(cause)"] if item.get("cause") else [])])


def _threshold(threshold) -> str:
    """A number, or for the clock a time."""
    if isinstance(threshold, dict):
        return time.strftime("%m-%d %H:%M", time.localtime(float(threshold["at"])))
    return f"{float(threshold):.1f}"


def conditions(node: dict) -> list[str]:
    return [f"{_measured(one['item'])} {one['direction']} {_threshold(one['threshold'])}" for one in node.get("condition") or ()]


def tree_rows(nodes: list) -> list[str]:
    """The nodes in the order they are walked, each indented under the one that contains it."""
    top = nodes[0]["node"].count("/") if nodes else 0
    return ["  " * (node["node"].count("/") - top) + "  ·  ".join([_last(node["node"]), node["kind"], *conditions(node)]) for node in nodes]


def node_text(node: dict) -> str:
    out = [f"node       {node['node']}", f"kind       {node.get('kind') or ''}"]
    out += [f"condition  {one}" for one in conditions(node)]
    if node.get("children"):
        out.append(f"children   {', '.join(map(str, node['children']))}")
    if node.get("action") is not None:
        out += ["", _said(node["action"]) if isinstance(node["action"], str) else
                json.dumps(node["action"], ensure_ascii=False, indent=2)]
    return "\n".join(out)


async def tree_view(client) -> None:
    nodes = (await asyncio.to_thread(client.get, "behavior_tree")).get("nodes") or []
    at = 0
    while True:
        picked = await views.browse(f"Behavior tree · {client.identity}", tree_rows(nodes), current=at, empty="(empty)",
                                    hint="↑ ↓ move · Enter open · esc back")
        if picked is None:
            return
        if picked[1] is not None:
            at = picked[1]
            await views.read(nodes[at]["node"], node_text(nodes[at]))


def _when(record: dict) -> str:
    return time.strftime("%m-%d %H:%M", time.localtime(float(record.get("time") or 0)))


def _cause(record: dict) -> str:
    cause = record.get("cause")
    return " ".join(_said(cause[name]) for name in ("what", "object") if cause.get(name)) if isinstance(cause, dict) else _said(cause or "")


def memory_row(record: dict) -> str:
    """One record: when, and what the model wrote or which node was triggered by what."""
    said = record["text"] if record.get("text") is not None else " · ".join(
        part for part in (_last(record.get("node")), _cause(record)) if part)
    return f"{_when(record)}  {' '.join(str(said).split())[:120]}"


def record_text(record: dict) -> str:
    head = f"{record.get('record') or ''} · {_when(record)}"
    if record.get("text") is not None:
        return f"{head}\n\n{record['text']}"
    result = record.get("result")
    return "\n".join([head, "", f"node    {record.get('node') or ''}", f"cause   {_said(record.get('cause') or '')}",
                      f"result  {'' if result is None else _said(result)}"])


async def memory_view(client) -> None:
    records, before, at = [], None, 0

    async def more():
        nonlocal before
        found = await asyncio.to_thread(client.get, "memory", before=before)
        records.extend(found.get("records") or ())
        before = found.get("before")

    await more()
    while True:
        rows = [memory_row(record) for record in records] + ([MORE] if before is not None else [])
        picked = await views.browse(f"Memory · {client.identity}", rows, current=at, empty="(empty)",
                                    hint="↑ ↓ move · Enter open · esc back")
        if picked is None:
            return
        if picked[1] is None:
            continue
        at = picked[1]
        if at == len(records):
            await more()
        else:
            await views.read(_last(records[at].get("record")) or "Record", record_text(records[at]))
