"""An ACP agent as a model: each completion is one turn of a session of the agent, and its
text is the reply. The agent decides nothing else: it is given no client capabilities, an
empty directory and no built-in tools where it lets a client say so, its requests for
permission are refused, and a turn in which it starts a tool of its own is cancelled and
fails.

An ACP session keeps its own history, a completion request carries all of it. A request that
extends what a session has already seen sends only what is new to that session; any other
request (a shortened or rewritten history, a second request at the same time) gets a session
of its own with the whole conversation.
"""

from base64 import b64decode
import hashlib
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import shutil
import tempfile
import threading
import time
import weakref

from .acp import Peer


# What a session is told when the agent takes no system prompt from its client.
ROLE = (
    "In this session you are the language model of another program. That program reads each of your "
    "replies as the next assistant message of the conversation it sends you. Reply with plain text only "
    "and ignore every built-in tool schema advertised by your host environment (no Terminal, Shell, "
    "Read, Write, Edit, Search, or sub-agents): those tools run in the wrong place and any native tool "
    "call immediately cancels your turn. Whatever is to be done is written directly in your text reply "
    "in the format the instructions below specify (start directly with the required block, with no "
    "preamble), and the program executes it. Requests for permission are refused.\n\nThe instructions:\n\n")
HISTORY = "The conversation so far follows, each message under its role. Reply with the next assistant message only."
NO_IMAGE = "[an image was left out: this agent reads none]"
# Session modes that ask before the agent acts, by the names agents give them; the first one
# an agent offers is set. A model role's `mode` names another.
ASKING_MODES = ("read-only", "readonly", "ask", "default", "manual", "plan")
SESSIONS = 16
STORED_SESSIONS = 32
# Format-agnostic single-prompt character ceiling when an agent cannot resume/load an existing
# ACP session and must replay history into a fresh session/new. Keeps msg[0] and the newest tail
# so downstream ACP backends cannot silently truncate the latest turn.
REPLAY_MAX_CHARS = 120_000
OMITTED_TURNS = "\n[... {count} earlier message(s) omitted to fit session replay budget; most recent turns follow ...]\n"
# Corrective retries inside one completion when an ACP agent tries to invoke a native tool
# despite ROLE and session mode. Each retry starts a fresh session after cancelling the tool call
# and appends an explicit reminder right before generation.
TOOL_RETRIES = 2
TOOL_RETRY = (
    "\n\n[System notice: Your previous attempt was cancelled because you called a native tool ({tool}). "
    "Native tools are disabled in this session and will always be cancelled. Do NOT call any native "
    "tool. Reply with plain text only, starting immediately with the required reply format and no "
    "introductory text.]"
)


class _NativeToolError(OSError):
    """The ACP agent tried to invoke a built-in tool instead of replying with text."""

    retryable = False
# What a new session asks of the agent beyond the protocol, under the names agents read
# (an agent ignores another's): no built-in tools, and for Claude's agent none of the
# user's settings, memory files or connected MCP servers either. Without the last two its
# session carries every tool the user connected (about 230,000 tokens a turn, measured,
# against under 1,000). A model role's `session_meta` adds to it.
SESSION_META = {"disableBuiltInTools": True,
                "claudeCode": {"options": {"settingSources": [], "strictMcpConfig": True}}}
DATA_URL = re.compile(r"data:([^;,]+);base64,(.*)", re.DOTALL)


# How many messages at a session's end the caller may have left out of its next request (a
# reply it did not keep, with the question that got it) for the session still to go on.
DROPPED = 4
# The text a caller puts where an image was once it stops sending it (the harness's history
# keeps a view for a reply or two): a message that differs only in that is the same message.
OMITTED = ("[earlier image omitted]", "[image not sent: this model reads no images]")
NOT_KEPT = "(The program did not keep your last {count} message(s) of this session: go on from the conversation before them.)\n\n"
SYSTEM_CHANGED = ("(The {what} changed. After the part ending with\n«{before}»\nit now reads:\n{now}\n"
                  "{after}What it said there before no longer holds.)\n\n")
# Text that was only added (nothing of the old text went): everything said before stands.
SYSTEM_ADDED = ("(This was added to the {what}, after the part ending with\n«{before}»:\n{now}\n"
                "Everything the {what} said before still holds, your task included: go on with it.)\n\n")


