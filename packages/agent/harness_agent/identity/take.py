"""Taking an identity with you: sharing it, adopting one, backing it up, moving it, and
bringing one over from OpenClaw or Hermes.

Sharing (harness agent share ID --to PLACE) writes a package and sends it the way `harness
share` sends a library (harness.packages.libraries.send: a GitHub repository, private when it
is created, another git remote, an archive in a folder or on a computer reached by scp):

    <name>/
      package.toml            [package] name, version, summary; [provides] identity = ["<name>"]
      identity/<name>/        IDENTITY.md (the name), avatar.png, and SOUL.md: the text its world began
                              with (Identity.beginning), if it began with one
      README.md               what it is and the line that adopts it

Nothing else goes. Before anything is sent the owner sees every text that becomes public; the home
folder in it becomes ~. A credential found in what would go stops the share. --card writes a
Character Card V3 (PNG or JSON) with the name and that text.

Adopting (harness agent adopt SOURCE: such a package by its link, folder or archive, or a
character card) makes a new identity: a new id, a new key pair and adopted.json saying where
it came from. Its world begins with the text. Nothing else that a package of an earlier version holds
is taken.

Backup (harness agent backup ID) is the whole identity folder, its world wherever that is, its private key and its channel credentials (channels/, places.json), and with --with-keys the model keys,
encrypted with a passphrase. The core and this package use the standard library only, which
has no authenticated cipher, so a backup uses a well-known construction from its primitives:
scrypt (hashlib.scrypt; PBKDF2-HMAC-SHA256 where OpenSSL lacks it) derives 64 bytes from the
passphrase and a random salt, the first half keys HMAC-SHA256 in counter mode as the
keystream (HMAC as a pseudorandom function, a fresh random nonce each backup) and the second
half keys an HMAC-SHA256 tag over the header and the ciphertext (encrypt-then-MAC). The tag
is checked before anything is decrypted, so a wrong passphrase or a changed file is refused
as a whole. Restoring asks for the passphrase and says which channels to log in to again.

Moving: restore on the new computer and log in to its channels there (many channels allow an
account online in one place, so the old computer's connection drops), then retire it on the
old one (harness agent retire ID): retired.json in its folder stops its life here, and
opening it here afterwards says it has moved.

Bringing one over (harness agent import openclaw|hermes): the name of an OpenClaw workspace or a Hermes
profile and who it is, as the text a new world begins with; never its channel tokens or keys (so one token
is never used by two agents at once); afterwards it suggests stopping the original agent."""
import base64
from collections.abc import Iterator
import hashlib
import hmac
import io
import json
import logging
import os
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import stat
import subprocess
import tarfile
import tempfile
import time

from harness.sdk import Problem
from harness.sdk import atomic_write, data, file_lock
from harness_agent.identity import cards, look
from harness_agent.memory import earlier_world, state
from harness_agent.memory.state import Identity, IdentityError, read, save
from harness_agent.world.backends import WorkDirectory, is_link

_log = logging.getLogger(__name__)

# What a share leaves out, as the preview says it.
LEFT_OUT = ("private key", "channel credentials (channels/, places.json)", "model keys", "the world: conversations, memory, behavior tree, calendar",
            "spending")


