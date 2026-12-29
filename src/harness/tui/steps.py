"""What an agent did for a conversation, step by step (/api/agent/steps), in the terminal chat:

    Steps            the works of one conversation as they come. read() asks the host what became of them, next() gives what is to be
                     printed since the last time, going_on() the step that it is at.
    lines(record)    a record as styled lines: a step, several reads one after the other in one line, or a work that is over
    details(record)  each step of a record with all that is known of it, or what a work used, for the transcript viewer

What is printed stays as it is, so a step is a record only when it is over. The words are those of the desktop app (agent_text.py)."""
import json
import math

from ..agent_text import is_shown, step_text, step_words, steps_done, took_text, used_text, work_text
from ..core import format as formats
from ..words import word

IN_PROGRESS = "in progress"
SHOWN = 100  # steps of a work that are printed of what was before the chat was opened, the last ones
WIDTH = 160  # characters of what a step is about, and of what became of it
STYLES = {"failed": "red", "refused": "yellow", "unanswered": "yellow", "cancelled": "yellow"}


def _over(step) -> bool:
    return step["state"] not in (IN_PROGRESS, "waiting")


def _settled(work) -> bool:
    return work["state"] != IN_PROGRESS and all(map(_over, work["steps"]))


def _reads(step) -> bool:
    return step["state"] == "done" and "said" not in step and step_text(step)["kind"] == "read"


class Steps:
    def __init__(self, client):
        self.client = client
        self.whole = False  # whether each step is read with all that is known of it, for the transcript
        self.works = {}  # by the number, as the host gave them last
        self.held = []  # the reads that are given once something else follows, or the work is over
        self._told = set()  # the steps that were given, and the works with when they were over

    def _get(self, at, **asked) -> list[dict]:
        works, before = [], None
        while True:
            found = self.client.get("steps", **at, **asked, whole=int(self.whole) or None, before=before)
            works = [*(found.get("works") or ()), *works]
            if (before := found.get("before")) is None:
                return works

    def read(self, at: dict, since: float = 0) -> None:
        """`at`: which conversation, as the routes take it. Of what is held only what can have changed is read again."""
        if not self.works:
            self.works = {one["work"]: one for one in self._get(at, since=since)}
            return
        first = next((one for one in self.works.values() if not _settled(one)), None)
        if first is None:
            asked = {"record": 1 + max(last for number, work in self.works.items() for last in (number, *(int(one["step"].partition(".")[0]) for one in work["steps"][-1:])))}
        else:
            changes = next((at for at, one in enumerate(first["steps"]) if not _over(one)), len(first["steps"]))
            asked = {"record": first["work"], **({"work": first["work"], "after": first["steps"][changes - 1]["step"]} if changes else {})}
        given, held = self._get(at, **asked), {number: work for number, work in self.works.items() if number < asked["record"]}
        for work in given:
            before = self.works[work["work"]]["steps"] if (after := work.pop("after", None)) else []
            kept = next((at for at, one in enumerate(before, 1) if one["step"] == after), 0)
            held[work["work"]] = {**work, "steps": [*before[:kept], *work["steps"]]}
        self.works = dict(sorted(held.items()))

    def all(self, at: dict) -> list[dict]:
        """All that it did there, as records with all that is known of each step."""
        reader = Steps(self.client)
        reader.whole = True
        reader.read(at)
        return reader.next()

    def asked(self) -> set[tuple]:
        """Which requests are steps, as `requests.key` names them."""
        return {(path, int(number)) for work in self.works.values() for one in work["steps"] if "asked" in one for path, _, number in [one["asked"].rpartition("#")]}

    def settled(self) -> bool:
        """Whether nothing can become of any of it any more."""
        return all(map(_settled, self.works.values()))

    def going_on(self) -> dict | None:
        """The last step that is not over, None if there is none."""
        return next((one for work in reversed(self.works.values()) for one in reversed(work["steps"]) if one["state"] == IN_PROGRESS), None)

    def used(self) -> dict | None:
        """What the model used up to now for the work that goes on, None if none does or nothing is known."""
        return next((work.get("used") for work in reversed(self.works.values()) if work["state"] == IN_PROGRESS), None)

    def next(self, shown: int | None = None) -> list[dict]:
        """The records of what is over and was not given yet, the earliest first; with `shown` at most so many steps of a work, the last ones."""
        self.held = []
        return sorted((record for work in self.works.values() for record in self._of(work, shown)), key=lambda one: one["time"])

    def _of(self, work, shown):
        steps, run, time = work["steps"], [], work["time"]
        models = {"models": work["models"]} if work.get("models") else {}
        left_out = len(done) - shown if shown is not None and len(done := steps_done(work)) > shown else 0
        if left_out:
            self._told.update(one["step"] for one in done[:left_out])
            yield {"event": "work", "time": time, "earlier": left_out}

        def flush():
            if run:
                yield {"event": "steps", "time": run[0][0], "steps": [one for _, one in run], **models}
                run.clear()

        for one in steps:
            time = max(time, one.get("time") or 0)  # one of a tool of the model itself has none: it is after the one before it
            told = one["step"] in self._told
            if run and (told or not _reads(one)):
                yield from flush()
            if "said" in one:
                time = math.nextafter(time + (one.get("seconds") or 0), math.inf)  # what follows is after the message
            elif _over(one) and not told:
                self._told.add(one["step"])
                run.append((time, one))
                if not _reads(one):
                    yield from flush()
        if run and work["state"] == IN_PROGRESS:  # another can follow, which is in the same line then
            self.held = [one for _, one in run]
            self._told.difference_update(one["step"] for one in self.held)
            return
        yield from flush()
        if work["state"] != IN_PROGRESS and is_shown(work) and (end := (work["work"], work["ended"])) not in self._told:  # it can go on once more, by a command that is over
            self._told.add(end)
            yield {"event": "work", "time": max(time, work["ended"] or 0), "work": work}