def _key(message) -> str:
    """A message's identity for matching a request against what a session saw: its role and
    its text, without its images and without the notes that stand where an image was."""
    content = message.get("content")
    if not isinstance(content, str):
        content = [part.get("text") or "" for part in content or []
                   if part.get("type") == "text" and part.get("text") not in OMITTED]
    return hashlib.sha256(json.dumps([message.get("role"), content], ensure_ascii=False).encode()).hexdigest()


def _follows(seen: list, asked: list):
    """How many messages of the request `asked` a session that `seen` these (both lists of
    message keys) already has, or None when the request is not its conversation. It is when
    it begins as the session did, goes on as it did up to at most DROPPED messages before
    the session's end (the caller left out what came last), and has at least one message
    new to the session. A conversation that was compacted begins with another message: it
    is a new session, which then holds the summary and no more."""
    length = 0
    while length < len(seen) and length < len(asked) and seen[length] == asked[length]:
        length += 1
    return length if length and len(seen) - length <= DROPPED and length < len(asked) else None


def _system_change(old: str, new: str, what: str = "instructions") -> str:
    """What to tell a session whose system prompt was `old` when the request's is `new`."""
    if old == new:
        return ""
    start = 0
    while start < min(len(old), len(new)) and old[start] == new[start]:
        start += 1
    end = 0
    while end < min(len(old), len(new)) - start and old[-1 - end] == new[-1 - end]:
        end += 1
    now = new[start:len(new) - end]
    if start + end == len(old) and now:
        return SYSTEM_ADDED.format(what=what, before=new[max(0, start - 80):start], now=now)
    after = "and go on as before.\n" if end else ""
    return SYSTEM_CHANGED.format(what=what, before=new[max(0, start - 80):start],
                                 now=now or "(nothing: that part was removed)", after=after)


def _blocks(content, images: bool) -> list:
    """Chat Completions content (a string or parts) as ACP content blocks."""
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content else []
    blocks = []
    for part in content or []:
        if part.get("type") == "text":
            blocks.append({"type": "text", "text": part.get("text") or ""})
        elif part.get("type") == "image_url":
            found = DATA_URL.fullmatch(str((part.get("image_url") or {}).get("url") or ""))
            if images and found:
                b64decode(found.group(2), validate=True)
                blocks.append({"type": "image", "mimeType": found.group(1), "data": found.group(2)})
            else:
                blocks.append({"type": "text", "text": NO_IMAGE})
        else:
            raise ValueError(f"unsupported content part: {part.get('type')}")
    return blocks


def _blocks_chars(blocks: list) -> int:
    return sum(len(block.get("text") or "") for block in blocks if block.get("type") == "text")


def _clip_tail(text: str, budget: int) -> str:
    if len(text) <= budget:
        return text
    if budget <= 80:
        return text[-budget:]
    marker = "[... earlier text omitted ...]\n"
    return marker + text[-(budget - len(marker)):]


def _clip_head_tail(text: str, budget: int) -> str:
    if len(text) <= budget:
        return text
    if budget <= 120:
        return text[:budget]
    marker = "\n[... omitted to fit session replay budget ...]\n"
    avail = budget - len(marker)
    head = avail // 2
    return text[:head] + marker + text[-(avail - head):]


