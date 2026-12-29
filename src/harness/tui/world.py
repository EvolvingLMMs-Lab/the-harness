"""/tree, /blackboard and /memory of an agent identity, read only: the nodes of its behavior tree, the items these judge by, and the
records of its memory, the latest first (the host's behavior_tree, blackboard and memory routes; what is shown of them is agent_text.py)."""

import asyncio

from .. import agent_text
from ..texts import t
from ..words import word
from . import views


async def tree_view(client) -> None:
    found = await asyncio.to_thread(client.get, "behavior_tree")
    nodes, at = found.get("nodes") or [], 0
    while True:
        picked = await views.browse(f"{word('object', 'behavior_tree')} · {client.identity}", agent_text.tree_rows(found), current=at)
        if picked is None:
            return
        if picked[1] is not None:
            at = picked[1]
            await views.read(nodes[at]["node"], "\n".join(agent_text.node_lines(nodes[at])))


async def blackboard_view(client) -> None:
    """The items as they are now; r reads them again."""
    at = 0
    while True:
        rows = agent_text.blackboard_rows(await asyncio.to_thread(client.get, "blackboard"))
        picked = await views.browse(f"{word('object', 'blackboard')} · {client.identity}", rows, keys={"r": t("act", "refresh")}, current=min(at, max(len(rows) - 1, 0)),
                                    hint=views.hint_of())
        if picked is None:
            return
        at = picked[1] or 0


async def memory_view(client) -> None:
    text, records, before, at = "", [], None, 0

    async def more():
        nonlocal before
        found = await asyncio.to_thread(client.get, "memory", text=text or None, before=before)
        records.extend(found.get("records") or ())
        before = found.get("before")

    await more()
    while True:
        rows = [agent_text.record_row(record) for record in records] + ([t("memory", "more")] if before is not None else [])
        picked = await views.browse(f"{word('object', 'memory')} · {client.identity}" + (f" · {text}" if text else ""), rows, keys={"/": t("act", "search")}, current=at)
        if picked is None:
            return
        if picked[0] == "/":
            typed = await views.ask(t("memory", "search"), text, hint=views.hint_of("search", move=False, back="cancel"))
            if typed is not None:
                text, before, at = typed.strip(), None, 0
                records.clear()
                await more()
            continue
        if picked[1] is None:
            continue
        at = picked[1]
        if at == len(records):
            await more()
        else:
            await views.read(agent_text.last(records[at].get("record")) or t("memory", "record"), "\n".join(agent_text.record_lines(records[at])))
