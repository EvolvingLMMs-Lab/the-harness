"""A trace as people read it, for every frontend: items() gives a record's items {kind, role,
text, keys}, which the host sends as its `view`; presentation() is the only reading of a reply."""

from collections import defaultdict
import json
import os
import re

from .core import format as formats
from harness.runtime.safety.approval import WORDS, say
from .core.format import clip_lines
from .core.lanes import Lanes
from .runtime.status import ENDED
from .texts import TEXTS, t
from harness.runtime.decision.protocol import (
    DIRECT_KINDS,
    KINDS,
    ProtocolError,
    looks_like_action,
    parse_reply,
)

LOOK_TAGS = re.compile(r"</?(?:wait|assume|stop)>")  # what a look's reply marks its parts with
_ASSUME = re.compile(r"<assume>.*?</assume>", re.DOTALL)
# Records said in one item from their own fields: (kind, role[, only with `timeline`]), in the words that the record's event has in texts.py; what a
# verifier or an error says is as they said it.
SAID = {
    "program_stopped": ("program_stopped", "note"),
    "verify": ("verifier", "verifier"),
    "confirmation_request": ("approval_request", "note"),
    "stuck": ("stuck", "note"),
    "agent_sent": ("agent_sent", "note"),
    "agent_cancelled": ("agent_cancelled", "note"),
    "environment_released": ("environment", "note"),
    "error": ("error", "error"), "kernel_died": ("error", "error"),
    "model_request": ("call", "call", True),
    "finish": ("finished", "end", True),
    "interrupted": ("interrupted", "error", True),
    "resumed": ("resumed", "note"),
    "cleanup_error": ("cleanup_error", "error", True),
    "compaction": ("compaction", "call", True),
    "malformed_dropped": ("malformed_dropped", "call", True),
}


def presentation(record: dict) -> dict:
    """A model_reply as {kind, thought, body}; one without `presentation` (older) read from its text."""
    shown = record.get("presentation")
    if not isinstance(shown, dict):
        text = str(record.get("text") or "")
        try:
            reply = parse_reply(text, tuple(dict.fromkeys(KINDS + DIRECT_KINDS)))
        except ProtocolError:
            return {"kind": "invalid", "body": ""} if looks_like_action(text) else {"kind": "message", "body": text.strip()}
        shown = {"kind": reply.kind, "thought": reply.thought, "body": reply.body}
    return {**shown, "thought": _ASSUME.sub("", shown.get("thought") or "").strip()}  # <assume> before 1.47.6


def answer_of(record: dict) -> str | None:
    """The agent's answer when `record` is the reply that ends its turn (harness run -p), else None."""
    if record.get("event") in ("finish", "agent_message") and record.get("text"):
        return str(record["text"])
    reply = presentation(record) if record.get("event") == "model_reply" and record.get("ahead", "used") == "used" else {}
    return str(reply.get("body") or "") if reply.get("kind") == "finish" else None


def physical(request: dict) -> tuple[str, str]:
    """A physical-input request's doing.* key and app: its window title's end, else its process."""
    actions = request.get("actions") or ["pointer"]
    doing = "doing." + ("clipboard" if "clipboard" in actions else actions[0])
    parts = [part.strip() for part in re.split(r" [-–—] ", str(request.get("window") or "")) if part.strip()]
    app = (parts[-1] if len(parts) > 1 else request["app"][:1].upper() + request["app"][1:] if request.get("app")
           else request.get("window") or say("label.this_window"))
    return (doing if doing in WORDS else "doing.other"), app


def _item(kind: str, role: str, text="", **keys) -> dict:
    return {"kind": kind, "role": role, "text": "" if text is None else str(text), "keys": keys}


# Private key in the per-stream context, separate from span and entry identifiers.
_THOUGHT_SEGMENT_SEEN = object()