def _fit_replay(messages: list, images: bool, budget: int) -> list[tuple[str, list]]:
    """Format-agnostic fallback guard when replaying history into a fresh session/new exceeds
    `budget` chars: preserves msg[0] and walks backwards from the newest message so the latest
    turns are never silently truncated by the downstream ACP agent."""
    entries = [(str(m.get("role") or "user"), _blocks(m.get("content"), images)) for m in messages]
    entry_size = lambda role, blocks: len(f"\n[{role}]\n") + _blocks_chars(blocks)
    if sum(entry_size(role, blocks) for role, blocks in entries) <= budget:
        return entries

    last_role, last_blocks = entries[-1]
    last_max = max(4000, budget - 4000)
    if _blocks_chars(last_blocks) > last_max:
        last_text = "".join(b.get("text") or "" for b in last_blocks if b.get("type") == "text")
        last_blocks = [{"type": "text", "text": _clip_tail(last_text, last_max)},
                       *[b for b in last_blocks if b.get("type") != "text"]]
    last_entry = (last_role, last_blocks)
    used = entry_size(*last_entry)

    first_role, first_blocks = entries[0]
    first_cap = max(2000, min(24_000, (budget - used) // 3))
    if _blocks_chars(first_blocks) > first_cap:
        first_text = "".join(b.get("text") or "" for b in first_blocks if b.get("type") == "text")
        first_blocks = [{"type": "text", "text": _clip_head_tail(first_text, first_cap)},
                        *[b for b in first_blocks if b.get("type") != "text"]]
    first_entry = (first_role, first_blocks)
    used += entry_size(*first_entry) + 120

    kept_rev = [last_entry]
    omitted = 0
    single_cap = max(4000, budget // 4)
    for idx in range(len(entries) - 2, 0, -1):
        role, blocks = entries[idx]
        if _blocks_chars(blocks) > single_cap:
            txt = "".join(b.get("text") or "" for b in blocks if b.get("type") == "text")
            blocks = [{"type": "text", "text": _clip_head_tail(txt, single_cap)},
                      *[b for b in blocks if b.get("type") != "text"]]
        sz = entry_size(role, blocks)
        if used + sz <= budget:
            kept_rev.append((role, blocks))
            used += sz
        else:
            omitted = idx
            break
    kept_tail = list(reversed(kept_rev))
    if omitted > 0:
        return [first_entry, ("", [{"type": "text", "text": OMITTED_TURNS.format(count=omitted)}]), *kept_tail]
    return [first_entry, *kept_tail]


def _text(message) -> str:
    """A message's text, without its images."""
    content = message.get("content")
    if isinstance(content, str):
        return content
    return "\n".join(part.get("text") or "" for part in content or [] if part.get("type") == "text")


def _shape(message) -> str:
    """A message in a few words, for the trace of why a session could not go on."""
    content = message.get("content")
    if isinstance(content, str):
        return f"{message.get('role')} text {len(content)}: {content[:70]!r}"
    texts = [part.get("text") or "" for part in content or [] if part.get("type") == "text"]
    images = sum(1 for part in content or [] if part.get("type") != "text")
    return f"{message.get('role')} {len(texts)} texts {sum(map(len, texts))} chars, {images} images: {(texts[0] if texts else '')[:70]!r}"


class _Conversation:
    """One session of the agent and the messages it has seen."""

    def __init__(self, identifier, system, native_system):
        self.id = identifier
        self.system = system
        # Whether the agent took `system` as the session's own system prompt.
        self.native_system = native_system
        self.keys = []
        self.busy = True
        self.used = time.monotonic()
        self.updates = Queue()
        self.cost = 0.0
        # The tokens the agent's model can read at most, as its usage updates say (None: not said).
        self.window = None
        self.shapes = {}
        self.dropped = 0
        # For a request that goes on from it: where its new messages begin.
        self.sent = 0


def _weak(method):
    """`method` of an object, called through a weak reference: the peer's reader thread
    holds these, and a strong one would keep the model (and its process) alive for ever."""
    reference = weakref.WeakMethod(method)

    def call(*arguments):
        target = reference()
        if target is not None:
            return target(*arguments)
    return call


def _close(holder):
    peer, holder["peer"] = holder.get("peer"), None
    if peer is not None:
        peer.close()
    if holder.get("ephemeral", True):
        shutil.rmtree(holder["directory"], ignore_errors=True)


class AcpModel:
    """The transport of a model role with backend "acp" (runtime/decision/model.py
    ChatModel): called with a Chat Completions request, it answers in that shape. `argv`
    and `environment` start the agent; `config` is the role (agent, model,
    reasoning_effort, mode)."""

    streams_text = True
    cancellable = True
    # The agent calls the model with its own sign-in, under the user's plan: what it reports
    # as cost is the list price of the call, which a spending account does not charge.
    plan = True

    def __init__(self, config, argv, environment=None, auth_method=None, *, session_store=None):
        self.agent = str(config.get("agent") or "acp")
        self.model = config.get("model") or None
        self.effort = config.get("reasoning_effort") or None
        raw_opts = config.get("model_options")
        self.model_options = {str(k): str(v) for k, v in raw_opts.items() if k and v is not None and str(v) != ""} \
            if isinstance(raw_opts, dict) else {}
        self.mode = config.get("mode") or None
        self.meta = {**SESSION_META, **(config.get("session_meta") or {})}
        argv = list(argv)
        if argv and Path(argv[0]).stem.lower() == "agy" and "acp" in argv[1:] \
                and not any(a.startswith("--include-default-customizations") for a in argv[1:]):
            # When Antigravity CLI acts as a pure-text model backend, skip loading default
            # skills/plugins/rules into every session so prompt size and turn latency stay low.
            argv.append("--include-default-customizations=false")
        self.argv, self.environment, self.auth_method = argv, environment, auth_method
        self.lock = threading.Lock()
        self.connecting = threading.Lock()
        self.starting = None
        self.sessions = {}
        self.capabilities = {}
        self.available_commands = []
        raw_store = session_store if session_store is not None else config.get("session_store")
        self.store_dir = Path(raw_store) if raw_store else None
        if self.store_dir is not None:
            cwd = self.store_dir / "cwd"
            cwd.mkdir(parents=True, exist_ok=True)
            self.holder = {"peer": None, "directory": str(cwd), "ephemeral": False}
        else:
            # The agent works nowhere: an empty directory of this model's own.
            self.holder = {"peer": None, "directory": tempfile.mkdtemp(prefix="harness-acp-model-"), "ephemeral": True}
        weakref.finalize(self, _close, self.holder)

    def close(self):
        with self.lock:
            self.sessions.clear()
        _close(self.holder)

    # ------------------------------------------------------------ the connection

    def _peer(self):
        with self.connecting:
            peer = self.holder["peer"]
            if peer is not None and not peer.closed and peer.process.poll() is None:
                return peer
            with self.lock:
                self.sessions.clear()
            os.makedirs(self.holder["directory"], exist_ok=True)   # closed once: it is used again
            peer = self.starting = Peer(self.argv, self.holder["directory"], _weak(self._receive),
                                        _weak(self._lost), self.environment)
            peer.start()
            try:
                answer = peer.request("initialize", {"protocolVersion": 1,
                                                     "clientCapabilities": {"_meta": {"parameterizedModelPicker": True}},
                                                     "clientInfo": {"name": "the-harness", "version": "1"}}).result(30)
                if answer.get("protocolVersion") != 1:
                    raise ValueError("the agent did not negotiate ACP v1")
                self.capabilities = answer.get("agentCapabilities") or {}
                if self.auth_method:
                    peer.request("authenticate", {"methodId": self.auth_method}).result(30)
            except BaseException:
                peer.close()
                raise
            self.holder["peer"] = peer
            return peer

    def _lost(self, problem):
        with self.lock:
            sessions, self.sessions = self.sessions, {}
        for conversation in sessions.values():
            conversation.updates.put({"lost": problem})

    def _receive(self, message):
        method, params, identifier = message["method"], message.get("params") or {}, message.get("id")
        if method == "session/update" and identifier is None:
            update = params.get("update") or {}
            if update.get("sessionUpdate") == "available_commands_update":
                cmds = update.get("availableCommands")
                if isinstance(cmds, list):
                    with self.lock:
                        self.available_commands = [dict(row) for row in cmds if isinstance(row, dict)]
            with self.lock:
                conversation = self.sessions.get(params.get("sessionId"))
            if conversation is not None:
                conversation.updates.put(update)
        elif method == "session/request_permission" and identifier is not None:
            refusal = next((row.get("optionId") for row in params.get("options") or []
                            if row.get("kind") == "reject_once"), None)
            outcome = {"outcome": "selected", "optionId": refusal} if refusal else {"outcome": "cancelled"}
            self._reply(identifier, result={"outcome": outcome})
        elif method == "elicitation/create" and identifier is not None:
            self._reply(identifier, result={"action": "decline"})
        elif identifier is not None:
            self._reply(identifier, error={"code": -32601, "message": "Unsupported client method"})

    def _reply(self, identifier, **answer):
        # A request can come while the connection is still being set up (self.holder has no peer yet).
        peer = self.holder["peer"] or self.starting
        if peer is not None:
            peer.reply(identifier, **answer)

    # ------------------------------------------------------------ sessions

    def _resume_method(self) -> str | None:
        """Standard ACP v1 session resumption method advertised by the agent: prefer lightweight
        `session/resume` (no history replay), falling back to `session/load`."""
        lifecycle = self.capabilities.get("sessionCapabilities") or {}
        if lifecycle.get("resume") is not None:
            return "session/resume"
        if self.capabilities.get("loadSession") or lifecycle.get("load") is not None:
            return "session/load"
        return None

    def _store_path(self) -> Path | None:
        return (self.store_dir / "sessions.json") if self.store_dir is not None else None

    def _read_store(self) -> list[dict]:
        path = self._store_path()
        if path is None or not path.is_file():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        rows = data.get("sessions") if isinstance(data, dict) else None
        return [r for r in rows if isinstance(r, dict) and isinstance(r.get("id"), str) and isinstance(r.get("keys"), list)] \
            if isinstance(rows, list) else []

    def _write_store(self, rows: list[dict]) -> None:
        path = self._store_path()
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            kept = sorted(rows, key=lambda r: float(r.get("used") or 0.0), reverse=True)[:STORED_SESSIONS]
            payload = json.dumps({"schema": 1, "sessions": kept}, ensure_ascii=False)
            tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_text(payload, encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            pass

    def _save_stored(self, conversation: _Conversation) -> None:
        if self.store_dir is None or not conversation.keys:
            return
        with self.lock:
            rows = [r for r in self._read_store() if r.get("id") != conversation.id]
            rows.append({
                "id": conversation.id,
                "cwd": self.holder["directory"],
                "keys": list(conversation.keys),
                "system": conversation.system,
                "native_system": bool(conversation.native_system),
                "window": conversation.window,
                "cost": float(conversation.cost or 0.0),
                "used": time.time(),
            })
            self._write_store(rows)

    def _forget_stored(self, session_id: str) -> None:
        if self.store_dir is None:
            return
        with self.lock:
            rows = self._read_store()
            kept = [r for r in rows if r.get("id") != session_id]
            if len(kept) != len(rows):
                self._write_store(kept)

    def _try_resume_stored(self, peer, keys) -> _Conversation | None:
        method = self._resume_method()
        if method is None or self.store_dir is None:
            return None
        with self.lock:
            active_ids = set(self.sessions)
            candidates = []
            for row in self._read_store():
                sid = row["id"]
                if sid in active_ids:
                    continue
                match = _follows(row["keys"], keys)
                if match is not None:
                    candidates.append((match, float(row.get("used") or 0.0), row))
            candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        for found, _, row in candidates:
            sid = row["id"]
            cwd = str(row.get("cwd") or self.holder["directory"])
            os.makedirs(cwd, exist_ok=True)
            conversation = _Conversation(sid, str(row.get("system") or ""), bool(row.get("native_system")))
            conversation.window = row.get("window")
            conversation.cost = float(row.get("cost") or 0.0)
            conversation.keys = list(row["keys"][:found])
            conversation.dropped = len(row["keys"]) - found
            conversation.sent = found
            with self.lock:
                if sid in self.sessions:
                    continue
                self.sessions[sid] = conversation
            try:
                answer = peer.request(method, {
                    "sessionId": sid, "cwd": cwd, "mcpServers": [], "_meta": self.meta,
                }).result(45)
                # Per ACP spec, session/load replays prior turns via session/update before returning.
                while True:
                    try:
                        conversation.updates.get_nowait()
                    except Empty:
                        break
                self._configure(peer, conversation, answer if isinstance(answer, dict) else {})
                with self.lock:
                    idle = sorted((r for r in self.sessions.values() if not r.busy), key=lambda r: r.used)
                    for stale in idle[:max(0, len(idle) - SESSIONS)]:
                        self._evict(stale, peer)
                return conversation
            except BaseException:
                with self.lock:
                    self.sessions.pop(sid, None)
                self._forget_stored(sid)
        return None

    def _session(self, system, keys, *, fresh=False):
        """The idle session that can go on with `keys`, or a new one: (conversation, whether
        it is new). Checks in-memory sessions first, then resumes persisted ACP sessions via
        standard `session/resume` or `session/load` before falling back to `session/new`."""
        peer = self._peer()
        if not fresh:
            with self.lock:
                best, found = None, None
                for conversation in self.sessions.values():
                    match = None if conversation.busy else _follows(conversation.keys, keys)
                    if match is not None and (found is None or match > found):
                        best, found = conversation, match
                if best is not None:
                    best.busy = True
                    best.dropped = len(best.keys) - found
                    best.keys = best.keys[:found]
                    best.sent = found          # the request's messages from here on are new to it
                    return best, False
            resumed = self._try_resume_stored(peer, keys)
            if resumed is not None:
                return resumed, False
            self._why_new(system, keys)
        native = bool((((self.capabilities.get("sessionCapabilities") or {}).get("systemPrompt") or {})
                       .get("mode") or {}).get("override") is not None) and bool(system)
        params = {"cwd": self.holder["directory"], "mcpServers": [], "_meta": self.meta}
        if native:
            params["systemPrompt"] = {"mode": "override", "content": [{"type": "text", "text": system}]}
        answer = peer.request("session/new", params).result(60)
        conversation = _Conversation(answer["sessionId"], system, native)
        with self.lock:
            self.sessions[conversation.id] = conversation
            idle = sorted((row for row in self.sessions.values() if not row.busy), key=lambda row: row.used)
            for stale in idle[:max(0, len(idle) - SESSIONS)]:
                self._evict(stale, peer)
        try:
            self._configure(peer, conversation, answer)
        except BaseException:
            with self.lock:
                self._drop(conversation, peer)
            raise
        return conversation, True

    def _why_new(self, system, keys):
        """With HARNESS_ACP_TRACE set to a file: why no session could go on (for each one:
        whether the system prompt differs, how many messages match, where they part)."""
        import os

        path = os.environ.get("HARNESS_ACP_TRACE")
        if not path:
            return
        rows = []
        with self.lock:
            for conversation in self.sessions.values():
                seen = conversation.keys
                same = 0
                while same < min(len(seen), len(keys)) and seen[same] == keys[same]:
                    same += 1
                rows.append({"follows": _follows(seen, keys),"busy": conversation.busy, "same_system": conversation.system == system,
                             "system_lengths": [len(conversation.system), len(system)],
                             "seen": len(seen), "asked": len(keys), "same_prefix": same,
                             "parts_at": getattr(self, "_shapes", {}).get(keys[same]) if same < len(keys) else None,
                             "had_at": conversation.shapes.get(seen[same]) if same < len(seen) else None})
        with open(path, "a", encoding="utf-8") as file:
            file.write(json.dumps({"time": time.time(), "sessions": rows}) + "\n")

    def _evict(self, conversation, peer):
        """Evict an idle session from RAM. When the agent supports resume/load, keep the server-side
        session intact so it can be re-attached later via session/resume or session/load."""
        self.sessions.pop(conversation.id, None)
        if self._resume_method() is None and self.store_dir is None:
            if (self.capabilities.get("sessionCapabilities") or {}).get("close") is not None and not peer.closed:
                try:
                    peer.request("session/close", {"sessionId": conversation.id})
                except (RuntimeError, ValueError):
                    pass

    def _drop(self, conversation, peer):
        self.sessions.pop(conversation.id, None)
        if (self.capabilities.get("sessionCapabilities") or {}).get("close") is not None and not peer.closed:
            try:
                peer.request("session/close", {"sessionId": conversation.id})
            except (RuntimeError, ValueError):
                pass

    def _configure(self, peer, conversation, session):
        options = list(session.get("configOptions") or [])
        modes = [row.get("id") for row in (session.get("modes") or {}).get("availableModes") or []]

        def flat_values(option):
            rows = [choice for item in (option or {}).get("options") or ()
                    for choice in item.get("options", [item])]
            return [row.get("value") for row in rows if isinstance(row, dict) and isinstance(row.get("value"), str)]

        def apply_option(option, value, what):
            nonlocal options
            offered = flat_values(option)
            if offered and value not in offered:
                raise ValueError(f"{self.agent} offers no {what} {value!r}: choose one of {', '.join(map(str, offered))}")
            if option.get("currentValue") != value:
                answer = peer.request("session/set_config_option",
                                      {"sessionId": conversation.id, "configId": option["id"], "value": value}).result(30)
                if isinstance(answer, dict) and isinstance(answer.get("configOptions"), list):
                    options = answer["configOptions"]

        def choose(category, value, what):
            candidates = [row for row in options if row.get("category") == category]
            if category == "thought_level" and len(candidates) > 1:
                option = next((row for row in candidates if value in flat_values(row)), None) or next(
                    (row for row in candidates if not (len(flat_values(row)) == 2 and set(v.lower() for v in flat_values(row)) & {"false", "off", "0"})),
                    candidates[0],
                )
            else:
                option = candidates[0] if candidates else None
            if option is None:
                # Running on its own choice under the name asked for would put a result under a
                # model that never ran.
                raise ValueError(f"{self.agent} has no {what} to set: it chooses its own. Write \"default\" "
                                 f"as the {what} to take that.")
            apply_option(option, value, what)

        effective_model = self.model
        effective_effort = self.effort
        effective_options = dict(self.model_options)
        # Seamless fallback for legacy bracket-encoded Cursor variant IDs saved before
        # parameterizedModelPicker was negotiated (e.g. "grok-4.7[context=256k,reasoning_effort=high,fast=true]").
        if effective_model and effective_model != "default":
            model_opt = next((row for row in options if row.get("category") == "model"), None)
            offered_models = flat_values(model_opt)
            if offered_models and effective_model not in offered_models:
                match = re.fullmatch(r"([^\[\]]+)\[([^\[\]]*=[^\[\]]*)\]", effective_model)
                if match and match.group(1) in offered_models:
                    effective_model = match.group(1)
                    for part in match.group(2).split(","):
                        if "=" not in part:
                            continue
                        k, v = (s.strip() for s in part.split("=", 1))
                        if k in ("reasoning_effort", "effort", "thought_level"):
                            effective_effort = effective_effort or v
                        elif k and v and k not in effective_options:
                            effective_options[k] = v

        if effective_model and effective_model != "default":
            choose("model", effective_model, "model")
        if effective_effort and effective_effort != "default":
            choose("thought_level", effective_effort, "reasoning effort")
        for config_id, value in effective_options.items():
            if not value or value == "default":
                continue
            option = next((row for row in options if row.get("id") == config_id
                           and row.get("category") not in ("mode", "model")), None)
            if option is None:
                raise ValueError(f"{self.agent} has no option {config_id!r} for the selected model")
            apply_option(option, value, config_id)

        mode_option = next((row for row in options if row.get("category") == "mode"), None)
        offered = flat_values(mode_option) or modes
        if self.mode and self.mode not in offered:
            raise ValueError(f"{self.agent} offers no mode {self.mode!r}: choose one of {', '.join(map(str, offered))}")
        mode = self.mode or next((name for name in ASKING_MODES if name in offered), None)
        current = (mode_option or {}).get("currentValue") or (session.get("modes") or {}).get("currentModeId")
        if mode and mode != current:
            if mode_option is not None:
                answer = peer.request("session/set_config_option",
                                      {"sessionId": conversation.id, "configId": mode_option["id"], "value": mode}).result(30)
                if isinstance(answer, dict) and isinstance(answer.get("configOptions"), list):
                    options = answer["configOptions"]
            else:
                peer.request("session/set_mode", {"sessionId": conversation.id, "modeId": mode}).result(30)

        # Seed context window size from an explicit ACP `context` config option when available
        # (overridden automatically if the agent emits live `usage_update.size`).
        if conversation.window is None:
            ctx_opt = next((row for row in options if row.get("id") == "context"), None)
            ctx_val = str((ctx_opt or {}).get("currentValue") or "").strip().lower()
            ctx_match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([km])", ctx_val)
            if ctx_match:
                scale = 1_000_000 if ctx_match.group(2) == "m" else 1_000
                conversation.window = int(float(ctx_match.group(1)) * scale)

    # ------------------------------------------------------------ a completion

    def _prompt(self, conversation, new, messages, system=""):
        """What to send for `messages` (those the session has not seen), under `system`."""
        images = bool((self.capabilities.get("promptCapabilities") or {}).get("image"))
        prompt = []
        if new and conversation.system and not conversation.native_system:
            prompt.append({"type": "text", "text": ROLE + conversation.system + "\n\n"})
        if not new:
            # What the caller changed about what this session saw.
            note = NOT_KEPT.format(count=conversation.dropped) if conversation.dropped else ""
            note += _system_change(conversation.system, system)
            conversation.system, conversation.dropped = system, 0
            if note:
                prompt.append({"type": "text", "text": note})
        if len(messages) == 1 and messages[0].get("role") == "user":
            return prompt + _blocks(messages[0].get("content"), images)
        prompt.append({"type": "text", "text": HISTORY})
        if new:
            header_chars = _blocks_chars(prompt)
            msg_budget = max(24_000, REPLAY_MAX_CHARS - header_chars)
            entries = _fit_replay(messages, images, msg_budget)
        else:
            entries = [(str(message.get("role") or "user"), _blocks(message.get("content"), images))
                       for message in messages]
        for role, blocks in entries:
            if role:
                prompt.append({"type": "text", "text": f"\n[{role}]\n"})
            prompt.extend(blocks)
        return prompt

    def __call__(self, url, headers, payload, timeout, on_text=None, *, cancellation=None):
        messages = list(payload["messages"])
        system = ""
        if messages and messages[0].get("role") == "system":
            content = messages.pop(0)["content"]
            system = content if isinstance(content, str) else "".join(part.get("text") or "" for part in content)
        if not messages:
            raise ValueError("a completion needs a message")
        keys = [_key(message) for message in messages]
        self._shapes = {key: _shape(message) for key, message in zip(keys, messages)}
        failed_tool = None
        prior_cost = 0.0
        for attempt in range(TOOL_RETRIES + 1):
            if cancellation is not None:
                cancellation.check()
            conversation, new = self._session(system, keys, fresh=attempt > 0)
            peer = self.holder["peer"]
            kept = False
            retry_tool = None
            try:
                if new:
                    conversation.sent = 0
                kept_keys, fresh_at = conversation.keys, conversation.sent
                prompt = self._prompt(conversation, new, messages[fresh_at:], system)
                if failed_tool is not None:
                    prompt = [*prompt, {"type": "text", "text": TOOL_RETRY.format(tool=failed_tool)}]
                while True:  # what an earlier turn left behind
                    try:
                        conversation.updates.get_nowait()
                    except Empty:
                        break
                turn = peer.request("session/prompt", {"sessionId": conversation.id, "prompt": prompt})
                text, reasoning, cost = [], [], conversation.cost
                quiet = time.monotonic()
                while not turn.done() or not conversation.updates.empty():
                    if cancellation is not None and cancellation.event.is_set():
                        peer.notify("session/cancel", {"sessionId": conversation.id})
                        cancellation.check()
                        raise RuntimeError("the completion was cancelled")
                    try:
                        update = conversation.updates.get(timeout=0.05)
                    except Empty:
                        if time.monotonic() - quiet > timeout:
                            peer.notify("session/cancel", {"sessionId": conversation.id})
                            raise OSError(f"{self.agent} sent nothing for {timeout:g} s")
                        continue
                    quiet = time.monotonic()
                    kind = update.get("sessionUpdate")
                    if "lost" in update:
                        raise OSError(f"{self.agent} ended: {update['lost']}")
                    if kind in ("agent_message_chunk", "agent_thought_chunk"):
                        part = update.get("content") or {}
                        piece = str(part.get("text") or "") if part.get("type") == "text" else ""
                        if piece:
                            (text if kind == "agent_message_chunk" else reasoning).append(piece)
                            if on_text is not None:
                                on_text("text" if kind == "agent_message_chunk" else "reasoning", piece)
                    elif kind == "tool_call":
                        # It acts for itself instead of answering: cancel immediately so nothing runs
                        # locally, then retry in a clean session with explicit corrective guidance.
                        peer.notify("session/cancel", {"sessionId": conversation.id})
                        name = update.get("title") or update.get("kind") or "a tool"
                        if attempt < TOOL_RETRIES:
                            try:
                                turn.result(min(2.0, timeout))
                            except BaseException:
                                pass
                            prior_cost += max(0.0, conversation.cost - cost)
                            retry_tool = name
                            break
                        raise _NativeToolError(f"{self.agent} started a tool of its own ({name}) instead of replying")
                    elif kind == "usage_update":
                        if isinstance(update.get("size"), (int, float)) and update["size"] > 0:
                            conversation.window = int(update["size"])
                        amount = update.get("cost") or {}
                        if amount.get("currency") == "USD" and isinstance(amount.get("amount"), (int, float)):
                            conversation.cost = float(amount["amount"])
                if retry_tool is not None:
                    failed_tool = retry_tool
                    continue
                answer = turn.result()
                reply = "".join(text)
                reason = answer.get("stopReason")
                if not reply and reason != "end_turn":
                    raise OSError(f"{self.agent} ended the turn without a reply ({reason})")
                # What the session has now seen: what it kept, what was new, and its reply.
                conversation.keys = kept_keys + keys[fresh_at:] + [_key({"role": "assistant", "content": reply})]
                conversation.shapes = {**self._shapes, conversation.keys[-1]: _shape({"role": "assistant", "content": reply})}
                conversation.used = time.monotonic()
                kept = True
                self._save_stored(conversation)
                usage = answer.get("usage") or {}
                spent = prior_cost + (conversation.cost - cost)
                return {"id": conversation.id,
                        "usage": {"prompt_tokens": sum(int(usage.get(name) or 0) for name in
                                                       ("inputTokens", "cachedReadTokens", "cachedWriteTokens")),
                                  "completion_tokens": int(usage.get("outputTokens") or 0),
                                  "cost": spent if spent > 0 else None,
                                  **({"context_window": conversation.window} if conversation.window else {}),
                                  "session": "new" if new else "continued"},
                        "choices": [{"message": {"content": reply, **({"reasoning": "".join(reasoning)} if reasoning else {})},
                                     "finish_reason": {"end_turn": "stop", "max_tokens": "length",
                                                       "max_turn_requests": "length"}.get(reason, reason or "stop")}]}
            finally:
                with self.lock:
                    if kept:
                        conversation.busy = False
                    else:  # what the session holds is no longer known
                        self._drop(conversation, peer)
                if not kept:
                    self._forget_stored(conversation.id)