def _head(step, language) -> str:
    said = step_text(step, language)
    return " ".join(filter(None, (said["verb"], formats.clip(said["object"], WIDTH))))


def _together(steps, language) -> str:
    return _head(steps[0], language) if len(steps) == 1 else word("steps", "read", language, count=len(steps))


def doing(live, language: str = "en") -> str:
    """The step that it is at, or else what it read last, "" if neither is known."""
    steps = [live["step"]] if live.get("step") else live.get("held")
    return _together(steps, language) if steps else ""


def lines(record, language: str = "en") -> list:
    """A record as (text, style) lines."""
    if "earlier" in record:
        return [(f"  {word('step', 'earlier', language, count=record['earlier'])}", "dim")]
    if record["event"] == "work":
        said, state = work_text(record["work"], language), record["work"]["state"]
        return [(f"  ⎿  {' · '.join(filter(None, (said['state'], said['text'], formats.clip(said['reason'], WIDTH))))}", {"failed": "red", "done": "dim"}.get(state, "yellow"))]
    steps = record["steps"]
    outcome, style = "" if len(steps) > 1 else step_text(steps[0], language)["outcome"], STYLES.get(steps[0]["state"])
    return [(f"● {_together(steps, language)}", style or "")] + ([(f"  ⎿  {formats.clip(outcome, WIDTH)}", style or "dim")] if outcome else [])


def details(record, language: str = "en") -> list:
    """(when it began, its first line, the lines under it) of each step, or of a work that is over."""
    if "steps" not in record:
        work = record.get("work") or {}
        said = [*([work["reason"]] if work.get("why") else []), *(f"{one['name']}: {one['value']}" for one in used_text(work.get("used"), language))]
        return [(record["time"], line.strip().removeprefix("⎿  "), said) for line, _ in lines(record, language)]
    return [(one.get("time") or record["time"], *_detail(one, record, language)) for one in record["steps"]]


def _detail(step, record, language) -> tuple:
    said = step_text(step, language)
    own = "own_tool" in step
    given = step.get("input") if own else step.get("arguments")
    rest = [" ".join(filter(None, (step["own_tool"], step.get("title")) if own else (step.get("path"), step.get("program"))))]
    for name, value in (given.items() if isinstance(given, dict) else ()):
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        rest += [f"{name}: {text}"] if "\n" not in text else [f"{name}:", *(f"  {line}" for line in text.splitlines())]
    took = took_text(step["seconds"], language) if (step.get("seconds") or 0) >= 0.05 else ""
    rest += filter(None, [" · ".join(filter(None, (took, *record.get("models", ()))))])
    rest += [f"⎿  {said['outcome']}"] if said["outcome"] else []
    rest += [f"   {line}" for line in str(step["reason"]).splitlines()] if step.get("why") else []
    output = "" if step_words(step) else str(step.get("output") or "")
    rest += [f"   {line}" for line in output.rstrip().splitlines()]
    if step.get("left_out"):
        rest.append(f"   {word('step', 'left out', language, count=step['left_out'])}")
    return f"● {_head(step, language)}", rest