def items(record: dict, names: dict, timeline: bool = False, *, thinking: bool | None = None) -> list[dict]:
    """A record's items; `names` retains span/entry names and per-turn display state.
    `timeline` adds model calls and episode endings. `thinking` independently controls
    provider-reported reasoning; by default it follows `timeline`."""
    kind, get = record.get("event") or "", record.get
    show_thinking = timeline if thinking is None else thinking
    if kind in ("reset", "user_message", "agent_message", "turn_result", "external_turn_end", "done", "interrupted"):
        names.pop(_THOUGHT_SEGMENT_SEEN, None)
    if kind == "thought_segment":
        text = str(get("text") or "")
        if show_thinking and text.strip():
            names[_THOUGHT_SEGMENT_SEEN] = True
            return [_item("reasoning", "thinking", text)]
        return []
    segments_seen = names.pop(_THOUGHT_SEGMENT_SEEN, False) if kind == "model_reply" else False
    said = SAID.get(kind)
    if said and (timeline or len(said) == 2) and get("reason") != "think":
        fields = defaultdict(str, {"source": "model", **{key: value for key, value in record.items() if value is not None}})
        words = fields["answer"] if kind == "verify" else fields["message"] if said[0] == "error" else t("transcript", kind).format_map(fields)
        return [_item(said[0], said[1], words)]
    took, reason = formats.duration(get("seconds") or 0), f": {get('reason')}" if get("reason") else ""
    if kind == "reset":
        return [_item("task", "task", get("instruction") or (get("observation") or {}).get("instruction", ""))]
    if kind == "user_message":
        files, text = get("files") or [], get("text") or ""
        named = [f"@{path}" for path in files if os.path.basename(path) not in text]  # not named in its text
        return [_item("from_parent" if get("sender") == "parent" else "user", "you", " ".join([text] + named).strip(),
                      files=files)]
    if kind == "agent_message":
        # A plain reply's notification refers to the model_reply that owns its display.
        # Independent messages (including replies during a program) still own theirs.
        if get("reply_call") is not None:
            return []
        return [_item("message", "agent", get("text"))]
    if kind == "terminal_output":
        # Exclude control bytes from transcript consumers, including the local terminal.
        text = "".join(char for char in str(get("text") or "") if char in "\t\n" or char.isprintable())
        return [_item("terminal_output", "output", text)]
    if kind == "external_artifacts":
        links = [str(row.get("url") or "") for row in get("artifacts") or []]
        return [_item("external_artifacts", "note", "\n".join(url for url in links if url.startswith("https://")))]
    if kind == "external_question":
        return [_item("external_question", "note", get("text"), schema=get("schema"))]
    if kind == "agent_delegated":
        shared = t("transcript", "windows handed") if get("windows") else ""
        return [_item("agent_started", "note", t("transcript", "started", shared=shared, agent=get("agent"), kind=get("kind"), task=get("task")))]
    if kind == "agent_waited":
        states = ", ".join(f"{agent} {status}" for agent, status in (get("states") or {}).items())
        return [_item(kind, "note", t("transcript", "waited", took=took, states=states))]
    if kind == "agent_report":
        report = str(get("result") or get("error") or "")
        return [_item(kind, "error" if get("status") == "error" else "outcome", t("transcript", "report", took=took, agent=get("agent"), status=get("status"), calls=get("model_calls"))
                      + (f": {report}" if report.strip() else ""))]
    if kind == "model_request" and get("reason") == "think":  # a look again while a program runs, and why
        why = t("transcript", "news") if get("why") == "news" else t("transcript", "a while")
        return [_item("look", "call", t("transcript", "looks again", why=why, program=get("program")), news=get("news") or [])]
    if kind == "model_reply" and get("ahead", "used") != "used":  # written while a program ran: set aside
        return ([_item("while_acting", "agent", LOOK_TAGS.sub("", get("text") or "").strip())] if get("think") else []) + (
            [_item("call_set_aside", "call", t("transcript", "set aside", call=get("call"), ahead=get("ahead")))]
            if timeline else [])
    if kind == "model_reply":
        reply = presentation(record)
        shown, body, thought = reply.get("kind"), reply.get("body") or "", reply.get("thought") or ""
        out = ([_item("reasoning", "thinking", get("reasoning"))]
               if show_thinking and get("reasoning") and not segments_seen else [])
        if shown in ("invalid", "message"):
            out.append(_item(shown, "agent", (get("text") or "") if shown == "invalid" else body))
        else:
            out += [_item("thought", "agent", thought)] if thought else []
            out.append(_item("program", "code", body, reply=shown, thought=thought) if shown in ("python", "action")
                       else _item("verify_ask" if shown == "verify" else "finish", "agent", body))
        usage = get("usage") or {}
        # Tokens, no dollars: only OpenRouter reports a cost (the record keeps it).
        return out + ([_item("usage", "call", t("transcript", "tokens", took=took, given=usage.get("input_tokens"), written=usage.get("output_tokens")))] if timeline else [])
    if kind == "skill_step":
        number, after = f"{get('step')}" + (f"/{get('of')}" if get("of") else ""), t("transcript", "after", took=took) if get("seconds") is not None else ""
        return [_item(kind, "skill" if get("ok") else "error",
                      t("transcript", "skill step", number=number, after=after, reason=reason, skill=get("skill"), what=get("what"), state=t("transcript", "done" if get("ok") else "failed")))]
    if kind == "span_start" and get("lane") in ("skill", "service"):
        names[get("id")] = get("name")
        parameters = ", ".join(f"{key}={value if isinstance(value, str) else json.dumps(value)}"
                               for key, value in (get("parameters") or {}).items())
        return [_item("skill", "skill", f"{get('name')}({parameters})")] if get("lane") == "skill" else []
    names.update({get("id"): get("name") or get("id")} if kind == "entry_start" else {})
    name, claims = names.get(get("id"), get("id")), ", ".join(map(str, get("claims") or []))
    if kind == "entry_start":
        return [_item(kind, "entry", f"{name} ({get('kind', 'program')}" + (t("transcript", "claims also", claims=claims) if get("claims") else ")"))]
    if kind == "entry_claims":
        return [_item(kind, "entry", t("transcript", "claims", name=name, claims=claims or t("transcript", "nothing")))]
    if kind == "entry_end":
        why = get("error") or get("event_kind")
        return [_item(kind, "error" if get("status") == "failed" else "entry", f"{name}: {get('status')}" + (f" ({why})" if why else ""))]
    if kind == "span_end" and get("id") in names and get("event_kind") not in (None, "", "COMPLETED", "PREDICATE_SATISFIED"):
        return [_item("skill_failed", "error", f"{name}: {get('event_kind')}")]
    if kind == "cell":
        result = get("result") or {}
        escalation = result.get("escalation") or {}
        return [_item("result", "result", t("transcript", "result", status=result.get("status"), duration=formats.duration(result.get('seconds') or 0))),
                *([_item("output", "output", result["stdout"])] if result.get("stdout") else []),
                *([_item("cell_error", "error", result["error"])] if result.get("error") else []),
                *([_item("unhandled", "error", t("transcript", "unhandled", kind=(escalation.get('event') or {}).get('kind'), skill=escalation.get('skill')))] if escalation else [])]
    if kind == "protocol_error":
        return [_item("format_error", "note", t("transcript", "format error", message=get("message")))]
    if kind == "confirmation":
        return [_item("approved", "note", t("transcript", "approved")) if get("accepted") else _item("rejected", "note", t("transcript", "rejected", reason=reason))]
    if kind == "environment_attached":
        how = t("transcript", "you allowed") if get("asked") else (t("transcript", "skipped") if get("skipped_confirmation")
                                                     else t("transcript", "settings allow"))
        where = t("transcript", "in", folder=get("folder")) if get("folder") else ""
        return [_item("environment", "note", t("transcript", "took in", where=where, how=how, label=get("label") or get("kind"), why=get("why")), environment=get("kind"), why=get("why"))]
    if kind == "environment_refused":
        return [_item("environment", "note", t("transcript", "not taken", kind=get("kind"), why=get("reason")), environment=get("kind"))]
    if kind == "instructions":
        # The instruction files read (instructions.py): at the start, for a folder that joined,
        # or below the folder when a program touched it; and what was cut or left out.
        files, out = get("files") or [], []
        if files:
            size = sum(item.get("bytes") or 0 for item in files)
            out.append(_item("instructions", "note", (t("transcript", "instructions below") if get("nested") else
                                                      t("transcript", "instructions"))
                             + ", ".join(item["label"] + (t("transcript", "cut") if item.get("cut") else "") for item in files)
                             + f" ({size / 1024:.1f} KB)", files=[item["path"] for item in files]))
        out += [_item("instructions", "note", warning, warning=True) for warning in get("warnings") or ()]
        return out
    if kind == "agents_enabled":
        return [_item("environment", "note", t("transcript", "agents on") if get("enabled")
                      else t("transcript", "agents off"))]
    if kind == "physical_request" and get("sensitive"):
        names.update({f"physical:{get('id')}": say("label.that_app")} if get("id") else {})
        return [_item(kind, "note", say("sensitive", kind=say(f"sensitive.{get('sensitive')}"), target=get("target")),
                      sensitive=get("sensitive"), why=get("why"))]
    if kind == "physical_request":
        doing, app = physical(record)
        names.update({f"physical:{get('id')}": app} if get("id") else {})
        window = f" ({get('window')})" if get("window") and get("window") != app else ""
        return [_item(kind, "note", say("request", doing=say(doing), app=app, window=window), app=app, doing=doing, why=get("why"))]
    if kind == "worker_approval_result" and get("outcome") == "unknown":
        return [_item("delivery_unknown", "note", t("transcript", "outcome unknown"))]
    if kind == "physical_answer":
        remember = get("remember") if f"allowed.{get('remember')}" in WORDS else "once"
        app = names.get(f"physical:{get('id')}") or say("label.that_app")
        return [_item("allowed", "note", say(f"allowed.{remember}", app=app), remember=remember, app=app) if get("accepted")
                else _item("refused", "note", say("refused", reason=reason))]
    if kind == "state":
        if get("status") == "IDLE" and get("reason") in TEXTS["turn over"]:
            # The turn ended without an answer: why, before the user's turn.
            return [_item("state", "turn", t("transcript", "turn over", why=t("turn over", get("reason")))), _item("state", "turn", t("transcript", "your turn"), status="IDLE")]
        words = t("transcript", "your turn") if get("status") == "IDLE" else t("session", "PAUSED") if get("status") == "PAUSED" else get("status") in ENDED and t("transcript", "over", why=get("reason"))
        return [_item("state", "turn", words, status=get("status"))] if words else []
    if kind == "outcome":
        outcome = get("outcome") or {}
        return [_item("outcome", "outcome", t("transcript", "evaluator", success=outcome.get('success'), reward=outcome.get('reward'), process_score=outcome.get('process_score'), steps=outcome.get('steps')))]
    if timeline and kind in ("policy_to_end", "wrap_up"):
        return [_item(kind, "end", f"{kind.replace('_', ' ')}: {get('status')}" + (f": {get('error')}" if get("error") else ""))]
    if kind == "library" and get("action") in ("admitted", "rejected", "promoted"):
        # What the agent learned (runtime/learning/learner.py): an entry kept, waiting for its test, refused, or re-graded.
        if get("action") == "admitted":
            text = (t("transcript", "learned", section=get("section"), name=get("name"), evidence=get("evidence"), origin=get("origin")) if get("admitted")
                    else t("transcript", "proposed", section=get("section"), name=get("name"), origin=get("origin")))
        elif get("action") == "rejected":
            text = t("transcript", "not learned", kind=get("kind"), name=get("name"), why=str(get('reason'))[:200])
        else:
            text = f"{get('key')}: {get('evidence')}"
        return [_item("learned", "note", text)]
    if timeline and kind in ("library", "library_loaded") and (get("action") or "loaded") == "loaded":
        return [_item("library_loaded", "end", t("transcript", "library", version=str(get('version'))[:12], status=get("status")))]
    return []


