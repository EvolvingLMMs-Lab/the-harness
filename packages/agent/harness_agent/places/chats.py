"""What an identity keeps of its conversations outside its world, in sessions/: the files that are sent in the conversation at the frontends, the
model that is chosen there, and the titles of the conversations of earlier versions, by which its spending names them. Each has a folder,
sessions/<chat>/, with meta.json and files/. The messages are in the world (`runtime.life_chat`). What was said
before they were (sessions/chats.db, events.jsonl) comes into it once (`runtime.earlier_files`); these files stay as they are.

It also tells the frontends that something is another than before (`notify`)."""
import mimetypes
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import quote

from harness.sdk import Problem
from harness_agent.memory.state import identifier, read, save

MAIN = "main"
ATTACHMENT_BYTES = 20 * 1024 * 1024
NAME = 255  # characters of the name of an attachment, as many as a file system allows
FILE_BYTES = 200  # of the name of the file it is kept in (a file system allows 255)


def _file_name(id: str, name: str) -> str:
    """The name of the file an attachment is kept in: its id, then as much of its name as fits in FILE_BYTES, with its extension;
    as the App serves it, by a name that is one on every system."""
    name = name.replace("\\", "_").replace("\x00", "_")
    suffix = Path(name).suffix if len(Path(name).suffix.encode()) <= 32 else ""
    stem = name[:len(name) - len(suffix)]
    room = FILE_BYTES - len(f"{id}-{suffix}".encode())
    return f"{id}-{stem.encode()[:room].decode(errors='ignore')}{suffix}"


class Chats:
    def __init__(self, identity):
        self.identity = identity
        self.root = identity.directory / "sessions"
        self._lock = threading.RLock()
        self._changed = threading.Condition()
        self._version = 0

    # Telling the frontends.

    def notify(self) -> None:
        with self._changed:
            self._version += 1
            self._changed.notify_all()

    @property
    def version(self) -> int:
        """It moves with every `notify`."""
        with self._changed:
            return self._version

    def wait_change(self, seen: int, timeout: float = 15.0) -> int:
        """The version, once it is another than `seen` or the time is over."""
        with self._changed:
            self._changed.wait_for(lambda: self._version != seen, timeout)
            return self._version

    # The main conversation.

    def _meta_file(self) -> Path:
        return self.root / MAIN / "meta.json"

    def meta(self) -> dict:
        """`model`, `effort` and `model_options` as they were chosen there, and `created`."""
        with self._lock:
            kept = read(self._meta_file(), {}, recover=True)
        return {name: kept.get(name) for name in ("model", "effort", "model_options", "created")} if isinstance(kept, dict) else {}

    def update(self, **values) -> None:
        with self._lock:
            kept = read(self._meta_file(), {}, recover=True)
            save(self._meta_file(), (kept if isinstance(kept, dict) else {}) | values)

    def titles(self) -> dict[str, str]:
        """The titles of the conversations of earlier versions, by what these called them."""
        found = {}
        for file in self.root.glob("*/meta.json"):
            kept = read(file, {}, recover=True)
            if isinstance(kept, dict) and kept.get("title"):
                found[file.parent.name] = str(kept["title"])
        return found

    # Files.

    def _files(self, chat: str) -> Path:
        return self.root / identifier(chat) / "files"

    def attach(self, name, content: bytes, kind="") -> dict:
        """Keep a file for a message of the main conversation: {id, name, mime, size, type, url}."""
        name = Path(str(name or "file")).name or "file"
        if len(name) > NAME:
            raise Problem(f"the name of the file has {len(name)} characters, and that of an attachment at most {NAME}",
                          "rename the file, then attach it", code="name_too_long")
        if len(content) > ATTACHMENT_BYTES:
            raise Problem(f"{name} is larger than the {ATTACHMENT_BYTES // (1024 * 1024)} MB an attachment may be",
                          "attach a smaller file, or put it in a folder the agent works in", code="too_large")
        id, folder = "f" + uuid.uuid4().hex[:10], self._files(MAIN)
        folder.mkdir(parents=True, exist_ok=True)
        file = _file_name(id, name)
        (folder / file).write_bytes(content)
        given = str(kind or "").split(";")[0].strip().lower()
        mime = given if given and given != "application/octet-stream" else mimetypes.guess_type(name)[0] or "application/octet-stream"
        url = f"/api/app/attachments/{quote(id, safe='')}?identity={quote(self.identity.id, safe='')}&chat={MAIN}"
        row = {"id": id, "name": name, "size": len(content), "mime": mime, "type": mime, "url": url, "file": file, "time": time.time()}
        with self._lock:
            save(folder / "index.json", [*read(folder / "index.json", []), row])
        return row

    # As the App has them (`app.attachments.Files`).

    def keep(self, name: str, mime_type: str, data: bytes) -> dict:
        return self.attach(name, data, mime_type)

    def read(self, id: str) -> bytes | None:
        """What an attachment of the main conversation holds; None if it is not there."""
        folder = self._files(MAIN)
        row = next((row for row in read(folder / "index.json", []) if row["id"] == id), None)
        try:
            return None if row is None else (folder / row["file"]).read_bytes()
        except OSError:
            return None

    def attachments(self, ids) -> list:
        """The rows of these attachments of the main conversation; a Problem names one that is not there."""
        rows = {row["id"]: row for row in read(self._files(MAIN) / "index.json", [])}
        if missing := [id for id in ids if id not in rows]:
            raise Problem(f"no attachment {missing[0]} in this chat", "attach the file again", code="no_attachment")
        for id in ids:
            size = _size(self._files(MAIN) / str(rows[id].get("file") or ""))
            if size is None:
                raise Problem(f"the attachment {rows[id]['name']} is no longer there", "attach the file again", code="no_attachment")
            if rows[id].get("size") not in (None, size):  # cut short, or written over: not what was attached
                raise Problem(f"the attachment {rows[id]['name']} is no longer the file that was attached", "attach the file again",
                              code="no_attachment")
        return [rows[id] for id in ids]


def _size(file: Path) -> int | None:
    """The bytes of a file; None when it is not one."""
    try:
        return file.stat().st_size if file.is_file() else None
    except OSError:
        return None
