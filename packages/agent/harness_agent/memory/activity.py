"""When an identity was paused, and what earlier versions noted that it did: every turn of a chat (who started it, what came of it). One line
each in calendar-log.jsonl. The calendar page of the frontends shows it beside the entries of the calendar, which are objects of the world
(`harness_agent.app.calendar`). What the Agent does is in the records of its world."""
import json
import threading
from datetime import datetime, timedelta

from harness_agent.memory.state import read, save


def iso(seconds) -> str:
    return datetime.fromtimestamp(seconds).isoformat(timespec="minutes")


class Activity:
    def __init__(self, life):
        self.life = life
        self.identity = life.identity
        self.log_path = self.identity.directory / "calendar-log.jsonl"
        self.state_path = self.identity.directory / "calendar-state.json"
        self._lock = threading.RLock()
        self.state = read(self.state_path, {})
        if "summarized" not in self.state:
            # The first summary is of what comes from now on.
            self.state["summarized"] = life.clock()
            save(self.state_path, self.state)

    def log(self, **row) -> None:
        row = {"time": self.life.clock(), **row}
        with self._lock:
            with self.log_path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")

    def happened(self, start, end) -> list:
        rows = []
        if self.log_path.exists():
            for line in self.log_path.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if start <= row.get("end", row["time"]) and row.get("start", row["time"]) <= end:
                    rows.append(row)
        return rows

    def shown(self, start, end, now, holds) -> list:
        """What happened between two times and what goes on now, as the calendar page shows it; `holds(title, note)` says which."""
        done = [{"id": f"log-{i}", "title": row.get("title") or row.get("what") or row.get("kind"),
                 "start": row.get("start", row["time"]), "end": row.get("end", row["time"] + 300),
                 "kind": row.get("kind", "record"), "by": "owner" if row.get("who") == "owner" else "agent",
                 "who": row.get("who"), "outcome": row.get("outcome"), "chat": row.get("chat"),
                 "place": row.get("place"), "refused": bool(row.get("refused")), "note": row.get("note"),
                 **({"learning": True} if row.get("learning") else {})}
                for i, row in enumerate(self.happened(start, end))
                if row.get("kind") != "reaction"
                and not (row.get("who") == "tree" and row.get("kind") not in ("asleep", "paused"))
                and holds(row.get("title") or row.get("what"), row.get("note"))]
        live = []
        live_specs = []
        if getattr(self.life, "paused", False) and getattr(self.life, "paused_since", None) is not None:
            live_specs.append(("live-paused", "paused", "paused", "owner", float(self.life.paused_since)))
        for lid, lkind, ltitle, lwho, lsince in live_specs:
            lend = max(lsince + 60.0, now)
            if start <= lend and lsince <= end and holds(ltitle):
                live.append({"id": lid, "title": ltitle, "start": lsince, "end": lend,
                             "kind": lkind, "by": "owner" if lwho == "owner" else "agent",
                             "who": lwho, "outcome": None, "chat": None, "place": None,
                             "refused": False, "note": None, "live": True})
        return done + live

    def summary(self, since=None) -> dict:
        now = self.life.clock()
        since = since or self.state.get("summarized") or now - 86400
        rows = self.happened(since, now)
        did = [r for r in rows if r.get("kind") == "turn" and r.get("who") in ("own", "tree")]
        asked = [r for r in rows if r.get("kind") == "turn" and r.get("who") == "owner"]
        tree = [r for r in rows if r.get("kind") == "reaction"]
        refused = [r for r in rows if r.get("refused")]
        spent = self.identity.account()
        first_day = datetime.fromtimestamp(min(since, now)).date()
        last_day = datetime.fromtimestamp(max(since, now)).date()
        days = [(first_day + timedelta(days=i)).isoformat() for i in range((last_day - first_day).days + 1)]
        cost = sum(spent.day(day)["cost_usd"] for day in days)
        lines = [f"Since {iso(since)}:"]
        lines.append(f"- On its own: {len(did)} " + ("thing" if len(did) == 1 else "things")
                     + (": " + "; ".join(f"{r.get('title')} ({r.get('outcome') or 'no outcome'})" for r in did[:8])
                        if did else ""))
        if asked:
            lines.append(f"- For you: {len(asked)} " + ("turn" if len(asked) == 1 else "turns"))
        if tree:
            lines.append(f"- The tree answered {len(tree)} " + ("time" if len(tree) == 1 else "times") + " without the model")
        if refused:
            lines.append(f"- Refused by the safety layer: {len(refused)}")
        lines.append(f"- Spent: ${cost:.2f}")
        unfinished = [r for r in did if r.get("outcome") in ("failed", "unknown", "cancelled", None)]
        if unfinished:
            lines.append("- Left unfinished: " + "; ".join(str(r.get("title")) for r in unfinished[:5]))
        return {"since": since, "text": "\n".join(lines), "did": did, "spent": round(cost, 4)}