# A transcript item's line around its text, by kind: the marks around it, or the name of its words in texts.py ("line"); with a
# number, its lines one by one, at most that many (with True, the blank ones left out). Other kinds: the text as it is.
FORMS = {
    "task": ("task",), "user": ("user",), "from_parent": ("from_parent",),
    "while_acting": ("while_acting", 6, True), "reasoning": ("reasoning", 12, True),
    "thought": ("thought", 40), "message": ("thought", 40), "invalid": ("thought", 40),
    "program": ("  | {}", 60), "verify_ask": ("verify_ask",),
    "finish": ("finish",), "usage": ("  ({})",), "skill_step": ("    · {}",),
    "program_stopped": ("({})",), "skill": ("  > {}",), "entry_start": ("+ {}",), "entry_claims": ("~ {}",),
    "entry_end": ("- {}",), "skill_failed": ("  ! {}",), "result": ("  = {}",), "output": ("    {}", 20),
    "cell_error": ("    {}", 8), "unhandled": ("    {}",), "verifier": ("verifier",),
    "format_error": ("({})",), "approval_request": ("approval_request",),
    "approved": ("({})",), "rejected": ("({})",), "allowed": ("({})",), "refused": ("({})",), "stuck": ("({})",),
    "state": ("-- {} --",), "error": ("error",), "learned": ("  * {}",), "environment": ("({})",),
}