# What of an identity's folder a backup leaves out: what only its running process uses.
NOT_BACKED_UP = (".life.lock", ".identity.lock", ".memory.lock", "life.json", "__pycache__")
BACKUP_MAGIC = b"HARNESS-AGENT-BACKUP\n"
SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1}
PBKDF2_ROUNDS = 600_000


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _id_of(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", str(text)).strip("-_")[:48] or "agent"


def _free_id(wanted: str, root=None) -> str:
    base = _id_of(wanted)
    if not re.match(r"[A-Za-z0-9]", base):
        base = "agent-" + base
    found, chosen, number = set(state.identities(root)), base, 2
    while chosen in found or (state.agents_root(root) / chosen).exists():
        chosen, number = f"{base}-{number}", number + 1
    return chosen


# -- what goes ---------------------------------------------------------------------------


def _places():
    from harness.sdk import library_places

    return library_places()


def _secrets(identity) -> list:
    """Values that must never leave in a share: the private key, the model keys, channel
    tokens and anything a channel's configuration keeps under a secret-looking name."""
    found = []
    key = read(identity.root / ".keys" / f"{identity.id}.json", None)
    if key and key.get("seed"):
        found.append(key["seed"])
        found.append(base64.b64decode(key["seed"]).hex())
    try:
        from harness.sdk import Credentials

        found += [value for value in Credentials(data())._kept().values() if len(value) >= 8]
    except Exception:
        pass
    for name, value in os.environ.items():
        if re.search(r"TOKEN|SECRET|PASSWORD|API_KEY", name) and len(value) >= 8:
            found.append(value)

    def walk(value, key=""):
        if isinstance(value, dict):
            for name, item in value.items():
                walk(item, str(name))
        elif isinstance(value, list):
            for item in value:
                walk(item, key)
        elif isinstance(value, str) and re.search(r"token|secret|password|key|cookie", key, re.I) and len(value) >= 8:
            found.append(value)

    for path in sorted((identity.directory / "channels").rglob("*.json")) if (identity.directory / "channels").is_dir() else ():
        try:
            walk(json.loads(_text(path)))
        except ValueError:
            pass
    walk(read(identity.directory / "places.json", []))
    return sorted(set(found), key=len, reverse=True)


def collect(identity) -> dict[str, bytes]:
    """What a share of `identity` holds, by its paths in identity/<name>/. A credential among it raises ValueError."""
    text = identity.beginning() or ""
    for place in _places():
        text = text.replace(place, "~")
    files = {"IDENTITY.md": state.identity_md(identity.name).encode("utf-8")} | ({"SOUL.md": f"{text}\n".encode("utf-8")} if text else {})
    if (picture := _picture(identity)) is not None:
        files["avatar.png"] = picture
    for secret in _secrets(identity):
        for relative, raw in files.items():
            if secret.encode("utf-8") in raw:
                raise ValueError(f"{relative} holds a credential of this computer: take it out before sharing")
    return files


def _picture(identity) -> bytes | None:
    """The picture that the Agent wears, or its avatar with the recipe of what it wears now: with that the world of whoever adopts it begins."""
    if (worn := identity.worn_picture()) is not None:
        return worn
    file = identity.directory / "avatar.png"
    return look.wearing(file.read_bytes(), identity.accessories()) if file.is_file() else None


def preview_of(name, files) -> dict:
    """Every piece of text that becomes public ({file, text}), the other files by name, and what stays here."""
    texts, other = [], []
    for relative, raw in sorted(files.items()):
        try:
            texts.append({"file": f"identity/{name}/{relative}", "text": raw.decode("utf-8")})
        except UnicodeDecodeError:
            other.append(f"identity/{name}/{relative}")
    return {"texts": texts, "other_files": other, "left_out": LEFT_OUT}


def _one_word(source, *, windows=None) -> str:
    """`source` as a shell reads it as one argument, whatever is in it: a path may have spaces."""
    if os.name == "nt" if windows is None else windows:
        return subprocess.list2cmdline([str(source)])
    return shlex.quote(str(source))


def write_package(identity, folder, *, name, version, files, source) -> dict:
    """The package of `files` (collect()) in `folder`: package.toml, identity/<name>/ and a README."""
    from harness.sdk import load_package_manifest, toml_dumps

    folder = Path(folder)
    target = folder / "identity" / name
    state.rmtree_force(target, ignore_errors=True)
    for relative, raw in files.items():
        path = target / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    summary = f"An agent identity, {identity.name}"
    manifest = {"package": {"name": name, "version": version, "summary": summary}, "provides": {"identity": [name]}}
    (folder / "package.toml").write_text(toml_dumps(manifest), encoding="utf-8", newline="\n")
    adopt = f"the-harness agent adopt {_one_word(source)}"
    readme = folder / "README.md"
    if not readme.is_file() or "<!-- written by harness agent share -->" in _text(readme):
        readme.write_text("\n".join([
            "<!-- written by harness agent share -->", f"# {identity.name}", "",
            "An identity of a [The Harness](https://harness.lmms-lab.com) agent. Adopting it gives you a new identity "
            "with its own key.", "", "```sh", adopt, "```", ""]), encoding="utf-8", newline="\n")
    load_package_manifest(folder)
    return {"summary": summary, "install": adopt}


def share_card(identity, path, *, confirm=None) -> dict:
    """A Character Card V3 at `path` (.png: inside its avatar; .json) with its name and the text its world began with, after
    `confirm(preview)`."""
    files = collect(identity)
    text = files.get("SOUL.md", b"").decode("utf-8")
    preview = {"identity": identity.id, "destination": str(path),
               "texts": [{"file": "name", "text": identity.name}, *([{"file": "description", "text": text}] if text else [])],
               "other_files": ["avatar.png"] if str(path).lower().endswith(".png") else [], "left_out": LEFT_OUT}
    if confirm is None or not confirm(preview):
        return {**preview, "needs_consent": True}
    written = cards.write(path, name=identity.name, soul_text=text, avatar=files.get("avatar.png"))
    return {**preview, "sent": str(Path(written).resolve())}


def share(identity, where, *, name=None, version=None, public=False, url="", confirm=None, log=print) -> dict:
    """Send `identity` as a package to `where` (as harness share sends a library), after
    `confirm(preview)` said yes; a GitHub repository it creates is private unless `public`.
    Without confirm, or when it says no, nothing is sent ({"needs_consent": True, ...})."""
    from harness.sdk import library_package_name, send_library

    name = library_package_name(name or identity.id)
    files = collect(identity)

    def write(folder, version, source):
        written = write_package(identity, folder, name=name, version=version, files=files, source=source)
        return {"identity": identity.id, **preview_of(name, files), **written}

    return send_library(where, name, write, version=version, private=not public, url=url, confirm=confirm, log=log)


# -- adopting ----------------------------------------------------------------------------


def _is_card(path: Path) -> bool:
    if not path.is_file() or path.suffix.lower() not in (".png", ".json"):
        return False
    try:
        cards.read(path)
        return True
    except (ValueError, KeyError):
        return False


def _identity_folder(folder: Path) -> Path:
    """The identity a fetched package or folder holds."""
    folder = Path(folder)
    if (folder / "IDENTITY.md").is_file() or (folder / "SOUL.md").is_file():
        return folder
    found = sorted(path.parent for path in folder.glob("identity/*/IDENTITY.md"))
    if not found:
        found = sorted(path.parent for path in folder.glob("*/identity/*/IDENTITY.md"))
    if len(found) != 1:
        raise ValueError("no identity there: a package of the-harness agent share (identity/<name>/), an identity "
                         "folder, or a character card")
    return found[0]


def _told(identity, note: dict) -> dict:
    save(identity.directory / "adopted.json", note)
    return {"identity": identity.id, "name": identity.name, "fingerprint": identity.fingerprint, "from": note["from"]}


def adopt(source, *, id=None, root=None, log=print) -> dict:
    """A new identity from someone else's: a package of harness agent share (its link, folder or archive) or a character card. It gets a new
    id, a new key pair and adopted.json (where it came from), with the name, the avatar and the text of the other."""
    from harness.sdk import load_package_manifest, package_sources

    text = str(source).strip()
    local = Path(os.path.expanduser(text))
    note = {"from": text, "time": time.time()}
    if _is_card(local):
        card = cards.read(local)
        identity = state.create(_free_id(id or card["name"], root), display=card["name"], text=cards.soul(card), root=root,
                                avatar_bytes=None if card["avatar"] is None else Path(card["avatar"]).read_bytes())
        return _told(identity, note | {"kind": "character card", "name": card["name"]})
    github = re.match(r"^github:([A-Za-z0-9-]+)/([A-Za-z0-9._-]+?)(?:\.git)?(?:#(.*))?$", text)
    spec = f"git:github.com/{github.group(1)}/{github.group(2)}" + (f"#{github.group(3)}" if github.group(3) else "") \
        if github else text
    with tempfile.TemporaryDirectory(prefix="harness-adopt-") as temporary:
        found, origin = package_sources.fetch(package_sources.parse(spec), Path(temporary), log=log)
        folder = _identity_folder(found)
        package = {}
        for candidate in (folder.parent.parent, found):
            if (candidate / "package.toml").is_file():
                try:
                    loaded = load_package_manifest(candidate)
                    package = {"package": loaded.name, "version": loaded.version}
                except ValueError:
                    pass
                break
        soul, avatar = folder / "SOUL.md", folder / "avatar.png"
        identity = state.create(_free_id(id or folder.name, root), display=state.display_name(folder), root=root,
                                text=_strip(_text(soul)) if soul.is_file() else None, avatar_bytes=avatar.read_bytes() if avatar.is_file() else None)
        return _told(identity, note | {"kind": "package", "origin": origin, **package})


# -- backup and moving -------------------------------------------------------------------


def _derive(passphrase: str, header: dict) -> tuple[bytes, bytes]:
    salt = base64.b64decode(header["salt"])
    secret = str(passphrase).encode("utf-8")
    if header["kdf"] == "scrypt":
        raw = hashlib.scrypt(secret, salt=salt, n=header["n"], r=header["r"], p=header["p"], dklen=64,
                             maxmem=256 * 1024 * 1024)
    elif header["kdf"] == "pbkdf2-sha256":
        raw = hashlib.pbkdf2_hmac("sha256", secret, salt, header["rounds"], dklen=64)
    else:
        raise ValueError(f"a backup of an unknown kind ({header['kdf']})")
    return raw[:32], raw[32:]


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    base = hmac.new(key, digestmod=hashlib.sha256)
    blocks = []
    for counter in range((length + 31) // 32):
        block = base.copy()
        block.update(nonce + counter.to_bytes(8, "big"))
        blocks.append(block.digest())
    return b"".join(blocks)[:length]


def _xor(data: bytes, stream: bytes) -> bytes:
    if not data:
        return b""
    return (int.from_bytes(data, "big") ^ int.from_bytes(stream, "big")).to_bytes(len(data), "big")


def encrypt(plain: bytes, passphrase: str, info: dict | None = None) -> bytes:
    """`plain` sealed with `passphrase` (see the module: scrypt, HMAC-SHA256 keystream and tag)."""
    if not passphrase:
        raise ValueError("a backup needs a passphrase")
    header = {"format": 1, "cipher": "hmac-sha256-ctr+hmac-sha256", "salt": base64.b64encode(os.urandom(16)).decode(),
              "nonce": base64.b64encode(os.urandom(16)).decode(), **(info or {})}
    if hasattr(hashlib, "scrypt"):
        header.update(kdf="scrypt", **SCRYPT)
    else:
        header.update(kdf="pbkdf2-sha256", rounds=PBKDF2_ROUNDS)
    key, mac = _derive(passphrase, header)
    head = json.dumps(header, sort_keys=True).encode("utf-8")
    sealed = _xor(plain, _keystream(key, base64.b64decode(header["nonce"]), len(plain)))
    tag = hmac.new(mac, BACKUP_MAGIC + head + b"\n" + sealed, hashlib.sha256).digest()
    return BACKUP_MAGIC + head + b"\n" + sealed + tag


def header_of(blob: bytes) -> dict:
    if not blob.startswith(BACKUP_MAGIC):
        raise ValueError("not a backup of the-harness agent backup")
    head, _, _ = blob[len(BACKUP_MAGIC):].partition(b"\n")
    return json.loads(head.decode("utf-8"))


def decrypt(blob: bytes, passphrase: str) -> bytes:
    """What encrypt() sealed; ValueError for a wrong passphrase or a changed file."""
    header = header_of(blob)
    head, _, rest = blob[len(BACKUP_MAGIC):].partition(b"\n")
    if len(rest) < 32:
        raise ValueError("the backup is cut short")
    sealed, tag = rest[:-32], rest[-32:]
    key, mac = _derive(passphrase, header)
    expected = hmac.new(mac, BACKUP_MAGIC + head + b"\n" + sealed, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise ValueError("the passphrase is wrong, or the backup was changed")
    return _xor(sealed, _keystream(key, base64.b64decode(header["nonce"]), len(sealed)))


def _model_keys() -> dict:
    try:
        from harness.sdk import Credentials

        return dict(Credentials(data())._kept())
    except Exception:
        return {}


def _database(file: Path) -> bytes:
    """The content of a database, with what is only in the files beside it so far."""
    with tempfile.TemporaryDirectory(prefix="harness-db-backup-") as temporary:
        copy = Path(temporary) / file.name
        source, target = sqlite3.connect(f"{file.as_uri()}?mode=ro", uri=True, timeout=30.0), sqlite3.connect(str(copy))
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()
        return copy.read_bytes()


def _world_files(storage: Path, directory: Path | None = None, runnable: set | None = None) -> dict[str, bytes | None]:
    """The files of the world whose storage is this folder, as they are between two of its changes, by their paths in it. With the `directory` of the world also the files
    there, all by their paths in that; a folder there has None, and `runnable` gets the paths of those that their owner may execute.

    A change of the world holds `world.db` for writing first and then its other databases, and what is left to be carried out
    of one that was cut short is in files beside them. So while all of the databases are held here, in the same order,
    nothing is half written. A file that is no database is taken as it is: a world that cannot be read is no reason to have
    no backup."""
    databases = [storage / "world.db", *sorted(file for file in storage.glob("*.db") if file.name != "world.db")]
    held, files = [], {}
    try:
        for file in databases:
            if not file.is_file():
                continue
            holding = sqlite3.connect(str(file), timeout=30.0, isolation_level=None)
            held.append(holding)
            try:
                holding.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError:  # it is in use for too long
                raise
            except sqlite3.DatabaseError:
                files[file.name] = file.read_bytes()
        for file in databases:
            if file.name in files or not file.is_file():
                continue
            files[file.name] = _database(file)
        for file in sorted(storage.rglob("*")):
            name = file.relative_to(storage).as_posix()
            if file.is_file() and name not in files and not name.endswith((".tmp", ".db-journal")):
                files[name] = file.read_bytes()
        if directory is not None:
            files = {f"{state.STORAGE}/{name}": payload for name, payload in files.items()} | dict(_work_files(directory, runnable))
    finally:
        for holding in reversed(held):
            holding.close()  # and with it goes what it holds
    return files


def _work_files(directory: Path, runnable: set | None = None) -> Iterator[tuple[str, bytes | None]]:
    """What is in the directory of a world but for its storage: the files, and the folders with None. Links are no objects.
    `runnable` gets the paths of the files that their owner may execute."""
    ahead = [""]
    while ahead:
        inside = ahead.pop()
        with os.scandir(directory / inside) as entries:
            for entry in entries:
                name, found = inside + entry.name, os.lstat(entry.path)
                if name in (state.STORAGE, WorkDirectory.HELD) or is_link(found):
                    continue
                if stat.S_ISDIR(found.st_mode):
                    yield name, None
                    ahead.append(f"{name}/")
                elif stat.S_ISREG(found.st_mode):
                    try:
                        yield name, Path(entry.path).read_bytes()
                    except FileNotFoundError:  # a command removed it just now
                        continue
                    if runnable is not None and found.st_mode & stat.S_IXUSR:
                        runnable.add(name)


def backup(identity, path, passphrase, *, with_keys=False) -> dict:
    """A full backup of `identity` at `path`, encrypted with `passphrase`: its world with the files of the Agent, wherever
    that is, its folder (what it spent, channel credentials and others), its
    private key, and with `with_keys` the model keys."""
    if not identity.world_is_there():
        raise identity.world_not_there()
    raw = io.BytesIO()
    included = {"identity": identity.id, "name": identity.name, "created": time.time(), "model_keys": bool(with_keys)}
    with tarfile.open(fileobj=raw, mode="w:gz") as tar:
        def add(name, payload, runnable=False):
            info = tarfile.TarInfo(name)
            if payload is None:
                info.type, info.mode = tarfile.DIRTYPE, 0o700
                return tar.addfile(info)
            info.size, info.mtime, info.mode = len(payload), int(time.time()), 0o700 if runnable else 0o600
            tar.addfile(info, io.BytesIO(payload))

        count = 0
        sessions_dir = identity.directory / "sessions"
        db_rel_skip = {"sessions/chats.db", "sessions/chats.db-wal", "sessions/chats.db-shm"}
        for current, folders, names in os.walk(identity.directory):
            folders[:] = sorted(name for name in folders if name not in NOT_BACKED_UP
                                and Path(current) / name != identity.directory / "world")
            for name in sorted(names):
                if name in NOT_BACKED_UP or name.endswith(".tmp"):
                    continue
                file = Path(current) / name
                rel = file.relative_to(identity.directory).as_posix()
                if rel in db_rel_skip:
                    continue
                add("identity/" + rel, file.read_bytes())
                count += 1
        runnable = set()  # a script among the files of the Agent is one after a restore too
        for rel, payload in _world_files(identity.world_storage, None if earlier_world.places(identity) is not None else identity.world_directory,
                                         runnable).items():
            add("identity/world/" + rel, payload, rel in runnable)
            count += 1
        if (old := sessions_dir / "chats.db").is_file():  # the conversations of earlier versions
            add("identity/sessions/chats.db", _database(old))
            count += 1
        key = identity.root / ".keys" / f"{identity.id}.json"
        if key.is_file():
            add("key.json", key.read_bytes())
        if with_keys:
            add("model-keys.json", json.dumps(_model_keys()).encode("utf-8"))
        add("backup.json", json.dumps({**included, "files": count, "key": key.is_file()}).encode("utf-8"))
    blob = encrypt(raw.getvalue(), passphrase, {"identity": identity.id})
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, blob, private=True)
    return {"backup": str(path.resolve()), "identity": identity.id, "bytes": len(blob), "model_keys": bool(with_keys),
            "channels": _channels(identity.directory)}


def _channels(directory) -> list:
    """The channels whose login a restore asks for again: its connected spaces."""
    return [str(row.get("title") or row.get("id")) for row in read(Path(directory) / "places.json", [])
            if isinstance(row, dict) and row.get("kind") == "space"]


def restore(path, passphrase, *, replace=False, root=None, notify_host: bool = True) -> dict:
    """Restore a backup here: the identity (same id, same key), and the model keys it holds.
    An identity of that id here is refused unless it was retired here or `replace`; the one
    that was here is kept beside it (agents/.<id>.before-restore-<time>). One whose life a
    running host of this data directory holds is restored by that host, which closes the life
    first and begins the restored one; one that is alive in another process is refused.

    CHOICE, REPLACEABLE: a world that was in a directory chosen for it is there again, if that can be the directory of a new world now; else it is at the default place."""
    blob = Path(path).read_bytes()
    plain = decrypt(blob, passphrase)
    agents = state.agents_root(root)
    with tempfile.TemporaryDirectory(prefix="harness-restore-") as temporary:
        temporary = Path(temporary).resolve()
        with tarfile.open(fileobj=io.BytesIO(plain), mode="r:gz") as tar:
            for member in tar.getmembers():
                target = (temporary / member.name).resolve()
                if temporary not in target.parents:
                    continue
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                if not member.isfile():
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(tar.extractfile(member).read())
                if member.mode & stat.S_IXUSR:  # whoever may read it may execute it, as chmod +x gives
                    mode = target.stat().st_mode
                    target.chmod(mode | (mode & 0o444) >> 2)
        about = json.loads((temporary / "backup.json").read_text(encoding="utf-8"))
        name = state.identifier(about["identity"])
        destination = agents / name
        agents.mkdir(parents=True, exist_ok=True)
        # One restore at a time puts a folder there, in every process: a second one waits, and sets aside what the first put whole.
        with file_lock(agents / ".restore.lock"):
            host = None
            if destination.exists():
                if not (replace or (destination / state.RETIRED).exists()):
                    raise IdentityError(f"identity {name} is here already: give --replace to restore over it (the one here "
                                        "is kept aside)")
                if notify_host:
                    host = _holding_host(destination, name, root)
                if host is None:
                    os.replace(destination, agents / f".{name}.before-restore-{int(time.time())}")
            if host is None:
                chosen = _place_again(temporary / "identity" / "identity.json", name, root)
                if chosen is not None:
                    _put_world(temporary / "identity" / "world", chosen)
                shutil.copytree(temporary / "identity", destination)
                for leftover in (state.RETIRED, "life.json"):
                    (destination / leftover).unlink(missing_ok=True)
                if (temporary / "key.json").is_file():
                    (agents / ".keys").mkdir(parents=True, exist_ok=True)
                    save(agents / ".keys" / f"{name}.json", json.loads((temporary / "key.json").read_text(encoding="utf-8")))
                keys = []
                if (temporary / "model-keys.json").is_file():
                    from harness.sdk import Credentials

                    credentials = Credentials(data())
                    have = credentials._kept()
                    for key, value in json.loads((temporary / "model-keys.json").read_text(encoding="utf-8")).items():
                        if not have.get(key):
                            credentials.keep(key, value)
                            keys.append(key)
                identity = Identity(name, root=root, create=False)
                return {"identity": identity.id, "name": identity.name, "fingerprint": identity.fingerprint,
                        "channels": _channels(identity.directory), "model_keys": keys}
        # Asked after the lock is given back: the host takes it for the restore it does.
        return host.post("/api/agent/take", {"action": "restore", "path": str(Path(path).resolve()),
                                             "passphrase": passphrase, "replace": True}, timeout=600.0)


def _holding_host(destination: Path, name: str, root):
    """The running host that holds the life of the identity in `destination`, which a restore is about to set aside: it
    restores, since it has that world open. None if nothing holds the life; IdentityError if another process does."""
    if (destination / state.RETIRED).exists() or not (destination / "identity.json").is_file():
        return None
    identity = Identity(name, root=root, create=False)
    claim = identity.live()
    if not claim.get("attached"):
        state.release(identity)
        return None
    if root is None:
        from harness.sdk import Host

        try:
            host = Host.connect(start=False)
        except Exception:
            host = None
        if host is not None:
            return host
    raise IdentityError(f"identity {name} is alive in process {(claim.get('holder') or {}).get('pid')}; "
                        "stop it before restoring over it")


def _place_again(file: Path, name: str, root) -> Path | None:
    """The directory that was chosen for the world of an identity, if the world can be there now. `file` is its `identity.json`, which says from now on where the world is."""
    config = read(file, {})
    if (given := config.pop("world", None)) is None:
        return None
    try:
        chosen = state.usable_work_directory(given, root, besides=name)
    except (OSError, ValueError) as error:
        _log.warning("the work directory of %s is the default one now: %s", name, error)
        chosen = None
    save(file, config | ({} if chosen is None else {"world": str(chosen)}))
    return chosen


def _put_world(world: Path, directory: Path) -> None:
    """Move a world to a directory in which there is nothing. If that cannot be done there is nothing in it after it either."""
    directory.mkdir(parents=True, exist_ok=True)
    try:
        if world.is_dir():
            shutil.copytree(world, directory, dirs_exist_ok=True)
        (directory / state.STORAGE).mkdir(exist_ok=True)
    except BaseException:
        for one in list(directory.iterdir()):
            state.remove(one)
        raise
    state.rmtree_force(world)


def refusal(error) -> Problem:
    """Why a backup was not restored, with what to do: what restore() and decrypt() raise,
    in a frontend's words."""
    text = str(error)
    if isinstance(error, IdentityError):
        return Problem(text.split(":")[0], "restore over it (replace): the one here is kept aside, not deleted",
                       code="identity_exists")
    if "passphrase" in text:
        return Problem(text, "type the passphrase the backup was made with; a file that was changed cannot be "
                       "restored", code="backup_passphrase")
    return Problem(text, "choose a file that the-harness agent backup made (ID.harness-backup)", code="not_backup")


def retire(identity, *, notify_host: bool = True) -> dict:
    """Stop `identity` on this computer after it moved: retired.json in its folder (the
    resident service no longer starts it, and opening it says it has moved); a host running
    its life here is asked to stop it."""
    save(identity.directory / state.RETIRED, {"time": time.time(), "why": "moved to another computer"})
    state.release(identity)
    paused = False
    if notify_host:
        try:
            from harness.sdk import call_host, reachable_host, read_host_address

            host = reachable_host(read_host_address())
            if host is not None:
                call_host(host.url, host.token, "/api/agent/take",
                          {"identity": identity.id, "action": "retire"}, 10.0)
                paused = True
        except Exception:
            paused = False
    return {"retired": identity.id, "name": identity.name, "paused_in_host": paused}


def unretire(identity, *, notify_host: bool = True) -> dict:
    """Re-enable a retired `identity` on this computer: remove retired.json, clear any
    persisted paused flag from retirement, and ask a running host to start/resume its life."""
    retired_path = identity.directory / state.RETIRED
    was_retired = retired_path.exists()
    if was_retired:
        try:
            retired_path.unlink()
        except FileNotFoundError:
            was_retired = False
    life_state_path = identity.directory / "life-state.json"
    saved_life = read(life_state_path, None)
    if isinstance(saved_life, dict) and saved_life.get("paused"):
        saved_life["paused"] = False
        saved_life["paused_since"] = None
        save(life_state_path, saved_life)
    resumed = False
    if notify_host:
        try:
            from harness.sdk import call_host, reachable_host, read_host_address

            host = reachable_host(read_host_address())
            if host is not None:
                call_host(host.url, host.token, "/api/agent/take",
                          {"identity": identity.id, "action": "unretire"}, 10.0)
                resumed = True
        except Exception:
            resumed = False
    return {"unretired": identity.id, "name": identity.name, "was_retired": was_retired, "resumed_in_host": resumed}


# -- bringing one over from OpenClaw or Hermes ------------------------------------------


def home_of(kind) -> Path:
    """Where OpenClaw keeps its workspace and Hermes its profile, as their documentation says
    (OPENCLAW_WORKSPACE_DIR, ~/.openclaw/workspace; HERMES_HOME, ~/.hermes)."""
    if kind == "openclaw":
        if os.environ.get("OPENCLAW_WORKSPACE_DIR"):
            return Path(os.environ["OPENCLAW_WORKSPACE_DIR"]).expanduser()
        profile = os.environ.get("OPENCLAW_PROFILE")
        return Path.home() / (f".openclaw-{profile}" if profile and profile != "default" else ".openclaw") / "workspace"
    if kind == "hermes":
        return Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes").expanduser()
    raise ValueError("bring an agent over from openclaw or hermes")


def found_elsewhere() -> list:
    """The OpenClaw and Hermes agents on this computer, for onboarding's "bring it over"."""
    found = []
    for kind in ("openclaw", "hermes"):
        folder = home_of(kind)
        if (folder / "SOUL.md").is_file() or (folder / "memories").is_dir() or (folder / "IDENTITY.md").is_file():
            found.append({"kind": kind, "folder": str(folder)})
    return found


def _strip(text: str) -> str:
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    return re.sub(r"^\s*# [^\n]*\n", "", text.strip() + "\n", count=1).strip()


def import_from(kind, folder=None, *, id=None, root=None) -> dict:
    """A new identity from an OpenClaw workspace or a Hermes profile (`folder`, else where it keeps it): its name, and as the text its world
    begins with SOUL.md and OpenClaw's AGENTS.md. Nothing else is read there but where the name is."""
    folder = Path(folder).expanduser() if folder else home_of(kind)
    if not folder.is_dir():
        raise ValueError(f"no {kind} agent at {folder}")
    display, texts = None, [_strip(_text(folder / "SOUL.md"))] if (folder / "SOUL.md").is_file() else []
    if kind == "openclaw":
        if (folder / "IDENTITY.md").is_file() and (named := state.display_name(folder)) != folder.name:
            display = named
        if (folder / "AGENTS.md").is_file():
            texts.append(_strip(_text(folder / "AGENTS.md")))
    elif (folder / "profile.yaml").is_file():
        found = re.search(r"(?m)^display_name:\s*[\"']?(.+?)[\"']?\s*$", _text(folder / "profile.yaml"))
        display = found.group(1) if found else None
    wanted = id or display or (folder.parent.name if kind == "openclaw" and folder.name == "workspace" else folder.name)
    identity = state.create(_free_id(wanted.lstrip("."), root), display=display, root=root, text="\n\n".join(one for one in texts if one) or None)
    save(identity.directory / "adopted.json", {"kind": kind, "from": str(folder), "time": time.time()})
    stop = {"openclaw": "openclaw gateway stop", "hermes": "hermes gateway stop"}[kind]
    return {"identity": identity.id, "name": identity.name, "not_brought": ["memory", "skills", "channel tokens", "keys", "configuration"],
            "suggest": f"stop the original agent ({stop}) so one channel token is not used by two agents; then connect "
                       f"its channels to {identity.id} here"}
