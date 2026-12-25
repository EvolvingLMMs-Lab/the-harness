"""What an identity did, and when: every turn of a chat (who started it: the owner, or it on its own; what came of it: the last
outcome; whether the safety layer refused something), and when it was paused. One line each in calendar-log.jsonl. The calendar
page of the frontends shows it beside the entries of the calendar, which are objects of the world (`harness_agent.app.calendar`).

The summary of a stretch is made from it: what it did, what it learned, what it spent and what waits for approval, recorded in
the main conversation and in DREAMS.md, the summary written for people to read."""
import json
import threading
from datetime import datetime, timedelta

from harness.sdk import atomic_write
from harness_agent.memory.state import read, save
from harness_agent.places.chats import MAIN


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

    def _running(self, start, end, now, holds, done) -> list:
        """Turns currently running on the life, shown until they finish."""
        current = getattr(self.life, "current", None)
        if not current:
            return []
        ready = getattr(self.life, "_ready", None)
        if ready is not None:
            with ready:
                active = list(current.items())
                raw_busy = getattr(self.life, "busy", None)
                busy = set(raw_busy) if raw_busy is not None else None
        else:
            active = list(current.items())
            raw_busy = getattr(self.life, "busy", None)
            busy = set(raw_busy) if raw_busy is not None else None
        chats = getattr(self.life, "chats", None)
        rows = []
        for chat, job in active:
            if job is None or (busy is not None and chat not in busy):
                continue
            if getattr(job, "kind", None) == "compact":
                continue
            data = getattr(job, "data", None) or {}
            if data.get("review_only"):
                continue
            done_event = getattr(job, "done", None)
            if done_event is not None and done_event.is_set():
                continue
            job_start = float(getattr(job, "started", None) or now)
            job_end = max(now, job_start)
            if job_start > end or job_end < start:
                continue
            if any(
                row.get("chat") == chat and row.get("kind") == "turn" and abs(row["start"] - job_start) < 1.0
                for row in done
            ):
                continue
            who = "owner" if job.kind == "owner" else "own"
            meta = chats.meta(chat) if chats is not None else {}
            place = meta.get("place")
            raw_title = data.get("text") if job.kind == "owner" else "; ".join(data.get("why") or [])
            title = " ".join(str(raw_title or "").split())[:160] or str(place or meta.get("title") or chat or "turn")
            if not holds(title, place):
                continue
            rows.append({
                "id": f"live-{job.id}",
                "title": title,
                "start": job_start,
                "end": job_end,
                "has_end": True,
                "kind": "turn",
                "by": "owner" if who == "owner" else "agent",
                "who": who,
                "outcome": "pending",
                "live": True,
                "chat": chat,
                "place": place,
                "refused": False,
                "note": None,
            })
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
        elif getattr(self.life, "paused_own", False) and getattr(self.life, "paused_own_since", None) is not None:
            live_specs.append(("live-paused-own", "paused", "autonomous paused", "owner", float(self.life.paused_own_since)))
        for lid, lkind, ltitle, lwho, lsince in live_specs:
            lend = max(lsince + 60.0, now)
            if start <= lend and lsince <= end and holds(ltitle):
                live.append({"id": lid, "title": ltitle, "start": lsince, "end": lend,
                             "kind": lkind, "by": "owner" if lwho == "owner" else "agent",
                             "who": lwho, "outcome": None, "chat": None, "place": None,
                             "refused": False, "note": None, "live": True})
        live.extend(self._running(start, end, now, holds, done))
        return done + live

    def summary(self, since=None) -> dict:
        now = self.life.clock()
        since = since or self.state.get("summarized") or now - 86400
        rows = self.happened(since, now)
        did = [r for r in rows if r.get("kind") == "turn" and r.get("who") in ("own", "tree")]
        asked = [r for r in rows if r.get("kind") == "turn" and r.get("who") == "owner"]
        tree = [r for r in rows if r.get("kind") == "reaction"]
        refused = [r for r in rows if r.get("refused")]
        learned = []
        for chat in self.life.chats.ids():
            learned += [r for r in self.life.chats.read(chat) if r["event"] == "learned" and r["time"] >= since]
        spent = self.identity.account()
        first_day = datetime.fromtimestamp(min(since, now)).date()
        last_day = datetime.fromtimestamp(max(since, now)).date()
        days = [(first_day + timedelta(days=i)).isoformat() for i in range((last_day - first_day).days + 1)]
        cost = sum(spent.day(day)["cost_usd"] for day in days)
        waiting = self.life.approvals.pending()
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
        lines.append(f"- Learned: " + (", ".join(str(r.get("name")) for r in learned) if learned else "nothing new"))
        lines.append(f"- Spent: ${cost:.2f}")
        lines.append(
            "- Waiting for your approval: "
            + (
                ", ".join(
                    f"{r.get('channel_code') or r.get('code') or r.get('id', '?')} {r.get('what', '')}".strip()
                    for r in waiting
                )
                if waiting
                else "nothing"
            )
        )
        unfinished = [r for r in did if r.get("outcome") in ("failed", "unknown", "cancelled", None)]
        if unfinished:
            lines.append("- Left unfinished: " + "; ".join(str(r.get("title")) for r in unfinished[:5]))
        return {"since": since, "text": "\n".join(lines), "did": did, "learned": [r.get("name") for r in learned],
                "spent": round(cost, 4), "waiting_approval": waiting}

    def record_summary(self, now=None) -> dict:
        """Write an on-demand or calendar-scheduled digest into the main conversation and
        DREAMS.md at zero LLM cost."""
        now = self.life.clock() if now is None else now
        today = datetime.fromtimestamp(now).date().isoformat()
        summary = self.summary()
        self.state["summarized"] = now
        save(self.state_path, self.state)
        self.life.chats.record(MAIN, "summary", text=summary["text"], since=summary["since"])
        dreams = self.identity.directory / "DREAMS.md"
        old = dreams.read_text(encoding="utf-8") if dreams.exists() else "# Dreams\n\n<!-- What it did and learned, " \
            "day by day, written for people to read. -->\n"
        atomic_write(dreams, old.rstrip("\n") + f"\n\n## {today}\n\n{summary['text']}\n")
        return summary