def approval_options(item: dict) -> list[tuple[str | None, str]]:
    """The approval scopes and labels offered for a transcript request."""
    from harness.runtime.safety.input import REMEMBER

    keys = item.get("keys") or {}
    scopes = REMEMBER if item["kind"] == "physical_request" and not keys.get("sensitive") else ("once",)
    return [(scope, say(f"answer.{scope}", app=keys.get("app"))) for scope in scopes] + [
        (None, say("answer.no"))]


def _around(form: str, text: str) -> str:
    return form.format(text) if "{}" in form else t("line", form, text=text)


def item_lines(item: dict) -> list[tuple[str, str]]:
    """The plain-text lines of one transcript item, each with its role."""
    kind, role, text, keys = item["kind"], item["role"], item["text"], item.get("keys") or {}
    if kind == "look":
        news = keys.get("news") or []
        return ([(role, text)] + [(role, f"  - {line}") for line in news[:6]]
                + ([(role, t("transcript", "and more", count=len(news) - 6))] if len(news) > 6 else []))
    if kind == "agent_report":
        cut = text.find("): ") + 1 or len(text)
        rows = clip_lines(text[cut + 2:], 12)
        return [(role, text[:cut] + (": " + rows[0] if rows else ""))] + [("output", "    " + row) for row in rows[1:]]
    if kind == "physical_request":
        why = t("transcript", "why", why=keys['why']) if keys.get("why") else ""
        answers = [((t("transcript", "reject") if scope is None else "/approve" if scope == "once" else f"/approve {scope}"),
                    words) for scope, words in approval_options(item)]
        return [(role, text + why + "".join(f"\n    {command:<20}{words}" for command, words in answers))]
    if kind == "state" and keys.get("status") == "PAUSED":
        return [(role, t("transcript", "paused"))]
    form = FORMS.get(kind, ("{}",))
    if len(form) == 1:
        return [(role, _around(form[0], text))]
    return [(role, _around(form[0], line)) for line in clip_lines(text, form[1])
            if not (len(form) > 2 and form[2]) or line.strip()]


def record_lines(record, names, timeline=False, *, thinking=None) -> list[tuple[str, str]]:
    """The lines of one record, each with its role, using the shared item renderer."""
    return [line for found in items(record, names, timeline, thinking=thinking) for line in item_lines(found)]


class TextTranscript:
    """Lines for the records of one conversation, in order, each after the path of its
    lane (blank for the conversation's own: the user's messages, its status); with
    `timeline`, the lines a finished episode's record shows too (record_lines)."""

    def __init__(self, timeline=False, *, thinking=None):
        self.names = {}
        self.lanes = Lanes()
        self.timeline = timeline
        self.thinking = thinking
        self.width = len("model")

    def parts(self, record) -> list[tuple[str, str, str]]:
        """The lines of `record` as (kind, lane path, text)."""
        lines = record_lines(record, self.names, timeline=self.timeline, thinking=self.thinking)
        path = self.lanes.add(record) or ""
        self.width = max(self.width, len(path))
        return [(kind, path, text) for kind, text in lines]

    def lines(self, record) -> list[str]:
        return [f"{path:<{self.width}}  {text}" for _, path, text in self.parts(record)]
