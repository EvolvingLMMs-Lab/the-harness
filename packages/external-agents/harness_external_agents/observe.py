"""Read a user-selected native session export without acquiring control of it."""

import json
from pathlib import Path
import re
import threading

from .session import Session


MAX_LINE = 4 * 1024 * 1024
_USER_QUERY_BLOCK = re.compile(r"<user_query>\s*(.*?)\s*</user_query>", re.S)
_USER_QUERY_TAG = re.compile(r"</?user_query>")
_SLUG_NON_ALNUM = re.compile(r"[^A-Za-z0-9]+")


def _cursor_slug_part(name: str) -> str:
    return _SLUG_NON_ALNUM.sub("-", name).strip("-")


def _resolve_cursor_slug(slug: str, *, root: Path | None = None) -> Path | None:
    """Resolve a Cursor project folder slug (e.g. `Users-alice-5-my-repo`) back to an
    existing directory on disk by matching normalized directory names from root."""
    if not slug or slug == "empty-window" or slug.isdigit():
        return None
    if root is not None:
        start, remaining = root, slug
    elif len(slug) >= 2 and slug[0].isalpha() and slug[1] == "-" and Path(f"{slug[0].upper()}:\\").exists():
        start, remaining = Path(f"{slug[0].upper()}:\\"), slug[2:]
    else:
        start, remaining = Path("/"), slug
    budget = [64]

    def walk(current: Path, rest: str) -> Path | None:
        if not rest:
            return current
        if budget[0] <= 0 or not current.is_dir():
            return None
        budget[0] -= 1
        try:
            entries = [entry for entry in current.iterdir() if entry.is_dir()]
        except OSError:
            return None
        candidates = []
        for entry in entries:
            part = _cursor_slug_part(entry.name)
            if not part:
                continue
            if rest == part:
                candidates.append((len(part), entry, ""))
            elif rest.startswith(part + "-"):
                candidates.append((len(part), entry, rest[len(part) + 1:]))
        candidates.sort(key=lambda item: (-item[0], item[1].name))
        for _, entry, next_rest in candidates:
            found = walk(entry, next_rest)
            if found is not None:
                return found
        return None

    return walk(start, remaining)


def _cursor_cwd(path: Path, *, root: Path | None = None) -> str:
    """Derive a Cursor transcript's working directory from its `<slug>/agent-transcripts/` path."""
    slug = None
    parents = path.parents
    if len(parents) >= 3 and parents[1].name == "agent-transcripts":
        slug = parents[2].name
    elif len(parents) >= 2 and parents[0].name == "agent-transcripts":
        slug = parents[1].name
    if slug:
        resolved = _resolve_cursor_slug(slug, root=root)
        if resolved is not None:
            return str(resolved)
    return str(path.parent)


def _strip_user_query(text: str) -> str:
    blocks = [match.strip() for match in _USER_QUERY_BLOCK.findall(text) if match.strip()]
    if blocks:
        return "\n\n".join(blocks)
    if "<user_query>" in text or "</user_query>" in text:
        return _USER_QUERY_TAG.sub("", text).strip()
    return text.strip()


def records(path, stop=None):
    with path.open("rb") as handle:
        while True:
            start = handle.tell()
            line = handle.readline(MAX_LINE + 1)
            if len(line) > MAX_LINE:
                raise ValueError("the selected transcript contains an oversized line")
            if line.endswith(b"\n") or line and stop is None:
                try:
                    item = json.loads(line)
                except (UnicodeError, ValueError):
                    continue
                if isinstance(item, dict):
                    yield item
            elif stop is None or stop.wait(0.5):
                return
            else:
                handle.seek(start)


def identity(path, provider):
    if provider == "cursor":
        found_message = False
        external_id = None
        explicit_cwd = None
        for number, item in enumerate(records(path)):
            if number >= 1000:
                break
            body = item.get("message")
            role = item.get("role") or (body.get("role") if isinstance(body, dict) else None)
            if role in ("user", "assistant") and isinstance(body, dict):
                found_message = True
            if external_id is None:
                candidate = item.get("sessionId") or item.get("session_id") or item.get("conversation_id")
                if candidate:
                    external_id = str(candidate)
            if explicit_cwd is None and item.get("cwd"):
                explicit_cwd = str(item["cwd"])
            if found_message and external_id and explicit_cwd:
                break
        if not found_message:
            raise ValueError("the selected transcript does not contain Cursor messages")
        return external_id or path.stem, explicit_cwd or _cursor_cwd(path)
    for number, item in enumerate(records(path)):
        if number >= 1000:
            break
        if provider == "codex" and item.get("type") == "session_meta":
            source = item.get("payload") or {}
            if source.get("id") and source.get("cwd"):
                return str(source["id"]), str(source["cwd"])
        elif provider == "claude-code" and item.get("sessionId") and item.get("cwd"):
            return str(item["sessionId"]), str(item["cwd"])
    raise ValueError("the selected transcript does not identify the native session and directory")


def message(item, provider):
    if provider == "codex":
        if item.get("type") != "response_item":
            return None
        body = item.get("payload") or {}
        if body.get("type") != "message":
            return None
        role = body.get("role")
        kinds = ("input_text", "output_text")
    elif provider == "cursor":
        body = item.get("message") or {}
        if not isinstance(body, dict):
            return None
        role = item.get("role") or body.get("role")
        kinds = ("text",)
    else:
        role = item.get("type")
        body = item.get("message") or {}
        kinds = ("text",)
    if role not in ("user", "assistant"):
        return None
    content = body.get("content")
    text = content if isinstance(content, str) else "\n".join(
        str(part.get("text") or "") for part in (content or []) if isinstance(part, dict) and part.get("type") in kinds)
    if provider == "cursor" and role == "user":
        text = _strip_user_query(text)
    if text.strip():
        return ("user_message" if role == "user" else "agent_message"), text
    return None


class ObservedSession(Session):
    def __init__(self, directory, path, provider, follow, external_id, cwd, *, adapter=None):
        super().__init__(directory, adapter or "observed:" + provider, Path(cwd))
        self.path, self.provider, self.follow = path, provider, follow
        self.stop = threading.Event()
        self.session_metadata.update(source="terminal" if path else "acp_discovery", owner="external",
                                     external_id=external_id, observed=True)

    def open(self, text, files):
        with self.lock:
            if self.ended:
                return
            if self.path is None:
                self.end("FINISHED")
                return
            self.state("RUNNING", "observing the external transcript")
        seen = set()
        for item in records(self.path, self.stop if self.follow else None):
            with self.lock:
                if self.ended:
                    return
                identifier = item.get("uuid")
                if isinstance(identifier, str):
                    if identifier in seen:
                        continue
                    seen.add(identifier)
                found = message(item, self.provider)
                if found:
                    self.trace.emit(found[0], text=found[1], replay=True)
        with self.lock:
            self.end("FINISHED")

    def send_message(self, text, files=()):
        raise ValueError("an imported transcript is read-only")

    def cancel(self):
        raise ValueError("the original terminal controls this session")

    def set_model(self, model=None, reasoning_effort=None):
        raise ValueError("the original terminal controls this session")

    def close_transport(self):
        self.stop.set()
