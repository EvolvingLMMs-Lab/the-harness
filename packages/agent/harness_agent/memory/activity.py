"""When an identity was paused, and what earlier versions noted that it did: every turn of a chat (who started it, what came of it). One line
each in calendar-log.jsonl. The calendar page of the frontends shows it beside the entries of the calendar, which are objects of the world
(`harness_agent.app.calendar`). What the Agent does is in the records of its world."""
import json
import threading


class Activity:
    def __init__(self, life):
        self.life = life
        self.identity = life.identity
        self.log_path = self.identity.directory / "calendar-log.jsonl"
        self._lock = threading.RLock()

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
